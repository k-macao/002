"""新浪财经 MCP 市场透视（sina_mcp_feeds）测试——载荷样本来自 2026-12-13 探针实测。"""
import json
import os
import unittest

import sina_mcp_feeds as m

CN = ('结果：var hq_str_zdp_updown="4674043,2026-12-11,42,51,70,775,2021,'
      '186,1676,704,81,43,7,15:01:05";\n  结果组成定义：{...}')
US = ('{"code":0,"message":"","result":{"data":{"down_0_2":1396,"down_10":251,'
      '"down_2_5":855,"down_5_7":233,"down_7_10":204,"fall":"2939","ping":"868",'
      '"rise":"2803","time":"Dec 11 07:09PM EST","up_0_2":1495,"up_10":203,'
      '"up_2_5":796,"up_5_7":191,"up_7_10":118},"status":{"code":0}}}')
HK = ('{"result":{"data":[{"name":"MINIMAX-W","percent":22.103,"pv":"447",'
      '"symbol":"00100"},{"name":"腾讯控股","percent":-0.6296,"pv":"271",'
      '"symbol":"00700"}],"status":{"code":0,"msg":""}}}')
CNHOT = ('{"result":{"data":[{"market":"cn","name":"九阳股份",'
         '"news":{"title":"下周一停牌","url":"https://y"},"pv":"4346",'
         '"symbol":"sz002242"},{"name":"中际旭创","pv":"4150",'
         '"symbol":"sz300308"}],"status":{"code":0}}}')
EV = ('{"result":{"data":[{"date":"2026-12-12","value":[{"content":"撤销退市",'
      '"name":"*ST南置","symbol":"sz002305","title":"停复牌"},'
      '{"name":"晶华微","title":"停复牌","symbol":"sh688130"}]},'
      '{"date":"2026-12-11","value":[]}],"status":{"code":0}}}')
RT = ('{"data":[{"level":"C","level_descrip":"合格","year_span":"2025"},'
      '{"level":"B","level_descrip":"良好","year_span":"2024"},'
      '{"level":"A","level_descrip":"优秀","year_span":"2023"}],'
      '"status":{"code":0,"msg":"success"}}')
FLOW = ('{"result":{"data":[{"amount":4696212623.174,"date":"2026-12-11",'
        '"r0_in":342576482.6384,"r0_out":258169442.3145,'
        '"r1_in":187784000.972,"r1_out":189035847.695,'
        '"r2_in":1114293598.8705,"r2_out":1096499292.4602,'
        '"r3_in":749260146.2643,"r3_out":758593811.9592,'
        '"symbol":"AAPL","time":"16:00:00","transcnt":423817}],'
        '"status":{"code":0}}}')

def kline_payload(n=140):
    """倒序日K（近 n 个交易日，跳过周末），结构与探针实测一致。"""
    import datetime
    bars = []
    day = datetime.date(2026, 12, 11)
    while len(bars) < n:
        if day.weekday() < 5:
            bars.append({"day": day.isoformat(),
                         "close": f"{10 + len(bars) * 0.01:.3f}",
                         "volume": str(1000 + len(bars) * 10),
                         "open": "10.0", "high": "10.1", "low": "9.9",
                         "amount": "100000"})
        day -= datetime.timedelta(days=1)
    return json.dumps({"code": 0, "data": bars})   # 倒序（新→旧）


def em_kline_payload(n=140):
    """东方财富公开日K载荷（升序 klines 串），与 _parse_em_kline 契约一致。"""
    import datetime
    days = []
    day = datetime.date(2026, 12, 30)
    while len(days) < n:
        if day.weekday() < 5:
            days.append(day.isoformat())
        day -= datetime.timedelta(days=1)
    days.reverse()
    klines = [f"{d},10.0,{10 + i * 0.01:.2f},10.5,9.5,{1000 + i * 10},100000,1,0.1,0.1,1"
              for i, d in enumerate(days)]
    return {"data": {"klines": klines}}


def tx_kline_payload(code, n=140):
    """腾讯公开日K载荷（qfqday 行），与 _parse_tx_kline 契约一致。"""
    import datetime
    days = []
    day = datetime.date(2026, 12, 30)
    while len(days) < n:
        if day.weekday() < 5:
            days.append(day.isoformat())
        day -= datetime.timedelta(days=1)
    days.reverse()
    rows = [[d, "10.0", f"{10 + i * 0.01:.2f}", "10.5", "9.5", str(1000 + i * 10)]
            for i, d in enumerate(days)]
    return {"data": {code: {"qfqday": rows}}}


