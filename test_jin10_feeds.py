"""金十数据独立栏目（jin10_feeds）：MCP 主链、公开快讯兜底、缓存与 CLI。

契约来源：2026-12-13 探针实测（jin10_probe.py，GitHub Actions 真实出网）——
list_flash 入参仅 cursor、每页 20 条、SSE 返回；flash_newest.js 为
``var newest = [...]``。本文件全部离线（注入 POST_JSON / GET_TEXT）。
"""
import json
import os
import unittest
from unittest import mock

import jin10_feeds as j


def _sse(obj) -> str:
    return "event: message\ndata: " + json.dumps(obj, ensure_ascii=False)


def _mcp_ok(inner: dict) -> str:
    return _sse({"jsonrpc": "2.0", "id": 2, "result": {
        "content": [{"type": "text", "text": json.dumps(inner, ensure_ascii=False)}]}})


NEWEST_JS = 'var newest = [' + json.dumps({
    "id": "20261213142123490800", "time": "2026-12-13 14:21:23", "type": 0,
    "data": {"title": "", "source": "人民财讯", "content": "【中国铁建电池包批量下线】正文",
             "source_link": "https://www.egsea.com/x"},
    "important": 1, "tags": [], "channel": [1], "remark": []},
    ensure_ascii=False) + ',' + json.dumps({
    "id": "20261213140610168800", "time": "2026-12-13 14:06:10",
    "data": {"title": "VIP标题锁定", "content": "", "exclusive_to": ["plus"]},
    "important": 0}, ensure_ascii=False) + ']'


def _mcp_inner(items, has_more=True, status=200, message="success"):
    return {"status": status, "message": message,
            "data": {"items": items, "next_cursor": "c1", "has_more": has_more}}


class _Base(unittest.TestCase):
    def setUp(self):
        self._token = os.environ.get(j.TOKEN_ENV)
        self._post, self._get = j.POST_JSON, j.GET_TEXT
        j.clear_cache()

    def tearDown(self):
        if self._token is None:
            os.environ.pop(j.TOKEN_ENV, None)
        else:
            os.environ[j.TOKEN_ENV] = self._token
        j.POST_JSON, j.GET_TEXT = self._post, self._get
        j.clear_cache()


class NewestFallbackTest(_Base):
    """公开最新快讯解析（无 token 主路径）。"""

    def test_parse_and_normalize(self):
        os.environ.pop(j.TOKEN_ENV, None)
        j.GET_TEXT = lambda url, headers, timeout=8: NEWEST_JS
        r = j.flash()
        self.assertTrue(r["ok"], r.get("error"))
        self.assertEqual(r["via"], "newest")
        self.assertEqual(r["n"], 2)
        self.assertEqual(r["as_of"], "2026-12-13 14:21:23")
        first = r["items"][0]
        # detail 链接 = 数据内生映射（与 MCP 同条目 URL 一致，探针实测）
        self.assertEqual(first["url"],
                         "https://flash.jin10.com/detail/20261213142123490800")
        self.assertEqual(first["source"], "人民财讯")
        self.assertEqual(first["important"], 1)
        # 空 content 但有 title（VIP 锁定）→ 用 title，不编造、不丢弃
        self.assertEqual(r["items"][1]["content"], "VIP标题锁定")

    def test_bad_payload_and_empty(self):
        os.environ.pop(j.TOKEN_ENV, None)
        j.GET_TEXT = lambda url, headers, timeout=8: "not js at all"
        r = j.flash()
        self.assertFalse(r["ok"])
        self.assertIn("newest: empty", r["error"])
        j.GET_TEXT = lambda url, headers, timeout=8: "var newest = []"
        r = j.flash()
        self.assertFalse(r["ok"])

    def test_both_fail_composes_error(self):
        os.environ.pop(j.TOKEN_ENV, None)
        j.GET_TEXT = lambda *a, **k: (_ for _ in ()).throw(OSError("blocked"))
        r = j.flash()
        self.assertFalse(r["ok"])
        self.assertIn("mcp: no token", r["error"])
        self.assertIn("newest: OSError: blocked", r["error"])


