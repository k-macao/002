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

TABLE = {"cnMarketUpdownDistribution": CN, "usMarketStatisticsUpdown": US,
         "hkStockHotBoard": HK, "globalStockHotBoard": CNHOT,
         "globalStockMajorEvents": EV, "cnStockRatingHistory": RT,
         "usTradingFundFlow1Day": FLOW}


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


class OverviewTest(unittest.TestCase):
    def setUp(self):
        m.clear_cache()
        self._orig = m.POST_JSON
        os.environ.pop(m.TOKEN_ENV, None)
        os.environ.pop(m.RATING_SYMBOL_ENV, None)
        os.environ.pop(m.USFLOW_SYMBOL_ENV, None)

    def tearDown(self):
        m.POST_JSON = self._orig
        m.clear_cache()
        os.environ.pop(m.TOKEN_ENV, None)
        os.environ.pop(m.RATING_SYMBOL_ENV, None)
        os.environ.pop(m.USFLOW_SYMBOL_ENV, None)

    def test_ok_all_groups_and_session(self):
        fake = make_post()
        m.POST_JSON = fake
        os.environ[m.TOKEN_ENV] = "t" * 32
        report = m.overview()
        self.assertTrue(report["ok"], report)
        self.assertEqual(report["n"], 7)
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
        self.assertEqual(report["n"], 6)
        self.assertNotIn("rating", report)
        self.assertIn("rating", report["errors"])
        self.assertIn("cn_breadth", report)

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


if __name__ == "__main__":
    unittest.main(verbosity=2)
