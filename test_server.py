#!/usr/bin/env python3
"""server.py 冒烟测试：在随机端口启动真实服务，验证各 API 的状态码与响应体。

在虚拟环境中运行（零第三方依赖）：

    python3 -m venv .venv
    .venv/bin/python test_server.py

回归重点：
- POST /api/run 及所有 API 路径都不得返回 405；
- 手动推送可通过 PUSHPLUS_API_URL 指向本地假服务（mock_pushplus.py），
  推送后检查记录文件（假文件）内容，验证推送请求真实发出且载荷正确。
"""
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import push_brief

ROOT = os.path.dirname(os.path.abspath(__file__))


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def start_server(port, extra_env=None):
    """启动 server.py，返回 subprocess.Popen。"""
    env = dict(os.environ)
    env.pop("PUSHPLUS_TOKEN", None)
    env.pop("PUSHPLUS_API_URL", None)
    env.pop("PUSHPLUS_TOPIC", None)
    env.pop("SKIP_SENSITIVE_CHECK", None)
    env.pop("SENSITIVE_FORCE", None)
    env.pop("SENSITIVE_LEXICON", None)
    env["PORT"] = str(port)
    # 测试不联网：单源超时压到 1 秒，「AI 独立开发雷达」的 19 个源并行失败即可返回。
    env.setdefault("RADAR_TIMEOUT", "1")
    env.setdefault("RADAR_BUDGET", "3")
    if extra_env:
        env.update(extra_env)
    proc = subprocess.Popen(
        [sys.executable, os.path.join(ROOT, "server.py")],
        cwd=ROOT, env=env,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    base = f"http://127.0.0.1:{port}"
    for _ in range(50):
        try:
            urllib.request.urlopen(base + "/", timeout=1)
            return proc
        except Exception:
            time.sleep(0.1)
    proc.kill()
    raise RuntimeError(f"server.py 未能启动（端口 {port}）")


def start_mock(port, record_file, fail=False):
    """启动 mock_pushplus.py，返回 subprocess.Popen。"""
    env = dict(os.environ)
    env["PORT"] = str(port)
    # 测试不联网：单源超时压到 1 秒，「AI 独立开发雷达」的 19 个源并行失败即可返回。
    env.setdefault("RADAR_TIMEOUT", "1")
    env.setdefault("RADAR_BUDGET", "3")
    env["RECORD_FILE"] = str(record_file)
    if fail:
        env["MOCK_FAIL"] = "1"
    proc = subprocess.Popen(
        [sys.executable, os.path.join(ROOT, "mock_pushplus.py")],
        cwd=ROOT, env=env,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    for _ in range(50):
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=1)
            return proc
        except Exception:
            time.sleep(0.1)
    proc.kill()
    raise RuntimeError(f"mock_pushplus.py 未能启动（端口 {port}）")


def request(base, method, path, body=None, headers=None):
    req = urllib.request.Request(
        base + path,
        method=method,
        data=json.dumps(body).encode("utf-8") if body is not None else None,
        headers=headers or {},
    )
    try:
        # 推送会连带渲染「AI 独立开发雷达」等栏目，冷启动第一次较慢，给 20 秒上限。
        with urllib.request.urlopen(req, timeout=20) as resp:
            return resp.status, resp.read().decode("utf-8")
    except urllib.error.HTTPError as err:
        return err.code, err.read().decode("utf-8")


class ServerSmokeTest(unittest.TestCase):
    """无 token 场景：基础 API 行为，任何路径不得返回 405。"""

    @classmethod
    def setUpClass(cls):
        cls.port = free_port()
        cls.proc = start_server(cls.port)
        cls.base = f"http://127.0.0.1:{cls.port}"

    @classmethod
    def tearDownClass(cls):
        cls.proc.terminate()
        cls.proc.wait(timeout=5)

    def test_index_served(self):
        status, _ = request(self.base, "GET", "/")
        self.assertEqual(status, 200)

    def test_sources_returns_list(self):
        status, raw = request(self.base, "GET", "/api/sources")
        self.assertEqual(status, 200)
        data = json.loads(raw)
        self.assertIsInstance(data, list)
        self.assertGreaterEqual(len(data), 1)

    def test_sections_returns_catalog(self):
        # 六大板块目录：key / label / sources，源清单合计等于 /api/sources。
        status, raw = request(self.base, "GET", "/api/sections")
        self.assertEqual(status, 200)
        data = json.loads(raw)
        self.assertEqual([sec["key"] for sec in data],
                         ["finance", "trending", "community", "policy", "world", "civic"])
        _status, raw_sources = request(self.base, "GET", "/api/sources")
        all_sources = json.loads(raw_sources)
        self.assertEqual([n for sec in data for n in sec["sources"]], all_sources)
        for sec in data:
            self.assertTrue(sec["label"])
            self.assertEqual(sec["count"], len(sec["sources"]))

    def test_brief_section_filter(self):
        # ?section=civic 只返回该板块的源；未知板块 404 并列出可用板块。
        status, raw = request(self.base, "GET", "/api/brief?section=civic")
        self.assertEqual(status, 200)
        data = json.loads(raw)
        self.assertEqual(list(data), ["g0v 立法院議案", "EquityStack 政策承诺", "EquityStack 法案追踪", "GovTrack 国会立法"])
        self.assertTrue(all(len(items) >= 1 for items in data.values()))
        status, raw = request(self.base, "GET", "/api/brief?section=nope")
        self.assertEqual(status, 404)
        self.assertIn("civic", json.loads(raw)["sections"])

    def test_quant_endpoint_demo_and_markdown(self):
        # GET /api/quant?demo=1：五维 + 策略 + 风险 + 42 个原子动作，Markdown 走 ?format=markdown。
        status, raw = request(self.base, "GET", "/api/quant?demo=1")
        self.assertEqual(status, 200)
        data = json.loads(raw)
        for key in ("column", "as_of", "summary", "quality", "dimensions",
                    "strategy", "risks", "markdown", "plan"):
            self.assertIn(key, data)
        self.assertEqual(data["column"], "AI 量化日报")
        self.assertEqual(len(data["dimensions"]), 5)
        self.assertEqual(data["plan"]["action_count"], 42)
        self.assertLessEqual(len(data["summary"]), 100)

        status_md, md = request(self.base, "GET", "/api/quant?demo=1&format=markdown")
        self.assertEqual(status_md, 200)
        self.assertIn("# 2026-10-26 量化交易日报", md)
        self.assertIn("## 核心结论速览", md)

    def test_quant_endpoint_skips_non_trading_day(self):
        status, raw = request(self.base, "GET", "/api/quant?date=2026-10-25")
        self.assertEqual(status, 200)
        data = json.loads(raw)
        self.assertEqual(data["status"], "skipped")
        self.assertEqual(data["summary"], "今日非交易日，无日报")

    def test_policy_endpoint_returns_deep_analysis(self):
        # GET /api/policy：「AI 政策分析」深度层（知识库检索 / 推理链 / 模型）随接口一并返回。
        status, raw = request(self.base, "GET", "/api/policy")
        self.assertEqual(status, 200)
        data = json.loads(raw)
        for key in ("buckets", "stance", "headline", "market_impact", "kb", "modifiers", "sentiment",
                    "graph", "reasoning"):
            self.assertIn(key, data)
        # 「AI 政策研报」整栏下线：接口不再返回思维导图 / 结构化研报 / 时序模型。
        for key in ("mindmap", "research", "models"):
            self.assertNotIn(key, data)
        self.assertIn("releases", data["market_impact"])
        self.assertIn("markets", data["market_impact"])
        self.assertEqual([step["label"] for step in data["reasoning"]["steps"]],
                         ["宏观背景", "行业限制", "资金流向", "受益板块"])
        # ?deep=0 只要基础统计（不跑知识库检索与模型），响应更快。
        status, raw = request(self.base, "GET", "/api/policy?deep=0")
        shallow = json.loads(raw)
        self.assertEqual(status, 200)
        self.assertIn("headline", shallow)
        self.assertNotIn("kb", shallow)
        # 近30日政策→股市影响不跑模型，浅层接口也要带上。
        self.assertIn("market_impact", shallow)
        self.assertIn("headline", shallow["market_impact"])

    def test_big_v_endpoint_returns_framework_analysis(self):
        # GET /api/big-v：六步框架 + 三个领域 + 情景树，且两个路径别名返回同结构。
        status, raw = request(self.base, "GET", "/api/big-v")
        self.assertEqual(status, 200)
        data = json.loads(raw)
        for key in ("column", "analyst", "headline", "framework_steps", "domains",
                    "scenarios", "falsifiers", "references", "disclaimer", "counts"):
            self.assertIn(key, data)
        self.assertEqual(data["column"], "大 V 分析")
        self.assertEqual(len(data["framework_steps"]), 6)
        self.assertEqual([d["label"] for d in data["domains"]], ["政治", "地缘", "经济"])
        self.assertEqual(sum(s["weight"] for s in data["scenarios"]), 100)
        status_alias, raw_alias = request(self.base, "GET", "/api/bigv")
        self.assertEqual(status_alias, 200)
        self.assertEqual(json.loads(raw_alias)["column"], "大 V 分析")

    def test_radar_endpoint_returns_modules_and_prompt(self):
        # GET /api/radar：「AI 独立开发雷达」7 模块 + 心法；?format=prompt 给当日 AI 提示词。
        # 测试环境把单源超时压到 1 秒：19 个源并行失败也必须正常返回结构，不能 500。
        status, raw = request(self.base, "GET", "/api/radar")
        self.assertEqual(status, 200)
        data = json.loads(raw)
        self.assertNotIn("error", data)
        self.assertEqual(data["column"], "AI 独立开发雷达")
        self.assertEqual([module["key"] for module in data["modules"]] if isinstance(data["modules"], list)
                         else sorted(data["modules"]),
                         sorted(["opportunities", "money_cases", "ideas", "growth",
                                 "tools", "pitfalls", "data_signals"]))
        self.assertIn("headline", data)
        self.assertIn("disclaimer", data)
        status_prompt, prompt = request(self.base, "GET", "/api/radar?format=prompt")
        self.assertEqual(status_prompt, 200)
        self.assertIn("独立开发者", prompt)
        self.assertIn('"dailyWisdom"', prompt)

    def test_ah_endpoint_returns_board(self):
        # GET /api/ah?demo=1：内置示例包（server 是子进程，进程内 mock 够不着，
        # 按 /api/quant?demo=1 惯例走 demo 路由）；断言结构与 demo 显式标注。
        status, raw = request(self.base, "GET", "/api/ah?demo=1")
        self.assertEqual(status, 200)
        data = json.loads(raw)
        self.assertTrue(data["ok"])
        self.assertTrue(data.get("demo"))          # 示例包必须自我标注，不冒充实时
        self.assertEqual(data["column"], "A+H 溢价看板")
        self.assertEqual(data["rows"][0]["name"], "工商银行")
        self.assertEqual(data["stats"]["pairs_total"], 30)
        self.assertEqual(data["fx"]["rate"], 0.92)
        self.assertIn("示例", data["sources"]["a"])

    def test_jin10_endpoint_shape(self):
        # GET /api/jin10：形状契约——200 + ok 键；离线环境 ok=False 如实带 error，
        # 联网环境可能 ok=True（token 在 Actions secret，本机多半走公开快讯兜底）。
        status, raw = request(self.base, "GET", "/api/jin10")
        self.assertEqual(status, 200)
        data = json.loads(raw)
        self.assertIn("ok", data)
        self.assertIn("items", data)
        self.assertIn("via", data)
        self.assertIn("error", data)
        if data["ok"]:
            self.assertIsInstance(data["items"], list)
            self.assertGreater(data["n"], 0)
            self.assertIn(data["via"], ("mcp", "newest"))

    def test_ah_endpoint_live_shape(self):
        # 实时路由（不打参数）：200 + 形状契约；离线环境 ok=False 如实报错，
        # 联网环境可能 ok=True——只断言键与类型，不锁值。
        status, raw = request(self.base, "GET", "/api/ah")
        self.assertEqual(status, 200)
        data = json.loads(raw)
        self.assertIn("ok", data)
        self.assertIn("rows", data)
        self.assertIn("stats", data)
        self.assertIn("error", data)

    def test_run_without_token_is_503_not_405(self):
        status, raw = request(
            self.base, "POST", "/api/run", body={},
            headers={"Content-Type": "application/json"},
        )
        # 回归点：无 token 时应是 503 且带明确提示，绝不能是 405。
        self.assertEqual(status, 503)
        self.assertIn("PUSHPLUS_TOKEN", json.loads(raw)["message"])

    def test_options_preflight_is_204(self):
        status, _ = request(self.base, "OPTIONS", "/api/run")
        self.assertEqual(status, 204)

    def test_unknown_api_is_404(self):
        status, _ = request(
            self.base, "POST", "/api/not-exist", body={},
            headers={"Content-Type": "application/json"},
        )
        self.assertEqual(status, 404)

    def test_get_run_is_404_not_405(self):
        status, _ = request(self.base, "GET", "/api/run")
        self.assertEqual(status, 404)

    def test_sensitive_endpoint_reports_status(self):
        status, raw = request(self.base, "GET", "/api/sensitive")
        self.assertEqual(status, 200)
        data = json.loads(raw)
        self.assertIn("ok", data)
        self.assertIn("dropped_count", data)
        self.assertIn("lexicon_size", data)
        self.assertGreater(data["lexicon_size"], 0)


class WeChatFormatterEndpointTest(unittest.TestCase):
    """公众号排版：静态工作台、状态、本地整理与同步接口。"""

    @classmethod
    def setUpClass(cls):
        cls.port = free_port()
        cls.proc = start_server(cls.port)
        cls.base = f"http://127.0.0.1:{cls.port}"

    @classmethod
    def tearDownClass(cls):
        cls.proc.terminate()
        cls.proc.wait(timeout=5)

    def test_formatter_page_and_engine_are_served(self):
        status, raw = request(self.base, "GET", "/wechat-formatter/")
        self.assertEqual(status, 200)
        self.assertIn("公众号排版", raw)
        self.assertIn("engine.js", raw)
        status, engine = request(self.base, "GET", "/wechat-formatter/engine.js")
        self.assertEqual(status, 200)
        self.assertGreater(len(engine), 50000)
        self.assertIn("WeChatFormatterEngine", engine)

    def test_formatter_status(self):
        status, raw = request(self.base, "GET", "/api/wechat-format/status")
        self.assertEqual(status, 200)
        data = json.loads(raw)
        self.assertTrue(data["ok"])
        self.assertEqual(data["templates"], 72)
        self.assertEqual(data["categories"], 6)
        self.assertIn("deepseek", data["ai"]["providers"])
        self.assertFalse(data["wechat"]["credentials_persisted"])

    def test_local_format_endpoint(self):
        status, raw = request(self.base, "POST", "/api/wechat-format/local",
                              {"markdown": "# 标题\n### 跳级\n正文"},
                              {"Content-Type": "application/json"})
        self.assertEqual(status, 200)
        data = json.loads(raw)
        self.assertIn("## 跳级", data["markdown"])
        self.assertIn("正文", data["markdown"])

    def test_ai_endpoint_validates_input(self):
        status, raw = request(self.base, "POST", "/api/wechat-format/ai", {},
                              {"Content-Type": "application/json"})
        self.assertEqual(status, 400)
        self.assertIn("Markdown", json.loads(raw)["error"])

    def test_sync_requires_wechat_credentials(self):
        status, raw = request(self.base, "POST", "/api/wechat/sync",
                              {"html": "<p>正文</p>", "title": "测试"},
                              {"Content-Type": "application/json"})
        self.assertEqual(status, 400)
        data = json.loads(raw)
        self.assertFalse(data["success"])
        self.assertIn("AppID", data["error"])

    def test_sensitive_wechat_post_rejects_cross_origin(self):
        status, raw = request(self.base, "POST", "/api/wechat/sync", {},
                              {"Content-Type": "application/json",
                               "Origin": "https://evil.example"})
        self.assertEqual(status, 403)
        self.assertIn("跨站", json.loads(raw)["error"])


class _FakeDeepSeekHandler(BaseHTTPRequestHandler):
    """本地假模型：记录请求并回放 SSE，验证服务端真实流式代理。"""
    seen = []

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length)
        type(self).seen.append({
            "path": self.path,
            "authorization": self.headers.get("Authorization"),
            "payload": json.loads(body.decode("utf-8")),
        })
        chunks = [
            {"choices": [{"delta": {"content": "# 标题\n\n"}}]},
            {"choices": [{"delta": {"content": "## 跳级\n\n正文"}}]},
        ]
        raw = b"".join(
            b"data: " + json.dumps(item, ensure_ascii=False).encode("utf-8") + b"\n\n"
            for item in chunks
        ) + b"data: [DONE]\n\n"
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def log_message(self, *args):
        pass


