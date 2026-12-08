#!/usr/bin/env python3
"""hithink_feeds 回归测试：无 key 降级 / 信封与错误码 / 受限重试 / 量价四象限 / 快照解析。

全部离线：替换 ``hithink_feeds.GET_JSON`` 注入固定响应，不打真实接口。
契约见 hithink_feeds.py 模块注释与 docs/api（Hithink-Tech-Org/Financial-API）。
"""
from __future__ import annotations

import os
import unittest

import hithink_feeds as hf


def _envelope(data, code=0, message="success"):
    return {"code": code, "message": message, "request_id": "t", "data": data}


class NoKeyTest(unittest.TestCase):
    """未配置 HITHINK_FINANCE_API_KEY：全部 {ok: False, error: no key}，不抛异常。"""

    def setUp(self):
        self._saved = os.environ.pop(hf.API_KEY_ENV, None)

    def tearDown(self):
        if self._saved is not None:
            os.environ[hf.API_KEY_ENV] = self._saved
        else:
            os.environ.pop(hf.API_KEY_ENV, None)

    def test_disabled(self):
        self.assertFalse(hf.is_enabled())

    def test_snapshot_no_key(self):
        result = hf.index_snapshot()
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "no key")

    def test_price_volume_no_key(self):
        result = hf.price_volume()
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "no key")

    def test_call_never_raises(self):
        self.assertEqual(hf._call("/api/any")["error"], "no key")


class EnvelopeAndRetryTest(unittest.TestCase):
    """信封：code==0 才算成功；业务错不重试；4001/5001-5003/网络错指数退避 ≤3。"""

    def setUp(self):
        os.environ[hf.API_KEY_ENV] = "test-key"
        self._saved_get = hf.GET_JSON
        self._saved_sleep = hf.time.sleep
        hf.time.sleep = lambda _s: None          # 测试里不真睡

    def tearDown(self):
        hf.GET_JSON = self._saved_get
        hf.time.sleep = self._saved_sleep
        os.environ.pop(hf.API_KEY_ENV, None)

    def test_success_envelope(self):
        calls = []

        def fake(url, headers=None, params=None):
            calls.append((url, headers.get("X-api-key"), params))
            return _envelope({"item": [{"thscode": "000001.SH", "last_price": 1.0}]})

        hf.GET_JSON = fake
        result = hf.index_snapshot(("000001.SH",))
        self.assertTrue(result["ok"])
        self.assertIn("000001.SH", result["quotes"])
        self.assertEqual(calls[0][1], "test-key")
        self.assertEqual(calls[0][2]["thscodes"], "000001.SH")
        self.assertTrue(calls[0][0].startswith(hf.BASE))

    def test_business_error_not_retried(self):
        calls = []

        def fake(url, headers=None, params=None):
            calls.append(url)
            return _envelope(None, code=2001, message="invalid api key")

        hf.GET_JSON = fake
        result = hf.index_snapshot(("000001.SH",))
        self.assertFalse(result["ok"])
        self.assertEqual(result["code"], 2001)
        self.assertEqual(len(calls), 1)          # 2xxx 不重试

    def test_rate_limit_retries_then_fails(self):
        calls = []

        def fake(url, headers=None, params=None):
            calls.append(url)
            return _envelope(None, code=4001, message="rate limited")

        hf.GET_JSON = fake
        result = hf.index_snapshot(("000001.SH",))
        self.assertFalse(result["ok"])
        self.assertEqual(result["code"], 4001)
        self.assertEqual(len(calls), hf.MAX_RETRY)

    def test_server_error_retries_then_fails(self):
        calls = []

        def fake(url, headers=None, params=None):
            calls.append(url)
            return _envelope(None, code=5003, message="upstream unavailable")

        hf.GET_JSON = fake
        result = hf.index_klines("000001.SH", 7)
        self.assertFalse(result["ok"])
        self.assertEqual(len(calls), hf.MAX_RETRY)

    def test_network_error_retries(self):
        calls = []

        def fake(url, headers=None, params=None):
            calls.append(url)
            raise OSError("connection reset")

        hf.GET_JSON = fake
        result = hf.price_volume()
        self.assertFalse(result["ok"])
        self.assertEqual(len(calls), hf.MAX_RETRY)

    def test_bad_data_not_zero_filled(self):
        """3002 / 字段缺失 → 如实报错，不补零。"""
        hf.GET_JSON = lambda url, headers=None, params=None: _envelope(
            {"item": [{"thscode": "000001.SH"}]}, code=3002, message="data not ready")
        result = hf.index_snapshot(("000001.SH",))
        self.assertFalse(result["ok"])
        self.assertEqual(result["code"], 3002)


