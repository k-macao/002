#!/usr/bin/env python3
"""WeChat Formatter 集成回归：模板引擎、AI 配置、HTML 安全与微信草稿链路。"""
import json
import os
import shutil
import subprocess
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

import wechat_formatter as wf


class AiFormatTest(unittest.TestCase):
    def test_system_prompt_preserves_content_contract(self):
        prompt = wf.AI_FORMAT_SYSTEM_PROMPT
        self.assertIn("绝不改写原文内容", prompt)
        self.assertIn("绝不删除任何内容", prompt)
        self.assertIn("只输出最终的 Markdown", prompt)
        self.assertGreaterEqual(wf.MAX_AI_INPUT_LENGTH, 15000)

    def test_build_ai_endpoint(self):
        self.assertEqual(
            wf.build_ai_endpoint("deepseek", "https://api.deepseek.com"),
            "https://api.deepseek.com/v1/chat/completions",
        )
        self.assertEqual(
            wf.build_ai_endpoint("openrouter", "https://openrouter.ai/api/v1"),
            "https://openrouter.ai/api/v1/chat/completions",
        )
        self.assertEqual(
            wf.build_ai_endpoint("anthropic", "https://api.anthropic.com/v1"),
            "https://api.anthropic.com/v1/messages",
        )
        self.assertEqual(
            wf.build_ai_endpoint("openai", "https://example.com/v1/chat/completions"),
            "https://example.com/v1/chat/completions",
        )
        self.assertEqual(
            wf.build_ai_endpoint("openai", "https://api.openai.com"),
            "https://api.openai.com/v1/chat/completions",
        )
        self.assertEqual(
            wf.build_ai_endpoint("anthropic", "https://api.anthropic.com"),
            "https://api.anthropic.com/v1/messages",
        )

    def test_resolve_deepseek_uses_server_key_only(self):
        with mock.patch.dict(os.environ, {
            "DEEPSEEK_API_KEY": "secret-key",
            "DEEPSEEK_API_BASE_URL": "https://api.deepseek.com",
            "DEEPSEEK_MODEL": "deepseek-chat",
        }, clear=False):
            config = wf.resolve_ai_config({"provider_type": "deepseek"})
        self.assertEqual(config["provider"], "deepseek")
        self.assertEqual(config["api_key"], "secret-key")
        self.assertTrue(config["endpoint"].endswith("/v1/chat/completions"))
        with self.assertRaises(wf.WeChatFormatterError):
            wf.resolve_ai_config({"provider_type": "deepseek", "api_key": "user-key"})

    def test_resolve_deepseek_without_key_is_503(self):
        with mock.patch.dict(os.environ, {"DEEPSEEK_API_KEY": ""}, clear=False):
            with self.assertRaises(wf.WeChatFormatterError) as caught:
                wf.resolve_ai_config({"provider_type": "deepseek"})
        self.assertEqual(caught.exception.status, 503)
        self.assertEqual(caught.exception.code, "not_configured")

    def test_resolve_third_party_requires_key_and_validates_url(self):
        with mock.patch.object(wf, "_validate_public_https_url", side_effect=lambda url, allow_private=False: url):
            config = wf.resolve_ai_config({
                "provider_type": "openrouter",
                "api_key": "user-key",
                "model": "openai/gpt-4o-mini",
            })
        self.assertEqual(config["base_url"], wf.OPENROUTER_BASE_URL)
        self.assertEqual(config["api_key"], "user-key")
        with self.assertRaises(wf.WeChatFormatterError):
            wf.resolve_ai_config({"provider_type": "openai", "model": "gpt-4o-mini"})

    def test_build_ai_request_shapes(self):
        body, headers = wf.build_ai_request(
            {"provider": "anthropic", "model": "claude", "api_key": "k"}, "# T"
        )
        payload = json.loads(body.decode("utf-8"))
        self.assertEqual(headers["x-api-key"], "k")
        self.assertIn("system", payload)
        body, headers = wf.build_ai_request(
            {"provider": "openrouter", "model": "m", "api_key": "k"}, "# T"
        )
        payload = json.loads(body.decode("utf-8"))
        self.assertTrue(headers["Authorization"].endswith("k"))
        self.assertEqual(payload["messages"][0]["role"], "system")
        body, _ = wf.build_ai_request(
            {"provider": "openai", "model": "o3-mini", "api_key": "k"}, "# T"
        )
        self.assertEqual(json.loads(body.decode("utf-8"))["messages"][0]["role"], "developer")
        body, _ = wf.build_ai_request(
            {"provider": "anthropic", "model": "claude-sonnet-4-5", "api_key": "k"}, "# T"
        )
        self.assertEqual(json.loads(body.decode("utf-8"))["max_tokens"], 64000)

    def test_unwrap_and_validate_ai_markdown(self):
        source = "# 标题\n\n正文 [链接](https://example.com) ![图](https://example.com/a.png)\n\n```js\nx\n```"
        wrapped = "```markdown\n" + source + "\n```"
        self.assertEqual(wf.unwrap_ai_markdown(wrapped), source)
        self.assertEqual(wf.validate_ai_markdown(source, wrapped), source)
        structural = source.replace("## 标题", "> 标题").replace("# 标题", "## 标题")
        structural = structural.replace("正文", "**正文**", 1)
        structural = structural.replace("\n\n```js", "\n\n---\n\n```js")
        self.assertEqual(wf.validate_ai_markdown(source, structural), structural)
        with self.assertRaises(wf.WeChatFormatterError):
            wf.validate_ai_markdown(source, source.replace("正文", "被改写的正文"))
        with self.assertRaises(wf.WeChatFormatterError):
            wf.validate_ai_markdown(source, source.replace("x\n```", "y\n```"))
        with self.assertRaises(wf.WeChatFormatterError):
            wf.validate_ai_markdown(source, "# 只有标题")
        with self.assertRaises(wf.WeChatFormatterError):
            wf.validate_ai_markdown(source, "")

    def test_local_format_only_changes_structure(self):
        source = "# 标题\n### 跳级\n第一段\n第二段"
        result = wf.format_markdown_locally(source)
        self.assertIn("# 标题", result)
        self.assertIn("## 跳级", result)
        self.assertIn("第一段", result)
        self.assertIn("第二段", result)
        self.assertNotIn("### 跳级", result)

    def test_public_ai_url_rejects_http_and_loopback(self):
        for url in ("http://example.com", "https://127.0.0.1/v1", "https://localhost/v1"):
            with self.assertRaises(wf.WeChatFormatterError):
                wf._validate_public_https_url(url)

    def test_ai_stream_does_not_follow_redirects(self):
        hits = []

        class RedirectHandler(BaseHTTPRequestHandler):
            def do_POST(self):
                hits.append(self.path)
                self.send_response(302)
                self.send_header("Location", "http://127.0.0.1:9/secret")
                self.end_headers()

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), RedirectHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            config = {
                "provider": "openai",
                "model": "gpt-4o-mini",
                "api_key": "secret",
                "endpoint": f"http://127.0.0.1:{server.server_port}/start",
            }
            with self.assertRaises(wf.WeChatFormatterError) as caught:
                wf.open_ai_stream(config, "# T")
            self.assertEqual(caught.exception.code, "redirect_not_allowed")
            self.assertEqual(hits, ["/start"])
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)