class WeChatAiStreamingProxyTest(unittest.TestCase):
    """DeepSeek Key 只在服务端使用，浏览器收到模型原始 SSE。"""

    @classmethod
    def setUpClass(cls):
        _FakeDeepSeekHandler.seen = []
        cls.upstream = ThreadingHTTPServer(("127.0.0.1", 0), _FakeDeepSeekHandler)
        cls.upstream_thread = threading.Thread(target=cls.upstream.serve_forever, daemon=True)
        cls.upstream_thread.start()
        cls.port = free_port()
        cls.proc = start_server(cls.port, {
            "DEEPSEEK_API_KEY": "test-deepseek-secret",
            "DEEPSEEK_API_BASE_URL": f"http://127.0.0.1:{cls.upstream.server_port}",
            "WECHAT_FORMATTER_ALLOW_INSECURE_AI": "1",
        })
        cls.base = f"http://127.0.0.1:{cls.port}"

    @classmethod
    def tearDownClass(cls):
        cls.proc.terminate()
        cls.proc.wait(timeout=5)
        cls.upstream.shutdown()
        cls.upstream.server_close()
        cls.upstream_thread.join(timeout=2)

    def test_deepseek_stream_uses_server_key_without_leaking_it(self):
        status, raw = request(
            self.base, "POST", "/api/wechat-format/ai",
            {"markdown": "# 标题\n\n### 跳级\n\n正文", "provider_type": "deepseek"},
            {"Content-Type": "application/json"},
        )
        self.assertEqual(status, 200)
        self.assertIn("# 标题", raw)
        self.assertIn("## 跳级", raw)
        self.assertIn("data:", raw)
        self.assertIn("[DONE]", raw)
        self.assertNotIn("test-deepseek-secret", raw)
        self.assertEqual(len(_FakeDeepSeekHandler.seen), 1)
        seen = _FakeDeepSeekHandler.seen[0]
        self.assertEqual(seen["path"], "/v1/chat/completions")
        self.assertEqual(seen["authorization"], "Bearer test-deepseek-secret")
        self.assertEqual(seen["payload"]["messages"][0]["role"], "system")
        self.assertIn("绝不改写原文内容", seen["payload"]["messages"][0]["content"])
        self.assertTrue(seen["payload"]["stream"])