def make_get_json():
    """公开源兜底注入桩：不打网络，恒返回满额日K。"""
    calls = []

    def fake(url, params=None, timeout=6.0):
        calls.append((url, dict(params or {})))
        return em_kline_payload()
    fake.calls = calls
    return fake


TABLE = {"cnMarketUpdownDistribution": CN, "usMarketStatisticsUpdown": US,
         "hkStockHotBoard": HK, "globalStockHotBoard": CNHOT,
         "globalStockMajorEvents": EV, "cnStockRatingHistory": RT,
         "usTradingFundFlow1Day": FLOW,
         "globalStockKlineDaily": kline_payload()}


def make_post(fail_tools=()):
    """构造注入的 POST：initialize 回会话头，tools/call 按表回放。"""
    calls = []

    def fake(url, headers, data, timeout=20.0):
        calls.append((data, dict(headers)))
        method = data.get("method")
        if method == "initialize":
            return 200, {"mcp-session-id": "sess-abc"}, \
                '{"jsonrpc":"2.0","id":1,"result":{"protocolVersion":"2024-11-05"}}'
        if method == "notifications/initialized":
            return 202, {}, ""
        name = data["params"]["name"]
        if name in fail_tools:
            text = '{"data":[],"status":{"code":-1,"msg":"validation"}}'
        else:
            text = TABLE[name]
        return 200, {}, json.dumps(
            {"jsonrpc": "2.0", "id": data.get("id"),
             "result": {"content": [{"type": "text", "text": text}]}})
    fake.calls = calls
    return fake


class ParseTest(unittest.TestCase):
    def test_cn_breadth(self):
        cb = m._group_cn_breadth(CN)
        self.assertEqual((cb["up"], cb["flat"], cb["down"], cb["total"]),
                         (2959, 186, 2511, 5656))
        self.assertEqual(cb["up_extreme"], 42)
        self.assertEqual(cb["down_extreme"], 7)
        self.assertEqual(cb["date"], "2026-12-11")
        self.assertEqual(len(cb["buckets"]), 11)

    def test_cn_breadth_missing_raises(self):
        with self.assertRaises(m._McpError):
            m._group_cn_breadth("no payload")

    def test_us_breadth(self):
        ub = m._group_us_breadth(US)
        self.assertEqual((ub["rise"], ub["ping"], ub["fall"]),
                         (2803, 868, 2939))
        self.assertEqual(ub["up_extreme"], 203)

    def test_hot_pct_and_pv(self):
        hk = m._group_hot(HK, key_pct=True)
        self.assertEqual(hk[0]["name"], "MINIMAX-W")
        self.assertEqual(hk[0]["pct"], 22.1)
        ch = m._group_hot(CNHOT, key_pct=False)
        self.assertEqual(ch[0]["pv"], 4346)
        self.assertEqual(ch[0]["title"], "下周一停牌")

    def test_events_latest_group(self):
        ev = m._group_events(EV)
        self.assertEqual(ev["date"], "2026-12-12")
        self.assertEqual(len(ev["items"]), 2)
        self.assertEqual(ev["items"][0]["name"], "*ST南置")

    def test_rating(self):
        rt = m._group_rating(RT)
        self.assertEqual(rt["years"][0],
                         {"year": "2025", "level": "C", "descrip": "合格"})
        self.assertEqual(len(rt["years"]), 3)

    def test_us_flow_net_is_self_consistent(self):
        uf = m._group_us_flow(FLOW)
        expected = (342576482.6384 + 187784000.972 + 1114293598.8705 +
                    749260146.2643) - (258169442.3145 + 189035847.695 +
                                       1096499292.4602 + 758593811.9592)
        self.assertAlmostEqual(uf["net"], expected, places=6)
        self.assertEqual(uf["transcnt"], 423817)
        self.assertEqual(uf["date"], "2026-12-11")


