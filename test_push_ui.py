#!/usr/bin/env python3
"""五步推送设计系统：间距、配色、图标、字体、图表与容量页壳回归。"""
import re
import unittest

import push_brief
import push_ui


class PushDesignSystemTest(unittest.TestCase):
    def test_type_scale_and_semantic_tokens(self):
        css = push_ui.base_css()
        self.assertIn("--accent-ink:", css)
        self.assertIn("body,td{font-size:13px", css)
        self.assertIn(".txt{margin:0 0 12px;color:var(--ink);font-size:15px", css)
        self.assertIn(".sub,.ftr,.idx-n,.idx-c,.page-note,.page-author{font-size:11px}", css)
        self.assertIn(".idx-p{font-size:20px", css)
        # 组件层不再各写一套字面色；颜色全部走语义 token。
        component_css = css[css.index("}", css.index(":root{")) + 1:]
        self.assertEqual(re.findall(r"#[0-9a-fA-F]{3,8}", component_css), [])

    def test_icons_share_size_stroke_and_accessible_label(self):
        for name in push_ui._ICON_SHAPES:
            with self.subTest(icon=name):
                markup = push_ui.icon(name)
                self.assertIn('viewBox="0 0 20 20"', markup)
                self.assertIn('aria-hidden="true"', markup)
                self.assertNotIn("<script", markup)
        css = push_ui.base_css()
        self.assertIn(".ui-icon{width:16px;height:16px", css)
        self.assertIn("stroke-width:1.5", css)
        self.assertIn("stroke-linecap:round", css)

    def test_header_decoration_is_idempotent(self):
        raw = '<div class="hdr"><span class="tag">AI 每日总结</span><span class="sub">辅助</span></div>'
        once = push_ui.decorate_headers(raw)
        twice = push_ui.decorate_headers(once)
        self.assertEqual(once, twice)
        self.assertIn('<span class="section-head"><svg class="ui-icon"', once)
        self.assertIn('<span class="tag">AI 每日总结</span>', once)
        self.assertEqual(once.count("ui-icon"), 1)

    def test_compact_sheet_keeps_only_rendered_components(self):
        markup = ('<div class="card"><div class="hdr"><span class="section-head">'
                  '<span class="tag">AI 每日总结</span></span></div>'
                  '<div class="txt">事实 <b>123</b></div></div>')
        css = push_ui.base_css(compact=True, markup=markup)
        self.assertIn(".card", css)
        self.assertIn(".txt", css)
        self.assertNotIn(".sina-ah-push-table", css)
        self.assertNotIn(".heat-grid", css)
        self.assertLess(len(css), len(push_ui.base_css()))

    def test_pagination_compacts_only_the_design_shell(self):
        body = '<div class="bg"><div class="card">事实 123</div></div>'
        full = push_ui.base_css() + body
        compact = push_brief._compact_paginated_shell(full)
        self.assertLess(len(compact), len(full))
        self.assertTrue(compact.endswith(body))
        foreign = '<style>x</style>' + body
        self.assertEqual(push_brief._compact_paginated_shell(foreign), foreign)


if __name__ == "__main__":
    unittest.main()