class MockedPushTest(unittest.TestCase):
    """手动推送联调：配 token 的 server.py + 本地假 PushPlus。
    推送后检查记录文件（假文件）内容，确认推送真的发出且载荷正确。"""

    def test_push_success_writes_record_file(self):
        mock_port, srv_port = free_port(), free_port()
        with tempfile.TemporaryDirectory() as tmp:
            record_file = os.path.join(tmp, "pushplus_record.json")
            mock = start_mock(mock_port, record_file)
            # MARKET_FRESHNESS_FORCE=fresh：确定性地通过「大盘数据新鲜度」推送闸门
            #（沙箱可能连不上东方财富，真实检查会因快照兜底被拦截）。
            srv = start_server(srv_port, {
                "PUSHPLUS_TOKEN": "fake-token-123",
                "PUSHPLUS_API_URL": f"http://127.0.0.1:{mock_port}/send",
                "MARKET_FRESHNESS_FORCE": "fresh",
            })
            try:
                status, raw = request(
                    f"http://127.0.0.1:{srv_port}", "POST", "/api/run", body={},
                    headers={"Content-Type": "application/json"},
                )
                # 手动推送成功：server.py 返回 200 与成功提示。
                self.assertEqual(status, 200)
                self.assertIn("推送至 PushPlus", json.loads(raw)["message"])

                # 假文件必须存在且有内容。
                self.assertTrue(os.path.exists(record_file), "假文件未生成，推送似乎没有发出")
                record = json.loads(PathRead(record_file))
                payload = record["payload"]
                self.assertEqual(record["method"], "POST")
                self.assertEqual(record["path"], "/send")
                self.assertEqual(payload["token"], "fake-token-123")
                self.assertEqual(payload["template"], "html")
                # 默认一对一推送：载荷不带群组编码，消息只发给 token 所属账号。
                self.assertNotIn("topic", payload)
                self.assertIn("八爪", payload["title"])
                # 与脚本推送共用 push_brief.PUSH_TITLE（PR #40 机制，标题值随当前口径）。
                self.assertEqual(payload["title"], push_brief.PUSH_TITLE)
                # 推送内容为真实抓取六大板块数据源的 HTML 简报（网络不可用时回退演示数据）。
                self.assertIn("八爪", payload["content"])
                self.assertIn("数据源", payload["content"])
                self.assertIn("AI 板块机会", payload["content"])  # 板块机会清单随简报一同推送
                self.assertIn("AI 政策分析", payload["content"])  # 政策面板块（鹰鸽取向）同样随简报推送
                self.assertIn("大 V 分析", payload["content"])  # 新增框架推演栏目同样随简报推送
                # 「AI 看盘」紧跟「AI 每日总结」；政策分析在其后，再接深度层，「AI 政策研报」已整栏下线。
                for card in ("AI 看盘", "AI 政策深度"):
                    self.assertIn(card, payload["content"])
                self.assertNotIn("AI 政策研报", payload["content"])
                content = payload["content"]
                self.assertLess(content.index('<span class="tag">AI 每日总结</span>'),
                                content.index('<span class="tag">AI 看盘</span>'))
                self.assertLess(content.index('<span class="tag">AI 看盘</span>'),
                                content.index('<span class="tag">AI 政策分析</span>'))
                self.assertLess(content.index("AI 政策分析"),
                                content.index("AI 板块机会"))
            finally:
                srv.terminate(); srv.wait(timeout=5)
                mock.terminate(); mock.wait(timeout=5)

    def test_push_rejected_returns_502(self):
        mock_port, srv_port = free_port(), free_port()
        with tempfile.TemporaryDirectory() as tmp:
            record_file = os.path.join(tmp, "pushplus_record.json")
            mock = start_mock(mock_port, record_file, fail=True)
            srv = start_server(srv_port, {
                "PUSHPLUS_TOKEN": "fake-token-123",
                "PUSHPLUS_API_URL": f"http://127.0.0.1:{mock_port}/send",
                "MARKET_FRESHNESS_FORCE": "fresh",
            })
            try:
                status, raw = request(
                    f"http://127.0.0.1:{srv_port}", "POST", "/api/run", body={},
                    headers={"Content-Type": "application/json"},
                )
                # PushPlus 拒绝（业务码非 200）→ server.py 应返回 502 并透出原因。
                self.assertEqual(status, 502)
                self.assertIn("token invalid", json.loads(raw)["message"])
            finally:
                srv.terminate(); srv.wait(timeout=5)
                mock.terminate(); mock.wait(timeout=5)

    def test_push_group_topic_only_when_configured(self):
        # 显式配置 PUSHPLUS_TOPIC 才切回一对多推送：载荷带群组编码。
        mock_port, srv_port = free_port(), free_port()
        with tempfile.TemporaryDirectory() as tmp:
            record_file = os.path.join(tmp, "pushplus_record.json")
            mock = start_mock(mock_port, record_file)
            srv = start_server(srv_port, {
                "PUSHPLUS_TOKEN": "fake-token-123",
                "PUSHPLUS_API_URL": f"http://127.0.0.1:{mock_port}/send",
                "MARKET_FRESHNESS_FORCE": "fresh",
                "PUSHPLUS_TOPIC": "oai.1",
            })
            try:
                status, raw = request(
                    f"http://127.0.0.1:{srv_port}", "POST", "/api/run", body={},
                    headers={"Content-Type": "application/json"},
                )
                self.assertEqual(status, 200)
                record = json.loads(PathRead(record_file))
                self.assertEqual(record["payload"]["topic"], "oai.1")
            finally:
                srv.terminate(); srv.wait(timeout=5)
                mock.terminate(); mock.wait(timeout=5)

    def test_push_blocked_when_market_stale(self):
        # 推送前闸门：大盘数据非最新 → 409 取消推送，假 PushPlus 收不到任何请求。
        mock_port, srv_port = free_port(), free_port()
        with tempfile.TemporaryDirectory() as tmp:
            record_file = os.path.join(tmp, "pushplus_record.json")
            mock = start_mock(mock_port, record_file)
            srv = start_server(srv_port, {
                "PUSHPLUS_TOKEN": "fake-token-123",
                "PUSHPLUS_API_URL": f"http://127.0.0.1:{mock_port}/send",
                "MARKET_FRESHNESS_FORCE": "stale",
            })
            try:
                status, raw = request(
                    f"http://127.0.0.1:{srv_port}", "POST", "/api/run", body={},
                    headers={"Content-Type": "application/json"},
                )
                self.assertEqual(status, 409)
                message = json.loads(raw)["message"]
                self.assertIn("非最新", message)
                # 透出的 freshness 便于排查（含复盘日/接口最新日K/应复盘交易日）。
                freshness = json.loads(raw)["freshness"]
                for key in ("ok", "reason", "market_date", "source",
                            "latest_kline_date", "expected_date"):
                    self.assertIn(key, freshness)
                self.assertFalse(os.path.exists(record_file),
                                 "大盘数据非最新时不应发出推送")
            finally:
                srv.terminate(); srv.wait(timeout=5)
                mock.terminate(); mock.wait(timeout=5)

    def test_push_blocked_when_sensitive(self):
        # 推送前闸门：敏感词检测未通过 → 422 取消推送，假 PushPlus 收不到任何请求。
        mock_port, srv_port = free_port(), free_port()
        with tempfile.TemporaryDirectory() as tmp:
            record_file = os.path.join(tmp, "pushplus_record.json")
            mock = start_mock(mock_port, record_file)
            srv = start_server(srv_port, {
                "PUSHPLUS_TOKEN": "fake-token-123",
                "PUSHPLUS_API_URL": f"http://127.0.0.1:{mock_port}/send",
                "MARKET_FRESHNESS_FORCE": "fresh",
                "SENSITIVE_FORCE": "block",
            })
            try:
                status, raw = request(
                    f"http://127.0.0.1:{srv_port}", "POST", "/api/run", body={},
                    headers={"Content-Type": "application/json"},
                )
                self.assertEqual(status, 422)
                body = json.loads(raw)
                self.assertIn("敏感词", body["message"])
                self.assertIn("sensitive", body)
                self.assertFalse(body["sensitive"]["ok"])
                self.assertFalse(os.path.exists(record_file),
                                 "敏感词检测未通过时不应发出推送")
            finally:
                srv.terminate(); srv.wait(timeout=5)
                mock.terminate(); mock.wait(timeout=5)