class McpPathTest(_Base):
    """MCP 主链（J10_TOKEN）。"""

    def _enable(self, token="test-token-46chars"):
        os.environ[j.TOKEN_ENV] = token

    def test_success_calls_and_parses(self):
        self._enable()
        calls = []

        def fake_post(url, headers, data, timeout=8):
            calls.append((url, headers.get("Authorization"), data.get("method")))
            return 200, _mcp_ok(_mcp_inner([
                {"content": "【快讯A】正文", "time": "2026-12-13T14:21:23+08:00",
                 "url": "https://flash.jin10.com/detail/1"},
                {"content": "", "title": "", "url": "x", "time": "t"},   # 空 → 跳过
                {"content": "【快讯B】", "title": "标题B",
                 "time": "2026-12-13T14:06:50+08:00",
                 "url": "https://flash.jin10.com/detail/2"}]))

        j.POST_JSON = fake_post
        r = j.flash()
        self.assertTrue(r["ok"], r.get("error"))
        self.assertEqual(r["via"], "mcp")
        self.assertEqual(r["n"], 2)
        self.assertTrue(r["has_more"])
        self.assertEqual(r["as_of"], "2026-12-13T14:21:23+08:00")
        self.assertEqual(r["items"][1]["title"], "标题B")
        # initialize → tools/call 两跳，Bearer 头带 token
        self.assertEqual([c[2] for c in calls], ["initialize", "tools/call"])
        self.assertTrue(all(c[1] == "Bearer test-token-46chars" for c in calls))

    def test_full_limit_paginates_by_cursor(self):
        """全量档（limit=50）按 next_cursor 续拉，默认 20 条仍单页。"""
        self._enable()
        calls = []

        def make_items(start, n):
            return [{"content": f"【快讯{i}】正文", "time": "2026-12-13T14:21:23+08:00",
                     "url": f"https://flash.jin10.com/detail/{i}"}
                    for i in range(start, start + n)]

        def payload(items, cursor, more):
            return _mcp_ok({"status": 200, "message": "success",
                            "data": {"items": items, "next_cursor": cursor,
                                     "has_more": more}})

        def fake_post(url, headers, data, timeout=8):
            if data.get("method") == "initialize":
                return 200, _sse({"jsonrpc": "2.0", "id": 1, "result": {}})
            args = data["params"]["arguments"]
            calls.append(args)
            if not args.get("cursor"):
                return 200, payload(make_items(0, 20), "c1", True)
            if args.get("cursor") == "c1":
                return 200, payload(make_items(20, 20), "c2", True)
            return 200, payload(make_items(40, 5), "", False)

        j.POST_JSON = fake_post
        r = j.flash(limit=50)
        self.assertTrue(r["ok"], r.get("error"))
        self.assertEqual(r["n"], 45)
        self.assertEqual(len(r["items"]), 45)
        self.assertFalse(r["has_more"])
        self.assertEqual(calls, [{}, {"cursor": "c1"}, {"cursor": "c2"}])
        self.assertEqual(r["items"][-1]["content"], "【快讯44】正文")

    def test_rpc_error_falls_back_to_newest(self):
        self._enable()

        def fake_post(url, headers, data, timeout=8):
            if data.get("method") == "initialize":
                return 200, _sse({"jsonrpc": "2.0", "id": 1, "result": {}})
            return 200, _sse({"jsonrpc": "2.0", "id": 2,
                              "error": {"code": -32602, "message": "bad args"}})

        j.POST_JSON = fake_post
        j.GET_TEXT = lambda url, headers, timeout=8: NEWEST_JS
        r = j.flash()
        self.assertTrue(r["ok"])
        self.assertEqual(r["via"], "newest")          # MCP 挂了走兜底
        self.assertEqual(r["error"], "")              # 兜底成功 → 不再带失败链

    def test_http_error_and_tool_error(self):
        self._enable()
        j.POST_JSON = lambda *a, **k: (500, "oops")
        r = j.flash()
        self.assertFalse(r["ok"])
        self.assertIn("http 500", r["error"])
        # 工具返回 isError → 不当成数据
        j.POST_JSON = lambda *a, **k: (200, _sse(
            {"jsonrpc": "2.0", "id": 2, "result": {"isError": True,
                                                   "content": []}}))
        r = j.flash()
        self.assertFalse(r["ok"])
        self.assertIn("tool isError", r["error"])

    def test_business_status_falls_back(self):
        self._enable()
        j.POST_JSON = lambda *a, **k: (200, _mcp_ok(
            {"status": 500, "message": "上游异常", "data": None}))
        j.GET_TEXT = lambda url, headers, timeout=8: NEWEST_JS
        r = j.flash()
        self.assertTrue(r["ok"])
        self.assertEqual(r["via"], "newest")


class CacheAndLimitTest(_Base):
    def test_cache_reuse_force_and_clear(self):
        os.environ.pop(j.TOKEN_ENV, None)
        j.GET_TEXT = lambda url, headers, timeout=8: NEWEST_JS
        r1 = j.flash_report()
        r2 = j.flash_report()
        self.assertIs(r1, r2)                          # 300s 内复用同一对象
        r3 = j.flash_report(force=True)
        self.assertIsNot(r1, r3)
        j.clear_cache()
        r4 = j.flash_report()
        self.assertIsNot(r1, r4)

    def test_cache_is_keyed_by_limit(self):
        # 页面全量档与推送摘要档各自缓存，互不覆盖。
        os.environ.pop(j.TOKEN_ENV, None)
        j.GET_TEXT = lambda url, headers, timeout=8: NEWEST_JS
        brief = j.flash_report(limit=20)
        full = j.flash_report(limit=50)
        self.assertIsNot(brief, full)
        self.assertIs(brief, j.flash_report(limit=20))
        self.assertIs(full, j.flash_report(limit=50))

    def test_failure_cached_and_never_raises(self):
        os.environ.pop(j.TOKEN_ENV, None)

        def boom(*a, **k):
            raise RuntimeError("boom")

        j.GET_TEXT = boom
        r1 = j.flash_report()
        self.assertFalse(r1["ok"])
        self.assertIn("boom", r1["error"])
        j.GET_TEXT = lambda url, headers, timeout=8: NEWEST_JS   # 换好源也仍用缓存
        r2 = j.flash_report()
        self.assertFalse(r2["ok"])
        j.clear_cache()
        r3 = j.flash_report()
        self.assertTrue(r3["ok"])

    def test_limit_clamped(self):
        os.environ.pop(j.TOKEN_ENV, None)
        j.GET_TEXT = lambda url, headers, timeout=8: NEWEST_JS
        r = j.flash(limit=1)
        self.assertEqual(r["n"], 1)
        r = j.flash(limit=999)
        self.assertLessEqual(r["n"], 50)


class CliTest(_Base):
    def test_check_json_ok_and_fail(self):
        os.environ.pop(j.TOKEN_ENV, None)
        j.GET_TEXT = lambda url, headers, timeout=8: NEWEST_JS
        self.assertEqual(j.main(["--check", "--json"]), 0)
        j.GET_TEXT = lambda *a, **k: (_ for _ in ()).throw(OSError("blocked"))
        self.assertEqual(j.main(["--check"]), 1)
        self.assertEqual(j.main([]), 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