class KlinePeriodTest(unittest.TestCase):
    """日K解析与周/月/季聚合（A+H 量价核心）。"""

    def test_parse_kline_sorts_ascending(self):
        bars = m._parse_kline(kline_payload(30))
        self.assertEqual(len(bars), 30)
        days = [b["day"] for b in bars]
        self.assertEqual(days, sorted(days))
        self.assertIsInstance(bars[0]["close"], float)

    def test_parse_kline_errors(self):
        with self.assertRaises(m._McpError):
            m._parse_kline('{"code":500,"data":[]}')
        with self.assertRaises(m._McpError):
            m._parse_kline('{"code":0,"data":[]}')

    def test_bucket_keys(self):
        self.assertEqual(m._bucket("2026-12-11", "month"), "2026-12")
        self.assertEqual(m._bucket("2026-12-11", "quarter"), "2026-Q4")
        self.assertEqual(m._bucket("2026-03-05", "quarter"), "2026-Q1")
        week = m._bucket("2026-12-11", "week")
        self.assertTrue(week.startswith("2026-W"))

    def test_period_metric_pct_and_avg_volume(self):
        import datetime
        bars = []
        day = datetime.date(2026, 9, 7)          # 周一，连续两周
        while day <= datetime.date(2026, 9, 18):
            if day.weekday() < 5:
                week = 0 if day < datetime.date(2026, 9, 14) else 1
                bars.append({"day": day.isoformat(),
                             "close": 100.0 + week * 10,
                             "volume": 1000.0 + week * 1000.0})
            day += datetime.timedelta(days=1)
        metric = m._period_metric(bars, "week")
        self.assertIsNotNone(metric)
        # 涨跌：110/100 - 1 = +10%（本周期五根全 110，上周期全 100）
        self.assertAlmostEqual(metric["pct"], 10.0, places=6)
        # 量变：日均 2000 / 1000 - 1 = +100%
        self.assertAlmostEqual(metric["vol_pct"], 100.0, places=6)
        self.assertEqual(metric["bars"], 5)
        self.assertEqual(metric["prev_bars"], 5)

    def test_period_metric_insufficient_returns_none(self):
        bars = [{"day": "2026-12-08", "close": 1.0, "volume": 10.0},
                {"day": "2026-12-09", "close": 2.0, "volume": 10.0}]
        for gran in ("week", "month", "quarter"):
            self.assertIsNone(m._period_metric(bars, gran))

    def test_full_kline_three_periods(self):
        bars = m._parse_kline(kline_payload(140))     # 约两季度
        for gran in ("week", "month", "quarter"):
            metric = m._period_metric(bars, gran)
            self.assertIsNotNone(metric, gran)
            self.assertIn("pct", metric)
            self.assertIn("vol_pct", metric)
            self.assertTrue(metric["period"])


