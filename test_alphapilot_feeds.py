#!/usr/bin/env python3
"""AlphaPilot 官方 MCP：OAuth、工具发现、日K、Sina 兜底（全离线 mock）。"""
import io
import json
import os
import unittest
from unittest import mock

import alphapilot_feeds as alpha
import sina_mcp_feeds as sina
from test_sina_mcp_feeds import make_post


def response(ident, result):
    return 200, {}, json.dumps({"jsonrpc": "2.0", "id": ident, "result": result})


def bars(symbol):
    return [{"datetime": "2026-12-07T00:00:00", "coin": symbol, "close": 10, "volume": 100},
            {"datetime": "2026-12-14T00:00:00", "coin": symbol, "close": 11, "volume": 200}]


class AlphaPilotTest(unittest.TestCase):
    def setUp(self):
        self.env = mock.patch.dict(os.environ, {"ALPHAPILOT": "1", "ALPHAPILOT_ACCESS_TOKEN": "",
                                                "ALPHAPILOT_REFRESH_TOKEN": "", "ALPHAPILOT_CLIENT_ID": "",
                                                "ALPHAPILOT_CLIENT_SECRET": "", "ALPHAPILOT_DATA_TOOL": "",
                                                "ALPHAPILOT_CODE_TOOL": ""})
        self.env.start()
        sina.clear_cache()

    def tearDown(self):
        self.env.stop()
        sina.clear_cache()

    def test_status_without_auth_never_requests(self):
        with mock.patch.object(alpha, "POST_JSON", side_effect=AssertionError("no network")):
            state = alpha.status()
            report = alpha.fetch_symbols(["601398.SH", "01398.HK"])
            self.assertFalse(state["ok"])
            self.assertFalse(state["configured"])
            self.assertIn("OAuth", report["error"])
            self.assertFalse(report["ok"])

    def test_symbol_normalization(self):
        self.assertEqual(alpha.canonical_symbol("sh601398", "cn"), "601398.SH")
        self.assertEqual(alpha.canonical_symbol("000002.SZ", "cn"), "000002.SZ")
        self.assertEqual(alpha.canonical_symbol("01398.HK", "hk"), "1398.HK")
        self.assertEqual(alpha.canonical_symbol("00939.HK", "hk"), "0939.HK")
        self.assertEqual(alpha.canonical_symbol("0001.HK", "hk"), "0001.HK")

    def test_mcp_discovery_and_kline(self):
        calls = []
        def fake(url, headers, data, timeout):
            calls.append((url, headers, data))
            method = data.get("method")
            if method == "initialize":
                return 200, {"Mcp-Session-Id": "session"}, json.dumps({"jsonrpc": "2.0", "id": data["id"], "result": {"protocolVersion": alpha.PROTOCOL}})
            if method == "notifications/initialized":
                return 202, {}, ""
            if method == "tools/list":
                return response(data["id"], {"tools": [{"name": "get_kline", "inputSchema": {"type": "object", "required": ["symbol", "market"], "properties": {"symbol": {"type": "string"}, "market": {"type": "string"}, "start": {"type": "string"}, "end": {"type": "string"}}}}]})
            args = data["params"]["arguments"]
            return response(data["id"], {"content": [{"type": "text", "text": json.dumps(bars(args["symbol"]))}]})
        os.environ["ALPHAPILOT_ACCESS_TOKEN"] = "fake-token"
        with mock.patch.object(alpha, "POST_JSON", fake):
            report = alpha.fetch_symbols(["601398.SH", "01398.HK"])
        self.assertTrue(report["ok"], report)
        self.assertEqual(report["tool"], "get_kline")
        self.assertEqual(set(report["sides"]), {"601398.SH", "1398.HK"})
        self.assertEqual(report["sides"]["601398.SH"]["week"]["pct"], 10.0)
        self.assertEqual(report["sides"]["1398.HK"]["week"]["vol_pct"], 100.0)
        self.assertEqual(report["sides"]["1398.HK"]["source"], "AlphaPilot")
        self.assertNotIn("fake-token", json.dumps(report))
        self.assertEqual(calls[0][1]["Authorization"], "Bearer fake-token")
        self.assertNotIn("Mcp-Session-Id", calls[0][1])
        self.assertTrue(all(h.get("Mcp-Session-Id") == "session" for _, h, _ in calls[1:]))
        self.assertTrue(all(h.get("MCP-Protocol-Version") == alpha.PROTOCOL for _, h, _ in calls))

    def test_code_tool_marker_and_no_mixing(self):
        def fake(url, headers, data, timeout):
            method = data.get("method")
            if method == "initialize":
                return response(data["id"], {"protocolVersion": alpha.PROTOCOL})
            if method == "notifications/initialized":
                return 202, {}, ""
            if method == "tools/list":
                return response(data["id"], {"tools": [{"name": "execute_python", "inputSchema": {"properties": {"code": {"type": "string"}}}}]})
            self.assertIn("kline/1d", data["params"]["arguments"]["code"])
            result = {"601398.SH": {"as_of": "2026-12-14", "week": {"pct": 10, "vol_pct": 100}, "adjustment": "split"}}
            return response(data["id"], {"content": [{"type": "text", "text": "ALPHAPILOT_AH_JSON_BEGIN\n" + json.dumps(result) + "\nALPHAPILOT_AH_JSON_END"}]})
        os.environ["ALPHAPILOT_ACCESS_TOKEN"] = "fake-token"
        with mock.patch.object(alpha, "POST_JSON", fake):
            report = alpha.fetch_symbols(["601398.SH"])
        self.assertTrue(report["ok"], report)
        self.assertEqual(report["code_tool"], "execute_python")
        self.assertEqual(report["sides"]["601398.SH"]["adjustment"], "split")

    def test_refresh_and_redaction(self):
        calls = []
        def fake(url, headers, data, timeout):
            calls.append(headers.get("Authorization"))
            if len(calls) == 1:
                return 401, {}, "{}"
            if data.get("method") == "notifications/initialized":
                return 202, {}, ""
            return response(data["id"], {"protocolVersion": alpha.PROTOCOL})
        def refresh(url, headers, body, timeout):
            self.assertEqual(url, alpha.TOKEN_URL)
            self.assertIn("refresh_token=refresh-secret", body.decode())
            return 200, {}, '{"access_token":"new-secret"}'
        os.environ.update({"ALPHAPILOT_ACCESS_TOKEN": "old-secret", "ALPHAPILOT_REFRESH_TOKEN": "refresh-secret", "ALPHAPILOT_CLIENT_ID": "client"})
        with mock.patch.object(alpha, "POST_JSON", fake), mock.patch.object(alpha, "POST_FORM", refresh):
            client = alpha.Client()
            client.initialize()
        self.assertEqual(calls[:2], ["Bearer old-secret", "Bearer new-secret"])
        self.assertNotIn("refresh-secret", json.dumps(alpha.status()))

    def test_sina_fallback_only_missing_side(self):
        base = make_post()
        def fake(url, headers, data, timeout=20.0):
            if data.get("method") == "tools/call" and data["params"]["name"] == "globalStockKlineDaily" and data["params"]["arguments"].get("symbol") == "01398":
                return 200, {}, json.dumps({"jsonrpc": "2.0", "id": data["id"], "result": {"content": [{"type": "text", "text": '{"code":500,"data":[]}'}]}})
            return base(url, headers, data, timeout)
        fallback = {"ok": True, "configured": True, "enabled": True, "error": "", "sides": {
            "1398.HK": {"symbol": "1398.HK", "as_of": "2026-12-14", "source": "AlphaPilot", "adjustment": "split", "week": {"pct": 1.0, "vol_pct": 2.0}}}, "errors": {}}
        os.environ.update({"SINA_TOKEN": "fake", "ALPHAPILOT_ACCESS_TOKEN": "fake", "SINA_AH_AI": "0"})
        with mock.patch.object(sina, "POST_JSON", fake), mock.patch.object(alpha, "fetch_symbols", return_value=fallback) as fetch:
            report = sina.overview(force=True)
        self.assertTrue(report["ok"], report)
        self.assertEqual(report["ah_vp"]["n_pairs"], 30)
        self.assertEqual(report["ah_vp"]["complete_pairs"], 30)
        self.assertEqual(report["ah_vp"]["sina_sides"], 59)
        self.assertEqual(report["ah_vp"]["alpha_sides"], 1)
        self.assertEqual(report["ah_vp"]["pairs"][0]["h"]["source"], "AlphaPilot")
        self.assertEqual(fetch.call_args.args[0], ["1398.HK"])

    def test_sina_partial_failure_keeps_all_pairs(self):
        base = make_post()
        def fake(url, headers, data, timeout=20.0):
            if data.get("method") == "tools/call" and data["params"]["name"] == "globalStockKlineDaily" and data["params"]["arguments"].get("symbol") == "01398":
                return 200, {}, json.dumps({"jsonrpc": "2.0", "id": data["id"], "result": {"content": [{"type": "text", "text": '{"code":500,"data":[]}'}]}})
            return base(url, headers, data, timeout)
        os.environ.update({"SINA_TOKEN": "fake", "SINA_AH_AI": "0"})
        with mock.patch.object(sina, "POST_JSON", fake):
            report = sina.overview(force=True)
        self.assertEqual(report["ah_vp"]["n_pairs"], 30)
        self.assertEqual(report["ah_vp"]["complete_pairs"], 29)
        self.assertIsNone(report["ah_vp"]["pairs"][0]["h"])
        self.assertEqual(report["ah_vp"]["pairs"][0]["ai"]["signal"], "仅A侧有数据")
        self.assertTrue(any("工商银行.h" in x for x in report["ah_vp"]["errors"]))


