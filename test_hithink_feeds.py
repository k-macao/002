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

    def test_hot_stocks_no_key(self):
        result = hf.hot_stocks()
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "no key")

    def test_limit_stats_no_key(self):
        result = hf.limit_stats()
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "no key")

    def test_topic_topics_no_key(self):
        result = hf.topic_topics()
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "no key")

    def test_stock_quotes_no_key(self):
        result = hf.stock_quotes(("600519.SH",))
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "no key")

    def test_valuations_no_key(self):
        result = hf.valuations()
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "no key")
        self.assertEqual(result["items"], [])

    def test_anomaly_no_key(self):
        result = hf.anomaly_counts()
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "no key")
        self.assertEqual(result["counts"], {})

    def test_dragon_tiger_no_key(self):
        result = hf.dragon_tiger()
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "no key")
        self.assertEqual(result["top"], [])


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


class HotListLimitTopicTest(unittest.TestCase):
    """热股榜 / 涨停池三连 / 热门专题：参数夹取、解析、partial 标注、子调用失败降级。"""

    def setUp(self):
        os.environ[hf.API_KEY_ENV] = "test-key"
        self._saved_get = hf.GET_JSON
        self._saved_sleep = hf.time.sleep
        hf.time.sleep = lambda _s: None
        self.seen = []

    def tearDown(self):
        hf.GET_JSON = self._saved_get
        hf.time.sleep = self._saved_sleep
        os.environ.pop(hf.API_KEY_ENV, None)

    def _router(self, up_items=None, up_total=0, down_total=0, break_total=0,
                fail_path=None, fail_code=1001):
        def fake(url, headers=None, params=None):
            self.seen.append((url, dict(params or {})))
            if fail_path and fail_path in url:
                return _envelope(None, code=fail_code, message="boom")
            if "hot-stock-list" in url:
                return _envelope({"timestamp": 1, "item": [
                    {"thscode": "603822.SH", "ticker": "603822", "name": "嘉澳环保",
                     "rank": 1, "heat": "1941909", "rank_change": None, "rank_trend": "up"},
                    {"thscode": "000001.SZ", "ticker": "000001", "name": "",
                     "rank": 2, "heat": "1", "rank_change": 0, "rank_trend": "flat"},
                ]})
            if "topic/hot-list" in url:
                return _envelope({"items": [
                    {"id": "1", "title": "专题A", "url": "u", "important_flag": 1,
                     "pinned_flag": 0, "pin_label": "", "propagation_chain": None,
                     "source_created_at": "2026-12-04 10:00:00"},
                    {"id": "2", "title": "  ", "url": "u2", "important_flag": 0,
                     "pinned_flag": 1, "pin_label": "置顶", "propagation_chain": "a->b",
                     "source_created_at": "2026-12-04 11:00:00"},
                ]})
            if "prices/snapshot" in url:
                codes = str((params or {}).get("thscodes") or "").split(",")
                return _envelope({"total": len(codes), "item": [
                    {"thscode": code, "ticker": code.split(".")[0],
                     "last_price": 6.0 + i, "price_change_ratio_pct": 1.5,
                     "prev_price": 5.9, "volume": 100, "turnover": 200}
                    for i, code in enumerate(codes) if code]})
            if "valuations/snapshot" in url:
                codes = str((params or {}).get("thscodes") or "").split(",")
                rows = []
                for i, code in enumerate(codes):
                    if not code:
                        continue
                    row = {"thscode": code, "ticker": code.split(".")[0],
                           "name": f"样本{i}", "pe_mrq": 20.0 + i, "ps_ttm": 3.0}
                    if i != 1:                       # 首只给全字段；次只缺 pe_ttm/pb（None 不补零）
                        row.update({"pe_ttm": 10.0 + i, "pb_mrq": 1.5})
                    rows.append(row)
                return _envelope({"timestamp": 1, "total": len(rows), "item": rows})
            if "anomaly-analysis-list" in url:
                return _envelope({"timestamp": 1, "item": [
                    {"stock_name": "贵州茅台", "analysis_content": "解读A",
                     "keyword_list": ["白酒"], "thscode": "600519.SH", "tag_name": "大涨"},
                    {"stock_name": "宁德时代", "analysis_content": "解读B",
                     "keyword_list": [], "thscode": "300750.SZ", "tag_name": "大涨"},
                    {"stock_name": "某股", "analysis_content": "解读C",
                     "keyword_list": [], "thscode": "000001.SZ", "tag_name": "快速拉升"},
                ]})
            if "dragon-tiger-list" in url:
                self.assertEqual((params or {}).get("board_type"), "all")
                return _envelope({"timestamp": 1, "board_type": "all",
                                  "trade_date": "2026-12-11", "count": 4,
                                  "stock_count": 4, "stock_items": [
                    {"thscode": "002407.SZ", "ticker": "002407", "name": "多氟多",
                     "change": 0.0999, "net_value": 1786253128.23, "net_rate": 0.119,
                     "hot_rank": 2, "buy_value": 2674755016.05,
                     "sell_value": 888501887.82, "limit_reason": "六氟磷酸锂涨价",
                     "range_days": 1},
                    {"thscode": "600519.SH", "ticker": "600519", "name": "贵州茅台",
                     "change": 0.02, "net_value": 500000000.0, "net_rate": 0.05,
                     "hot_rank": 9, "buy_value": 1e9, "sell_value": 5e8,
                     "limit_reason": "", "range_days": 3},
                    {"thscode": "000001.SZ", "ticker": "000001", "name": "平安银行",
                     "change": -0.03, "net_value": -200000000.0, "net_rate": -0.02,
                     "hot_rank": 30, "buy_value": 1e8, "sell_value": 3e8,
                     "limit_reason": "异动", "range_days": 1},
                    {"thscode": "600000.SH", "ticker": "600000", "name": "浦发银行",
                     "change": 0.01, "net_value": 0.0, "net_rate": 0.0,
                     "hot_rank": 50, "buy_value": 0.0, "sell_value": 0.0,
                     "limit_reason": "", "range_days": 1},
                ], "hot_money_items": []})
            if "limit-up-pool" in url:
                return _envelope({"timestamp": 1,
                                  "pagination": {"total": up_total, "pages": 1,
                                                 "size": 200, "page": 1},
                                  "item": list(up_items or [])})
            if "limit-down-pool" in url:
                return _envelope({"pagination": {"total": down_total, "pages": 1,
                                                 "size": 1, "page": 1}, "item": []})
            if "limit-break-pool" in url:
                return _envelope({"pagination": {"total": break_total, "pages": 1,
                                                 "size": 1, "page": 1}, "item": []})
            return _envelope(None, code=404, message="unknown path")
        hf.GET_JSON = fake

    def test_hot_stocks_parses_and_clamps(self):
        self._router()
        result = hf.hot_stocks(period="weekly", limit=999)
        self.assertTrue(result["ok"], result.get("error"))
        _, params = self.seen[0]
        self.assertEqual(params["period"], "day")     # 非法 period 归一为 day
        self.assertEqual(params["limit"], 100)        # 夹取上限
        items = result["items"]
        self.assertEqual(len(items), 1)               # 空名条目剔除
        self.assertEqual(items[0]["name"], "嘉澳环保")
        self.assertEqual(items[0]["heat"], "1941909")  # 上游原始字符串
        self.assertIsNone(items[0]["rank_change"])
        self.assertEqual(items[0]["rank_trend"], "up")

    def test_topic_topics_parses_and_clamps(self):
        self._router()
        result = hf.topic_topics(limit=0)
        self.assertTrue(result["ok"], result.get("error"))
        _, params = self.seen[0]
        self.assertEqual(params["limit"], 1)          # 夹取下限
        items = result["items"]
        self.assertEqual(len(items), 1)               # 空标题剔除
        self.assertEqual(items[0]["title"], "专题A")
        self.assertIsNone(items[0]["propagation_chain"])
        self.assertEqual(items[0]["important_flag"], 1)

    def test_limit_stats_full(self):
        up_items = [
            {"continue_day_cnt": 5, "limit_up_reason": "存储芯片"},
            {"continue_day_cnt": 2, "limit_up_reason": "机器人"},
            {"continue_day_cnt": 2, "limit_up_reason": "存储芯片"},
            {"continue_day_cnt": 1, "limit_up_reason": None},
            {"continue_day_cnt": 1, "limit_up_reason": ""},
        ]
        self._router(up_items=up_items, up_total=4, down_total=1, break_total=2)
        result = hf.limit_stats()
        self.assertTrue(result["ok"], result.get("error"))
        self.assertEqual(result["up"], 4)
        self.assertEqual(result["down"], 1)
        self.assertEqual(result["broken"], 2)
        self.assertEqual(result["max_streak"], 5)
        self.assertFalse(result["partial"])
        # 归因：null/空串不计；计数倒序，Top4
        self.assertEqual(result["reasons"],
                         [{"reason": "存储芯片", "count": 2},
                          {"reason": "机器人", "count": 1}])
        # 三个子端点各打一次
        urls = [u for u, _ in self.seen]
        self.assertEqual(len(urls), 3)
        self.assertTrue(any("limit-up-pool" in u for u in urls))
        self.assertTrue(any("limit-down-pool" in u for u in urls))
        self.assertTrue(any("limit-break-pool" in u for u in urls))

    def test_limit_stats_partial_flag(self):
        up_items = [
            {"continue_day_cnt": 3, "limit_up_reason": "AI"},
            {"continue_day_cnt": 2, "limit_up_reason": "AI"},
        ]
        self._router(up_items=up_items, up_total=250)
        result = hf.limit_stats()
        self.assertTrue(result["ok"], result.get("error"))
        self.assertEqual(result["up"], 250)           # 计数用服务端 total
        self.assertTrue(result["partial"])            # 归因/连板仅首页样本
        self.assertEqual(result["max_streak"], 3)

    def test_stock_quotes_chunks_and_parses(self):
        # 30 个代码 → 3 块 × 10（契约未声明批量上限，按 10 个/块分块）
        codes = [f"60{i:04d}.SH" for i in range(30)]
        self._router()
        result = hf.stock_quotes(codes)
        self.assertTrue(result["ok"], result.get("error"))
        self.assertEqual(len(result["quotes"]), 30)
        snapshot_calls = [p for u, p in self.seen if "prices/snapshot" in u]
        self.assertEqual(len(snapshot_calls), 3)
        for params in snapshot_calls:
            self.assertLessEqual(len(params["thscodes"].split(",")), 10)
        quote = result["quotes"]["600000.SH"]
        self.assertEqual(quote["last"], 6.0)
        self.assertEqual(quote["pct"], 1.5)

    def test_stock_quotes_empty_and_failure(self):
        self.assertEqual(hf.stock_quotes([])["error"], "no codes")
        self._router(fail_path="prices/snapshot", fail_code=1001)
        result = hf.stock_quotes(("600519.SH",))
        self.assertFalse(result["ok"])
        self.assertEqual(result["code"], 1001)

    def test_valuations_parses_and_none_not_filled(self):
        self._router()
        result = hf.valuations(("600519.SH", "000001.SZ", "300750.SZ"))
        self.assertTrue(result["ok"], result.get("error"))
        self.assertEqual(len(result["items"]), 3)
        first = result["items"][0]
        self.assertEqual(first["pe_ttm"], 10.0)
        self.assertEqual(first["pb_mrq"], 1.5)
        self.assertEqual(first["ps_ttm"], 3.0)
        # 次只缺 pe_ttm / pb_mrq → None 透传，不补零
        self.assertIsNone(result["items"][1].get("pe_ttm"))
        self.assertIsNone(result["items"][1].get("pb_mrq"))
        # 请求夹取：篮子默认 30 只只发一次（上限 100/次）
        self._router()
        self.seen.clear()
        result = hf.valuations()
        self.assertTrue(result["ok"])
        self.assertEqual(len(result["items"]), 30)
        self.assertEqual(len([p for u, p in self.seen if "valuations/snapshot" in u]), 1)

    def test_valuations_limits_and_failure(self):
        self.assertEqual(hf.valuations(())["error"], "no codes")
        over = [f"60{i:04d}.SH" for i in range(101)]
        self.assertEqual(hf.valuations(over)["error"], "over 100 codes")
        self._router(fail_path="valuations/snapshot", fail_code=1003)
        result = hf.valuations(("600519.SH",))
        self.assertFalse(result["ok"])
        self.assertEqual(result["code"], 1003)

    def test_anomaly_counts_parses(self):
        self._router()
        result = hf.anomaly_counts()
        self.assertTrue(result["ok"], result.get("error"))
        self.assertEqual(result["counts"], {"大涨": 2, "快速拉升": 1})
        self.assertEqual(result["total"], 3)
        # 请求带非涨跌停四类标签（涨停/跌停去重口径）
        self.assertIn("SHARP_RISE", self.seen[-1][1]["tag_codes"])
        self.assertNotIn("LIMIT_UP", self.seen[-1][1]["tag_codes"])
        self._router(fail_path="anomaly-analysis-list", fail_code=3002)
        result = hf.anomaly_counts()
        self.assertFalse(result["ok"])
        self.assertEqual(result["code"], 3002)

    def test_dragon_tiger_ranks_by_net_buy(self):
        self._router()
        result = hf.dragon_tiger()
        self.assertTrue(result["ok"], result.get("error"))
        self.assertEqual(result["trade_date"], "2026-12-11")
        self.assertEqual(result["stock_count"], 4)
        # 按净买入降序（资金佐证取正净买）；亿元换算 = 纯算术
        self.assertEqual([t["name"] for t in result["top"]],
                         ["多氟多", "贵州茅台", "浦发银行", "平安银行"])  # 0 > 负净买
        self.assertEqual(result["top"][0]["net_yi"], 17.9)
        self.assertEqual(result["top"][0]["reason"], "六氟磷酸锂涨价")
        self.assertEqual(result["top"][0]["change_pct"], 9.99)
        # 非法 board_type 归一为 all
        self._router()
        hf.dragon_tiger(board_type="bogus")
        self.assertEqual(self.seen[-1][1]["board_type"], "all")
        self._router(fail_path="dragon-tiger-list", fail_code=1002)
        result = hf.dragon_tiger()
        self.assertFalse(result["ok"])
        self.assertEqual(result["code"], 1002)

    def test_limit_stats_subcall_failure_degrades(self):
        self._router(fail_path="limit-down-pool", fail_code=1001)
        result = hf.limit_stats()
        self.assertFalse(result["ok"])
        self.assertEqual(result["code"], 1001)
        self.assertIn("boom", result["error"])


class VerifyAndCliTest(unittest.TestCase):
    """自检与命令行：无 key 时如实报错、退出码非 0，不抛异常。"""

    def setUp(self):
        self._saved = os.environ.pop(hf.API_KEY_ENV, None)

    def tearDown(self):
        if self._saved is not None:
            os.environ[hf.API_KEY_ENV] = self._saved

    def test_verify_without_key(self):
        report = hf.verify()
        self.assertEqual(report["total"], 11)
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
