#!/usr/bin/env python3
"""新浪 A+H 字符表格、图形与推送分页（离线）。"""
from html import unescape
from html.parser import HTMLParser
from pathlib import Path
import re
import unittest

import ah_analysis
import ah_pairs
import push_brief
import sina_ah_view as view

ROOT = Path(__file__).resolve().parent


class TableParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.stack = []
        self.errors = []
        self.pairs = []
        self.sides = []
        self.ai = 0
        self.tables = 0
        self.heads = 0
        self.periods = []
        self.row_colors = []
        self.overviews = 0
        self.summaries = 0
        self.texts = 0

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag in ('table', 'tbody', 'tr'):
            self.stack.append(tag)
        if tag == 'table':
            self.tables += 1
        if tag == 'thead':
            self.heads += 1
        if tag == 'tbody' and 'data-pair' in attrs:
            self.pairs.append(attrs['data-pair'])
        if tag == 'tr' and 'data-side' in attrs:
            self.sides.append(attrs['data-side'])
            if attrs.get('bgcolor'):
                self.row_colors.append(attrs['bgcolor'])
        if tag == 'tr' and attrs.get('data-ai'):
            self.ai += 1
        if 'data-period' in attrs:
            self.periods.append(attrs['data-period'])
        if attrs.get('data-sina-ah-overview'):
            self.overviews += 1
        if attrs.get('data-sina-ah-summary'):
            self.summaries += 1
        if attrs.get('data-sina-ah-text'):
            self.texts += 1

    def handle_endtag(self, tag):
        if tag in ('table', 'tbody', 'tr'):
            if not self.stack or self.stack[-1] != tag:
                self.errors.append(f'unbalanced {tag}: {self.stack}')
            else:
                self.stack.pop()


def parse(markup):
    parser = TableParser()
    parser.feed(markup)
    parser.close()
    return parser


def pair(name='工商银行', a=1.2, h=-0.8, volume=-5.3):
    return {'name': name,
            'a': {'week': {'pct': a, 'vol_pct': volume}, 'source': '新浪财经MCP', 'as_of': '2026-12-11'},
            'h': {'week': {'pct': h, 'vol_pct': 2.1}, 'source': 'AlphaPilot', 'as_of': '2026-12-11'}}