class SafeHtmlTest(unittest.TestCase):
    def test_script_and_event_handlers_are_removed(self):
        raw = '''<section style="color:red" onclick="evil()"><script>alert(1)</script>
        <p onmouseover="evil()">Hello <b>world</b></p>
        <img src="https://example.com/a.png" onerror="evil()">
        <a href="javascript:evil()">bad</a><iframe src="https://evil.example"></iframe></section>'''
        cleaned = wf.sanitize_wechat_html(raw)
        self.assertNotIn("script", cleaned)
        self.assertNotIn("onclick", cleaned)
        self.assertNotIn("onerror", cleaned)
        self.assertNotIn("javascript:", cleaned)
        self.assertNotIn("iframe", cleaned)
        self.assertIn('style="color:red"', cleaned)
        self.assertIn("<b>world</b>", cleaned)
        self.assertIn('src="https://example.com/a.png"', cleaned)

    def test_unknown_tags_unwrap_but_keep_text(self):
        cleaned = wf.sanitize_wechat_html("<p>正文<custom>保留文字</custom></p>")
        self.assertIn("保留文字", cleaned)
        self.assertNotIn("custom", cleaned)

    def test_malformed_html_falls_back_to_text(self):
        cleaned = wf.sanitize_wechat_html("<p>unclosed")
        self.assertIn("unclosed", cleaned)

    def test_unsafe_link_and_svg_data_image_are_removed(self):
        cleaned = wf.sanitize_wechat_html(
            '<a href="data:text/html,<script>alert(1)</script>">x</a>'
            '<a href="https://example.com">safe</a>'
            '<img src="data:image/svg+xml;base64,PHN2Zz4=">'
            '<img src="data:image/png;base64,aGVsbG8=">'
        )
        self.assertNotIn("data:text/html", cleaned)
        self.assertNotIn("data:image/svg", cleaned)
        self.assertIn('href="https://example.com"', cleaned)
        self.assertIn("data:image/png;base64", cleaned)