class MarketEndpointTest(unittest.TestCase):
    """GET /api/market：大盘数据新鲜度状态（推送闸门同一套检查结果）。"""

    def test_market_endpoint_reports_freshness(self):
        srv_port = free_port()
        srv = start_server(srv_port, {"MARKET_FRESHNESS_FORCE": "fresh"})
        try:
            status, raw = request(f"http://127.0.0.1:{srv_port}", "GET", "/api/market")
            self.assertEqual(status, 200)
            data = json.loads(raw)
            self.assertTrue(data["freshness"]["ok"])
            # MARKET_FRESHNESS_FORCE 生效：reason 以强制结果开头。
            self.assertIn("强制结果", data["freshness"]["reason"])
            # 复盘概要：日期 / 来源 / 偏多偏空 / 四大指数（沙箱离线时为快照兜底）。
            self.assertTrue(data["date"])
            self.assertIn(data["source"], ("eastmoney", "snapshot"))
            self.assertIn(data["bias"], ("偏多", "偏空", "中性"))
            self.assertGreaterEqual(len(data["indices"]), 3)
        finally:
            srv.terminate(); srv.wait(timeout=5)


def PathRead(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


class SinaEndpointTest(unittest.TestCase):
    """GET /api/sina：端点形状（沙箱离线 → ok=False 如实返回；有网 → ok=True 带指标）。"""

    def test_sina_endpoint_shape(self):
        srv_port = free_port()
        srv = start_server(srv_port, {"SINA_TOKEN": "", "ALPHAPILOT": "0"})
        try:
            status, raw = request(f"http://127.0.0.1:{srv_port}",
                                  "GET", "/api/sina")
            self.assertEqual(status, 200)
            data = json.loads(raw)
            # 新浪 MCP 总报告：A+H 量价（ah_vp）+ 市场透视各组
            for key in ("ok", "n", "pulled_at", "errors"):
                self.assertIn(key, data)
            # 显示配置与 supervisor health 由 overview 直返（alpha-lab 管道）
            for key in ("display_config", "health"):
                self.assertIn(key, data)
            dc = data["display_config"]
            self.assertEqual(dc["cn_breadth"]["label"], "A股涨跌")
            self.assertEqual(dc["ah_vp"]["metrics"]["pct"]["decimals"], 2)
            self.assertEqual([p["key"] for p in dc["periods"]],
                             ["week", "month", "quarter"])
            self.assertEqual(data["ah_target"], 30)
            if data["ok"]:
                self.assertGreater(data["n"], 0)
                self.assertIsInstance(data.get("errors"), dict)
                if "ah_vp" in data:
                    self.assertGreaterEqual(data["ah_vp"]["n_pairs"], 1)
            else:
                # 测试环境无 SINA_TOKEN → ok=False 如实带 error；绝不 500
                self.assertTrue(data.get("error"))
                self.assertNotIn("ashare", data)
        finally:
            srv.terminate()
            srv.wait(timeout=5)


    def test_alphapilot_endpoint_reports_unconfigured(self):
        srv_port = free_port()
        srv = start_server(srv_port, {"ALPHAPILOT": "1", "ALPHAPILOT_ACCESS_TOKEN": "",
                                      "ALPHAPILOT_REFRESH_TOKEN": "", "ALPHAPILOT_CLIENT_ID": ""})
        try:
            status, raw = request(f"http://127.0.0.1:{srv_port}", "GET", "/api/alphapilot?check=1")
            self.assertEqual(status, 200)
            data = json.loads(raw)
            self.assertFalse(data["ok"])
            self.assertFalse(data["configured"])
            self.assertTrue(data["checked"])
            self.assertIn("OAuth", data["error"])
            self.assertEqual(data["datasets"], {"a": "kline/1d/cn", "h": "kline/1d/hk"})
        finally:
            srv.terminate()
            srv.wait(timeout=5)


if __name__ == "__main__":
    unittest.main(verbosity=2)