class CharacterChartTest(unittest.TestCase):
    def test_signed_bars_and_missing(self):
        self.assertEqual(view.bar(None), '—')
        self.assertEqual(view.bar(float('nan')), '—')
        self.assertEqual(view.bar(0), '·····┼·····')
        self.assertEqual(view.bar(.2), '·····│▰····')
        self.assertEqual(view.bar(-2.1), '··▰▰▰│·····')
        self.assertEqual(view.bar(99), '·····│▰▰▰▰▰')
        self.assertEqual(view.pct(None), '—')
        self.assertEqual(view.pct(0), '0.00%')
        self.assertEqual(view.pct(-0.0), '0.00%')
        self.assertEqual(view.pct(1.2), '+1.20%')
        self.assertEqual(view.pct(-5.3), '-5.30%')

    def test_copyable_character_table(self):
        rows = [pair('工商银行', 1.2, -0.8), pair('中国银行', None, None)]
        rows[1]['a']['week']['vol_pct'] = rows[1]['h']['week']['vol_pct'] = None
        text = view.text_table(rows)
        self.assertIn('│A 价/量', text)
        self.assertIn('工商银行', text)
        self.assertIn('+1.20% / -5.30%', text)
        self.assertNotIn('— / —', text)
        self.assertIn('│—', text)
        self.assertIn('分歧', text)
        self.assertIn('缺数', text)
        self.assertIn('待行情', view.text_table(rows, static=True))
        rows[0]['ai'] = {}
        self.assertIn('分歧', view.text_table(rows))
        rows[0]['a']['week'].update(pct=100, vol_pct=-100)
        aligned = [line.split('│') for line in view.text_table(rows).splitlines() if '│' in line]
        for field in range(3):
            self.assertEqual(len({view._width(line[field]) for line in aligned}), 1)

    def test_compact_character_table_keeps_units_in_header(self):
        text = view.text_table([pair()], compact=True)
        self.assertIn('A 价/量%', text)
        self.assertIn('+1.20/-5.30', text)
        self.assertNotIn('+1.20%', text)
        aligned = [line.split('│') for line in text.splitlines() if '│' in line]
        for field in range(3):
            self.assertEqual(len({view._width(line[field]) for line in aligned}), 1)

    def test_pair_ai_omits_redundant_context_and_boilerplate(self):
        row = pair('工商银行', 1, 2)
        row['ai'] = ah_analysis.rule_pair(row)
        result = view.pair_ai(row)
        self.assertTrue(result['summary'].startswith('同涨'))
        self.assertNotIn('A/H', result['summary'])
        self.assertEqual(result['risk'], '')
        row['h'] = None
        row['ai'] = ah_analysis.rule_pair(row)
        self.assertIn('A侧', view.pair_ai(row)['summary'])
        self.assertNotIn('H侧缺数', view.pair_ai(row)['summary'])

    def test_overview_counts_missing_not_zero(self):
        pairs = [pair('同涨', 1, 2), pair('同跌', -1, -2), pair('分歧', 1, -2),
                 pair('持平', 0, 0), pair('单边', 1, None), pair('缺数', None, None)]
        self.assertEqual(view.overview(pairs), {'up': 1, 'down': 1, 'mixed': 1, 'flat': 1,
                                                'missing': 2, 'total': 6, 'complete': 4})
        self.assertEqual(view.tone(None), 'missing')
        self.assertEqual(view.tone(0), 'flat')