class ImageAndWeChatTest(unittest.TestCase):
    def test_decode_data_image(self):
        data, ext = wf.decode_data_image("data:image/png;base64,aGVsbG8=")
        self.assertEqual(data, b"hello")
        self.assertEqual(ext, "png")
        with self.assertRaises(wf.WeChatFormatterError):
            wf.decode_data_image("https://example.com/a.png")

    def test_build_multipart_contains_media_part(self):
        body, content_type = wf.build_multipart({}, "media", "a.png", b"abc", "image/png")
        self.assertIn("multipart/form-data; boundary=", content_type)
        self.assertIn(b'name="media"; filename="a.png"', body)
        self.assertIn(b"abc", body)

    def test_process_images_replaces_uploaded_sources(self):
        html = '<p><img src="https://cdn.example/a.png" style="max-width:100%"></p>'
        with mock.patch.object(wf, "fetch_remote_image", return_value=b"img"), \
             mock.patch.object(wf, "prepare_wechat_image", return_value=b"img"), \
             mock.patch.object(wf, "upload_wechat_image", return_value="https://mmbiz.qpic.cn/a") as upload:
            result, warnings = wf.process_wechat_images("token", html)
        self.assertIn('src="https://mmbiz.qpic.cn/a"', result)
        self.assertIn('data-src="https://mmbiz.qpic.cn/a"', result)
        self.assertEqual(warnings, [])
        upload.assert_called_once()

    def test_process_images_skips_failed_image_with_warning(self):
        html = '<p><img src="https://cdn.example/a.png"></p>'
        with mock.patch.object(wf, "fetch_remote_image", side_effect=wf.WeChatFormatterError("下载失败")):
            result, warnings = wf.process_wechat_images("token", html)
        self.assertEqual(result, html)
        self.assertTrue(any("下载失败" in item for item in warnings))

    def test_token_error_extracts_whitelist_ip(self):
        class FakeResponse:
            def __init__(self, payload): self.payload = payload
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def read(self): return self.payload

        payload = json.dumps({
            "errcode": 40164,
            "errmsg": "invalid ip 1.2.3.4, not in whitelist",
        }).encode()
        with mock.patch("urllib.request.urlopen", return_value=FakeResponse(payload)):
            with self.assertRaises(wf.WeChatApiError) as caught:
                wf.get_wechat_access_token("wx123456", "secret")
        self.assertEqual(caught.exception.errcode, 40164)
        self.assertEqual(caught.exception.detected_ip, "1.2.3.4")
        self.assertIn("1.2.3.4", str(caught.exception))

    def test_sync_draft_success_uses_transient_credentials(self):
        payload = {
            "title": "测试文章",
            "html": "<section><p>正文</p><script>alert(1)</script></section>",
            "markdown": "# 测试文章\n\n正文",
            "config": {"appId": "wx123456", "appSecret": "secret", "author": "八爪"},
        }
        with mock.patch.object(wf, "get_wechat_access_token", return_value="token") as token, \
             mock.patch.object(wf, "process_wechat_images", return_value=("<section><p>正文</p></section>", [])), \
             mock.patch.object(wf, "prepare_wechat_image", return_value=b"cover"), \
             mock.patch.object(wf, "upload_wechat_cover", return_value="thumb") as cover, \
             mock.patch.object(wf, "create_wechat_draft", return_value="media-id") as draft:
            result = wf.sync_wechat_draft(payload)
        self.assertTrue(result["success"])
        self.assertEqual(result["mediaId"], "media-id")
        token.assert_called_once_with("wx123456", "secret")
        cover.assert_called_once()
        draft.assert_called_once_with("token", "测试文章", "<section><p>正文</p></section>",
                                      "thumb", "八爪", "测试文章 正文")
        self.assertNotIn("appSecret", result)

    def test_sync_requires_credentials_and_content(self):
        with self.assertRaises(wf.WeChatFormatterError):
            wf.sync_wechat_draft({"html": "<p>x</p>", "config": {}})
        with self.assertRaises(wf.WeChatFormatterError):
            wf.sync_wechat_draft({
                "html": "",
                "config": {"appId": "wx123456", "appSecret": "secret"},
            })

    def test_diagnose_ip_status_shapes(self):
        with mock.patch.object(wf, "get_wechat_access_token", return_value="token"):
            ok = wf.diagnose_wechat_ip({"config": {"appId": "wx123456", "appSecret": "secret"}})
        self.assertEqual(ok["status"], "authorized")
        error = wf.WeChatApiError("bad ip", 40164, "5.6.7.8", "invalid ip")
        with mock.patch.object(wf, "get_wechat_access_token", side_effect=error):
            result = wf.diagnose_wechat_ip({"config": {"appId": "wx123456", "appSecret": "secret"}})
        self.assertEqual(result["status"], "invalid_ip")
        self.assertEqual(result["detectedIp"], "5.6.7.8")

    def test_default_cover_is_real_png(self):
        data = wf.default_cover_bytes()
        self.assertTrue(data.startswith(b"\x89PNG\r\n\x1a\n"))
        self.assertGreater(len(data), 100)
        prepared = wf.prepare_wechat_image(data, cover=True)
        self.assertTrue(wf._is_jpeg(prepared) or wf._is_png(prepared))
        self.assertLessEqual(len(prepared), wf.MAX_WECHAT_IMAGE_BYTES)

    def test_oversized_cover_without_converter_fails_clearly(self):
        data = b"\x89PNG\r\n\x1a\n" + b"0" * (wf.MAX_WECHAT_IMAGE_BYTES + 1)
        with mock.patch.object(wf, "_imagemagick_convert", return_value=None):
            with self.assertRaises(wf.WeChatFormatterError) as caught:
                wf.prepare_wechat_image(data, cover=True)
        self.assertEqual(caught.exception.code, "image_too_large")


