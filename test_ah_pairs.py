#!/usr/bin/env python3
"""ah_pairs（A+H 溢价看板）回归测试：三路取数夹具、溢价口径、缺数分类、缓存。

全部离线：替换 ``ah_pairs.GET_JSON`` / ``GET_TEXT`` 与 ``hithink_feeds.stock_quotes``
注入固定响应，不打真实行情。口径见 docs/ah_pairs.md。
"""
from __future__ import annotations

import os
import unittest
from unittest import mock

import ah_pairs as ap
import hithink_feeds


def _a_quotes(codes):
    """A 侧夹具：每只 A 股 6.00 元（昨收 5.93），涨 +1.18%。"""
    return {"ok": True, "source": "同花顺金融数据", "error": "",
            "quotes": {code: {"last": 6.0, "pct": 1.18, "prev": 5.93,
                              "volume": 100, "turnover": 200}
                       for code in codes}}


def _ulist_payload(pairs, last=5.0, prev=5.02, pct=-0.4):
    """H 侧东财 ulist 夹具：给定对全部返回。"""
    return {"code": 0, "data": {"diff": [
        {"f12": pair["h"].split(".")[0], "f13": 116, "f14": pair["name"] + "H",
         "f43": last, "f60": prev, "f170": pct}
        for pair in pairs
    ]}}


def _fx_payload(rate=0.92, prev=0.921):
    return {"code": 0, "data": {"f43": rate, "f58": "港币兑人民币中间价", "f60": prev}}


class AnalyzeTest(unittest.TestCase):
    """analyze()：溢价口径 / 缺数分类 / 汇率降级 / 腾讯兜底 / 全失败。"""

    def setUp(self):
        ap.clear_cache()
        self._saved_json = ap.GET_JSON
        self._saved_text = ap.GET_TEXT
        self._saved_stock = hithink_feeds.stock_quotes
        self._saved_enabled = hithink_feeds.is_enabled
        self._saved_env = os.environ.get(hithink_feeds.API_KEY_ENV)
        os.environ[hithink_feeds.API_KEY_ENV] = "test-key"
        hithink_feeds.is_enabled = lambda: True
        hithink_feeds.stock_quotes = _a_quotes

    def tearDown(self):
        ap.GET_JSON = self._saved_json
        ap.GET_TEXT = self._saved_text
        hithink_feeds.stock_quotes = self._saved_stock
        hithink_feeds.is_enabled = self._saved_enabled
        if self._saved_env is None:
            os.environ.pop(hithink_feeds.API_KEY_ENV, None)
        else:
            os.environ[hithink_feeds.API_KEY_ENV] = self._saved_env
        ap.clear_cache()

    def _wire(self, pairs=None, fx=True, fail_json=False):
        pairs = pairs if pairs is not None else list(ap.PAIRS)

        def fake_json(url, params=None):
            if fail_json:
                raise RuntimeError("network down")
            if "ulist" in url:
                return _ulist_payload(pairs)
            if "stock/get" in url and fx:
                return _fx_payload()
            return {"code": 0, "data": {}}

        ap.GET_JSON = fake_json
        ap.GET_TEXT = lambda url: (_ for _ in ()).throw(RuntimeError("no tencent"))

    def test_full_report(self):
        self._wire()
        report = ap.analyze(force=True)
        self.assertTrue(report["ok"], report.get("error"))
        self.assertEqual(report["stats"]["n"], 30)
        self.assertEqual(report["stats"]["pairs_total"], 30)
        self.assertEqual(report["stats"]["missing"], 0)
        self.assertEqual(report["sources"]["a"], "同花顺金融数据")
        self.assertEqual(report["sources"]["h"], "东方财富")
        self.assertEqual(report["fx"]["rate"], 0.92)
        # 溢价 = (6 − 5×0.92) / (5×0.92) × 100 = 30.43%
        row = report["rows"][0]
        self.assertEqual(row["name"], "工商银行")
        self.assertAlmostEqual(row["premium"], 30.43, places=2)
        self.assertAlmostEqual(row["h_cny"], 4.6, places=3)
        self.assertIsInstance(row["premium_prev"], float)
        self.assertIsInstance(row["premium_delta"], float)
        self.assertEqual(report["as_of"][:4], "2026")  # 日期前缀（年份即可，防时区抖动）
        # 排序：溢价降序
        premiums = [r["premium"] for r in report["rows"]]
        self.assertEqual(premiums, sorted(premiums, reverse=True))

    def test_fx_missing_keeps_rows_without_premium(self):
        self._wire(fx=False)
        report = ap.analyze(force=True)
        self.assertTrue(report["ok"])
        self.assertIsNone(report["fx"])
        self.assertEqual(report["stats"]["n"], 30)
        for row in report["rows"]:
            self.assertIsNone(row["premium"])
            self.assertIsNone(row["h_cny"])
        # 无可算溢价 → 不给中位/均值（不编数）
        self.assertNotIn("median", report["stats"])

    def test_partial_h_missing_categorized(self):
        self._wire(pairs=list(ap.PAIRS[:10]))   # 只有 10 对有 H 行情
        report = ap.analyze(force=True)
        stats = report["stats"]
        self.assertEqual(stats["n"], 10)
        self.assertEqual(stats["missing"], 20)
        self.assertEqual(stats["missing_h"], 20)
        self.assertEqual(stats["missing_a"], 0)
        self.assertEqual(stats["missing_both"], 0)
        self.assertEqual(len(report["missing_names"]), 20)

    def test_tencent_fallback_when_no_key(self):
        # 无 key → A 侧走腾讯批量（v_sh601398="1~工商银行~601398~6.05~5.93~..."）
        os.environ.pop(hithink_feeds.API_KEY_ENV, None)
        hithink_feeds.is_enabled = lambda: False
        rows = []
        for pair in ap.PAIRS:
            # 字段位与腾讯 A 股行情一致：[3]=现价 [4]=昨收 [32]=涨跌幅%
            fields = ["1", pair["name"], "x", "6.05", "5.93"] + ["0"] * 27 + ["1.18", "0.07"]
            rows.append(f'v_{pair["tx"]}="' + "~".join(fields) + '"')
        ap.GET_TEXT = lambda url: "\n".join(rows)

        def fake_json(url, params=None):
            if "ulist" in url:
                return _ulist_payload(list(ap.PAIRS))
            if "stock/get" in url:
                return _fx_payload()
            return {"code": 0, "data": {}}
        ap.GET_JSON = fake_json

        report = ap.analyze(force=True)
        self.assertTrue(report["ok"], report.get("error"))
        self.assertEqual(report["sources"]["a"], "腾讯证券")
        row = next(r for r in report["rows"] if r["name"] == "工商银行")
        self.assertAlmostEqual(row["a"], 6.05, places=2)
        self.assertAlmostEqual(row["a_pct"], 1.18, places=2)

    def test_all_feeds_fail_not_ok(self):
        hithink_feeds.stock_quotes = lambda codes: {"ok": False, "error": "boom"}
        self._wire(fail_json=True)
        ap.GET_TEXT = lambda url: ""
        report = ap.analyze(force=True)
        self.assertFalse(report["ok"])
        self.assertEqual(report["rows"], [])
        self.assertIn("error", report)

    def test_cache_reuses_result(self):
        self._wire()
        first = ap.analyze(force=True)
        # 缓存命中：取数函数换成会抛错的也不影响
        ap.GET_JSON = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("cache miss"))
        hithink_feeds.stock_quotes = lambda codes: (_ for _ in ()).throw(RuntimeError("cache miss"))
        second = ap.analyze()
        self.assertIs(second, first)
        # force 绕过缓存 → 重新取数会失败但不抛异常
        third = ap.analyze(force=True)
        self.assertFalse(third["ok"])