class OverviewTest(unittest.TestCase):
    def setUp(self):
        m.clear_cache()
        self._orig = m.POST_JSON
        self._orig_get = m.GET_JSON
        os.environ.pop(m.TOKEN_ENV, None)
        os.environ.pop(m.RATING_SYMBOL_ENV, None)
        os.environ.pop(m.USFLOW_SYMBOL_ENV, None)
        # 默认关公开源兜底：失败模式用例保持离线确定性；兜底用例单独开启并注入桩
        os.environ[m.PUBLIC_FALLBACK_ENV] = "0"

    def tearDown(self):
        m.POST_JSON = self._orig
        m.GET_JSON = self._orig_get
        m.clear_cache()
        os.environ.pop(m.TOKEN_ENV, None)
        os.environ.pop(m.RATING_SYMBOL_ENV, None)
        os.environ.pop(m.USFLOW_SYMBOL_ENV, None)
        os.environ.pop(m.PUBLIC_FALLBACK_ENV, None)

    def test_ok_all_groups_and_session(self):
        fake = make_post()
        m.POST_JSON = fake
        os.environ[m.TOKEN_ENV] = "t" * 32
        report = m.overview()
        self.assertTrue(report["ok"], report)
        self.assertEqual(report["n"], 8)          # 七红圈组 + A+H 量价
        self.assertEqual(report["via"], "mcp")
        self.assertTrue(report["pulled_at"])
        # 鉴权字段 X-Auth-Token（非 Bearer）；initialize 不带会话，其后必带
        methods = [(d.get("method"), h) for d, h in fake.calls]
        self.assertEqual(methods[0][1]["X-Auth-Token"], "t" * 32)
        self.assertNotIn("Mcp-Session-Id", methods[0][1])
        for method, headers in methods[1:]:
            self.assertEqual(headers.get("Mcp-Session-Id"), "sess-abc")
            self.assertEqual(headers["X-Auth-Token"], "t" * 32)
        # 实测 schema 参数
        by_tool = {d["params"]["name"]: d["params"]["arguments"]
                   for d, _ in fake.calls if d.get("method") == "tools/call"}
        self.assertEqual(by_tool["globalStockHotBoard"],
                         {"type": "d", "num": "10"})
        self.assertEqual(by_tool["cnStockRatingHistory"]["symbol"], "sz000002")
        self.assertEqual(by_tool["usTradingFundFlow1Day"], {"symbol": "AAPL"})
        self.assertEqual(by_tool["globalStockMajorEvents"],
                         {"market": "0", "symbols": "", "pageSize": "10"})
        # 组内容与 symbol 注入
        self.assertEqual(report["cn_breadth"]["up"], 2959)
        self.assertEqual(report["rating"]["symbol"], "sz000002")
        self.assertEqual(report["us_flow"]["symbol"], "AAPL")
        # A+H 量价：30 对 × A/H 双侧 × 三周期
        import ah_pairs
        ah = report["ah_vp"]
        self.assertEqual(ah["n_pairs"], 30)
        self.assertEqual(ah["complete_pairs"], 30)
        self.assertEqual(ah["sina_sides"], 60)
        self.assertEqual(report["fetch_used"], 67)
        self.assertEqual(ah["periods"], ["week", "month", "quarter"])
        names = [p["name"] for p in ah["pairs"]]
        self.assertEqual(names, [p["name"] for p in ah_pairs.PAIRS])
        self.assertEqual(len({p[side]["symbol"] for p in ah["pairs"] for side in ("a", "h")}), 60)
        self.assertEqual(ah["ai"]["ranked"], 30)
        for pair in ah["pairs"]:
            catalog = next(p for p in ah_pairs.PAIRS if p["name"] == pair["name"])
            self.assertEqual(pair["codes"], {"a": catalog["a"], "h": catalog["h"]})
            self.assertIn("summary", pair["ai"])
            self.assertIn("risk", pair["ai"])
            for side in ("a", "h"):
                data = pair[side]
                self.assertTrue(data["symbol"])
                self.assertTrue(data["as_of"])
                for gran in ("week", "month", "quarter"):
                    metric = data.get(gran)
                    if metric is not None:
                        self.assertIn("pct", metric)
                        self.assertIn("vol_pct", metric)

    def test_no_token_fails_fast(self):
        m.POST_JSON = make_post()
        report = m.overview()
        self.assertFalse(report["ok"])
        self.assertEqual(report["error"], "no token")
        self.assertEqual(report["n"], 0)

    def test_partial_group_degrade(self):
        m.POST_JSON = make_post(fail_tools=("cnStockRatingHistory",))
        os.environ[m.TOKEN_ENV] = "t" * 32
        report = m.overview()
        self.assertTrue(report["ok"])
        # 七红圈组中 rating 失败 = 6，+ A+H 量价组 = 7
        self.assertEqual(report["n"], 7)
        self.assertNotIn("rating", report)
        self.assertIn("rating", report["errors"])
        self.assertIn("cn_breadth", report)

    def test_kline_fail_degrades_ah_only(self):
        def fake(url, headers, data, timeout=20.0):
            if data.get("method") == "tools/call" and \
                    data["params"]["name"] == "globalStockKlineDaily":
                return 200, {}, json.dumps(
                    {"jsonrpc": "2.0", "id": 1, "result": {"content": [
                        {"type": "text",
                         "text": '{"code":500,"data":[]}'}]}})
            return make_post()(url, headers, data, timeout)
        m.POST_JSON = fake
        os.environ[m.TOKEN_ENV] = "t" * 32
        report = m.overview()
        self.assertTrue(report["ok"])             # 其余七组照常
        self.assertNotIn("ah_vp", report)
        self.assertIn("ah_vp", report["errors"])

    def test_no_token_public_fallback_recovers_ah(self):
        """无 token（会话快败）+ 公开源兜底开 → 量价 30 对经东财公开日K恢复，
        市场透视七组如实缺席，session 原因进 errors（不再整报静默失败）。"""
        os.environ[m.PUBLIC_FALLBACK_ENV] = "1"
        fake_get = make_get_json()
        m.GET_JSON = fake_get
        m.POST_JSON = make_post()          # 无 token 时不应被调用到
        report = m.overview()
        self.assertTrue(report["ok"], report)
        self.assertEqual(report["n"], 1)   # 仅 ah_vp 一组存活
        self.assertNotIn("cn_breadth", report)
        self.assertEqual(report["errors"].get("session"), "no token")
        ah = report["ah_vp"]
        self.assertEqual(ah["n_pairs"], 30)
        self.assertEqual(ah["complete_pairs"], 30)
        self.assertEqual(ah["public_sides"], 60)
        self.assertEqual(ah["sina_sides"], 0)
        for pair in ah["pairs"]:
            for side in ("a", "h"):
                self.assertEqual(pair[side]["source"], "东方财富")
                self.assertEqual(pair[side]["adjustment"], "qfq")
                self.assertTrue(pair[side]["week"])
        self.assertEqual(len(fake_get.calls), 60)

    def test_public_fallback_tencent_when_eastmoney_down(self):
        """东财公开日K全失败（Actions 出口常见）→ 腾讯公开日K补齐量价 30 对。"""
        os.environ[m.PUBLIC_FALLBACK_ENV] = "1"
        seen = []

        def fake_get(url, params=None, timeout=6.0):
            seen.append(url)
            if "push2his" in url:
                raise RuntimeError("em unreachable")
            code = str((params or {}).get("param") or "").split(",")[0]
            return tx_kline_payload(code)

        m.GET_JSON = fake_get
        m.POST_JSON = make_post()          # 无 token 时不应被调用到
        report = m.overview()
        self.assertTrue(report["ok"], report)
        ah = report["ah_vp"]
        self.assertEqual(ah["n_pairs"], 30)
        self.assertEqual(ah["complete_pairs"], 30)
        self.assertEqual(ah["public_sides"], 60)
        self.assertEqual(ah["sina_sides"], 0)
        for pair in ah["pairs"]:
            for side in ("a", "h"):
                self.assertEqual(pair[side]["source"], "腾讯财经")
                self.assertTrue(pair[side]["week"])
        self.assertTrue(any("push2his" in u for u in seen))   # 东财先试、失败再换腾讯

    def test_kline_tool_fail_public_fallback_fills(self):
        """MCP 日K工具全失败但会话在 → 公开源逐侧补齐，量价组不缺席。"""
        os.environ[m.PUBLIC_FALLBACK_ENV] = "1"
        m.GET_JSON = make_get_json()
        fake = make_post(fail_tools=("globalStockKlineDaily",))
        m.POST_JSON = fake
        os.environ[m.TOKEN_ENV] = "t" * 32
        report = m.overview()
        self.assertTrue(report["ok"], report)
        ah = report["ah_vp"]
        self.assertEqual(ah["public_sides"], 60)
        self.assertEqual(ah["sina_sides"], 0)
        self.assertEqual(ah["complete_pairs"], 30)

    def test_real_http_get_json_builds_url_and_parses(self):
        """回归：真实 _http_get_json（非注入桩）必须能拼参数并解析响应。

        2026-12-31 生产事故：_http_get_json 用 urlencode 却未 import，公开源
        兜底每侧抛 NameError、量价 30 对整卡缺席；既有兜底用例全程桩 GET_JSON
        故未检出。此用例只桩 urlopen，走真实 _http_get_json/_fetch_public_side。
        """
        import json as _json

        payload = em_kline_payload(140)
        seen = {}

        class _Resp:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self):
                return _json.dumps(payload).encode("utf-8")

        def fake_urlopen(req, timeout=None):
            seen["url"] = req.full_url
            return _Resp()

        orig_urlopen = m.urlopen
        try:
            m.urlopen = fake_urlopen
            data = m._http_get_json(m.EM_KLINE_URL,
                                    {"secid": "116.01398", "klt": 101})
            m.GET_JSON = m._http_get_json
            side = m._fetch_public_side({"tx": "sh601398", "h": "01398.HK"}, "h")
        finally:
            m.urlopen = orig_urlopen
            m.GET_JSON = self._orig_get
        self.assertIn("secid=116.01398", seen["url"])
        self.assertIn("klt=101", seen["url"])
        self.assertEqual(len(((data.get("data") or {}).get("klines") or [])), 140)
        self.assertEqual(side["source"], "东方财富")
        self.assertEqual(side["symbol"], "01398")
        self.assertTrue(side["week"] and side["month"] and side["quarter"])
        self.assertIn("secid=116.01398", seen["url"])

    def test_parse_em_kline_and_secid(self):
        bars = m._parse_em_kline(em_kline_payload(10))
        self.assertEqual(len(bars), 10)
        self.assertEqual([b["day"] for b in bars], sorted(b["day"] for b in bars))
        self.assertLess(bars[0]["close"], bars[-1]["close"])
        self.assertEqual(m._em_secid({"tx": "sh601398"}, "a"), "1.601398")
        self.assertEqual(m._em_secid({"tx": "sz002594"}, "a"), "0.002594")
        self.assertEqual(m._em_secid({"h": "01398.HK"}, "h"), "116.01398")
        with self.assertRaises(m._McpError):
            m._parse_em_kline({"data": {"klines": []}})

    def test_all_groups_fail(self):
        m.POST_JSON = make_post(fail_tools=tuple(TABLE))
        os.environ[m.TOKEN_ENV] = "t" * 32
        report = m.overview()
        self.assertFalse(report["ok"])
        self.assertEqual(report["n"], 0)
        self.assertTrue(report["error"])

    def test_cache(self):
        fake = make_post()
        m.POST_JSON = fake
        os.environ[m.TOKEN_ENV] = "t" * 32
        first = m.overview_report()
        calls_before = len(fake.calls)
        second = m.overview_report()
        self.assertIs(first, second)
        self.assertEqual(len(fake.calls), calls_before)

    def test_symbol_env_override(self):
        m.POST_JSON = make_post()
        os.environ[m.TOKEN_ENV] = "t" * 32
        os.environ[m.RATING_SYMBOL_ENV] = "sh600519"
        os.environ[m.USFLOW_SYMBOL_ENV] = "TSLA"
        report = m.overview()
        self.assertEqual(report["rating"]["symbol"], "sh600519")
        self.assertEqual(report["us_flow"]["symbol"], "TSLA")

    def test_cli(self):
        m.POST_JSON = make_post()
        os.environ[m.TOKEN_ENV] = "t" * 32
        self.assertEqual(m.main(["--check"]), 0)
        os.environ.pop(m.TOKEN_ENV)
        m.clear_cache()
        self.assertEqual(m.main(["--check"]), 1)
        self.assertEqual(m.main([]), 0)