class ManualPushSinaTest(unittest.TestCase):
    def test_server_run_injects_sina_report(self):
        import server
        fixture = {"ok": True, "ah_vp": {"pairs": []}}
        handler = object.__new__(server.Handler)
        handler.path = "/api/run"
        handler.headers = {"Content-Length": "0"}
        handler.rfile = io.BytesIO(b"")
        handler.send_json = mock.Mock()
        response = mock.MagicMock()
        response.__enter__.return_value.read.return_value = b'{"code":200}'
        with mock.patch.dict(os.environ, {"PUSHPLUS_TOKEN": "fake", "SINA": "1"}), \
             mock.patch.object(server, "get_market", return_value={"market": {}, "freshness": {"ok": True}}), \
             mock.patch.object(server, "get_brief", return_value={}), \
             mock.patch.object(server.sources, "analyze_ashare", return_value={}), \
             mock.patch.object(server.sources, "build_html", return_value="内容") as build, \
             mock.patch.object(server.sina_mcp_feeds, "overview_report", return_value=fixture), \
             mock.patch.object(server.sensitive, "skip_enabled", return_value=True), \
             mock.patch.object(server.sensitive, "check_push", return_value={"ok": True, "reason": ""}), \
             mock.patch.object(server.hallmark_deai, "check_push", return_value={"ok": True, "content": "内容", "reason": "", "mode": "off"}), \
             mock.patch.object(server.humanizer_zh, "check_push", return_value={"ok": True, "content": "内容", "reason": "", "mode": "off"}), \
             mock.patch.object(server, "urlopen", return_value=response):
            handler.do_POST()
        self.assertIs(build.call_args.kwargs["sina_mcp"], fixture)
        self.assertEqual(handler.send_json.call_args.args[0], 200)


if __name__ == "__main__":
    unittest.main(verbosity=2)
