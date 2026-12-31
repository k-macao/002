#!/usr/bin/env python3
"""Retro Design System 随机推送主题回归。

覆盖：53 套目录、随机/指定/关闭开关、对比度、CSS 无外部依赖、
Hallmark 闸门兼容、build_html 只换装饰不改可见内容，以及
两条推送链路每次只抽一套、整轮分页共用一套。
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import random
import re
import unittest
from html.parser import HTMLParser
from unittest import mock

import hallmark_deai
import hk_radar
import indicator_lab
import push_brief
import retro_themes
import server
import sources

EXPECTED_SLUGS = """
01-mac-system-7 02-windows-95 03-windows-xp-luna 04-aqua-osx 05-amiga-workbench
06-nextstep 07-beos 08-teletext 09-crt-phosphor 10-dos-cga 11-8bit-arcade
12-frutiger-aero 13-winamp-skin 14-geocities-web10 15-cassette-futurism
16-vaporwave 17-memphis 18-ps1-tech 19-os2-warp 20-macos9-platinum
21-web20-glossy 22-gameboy-dmg 23-braun-rams 24-tron-vector 25-vhs-tracking
26-risograph 27-ibm-3270 28-nethack-ascii 29-templeos 30-bbs-ansi
31-midnight-commander 32-matrix-rain 33-btop-meters 34-c64-basic
35-flat-2013 36-glassmorphism 37-neumorphism 38-blueprint-cad
39-claymorphism 40-brutalist-web 41-swiss-intl 42-bauhaus
43-pop-art-lichtenstein 44-op-art 45-hypnagogic 46-monochrome-zen
47-default-browser 48-wireframe-sketch 49-glitch-databend 50-y2k-chrome
51-duotone-poster 52-grid-paper 53-maximalist-banners
""".split()


class _VisibleText(HTMLParser):
    """只抽可见文本，忽略 style/script；用于证明换肤不改正文。"""

    def __init__(self):
        super().__init__()
        self.parts: list[str] = []
        self._hidden = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("style", "script"):
            self._hidden += 1

    def handle_endtag(self, tag):
        if tag in ("style", "script") and self._hidden:
            self._hidden -= 1

    def handle_data(self, data):
        if not self._hidden:
            self.parts.append(data)


def visible_text(markup: str) -> str:
    parser = _VisibleText()
    parser.feed(markup)
    return re.sub(r"\s+", " ", " ".join(parser.parts)).strip()


def build_fixture(theme="__none__"):
    """注入三市场快照并切断外部取数，快速构建一份确定性推送。"""
    brief = {"金十数据": [{"title": "半导体板块大涨，算力需求旺盛", "url": ""}]}
    kwargs = dict(
        review={}, hk_review={}, us_review={}, radar=False,
        max_length=100000,
    )
    if theme != "__none__":
        kwargs["retro_theme"] = theme
    with mock.patch.object(sources, "analyze_big_v", return_value={}), \
         mock.patch.object(sources, "_quant_report", return_value=None), \
         mock.patch.object(sources, "analyze_indie_radar", return_value=None), \
         mock.patch.object(hk_radar, "collect_live_signals", return_value=[]):
        return sources.build_html(brief, **kwargs)


class CatalogTest(unittest.TestCase):
    def test_all_53_reference_slugs_are_present(self):
        self.assertEqual(len(EXPECTED_SLUGS), 53)
        self.assertEqual([t["slug"] for t in retro_themes.THEMES], EXPECTED_SLUGS)
        self.assertEqual([t["id"] for t in retro_themes.THEMES], list(range(1, 54)))
        self.assertEqual(len(retro_themes.THEME_BY_SLUG), 53)
        self.assertEqual(len(retro_themes.THEME_BY_ID), 53)

    def test_source_license_and_paths(self):
        self.assertEqual(retro_themes.SOURCE["license"], "MIT")
        self.assertIn("NovusGFX/retro-design-system", retro_themes.SOURCE["project"])
        root = retro_themes.__file__.rsplit("/", 1)[0]
        with open(f"{root}/{retro_themes.SOURCE['license_file']}", encoding="utf-8") as fh:
            self.assertIn("Copyright (c) 2026 NovusGFX", fh.read())
        for theme in retro_themes.THEMES:
            self.assertTrue(theme["path"].startswith("styles/"))
            self.assertIn(theme["slug"], theme["url"])


class SelectionTest(unittest.TestCase):
    def test_seeded_random_is_deterministic_and_covers_catalog(self):
        rng_a = random.Random(7)
        rng_b = random.Random(7)
        a = [retro_themes.random_theme(rng_a)["slug"] for _ in range(80)]
        b = [retro_themes.random_theme(rng_b)["slug"] for _ in range(80)]
        self.assertEqual(a, b)
        self.assertGreater(len(set(a)), 20)
        self.assertTrue(set(a) <= set(EXPECTED_SLUGS))

    def test_resolve_by_slug_id_name_and_off(self):
        self.assertEqual(retro_themes.get_theme("02-windows-95")["id"], 2)
        self.assertEqual(retro_themes.get_theme("2")["slug"], "02-windows-95")
        self.assertEqual(retro_themes.get_theme("Windows 95")["slug"], "02-windows-95")
        self.assertIsNone(retro_themes.get_theme("not-a-theme"))
        for off in (None, False, "", "off", "none", "0"):
            self.assertIsNone(retro_themes.get_theme(off))

    def test_push_env_defaults_random_and_honors_override(self):
        seeded = retro_themes.theme_for_push(env={}, rng=random.Random(11))
        again = retro_themes.theme_for_push(env={}, rng=random.Random(11))
        self.assertEqual(seeded["slug"], again["slug"])
        self.assertIn(seeded["slug"], EXPECTED_SLUGS)
        self.assertIsNone(retro_themes.theme_for_push(env={"RETRO_THEME": "off"}))
        self.assertEqual(
            retro_themes.theme_for_push(env={"RETRO_THEME": "9"})["slug"],
            "09-crt-phosphor",
        )
        fallback = retro_themes.theme_for_push(
            env={"RETRO_THEME": "invalid"}, rng=random.Random(3))
        self.assertIn(fallback["slug"], EXPECTED_SLUGS)


class ThemeQualityTest(unittest.TestCase):
    def test_text_contrast_is_readable(self):
        for theme in retro_themes.THEMES:
            with self.subTest(theme=theme["slug"]):
                self.assertGreaterEqual(
                    retro_themes._contrast(theme["ink"], theme["paper"]), 4.5)
                self.assertGreaterEqual(
                    retro_themes._contrast(theme["muted"], theme["paper"]), 4.5)
                self.assertGreaterEqual(
                    retro_themes._contrast(theme["on_accent"], theme["accent"]), 4.5)
                self.assertGreaterEqual(
                    retro_themes._contrast(theme["ink"], theme["lift"]), 4.5)
                self.assertGreaterEqual(
                    retro_themes._contrast(theme["muted"], theme["lift"]), 4.5)
                self.assertGreaterEqual(
                    retro_themes._contrast(theme["up"], theme["paper"]), 4.5)
                self.assertGreaterEqual(
                    retro_themes._contrast(theme["down"], theme["paper"]), 4.5)

    def test_css_is_self_contained_and_balanced(self):
        for theme in retro_themes.THEMES:
            css = retro_themes.render_css(theme)
            with self.subTest(theme=theme["slug"]):
                self.assertIn(f'data-retro-theme="{theme["slug"]}"', css)
                self.assertIn("--rz-paper:", css)
                self.assertIn("--rz-accent:", css)
                self.assertIn(theme["paper"], css)
                self.assertNotIn("<script", css.lower())
                self.assertNotIn("http://", css)
                self.assertNotIn("https://", css)
                self.assertNotIn("url(", css)
                self.assertEqual(css.count("{"), css.count("}"))
                self.assertLess(len(css), 7000)
        self.assertEqual(retro_themes.render_css(None), "")

    def test_all_themes_pass_hallmark_after_polish(self):
        sample = (
            "<style>/* Hallmark · de-AI floor · test */"
            "body{font-family:Arial}.bg{background:#fff}.card{padding:8px}"
            ".tag{background:#b5e61d}.txt{font-size:13px}</style>"
            '<div class="bg"><div class="card"><div class="hdr">'
            '<span class="tag">测试</span></div>'
            '<div class="txt">事实 123 '
            '<a href="https://example.com">原文</a></div></div></div>'
        )
        for theme in retro_themes.THEMES:
            with self.subTest(theme=theme["slug"]):
                report = hallmark_deai.polish(
                    retro_themes.render_css(theme) + sample, surface="push")
                floors = [f for f in report["after"]["findings"]
                          if f["tier"] == "Floor"]
                self.assertEqual(floors, [])


class BuildIntegrationTest(unittest.TestCase):
    def test_theme_changes_only_decoration(self):
        base = build_fixture()
        themed = build_fixture("02-windows-95")
        self.assertNotIn("data-retro-theme", base)
        self.assertIn('data-retro-theme="02-windows-95"', themed)
        self.assertIn("AI 每日总结", themed)
        self.assertIn("作者：八爪 AI", themed)
        self.assertEqual(visible_text(base), visible_text(themed))

    def test_off_and_unknown_do_not_inject_theme(self):
        for value in (None, "off", "not-a-theme"):
            with self.subTest(value=value):
                self.assertNotIn("data-retro-theme", build_fixture(value))

    def test_every_theme_can_render_same_brief(self):
        texts = set()
        for theme in retro_themes.THEMES:
            with self.subTest(theme=theme["slug"]):
                out = build_fixture(theme["slug"])
                self.assertIn(f'data-retro-theme="{theme["slug"]}"', out)
                self.assertIn("AI 看盘", out)
                texts.add(visible_text(out))
        self.assertEqual(len(texts), 1)


class PushIntegrationTest(unittest.TestCase):
    """push_brief.main() 每次只抽一套；多页推送每页同一套。"""

    def _run_main(self, cap, theme):
        sent = []
        env = {
            "PUSHPLUS_TOKEN": "fake-token", "AH_PAIRS": "0", "JIN10": "0",
            "SINA": "0", "SKIP_MARKET_CHECK": "1",
        }
        pick_patcher = mock.patch.object(retro_themes, "random_theme", return_value=theme)
        patches = [
            mock.patch.dict(os.environ, env, clear=False),
            mock.patch.object(push_brief.sources, "collect_all", return_value={
                "金十数据": [{"title": "半导体板块大涨，算力需求旺盛", "url": ""}]}),
            mock.patch.object(push_brief.sources, "collect_market_for_push",
                              return_value=({}, {"ok": True, "reason": "ok",
                                                 "market_date": "2026-12-31"})),
            mock.patch.object(push_brief.sources, "pushplus_quota", return_value=(cap, 20)),
            mock.patch.object(push_brief.sources, "analyze_ashare", return_value={}),
            mock.patch.object(push_brief.sources, "analyze_hk", return_value={}),
            mock.patch.object(push_brief.sources, "analyze_us", return_value={}),
            mock.patch.object(push_brief.sources, "_quant_report", return_value=None),
            mock.patch.object(push_brief.sources, "analyze_big_v", return_value={}),
            mock.patch.object(push_brief.sources, "INDIE_RADAR_ENABLED", False),
            mock.patch.object(indicator_lab, "analyze", return_value=None),
            mock.patch.object(push_brief.signal_scorecard, "resolve"),
            mock.patch.object(push_brief.signal_scorecard, "review_line", return_value=""),
            mock.patch.object(push_brief.sources, "scorecard_entries", return_value=[]),
            mock.patch.object(push_brief.signal_scorecard, "record", return_value=0),
            mock.patch.object(push_brief.sources, "write_brief_history"),
            mock.patch.object(push_brief, "urlopen",
                              side_effect=lambda req, timeout=None: _FakeResponse(sent, req)),
        ]
        with contextlib.ExitStack() as stack:
            pick = stack.enter_context(pick_patcher)
            for patcher in patches:
                stack.enter_context(patcher)
            rc = push_brief.main()
        return rc, sent, pick

    def test_each_push_gets_one_theme_and_pagination_keeps_it(self):
        first = retro_themes.get_theme("02-windows-95")
        second = retro_themes.get_theme("09-crt-phosphor")
        rc1, sent1, pick1 = self._run_main(98000, first)
        rc2, sent2, pick2 = self._run_main(8000, second)

        self.assertEqual((rc1, rc2), (0, 0))
        self.assertEqual(pick1.call_count, 1)
        self.assertEqual(pick2.call_count, 1)
        self.assertEqual(len(sent1), 1)
        self.assertIn('data-retro-theme="02-windows-95"', sent1[0]["content"])
        self.assertGreater(len(sent2), 1)
        for payload in sent2:
            self.assertLessEqual(len(payload["content"]), 8000)
            self.assertIn('data-retro-theme="09-crt-phosphor"', payload["content"])
            self.assertNotIn('data-retro-theme="02-windows-95"', payload["content"])


class _FakeResponse:
    def __init__(self, sent, request):
        sent.append(json.loads(request.data.decode("utf-8")))

    def read(self):
        return b'{"code":200,"msg":"ok","data":"ok"}'

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class ServerIntegrationTest(unittest.TestCase):
    def test_manual_push_uses_selected_theme_and_returns_it(self):
        theme = retro_themes.get_theme("41-swiss-intl")
        handler = object.__new__(server.Handler)
        handler.path = "/api/run"
        handler.headers = {"Content-Length": "0"}
        handler.rfile = io.BytesIO(b"")
        handler.send_json = mock.Mock()
        response = mock.MagicMock()
        response.__enter__.return_value.read.return_value = b'{"code":200}'
        with mock.patch.dict(os.environ, {"PUSHPLUS_TOKEN": "fake", "SINA": "0"}), \
             mock.patch.object(server, "get_market",
                               return_value={"market": {}, "freshness": {"ok": True}}), \
             mock.patch.object(server, "get_brief", return_value={}), \
             mock.patch.object(server.sources, "analyze_ashare", return_value={}), \
             mock.patch.object(server.sources, "build_html", return_value="内容") as build, \
             mock.patch.object(server.sensitive, "skip_enabled", return_value=True), \
             mock.patch.object(server.sensitive, "check_push",
                               return_value={"ok": True, "reason": ""}), \
             mock.patch.object(server.hallmark_deai, "check_push",
                               return_value={"ok": True, "content": "内容", "reason": "", "mode": "off"}), \
             mock.patch.object(server.humanizer_zh, "check_push",
                               return_value={"ok": True, "content": "内容", "reason": "", "mode": "off"}), \
             mock.patch.object(server.retro_themes, "theme_for_push", return_value=theme), \
             mock.patch.object(server, "urlopen", return_value=response):
            handler.do_POST()

        self.assertIs(build.call_args.kwargs["retro_theme"], theme)
        status, payload = handler.send_json.call_args.args
        self.assertEqual(status, 200)
        self.assertEqual(payload["theme"]["slug"], "41-swiss-intl")


if __name__ == "__main__":
    unittest.main(verbosity=2)