class PushTableTest(unittest.TestCase):
    def test_table_stripes_graphs_and_escaping(self):
        first = pair('<测试>', 1.2, -0.8)
        first['a']['month'] = {'pct': 3.1, 'vol_pct': None}
        second = pair('中国银行', -1, -2)
        second['h'] = None
        out = view.push_html({'pairs': [first, second], 'n_pairs': 2, 'complete_pairs': 1,
                              'expected_pairs': 2, 'sina_sides': 2, 'alpha_sides': 1},
                             pulled_at='10:10')
        parsed = parse(out)
        self.assertFalse(parsed.errors)
        self.assertFalse(parsed.stack)
        self.assertEqual(parsed.pairs, ['<测试>', '中国银行'])
        self.assertEqual(parsed.sides, ['a', 'h', 'a', 'h'])
        self.assertEqual(parsed.ai, 2)
        self.assertEqual(parsed.row_colors, ['#f1f6e9', '#f1f6e9', '#ffffff', '#ffffff'])
        self.assertIn('&lt;测试&gt;·A', out)
        self.assertNotIn('<测试>', out)
        self.assertIn('周 +1.20% / -5.30%', out)
        self.assertIn('月 +3.10%', out)
        self.assertNotIn('量—', out)
        self.assertIn('暂无行情', out)
        self.assertNotIn('周 —', out)
        self.assertIn('·····│▰▰···', out)
        self.assertIn('▰▰▰▰▰│·····', out)
        self.assertNotIn('来源', out)
        self.assertNotIn('截至', out)
        self.assertNotIn('AlphaPilot', out)
        self.assertNotIn('2026-12-11', out)
        self.assertIn('双边 1/2', out)
        self.assertIn('data-chart="week"', out)
        self.assertIn('data-sina-ah-text="true"', out)
        self.assertIn('A+H 量价字符表', out)
        self.assertEqual(out.count('<b>&lt;测试&gt;·A</b>'), 1)
        self.assertNotIn('<b>&lt;测试&gt;·H</b>', out)
        self.assertIn('aria-label="&lt;测试&gt;·H"', out)
        self.assertEqual(out.count('<b aria-label="AI 周解读">AI</b>'), 2)

    def test_levels_keep_week_and_ai(self):
        data = {'pairs': [pair()]}
        for side in ('a', 'h'):
            data['pairs'][0][side].update(month={'pct': 3.1, 'vol_pct': 2},
                                          quarter={'pct': -0.4, 'vol_pct': -8.1})
        for level, expected in ((0, ['week']), (1, ['week', 'month']),
                                (2, ['week', 'month', 'quarter'])):
            parsed = parse(view.push_html(data, level=level, periods=view.PERIODS[:level + 1]))
            self.assertEqual(parsed.periods, expected * 2)
            self.assertEqual(parsed.ai, 1)
            self.assertEqual(parsed.sides, ['a', 'h'])

    def test_empty_periods_and_empty_pairs_do_not_repeat_placeholders(self):
        rows = [pair('工商银行'), pair('中国银行', None, None)]
        rows[0]['h'] = None
        rows[1]['a']['week']['vol_pct'] = rows[1]['h']['week']['vol_pct'] = None
        out = view.push_html({'pairs': rows})
        self.assertNotIn('月 —', out)
        self.assertNotIn('季 —', out)
        self.assertNotIn('data-period="month"', out)
        self.assertEqual(out.count('暂无行情'), 2)
        self.assertEqual(out.count('A/H 暂无行情'), 1)
        self.assertEqual(parse(out).ai, 1)
        empty = view.push_html({'pairs': [rows[1]], 'n_pairs': 1})
        self.assertEqual(empty.count('data-sina-ah-part'), 1)
        self.assertEqual(empty.count('暂无行情'), 1)
        self.assertNotIn('<table', empty)
        self.assertNotIn('data-ai=', empty)
        self.assertNotIn('data-sina-ah-text', empty)

    def test_source_and_date_are_not_rendered(self):
        rows = [pair('工商银行'), pair('中国银行')]
        rows[1]['a'].update(source='AlphaPilot', as_of='2026-12-10')
        out = view.push_html({'pairs': rows})
        self.assertEqual(out.count('data-sina-ah-meta'), 1)
        for text in ('来源', '截至', 'AlphaPilot', '2026-12-10', '2026-12-11'):
            self.assertNotIn(text, out)

    def test_public_source_only_title_is_honest(self):
        """全侧为公开源（东财日K兜底）→ 标题如实标「公开源日K」；
        含新浪 MCP 侧 → 沿用原标题；来源未标注的存量结构 → 沿用原标题（兼容）。"""
        rows = [pair('工商银行'), pair('中国银行')]
        for row in rows:
            for side in ('a', 'h'):
                row[side]['source'] = '东方财富'
        out = view.push_html({'pairs': rows})
        self.assertIn('<span class="tag">A+H 量价（公开源日K）</span>', out)
        self.assertNotIn('新浪财经 · A+H 量价', out)
        self.assertNotIn('东方财富', out)          # 旧口径：推送不渲染来源名
        # 混入一侧新浪 MCP → 原标题
        rows[0]['a']['source'] = '新浪财经MCP'
        out_mixed = view.push_html({'pairs': rows})
        self.assertIn('<span class="tag">新浪财经 · A+H 量价</span>', out_mixed)
        # 来源缺失（存量夹具形态）→ 原标题
        bare = [{'name': '工商银行',
                 'a': {'week': {'pct': 1.2, 'vol_pct': 3.0}},
                 'h': {'week': {'pct': -0.8, 'vol_pct': 2.1}}}]
        out_bare = view.push_html({'pairs': bare})
        self.assertIn('<span class="tag">新浪财经 · A+H 量价</span>', out_bare)
        # 公开源标题下分页拆卡：续表标题照样替换、30 对不丢不重
        pub_pairs = [pair(item['name'], 1, -1) for item in ah_pairs.PAIRS]
        for entry in pub_pairs:
            for side in ('a', 'h'):
                entry[side]['source'] = '东方财富'
        group = ah_analysis.analyze_group({'pairs': pub_pairs, 'n_pairs': 30}, llm=False)
        html = view.push_html(group, level=2)
        # 卡片样式更紧凑后，8,000 字可能不再拆首卡；用 7,500 字明确覆盖续表分支。
        pages = push_brief.paginate_content('<div class="bg">' + html + '</div>', 7500)
        self.assertGreater(len(pages), 1)
        self.assertTrue(any('A+H 量价（公开源日K）' in page for page in pages))
        self.assertTrue(any('<span class="tag">续表</span>' in page for page in pages))
        names = []
        for page in pages:
            names.extend(parse(page).pairs)
        self.assertEqual(names, [item['name'] for item in ah_pairs.PAIRS])

    def test_pagination_keeps_all_pairs_and_tables_intact(self):
        pairs = [pair(item['name'], 1 if index % 2 else -1, -1 if index % 2 else 1)
                 for index, item in enumerate(ah_pairs.PAIRS)]
        for entry in pairs:
            entry['a']['month'] = {'pct': 2, 'vol_pct': 3}
            entry['a']['quarter'] = {'pct': -2, 'vol_pct': -3}
        group = ah_analysis.analyze_group({'pairs': pairs, 'n_pairs': 30}, llm=False)
        html = view.push_html(group, level=2)
        head = '<style>x</style><div class="bg">'
        pages = push_brief.paginate_content(head + html + '</div>', 8000)
        self.assertGreater(len(pages), 1)
        names = []
        for page in pages:
            self.assertLessEqual(len(page), 8000)
            parsed = parse(page)
            self.assertFalse(parsed.errors)
            self.assertFalse(parsed.stack)
            self.assertEqual(parsed.tables, parsed.heads)
            self.assertEqual(parsed.ai, len(parsed.pairs))
            names.extend(parsed.pairs)
        self.assertEqual(names, [item['name'] for item in ah_pairs.PAIRS])
        self.assertEqual(sum(parse(page).summaries for page in pages), 1)
        self.assertEqual(sum(parse(page).overviews for page in pages), 1)
        self.assertEqual(sum(parse(page).texts for page in pages), 1)
        self.assertEqual(sum(page.count('data-sina-ah-meta') for page in pages), 1)
        self.assertEqual(sum(page.count('data-sina-ah-legend') for page in pages), 1)
        self.assertEqual(sum(page.count('拉取 ') for page in pages), 0)
        self.assertEqual(sum(page.count('来源') for page in pages), 0)
        self.assertEqual(sum(page.count('截至') for page in pages), 0)