@unittest.skipUnless(shutil.which("node"), "Node.js 未安装，跳过浏览器引擎执行测试")
class TemplateEngineBundleTest(unittest.TestCase):
    def test_bundle_has_72_templates_and_inline_styles(self):
        script = r"""
const fs = require('fs');
const vm = require('vm');
const ctx = { console };
vm.createContext(ctx);
vm.runInContext(fs.readFileSync(process.argv[1], 'utf8'), ctx);
const e = ctx.WeChatFormatterEngine;
if (!e || e.allTemplates.length !== 72) throw new Error('template count');
if (e.groupedTemplates.length !== 6) throw new Error('category count');
if (new Set(e.allTemplates.map(t => t.id)).size !== 72) throw new Error('duplicate id');
if (e.groupedTemplates.some(g => g.templates.length !== 12)) throw new Error('category size');
const tweaks = {
  fontSize: 16, lineHeight: 1.8, paragraphSpacing: 16,
  firstLineIndent: false, pagePaddingTop: 16, pagePaddingRight: 16,
  pagePaddingBottom: 16, pagePaddingLeft: 16, letterSpacing: 0,
  imageRadius: 8, themeColor: '#ff6f9f', h1Layout: 'center', h2Layout: 'left'
};
for (const template of e.allTemplates) {
  const html = e.renderArticle('# 标题\n\n正文 **加粗**\n\n- 列表', template, tweaks);
  if (!html.includes('style=') || !html.includes('加粗')) {
    throw new Error('render failed: ' + template.id);
  }
}
console.log(JSON.stringify({ templates: e.allTemplates.length, groups: e.groupedTemplates.length, rendered: e.allTemplates.length }));
"""
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "wechat-formatter", "engine.js")
        result = subprocess.run(
            ["node", "-e", script, path], capture_output=True, text=True, timeout=20, check=True
        )
        payload = json.loads(result.stdout.strip().splitlines()[-1])
        self.assertEqual(payload["templates"], 72)
        self.assertEqual(payload["groups"], 6)
        self.assertEqual(payload["rendered"], 72)


if __name__ == "__main__":
    unittest.main()