class DirectoryTest(unittest.TestCase):
    """30 对目录的结构约束：代码格式、唯一性、腾讯码映射。"""

    def test_pairs_shape(self):
        self.assertEqual(len(ap.PAIRS), 30)
        a_codes = [p["a"] for p in ap.PAIRS]
        h_codes = [p["h"] for p in ap.PAIRS]
        self.assertEqual(len(set(a_codes)), 30)
        self.assertEqual(len(set(h_codes)), 30)
        for pair in ap.PAIRS:
            self.assertRegex(pair["a"], r"^\d{6}\.(SH|SZ)$")
            self.assertRegex(pair["h"], r"^\d{5}\.HK$")
            self.assertRegex(pair["tx"], r"^(sh|sz)\d{6}$")
            self.assertTrue(pair["name"])


class CliTest(unittest.TestCase):
    def test_main_json_without_network(self):
        # 全失败环境下 CLI 退出码非 0 且输出错误原文，不抛异常。
        saved_json, saved_text = ap.GET_JSON, ap.GET_TEXT
        ap.GET_JSON = lambda *a, **k: {}
        ap.GET_TEXT = lambda url: ""
        ap.clear_cache()
        try:
            with mock.patch.object(hithink_feeds, "stock_quotes",
                                   return_value={"ok": False, "error": "x"}):
                import contextlib
                import io
                buf = io.StringIO()
                with contextlib.redirect_stdout(buf):
                    code = ap.main(["--json"])
            self.assertEqual(code, 1)
            self.assertIn('"ok": false', buf.getvalue())
        finally:
            ap.GET_JSON, ap.GET_TEXT = saved_json, saved_text
            ap.clear_cache()


if __name__ == "__main__":
    unittest.main(verbosity=2)