class PageSkeletonTest(unittest.TestCase):
    def test_static_directory_is_a_table_not_fake_quotes(self):
        markup = (ROOT / 'index.html').read_text(encoding='utf-8')
        parsed = parse(markup)
        self.assertEqual(parsed.pairs, [item['name'] for item in ah_pairs.PAIRS])
        self.assertEqual(parsed.sides, ['a', 'h'] * 30)
        self.assertEqual(parsed.ai, 0)
        self.assertEqual(parsed.periods, [])
        self.assertIn('data-state="pending"', markup)
        self.assertIn('sina_ah_view.js', markup)
        self.assertNotIn('周量价待行情接口', markup)
        self.assertIn('等待行情后生成逐对 AI', markup)
        self.assertIn('id="sinaAhLegend" hidden', markup)
        self.assertIn('class="sina-ah-text-wrap" hidden', markup)
        self.assertIn('id="sinaAhText"', markup)
        self.assertIn('id="sinaAhCopy"', markup)
        self.assertIn('待行情', markup)
        pre = re.search(r'<pre[^>]*id="sinaAhText"[^>]*>(.*?)</pre>', markup, re.S)
        self.assertIsNotNone(pre)
        directory = [{'name': item['name']} for item in ah_pairs.PAIRS]
        self.assertEqual(unescape(pre.group(1)), view.text_table(directory, static=True))
        self.assertNotIn('周 +1.20%', markup)


if __name__ == '__main__':
    unittest.main(verbosity=2)