class AdapterRegistryTest(unittest.TestCase):
    """sina_adapter：注册表自校验 + 显示配置（alpha-lab MetricConfig 契约）。"""

    def test_validate_and_orders(self):
        import sina_adapter as sa
        sa.ADAPTER.validate()                      # 缺字段/重复键即抛
        keys = [spec.key for spec in sa.ADAPTER.specs]
        self.assertEqual(keys, ["cn_breadth", "us_breadth", "hk_hot", "cn_hot",
                                "events", "rating", "us_flow", "ah_vp"])
        self.assertEqual([s.key for s in sa.ADAPTER.card_specs("mcp")],
                         ["cn_breadth", "us_breadth", "cn_hot", "hk_hot",
                          "events", "rating", "us_flow"])
        self.assertEqual([s.key for s in sa.ADAPTER.multi_specs()], ["ah_vp"])

    def test_display_config_byte_anchors(self):
        """显示内容结构化：标签/模板/精度逐字节 = 上线版硬编码。"""
        import sina_adapter as sa
        dc = sa.ADAPTER.display_config()
        self.assertEqual(dc["cn_breadth"]["label"], "A股涨跌")
        self.assertEqual(dc["us_breadth"]["label"], "美股涨跌")
        self.assertEqual(dc["cn_hot"]["label"], "A股热搜·热度")
        self.assertEqual(dc["hk_hot"]["label"], "港股热度")
        self.assertEqual(dc["events"]["label"], "重大事项")
        self.assertEqual(dc["rating"]["label"], "信披考评")
        self.assertEqual(dc["us_flow"]["label"], "美股资金")
        self.assertEqual(dc["ah_vp"]["label"], "A+H 量价")
        self.assertEqual(dc["cn_breadth"]["templates"]["row"],
                         "上涨{up} · 平盘{flat} · 下跌{down}"
                         "（共{total} · {date}）")
        self.assertEqual(dc["cn_breadth"]["templates"]["extreme"],
                         " · ≥10%区间{up_extreme}家 / ≤-10%区间{down_extreme}家")
        self.assertEqual(dc["us_breadth"]["templates"]["row"],
                         "涨{rise} · 平{ping} · 跌{fall}（{time}）")
        self.assertEqual(dc["ah_vp"]["metrics"]["pct"]["decimals"], 2)
        self.assertEqual(dc["cn_breadth"]["metrics"]["up"]["unit"], "家")
        self.assertEqual({p["key"]: p["level"] for p in dc["periods"]},
                         {"week": 0, "month": 1, "quarter": 2})
        self.assertEqual(dc["sides"], [{"key": "a", "label": "A"},
                                       {"key": "h", "label": "H"}])
        # 档位收敛：level0 周必保、1 加月、2 加季（sources 按此取周期）
        for level, want in ((0, ["week"]), (1, ["week", "month"]),
                            (2, ["week", "month", "quarter"])):
            grans = [(k, lab) for k, lab in sa.ADAPTER.periods
                     if sa.ADAPTER.period_level[k] <= level]
            grans.sort(key=lambda kv: sa.ADAPTER.period_level[kv[0]])
            self.assertEqual([k for k, _ in grans], want)

    def test_plan_and_parsers_registry(self):
        plan = m.plan()
        self.assertEqual([key for key, *_ in plan],
                         ["cn_breadth", "us_breadth", "hk_hot", "cn_hot",
                          "events", "rating", "us_flow"])
        tools = {key: tool for key, tool, *_ in plan}
        self.assertEqual(tools["cn_breadth"], "cnMarketUpdownDistribution")
        self.assertEqual(tools["us_flow"], "usTradingFundFlow1Day")
        args = {key: a for key, _, a, _ in plan}
        self.assertEqual(args["cn_hot"], {"type": "d", "num": "10"})
        self.assertEqual(args["events"],
                         {"market": "0", "symbols": "", "pageSize": "10"})
        self.assertEqual(args["rating"]["symbol"], "sz000002")
        self.assertEqual(args["us_flow"]["symbol"], "AAPL")
        for key, tool, a, parse in plan:
            self.assertTrue(callable(parse), key)
        # 注册表 parser 键与单次组一一对应（ah_vp 为多调用组单列）
        import sina_adapter as sa
        for spec in sa.ADAPTER.single_specs():
            self.assertIn(spec.parser, m.PARSERS)
        self.assertIsNone(m.PARSERS["ah_vp"])

    def test_playbook_covers_all_groups(self):
        import sina_adapter as sa
        covered = sa.playbook_covered_groups()
        for spec in sa.ADAPTER.specs:
            self.assertIn(spec.key, covered, f"playbook 未覆盖 {spec.key}")
        entries = sa.load_playbook()
        self.assertGreaterEqual(len(entries), 8)
        for entry in entries:
            self.assertIn(entry.get("status"), ("confirmed", "inferred"))
            self.assertTrue(entry.get("finding"))

    def test_fetch_budget(self):
        import sina_adapter as sa
        # 7 单次 + 30 对 × 2 侧日K = 67
        self.assertEqual(sa.ADAPTER.fetch_budget, len(sa.ADAPTER.single_specs()) + 60)