class ClassifyPvTest(unittest.TestCase):
    """量价四象限：价 × 量 → (signal, label)；缺数据 → 中性 / 数据暂缺。"""

    def test_quadrants(self):
        self.assertEqual(hf.classify_pv(1.2, 0.3), ("看多", "量价齐升"))
        self.assertEqual(hf.classify_pv(0.5, -0.2), ("中性", "缩量上涨"))
        self.assertEqual(hf.classify_pv(-0.8, 0.4), ("看空", "放量下跌"))
        self.assertEqual(hf.classify_pv(-0.6, -0.3), ("中性", "缩量下跌"))
        self.assertEqual(hf.classify_pv(0.0, 0.2), ("中性", "放量滞涨"))
        self.assertEqual(hf.classify_pv(0.0, -0.1), ("中性", "量价平稳"))

    def test_missing_data(self):
        self.assertEqual(hf.classify_pv(None, 0.2), ("中性", "数据暂缺"))
        self.assertEqual(hf.classify_pv(1.0, None), ("中性", "数据暂缺"))
        # 信号只有三档
        for price, vol in ((1, 1), (1, -1), (-1, 1), (-1, -1), (0, 0)):
            self.assertIn(hf.classify_pv(price, vol)[0], ("看多", "中性", "看空"))


class PriceVolumeTest(unittest.TestCase):
    """price_volume 全链路（注入快照 + 批量日 K）：价均值 × 量比 → 四象限。"""

    def setUp(self):
        os.environ[hf.API_KEY_ENV] = "test-key"
        self._saved_get = hf.GET_JSON
        self._saved_sleep = hf.time.sleep
        hf.time.sleep = lambda _s: None

    def tearDown(self):
        hf.GET_JSON = self._saved_get
        hf.time.sleep = self._saved_sleep
        os.environ.pop(hf.API_KEY_ENV, None)

    def _inject(self, snapshot_item, bars_per_code):
        def fake(url, headers=None, params=None):
            if "snapshot" in url:
                return _envelope({"item": snapshot_item})
            if "historical-batch" in url:
                groups = [
                    {"thscode": code, "timestamp": 1, "item": bars}
                    for code, bars in bars_per_code.items()
                ]
                return _envelope({"interval": "1d", "adjust": None, "item": groups})
            return _envelope(None, code=404, message="unknown path")

        hf.GET_JSON = fake

    def test_full_flow(self):
        snapshot = [
            {"thscode": "000001.SH", "last_price": 3400.0, "prev_price": 3370.0,
             "price_change": 30.0, "price_change_ratio_pct": 0.89, "turnover": 6.0e11},
            {"thscode": "399001.SZ", "last_price": 14000.0, "prev_price": 13900.0,
             "price_change": 100.0, "price_change_ratio_pct": 0.72, "turnover": 5.0e11},
        ]
        # 基线：两市各 5 个非今日交易日，每日合计 9.5e11 → 量比 = 1.1e12 / 9.5e11 ≈ 1.158
        base = [{"date_ms": (i + 1) * 86400000, "close_price": 1.0,
                 "volume": 1.0, "turnover": 4.75e11} for i in range(5)]
        bars = {code: list(base) for code in ("000001.SH", "399001.SZ")}
        self._inject(snapshot, bars)

        result = hf.price_volume()
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["signal"], "看多")
        self.assertEqual(result["label"], "量价齐升")
        # 价 = (3400/3370-1 + 14000/13900-1)/2 * 100 ≈ +0.805%
        self.assertAlmostEqual(result["price_pct"], 0.805, places=2)
        self.assertAlmostEqual(result["vol_ratio"], 1.158, places=2)

    def test_missing_baseline_days_fails(self):
        snapshot = [
            {"thscode": "000001.SH", "last_price": 3400.0, "prev_price": 3370.0,
             "turnover": 6.0e11},
            {"thscode": "399001.SZ", "last_price": 14000.0, "prev_price": 13900.0,
             "turnover": 5.0e11},
        ]
        short = [{"date_ms": 86400000, "close_price": 1.0, "volume": 1.0,
                  "turnover": 4.75e11}]
        self._inject(snapshot, {c: list(short) for c in ("000001.SH", "399001.SZ")})
        result = hf.price_volume()
        self.assertFalse(result["ok"])
        self.assertIn("baseline", result["error"])

    def test_missing_index_fails(self):
        self._inject([{"thscode": "000001.SH", "last_price": 3400.0,
                       "prev_price": 3370.0, "turnover": 6.0e11}], {})
        result = hf.price_volume()
        self.assertFalse(result["ok"])
        self.assertIn("snapshot missing", result["error"])


class VerifyAndCliTest(unittest.TestCase):
    """自检与命令行：无 key 时如实报错、退出码非 0，不抛异常。"""

    def setUp(self):
        self._saved = os.environ.pop(hf.API_KEY_ENV, None)

    def tearDown(self):
        if self._saved is not None:
            os.environ[hf.API_KEY_ENV] = self._saved

    def test_verify_without_key(self):
        report = hf.verify()
        self.assertEqual(report["total"], 4)
        self.assertEqual(report["passed"], 0)      # key 项本身在无 key 时 ok=False
        self.assertFalse(report["checks"][0]["ok"])

    def test_main_json_exit_code(self):
        import contextlib
        import io
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = hf.main(["--check", "--json"])
        self.assertEqual(code, 1)
        self.assertIn("no key", buf.getvalue())


if __name__ == "__main__":
    unittest.main(verbosity=2)