class PerGroupCacheAndSupervisorTest(unittest.TestCase):
    """按组 TTL（组缓存）与 supervisor health（degraded/probe_needed）。"""

    def setUp(self):
        m.clear_cache()
        self._orig = m.POST_JSON
        os.environ.pop(m.TOKEN_ENV, None)
        # 关公开源兜底：本类断言的失败/降级语义不被真实网络兜底改变
        os.environ[m.PUBLIC_FALLBACK_ENV] = "0"

    def tearDown(self):
        m.POST_JSON = self._orig
        m.clear_cache()
        os.environ.pop(m.TOKEN_ENV, None)
        os.environ.pop(m.PUBLIC_FALLBACK_ENV, None)

    @staticmethod
    def _tool_calls(fake):
        return len([c for c in fake.calls
                    if c[0].get("method") == "tools/call"])

    def test_group_cache_reuses_within_ttl(self):
        fake = make_post()
        m.POST_JSON = fake
        os.environ[m.TOKEN_ENV] = "t" * 32
        first = m.overview()
        self.assertTrue(first["ok"], first)
        self.assertEqual(self._tool_calls(fake), 67)   # 7 单次 + 60 日K
        second = m.overview()                          # TTL 内：组全复用
        self.assertTrue(second["ok"])
        self.assertEqual(self._tool_calls(fake), 67)
        third = m.overview(force=True)                 # force 绕过组缓存
        self.assertTrue(third["ok"])
        self.assertEqual(self._tool_calls(fake), 134)

    def test_ah_group_ttl_expiry_refetches_only_klines(self):
        fake = make_post()
        m.POST_JSON = fake
        os.environ[m.TOKEN_ENV] = "t" * 32
        m.overview()
        before = self._tool_calls(fake)
        # 回拨 ah_vp 组缓存过期（1h TTL），单次组仍新鲜
        at, value = m._GROUP_CACHE["ah_vp"]
        m._GROUP_CACHE["ah_vp"] = (at - 3601.0, value)
        report = m.overview()
        self.assertTrue(report["ok"])
        self.assertEqual(self._tool_calls(fake), before + 60)  # 仅日K

    def test_health_degraded_and_probe_needed(self):
        fake = make_post(fail_tools=("globalStockKlineDaily",))
        m.POST_JSON = fake
        os.environ[m.TOKEN_ENV] = "t" * 32
        first = m.overview()
        self.assertIn("ah_vp", first["errors"])
        health = first["health"]
        self.assertEqual(health["degraded"], ["ah_vp"])
        # playbook 已覆盖 ah_vp → 首败不升级；连续两败 → 建议探针
        self.assertNotIn("ah_vp", health["probe_needed"])
        second = m.overview()
        self.assertIn("ah_vp", second["health"]["probe_needed"])
        self.assertEqual(second["health"]["consecutive"]["ah_vp"], 2)
        # 成功组连续失败计数清零
        self.assertEqual(second["health"]["consecutive"]["cn_breadth"], 0)
        self.assertIn("display_config", second)

    def test_report_always_carries_display_config(self):
        fake = make_post()
        m.POST_JSON = fake
        os.environ[m.TOKEN_ENV] = "t" * 32
        report = m.overview()
        dc = report["display_config"]
        self.assertEqual(dc["cn_breadth"]["label"], "A股涨跌")
        self.assertEqual([p["key"] for p in dc["periods"]],
                         ["week", "month", "quarter"])


class CriticTest(unittest.TestCase):
    """Builder/Critic 对抗（sina_verify）：独立重算 + 报告不变式。"""

    def test_fixtures_dual_path_clean(self):
        import sina_verify
        self.assertEqual(sina_verify.critic_fixtures(), [])

    def test_report_invariants_pass(self):
        import sina_verify
        fake = make_post()
        m.POST_JSON = fake
        os.environ[m.TOKEN_ENV] = "t" * 32
        m.clear_cache()
        try:
            report = m.overview()
            self.assertEqual(sina_verify.critic_report(report), [])
        finally:
            m.POST_JSON = self._orig if hasattr(self, "_orig") else m.POST_JSON
            m.clear_cache()
            os.environ.pop(m.TOKEN_ENV, None)

    def test_critic_catches_mutations(self):
        import sina_verify
        fake = make_post()
        m.POST_JSON = fake
        os.environ[m.TOKEN_ENV] = "t" * 32
        m.clear_cache()
        try:
            report = m.overview()
        finally:
            m.clear_cache()
            os.environ.pop(m.TOKEN_ENV, None)
        # 1) 分布求和被改坏 → 必须抓到
        mutated = json.loads(json.dumps(report))
        mutated["cn_breadth"]["up"] += 1
        findings = sina_verify.critic_report(mutated)
        self.assertTrue(any("up+flat+down" in f for f in findings), findings)
        # 2) health 与 errors 脱钩 → 必须抓到（注入幽灵 degraded 键）
        mutated = json.loads(json.dumps(report))
        mutated["health"]["degraded"] = ["cn_breadth"]
        findings = sina_verify.critic_report(mutated)
        self.assertTrue(any("degraded" in f for f in findings), findings)
        # 3) display_config 缺组 → 必须抓到
        mutated = json.loads(json.dumps(report))
        del mutated["display_config"]["cn_breadth"]
        findings = sina_verify.critic_report(mutated)
        self.assertTrue(any("missing cn_breadth" in f for f in findings),
                        findings)


if __name__ == "__main__":
    unittest.main(verbosity=2)
