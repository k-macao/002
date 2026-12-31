#!/usr/bin/env python3
"""sources.py 单元测试：链接解析、源定义、兜底数据、HTML 渲染。

零第三方依赖，直接运行：
    python3 test_sources.py
"""
import math
import os
import random
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from datetime import date, datetime, timezone

import sources
from test_indicator_lab import FakeHithinkMixin


# 模拟 rebang.vip 聚合页的服务端渲染结构：<a href> 指回源头站 + 内部导航噪音。
_SAMPLE_HTML = """
<html><body>
<nav><a href="https://www.rebang.vip/">首页</a>
<a href="https://www.rebang.vip/weibo/hot-search">微博热搜</a></nav>
<section>
<a href="https://www.cls.cn/detail/2445436">19分钟前<br/>L3、L4级自动驾驶“强标”明年7月实施</a>
<a href="https://www.cls.cn/detail/2445625">25分钟前 央行将开展5000亿元买断式逆回购</a>
<a href="https://www.cls.cn/detail/2445058">1小时前 日元又成了全世界的问题</a>
</section>
</body></html>
"""


class LinkCollectorTest(unittest.TestCase):
    def test_collects_anchors(self):
        parser = sources.LinkCollector()
        parser.feed(_SAMPLE_HTML)
        hrefs = [href for href, _ in parser.links]
        self.assertIn("https://www.cls.cn/detail/2445436", hrefs)
        self.assertIn("https://www.rebang.vip/weibo/hot-search", hrefs)

    def test_clean_title_strips_time_prefix(self):
        self.assertEqual(sources._clean_title("19分钟前 L3、L4级自动驾驶“强标”"), "L3、L4级自动驾驶“强标”")
        self.assertEqual(sources._clean_title("1小时前 标题"), "标题")
        self.assertEqual(sources._clean_title("无前缀标题"), "无前缀标题")


class ParseChannelTest(unittest.TestCase):
    def test_parse_channel_filters_by_origin(self):
        # 用本地样本验证：只保留指向 cls.cn 的条目，忽略导航噪音，且去重截断。
        parser = sources.LinkCollector()
        parser.feed(_SAMPLE_HTML)
        out = sources._filter_items(parser.links, origin="cls.cn", limit=10)
        self.assertEqual(len(out), 3)
        self.assertTrue(all("cls.cn" in it["url"] for it in out))
        self.assertNotIn("微博热搜", [it["title"] for it in out])
        # 截断生效
        self.assertEqual(len(sources._filter_items(parser.links, "cls.cn", limit=2)), 2)


class SourceDefinitionTest(unittest.TestCase):
    def test_sixty_nine_sources_in_six_sections(self):
        # 原 49 源 + 20 个财经社区；社区覆盖中英文及多种投资类型。
        self.assertEqual(len(sources.SOURCES), 71)
        self.assertEqual(len(sources.SOURCE_META), 71)
        self.assertEqual(len(set(sources.SOURCES)), 71, "数据源名称必须唯一")
        names = [m["name"] for m in sources.SOURCE_META]
        self.assertEqual(names, sources.SOURCES)
        counts = {sec["key"]: sec["count"] for sec in sources.section_catalog()}
        self.assertEqual(counts, {"finance": 12, "trending": 6, "community": 20,
                                  "policy": 17, "world": 12, "civic": 4})

    def test_twenty_communities_are_bilingual_and_diverse(self):
        community = [m for m in sources.SOURCE_META if m.get("section") == "community"]
        self.assertEqual(len(community), 20)
        self.assertEqual({m.get("language") for m in community}, {"zh", "en"})
        self.assertEqual(sum(m.get("language") == "zh" for m in community), 8)
        self.assertEqual(sum(m.get("language") == "en" for m in community), 12)
        self.assertGreaterEqual(len({m.get("community_type") for m in community}), 18)
        self.assertTrue(all(m.get("community_type") for m in community))

    def test_every_source_has_a_fetch_method(self):
        for meta in sources.SOURCE_META:
            # 四选一：rebang 聚合通道（origin+channel）/ 自定义收集器 / RSS·Atom 订阅 / 列表页+正则。
            has_channel = "channel" in meta and "origin" in meta
            has_collector = "collector" in meta and meta["collector"] in sources._COLLECTORS
            has_feed = "feed" in meta
            has_page = "page" in meta and "pattern" in meta
            self.assertTrue(has_channel or has_collector or has_feed or has_page,
                            f"{meta['name']} 缺少抓取方式")
            self.assertIn(meta.get("section"), sources.SECTION_KEYS, f"{meta['name']} 板块归属无效")

    def test_demo_fallback(self):
        for name in sources.SOURCES:
            items = sources._demo_items(name)
            self.assertGreaterEqual(len(items), 1, name)
            self.assertTrue(items[0]["title"])

    def test_collect_one_falls_back_offline(self):
        # 无外网环境（如 CI 沙箱）也能返回兜底数据。
        items = sources.collect_one("金十数据")
        self.assertGreaterEqual(len(items), 1)
        # 新增的源也应该有兜底数据
        items = sources.collect_one("知乎热榜")
        self.assertGreaterEqual(len(items), 1)


_SAMPLE_RSS = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel><title>Bloomberg Politics</title>
<item><title><![CDATA[US Reaches Greenland Deal to End Row That Threatened NATO]]></title>
<link>https://www.bloomberg.com/news/articles/2026-09-19/greenland</link></item>
<item><title>China Slams US Law Tightening Sanctions on Russia and Iran</title>
<link>https://www.bloomberg.com/news/articles/2026-09-19/sanctions</link></item>
<item><title>China Slams US Law Tightening Sanctions on Russia and Iran</title>
<link>https://www.bloomberg.com/news/articles/2026-09-19/sanctions-dup</link></item>
<item><title>German general Breuer elected to head top NATO military body - Reuters</title>
<link>https://news.google.com/rss/articles/abc</link></item>
</channel></rss>"""

_SAMPLE_ATOM = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom"><title>HM Treasury - Activity on GOV.UK</title>
<entry><title>Chancellor sets date for Autumn Budget 2026</title>
<link rel="alternate" type="text/html" href="https://www.gov.uk/government/news/autumn-budget-2026"/></entry>
<entry><title>Pensions investment reform: consultation response</title>
<link rel="self" href="https://www.gov.uk/self"/>
<link rel="alternate" href="https://www.gov.uk/government/consultations/pensions"/></entry>
</feed>"""

# 模拟 gov.cn「最新政策」列表页：相对链接 + 同一条目上的短锚文本 + 栏目导航噪音。
_SAMPLE_GOV_HTML = """
<html><body>
<a href="https://www.gov.cn/zhengce/">最新政策</a>
<ul>
<li><a href="./202609/content_7081441.htm">国务院办公厅转发文化和旅游部等部门《关于促进房车消费的若干措施》的通知</a>
    <a href="./202609/content_7081441.htm">解读</a></li>
<li><a href="/zhengce/content/202609/content_7081356.htm">国务院办公厅关于进一步加强烟花爆竹全链条安全监管的意见</a></li>
<li><a href="https://www.gov.cn/zhengce/jiedu/202609/content_7081473.htm">解读：国务院常务会议部署实施医疗康复护理扩容提升工程</a></li>
<li><a href="https://www.gov.cn/xinwen/2026/other.htm">不是政策条目的其他链接</a></li>
</ul>
</body></html>
"""


class _NewsCardOn:
    """把这些用例里的「全网快讯」卡片临时打开。

    卡片默认隐藏（``sources.NEWS_CARD_ENABLED = False``，2026-10-27 按需求隐藏），
    但卡片本身的分组 / 去重 / 转义 / 容量收敛口径仍要守住，所以测这些行为时显式打开开关，
    用完复原——隐藏的是「默认是否出现」，不是「这段逻辑还不还在」。
    """

    def setUp(self):
        super().setUp()
        self._news_card_enabled = sources.NEWS_CARD_ENABLED
        sources.NEWS_CARD_ENABLED = True

    def tearDown(self):
        sources.NEWS_CARD_ENABLED = self._news_card_enabled
        super().tearDown()


class _HeatmapOn:
    """把这些用例里的「AI 情绪热力图」卡片临时打开。

    卡片默认隐藏（``sources.HEATMAP_ENABLED = False``，按需求隐藏），
    但卡片本身的渲染口径仍要守住，所以测这些行为时显式打开开关，用完复原。
    """

    def setUp(self):
        super().setUp()
        self._heatmap_enabled = sources.HEATMAP_ENABLED
        sources.HEATMAP_ENABLED = True

    def tearDown(self):
        sources.HEATMAP_ENABLED = self._heatmap_enabled
        super().tearDown()


class NewsCardHiddenTest(unittest.TestCase):
    """「全网快讯」卡片按要求隐藏：正文不再出现，但抓取与信号统计一点也不少。"""

    def test_card_is_hidden_by_default(self):
        self.assertFalse(sources.NEWS_CARD_ENABLED)
        brief = {name: sources._demo_items(name)[:2] for name in sources.SOURCES}
        out = sources.build_html(brief)
        self.assertNotIn("全网快讯", out)
        self.assertNotIn("每源精选", out)
        # 该在的还在：分析栏目与落款不动；说明 / 免责类文字按需求整段隐藏。
        self.assertIn("AI 每日总结", out)
        self.assertIn("AI 看盘", out)
        self.assertIn("作者：八爪 AI", out)
        self.assertNotIn("不构成投资建议", out)

    def test_hidden_card_does_not_drop_collected_news(self):
        # 隐藏的是卡片，不是数据：原始快讯仍参与信号统计（这里是多空 / 板块统计）。
        brief = {name: sources._demo_items(name)[:3] for name in sources.SOURCES}
        ana = sources.analyze_brief(brief)
        self.assertGreater(ana["signals"], 0)
        self.assertGreater(ana["bull"], 0)
        self.assertTrue(ana["sections"])

    def test_switch_restores_card(self):
        brief = {"金十数据": [{"title": "开关恢复后的快讯标题", "url": ""}]}
        sources.NEWS_CARD_ENABLED = True
        try:
            self.assertIn("全网快讯", sources.build_html(brief))
        finally:
            sources.NEWS_CARD_ENABLED = False


class SectionTest(_NewsCardOn, unittest.TestCase):
    """六大板块：板块目录、按板块抓取、通用 RSS·Atom / 列表页抓取器、公民科技 JSON 解析、快讯分组渲染。"""

    def test_section_catalog(self):
        catalog = sources.section_catalog()
        self.assertEqual([sec["key"] for sec in catalog],
                         ["finance", "trending", "community", "policy", "world", "civic"])
        self.assertEqual(sum(sec["count"] for sec in catalog), len(sources.SOURCES))
        labels = [sec["label"] for sec in catalog]
        # 板块名不能与任何数据源名相同，否则「全网快讯」分组标题会暴露来源。
        for label in labels:
            self.assertNotIn(label, sources.SOURCES)
        self.assertEqual(sources.section_of("国务院 最新政策"), "policy")
        self.assertEqual(sources.section_of("Bloomberg 政治"), "world")
        self.assertEqual(sources.section_of("Reddit r/investing"), "community")
        self.assertEqual(sources.section_of("g0v 立法院議案"), "civic")
        self.assertEqual(sources.section_of("金十数据"), "finance")
        self.assertEqual(sources.section_of("未登记的源"), "finance")

    def test_collect_section_falls_back_offline(self):
        # 无外网环境按板块抓取也能整板块回退演示数据，且顺序与 SOURCE_META 一致。
        out = sources.collect_section("policy")
        self.assertEqual(list(out), sources.sources_in_section("policy"))
        self.assertTrue(all(len(items) >= 1 for items in out.values()))
        self.assertEqual(sources.collect_section("no-such-section"), {})

    def test_collect_all_keeps_source_order_when_parallel(self):
        os.environ["BRIEF_FETCH_WORKERS"] = "6"
        try:
            self.assertEqual(sources.fetch_workers(), 6)
            out = sources.collect_all()
        finally:
            os.environ.pop("BRIEF_FETCH_WORKERS", None)
        self.assertEqual(list(out), sources.SOURCES)
        self.assertTrue(all(len(items) >= 1 for items in out.values()))
        self.assertEqual(sources.fetch_workers(), sources.FETCH_WORKERS_DEFAULT)

    def test_parse_feed_rss_dedupes_and_strips_suffix(self):
        items = sources._parse_feed(_SAMPLE_RSS, limit=10, strip_suffix=" - Reuters")
        titles = [it["title"] for it in items]
        self.assertEqual(titles, [
            "US Reaches Greenland Deal to End Row That Threatened NATO",
            "China Slams US Law Tightening Sanctions on Russia and Iran",
            "German general Breuer elected to head top NATO military body",
        ])
        self.assertEqual(items[0]["url"], "https://www.bloomberg.com/news/articles/2026-09-19/greenland")
        self.assertEqual(len(sources._parse_feed(_SAMPLE_RSS, limit=1)), 1)
        # bytes 入参（真实抓取按声明 encoding 解码）同样可用。
        self.assertEqual(len(sources._parse_feed(_SAMPLE_RSS.encode("utf-8"), limit=10)), 3)

    def test_parse_feed_atom_prefers_alternate_link(self):
        items = sources._parse_feed(_SAMPLE_ATOM, limit=10)
        self.assertEqual([it["title"] for it in items], [
            "Chancellor sets date for Autumn Budget 2026",
            "Pensions investment reform: consultation response",
        ])
        self.assertEqual(items[0]["url"], "https://www.gov.uk/government/news/autumn-budget-2026")
        self.assertEqual(items[1]["url"], "https://www.gov.uk/government/consultations/pensions")

    def test_parse_feed_rejects_garbage(self):
        with self.assertRaises(sources.ET.ParseError):
            sources._parse_feed("<html><body>not a feed", limit=5)
        # collect_one 会把解析失败吞掉并回退演示数据。
        self.assertTrue(issubclass(sources.ET.ParseError, sources._FETCH_ERRORS))

    def test_filter_page_links_resolves_relative_and_skips_nav(self):
        parser = sources.LinkCollector()
        parser.feed(_SAMPLE_GOV_HTML)
        items = sources._filter_page_links(parser.links, sources._GOVCN_PATTERN,
                                           "https://www.gov.cn/zhengce/zuixin/", limit=10)
        urls = [it["url"] for it in items]
        self.assertEqual(urls, [
            "https://www.gov.cn/zhengce/zuixin/202609/content_7081441.htm",
            "https://www.gov.cn/zhengce/content/202609/content_7081356.htm",
            "https://www.gov.cn/zhengce/jiedu/202609/content_7081473.htm",
        ])
        titles = [it["title"] for it in items]
        self.assertNotIn("解读", titles)          # 短锚文本不当标题
        self.assertNotIn("最新政策", titles)      # 栏目导航不匹配条目正则
        self.assertEqual(len(sources._filter_page_links(parser.links, sources._GOVCN_PATTERN,
                                                        "https://www.gov.cn/zhengce/zuixin/", limit=2)), 2)

    def test_ministry_patterns_match_real_link_shapes(self):
        meta = {m["name"]: m for m in sources.SOURCE_META}
        cases = {
            "发改委 政策发布": "https://www.ndrc.gov.cn/xxgk/zcfb/tz/202609/t20260917_1407686.html",
            "财政部 政策发布": "http://gks.mof.gov.cn/guizhangzhidu/202609/t20260911_3997286.htm",
            "商务部 政策发布": "https://www.mofcom.gov.cn/zwgk/zcfb/art/2026/art_98f578b88d3f47538d7b516745faf230.html",
            "证监会 新闻发布": "https://www.csrc.gov.cn/csrc/c100028/c7659506/content.shtml",
        }
        import re
        for name, url in cases.items():
            self.assertTrue(re.search(meta[name]["pattern"], url), name)
        # 解读 / 旧栏目链接不算条目。
        self.assertFalse(re.search(meta["发改委 政策发布"]["pattern"], "https://www.ndrc.gov.cn/xxgk/jd/jd/202609/t20260917_1.html"))
        self.assertFalse(re.search(meta["证监会 新闻发布"]["pattern"], "https://www.csrc.gov.cn/csrc/c100029/c7473708/content.shtml"))

    def test_chinanews_policy_source(self):
        # 中国新闻社 时政：政策板块境内的官媒 RSS 源（中新社时政新闻官方订阅）。
        meta = sources.source_meta("中国新闻社 时政")
        self.assertIsNotNone(meta)
        self.assertEqual(meta["section"], "policy")
        self.assertEqual(meta["feed"], "https://www.chinanews.com.cn/rss/china.xml")
        # 官媒口径：舆情情感打分里计入「官媒 / 官方口径」，与市场化解读分开统计。
        self.assertTrue(sources._is_official_voice("中国新闻社 时政", ""))
        # 兜底标题至少一条命中政策维度（监管 / 规划类政策新闻），离线也有政策信号。
        demos = [it["title"] for it in sources._demo_items("中国新闻社 时政")]
        self.assertGreaterEqual(len(demos), 1)
        self.assertTrue(any(sources._policy_tags(sources._policy_norm(t)) for t in demos))

    def test_decode_honours_meta_charset(self):
        gbk_page = '<html><head><meta charset="gb2312"></head><body>财政部 政策发布</body></html>'.encode("gb18030")
        self.assertIn("财政部 政策发布", sources._decode(gbk_page))
        self.assertIn("财政部", sources._decode("财政部".encode("utf-8"), "utf-8"))
        self.assertIn("财政部", sources._decode("财政部".encode("utf-8"), "no-such-charset"))

    def test_format_ly_bills(self):
        data = {"bills": [
            {"議案名稱": "「食品安全衛生管理法部分條文修正草案」，請審議案。", "議案狀態": "排入院會",
             "提案單位/提案委員": "本院委員陳菁徽等17人", "url": "https://ppg.ly.gov.tw/ppg/bills/202110231310000/details"},
            {"議案名稱": "", "議案狀態": "x"},
            {"議案名稱": "Ａ" * 120, "url": ""},
        ]}
        items = sources._format_ly_bills(data, limit=10)
        self.assertEqual(len(items), 2)
        self.assertEqual(items[0]["title"], "〔排入院會〕「食品安全衛生管理法部分條文修正草案」，請審議案。（本院委員陳菁徽等17人）")
        self.assertEqual(items[0]["url"], "https://ppg.ly.gov.tw/ppg/bills/202110231310000/details")
        self.assertTrue(items[1]["title"].endswith("…"))
        self.assertEqual(sources._format_ly_bills({}, limit=5), [])

    def test_format_equitystack_promises_sorted_by_latest_action(self):
        data = {"items": [
            {"slug": "old", "title": "Older promise", "status": "Partial", "topic": "Education",
             "president": "Donald J. Trump", "promise_date": "2025-01-20", "latest_action_date": "2025-04-23"},
            {"slug": "new", "title": "Newer promise", "status": "Failed", "topic": "Courts",
             "president": "Donald J. Trump", "promise_date": "2026-04-29", "latest_action_date": "2026-04-29"},
            {"slug": "none", "title": ""},
        ]}
        items = sources._format_equitystack_promises(data, limit=10)
        self.assertEqual([it["url"] for it in items],
                         ["https://equitystack.org/promises/new", "https://equitystack.org/promises/old"])
        self.assertEqual(items[0]["title"], "[Failed] Newer promise（Courts · Donald J. Trump）")
        # 裸数组响应也兼容。
        self.assertEqual(len(sources._format_equitystack_promises(data["items"], limit=1)), 1)

    def test_format_equitystack_bills(self):
        data = [{"title": "Reparations study commission", "status": "Idea", "tracked_bills": [
            {"bill_number": "H.R. 40", "title": "Commission to Study and Develop Reparation Proposals for African Americans Act",
             "status": "In Committee", "latest_action": "Referred to the House Committee on the Judiciary.",
             "url": "https://www.congress.gov/bill/118th-congress/hr-bill/40"}]},
            {"title": "Idea without tracked bill", "status": "Idea", "tracked_bills": []}]
        items = sources._format_equitystack_bills(data, limit=10)
        self.assertEqual(items[0]["title"],
                         "H.R. 40｜Commission to Study and Develop Reparation Proposals for African Americans Act"
                         "（In Committee · Referred to the House Committee on the Judiciary.）")
        self.assertEqual(items[0]["url"], "https://www.congress.gov/bill/118th-congress/hr-bill/40")
        self.assertEqual(items[1]["title"], "Idea without tracked bill（Idea）")

    def test_english_titles_feed_theme_policy_and_direction(self):
        # 英文政策 / 媒体标题：主题按单词边界归类（AI 不误命中 SAID / AIR），多空与鹰鸽同样计票。
        ana = sources.analyze_brief({
            "Bloomberg 政治": [
                {"title": "China Slams US Law Tightening Sanctions on Russia and Iran", "url": ""},
                {"title": "Saudi Arabia Issues Rare Air-Raid Alerts for Riyadh", "url": ""},
            ],
            "美联储 新闻稿": [{"title": "Federal Reserve issues FOMC statement", "url": ""}],
            "Financial Times": [{"title": "Gold surges to record high as dollar slides", "url": ""}],
        })
        tags = dict((t[0], t) for t in ana["top_themes"])
        self.assertIn("地缘", tags)
        self.assertIn("美联储", tags)
        self.assertIn("贵金属", tags)
        self.assertNotIn("AI 算力", tags)
        self.assertIn("贵金属", ana["sectors_up"])
        self.assertGreaterEqual(ana["signals"], 2)
        policy = ana["policy"]
        bucket_tags = {b["tag"] for b in policy["buckets"]}
        self.assertIn("地缘与贸易政策", bucket_tags)
        self.assertIn("货币政策 · 美联储", bucket_tags)
        self.assertEqual(policy["stance"], "偏鹰")
        # 板块口径：三条来自两个板块。
        secs = {s["key"]: s for s in ana["sections"]}
        self.assertEqual(secs["world"]["items"], 3)
        self.assertEqual(secs["world"]["sources"], 2)
        self.assertEqual(secs["policy"]["items"], 1)

    def test_demo_policy_sources_hit_policy_buckets(self):
        brief = {name: sources._demo_items(name) for name in sources.sources_in_section("policy")}
        p = sources.analyze_policy(brief)
        self.assertGreaterEqual(p["sources_hit"], 10)
        self.assertGreaterEqual(p["mentions"], 30)

    def test_news_card_groups_by_section(self):
        brief = {
            "金十数据": [{"title": "金十快讯标题一", "url": ""}],
            "国务院 最新政策": [{"title": "国务院办公厅关于加强中小企业回款难问题治理的通知", "url": ""}],
            "Bloomberg 政治": [{"title": "US Reaches Greenland Deal to End Row That Threatened NATO", "url": ""}],
            "外部投稿": [{"title": "调用方额外传入的一条标题", "url": ""}],
        }
        out = sources.build_html(brief, **PolicySectionTest._kanpan())
        card = out[out.index("全网快讯"):]
        for label in ("财经快讯", "政策发布 · 官方信息源", "全球政经媒体", "其他"):
            self.assertIn(label, card)
        self.assertNotIn("热搜热点", card)     # 没有内容的板块不出现
        self.assertIn("4 个板块", card)
        self.assertIn("共 4 条", card)
        # 编号全表连续，来源名不出现。
        self.assertLess(card.index("金十快讯标题一"), card.index("国务院办公厅关于"))
        self.assertLess(card.index("国务院办公厅关于"), card.index("Greenland"))
        self.assertIn(">04</td>", card)
        for name in ("金十数据", "国务院 最新政策", "Bloomberg 政治", "外部投稿"):
            self.assertNotIn(name, card)


class _Fake007Resp:
    """007 拉取测试替身响应：支持 with/read 协议，read(n) 按上限切片。"""

    def __init__(self, body: bytes):
        self._body = body

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self, n=-1):
        return self._body if n is None or n < 0 else self._body[:n]


class Repo007RiskPointsTest(unittest.TestCase):
    """「AI 风险点」整节抄 k-macao/007 原文（2026-12-31 用户要求重做）。

    旧实现只从 007 源码里筛完整风险句，把引子、互斥分支和结尾评论都删掉，
    还会被当日机构新闻替换。现按用户要求：标题、分支引子、命中格式与结尾
    评论均沿用 007 ``foreign_institution_weekly.py`` 原文；行情/新闻命中只
    填入 007 的命中行格式，不再做摘要或改写。

    本组只桩 urlopen（按 URL 返回替身原文），其余 URL 一律抛 URLError。
    """

    CRAFTED = {
        # 与 k-macao/007 现行源码同构的替身：risk_lines 的 if/elif/else
        # 互斥分支 + f-string 统计尾句；equity 演示句与自检行。
        "foreign_institution_weekly.py": (
            'def render(topic, pack):\n'
            '    risk_lines = ["## ⚠️ 研报 AI 风险点提示", ""]\n'
            '    risk_hits = []\n'
            '    risk_hits.append(f"- **[国外投行 · 高盛]** 某研报标题")\n'
            '    if risk_hits:\n'
            '        risk_lines.append(\n'
            '            "先把防线划清楚。翻开这周外资大行的研报夹，唱多声里其实夹着几记颇为冷静的刹车声——"\n'
            '            "凡是机构主动下调评级或改口观望的地方，往往正对着市场最脆弱的预期软肋："\n'
            '        )\n'
            '        risk_lines.append("")\n'
            '        risk_lines.extend(risk_hits[:5])\n'
            '    elif a.get("n", 0) > 0:\n'
            '        risk_lines.append(\n'
            '            "说起来，这周命中的外资研报表面上一团和气，没看到密集的下调评级。"\n'
            '            "但恰恰是这种一致看好的时候，更得在心里打个问号。"\n'
            '        )\n'
            '    else:\n'
            '        risk_lines.append(\n'
            '            "坦白讲，这周窗口里还没抓到足够多的外资研报样本。"\n'
            '            "在信息偏薄的空档期，仓位上不妨多留一分余地。"\n'
            '        )\n'
            '    risk_lines.append("")\n'
            '    risk_lines.append(\n'
            '        f"从样本冷暖来看，这 {a.get(\'n\', 0)} 篇外资报告里利空占 {a.get(\'neg\', 0)} 篇。"\n'
            '        "在多数情况下，大行的纸面评级只是参考坐标，真正在牌桌上决定方向的，还得看资金愿不愿意掏真金白银跟进。"\n'
            '    )\n'
            '    table_lines = []\n'
        ),
        "hk_brokers.py": '"""香港券商动态模块说明（测试替身）。"""\nX = 1\n',
        "equity_research_column.py": (
            'X = [\n'
            '    "九、投资结论、反方论证与仓位",\n'
            '    " + 财报可信度等级 + 置信度 + 一句话论点 + 综合区间与隐含空间 + 最大风险\\n",\n'
            '    "- 反方论证 / 事前风险预演：一年后失败的 3 个最可能原因（至少一条直击核心论点）\\n",\n'
            '    f"> - **最大风险**：把演示估值当作已审计结论；或忽视治理否决项。",\n'
            '    "1. **数据降级风险**：当前财务为演示假设，真实 ROIC 应计质量未知，可能推翻估值。",\n'
            '    "2. **竞争与监管**：行业附录所示关键风险尚未用最新披露逐条对账。",\n'
            '    "3. **预期差不可证伪**：在 Gap 表关键行仍为「未获取到」时，按 skill 纪律不得给出买入动作。",\n'
            '    "4. 现价跌破脚本综合区间下沿且基本面未恶化 → 启动正式深度覆盖",\n'
            '    "### 9.2 反方论证 / 事前风险预演（Pre-mortem）",\n'
            ']\n'
            'check("含反方论证", "反方论证" in md or "Pre-mortem" in md)\n'
        ),
    }

    def setUp(self):
        sources.__dict__.pop("_REPO_007_CACHE", None)
        self._orig_urlopen = urllib.request.urlopen
        self.seen_urls: list[str] = []
        self.fail_all = False
        urllib.request.urlopen = self._fake_urlopen

    def tearDown(self):
        urllib.request.urlopen = self._orig_urlopen
        sources.__dict__.pop("_REPO_007_CACHE", None)

    def _fake_urlopen(self, req, timeout=None, **kwargs):
        url = req.full_url if hasattr(req, "full_url") else str(req)
        self.seen_urls.append(url)
        if not self.fail_all and "k-macao/007" in url:
            for fname, text in self.CRAFTED.items():
                if fname in url:
                    return _Fake007Resp(text.encode("utf-8"))
        raise urllib.error.URLError("offline stub")

    def _build(self, brief=None):
        return sources.build_html(brief or {
            "金十数据": [{"title": "半导体板块大涨，算力需求旺盛", "url": ""}]})

    def _007_calls(self):
        return [u for u in self.seen_urls if "k-macao/007" in u]

    @staticmethod
    def _risk_seg(text: str) -> str:
        start = text.index('<section id="aiRiskPoints"')
        end = text.index('</section>', start) + len('</section>')
        return text[start:end]

    def test_risk_points_copy_full_007_original(self):
        out = self._build({"金十数据": [
            {"title": "高盛下调特斯拉评级至中性，电动车竞争加剧", "url": ""}]})
        seg = self._risk_seg(out)
        # 标题与原文引子、统计尾句都必须完整保留，不能再被“只留风险句”裁掉。
        self.assertIn("研报 AI 风险点提示", seg)
        self.assertIn("先把防线划清楚", seg)
        self.assertIn("凡是机构主动下调评级或改口观望的地方", seg)
        self.assertIn("从样本冷暖来看，这 1 篇外资报告里利空占 1 篇。", seg)
        self.assertIn("在多数情况下，大行的纸面评级只是参考坐标", seg)
        self.assertNotIn("本轮 007 研报与当日机构新闻均未筛出", seg)
        self.assertNotIn("当前暂未从 k-macao/007 拉取到", seg)
        # 命中行照抄 007 的「国外投行 · 机构」格式，标题只填入、不改写。
        self.assertIn("[国外投行 · 高盛 Goldman Sachs]", seg)
        self.assertIn("高盛下调特斯拉评级至中性，电动车竞争加剧（下调）", seg)
        self.assertNotIn("neg_words =", seg)
        self.assertNotIn("risk_lines =", seg)
        self.assertNotIn("财报可信度等级 + 置信度", seg)
        self.assertNotIn("事前风险预演：一年后失败", seg)
        self.assertNotIn("把演示估值当作已审计结论", seg)
        self.assertNotIn("含反方论证", seg)
        # 主路 raw 直连（免 API 限流），三文件各一次。
        self.assertTrue(any("raw.githubusercontent.com" in u for u in self._007_calls()))
        self.assertEqual(len(self._007_calls()), 3)

    def test_no_risk_uses_007_no_hit_branch(self):
        out = self._build({"金十数据": [
            {"title": "摩根士丹利维持英伟达增持评级，AI 需求强劲", "url": ""}]})
        seg = self._risk_seg(out)
        self.assertIn("说起来，这周命中的外资研报表面上一团和气", seg)
        self.assertIn("更得在心里打个问号", seg)
        self.assertNotIn("先把防线划清楚", seg)
        self.assertNotIn("本轮 007 研报与当日机构新闻均未筛出", seg)
        self.assertNotIn("当前暂未从 k-macao/007 拉取到", seg)

    def test_current_risk_headlines_use_007_hit_format(self):
        """真实 brief 是 {source: [items]}；当日机构风险标题填入 007 命中行。"""
        out = self._build({"金十数据": [
            {"title": "高盛下调特斯拉评级至中性，电动车竞争加剧", "url": ""},
            {"title": "摩根士丹利维持英伟达增持评级，AI 需求强劲", "url": ""},
            {"title": "瑞银警告中国互联网板块估值承压，建议谨慎", "url": ""},
        ]})
        seg = self._risk_seg(out)
        self.assertIn("高盛下调特斯拉评级至中性，电动车竞争加剧", seg)
        self.assertIn("瑞银警告中国互联网板块估值承压，建议谨慎", seg)
        self.assertNotIn("摩根士丹利维持英伟达增持评级", seg)
        self.assertNotIn("竞争与监管：行业附录所示关键风险", seg)
        self.assertNotIn("当前暂未从 k-macao/007 拉取到", seg)

    def test_fetch_ok_but_no_risk_uses_007_empty_branch(self):
        import time
        cache = sources.__dict__.setdefault(
            "_REPO_007_CACHE", {"at": 0.0, "data": None})
        cache.update({
            "at": time.time(), "ttl": 600,
            "data": [{"file": "x", "label": "x", "date": "main",
                      "msg": "", "risks": [], "url": ""}],
        })
        out = self._build()
        seg = self._risk_seg(out)
        self.assertIn("坦白讲，这周窗口里还没抓到足够多的外资研报样本", seg)
        self.assertNotIn("本轮 007 研报与当日机构新闻均未筛出", seg)
        self.assertNotIn("当前暂未从 k-macao/007 拉取到", seg)

    def test_partial_fetch_still_uses_verbatim_fallback(self):
        import time
        cache = sources.__dict__.setdefault(
            "_REPO_007_CACHE", {"at": 0.0, "data": None})
        cache.update({
            "at": time.time(), "ttl": 600,
            "data": [
                {"file": "ok", "label": "ok", "date": "main",
                 "msg": "", "risks": [], "url": ""},
                {"file": "bad", "label": "bad", "date": "",
                 "msg": "待实时拉取", "risks": [], "url": ""},
            ],
        })
        out = self._build()
        seg = self._risk_seg(out)
        self.assertIn("坦白讲，这周窗口里还没抓到足够多的外资研报样本", seg)
        self.assertIn("在多数情况下，大行的纸面评级只是参考坐标", seg)
        self.assertNotIn("当前暂未从 k-macao/007 拉取到", seg)

    def test_second_render_uses_process_cache(self):
        self._build()
        first = len(self._007_calls())
        self._build()
        self.assertEqual(len(self._007_calls()), first)      # 第二轮渲染零新增拉取

    def test_all_fetch_failed_uses_verbatim_fallback(self):
        self.fail_all = True
        out = self._build()
        seg = self._risk_seg(out)
        self.assertIn("研报 AI 风险点提示", seg)
        self.assertIn("坦白讲，这周窗口里还没抓到足够多的外资研报样本", seg)
        self.assertIn("在多数情况下，大行的纸面评级只是参考坐标", seg)
        self.assertNotIn("当前暂未从 k-macao/007 拉取到", seg)

    def test_broken_python_source_does_not_leak_code(self):
        def _broken(req, timeout=None, **kwargs):
            url = req.full_url if hasattr(req, "full_url") else str(req)
            if "foreign_institution_weekly.py" in url:
                return _Fake007Resp(
                    b'risk_lines = ["\\u98ce\\u9669\\uff1a\\u6b8b\\u53e5"')
            return self._fake_urlopen(req, timeout=timeout, **kwargs)

        urllib.request.urlopen = _broken
        out = self._build()
        seg = self._risk_seg(out)
        self.assertIn("研报 AI 风险点提示", seg)
        self.assertNotIn("risk_lines =", seg)
        self.assertNotIn("风险：残句", seg)


class AnalyzeBriefTest(unittest.TestCase):
    def _brief(self, titles, sources=("金十数据",)):
        return {name: [{"title": t, "url": ""} for t in titles] for name in sources}

    def test_returns_expected_fields(self):
        ana = sources.analyze_brief(self._brief(["现货铂金上涨超过7%", "标普500涨幅扩大至1.5%"]))
        for key in ("headline", "bias", "bull", "bear", "sectors", "top_themes"):
            self.assertIn(key, ana)
        self.assertEqual(ana["bull"] + ana["bear"], 100)
        self.assertIn(ana["bias"], ("偏多", "偏空", "中性"))

    def test_bullish_input_is_pianduo(self):
        ana = sources.analyze_brief(self._brief(["标普500涨幅扩大至1.5%", "现货铂金上涨超过7%", "云业务积压订单暴增150%"]))
        self.assertEqual(ana["bias"], "偏多")
        self.assertGreater(ana["bull"], ana["bear"])

    def test_bearish_input_is_piankong(self):
        ana = sources.analyze_brief(self._brief(["债务逾期、25起诉讼待解", "美股暴跌风险警示", "公司被立案面临多重危机"]))
        self.assertEqual(ana["bias"], "偏空")
        self.assertLess(ana["bull"], ana["bear"])

    def test_theme_detection(self):
        ana = sources.analyze_brief(self._brief(["OpenAI 发布 GPT-5 技术预览版", "Anthropic 数据中心大额投资"]))
        tags = [t[0] for t in ana["top_themes"]]
        self.assertIn("AI 算力", tags)

    def test_headline_references_top_theme(self):
        ana = sources.analyze_brief(self._brief(["OpenAI 发布 GPT-5 技术预览版", "AI 编程助手效率对比评测"]))
        self.assertTrue(any(tag in ana["headline"] for tag in ana["sectors"]))

    def test_empty_brief_is_neutral(self):
        ana = sources.analyze_brief({})
        self.assertEqual(ana["bias"], "中性")
        self.assertEqual((ana["bull"], ana["bear"]), (50, 50))

    def test_demo_brief_has_nonempty_summary(self):
        brief = {name: sources._demo_items(name) for name in sources.SOURCES}
        ana = sources.analyze_brief(brief)
        self.assertTrue(ana["headline"])
        self.assertTrue(ana["sectors"])

    def test_four_viewpoints_present(self):
        # 开篇四个观点：市场情绪 / 多空博弈概率 / 利好·利差板块 / 资金流向分析。
        ana = sources.analyze_brief(self._brief(["标普500涨幅扩大至1.5%", "现货铂金上涨超过7%"]))
        self.assertEqual(
            [p["label"] for p in ana["points"]],
            ["市场情绪", "多空博弈概率", "利好 / 利差板块", "资金流向分析"],
        )
        self.assertTrue(all(p["text"] for p in ana["points"]))
        for key in ("sectors_up", "sectors_down", "flow"):
            self.assertIn(key, ana)

    def test_battle_point_has_percent_and_sample_size(self):
        ana = sources.analyze_brief(self._brief(["标普500涨幅扩大至1.5%", "美股暴跌风险警示"]))
        battle = next(p["text"] for p in ana["points"] if p["key"] == "battle")
        self.assertIn("多方", battle)
        self.assertIn("%", battle)
        self.assertIn("多空信号", battle)

    def test_bullish_and_bearish_sectors_split(self):
        titles = [
            "AI 算力投资创纪录，数据中心扩产超预期",
            "光模块订单暴增，光通信景气度回升",
            "地产股债务逾期风险警示，房价承压下跌",
        ]
        ana = sources.analyze_brief(self._brief(titles))
        self.assertIn("AI 算力", ana["sectors_up"])
        self.assertNotIn("地产", ana["sectors_up"])
        self.assertIn("地产", ana["sectors_down"])
        self.assertIn("地产", ana["flow"])
        self.assertIn("回避", ana["flow"])

    def test_empty_brief_points_are_honest(self):
        ana = sources.analyze_brief({})
        self.assertEqual(ana["sectors_up"], [])
        self.assertEqual(ana["sectors_down"], [])
        battle = next(p["text"] for p in ana["points"] if p["key"] == "battle")
        self.assertIn("暂无", battle)


class HKEtfPairTest(_HeatmapOn, unittest.TestCase):
    """每个 AI 关键词都只能输出两个现有港股 ETF，并带对应指数 / 参考标的。"""

    def test_every_theme_keyword_has_exactly_two_hk_etfs(self):
        for tag, keywords in sources._THEMES:
            for raw in keywords:
                keyword = sources._heatmap_display(raw)
                pair = sources.hk_etf_pair(keyword, tag)
                self.assertEqual(len(pair), 2, (tag, keyword))
                self.assertEqual(len({item["code"] for item in pair}), 2, (tag, keyword))
                for item in pair:
                    self.assertRegex(item["code"], r"^\d{5}\.HK$")
                    self.assertIn(item["code"], sources._HK_ETF_CATALOG)
                    self.assertTrue(item["name"])
                    self.assertTrue(item["benchmark"])
                    self.assertTrue(item["mapping"])

    def test_precise_keyword_overrides(self):
        self.assertEqual([x["code"] for x in sources.hk_etf_pair("原油", "贵金属")],
                         ["03097.HK", "03175.HK"])
        self.assertEqual([x["code"] for x in sources.hk_etf_pair("数据中心", "AI 算力")],
                         ["02826.HK", "03140.HK"])
        self.assertIn("暂无现行纯白银 ETF",
                      sources.hk_etf_pair("白银", "贵金属")[0]["mapping"])

    def test_heatmap_returns_structured_pair_not_a_share_stocks(self):
        heatmap = sources.analyze_keyword_heatmap({"金十数据": [
            {"title": "AI 数据中心投资上涨，原油价格回升", "url": ""},
            {"title": "半导体芯片需求超预期", "url": ""},
        ]})
        self.assertTrue(heatmap["keywords"])
        legacy_stocks = ("浪潮信息", "中际旭创", "科大讯飞", "北方华创", "贵州茅台")
        for keyword in heatmap["keywords"]:
            self.assertEqual(len(keyword["etf_pair"]), 2)
            self.assertIn("港股 ETF 双标的", keyword["concept"])
            self.assertIn("对应标的：", keyword["etf_pair_text"])
            self.assertTrue(all(name not in keyword["reading"] for name in legacy_stocks))

    def test_sector_opportunity_also_contains_pair(self):
        analysis = sources.analyze_brief({"金十数据": [
            {"title": "AI 算力投资上涨超预期", "url": ""},
        ]})
        self.assertTrue(analysis["opportunity_sectors"])
        entry = analysis["opportunity_sectors"][0]
        self.assertEqual(len(entry["etf_pair"]), 2)
        self.assertIn("对应标的：", entry["etf_pair_text"])

    def test_new_listings_cover_eight_products(self):
        items = sources.hk_etf_new_listings()
        self.assertEqual([item["code"] for item in items], list(sources._HK_ETF_NEW_LISTINGS))
        self.assertEqual(len(items), 8)
        for item in items:
            self.assertIn(item["code"], sources._HK_ETF_CATALOG)
            self.assertTrue(item["name"])
            self.assertTrue(item["benchmark"])
            self.assertEqual(item["counters"]["HKD"], item["code"])
            self.assertIn("HKD", item["counter_text"])

    def test_every_new_listing_is_reachable_from_heatmap_pairs(self):
        used = set()
        for tag, keywords in sources._THEMES:
            used.update(x["code"] for x in sources.hk_etf_pair("", tag))
            for raw in keywords:
                keyword = sources._heatmap_display(raw)
                used.update(x["code"] for x in sources.hk_etf_pair(keyword, tag))
        for code in sources._HK_ETF_NEW_LISTINGS:
            self.assertIn(code, used, f"{code} 未进入任何热力图双标的")

    def test_multi_counter_codes_exposed(self):
        pair = sources.hk_etf_pair("光通信", "光通信")
        self.assertEqual([x["code"] for x in pair], ["03599.HK", "03191.HK"])
        self.assertEqual(pair[0]["counters"],
                         {"HKD": "03599.HK", "CNY": "83599.HK", "USD": "41599.HK"})
        self.assertTrue(pair[0]["multi_counter"])
        self.assertFalse(pair[1]["multi_counter"])
        self.assertEqual(pair[1]["counters"], {"HKD": "03191.HK"})
        self.assertEqual(sources._hk_etf_pair_counter_text(pair),
                         "03599.HK：HKD 03599.HK / CNY 83599.HK / USD 41599.HK")
        # 3197 的美元柜台是 4 位数 9197，按港交所 5 位写法存储。
        self.assertEqual(sources.hk_etf_counters("03197.HK")["USD"], "09197.HK")

    def test_heatmap_exposes_new_listings_and_counters(self):
        heatmap = sources.analyze_keyword_heatmap({"金十数据": [
            {"title": "光模块订单暴增，光通信景气度回升", "url": ""},
            {"title": "马来西亚交易所大型股走强，东盟资金流入", "url": ""},
        ]})
        self.assertEqual(len(heatmap["new_listings"]), 8)
        keywords = {kw["keyword"]: kw for kw in heatmap["keywords"]}
        self.assertIn("光通信", keywords)
        self.assertEqual([x["code"] for x in keywords["光通信"]["etf_pair"]],
                         ["03599.HK", "03191.HK"])
        self.assertIn("CNY 83599.HK", keywords["光通信"]["etf_counters_text"])
        self.assertIn("东盟", keywords)
        self.assertEqual([x["code"] for x in keywords["东盟"]["etf_pair"]],
                         ["03143.HK", "03599.HK"])

    def test_build_html_heatmap_shows_new_etf_pool(self):
        out = sources.build_html({"金十数据": [
            {"title": "光模块订单暴增，光通信景气度回升", "url": ""},
        ]})
        heatmap = out[out.index("AI 情绪热力图"):out.index("AI 政策分析")]
        self.assertIn("本版新纳入 8 只港交所 ETF", heatmap)
        self.assertIn("03599", heatmap)
        self.assertIn("CNY 83599.HK", heatmap)


class QuantDailyWiringTest(_HeatmapOn, _NewsCardOn, unittest.TestCase):
    """「AI 量化日报」接入推送：卡片必须存在、位置在快讯之前、内容不编数。"""

    def _brief(self):
        return {"金十数据": [{"title": "半导体板块大涨，算力需求旺盛", "url": ""}]}

    def test_build_html_renders_quant_card(self):
        out = sources.build_html(self._brief())
        self.assertIn('<span class="tag">AI 量化日报</span>', out)
        self.assertIn("权益仓位中枢", out)
        # 状态类文字（数据完整度 / 未取得 / 数据暂缺）同样不展示
        self.assertNotIn("数据完整度", out)
        self.assertNotIn("数据暂缺", out)
        self.assertLess(out.index('<span class="tag">AI 量化日报</span>'),
                        out.index('<span class="tag">全网快讯</span>'))

    def test_daily_summary_leads_quant_follows(self):
        # 分析师晨报顺序：刊头 → AI 每日总结先给结论 → AI 量化日报模型仓位紧随其后。
        out = sources.build_html(self._brief())
        quant_at = out.index('<span class="tag">AI 量化日报</span>')
        brief_at = out.index('<span class="tag">AI 每日总结</span>')
        self.assertLess(out.index("八爪 AI·全景分析"), brief_at)      # 刊头仍在最前
        self.assertLess(brief_at, quant_at)                          # 结论先于量化卡
        for label in ("AI 看盘", "AI 情绪热力图", "AI 政策分析",
                      "AI 板块机会", "大 V 分析"):
            self.assertGreater(out.index(f'<span class="tag">{label}</span>'), quant_at, label)
        # 每日总结与量化卡之间不夹别的卡片（between 末尾正好是量化卡自己的开标签）
        between = out[brief_at:quant_at]
        self.assertEqual(between.count('<div class="card">'), 1)

    def test_quant_card_accepts_injected_report(self):
        import quant_daily
        report = quant_daily.daily(demo=True, as_of=quant_daily.DEMO_AS_OF)
        out = sources.build_html(self._brief(), quant=report)
        self.assertIn("2026-10-26，指数集体收涨", out)
        self.assertIn("2026-10-26", out)

    def test_quant_card_degrades_without_breaking_push(self):
        # 量化模块抛出异常时，推送仍要发得出去（只是不出这张卡）。
        original = sources._quant_report
        sources._quant_report = lambda brief, review: None
        try:
            out = sources.build_html(self._brief())
            self.assertNotIn('<span class="tag">AI 量化日报</span>', out)
            self.assertIn('<span class="tag">全网快讯</span>', out)
        finally:
            sources._quant_report = original


class SectorOpportunityTest(unittest.TestCase):
    """「AI 板块机会」板块：机会方向（净多头 Top 4）/ 承压方向（净空头 Top 2）+ 支撑证据。"""

    def _brief(self, titles, sources=("金十数据",)):
        return {name: [{"title": t, "url": f"https://example.com/{i}"} for i, t in enumerate(titles)]
                for name in sources}

    def test_opportunity_fields_and_counts(self):
        ana = sources.analyze_brief(self._brief([
            "贵金属黄金价格暴涨创新高",
            "地产股债务逾期风险警示，房价承压下跌",
        ]))
        opp = ana["opportunity_sectors"]
        self.assertEqual(len(opp), 1)
        self.assertEqual(opp[0]["tag"], "贵金属")
        self.assertEqual(opp[0]["up"], 1)
        self.assertEqual(opp[0]["down"], 0)
        self.assertEqual(opp[0]["net"], 1)
        self.assertEqual(opp[0]["mentions"], 1)
        self.assertEqual(opp[0]["sources"], 1)
        self.assertEqual(len(opp[0]["evidence"]), 1)
        self.assertEqual(opp[0]["evidence"][0]["source"], "金十数据")
        self.assertTrue(opp[0]["evidence"][0]["title"])

    def test_opportunity_ranking_and_top4_limit(self):
        # 净多信号：贵金属 3、AI 算力 2、其余各 1 → 按净信号强度排序，且只取 Top 4。
        titles = [
            "黄金价格暴涨创新高",
            "白银大幅上涨，贵金属反弹",
            "稀土矿产出口利好，价格回升",
            "AI 算力投资创新高，数据中心扩产超预期",
            "人工智能大模型订单暴增",
            "光模块订单暴增，光通信景气度回升",
            "半导体设备股大涨，芯片扩产加速",
            "央行宣布降息，美元流动性暴增",
            "医药医疗股反弹，临床数据超预期",
        ]
        ana = sources.analyze_brief(self._brief(titles))
        tags = [e["tag"] for e in ana["opportunity_sectors"]]
        self.assertEqual(len(tags), 4)
        self.assertEqual(tags[0], "贵金属")
        self.assertEqual(tags[1], "AI 算力")
        self.assertNotIn("美联储", tags)  # 净信号较弱的主题被 Top 4 截断
        # 前 3 名必须与「利好 / 利差板块」观点的利好板块一致（同一套排序）。
        self.assertEqual(tags[:3], ana["sectors_up"])

    def test_pressure_ranking_and_top2_limit(self):
        # 净空信号：地产 2、地缘 1、消费 1 → 承压方向只取 Top 2。
        titles = [
            "地产股债务逾期，房价下跌承压",
            "楼市房企风险警示，股价暴跌",
            "伊朗海峡危机风险警示",
            "消费疲软，零售额下跌",
        ]
        ana = sources.analyze_brief(self._brief(titles))
        tags = [e["tag"] for e in ana["pressure_sectors"]]
        self.assertEqual(tags, ["地产", "地缘"])
        self.assertEqual(ana["pressure_sectors"][0]["net"], -2)
        self.assertNotIn("消费", tags)
        self.assertEqual(tags[:2], ana["sectors_down"])

    def test_evidence_prefers_matching_direction(self):
        titles = [
            "AI 大模型扩产，算力投资暴增",
            "人工智能数据中心订单超预期",
            "AI 概念股暴跌，算力泡沫争议",
        ]
        ana = sources.analyze_brief(self._brief(titles))
        opp = ana["opportunity_sectors"][0]
        self.assertEqual(opp["tag"], "AI 算力")
        self.assertEqual(opp["up"], 2)
        self.assertEqual(opp["down"], 1)
        self.assertEqual([ev["title"] for ev in opp["evidence"]],
                         [titles[0], titles[1], titles[2]])  # 多头证据在前

    def test_evidence_keeps_cross_source_corroboration(self):
        # 同一标题被多个数据源命中（跨源佐证）：证据保留两条，便于展示多源共振。
        ana = sources.analyze_brief(self._brief(
            ["黄金价格暴涨创新高"], sources=("金十数据", "财联社 电报")))
        opp = ana["opportunity_sectors"][0]
        self.assertEqual(opp["sources"], 2)
        self.assertEqual(len(opp["evidence"]), 2)
        self.assertEqual({ev["source"] for ev in opp["evidence"]}, {"金十数据", "财联社 电报"})

    def test_signals_sample_size(self):
        ana = sources.analyze_brief(self._brief([
            "黄金价格暴涨创新高",
            "地产股债务逾期风险警示，房价下跌",
            "今天天气不错",  # 无方向信号，不计入样本
        ]))
        self.assertEqual(ana["signals"], 2)

    def test_empty_brief_has_no_opportunities(self):
        ana = sources.analyze_brief({})
        self.assertEqual(ana["opportunity_sectors"], [])
        self.assertEqual(ana["pressure_sectors"], [])
        self.assertEqual(ana["signals"], 0)



class PolicySectionTest(unittest.TestCase):
    """「AI 政策分析」板块：政策维度热度 + 多空方向 + 鹰鸽取向（含否定翻转）。"""

    def _brief(self, titles, src=("金十数据",)):
        return {name: [{"title": t, "url": f"https://example.com/{i}"} for i, t in enumerate(titles)]
                for name in src}

    @staticmethod
    def _kanpan():
        """注入三市场快照，避免 HTML 测试打行情接口。"""
        return dict(
            review=sources.analyze_ashare(market=sources._ASHARE_SNAPSHOT),
            hk_review=sources.analyze_hk(market=sources._HK_SNAPSHOT),
            us_review=sources.analyze_us(market=sources._US_SNAPSHOT),
        )

    def test_meeting_and_official_media_are_separate_dimensions(self):
        # 用户问的原话：「证监会开会为什么不体现」「央视发的新闻为什么不体现」。
        # 这两类必须是独立维度，否则只会被并进「资本市场监管」的一条提及里。
        tags = [tag for tag, _ in sources._POLICY_BUCKETS]
        self.assertEqual(tags[:2], ["会议与顶层部署", "官媒权威发布 · 央视新华社"])
        self.assertEqual(len(tags), 10)
        p = sources.analyze_policy(self._brief([
            "证监会党委（扩大）会议传达学习全会精神，全力稳市场稳预期",
            "央视新闻：金融街论坛年会释放多项金融政策信号",
            "新华社：央行 10 月 30 日起每个工作日开展隔夜逆回购",
        ]))
        by_tag = {entry["tag"]: entry for entry in p["buckets"]}
        self.assertIn("会议与顶层部署", by_tag)
        self.assertEqual(by_tag["会议与顶层部署"]["sources"], 1)
        self.assertIn("官媒权威发布 · 央视新华社", by_tag)
        self.assertEqual(by_tag["官媒权威发布 · 央视新华社"]["mentions"], 2)
        # 央视 / 新华社是官方口径，不算「市场化媒体转述」。
        # 源名带括号的节目名（如「央视新闻 要闻」）由前缀「央视」覆盖，不做全名匹配。
        self.assertTrue(any(marker in "央视新闻 要闻" for marker in sources._OFFICIAL_VOICE_SOURCES))
        self.assertIn("新华社", sources._OFFICIAL_VOICE_SOURCES)
        self.assertTrue(sources._is_official_voice("央视新闻 要闻", "任何标题"))

    def test_official_voice_block_is_always_rendered(self):
        # 「官方口径」不靠热度排名：地缘 / 美联储再热，会议与官媒两行也要出现在卡片里。
        brief = self._brief([
            "美国拟对中国数据中心设备加征关税并实施出口管制",
            "美联储官员称通胀仍高，需继续加息",
            "国务院常务会议部署稳就业稳经济",
            "央视新闻：金融街论坛释放多项政策信号",
        ])
        policy = sources.analyze_policy(brief)
        voice = policy["official_voice"]
        self.assertEqual(voice["tags"], sources._OFFICIAL_VOICE_BUCKETS)
        self.assertEqual([entry["tag"] for entry in voice["buckets"]], list(voice["tags"]))
        self.assertGreaterEqual(voice["mentions"], 2)
        html = sources.build_html(brief, **self._kanpan())
        self.assertIn("官方口径", html)
        self.assertIn("会议与顶层部署", html)
        self.assertIn("官媒权威发布 · 央视新华社", html)

    def test_policy_buckets_heat_and_counts(self):
        p = sources.analyze_policy(self._brief([
            "美联储加息 25 个基点，缩表加速",
            "央行开展 5000 亿元买断式逆回购，流动性净投放",
            "美国拟对中国数据中心设备加征关税并实施出口管制",
        ]))
        tags = {b["tag"] for b in p["buckets"]}
        self.assertIn("货币政策 · 美联储", tags)
        self.assertIn("央行 · 流动性", tags)
        self.assertIn("财政 · 关税与债务", tags)
        fed = next(b for b in p["buckets"] if b["tag"] == "货币政策 · 美联储")
        self.assertEqual(fed["sources"], 1)
        self.assertEqual(fed["mentions"], 1)
        self.assertEqual(p["sources_hit"], 1)
        self.assertEqual(p["mentions"], 3)

    def test_hawkish_vs_dovish_stance(self):
        hawk = sources.analyze_policy(self._brief(["美联储鹰派发声：年内继续加息、维持缩表"]))
        dove = sources.analyze_policy(self._brief(["央行宣布降准降息，释放流动性支持实体经济"]))
        self.assertEqual(hawk["stance"], "偏鹰")
        self.assertEqual(dove["stance"], "偏鸽")

    def test_negation_flips_stance(self):
        # 「不再那么鸽派」= 立场转鹰：否定词必须把票翻转，而不是按字面计入鸽派。
        p = sources.analyze_policy(self._brief([
            "“新美联储通讯社”：贝森特政策反应函数转向不再那么鸽派",
            "Bessent policy reaction function shifts, no longer so dovish",
        ]))
        self.assertEqual(p["stance"], "偏鹰")
        self.assertGreaterEqual(p["hawk"], 2)
        self.assertEqual(p["dove"], 0)
        fed = next(b for b in p["buckets"] if b["tag"] == "货币政策 · 美联储")
        self.assertEqual(fed["evidence"][0]["stance"], "鹰派")

    def test_ascii_keywords_need_word_boundary(self):
        # FedEx / 含 fed 的普通单词不应被当成「美联储（Fed）」政策信号。
        p = sources.analyze_policy(self._brief(["FedEx 季度营收超预期，上调全年指引"]))
        self.assertEqual(p["mentions"], 0)
        self.assertEqual(p["buckets"], [])
        self.assertIn("暂无政策面信号", p["headline"])

    def test_direction_and_pressure_split(self):
        p = sources.analyze_policy(self._brief([
            "央行降准降息，流动性宽松预期利好股市",
            "伊朗海峡局势升级，制裁与战争风险警示",
        ]))
        self.assertIn("央行 · 流动性", p["up_tags"])
        self.assertIn("地缘与贸易政策", p["down_tags"])
        self.assertEqual(p["bull"], 1)
        self.assertEqual(p["bear"], 1)
        self.assertEqual(p["signals"], 2)

    def test_cross_source_dedupe(self):
        # 同一条新闻被多个源命中：整体提及按 (来源, 标题) 去重计 2 条，但热度只算 2 条独立来源。
        p = sources.analyze_policy(self._brief(
            ["美联储维持利率不变"], src=("金十数据", "财联社 电报")))
        self.assertEqual(p["mentions"], 2)
        self.assertEqual(p["sources_hit"], 2)
        fed = next(b for b in p["buckets"] if b["tag"] == "货币政策 · 美联储")
        self.assertEqual(fed["sources"], 2)

    def test_empty_brief_is_honest(self):
        p = sources.analyze_policy({})
        self.assertEqual(p["buckets"], [])
        self.assertEqual(p["mentions"], 0)
        self.assertEqual(p["stance"], "中性")
        self.assertIn("暂无政策面信号", p["headline"])
        self.assertNotIn("偏鹰", p["headline"])
        self.assertEqual(p["headline"].count("。"), 1)

    def test_demo_brief_has_policy_content(self):
        brief = {name: sources._demo_items(name) for name in sources.SOURCES}
        p = sources.analyze_policy(brief)
        self.assertTrue(p["buckets"])
        self.assertTrue(p["headline"])
        self.assertLessEqual(len(p["headline"]), 200)
        self.assertEqual(p["headline"].count("。"), 1)  # 对外政策总结只用一句话

    def test_analyze_brief_exposes_policy(self):
        ana = sources.analyze_brief(self._brief(["美联储加息"]))
        self.assertIn("policy", ana)
        self.assertEqual(ana["policy"]["buckets"][0]["tag"], "货币政策 · 美联储")

    def test_build_html_renders_policy_card(self):
        brief = {
            "华尔街见闻 快讯": [{"title": "“新美联储通讯社”：贝森特政策反应函数转向不再那么鸽派", "url": ""}],
            "金十数据": [
                {"title": "央行降准降息，流动性宽松利好成长板块", "url": ""},
                {"title": "伊朗海峡危机升级，制裁风险警示", "url": ""},
            ],
        }
        out = sources.build_html(brief, **self._kanpan())
        self.assertIn("AI 政策分析", out)
        self.assertIn("政策主线", out)
        self.assertIn("政策净空", out)
        self.assertIn("偏鹰", out)
        self.assertIn("条政策提及", out)
        # 位置：「AI 每日总结 → AI 看盘」之后，其后是「AI 政策深度」，再到「AI 板块机会」。
        # 用卡片标题标签定位（正文里也会互相引用板块名，裸文本匹配不可靠）。
        def at(label: str) -> int:
            return out.index(f'<span class="tag">{label}</span>')

        self.assertLess(at("AI 每日总结"), at("AI 看盘"))
        self.assertLess(at("AI 看盘"), at("AI 政策分析"))
        self.assertLess(at("AI 政策分析"), at("AI 政策深度"))
        self.assertLess(at("AI 政策深度"), at("AI 板块机会"))
        self.assertNotIn("AI 政策研报", out)          # 2026-10-28 起整栏下线

    def test_build_html_policy_card_honest_when_no_signals(self):
        out = sources.build_html({"金十数据": [{"title": "今天天气不错", "url": ""}]}, **self._kanpan())
        self.assertIn("AI 政策分析", out)
        self.assertIn("暂无政策面信号可统计", out)

    def test_build_html_policy_evidence_is_escaped(self):
        brief = {"金十数据": [{"title": "美联储：<script>alert(1)</script> 加息", "url": ""}]}
        out = sources.build_html(brief, **self._kanpan())
        self.assertIn("&lt;script&gt;", out)
        self.assertNotIn("<script>alert", out)


class PolicyKnowledgeBaseTest(unittest.TestCase):
    """①政策法规知识库（RAG）：检索历史政策 → 与新信号对比分析。"""

    def test_kb_covers_every_policy_dimension(self):
        # 知识库必须覆盖全部 8 个政策维度，否则某个维度当天命中时检索不到背景知识。
        dimensions = {entry["dimension"] for entry in sources._POLICY_KB}
        for tag, _keywords in sources._POLICY_BUCKETS:
            self.assertIn(tag, dimensions, f"知识库缺少维度：{tag}")

    def test_kb_entries_have_required_fields(self):
        required = {"id", "date", "issuer", "doctype", "title", "dimension", "phrase",
                    "keywords", "summary", "market_effect", "industries"}
        for entry in sources._POLICY_KB:
            self.assertTrue(required <= set(entry), f"{entry.get('id')} 缺字段：{required - set(entry)}")
        ids = [entry["id"] for entry in sources._POLICY_KB]
        self.assertEqual(len(ids), len(set(ids)), "知识库条目 id 必须唯一")

    def test_retrieval_matches_keywords_and_dimension(self):
        hits = sources.retrieve_policy_context("央行降准并开展买断式逆回购，保持流动性充裕",
                                               tags=["央行 · 流动性"], top_k=3)
        self.assertTrue(hits)
        top = hits[0]
        self.assertEqual(top["dimension"], "央行 · 流动性")
        self.assertIn("降准", top["matched"])
        self.assertGreaterEqual(top["score"], sources._POLICY_KB_WEIGHTS["keyword"]
                                + sources._POLICY_KB_WEIGHTS["dimension"])
        self.assertIn("命中", top["why"])

    def test_retrieval_ranks_by_score_then_recency(self):
        hits = sources.retrieve_policy_context("出口管制 实体清单 制裁 半导体设备",
                                               tags=["地缘与贸易政策"], top_k=5)
        scores = [hit["score"] for hit in hits]
        self.assertEqual(scores, sorted(scores, reverse=True))
        self.assertIn("BIS-CHIPRULE-202412", [hit["id"] for hit in hits])

    def test_retrieval_respects_top_k_and_returns_nothing_without_signal(self):
        self.assertLessEqual(len(sources.retrieve_policy_context("央行降准", tags=["央行 · 流动性"], top_k=2)), 2)
        self.assertEqual(sources.retrieve_policy_context("今天天气不错"), [])

    def test_policy_knowledge_attaches_comparison(self):
        policy = sources.analyze_policy({"金十数据": [{"title": "美联储鹰派转向，暗示继续加息缩表", "url": ""}]},
                                        deep=False)
        kb = sources.policy_knowledge(policy)
        self.assertTrue(kb["hits"])
        self.assertEqual(len(kb["comparison"]), len(kb["hits"]))
        self.assertIn("历史对照", kb["comparison"][0])
        self.assertIn(kb["hits"][0]["phrase"], kb["comparison"][0])

    def test_policy_knowledge_is_honest_without_signals(self):
        kb = sources.policy_knowledge(sources.analyze_policy({"金十数据": [{"title": "今天天气不错", "url": ""}]},
                                                             deep=False))
        self.assertEqual(kb["hits"], [])
        self.assertIn("未启动", kb["note"])


class PolicyModifierTest(unittest.TestCase):
    """③金融术语口径：政策修饰词的经济学 + 法学解读。"""

    def test_easing_and_tightening_modifiers(self):
        loose = sources.interpret_policy_modifiers("稳健的货币政策转为适度宽松，保持流动性充裕")
        tight = sources.interpret_policy_modifiers("监管从严，严禁违规减持，依法依规查处")
        self.assertEqual(loose["bias"], "偏松")
        self.assertEqual(tight["bias"], "偏紧")
        self.assertGreater(loose["score"], 0)
        self.assertLess(tight["score"], 0)

    def test_modifier_carries_market_and_legal_meaning(self):
        hits = sources.interpret_policy_modifiers("证监会从严监管，严禁财务造假")["hits"]
        words = {hit["word"] for hit in hits}
        self.assertIn("从严", words)
        self.assertIn("严禁", words)
        ban = next(hit for hit in hits if hit["word"] == "严禁")
        self.assertLess(ban["strength"], 0)
        self.assertTrue(ban["legal"])       # 禁止性规范必须给出法学含义
        self.assertTrue(ban["market"])      # 同时给出市场含义
        # 解读句要落到具体的市场含义，而不是只给一个标签。
        self.assertIn("降准降息预期升温", sources.interpret_policy_modifiers("适度宽松")["reading"])

    def test_longest_match_wins(self):
        # 「适度宽松」命中后不再重复计入被它包含的短词，避免同一表述被双重计权。
        hits = sources.interpret_policy_modifiers("实施适度宽松的货币政策")["hits"]
        words = [hit["word"] for hit in hits]
        self.assertIn("适度宽松", words)
        self.assertNotIn("适度", words)

    def test_no_modifier_is_honest(self):
        out = sources.interpret_policy_modifiers("现货黄金上涨超过7%")
        self.assertEqual(out["hits"], [])
        self.assertEqual(out["bias"], "中性")
        self.assertIn("未命中政策修饰词", out["reading"])


class PolicySentimentTest(unittest.TestCase):
    """④政策舆情情感打分：正向 / 中性 / 负向 + 官媒与市场的预期差。"""

    @staticmethod
    def _brief(items):
        return {name: [{"title": title, "url": ""} for title in titles] for name, titles in items.items()}

    def test_positive_negative_neutral_counts(self):
        out = sources.analyze_policy_sentiment(self._brief({
            "金十数据": [
                "央行降准降息支持实体经济，流动性宽松利好股市",     # 正向
                "监管从严查处违规减持，立案调查警示风险",           # 负向
                "央行公告开展逆回购操作",                          # 中性（无极性词）
            ],
        }))
        overall = out["overall"]
        self.assertEqual((overall["positive"], overall["negative"], overall["neutral"]), (1, 1, 1))
        self.assertEqual(overall["total"], 3)
        self.assertEqual(overall["ratio"], "正向 1 : 中性 1 : 负向 1")
        labels = {item["title"]: item["label"] for item in out["items"]}
        self.assertEqual(labels["央行降准降息支持实体经济，流动性宽松利好股市"], "正向")
        self.assertEqual(labels["监管从严查处违规减持，立案调查警示风险"], "负向")

    def test_amplifier_words_double_the_weight(self):
        plain = sources.analyze_policy_sentiment(self._brief({"金十数据": ["央行降准，流动性宽松"]}))
        loud = sources.analyze_policy_sentiment(self._brief({"金十数据": ["罕见！央行降准，流动性宽松"]}))
        self.assertGreater(loud["items"][0]["score"], plain["items"][0]["score"])

    def test_official_versus_market_gap_opens_policy_window(self):
        out = sources.analyze_policy_sentiment(self._brief({
            "国务院 政策解读": ["有关负责人解读：政策支持实体经济发展，促进就业稳定"],
            "金十数据": ["监管从严查处，制裁风险警示，市场担忧情绪蔓延"],
        }))
        self.assertEqual(out["official"]["total"], 1)
        self.assertEqual(out["market"]["total"], 1)
        self.assertGreater(out["gap"], 0.3)
        self.assertIn("政策窗口期", out["window"]["label"])
        self.assertIn("不作为投资依据", out["window"]["note"])

    def test_only_policy_related_items_are_scored(self):
        out = sources.analyze_policy_sentiment(self._brief({
            "金十数据": ["某公司季度净利润暴涨超预期", "央行降准释放流动性"],
        }))
        self.assertEqual(out["overall"]["total"], 1)   # 与政策无关的多空新闻不计入政策舆情

    def test_no_policy_news_is_honest(self):
        out = sources.analyze_policy_sentiment(self._brief({"金十数据": ["今天天气不错"]}))
        self.assertEqual(out["overall"]["total"], 0)
        self.assertEqual(out["window"]["label"], "无政策舆情样本")


class PolicyGraphTest(unittest.TestCase):
    """⑤政策传导图谱：政策主体 → 受影响行业 → 产业链上下游节点。"""

    def test_chain_links_subject_industry_and_nodes(self):
        policy = sources.analyze_policy(
            {"金十数据": [{"title": "美国对中国半导体设备实施出口管制并加征关税，制裁风险升温", "url": ""}]},
            deep=False)
        graph = sources.policy_chain_graph(policy)
        self.assertTrue(graph["chains"])
        buckets = {chain["bucket"] for chain in graph["chains"]}
        self.assertIn("地缘与贸易政策", buckets)     # 出口管制 / 制裁命中地缘维度
        self.assertIn("财政 · 关税与债务", buckets)   # 加征关税同时命中财政维度
        chain = next(c for c in graph["chains"] if c["bucket"] == "地缘与贸易政策")
        self.assertTrue(chain["subject"] and chain["industries"])
        self.assertTrue(chain["upstream"] and chain["midstream"] and chain["downstream"])
        self.assertIn(chain["direction"], ("净多", "净空", "中性"))
        self.assertIn("→", chain["note"])
        kinds = {node["kind"] for node in graph["nodes"]}
        self.assertTrue({"subject", "industry", "上游", "中游", "下游"} <= kinds)
        self.assertTrue(graph["edges"])

    def test_graph_is_honest_without_signals(self):
        graph = sources.policy_chain_graph(sources.analyze_policy({"金十数据": [{"title": "天气", "url": ""}]},
                                                                  deep=False))
        self.assertEqual(graph["chains"], [])
        self.assertIn("未展开", graph["note"])


class PolicyReasoningTest(unittest.TestCase):
    """②高级分析师推理链 + 思维导图 + 结构化政策影响研报。"""

    @staticmethod
    def _policy(titles=("美联储鹰派转向暗示继续加息，美债收益率上行",
                        "美国对数据中心设备加征关税并实施出口管制，制裁风险警示",
                        "央行开展买断式逆回购，流动性净投放支持实体经济")):
        return sources.analyze_policy({"华尔街见闻 快讯": [{"title": t, "url": ""} for t in titles]},
                                      deep=False)

    def test_four_steps_in_fixed_order(self):
        reasoning = sources.analyze_policy_reasoning(self._policy())
        self.assertEqual([step["label"] for step in reasoning["steps"]],
                         ["宏观背景", "行业限制", "资金流向", "受益板块"])
        self.assertEqual([step["no"] for step in reasoning["steps"]], ["01", "02", "03", "04"])
        for step in reasoning["steps"]:
            self.assertTrue(step["text"])
            self.assertIn(step["key"], ("macro", "industry", "flow", "beneficiary"))

    def test_steps_are_grounded_in_evidence(self):
        policy = self._policy()
        reasoning = sources.analyze_policy_reasoning(
            policy, kb=sources.policy_knowledge(policy),
            sentiment=sources.analyze_policy_sentiment(
                {"华尔街见闻 快讯": [{"title": t, "url": ""} for t in
                                    ("美联储鹰派转向暗示继续加息，美债收益率上行",)]}),
            graph=sources.policy_chain_graph(policy))
        evidence = [ev for step in reasoning["steps"] for ev in step["evidence"]]
        self.assertTrue(evidence)
        self.assertTrue({ev["type"] for ev in evidence} <= {"news", "kb"})
        self.assertIn("货币政策", reasoning["steps"][0]["text"])    # 宏观背景引用当日真实统计
        self.assertIn("政策净空", reasoning["steps"][1]["text"])   # 行业限制引用净空维度

    def test_confidence_scales_with_sample_size(self):
        self.assertEqual(sources._policy_confidence({"sources_hit": 8, "mentions": 20, "signals": 10}), "高")
        self.assertEqual(sources._policy_confidence({"sources_hit": 2, "mentions": 4, "signals": 2}), "中")
        self.assertEqual(sources._policy_confidence({}), "低")

    def test_mindmap_structure(self):
        policy = self._policy()
        kb = sources.policy_knowledge(policy)
        reasoning = sources.analyze_policy_reasoning(policy, kb=kb)
        mindmap = sources.policy_mindmap(policy, reasoning, kb, sources.analyze_policy_sentiment({}),
                                         sources.policy_chain_graph(policy),
                                         {"lstm": {"summary": "—"}, "prophet": {"summary": "—"}})
        self.assertIn("政策分析", mindmap["root"])
        labels = [branch["label"] for branch in mindmap["branches"]]
        self.assertIn("宏观背景", labels)
        self.assertIn("产业链传导", labels)
        self.assertIn("模型视角", labels)
        for branch in mindmap["branches"]:
            self.assertTrue(branch["children"], f"分支「{branch['label']}」没有子节点")

    def test_research_note_rating_long_term_and_risks(self):
        policy = self._policy()
        kb = sources.policy_knowledge(policy)
        sentiment = sources.analyze_policy_sentiment({})
        graph = sources.policy_chain_graph(policy)
        modifiers = sources.interpret_policy_modifiers(kb["query"])
        reasoning = sources.analyze_policy_reasoning(policy, kb, sentiment, graph, modifiers)
        note = sources.policy_research_note(policy, reasoning, kb, graph, sentiment, modifiers,
                                            {"lstm": {"summary": "L"}, "prophet": {"summary": "P"}})
        self.assertEqual(note["rating"], "政策承压（偏空）")
        self.assertTrue(note["abstract"] and note["horizon"])
        self.assertTrue(note["long_term"])
        for item in note["long_term"]:
            self.assertIn(item["nature"], ("结构性", "周期性"))
            self.assertIn("个月", item["horizon"])
            self.assertIn("→", item["impact"])
        self.assertTrue(note["risks"])
        self.assertIn("不作为投资依据", note["disclaimer"])

    def test_deep_layer_is_honest_without_signals(self):
        policy = sources.analyze_policy({"金十数据": [{"title": "今天天气不错", "url": ""}]}, deep=False)
        reasoning = sources.analyze_policy_reasoning(policy)
        self.assertIn("证据不足", reasoning["steps"][1]["text"])
        note = sources.policy_research_note(policy, reasoning, sources.policy_knowledge(policy),
                                            sources.policy_chain_graph(policy),
                                            sources.analyze_policy_sentiment({}),
                                            sources.interpret_policy_modifiers(""),
                                            {"lstm": {"summary": "—"}, "prophet": {"summary": "—"}})
        self.assertEqual(note["rating"], "政策中性（结构分化）")
        self.assertTrue(any("样本覆盖有限" in risk for risk in note["risks"]))


class PolicyModelTest(unittest.TestCase):
    """⑥⑦LSTM 与 Prophet 式分解：真实算法、可复算、样本不足时诚实降级。"""

    @staticmethod
    def _series(closes, start="2026-01-05"):
        day = sources.datetime.strptime(start, "%Y-%m-%d")
        dates = []
        for _ in closes:
            while day.weekday() >= 5:
                day += sources.timedelta(days=1)
            dates.append(str(day.date()))
            day += sources.timedelta(days=1)
        return {"name": "测试序列", "source": "test", "dates": dates, "closes": closes}

    @staticmethod
    def _ar1_series(points=120, seed=7):
        rng = random.Random(seed)
        closes, level, prev, returns = [100.0], 100.0, 0.5, []
        for _ in range(points):
            ret = 0.75 * prev + rng.uniform(-0.05, 0.05)
            returns.append(ret)
            prev = ret
            level *= (1 + ret / 100.0)
            closes.append(round(level, 4))
        return PolicyModelTest._series(closes), returns

    def test_lstm_trains_and_forecasts(self):
        series, returns = self._ar1_series()
        out = sources.lstm_policy_forecast(series, epochs=60)
        self.assertTrue(out["available"])
        self.assertLess(out["loss_last"], out["loss_first"])          # 训练确实在优化
        self.assertEqual(len(out["path"]), out["horizon"])
        self.assertEqual([p["step"] for p in out["path"]], list(range(1, out["horizon"] + 1)))
        # 学到 AR(1) 的符号：上一个收益为正时，首日外推同向。
        self.assertEqual(out["path"][0]["ret"] > 0, (0.75 * returns[-1]) > 0)
        self.assertIn("训练样本", out["summary"])
        self.assertIn("模型情景", out["note"])

    def test_lstm_policy_scenario_shifts_the_path(self):
        series, _returns = self._ar1_series(points=60)
        base = sources.lstm_policy_forecast(series, epochs=30)
        loose = sources.lstm_policy_forecast(series, epochs=30, shock=0.8)
        self.assertNotEqual(loose["shock_delta"], 0.0)
        self.assertEqual(len(loose["shock_path"]), len(base["path"]))

    def test_lstm_refuses_short_series(self):
        out = sources.lstm_policy_forecast(self._series([100.0, 101.0, 102.0]))
        self.assertFalse(out["available"])
        self.assertEqual(out["path"], [])
        self.assertIn("不外推", out["summary"])

    def test_prophet_recovers_trend_seasonality_and_policy_shock(self):
        rng = random.Random(11)
        closes, level, day, event = [], 1000.0, 0, None
        dates = []
        while len(dates) < 80:
            current = sources.datetime(2026, 1, 5) + sources.timedelta(days=day)
            day += 1
            if current.weekday() >= 5:
                continue
            season = 0.004 * math.sin(2 * math.pi * len(dates) / 5.0)
            shock = 0.0
            if len(dates) == 40:
                shock, event = 0.02, str(current.date())
            level *= 1 + 0.0015 + season + shock + rng.uniform(-0.002, 0.002)
            dates.append(str(current.date()))
            closes.append(round(level, 4))
        dec = sources.prophet_policy_decompose({"name": "SYN", "source": "test", "dates": dates,
                                                "closes": closes}, events=[event], changepoints=2)
        self.assertTrue(dec["available"])
        self.assertGreater(dec["r2"], 0.9)
        self.assertGreater(dec["trend_total_pct"], 0)                      # 真值：温和上行趋势
        self.assertGreater(dec["season_amplitude_pct"], 0.15)              # 真值：周度振幅 0.40%
        self.assertLess(dec["season_amplitude_pct"], 0.8)
        effect = dec["policy_effects"][0]
        self.assertEqual(effect["event"], event)
        self.assertGreater(effect["event_study_pct"], 1.4)                 # 真值：+2.0% 的政策跳变
        self.assertLess(effect["event_study_pct"], 2.6)
        self.assertEqual(effect["label"], "正向冲击")
        self.assertGreater(dec["vol_ratio"], 1.0)                          # 政策窗口内波动放大
        self.assertEqual(len(dec["forecast"]), dec["horizon"])
        self.assertEqual(dec["seasonality_last5_pct"].__len__(), 5)

    def test_prophet_notes_when_no_event_in_window(self):
        dec = sources.prophet_policy_decompose(self._series([100 + i * 0.4 for i in range(40)]))
        self.assertTrue(dec["available"])
        self.assertEqual(dec["policy_effects"], [])
        self.assertIn("不可辨识", dec["summary"])

    def test_prophet_refuses_short_series(self):
        out = sources.prophet_policy_decompose(self._series([100.0, 101.0]))
        self.assertFalse(out["available"])
        self.assertIn("不可辨识", out["summary"])

    def test_series_sources(self):
        klines = {"上证指数": {
            "2026-09-01": {"close": 3900.0, "source": "eastmoney"},
            "2026-09-02": {"close": 3910.0, "source": "eastmoney"},
            "2026-09-03": {"close": 3925.0, "source": "eastmoney"},
        }}
        series = sources.policy_series_from_klines(klines)
        self.assertEqual(series["name"], "上证指数")
        self.assertEqual(series["source"], "eastmoney")
        self.assertEqual(series["closes"], [3900.0, 3910.0, 3925.0])
        self.assertEqual(series["dates"], ["2026-09-01", "2026-09-02", "2026-09-03"])
        # 缓存的日 K 优先；没有缓存时回退合成演示序列，并明确标注为非真实数据。
        sources.set_policy_klines(klines)
        try:
            self.assertEqual(sources.get_policy_series()["source"], "eastmoney")
        finally:
            sources.set_policy_klines({})
        fallback = sources.get_policy_series()
        self.assertEqual(fallback["source"], "synthetic")
        self.assertIn("非真实市场数据", fallback["note"])
        self.assertIn(fallback["event_date"], fallback["dates"])

    def test_policy_shock_scalar_follows_stance(self):
        dove = sources._policy_shock_scalar({"stance": "偏鸽"}, {"score": 1.5})
        hawk = sources._policy_shock_scalar({"stance": "偏鹰"}, {"score": -1.5})
        self.assertGreater(dove, 0)
        self.assertLess(hawk, 0)
        self.assertLessEqual(abs(dove), 1.0)
        self.assertLessEqual(abs(hawk), 1.0)


class PolicyDeepWiringTest(unittest.TestCase):
    """深度层装配：analyze_policy(deep=True) / analyze_brief(deep_policy) / 推送卡片位置。"""

    def setUp(self):
        # collect_market_for_push() 会把抓到的日 K 缓存给政策模型层复用；
        # MarketFreshnessTest 会替换 _fetch_ashare_klines 且不还原，这里显式清空缓存，
        # 保证「无实时行情 → 合成演示序列」的断言不受用例执行顺序影响。
        sources.set_policy_klines({})

    def _kanpan(self):
        return dict(
            review=sources.analyze_ashare(market=sources._ASHARE_SNAPSHOT),
            hk_review=sources.analyze_hk(market=sources._HK_SNAPSHOT),
            us_review=sources.analyze_us(market=sources._US_SNAPSHOT),
        )

    def test_analyze_policy_deep_keys(self):
        brief = {"华尔街见闻 快讯": [{"title": "美联储鹰派转向，暗示继续加息缩表", "url": ""}],
                 "国务院 政策解读": [{"title": "有关负责人解读：政策支持实体经济发展", "url": ""}]}
        policy = sources.analyze_policy(brief)          # deep 默认开启
        for key in ("kb", "modifiers", "sentiment", "graph", "reasoning"):
            self.assertIn(key, policy)
        self.assertEqual(len(policy["reasoning"]["steps"]), 4)
        # 「AI 政策研报」整栏下线：思维导图 / 结构化研报 / LSTM·Prophet 不再随接口返回。
        for key in ("mindmap", "research", "models"):
            self.assertNotIn(key, policy)

    def test_analyze_policy_deep_models_are_opt_in_for_offline_reuse(self):
        brief = {"华尔街见闻 快讯": [{"title": "美联储鹰派转向，暗示继续加息缩表", "url": ""}]}
        policy = sources.analyze_policy(brief, series=sources.synthetic_policy_series())
        deep = sources.analyze_policy_deep(policy, brief, series=sources.synthetic_policy_series(),
                                           include_models=True)
        self.assertIn("mindmap", deep)
        self.assertIn("research", deep)
        self.assertIn("lstm", deep["models"])
        self.assertIn("prophet", deep["models"])
        self.assertLessEqual(len(policy["headline"]), 200)   # 总结句口径不受深度层影响

    def test_analyze_brief_stays_shallow_by_default(self):
        brief = {"金十数据": [{"title": "美联储加息", "url": ""}]}
        self.assertNotIn("kb", sources.analyze_brief(brief)["policy"])
        self.assertIn("kb", sources.analyze_brief(brief, deep_policy=True)["policy"])

    def test_build_html_places_policy_right_after_daily_summary(self):
        brief = {name: sources._demo_items(name) for name in sources.SOURCES}
        out = sources.build_html(brief, **self._kanpan())

        def at(label: str) -> int:
            return out.index(f'<span class="tag">{label}</span>')

        positions = [at(label) for label in ("AI 每日总结", "AI 看盘", "AI 政策分析", "AI 政策深度",
                                             "AI 板块机会")]
        self.assertEqual(positions, sorted(positions))

    def test_build_html_renders_deep_layer_blocks(self):
        brief = {name: sources._demo_items(name) for name in sources.SOURCES}
        out = sources.build_html(brief, **self._kanpan())
        for token in ("政策法规知识库检索", "政策术语口径（修饰词解读）", "政策舆情情感打分",
                      "政策传导图谱", "分析师推理链"):
            self.assertIn(token, out)
        # 「AI 政策研报」整栏下线：思维导图 / LSTM·Prophet / 结构化研报都不再出现。
        for gone in ("政策影响思维导图", "LSTM · 中长期走势节奏", "Prophet 式分解",
                     "政策影响研报（结构化结论）", "长远冲击"):
            self.assertNotIn(gone, out)
        for hidden in ("关键表述：", "背景知识：", "历史市场含义：", "LLM 对比分析"):
            self.assertNotIn(hidden, out)
        term_start = out.index("政策术语口径（修饰词解读）")
        term_end = out.index("政策舆情情感打分", term_start)
        term_block = out[term_start:term_end]
        self.assertEqual(term_block.count("加权强度"), 1)
        self.assertNotIn("市场含义", term_block)
        self.assertNotIn("法律含义", term_block)
        # 宏观背景 → 行业限制 → 资金流向 → 受益板块 四步齐全且顺序正确
        steps = [out.index(f'<span class="tag">{label}</span>')
                 for label in ("宏观背景", "行业限制", "资金流向", "受益板块")]
        self.assertEqual(steps, sorted(steps))

    def test_build_html_omits_retired_research_models(self):
        # 2026-10-28 起「AI 政策研报」整栏下线：推送里不再有时序模型与研报正文，也不展示序列来源。
        brief = {"金十数据": [{"title": "央行降准降息，流动性宽松利好成长板块", "url": ""}]}
        out = sources.build_html(brief, **self._kanpan())
        for gone in ("AI 政策研报", "LSTM", "Prophet", "思维导图", "合成演示序列"):
            self.assertNotIn(gone, out)

    def test_deep_layer_escapes_html(self):
        brief = {"金十数据": [{"title": "美联储 <script>alert(1)</script> 加息，监管从严", "url": ""}]}
        out = sources.build_html(brief, **self._kanpan())
        self.assertIn("&lt;script&gt;", out)
        self.assertNotIn("<script>alert", out)

    def test_deep_cards_degrade_when_capacity_is_tight(self):
        brief = {name: [{"title": f"{name} 的长标题快讯测试内容" * 3, "url": ""} for _ in range(20)]
                 for name in sources.SOURCES}
        tight = sources.build_html(brief, max_length=16000, **self._kanpan())
        self.assertLessEqual(len(tight), 16000)
        self.assertNotIn("AI 政策研报", tight)            # 研报栏目已下线，主分析卡片保留
        self.assertIn("AI 政策分析", tight)
        # 收敛档位先砍热度前四，官方口径（会议 / 官媒）必须留着。
        self.assertIn("官方口径", tight)
        self.assertIn("官媒权威发布 · 央视新华社", tight)


class PolicyMarketImpactTest(unittest.TestCase):
    """「AI 政策深度」主问题：近 30 日已核验的全球政策发布对 A股 / 港股 / 美股的影响。"""

    AS_OF = date(2026, 9, 23)

    def impact(self, brief=None, **kwargs):
        kwargs.setdefault("as_of", self.AS_OF)
        return sources.policy_impact.analyze_policy_market_impact(brief, **kwargs)

    def test_window_is_thirty_inclusive_days(self):
        start, end = sources.policy_impact.policy_window_bounds(self.AS_OF, 30)
        self.assertEqual(end, self.AS_OF)
        self.assertEqual(start, date(2026, 8, 25))
        self.assertEqual((end - start).days + 1, 30)

    def test_default_window_keeps_verified_releases_and_drops_older_announcement(self):
        out = self.impact()
        ids = [item["id"] for item in out["releases"]]
        self.assertIn("FED-HIKE-20260916", ids)
        self.assertIn("PBC-HOUSING-20260828", ids)
        self.assertIn("ECB-HIKE-20260910", ids)
        self.assertIn("BOJ-HIKE-20260918", ids)
        self.assertIn("PBC-LPR-20260920", ids)
        # 8 月 19 日的回购发文在窗口外；9 月 9 日只记生效，不重复计为新发文。
        self.assertNotIn("UST-BUYBACK-20260819", ids)
        self.assertIn("UST-BUYBACK-20260909", ids)
        self.assertEqual(out["counts"]["发布"], 8)
        self.assertEqual(out["counts"]["信号"], 1)
        self.assertEqual(out["counts"]["生效"], 1)
        # 台账已补到 2026-10：9-23 窗口外的 6 条是 08-19 的回购发文 + 10 月新增的 5 条。
        self.assertEqual(out["counts"]["outside"], 6)
        self.assertEqual(out["latest_release"], "2026-09-20")
        self.assertIn("未核实日期的快讯不当成政策发布", out["gap_note"])

    def test_earlier_as_of_includes_august_announcement(self):
        out = self.impact(as_of=date(2026, 8, 24))
        ids = [item["id"] for item in out["releases"]]
        self.assertIn("UST-BUYBACK-20260819", ids)
        self.assertNotIn("FED-HIKE-20260916", ids)
        self.assertEqual(out["start"], "2026-07-26")

    def test_empty_window_does_not_invent_market_impact(self):
        out = self.impact(as_of=date(2024, 1, 15))
        self.assertEqual(out["releases"], [])
        self.assertIn("没有已核验的全球政策发布", out["headline"])
        self.assertIn("不外推", out["headline"])
        self.assertTrue(all(market["bias"] == "—" for market in out["markets"]))

    def test_fed_hike_is_observed_us_pressure_while_a_share_stays_split(self):
        out = self.impact()
        by_name = {market["name"]: market for market in out["markets"]}
        self.assertEqual(by_name["美股"]["bias"], "偏空")
        self.assertTrue(by_name["美股"]["observed"])
        self.assertLessEqual(by_name["美股"]["score"], -1.2)
        self.assertIn("长久期成长", by_name["美股"]["pressure"])
        self.assertIn("银行", by_name["美股"]["support"])
        # 国内地产组合拳与海外加息对冲，指数不编成单边。
        self.assertEqual(by_name["A股"]["bias"], "中性")
        self.assertFalse(by_name["A股"]["observed"])
        self.assertIn("地产链", by_name["A股"]["support"])
        self.assertIn("长久期成长", by_name["A股"]["pressure"])
        self.assertEqual(by_name["港股"]["bias"], "中性")
        self.assertIn("内房股", by_name["港股"]["support"])
        self.assertIn("恒生科技", by_name["港股"]["pressure"])
        fed = next(item for item in out["releases"] if item["id"] == "FED-HIKE-20260916")
        self.assertIn("已观测", fed["stock_line"])
        self.assertIn("约 600 点", fed["summary"])
        self.assertEqual(out["pressure_events"][0]["id"], "FED-HIKE-20260916")

    def test_live_titles_do_not_change_score_and_are_escaped(self):
        plain = self.impact()
        brief = {"金十数据": [{"title": "Jackson Hole <script>alert(1)</script> 讲话", "url": ""}]}
        hit = self.impact(brief)
        self.assertEqual(plain["markets"][0]["score"], hit["markets"][0]["score"])
        jackson = next(item for item in hit["releases"] if item["id"] == "FED-JH-20260828")
        self.assertTrue(jackson["mentions"])
        html = sources.policy_impact.render_policy_impact_rows(hit, sources._esc, 2)
        self.assertIn("&lt;script&gt;", html)
        self.assertNotIn("<script>alert", html)
        self.assertIn("近30日全球政策", html)

    def test_bias_thresholds_are_fixed(self):
        label = sources.policy_impact._bias_label
        self.assertEqual(label(1.2), "偏多")
        self.assertEqual(label(0.45), "中性偏多")
        self.assertEqual(label(0), "中性")
        self.assertEqual(label(-0.45), "中性")
        self.assertEqual(label(-0.46), "中性偏空")
        self.assertEqual(label(-1.2), "偏空")

    def test_analyze_policy_exposes_market_impact_without_deep_models(self):
        shallow = sources.analyze_policy({}, deep=False)
        self.assertIn("market_impact", shallow)
        self.assertNotIn("kb", shallow)
        self.assertIn("releases", shallow["market_impact"])

    def test_build_html_leads_policy_deep_with_thirty_day_impact(self):
        out = sources.build_html({"金十数据": [{"title": "今天天气不错", "url": ""}]})
        deep = out[out.index("AI 政策深度"):out.index("AI 板块机会")]
        self.assertIn("近30日全球政策 → 股市影响", deep)
        self.assertLess(deep.index("近30日全球政策"), deep.index("政策法规知识库检索"))
        for token in ("A股", "港股", "美股", "窗口内政策发布", "板块传导"):
            self.assertIn(token, deep)
        # 对照层仍在，避免深度卡片退回成只有当日词频。
        self.assertIn("政策法规知识库检索", deep)


class PolicyCarryLayerTest(unittest.TestCase):
    """「AI 政策深度」内容逻辑：窗口内新发文 + 仍在生效的存量 + 已到期说明，三层各算各的。"""

    def impact(self, as_of):
        return sources.policy_impact.analyze_policy_market_impact(as_of=as_of)

    def test_horizon_days_are_explicit(self):
        pi = sources.policy_impact
        release = next(item for item in pi._POLICY_RELEASES if item["id"] == "PBC-HOUSING-20260828")
        self.assertEqual(pi.horizon_days(release), 180)       # 1-6 个月
        self.assertEqual(pi.active_until(release).isoformat(), "2027-02-24")
        self.assertEqual(pi.horizon_days({"horizon": "没写"}), 30)   # 缺失按最短假设处理

    def test_empty_window_falls_back_to_carry_layer(self):
        # 2026-12-20：窗口 11-21 至 12-20 之内没有已核验发文，但台账里多项影响期未走完。
        out = self.impact(date(2026, 12, 20))
        self.assertEqual(out["counts"]["in_window"], 0)
        self.assertEqual(out["counts"]["carry"], 7)
        self.assertTrue(out["carry_releases"])
        self.assertIn("没有新核验的全球政策发布", out["headline"])
        self.assertIn("存量政策仍在生效", out["headline"])
        self.assertTrue(any(market["score"] for market in out["markets"]))
        for market in out["markets"]:
            self.assertNotEqual(market["bias"], "—")
            self.assertEqual(market["state"], "carry")
            self.assertEqual(market["score_window"], 0)
            if market["score"]:
                self.assertIn("存量", market["reading"])
                self.assertNotIn("机制推演，不外推", market["reading"])

    def test_expired_policies_are_listed_but_not_scored(self):
        out = self.impact(date(2026, 10, 28))
        lapsed_ids = {item["id"] for item in out["lapsed_releases"]}
        self.assertIn("FED-JH-20260828", lapsed_ids)          # 2-6 周，10 月上旬到期
        self.assertIn("PBC-LPR-20260920", lapsed_ids)         # 1-4 周，10 月中旬到期
        carry_ids = {item["id"] for item in out["carry_releases"]}
        self.assertFalse(lapsed_ids & carry_ids)
        # 已到期的讲话不再给美股加分：美股只由仍在生效的加息路径决定。
        us = next(market for market in out["markets"] if market["name"] == "美股")
        self.assertLess(us["score"], 0)
        self.assertFalse(any(item["score"] == 0 and item["id"] in lapsed_ids
                             for item in out["carry_releases"]))

    def test_carry_is_half_weight_and_separately_labelled(self):
        window = self.impact(date(2026, 9, 23))     # 全在新发文里
        carry = self.impact(date(2026, 12, 20))     # 全在存量里（窗口内无新发文）
        self.assertTrue(all(market["score_carry"] == 0 for market in window["markets"]))
        self.assertTrue(all(market["score_window"] == 0 for market in carry["markets"]))
        # 存量按半权：同样的美联储加息，存量给出的美股压制分明显小于窗口内的全额。
        us_window = next(market for market in window["markets"] if market["name"] == "美股")
        us_carry = next(market for market in carry["markets"] if market["name"] == "美股")
        self.assertLess(abs(us_carry["score"]), abs(us_window["score"]))

    def test_themes_merge_same_topic(self):
        legacy = self.impact(date(2026, 12, 20))     # 只剩存量层：存量条数应被合并成一条主线
        by_theme = {}
        for row in legacy["themes"]:
            by_theme.setdefault(row["theme"], []).append(row)
        self.assertIn("国内地产金融", by_theme)
        self.assertGreaterEqual(by_theme["国内地产金融"][0]["carry"], 3)
        self.assertEqual(by_theme["国内地产金融"][0]["direction"], "支撑")
        # 主题按（主题, 市场）分组：同一条主线在 A 股 / 港股 / 美股各有一条，方向可以不同。
        out = self.impact(date(2026, 10, 28))
        fed = [row for row in out["themes"] if row["theme"] == "海外货币收紧"]
        self.assertEqual({row["market"] for row in fed}, {"A股", "港股", "美股"})
        self.assertTrue(all(row["direction"] == "压制" for row in fed))

    def test_market_drivers_name_the_theme_that_moves_the_score(self):
        out = self.impact(date(2026, 10, 28))
        us = next(item for item in out["markets"] if item["name"] == "美股")
        self.assertEqual([row["theme"] for row in us["drivers"]["pressure"]], ["海外货币收紧"])
        # 拉低的是存量加息路径，托底的是 10 月暂停加息：两条主题不能混成一个名字。
        self.assertIn("拉低 海外货币收紧", us["driver_line"])
        self.assertEqual([row["theme"] for row in us["drivers"]["support"]], ["海外利率转向观望"])
        a = next(item for item in out["markets"] if item["name"] == "A股")
        themes = {row["theme"] for row in a["drivers"]["support"] + a["drivers"]["pressure"]}
        self.assertIn("国内地产金融", themes)
        self.assertIn("海外货币收紧", themes)
        # 托底 / 拉低只列该市场得分绝对值 ≥ 0.2 的主线、每边最多两条，
        # 所以它是「谁在推」的摘要而不是全量加总；方向必须与得分符号一致。
        for row in a["drivers"]["support"]:
            self.assertGreater(row["score"], 0)
        for row in a["drivers"]["pressure"]:
            self.assertLess(row["score"], 0)
        # 全量对账在 test_theme_scores_add_up_to_market_scores 里做（主线合成分相加 = 三市指数分）。

    def test_gap_note_accounts_for_every_outside_release(self):
        out = self.impact(date(2026, 12, 20))
        note = out["gap_note"]
        # 窗口外的条目要分两类交代：发文早于窗口的（存量 / 到期 / 已结束）与晚于窗口的。
        before = [r for r in sources.policy_impact._POLICY_RELEASES
                  if r["date"] < out["start"]]
        self.assertIn(f"窗口前共 {len(before)} 条", note)
        later = [r for r in sources.policy_impact._POLICY_RELEASES if r["date"] > out["end"]]
        self.assertIn("晚于本窗口" if later else "距今", note)
        self.assertIn(f"{out['counts']['carry']} 项影响期未走完", note)
        self.assertIn(f"{out['counts']['lapsed']} 项在窗口内到期", note)
        # 窗口外条目必须被完整交代：存量 + 到期 + 早已结束 = outside
        self.assertIn("均不计为新发文", note)
        self.assertNotIn("-979", self.impact(date(2024, 1, 15))["gap_note"])

    def test_lookback_before_ledger_says_releases_are_later(self):
        out = self.impact(date(2024, 1, 15))
        self.assertIn("晚于本窗口", out["gap_note"])
        self.assertIn("不计入本次窗口", out["gap_note"])

    def test_page_section_renders_three_market_logic(self):
        out = self.impact(date(2026, 10, 28))
        html = sources.policy_impact.page_section_html(out)
        self.assertEqual(html.count('id="policyDeepSection"'), 1)
        for token in ("三市逻辑", "托底 国内金融制度", "拉低 海外货币收紧",
                      "窗口内政策发布", "存量政策仍在生效", "板块传导", "官方入口"):
            self.assertIn(token, html)
        # 空窗口不自相矛盾：没有新发文时不能再写「机制推演，不外推点位」。
        empty = sources.policy_impact.page_section_html(
            sources.policy_impact.analyze_policy_market_impact(as_of=date(2027, 6, 1), use_cache=False))
        self.assertNotIn("机制推演，不外推点位", empty)

    def test_theme_scores_add_up_to_market_scores(self):
        # 各主线合成分相加，必须等于三市指数分相加（否则卡片里两处数字互相打架）。
        for as_of in (date(2026, 12, 20), date(2026, 10, 28), date(2026, 9, 23), date(2026, 8, 24)):
            out = self.impact(as_of)
            themes = round(sum(item["net"] for item in out["themes"]), 3)
            markets = round(sum(market["score"] for market in out["markets"]), 3)
            self.assertAlmostEqual(themes, markets, places=2, msg=str(as_of))

    def test_default_window_uses_beijing_date(self):
        # GitHub Actions 跑在 UTC：0–8 点（北京时间）不能把窗口停在昨天。
        from datetime import datetime as _dt, timezone as _tz, timedelta as _td
        pi = sources.policy_impact
        self.assertEqual(pi._as_of(None), (_dt.now(_tz.utc) + _td(hours=8)).date())

    def test_no_ledger_side_effects(self):
        first = self.impact(date(2026, 12, 20))
        second = self.impact(date(2026, 12, 20))
        self.assertEqual(first["markets"], second["markets"])
        self.assertEqual(first["carry_releases"], second["carry_releases"])

    def test_card_shows_three_layers(self):
        out = self.impact(date(2026, 12, 20))
        self.assertTrue(out["carry_releases"])
        html = sources.policy_impact.render_policy_impact_rows(out, sources._esc, 2)
        for token in ("主线归并", "窗口内政策发布", "存量政策仍在生效",
                      "窗口内已到期", "板块传导", "新发文 +0.00"):
            self.assertIn(token, html)
        self.assertNotIn("机制推演，不外推点位", html)   # 空窗口不再自相矛盾

    def test_page_section_uses_same_impact(self):
        out = self.impact(date(2026, 12, 20))
        self.assertTrue(out["carry_releases"])
        html = sources.policy_impact.page_section_html(out)
        for token in ('id="policyDeepHeadline"', 'id="policyDeepBoard"', 'id="policyDeepList"',
                      "存量政策仍在生效", "主线归并"):
            self.assertIn(token, html)
        self.assertEqual(html.count("<section"), 1)
        self.assertEqual(html.count("</section>"), 1)


class PolicyOfficialSourceTest(unittest.TestCase):
    """「窗口内政策发布」的源头与核实：官方入口登记、官方 / 媒体来源区分、抓取与缓存。"""

    FED_HTML = """
    <html><body><div class="row">
      <a href="https://www.federalreserve.gov/newsevents/pressreleases/monetary20261020a.htm">
        Federal Reserve issues FOMC statement</a>
      <time>October 20, 2026</time>
    </div><div class="row">
      <a href="https://www.federalreserve.gov/newsevents/pressreleases/bcreg20261018a.htm">
        Agencies announce regulation on capital requirements</a>
      <span>2026-10-18</span>
    </div><div class="row">
      <a href="https://evil.example.com/policy/20261019">A fake policy announcement</a>
      <span>2026-10-19</span>
    </div><div class="row">
      <a href="https://www.federalreserve.gov/speeches/nodate.htm">Speech without a date</a>
    </div><div class="row">
      <a href="https://www.federalreserve.gov/aboutthefed/default.htm">About the Fed</a>
      <span>2026-10-17</span>
    </div></body></html>"""

    RSS_XML = """<?xml version="1.0"?><rss><channel>
      <item><title>ECB raises deposit facility rate by 25bp</title>
        <link>https://www.ecb.europa.eu/press/pr/date/2026/html/ecb.mp261016.en.html</link>
        <pubDate>Fri, 16 Oct 2026 13:45:00 +0200</pubDate></item>
      <item><title>Old decision</title>
        <link>https://www.ecb.europa.eu/press/pr/date/2025/html/ecb.mp250101.en.html</link>
        <pubDate>Wed, 01 Jan 2025 10:00:00 +0100</pubDate></item>
    </channel></rss>"""

    def test_registry_covers_every_ledger_issuer(self):
        pi = sources.policy_impact
        self.assertGreaterEqual(len(pi.OFFICIAL_SOURCES), 8)
        domains = [item["domain"] for item in pi.OFFICIAL_SOURCES]
        self.assertEqual(len(domains), len(set(domains)))
        for release in pi._POLICY_RELEASES:
            source = pi.official_source_for(release["issuer"])
            self.assertIsNotNone(source, release["issuer"])
            self.assertTrue(source["entry"].startswith("http"))

    def test_specific_issuer_wins_over_generic(self):
        pi = sources.policy_impact
        self.assertEqual(pi.official_source_for("美国财政部")["key"], "ust")
        self.assertEqual(pi.official_source_for("财政部 / 国家发展改革委")["key"], "mof")
        self.assertEqual(pi.official_source_for("中国人民银行 / 金融监管总局")["key"], "pbc")
        self.assertEqual(pi.official_source_for("未知机构"), None)

    def test_curated_entries_are_media_not_official(self):
        # 台账引用要么是官方原文、要么是媒体转述，两者必须如实标注，不能混写。
        # 2026-10 起央视 / 新华社的报道算官方原文（官媒就是政策播发渠道），其余仍是媒体转述。
        rows = sources.policy_impact.verification_report()
        self.assertTrue(rows)
        kinds = {row["source_kind"] for row in rows}
        self.assertEqual(kinds, {"官方原文", "媒体转述"})
        for row in rows:
            self.assertTrue(row["checked"])
            self.assertEqual(row["source_kind"],
                             sources.policy_impact.source_kind(row["source"]), row["source"])

    def test_source_kind_detects_official_domains(self):
        pi = sources.policy_impact
        self.assertEqual(pi.source_kind("https://www.federalreserve.gov/x"), "官方原文")
        self.assertEqual(pi.source_kind("https://home.treasury.gov/news"), "官方原文")
        self.assertEqual(pi.source_kind("http://www.pbc.gov.cn/a"), "官方原文")
        self.assertEqual(pi.source_kind("https://news.qq.com/rain/a/1"), "媒体转述")
        self.assertEqual(pi.source_kind("https://federalreserve.gov.evil.com/x"), "媒体转述")

    def test_parse_date_formats(self):
        parse = sources.policy_impact.parse_date
        self.assertEqual(parse("2026-10-20"), "2026-10-20")
        self.assertEqual(parse("2026年10月20日"), "2026-10-20")
        self.assertEqual(parse("2026/1/5"), "2026-01-05")
        self.assertEqual(parse("October 20, 2026"), "2026-10-20")
        self.assertEqual(parse("Fri, 16 Oct 2026 13:45:00 +0200"), "2026-10-16")
        self.assertEqual(parse("没有日期"), "")

    def test_parse_links_keeps_only_official_policy_links(self):
        pi = sources.policy_impact
        fed = pi._BY_KEY["fed"]
        items = pi.parse_links(self.FED_HTML, fed)
        urls = [item["url"] for item in items]
        self.assertIn("https://www.federalreserve.gov/newsevents/pressreleases/monetary20261020a.htm", urls)
        self.assertTrue(all("evil.example.com" not in url for url in urls))     # 非官方域名丢弃
        self.assertTrue(all("aboutthefed" not in url for url in urls))          # 不像政策文件丢弃
        self.assertTrue(all(item["date"] for item in items))                    # 没日期丢弃
        first = next(item for item in items if "monetary" in item["url"])
        self.assertEqual(first["date"], "2026-10-20")

    def test_parse_links_accepts_press_path_without_keywords(self):
        pi = sources.policy_impact
        html = ('<div><a href="https://home.treasury.gov/news/press-releases/sb0234">'
                'Treasury Announces Marketable Borrowing Estimates</a><span>2026-10-22</span></div>'
                '<div><a href="https://home.treasury.gov/about/general-information">'
                'Role of the Treasury</a><span>2026-10-21</span></div>')
        items = pi.parse_links(html, pi._BY_KEY["ust"])
        self.assertEqual([item["date"] for item in items], ["2026-10-22"])

    def test_parse_links_reads_date_placed_before_title(self):
        # 美联储 / 欧洲央行 / 美国财政部都是日期在左、标题在右。
        pi = sources.policy_impact
        fed = ('<div class="row"><div class="col date">October 28, 2026</div>'
               '<div class="col"><a href="https://www.federalreserve.gov/newsevents/pressreleases/'
               'monetary20261028a.htm">Federal Reserve issues FOMC statement</a></div></div>'
               '<div class="row"><div class="col date">October 24, 2026</div>'
               '<div class="col"><a href="https://www.federalreserve.gov/newsevents/pressreleases/'
               'bcreg20261024a.htm">Agencies issue final rule on capital</a></div></div>')
        self.assertEqual([item["date"] for item in pi.parse_links(fed, pi._BY_KEY["fed"])],
                         ["2026-10-28", "2026-10-24"])
        ecb = ('<dl><dt>16 October 2026</dt><dd><a href="https://www.ecb.europa.eu/press/pr/date/'
               '2026/html/ecb.mp261016.en.html">Monetary policy decisions</a></dd></dl>')
        self.assertEqual([item["date"] for item in pi.parse_links(ecb, pi._BY_KEY["ecb"])], ["2026-10-16"])
        ust = ('<div class="row"><div class="date">October 22, 2026</div><div class="title">'
               '<a href="https://home.treasury.gov/news/press-releases/sb0234">'
               'Treasury Announces Marketable Borrowing Estimates</a></div></div>')
        self.assertEqual([item["date"] for item in pi.parse_links(ust, pi._BY_KEY["ust"])], ["2026-10-22"])

    def test_previous_item_date_does_not_leak(self):
        # 上一条的日期不能被安到下一条没有日期的条目上（宁可丢掉这条，也不标错日期）。
        pi = sources.policy_impact
        html = ('<div><a href="https://www.federalreserve.gov/newsevents/pressreleases/x20261001a.htm">'
                'Speech one on policy</a><span>2026-10-01</span></div>'
                '<div><a href="https://www.federalreserve.gov/newsevents/pressreleases/y20261002a.htm">'
                'Statement without its own date</a></div>')
        self.assertEqual([item["title"] for item in pi.parse_links(html, pi._BY_KEY["fed"])],
                         ["Speech one on policy"])

    def test_parse_rss(self):
        pi = sources.policy_impact
        items = pi.parse_rss(self.RSS_XML, pi._BY_KEY["ecb"])
        self.assertEqual(len(items), 2)
        self.assertEqual(items[0]["date"], "2026-10-16")

    def test_classify_policy(self):
        pi = sources.policy_impact
        self.assertEqual(pi.classify_policy("FOMC statement on target range")["dimension"], "货币政策 · 美联储")
        self.assertEqual(pi.classify_policy("关于调整 LPR 报价的公告")["dimension"], "央行 · 流动性")
        self.assertEqual(pi.classify_policy("关于优化房地产信贷政策的通知")["dimension"], "地产与地方政策")
        self.assertIn("dimension", pi.classify_policy("一份没有关键词的文件"))

    def test_fetch_official_records_each_source_status(self):
        pi = sources.policy_impact
        old = pi.GET_TEXT

        def fake(url):
            if "federalreserve" in url:
                return self.FED_HTML
            if "ecb" in url:
                return self.RSS_XML
            raise OSError("blocked")

        pi.GET_TEXT = fake
        try:
            payload = pi.fetch_official(as_of=date(2026, 10, 28))
        finally:
            pi.GET_TEXT = old
        by_key = {row["key"]: row for row in payload["sources"]}
        self.assertEqual(by_key["fed"]["status"], "ok")
        self.assertEqual(by_key["ecb"]["status"], "ok")
        self.assertEqual(by_key["boj"]["status"], "error")          # 单源失败不影响其它
        self.assertEqual(by_key["pbc"]["status"], "manual")        # 只登记入口
        self.assertIn("oserror", by_key["boj"]["note"].lower())
        # 窗口 45 天：2026-10-20 / 10-18 在内，2025-01-01 的 ECB 旧决议被丢掉
        dates = sorted(item["date"] for item in payload["items"])
        self.assertEqual(dates, ["2026-10-16", "2026-10-18", "2026-10-20"])
        self.assertTrue(all(pi.is_official_url(item["url"]) for item in payload["items"]))

    def test_auto_releases_do_not_move_scores(self):
        pi = sources.policy_impact
        payload = {"fetched_at": "2026-10-28 09:00", "ok": 1, "error": 0, "manual": 1, "empty": 0,
                   "window": "2026-09-14 至 2026-10-28",
                   "sources": [{"key": "fed", "issuer": "美联储 FOMC", "domain": "www.federalreserve.gov",
                                "entry": "https://www.federalreserve.gov/newsevents/pressreleases.htm",
                                "status": "ok", "note": "窗口内 1 条"}],
                   "items": [{"title": "Federal Reserve issues FOMC statement", "date": "2026-10-20",
                              "source": "fed",
                              "url": "https://www.federalreserve.gov/newsevents/pressreleases/monetary20261020a.htm"}]}
        plain = pi.analyze_policy_market_impact(as_of=date(2026, 10, 28), use_cache=False)
        withauto = pi.analyze_policy_market_impact(as_of=date(2026, 10, 28), official=payload)
        self.assertEqual([m["score"] for m in plain["markets"]], [m["score"] for m in withauto["markets"]])
        self.assertEqual(plain["counts"]["in_window"], withauto["counts"]["in_window"])
        self.assertEqual(withauto["counts"]["auto"], 1)
        self.assertEqual(len(withauto["auto_releases"]), 1)
        self.assertEqual(withauto["auto_releases"][0]["source_kind"] if "source_kind" in withauto["auto_releases"][0] else "官方原文", "官方原文")

    def test_dedupe_against_curated_ledger(self):
        pi = sources.policy_impact
        curated = [{"date": "2026-09-16", "dimension": "货币政策 · 美联储", "title": "美联储加息 25bp", "source": "https://a"}]
        auto = [{"date": "2026-09-16", "dimension": "货币政策 · 美联储", "title": "FOMC statement", "source": "https://b"},
                {"date": "2026-09-18", "dimension": "货币政策 · 美联储", "title": "BOJ decision", "source": "https://c"}]
        kept = pi.dedupe_auto(auto, curated)
        self.assertEqual([row["source"] for row in kept], ["https://c"])

    def test_cache_roundtrip_and_staleness(self):
        pi = sources.policy_impact
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "cache.json")
            now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M")
            payload = {"fetched_at": now, "items": [{"title": "x"}], "sources": []}
            pi.write_official_cache(payload, path=path)
            loaded = pi.load_official_cache(path=path, max_age_hours=36)
            self.assertEqual(loaded["items"], [{"title": "x"}])
            self.assertLess(loaded["cache_age_hours"], 1)
            # 过期缓存不能用：宁可显示「未抓取」，也不拿一周前的条目冒充今天抓到的。
            pi.write_official_cache({"fetched_at": "2020-01-01 00:00", "items": [{"title": "old"}]}, path=path)
            self.assertIsNone(pi.load_official_cache(path=path, max_age_hours=36))
            self.assertIsNone(pi.load_official_cache(path=os.path.join(tmp, "missing.json")))

    def test_payload_exposes_verification_block(self):
        pi = sources.policy_impact
        out = pi.analyze_policy_market_impact(as_of=date(2026, 10, 28), use_cache=False)
        official = out["official"]
        self.assertFalse(official["available"])
        self.assertEqual(official["registered"], len(pi.OFFICIAL_SOURCES))
        self.assertIn("官方源", official["status_line"])
        self.assertTrue(official["entries"])                  # 台账逐条挂官方入口
        for row in official["entries"]:
            self.assertTrue(row["entry"].startswith("http"))
            self.assertIn(row["source_kind"], ("官方原文", "媒体转述"))

    def test_display_line_has_numbers_and_failed_sources(self):
        pi = sources.policy_impact
        payload = {"fetched_at": "2026-10-28 01:10", "ok": 1, "empty": 1, "error": 2, "manual": 7,
                   "cache_age_hours": 3.0, "items": [],
                   "sources": [{"key": "fed", "issuer": "美联储 FOMC", "status": "ok"},
                               {"key": "ecb", "issuer": "欧洲央行", "status": "empty"},
                               {"key": "boj", "issuer": "日本央行", "status": "error"},
                               {"key": "ust", "issuer": "美国财政部", "status": "error"}]}
        impact = pi.analyze_policy_market_impact(as_of=date(2026, 10, 28), official=payload)
        official = impact["official"]
        text = official["display"]
        self.assertIn("抓通 1", text)
        self.assertIn("失败 2", text)
        self.assertIn("仅入口 7", text)
        self.assertIn("2026-10-28 01:10 UTC", text)
        self.assertEqual(official["failed"], ["日本央行", "美国财政部"])
        self.assertNotIn("请", text)                       # 不写操作提示
        # 过期缓存要自己说出来，不能拿旧数据当今天的
        stale = dict(payload, cache_age_hours=100.0)
        self.assertIn("缓存已过期 100 小时",
                      pi.analyze_policy_market_impact(as_of=date(2026, 10, 28), official=stale)["official"]["display"])

    def test_render_index_section_replaces_only_policy_block(self):
        pi = sources.policy_impact
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "index.html")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write('<html><body><section id="other"><p>keep</p></section>'
                         '<section class="x" id="policyDeepSection"><p>old</p></section>'
                         '<section id="tail"><p>tail</p></section></body></html>')
            pi.render_index_section(path, as_of=date(2026, 10, 28), official=None)
            html = open(path, encoding="utf-8").read()
        self.assertEqual(html.count('id="policyDeepSection"'), 1)
        self.assertNotIn("<p>old</p>", html)
        self.assertIn("<p>keep</p>", html)
        self.assertIn("<p>tail</p>", html)
        self.assertIn("窗口内政策发布", html)

    def test_official_daily_candidates_are_labelled_and_capped(self):
        pi = sources.policy_impact
        brief = {"国务院政策发布": [{"title": "国务院办公厅关于印发促进民间投资若干措施的通知", "url": ""}],
                 "华尔街见闻": [{"title": "美联储官员称通胀仍然偏高", "url": ""}]}
        rows = pi.official_daily_candidates(brief, as_of="2026-10-28", limit=3)
        self.assertEqual(len(rows), 1)                       # 只收官方源
        self.assertEqual(rows[0]["status"], "待核验发文")
        self.assertEqual(rows[0]["source"], "国务院政策发布")


class BuildHtmlTest(_HeatmapOn, _NewsCardOn, unittest.TestCase):

    def _kanpan(self):
        """注入三市场快照，避免 HTML 测试打行情接口，并让看盘内容可断言。"""
        return dict(
            review=sources.analyze_ashare(market=sources._ASHARE_SNAPSHOT),
            hk_review=sources.analyze_hk(market=sources._HK_SNAPSHOT),
            us_review=sources.analyze_us(market=sources._US_SNAPSHOT),
        )

    def test_build_html_omits_monitoring_list_and_meta_text(self):
        brief = {name: sources._demo_items(name)[:2] for name in sources.SOURCES}
        out = sources.build_html(brief, **self._kanpan())
        # 04「监测平台列表与雷达矩阵」不再作为原始来源卡片输出。
        self.assertNotIn("覆盖 18 个数据源", out)
        self.assertNotIn("金十数据 第", out)
        # 说明书 / 免责声明 / 口径行按需求整段隐藏，落款保留。
        self.assertNotIn("不构成投资建议", out)
        self.assertNotIn("采集口径", out)
        self.assertIn("作者：八爪 AI", out)

    def test_build_html_renders_four_viewpoints(self):
        brief = {name: sources._demo_items(name)[:2] for name in sources.SOURCES}
        out = sources.build_html(brief, **self._kanpan())
        for label in ("市场情绪", "多空博弈概率", "利好 / 利差板块", "资金流向分析"):
            self.assertIn(label, out)

    def test_build_html_empty_brief_renders_points_fallback(self):
        out = sources.build_html({}, **self._kanpan())
        self.assertIn("暂无可统计的多空信号", out)
        self.assertIn("资金流向分析", out)
        self.assertIn("暂无净多头信号占优的板块", out)

    def test_build_html_renders_sector_opportunity_card(self):
        # 「AI 板块机会」：机会方向（净多头排序 + 证据）与承压方向（净空头）都在简报里渲染。
        brief = {
            "华尔街见闻 快讯": [{"title": "AI 算力投资创新高，数据中心扩产超预期", "url": ""}],
            "金十数据": [
                {"title": "黄金价格暴涨创新高", "url": ""},
                {"title": "地产股债务逾期风险警示，房价下跌", "url": ""},
            ],
        }
        out = sources.build_html(brief, **self._kanpan())
        self.assertIn("AI 板块机会", out)
        self.assertIn("机会方向", out)
        self.assertIn("净多", out)
        self.assertIn("承压方向", out)
        self.assertIn("净空", out)
        # 证据要带上数据源名称
        self.assertIn("华尔街见闻 快讯", out)
        self.assertIn("基于 3 条多空信号", out)
        # 位置：在「AI 每日总结」「AI 看盘」之后、「全网快讯」之前（开头 AI 部分）。
        self.assertLess(out.index("AI 每日总结"), out.index("AI 板块机会"))
        self.assertLess(out.index('<span class="tag">AI 看盘</span>'), out.index("AI 板块机会"))
        self.assertLess(out.index("AI 板块机会"), out.index("全网快讯"))

    def test_build_html_places_kanpan_right_after_daily_summary(self):
        # 结论层（每日总结→量化仓位）之后紧跟「AI 看盘」复盘，
        # 其后按热力图 → 政策分析 → 政策深度 → 大 V → 板块机会 → 全网快讯排列。
        brief = {name: sources._demo_items(name) for name in sources.SOURCES}
        out = sources.build_html(brief, **self._kanpan())

        def at(label: str) -> int:
            return out.index(f'<span class="tag">{label}</span>')

        # 分析师晨报顺序：结论 → 复盘 → 政策框架 → 大 V 推演在板块机会之前 → 信息验证层全网快讯。
        order = ["AI 每日总结", "AI 量化日报", "AI 看盘", "AI 情绪热力图", "AI 政策分析",
                 "AI 政策深度", "大 V 分析", "AI 板块机会", "全网快讯"]
        positions = [at(label) for label in order]
        self.assertEqual(positions, sorted(positions), "板块顺序应为 " + " → ".join(order))
        between = out[at("AI 每日总结"):at("AI 量化日报")]
        self.assertEqual(between.count('<div class="card">'), 1, "每日总结与量化卡之间不应再夹其它卡片")
        # 三个市场在同一张看盘卡里，且都排在热力图之前。
        for market in ("A 股", "港股", "美股"):
            self.assertLess(at("AI 看盘"), out.index(f'<span class="tag">{market}</span>'))
            self.assertLess(out.index(f'<span class="tag">{market}</span>'), at("AI 情绪热力图"))

    def test_build_html_opportunity_card_honest_when_no_signals(self):
        out = sources.build_html({}, **self._kanpan())
        self.assertIn("AI 板块机会", out)
        self.assertIn("暂无净多头信号占优的板块", out)
        # 只断言「承压方向」小节头不出现；政策句里的「无明显承压方向」是正常正文
        self.assertNotIn('<span class="tag-d">承压方向</span>', out)

    def test_build_html_opportunity_evidence_is_escaped(self):
        brief = {"金十数据": [{"title": "AI 大模型扩产 <script>alert(1)</script> 暴涨", "url": ""}]}
        out = sources.build_html(brief, **self._kanpan())
        self.assertIn("&lt;script&gt;", out)
        self.assertNotIn("<script>alert", out)

    def test_escapes_html(self):
        out = sources.build_html({"金十数据": [{"title": "<b>x</b>", "url": ""}]}, **self._kanpan())
        # 原始来源条目不进入正文，因此也不会把未转义的 HTML 带入推送。
        self.assertNotIn("<b>x</b>", out)

    def test_build_html_length_under_pushplus_limit(self):
        # 默认 10 万字口径：即使每个源都有大量长标题快讯，生成 HTML 依然严格控制在 98,000 字以内
        huge_brief = {
            name: [{"title": f"{name} 的长标题快讯测试内容" * 3, "url": "https://example.com/test"} for _ in range(60)]
            for name in sources.SOURCES
        }
        out = sources.build_html(huge_brief, **self._kanpan())
        self.assertLessEqual(len(out), 98000)

    def test_build_html_default_quota_lists_three_per_source(self):
        # 默认仍按会员口径抓取（10 万字 / 每源 20 条），正文最后的「全网快讯」固定每源 3 条。
        self.assertEqual(sources.pushplus_quota(), (98000, 20))
        self.assertEqual(sources.default_fetch_limit(), sources.LIMIT_MEMBER)
        self.assertEqual(sources.NEWS_ITEMS_PER_SOURCE, 3)
        brief = {name: [{"title": f"快讯标题第 {i} 条", "url": ""} for i in range(8)]
                 for name in sources.SOURCES}
        out = sources.build_html(brief, **self._kanpan())
        for kept in ("快讯标题第 0 条", "快讯标题第 1 条", "快讯标题第 2 条"):
            self.assertIn(kept, out)
        for dropped in ("快讯标题第 3 条", "快讯标题第 7 条"):
            self.assertNotIn(dropped, out)
        self.assertIn("作者：八爪 AI", out)

    def test_build_html_news_list_is_last_and_hides_sources(self):
        # 「全网快讯」列在正文最后（免责声明与作者署名之前），且整段不出现任何数据源名称。
        # 标题用「源序号-条序」编号，保证跨源不重复，同时不含任何来源名。
        brief = {name: [{"title": f"中立标题 {si}-{i}", "url": f"https://example.com/{si}-{i}"}
                        for i in range(5)] for si, name in enumerate(sources.SOURCES)}
        out = sources.build_html(brief, **self._kanpan())
        self.assertIn("全网快讯", out)
        # 位置：AI 看盘之后、作者署名之前（免责声明已按需求隐藏）。
        self.assertLess(out.index("AI 看盘"), out.index("全网快讯"))
        self.assertLess(out.index("全网快讯"), out.index("作者：八爪 AI"))
        card = out[out.index("全网快讯"):]
        for name in sources.SOURCES:
            self.assertNotIn(name, card)
        # 不带跳转链接，避免域名反向暴露来源。
        self.assertNotIn("<a ", card)
        self.assertNotIn("example.com", card)

    def test_build_html_news_list_dedupes_across_sources(self):
        # 来源被隐藏后，同一条新闻被多源转载只列一次。
        dup = "现货黄金上涨超过7%，报1745.93美元/盎司"
        brief = {
            "金十数据": [{"title": dup, "url": ""}, {"title": "金十独家标题", "url": ""}],
            "财联社 电报": [{"title": dup.replace("，", ", "), "url": ""}, {"title": "财联社独家标题", "url": ""}],
        }
        out = sources.build_html(brief, **self._kanpan())
        card = out[out.index("全网快讯"):]
        self.assertEqual(card.count("现货黄金上涨超过7%"), 1)
        self.assertIn("金十独家标题", card)
        self.assertIn("财联社独家标题", card)

    def test_build_html_news_list_omitted_when_brief_empty(self):
        out = sources.build_html({}, **self._kanpan())
        self.assertNotIn("全网快讯", out)
        self.assertIn("作者：八爪 AI", out)

    def test_build_html_news_list_titles_are_escaped(self):
        brief = {"金十数据": [{"title": "<b>x</b> 快讯标题 <script>alert(1)</script>", "url": ""}]}
        out = sources.build_html(brief, **self._kanpan())
        card = out[out.index("全网快讯"):]
        self.assertIn("&lt;script&gt;", card)
        self.assertNotIn("<script>alert", card)
        self.assertNotIn("<b>x</b>", card)

    def test_build_html_free_mode_still_capped_at_20k(self):
        # 显式 PUSHPLUS_MEMBER=0 仍退回普通账号口径：抓取/容量上限 19,500 字符、快讯每源精选 3 条。
        os.environ["PUSHPLUS_MEMBER"] = "0"
        try:
            self.assertFalse(sources._is_pushplus_member())
            self.assertEqual(sources.pushplus_quota(), (19500, 3))
            self.assertEqual(sources.default_fetch_limit(), sources.LIMIT)
            huge_brief = {
                name: [{"title": f"{name} 的长标题快讯测试内容" * 3, "url": "https://example.com/t"}
                       for _ in range(60)]
                for name in sources.SOURCES
            }
            out = sources.build_html(huge_brief, **self._kanpan())
            self.assertLessEqual(len(out), 19500)
            # 69 源的超长唯一标题在免费额度下允许按最后档位省略；核心分析必须保留。
            self.assertIn("AI 板块机会", out)
            self.assertNotIn("全网快讯", out)
            # 跨源同题会去重成 3 条，能放下时仍保留正文最后的精选快讯。
            brief = {name: [{"title": f"免费口径快讯第 {i} 条", "url": ""} for i in range(8)]
                     for name in sources.SOURCES}
            out2 = sources.build_html(brief, **self._kanpan())
            self.assertLessEqual(len(out2), 19500)
            for kept in ("免费口径快讯第 0 条", "免费口径快讯第 1 条", "免费口径快讯第 2 条"):
                self.assertIn(kept, out2)
            self.assertNotIn("免费口径快讯第 3 条", out2)
        finally:
            os.environ.pop("PUSHPLUS_MEMBER", None)

    def test_pushplus_quota_env_overrides(self):
        # PUSHPLUS_MAX_CHARS / PUSHPLUS_ITEMS_PER_SOURCE / BRIEF_FETCH_LIMIT 可显式覆盖，无需改代码。
        try:
            os.environ["PUSHPLUS_MAX_CHARS"] = "50000"
            os.environ["PUSHPLUS_ITEMS_PER_SOURCE"] = "6"
            os.environ["BRIEF_FETCH_LIMIT"] = "9"
            self.assertEqual(sources.pushplus_quota(), (50000, 6))
            self.assertEqual(sources.default_fetch_limit(), 9)
            os.environ["PUSHPLUS_ITEMS_PER_SOURCE"] = "all"
            self.assertEqual(sources.pushplus_quota(), (50000, None))
            # 非法值回退默认，不至于把推送配置成 0 字或负数条。
            os.environ["PUSHPLUS_MAX_CHARS"] = "abc"
            os.environ["PUSHPLUS_ITEMS_PER_SOURCE"] = "-3"
            del os.environ["PUSHPLUS_ITEMS_PER_SOURCE"]
            os.environ["PUSHPLUS_ITEMS_PER_SOURCE"] = "xyz"
            self.assertEqual(sources.pushplus_quota()[0], 98000)
            self.assertEqual(sources.pushplus_quota()[1], 20)
        finally:
            for key in ("PUSHPLUS_MAX_CHARS", "PUSHPLUS_ITEMS_PER_SOURCE", "BRIEF_FETCH_LIMIT"):
                os.environ.pop(key, None)

    def test_raw_source_cards_replaced_by_anonymous_news_list(self):
        # 04「监测平台列表与雷达矩阵」仍不渲染；原始快讯改为正文最后的匿名列表（每源 3 条）。
        brief = {name: [{"title": f"唯一原始标题 {si}-{i}", "url": ""} for i in range(3)]
                 for si, name in enumerate(sources.SOURCES)}
        out = sources.build_html(brief, **self._kanpan())
        self.assertIn("唯一原始标题", out)
        self.assertNotIn("覆盖 18 个数据源", out)
        self.assertNotIn('class="td-n td-bdr"', out)
        # 69 源 × 3 条 = 207 行，编号全表连续且不带来源名；按六大板块分组。
        total = len(sources.SOURCES) * 3
        news_card = out[out.index("全网快讯"):]
        self.assertEqual(news_card.count("唯一原始标题"), total)
        self.assertIn(f"共 {total} 条", out)
        self.assertIn(f">{total}</td>", out)
        card = out[out.index("全网快讯"):]
        for name in sources.SOURCES:
            self.assertNotIn(name, card)
        for sec in sources.SECTIONS:
            self.assertIn(sec["label"], card)
        self.assertIn("6 个板块", card)

    def test_build_html_custom_max_chars_shrinks_items(self):
        # 自定义较小上限时仍保证生成内容不超出推送限制。
        brief = {name: [{"title": f"{name} 的快讯标题内容示例" * 2, "url": ""} for _ in range(20)]
                 for name in sources.SOURCES}
        out_small = sources.build_html(brief, max_length=24000, **self._kanpan())
        self.assertLessEqual(len(out_small), 24000)
        self.assertIn("AI 政策分析", out_small)   # AI 板块始终保留，只收敛快讯列表

    def test_build_html_shrinks_news_list_before_dropping_it(self):
        # 字符额度越紧，按档位收敛：①每档内快讯 3 → 2 → 1 条；②再降政策深度层档位
        # （全量 → 精简：思维导图与背景长文先去掉 → 整段省略）；③最后才整段省略快讯列表。
        # 四个主分析栏目（每日总结 / 政策分析 / 板块机会 / 看盘）始终保留。
        brief = {name: [{"title": f"快讯条目 {si}-{i}：撑开字符额度的较长标题内容示例文本", "url": ""}
                        for i in range(20)] for si, name in enumerate(sources.SOURCES)}
        n = len(sources.SOURCES)

        def shrink(previous: str) -> str:
            return sources.build_html(brief, max_length=len(previous) - 100, **self._kanpan())

        def news_count(html: str) -> int:
            # 只数「全网快讯」卡片里的条目：政策舆情板块也会引用官方信息源的标题（合法行为）。
            return html.count("快讯条目", html.index("全网快讯")) if "全网快讯" in html else 0

        full = sources.build_html(brief, **self._kanpan())
        self.assertEqual(news_count(full), n * 3)
        self.assertIn("板块传导", full)                  # 政策深度层全量
        two = shrink(full)
        self.assertEqual(news_count(two), n * 2)
        one = shrink(two)
        self.assertEqual(news_count(one), n)
        compact = shrink(one)
        # 快讯已到每源 1 条，再压就先降政策深度层档位：舆情节选 / 传导图谱 / 板块传导让位，快讯条数回到每源 3 条。
        self.assertNotIn("板块传导", compact)
        self.assertIn("AI 政策深度", compact)
        self.assertGreaterEqual(news_count(compact), n)
        slim = compact
        while "AI 政策深度" in slim:                      # 继续压：政策深度层整段省略
            slim = shrink(slim)
        self.assertNotIn("AI 政策深度", slim)
        self.assertIn("全网快讯", slim)                   # 快讯列表仍在（省略是最后一步）
        for kept in ("AI 每日总结", "AI 政策分析", "AI 板块机会", "AI 看盘"):
            self.assertIn(kept, slim)
        # 继续压缩才会走到最后一档（快讯整段省略）：档位之间不是严格单调，
        # 因此按「压到快讯消失为止」判定，同时确认四个主分析栏目始终保留。
        none = slim
        for _ in range(6):
            none = shrink(none)
            if "全网快讯" not in none:
                break
        self.assertNotIn("全网快讯", none)                # 最后才整段省略快讯
        for kept in ("AI 每日总结", "AI 政策分析", "AI 板块机会", "AI 看盘"):
            self.assertIn(kept, none)
        self.assertNotIn("快讯条目", none)
        for out in (two, one, none):
            self.assertIn("AI 每日总结", out)
            self.assertIn("AI 政策分析", out)
            self.assertIn("AI 看盘", out)
            self.assertIn("作者：八爪 AI", out)


class MetaTextHiddenTest(_NewsCardOn, unittest.TestCase):
    """说明 / 注解 / 解析 / 提醒类文字：推送正文里一句都不留，数据一个字不少。"""

    def _brief(self):
        return {name: sources._demo_items(name)[:3] for name in sources.SOURCES}

    def _kanpan(self):
        return dict(
            review=sources.analyze_ashare(market=sources._ASHARE_SNAPSHOT),
            hk_review=sources.analyze_hk(market=sources._HK_SNAPSHOT),
            us_review=sources.analyze_us(market=sources._US_SNAPSHOT),
        )

    def test_no_meta_phrases_left(self):
        out = sources.build_html(self._brief(), **self._kanpan())
        for phrase in ("映射口径", "采集口径", "统计口径", "不构成投资建议", "仅供参考",
                       "不作为投资依据",
                       "线索列表不展示", "完整数据", "实时结果见", "数据完整度",
                       "数据暂缺", "未取得", "统计信号", "启发式"):
            self.assertNotIn(phrase, out, f"推送里还有说明类文字：{phrase}")

    def test_data_survives(self):
        out = sources.build_html(self._brief(), **self._kanpan())
        # 指数点位、涨跌幅、涨停家数、五维结论与仓位都必须原样在
        for fact in ("3956.57", "+1.13%", "涨停 77 家", "权益仓位", "AI 每日总结"):
            self.assertIn(fact, out)

    def test_numbers_are_only_removed_never_invented(self):
        import meta_text
        brief = self._brief()
        sources.META_TEXT_ENABLED = False
        try:
            raw = sources.build_html(brief, **self._kanpan())
        finally:
            sources.META_TEXT_ENABLED = True
        clean = sources.build_html(brief, **self._kanpan())
        self.assertLess(len(clean), len(raw))
        ok, why = meta_text.facts_preserved(raw, clean)
        self.assertTrue(ok, why)

    def test_switch_restores_original_text(self):
        brief = self._brief()
        sources.META_TEXT_ENABLED = False
        try:
            raw = sources.build_html(brief, **self._kanpan())
        finally:
            sources.META_TEXT_ENABLED = True
        self.assertIn("不构成投资建议", raw)

    def test_removed_fragments_are_recorded(self):
        sources.META_TEXT_HIDDEN.clear()
        sources.build_html(self._brief(), **self._kanpan())
        self.assertTrue(sources.META_TEXT_HIDDEN)
        self.assertTrue(all(isinstance(item, str) for item in sources.META_TEXT_HIDDEN))


class IndieRadarCardTest(_NewsCardOn, unittest.TestCase):
    """「AI 独立开发雷达」栏目：接进推送正文，容量紧时降级，采集失败整段省略。"""

    def _brief(self):
        return {"金十数据": [{"title": "半导体板块大涨，资金回流", "url": ""}]}

    def _report(self):
        import indie_radar
        signals = {"items": [
            {"source": "v2ex", "source_name": "V2EX", "title": "自己做了个开源小工具，求反馈",
             "url": "https://www.v2ex.com/t/1", "note": "CLI 工具", "points": 12, "tags": []},
            {"source": "github", "source_name": "GitHub 总榜", "title": "alice/tinycms",
             "url": "https://github.com/alice/tinycms",
             "note": "Boilerplate with pricing page and MRR dashboard", "points": 900, "tags": []},
        ], "sources": [{"key": "v2ex", "name": "V2EX", "status": "ok", "note": "1 条"},
                       {"key": "producthunt", "name": "Product Hunt", "status": "skipped",
                        "note": "未配置 PH_TOKEN"}],
            "ok": 1, "skipped": 1, "error": 0, "timeout": 0, "empty": 0}
        return indie_radar.analyze(signals=signals, as_of="2026-10-28")

    def test_card_is_in_push_body(self):
        out = sources.build_html(self._brief(), radar=self._report())
        self.assertIn("AI 独立开发雷达", out)
        self.assertIn("alice/tinycms", out)          # 推送正文只列标题，不带抓取地址
        self.assertIn("今日赚钱案例", out)
        self.assertIn("今日心法", out)

    def test_card_sits_after_big_v_in_appendix(self):
        # 附录区：独立开发雷达在板块机会与大 V 框架之后（信息验证层再往后）。
        out = sources.build_html(self._brief(), radar=self._report())
        self.assertLess(out.index("AI 板块机会"), out.index("AI 独立开发雷达"))
        self.assertLess(out.index("大 V 分析"), out.index("AI 独立开发雷达"))

    def test_capacity_tiers_degrade(self):
        report = self._report()
        full = sources.build_html(self._brief(), radar=report)
        tight = sources.build_html(self._brief(), max_length=16000, radar=report)
        self.assertIn("AI 独立开发雷达", tight)          # 栏目本身不消失
        self.assertLess(len(tight), len(full))
        self.assertNotIn("今日心法", tight)              # 最紧档位只留栏目与今日结论

    def test_empty_report_renders_headline_only(self):
        import indie_radar
        empty = indie_radar.analyze(signals={"items": [], "sources": [], "ok": 0,
                                             "skipped": 0, "error": 0})
        out = sources.build_html(self._brief(), radar=empty)
        self.assertIn("AI 独立开发雷达", out)
        self.assertIn("没有取到信号", out)

    def test_switch_off_skips_column(self):
        old = sources.INDIE_RADAR_ENABLED
        sources.INDIE_RADAR_ENABLED = False
        try:
            out = sources.build_html(self._brief())
        finally:
            sources.INDIE_RADAR_ENABLED = old
        self.assertNotIn("AI 独立开发雷达", out)

    def test_analyze_wrapper_is_cached(self):
        sources._INDIE_RADAR_CACHE.update({"at": 0.0, "key": "", "payload": None})
        report = self._report()
        sources._INDIE_RADAR_CACHE.update({"at": time.time(), "key": "|inline", "payload": report})
        self.assertIs(sources.analyze_indie_radar(signals=[{}]), report)


class AshareReviewTest(_HeatmapOn, unittest.TestCase):
    """最新 A 股六维度复盘：内容策略、数据解析、复盘日选取、离线兜底与 HTML 渲染。"""

    CANDLE = ("2026-08-27,3911.89,3956.57,3958.03,3909.31,516777549,"
              "1010226573954.60,1.25,1.13,44.05,1.07")

    def test_parse_candle(self):
        candle = sources._parse_ashare_candle(self.CANDLE)
        self.assertEqual(candle["date"], "2026-08-27")
        self.assertEqual(candle["close"], 3956.57)
        self.assertEqual(candle["pct"], 1.13)
        self.assertEqual(candle["change"], 44.05)
        self.assertEqual(candle["amount"], 1010226573954.60)
        self.assertEqual(candle["source"], "eastmoney")
        self.assertIsNone(sources._parse_ashare_candle(""))

    def test_parse_tencent_candle(self):
        # 备用源（腾讯）行格式：[date, open, close, high, low, volume]，涨跌由前收推算。
        row = ["2026-08-28", "3911.89", "3956.57", "3958.03", "3909.31", "516777549.00"]
        candle = sources._parse_tencent_candle(row, prev_close=3912.52)
        self.assertEqual(candle["date"], "2026-08-28")
        self.assertEqual(candle["close"], 3956.57)
        self.assertEqual(candle["change"], 44.05)
        self.assertEqual(candle["pct"], 1.13)
        self.assertIsNone(candle["amount"])  # 腾讯日 K 无成交额字段
        self.assertEqual(candle["source"], "tencent")
        # 首行无前收：pct/change 置 None（由抓取层丢弃，只用于校准）。
        first = sources._parse_tencent_candle(row, prev_close=None)
        self.assertIsNone(first["pct"])
        self.assertIsNone(first["change"])
        # 非法输入
        self.assertIsNone(sources._parse_tencent_candle(None, 1.0))
        self.assertIsNone(sources._parse_tencent_candle(["2026-08-28", "x", "y"], 1.0))

    def test_fetch_klines_backup_fills_missing_indices(self):
        # 主源（东方财富）失联/缺指数时，备用源（腾讯）自动补位；主源已有的指数不被覆盖。
        em_candle = sources._parse_ashare_candle(self.CANDLE)
        orig_em = sources._fetch_ashare_klines_eastmoney
        orig_tx = sources._fetch_ashare_klines_tencent
        tx_candle = sources._parse_tencent_candle(
            ["2026-08-27", "3911.89", "3900.00", "3958.03", "3909.31", "1"], prev_close=3850.0)
        try:
            # 场景一：主源全挂 → 全部来自备用源。
            sources._fetch_ashare_klines_eastmoney = lambda: {}
            sources._fetch_ashare_klines_tencent = lambda: {
                name: {"2026-08-27": dict(tx_candle)}
                for name, _ in sources._ASHARE_TX_SYMBOLS
            }
            klines = sources._fetch_ashare_klines()
            self.assertEqual(len(klines), 4)
            self.assertEqual(klines["上证指数"]["2026-08-27"]["source"], "tencent")

            # 场景二：主源只缺一个指数 → 备用源只补缺口，不覆盖主源数据。
            sources._fetch_ashare_klines_eastmoney = lambda: {
                "上证指数": {"2026-08-27": dict(em_candle)},
                "深证成指": {"2026-08-27": dict(em_candle)},
                "创业板指": {"2026-08-27": dict(em_candle)},
            }
            klines = sources._fetch_ashare_klines()
            self.assertEqual(klines["上证指数"]["2026-08-27"]["source"], "eastmoney")
            self.assertEqual(klines["科创50"]["2026-08-27"]["source"], "tencent")

            # 场景三：主源齐全 → 不触发备用源。
            def _boom():
                raise AssertionError("主源齐全时不应调用备用源")
            sources._fetch_ashare_klines_eastmoney = lambda: {
                name: {"2026-08-27": dict(em_candle)} for name, _ in sources._ASHARE_INDICES
            }
            sources._fetch_ashare_klines_tencent = _boom
            klines = sources._fetch_ashare_klines()
            self.assertEqual(len(klines), 4)
        finally:
            sources._fetch_ashare_klines_eastmoney = orig_em
            sources._fetch_ashare_klines_tencent = orig_tx

    def test_build_market_from_tencent_backup(self):
        # 完全由备用源组装：source=tencent，成交额（备用源无此字段）自动降级为 None。
        orig_pools = sources._fetch_ashare_pools
        sources._fetch_ashare_pools = lambda review_date: {
            "limit_up": None, "limit_down": None, "hot_sectors": [], "cold_sectors": []}
        try:
            candle = sources._parse_tencent_candle(
                ["2026-08-28", "3911.89", "3956.57", "3958.03", "3909.31", "1"],
                prev_close=3912.52)
            klines = {name: {"2026-08-28": dict(candle)}
                      for name, _ in sources._ASHARE_TX_SYMBOLS}
            market = sources._build_ashare_market(klines, date(2026, 8, 28))
        finally:
            sources._fetch_ashare_pools = orig_pools
        self.assertEqual(market["source"], "tencent")
        self.assertEqual(market["date"], "2026-08-28")
        self.assertEqual(len(market["indices"]), 4)
        self.assertIsNone(market["turnover"])

    def test_pick_review_date_is_latest_trading_day(self):
        # 今天 2026-08-29（周六）→ 最近交易日 = 2026-08-28（周五）。
        klines = {
            "上证指数": {"2026-08-27": {}, "2026-08-28": {}},
            "深证成指": {"2026-08-27": {}},
        }
        from datetime import date
        self.assertEqual(sources._pick_review_date(klines, date(2026, 8, 29)), "2026-08-28")
        # 周一 2026-08-31（接口已有当天日 K）：直接复盘 2026-08-31。
        klines_mon = {
            "上证指数": {"2026-08-28": {}, "2026-08-31": {}},
            "深证成指": {"2026-08-28": {}, "2026-08-31": {}},
        }
        self.assertEqual(sources._pick_review_date(klines_mon, date(2026, 8, 31)), "2026-08-31")
        # 周一 2026-08-31（盘前接口仅到周五）：自动回溯到 2026-08-28。
        self.assertEqual(sources._pick_review_date(klines, date(2026, 8, 31)), "2026-08-28")

    def test_get_fallback_review_date(self):
        from datetime import date
        # 周日 2026-08-30 → 最近交易日周五 2026-08-28
        self.assertEqual(sources._get_fallback_review_date(date(2026, 8, 30)), "2026-08-28")
        # 周一 2026-08-31 → 当天 2026-08-31
        self.assertEqual(sources._get_fallback_review_date(date(2026, 8, 31)), "2026-08-31")
        # 周六 2026-08-29 → 周五 2026-08-28
        self.assertEqual(sources._get_fallback_review_date(date(2026, 8, 29)), "2026-08-28")
        # 周五 2026-08-28 → 当天 2026-08-28
        self.assertEqual(sources._get_fallback_review_date(date(2026, 8, 28)), "2026-08-28")

    def test_analyze_ashare_has_seven_dimensions(self):
        # 六维度 + 「估值温度（同花顺）」可选维度（2026-12 覆盖审查落地）；
        # 无 key 时该维度给缺数文案，标签列表保持稳定。
        review = sources.analyze_ashare(market=sources._ASHARE_SNAPSHOT)
        self.assertEqual(review["date"], sources._ASHARE_SNAPSHOT["date"])
        self.assertEqual(
            [p["label"] for p in review["points"]],
            ["三大指数", "两市成交额", "涨跌家数与涨跌停", "估值温度（同花顺）",
             "领涨 / 领跌板块", "主力资金与北向资金", "后市观点与策略"],
        )
        self.assertTrue(all(p["text"] for p in review["points"]))
        self.assertIn(review["bias"], ("偏多", "偏空", "中性"))

    def test_analyze_ashare_snapshot_content(self):
        review = sources.analyze_ashare(market=sources._ASHARE_SNAPSHOT)
        texts = {p["label"]: p["text"] for p in review["points"]}
        # ① 指数：四大指数收盘与涨幅
        self.assertIn("3956.57", texts["三大指数"])
        self.assertIn("科创50", texts["三大指数"])
        # ② 成交额：2.13 万亿、放量 3172 亿（与新浪/每经收评交叉核对口径）
        self.assertIn("2.13 万亿", texts["两市成交额"])
        self.assertIn("3,172 亿", texts["两市成交额"])
        # ③ 涨跌家数与涨跌停：涨停 77 / 跌停 3 / 封板率 82%
        self.assertIn("涨停 77 家", texts["涨跌家数与涨跌停"])
        self.assertIn("跌停 3 家", texts["涨跌家数与涨跌停"])
        # ④ 领涨/领跌板块
        self.assertIn("算力硬件", texts["领涨 / 领跌板块"])
        self.assertIn("银行", texts["领涨 / 领跌板块"])
        # ⑤ 北向口径说明
        self.assertIn("北向资金", texts["主力资金与北向资金"])
        # ⑥ 后市观点与策略
        self.assertIn("AI 看盘", texts["后市观点与策略"])
        self.assertIn("浙商证券", texts["后市观点与策略"])

    def test_snapshot_headline_mentions_leaders(self):
        review = sources.analyze_ashare(market=sources._ASHARE_SNAPSHOT)
        self.assertIn("算力硬件", review["headline"])
        self.assertIn("存储芯片", review["headline"])

    def test_get_ashare_market_falls_back_offline(self):
        # 无外网环境（如 CI 沙箱）：网络层抛错时必须回退内置真实快照（且复盘日期基于当前日期动态推导），绝不空转。
        original = sources.urlopen

        def _offline(*args, **kwargs):
            raise OSError("network unreachable")

        sources.urlopen = _offline
        try:
            market = sources.get_ashare_market()
        finally:
            sources.urlopen = original
        self.assertEqual(market["date"], sources._get_fallback_review_date())
        self.assertEqual(market["source"], "snapshot")

    def test_build_html_renders_ashare_review_card(self):
        brief = {name: sources._demo_items(name)[:2] for name in sources.SOURCES}
        review = sources.analyze_ashare(market=sources._ASHARE_SNAPSHOT)
        hk_review = sources.analyze_hk(market=sources._HK_SNAPSHOT)
        us_review = sources.analyze_us(market=sources._US_SNAPSHOT)
        out = sources.build_html(brief, review=review, hk_review=hk_review, us_review=us_review)
        self.assertIn("AI 看盘", out)
        # 05「数据获取与时间核对」不进入看盘正文；行情分析本身仍保留。
        # 政策深度会写已核验发文日（其中 8 月 28 日与快照日同一天），不能拿全文字符串当看盘日期泄漏的判据；
        # 「AI 看盘」现在紧跟「AI 每日总结」、排在热力图与政策卡之前，所以只截取看盘卡本身（到下一张卡为止）。
        kanpan_start = out.index('<span class="tag">AI 看盘</span>')
        kanpan = out[kanpan_start:out.index('<span class="tag">AI 情绪热力图</span>', kanpan_start)]
        self.assertNotIn(sources._ASHARE_SNAPSHOT["date"], kanpan)
        self.assertNotIn("东方财富行情接口", out)
        for label in ("三大指数", "两市成交额", "涨跌家数与涨跌停",
                      "领涨 / 领跌板块", "主力资金与北向资金", "后市观点与策略"):
            self.assertIn(label, out)
        self.assertIn("偏多", out)
        # 同一张「AI 看盘」卡覆盖 A 股 / 港股 / 美股。
        self.assertIn("港股", out)
        self.assertIn("美股", out)
        self.assertIn("恒生指数", out)
        self.assertIn("纳斯达克", out)
        self.assertIn("南向资金", out)
        self.assertIn("资金与避险", out)

    def test_review_sector_names_are_escaped(self):
        market = dict(sources._ASHARE_SNAPSHOT)
        market["leaders"] = [{"name": "<算力>", "note": "x"}]
        market["laggards"] = [{"name": "银行", "note": "x"}]
        brief = {"金十数据": [{"title": "x", "url": ""}]}
        out = sources.build_html(
            brief,
            review=sources.analyze_ashare(market=market),
            hk_review=sources.analyze_hk(market=sources._HK_SNAPSHOT),
            us_review=sources.analyze_us(market=sources._US_SNAPSHOT),
        )
        self.assertIn("&lt;算力&gt;", out)
        self.assertNotIn("<算力>", out)


class OverseasReviewTest(unittest.TestCase):
    """港股 / 美股看盘：六维度内容、离线兜底与 HTML 渲染。"""

    def test_analyze_hk_has_six_dimensions(self):
        review = sources.analyze_hk(market=sources._HK_SNAPSHOT)
        self.assertEqual(review["date"], sources._HK_SNAPSHOT["date"])
        self.assertEqual(
            [p["label"] for p in review["points"]],
            ["三大指数", "港股成交额", "涨跌家数",
             "领涨 / 领跌板块", "南向资金", "后市观点与策略"],
        )
        self.assertTrue(all(p["text"] for p in review["points"]))
        self.assertIn(review["bias"], ("偏多", "偏空", "中性"))
        self.assertEqual(review["market"], "hk")

    def test_analyze_hk_snapshot_content(self):
        review = sources.analyze_hk(market=sources._HK_SNAPSHOT)
        texts = {p["label"]: p["text"] for p in review["points"]}
        self.assertIn("25842.16", texts["三大指数"])
        self.assertIn("恒生科技", texts["三大指数"])
        self.assertIn("1,862 亿港元", texts["港股成交额"])
        self.assertIn("超1200只", texts["涨跌家数"])
        self.assertIn("科技硬件", texts["领涨 / 领跌板块"])
        self.assertIn("地产", texts["领涨 / 领跌板块"])
        self.assertIn("南向资金", texts["南向资金"])
        self.assertIn("AI 看盘", texts["后市观点与策略"])
        self.assertIn("高盛", texts["后市观点与策略"])

    def test_analyze_us_has_six_dimensions(self):
        review = sources.analyze_us(market=sources._US_SNAPSHOT)
        self.assertEqual(review["date"], sources._US_SNAPSHOT["date"])
        self.assertEqual(
            [p["label"] for p in review["points"]],
            ["三大指数", "美股成交额", "涨跌家数",
             "领涨 / 领跌板块", "资金与避险", "后市观点与策略"],
        )
        self.assertTrue(all(p["text"] for p in review["points"]))
        self.assertIn(review["bias"], ("偏多", "偏空", "中性"))
        self.assertEqual(review["market"], "us")

    def test_analyze_us_snapshot_content(self):
        review = sources.analyze_us(market=sources._US_SNAPSHOT)
        texts = {p["label"]: p["text"] for p in review["points"]}
        self.assertIn("6488.20", texts["三大指数"])
        self.assertIn("纳斯达克", texts["三大指数"])
        self.assertIn("4,820 亿美元", texts["美股成交额"])
        self.assertIn("半导体", texts["领涨 / 领跌板块"])
        self.assertIn("能源", texts["领涨 / 领跌板块"])
        self.assertIn("VIX", texts["资金与避险"])
        self.assertIn("AI 看盘", texts["后市观点与策略"])
        self.assertIn("英伟达", texts["后市观点与策略"])

    def test_hk_us_headline_mentions_leaders(self):
        hk = sources.analyze_hk(market=sources._HK_SNAPSHOT)
        self.assertIn("科技硬件", hk["headline"])
        self.assertIn("恒生科技", hk["headline"])
        us = sources.analyze_us(market=sources._US_SNAPSHOT)
        self.assertIn("半导体", us["headline"])
        self.assertIn("纳斯达克", us["headline"])

    def test_get_hk_us_market_falls_back_offline(self):
        original = sources.urlopen

        def _offline(*args, **kwargs):
            raise OSError("network unreachable")

        sources.urlopen = _offline
        try:
            hk = sources.get_hk_market()
            us = sources.get_us_market()
        finally:
            sources.urlopen = original
        self.assertEqual(hk["date"], sources._get_fallback_review_date())
        self.assertEqual(hk["source"], "snapshot")
        self.assertEqual(us["date"], sources._get_fallback_review_date())
        self.assertEqual(us["source"], "snapshot")

    def test_build_simple_market_from_klines(self):
        candle = sources._parse_ashare_candle(
            "2026-08-28,25000.0,25842.16,25900.0,24900.0,1000000,186200000000.0,1.8,1.28,326.40,1.0")
        klines = {name: {"2026-08-28": dict(candle)} for name, _ in sources._HK_INDICES}
        market = sources._build_simple_market(
            klines, date(2026, 8, 28),
            [name for name, _ in sources._HK_INDICES], sources._HK_SNAPSHOT,
            turnover_names=["恒生指数"], turnover_unit="亿港元",
        )
        self.assertEqual(market["source"], "eastmoney")
        self.assertEqual(market["date"], "2026-08-28")
        self.assertEqual(len(market["indices"]), 3)
        self.assertEqual(market["turnover"]["amount"], 1862)
        self.assertEqual(market["turnover"]["unit"], "亿港元")


class MarketFreshnessTest(unittest.TestCase):
    """推送前大盘数据新鲜度检查：不是最新就不推。

    行情接口全部走本地注入的日 K，杜绝测试依赖外网。
    场景基准：today = 2026-08-31（周一），最新日 K = 2026-08-31。
    """

    TODAY = date(2026, 8, 31)
    EXPECTED = "2026-08-31"

    def setUp(self):
        super().setUp()
        self._orig_klines = sources._fetch_ashare_klines
        self._orig_pools = sources._fetch_ashare_pools
        # 涨停/跌停池与网络无关：注入空结果即可。
        sources._fetch_ashare_pools = lambda review_date: {
            "limit_up": None, "limit_down": None, "hot_sectors": [], "cold_sectors": []}

    def tearDown(self):
        sources._fetch_ashare_klines = self._orig_klines
        sources._fetch_ashare_pools = self._orig_pools
        os.environ.pop("MARKET_FRESHNESS_FORCE", None)
        super().tearDown()

    def _klines(self, *dates):
        """构造四大指数的日 K：{指数名: {日期: candle}}。"""
        out = {}
        for name in ("上证指数", "深证成指", "创业板指", "科创50"):
            out[name] = {
                d: sources._parse_ashare_candle(
                    f"{d},3900.0,3950.0,3960.0,3890.0,1000000,200000000000.0,1.8,1.28,50.0,1.0")
                for d in dates
            }
        return out

    def _tx_klines(self, *dates):
        """构造四大指数的备用源（腾讯）日 K：无成交额，涨跌由前收推算。"""
        out = {}
        for name in ("上证指数", "深证成指", "创业板指", "科创50"):
            candles = {}
            prev_close = 3900.0
            for d in dates:
                candle = sources._parse_tencent_candle(
                    [d, "3900.0", "3950.0", "3960.0", "3890.0", "1"], prev_close)
                candles[d] = candle
                prev_close = candle["close"]
            out[name] = candles
        return out

    def test_fresh_market_passes_gate(self):
        # 接口正常：最新日 K = 今天，复盘日 = 2026-08-31 → 放行。
        klines = self._klines("2026-08-26", "2026-08-27", "2026-08-28", "2026-08-31")
        market = sources._build_ashare_market(klines, self.TODAY)
        fresh = sources.check_market_freshness(market, klines=klines, today=self.TODAY)
        self.assertTrue(fresh["ok"], fresh["reason"])
        self.assertEqual(fresh["market_date"], self.EXPECTED)
        self.assertEqual(fresh["expected_date"], self.EXPECTED)
        self.assertEqual(fresh["latest_kline_date"], "2026-08-31")
        self.assertEqual(fresh["source"], "eastmoney")
        self.assertIn("最新", fresh["reason"])

    def test_tencent_backup_market_passes_gate(self):
        # 主源失联但备用源（腾讯）数据最新：source=tencent 同样放行。
        klines = self._tx_klines("2026-08-26", "2026-08-27", "2026-08-28", "2026-08-31")
        market = sources._build_ashare_market(klines, self.TODAY)
        fresh = sources.check_market_freshness(market, klines=klines, today=self.TODAY)
        self.assertTrue(fresh["ok"], fresh["reason"])
        self.assertEqual(fresh["source"], "tencent")
        self.assertEqual(fresh["market_date"], self.EXPECTED)
        self.assertIn("备用", fresh["reason"])

    def test_offline_snapshot_is_blocked(self):
        # 行情接口不可用 → 无法确认数据新旧 → 拦截（宁可不放行）。
        fresh = sources.check_market_freshness(klines={}, today=self.TODAY)
        self.assertFalse(fresh["ok"])
        self.assertIn("行情接口不可用", fresh["reason"])
        self.assertEqual(fresh["source"], "snapshot")

    def test_lagging_feed_is_blocked(self):
        # 接口能通，但最新日 K 早于内置快照基线 → 行情源异常 → 拦截。
        klines = self._klines("2026-08-19", "2026-08-20")
        market = sources._build_ashare_market(klines, self.TODAY)
        fresh = sources.check_market_freshness(market, klines=klines, today=self.TODAY)
        self.assertFalse(fresh["ok"])
        self.assertIn("滞后", fresh["reason"])

    def test_stale_review_date_is_blocked(self):
        # 数据来源是实时接口，但复盘日落后于应复盘交易日 → 拦截。
        klines = self._klines("2026-08-26", "2026-08-27", "2026-08-28", "2026-08-31")
        market = {"date": "2026-08-28", "source": "eastmoney"}
        fresh = sources.check_market_freshness(market, klines=klines, today=self.TODAY)
        self.assertFalse(fresh["ok"])
        self.assertIn("不一致", fresh["reason"])

    def test_snapshot_fallback_is_blocked_even_if_date_matches(self):
        # 即便快照日期恰好等于应复盘日，数值也是冻结的旧数据 → 仍按非最新拦截。
        klines = self._klines("2026-08-26", "2026-08-27", "2026-08-28", "2026-08-31")
        market = {"date": self.EXPECTED, "source": "snapshot"}
        fresh = sources.check_market_freshness(market, klines=klines, today=self.TODAY)
        self.assertFalse(fresh["ok"])
        self.assertIn("内置快照", fresh["reason"])

    def test_collect_market_for_push_returns_both(self):
        # 推送入口：一次抓取同时返回 market 与 freshness，且两者指向同一份日 K。
        klines = self._klines("2026-08-27", "2026-08-28", "2026-08-31")
        sources._fetch_ashare_klines = lambda: klines
        market, fresh = sources.collect_market_for_push()
        self.assertEqual(market["date"], self.EXPECTED)
        self.assertTrue(fresh["ok"], fresh["reason"])

    def test_force_env_pins_gate_result(self):
        # MARKET_FRESHNESS_FORCE=fresh|stale（测试/应急）可以强制检查结果。
        klines = self._klines("2026-08-27", "2026-08-28", "2026-08-31")
        sources._fetch_ashare_klines = lambda: klines

        os.environ["MARKET_FRESHNESS_FORCE"] = "stale"
        _, fresh = sources.collect_market_for_push()
        self.assertFalse(fresh["ok"])
        self.assertTrue(fresh.get("forced"))
        self.assertIn("MARKET_FRESHNESS_FORCE=stale", fresh["reason"])

        os.environ["MARKET_FRESHNESS_FORCE"] = "fresh"
        _, fresh = sources.collect_market_for_push()
        self.assertTrue(fresh["ok"])
        self.assertTrue(fresh.get("forced"))


class IndicatorLabPushTest(FakeHithinkMixin, _NewsCardOn, unittest.TestCase):
    """「指标实测」卡随推送走：公式库 × 同花顺日K 的结果 / 解读 / 调研，顺序与档位门槛。"""

    def _brief(self):
        return {name: sources._demo_items(name)[:3] for name in sources.SOURCES}

    def _kanpan(self):
        return dict(
            review=sources.analyze_ashare(market=sources._ASHARE_SNAPSHOT),
            hk_review=sources.analyze_hk(market=sources._HK_SNAPSHOT),
            us_review=sources.analyze_us(market=sources._US_SNAPSHOT),
        )

    def test_default_push_contains_lab_card(self):
        out = sources.build_html(self._brief(), **self._kanpan())
        # 卡头、10 行结果、10 行解读、调研块、保护 section
        self.assertIn('<span class="tag">指标实测</span>', out)
        self.assertEqual(out.count('td-n">果</td>'), 10)
        self.assertEqual(out.count('td-n">解</td>'), 10)
        self.assertEqual(out.count('td-n">研</td>'), 1)
        self.assertIn('id="indicatorLabSection"', out)
        self.assertIn("共振", out)                 # 调研综述进了推送
        self.assertIn("近似口径", out)             # 口径说明进了推送
        self.assertIn("上证", out)                 # 四指数短名
        # 静态公式卡（过程）已按用户口径撤出推送
        self.assertNotIn('<span class="tag">指标公式库</span>', out)
        self.assertNotIn('class="fx-formula-name"', out)

    def test_card_sits_in_appendix_after_bigv_and_news(self):
        # 现设计（分析师晨报顺序）：「指标实测」属附录验证层，在大 V 与全网快讯之后，
        # A+H 溢价 / 时序动量 / 量价 30 对之前——旧「置顶」口径已变更。
        out = sources.build_html(self._brief(), **self._kanpan())
        i_big = out.index('tag">大 V 分析')
        i_lab = out.index('<span class="tag">指标实测</span>')
        i_news = out.index('<span class="tag">全网快讯</span>')
        self.assertTrue(i_big < i_news < i_lab,
                        f"顺序应为 大V → 全网快讯 → 指标实测（附录），实际 {i_big} {i_lab} {i_news}")

    def test_capacity_gates_level(self):
        # 容量档 0：整段让位（免费额度挤不下时的收敛口径）
        self.assertEqual(sources._indicator_lab_card(0), "")
        # 档 1：只留结果矩阵（解读 / 调研让位）
        lv1 = sources._indicator_lab_card(1)
        self.assertIn('<span class="tag">指标实测</span>', lv1)
        self.assertEqual(lv1.count('td-n">果</td>'), 10)
        self.assertNotIn('td-n">解</td>', lv1)
        self.assertNotIn("调研", lv1)
        # 档 2：全量果 + 解 + 调研
        lv2 = sources._indicator_lab_card(2)
        self.assertEqual(lv2.count('td-n">解</td>'), 10)
        self.assertIn("跨指标 × 跨指数综述", lv2)
        self.assertGreater(len(lv2), len(lv1))

    def test_minimal_push_drops_card(self):
        # 压到最后一档（deep_level=0）时卡片整段让位，主栏目仍在
        out = sources.build_html(self._brief(), **self._kanpan(), max_length=1)
        self.assertNotIn('<span class="tag">指标实测</span>', out)
        self.assertNotIn('id="indicatorLabSection"', out)
        self.assertIn("AI 每日总结", out)
        self.assertIn("作者：八爪 AI", out)


class ScorecardSystemTests(unittest.TestCase):
    """判断信号记分系统（signal_scorecard）：登记 → 结算 → 记分卡 → 复盘行。

    借鉴 TradingAgents / ai-hedge-fund 的「信号 {sig, conf} → 回测记分」闭环。
    """

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._old = os.environ.get("SIGNAL_SCORECARD_PATH")
        os.environ["SIGNAL_SCORECARD_PATH"] = os.path.join(self._tmp.name, "score.json")

    def tearDown(self):
        if self._old is None:
            os.environ.pop("SIGNAL_SCORECARD_PATH", None)
        else:
            os.environ["SIGNAL_SCORECARD_PATH"] = self._old
        self._tmp.cleanup()

    def test_record_resolve_roundtrip_and_idempotent(self):
        import signal_scorecard
        entry = {"section": "AI 看盘", "key": "A股", "label": "A股看盘 偏多",
                 "direction": 1, "market": "ashare", "horizon_days": 1,
                 "confidence": "高"}
        self.assertEqual(signal_scorecard.record([entry], as_of="2026-12-10"), 1)
        self.assertEqual(signal_scorecard.record([entry], as_of="2026-12-10"), 0)  # 幂等
        self.assertEqual(signal_scorecard.record(
            [{"section": "AI 看盘", "key": "x", "direction": 0, "market": "ashare"}],
            as_of="2026-12-10"), 0)  # 中性不登记
        # 未到期不结算；到期后用当日指数涨跌结算
        self.assertEqual(
            signal_scorecard.resolve({"ashare": 1.2}, as_of="2026-12-10")["resolved"], 0)
        stats = signal_scorecard.resolve({"ashare": 1.2}, as_of="2026-12-11")
        self.assertEqual((stats["resolved"], stats["hit"]), (1, 1))
        sc = signal_scorecard.scorecard()
        self.assertEqual(sc["hits"], 1)
        self.assertEqual(sc["hit_rate"], 100)
        self.assertIn("命中 1", signal_scorecard.review_line(as_of="2026-12-11"))

    def test_flat_excluded_and_missing_market_stays_pending(self):
        import signal_scorecard
        signal_scorecard.record([
            {"section": "AI 看盘", "key": "港股", "direction": -1,
             "market": "hk", "horizon_days": 1},
            {"section": "AI 看盘", "key": "美股", "direction": 1,
             "market": "us", "horizon_days": 1},
        ], as_of="2026-12-10")
        # 缺市场数据 → 保持 pending（下次再结算）
        self.assertEqual(
            signal_scorecard.resolve({"ashare": 0.0}, as_of="2026-12-11")["resolved"], 0)
        # hk 波动 < 平盘阈值 → 平盘；us 反向 → 未命中
        stats = signal_scorecard.resolve({"hk": 0.01, "us": -2.0}, as_of="2026-12-11")
        self.assertEqual((stats["resolved"], stats["flat"], stats["miss"]), (2, 1, 1))
        sc = signal_scorecard.scorecard()
        self.assertEqual(sc["hits"] + sc["misses"], 1)  # 平盘不进命中率分母
        self.assertEqual(sc["hit_rate"], 0)

    def test_scorecard_entries_shape_from_demo_brief(self):
        brief = {name: sources._demo_items(name)[:3] for name in sources.SOURCES}
        review = sources.analyze_ashare(market=sources._ASHARE_SNAPSHOT)
        entries = sources.scorecard_entries(brief, review=review)
        self.assertTrue(entries)
        for entry in entries:
            for field in ("section", "key", "label", "direction", "market",
                          "horizon_days", "confidence", "proxy"):
                self.assertIn(field, entry)
            self.assertIn(entry["direction"], (1, -1))
        sections = {entry["section"] for entry in entries}
        self.assertIn("AI 看盘", sections)
        for entry in entries:
            if entry["section"] in ("AI 板块机会", "大 V 分析"):
                self.assertTrue(entry["proxy"], entry)  # 宽基代理必须显式标注


class BriefEnhancementTests(unittest.TestCase):
    """开篇增强：大纲先行 / 置信度 / 昨日差异 / 证伪信号（STORM + FinRobot）。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._old = os.environ.get("BRIEF_HISTORY_PATH")
        os.environ["BRIEF_HISTORY_PATH"] = os.path.join(self._tmp.name, "history.json")

    def tearDown(self):
        if self._old is None:
            os.environ.pop("BRIEF_HISTORY_PATH", None)
        else:
            os.environ["BRIEF_HISTORY_PATH"] = self._old
        self._tmp.cleanup()

    def _brief(self):
        return {name: sources._demo_items(name)[:3] for name in sources.SOURCES}

    def test_outline_confidence_falsifiers(self):
        ana = sources.analyze_brief(self._brief())
        labels = [entry["label"] for entry in ana["outline"]]
        self.assertEqual(labels, ["情绪", "板块", "政策", "大V", "热力"])
        for entry in ana["outline"]:
            self.assertTrue(entry["line"])
        self.assertIn(ana["confidence"], ("高", "中", "低"))
        self.assertTrue(ana["falsifiers"]["text"].startswith("证伪"))
        self.assertIsNone(ana["changes"])  # 无历史 → 不猜

    def test_changes_appear_after_history_written(self):
        ana = sources.analyze_brief(self._brief())
        flipped = "偏空" if ana["bias"] != "偏空" else "偏多"
        ok = sources.write_brief_history({"bias": flipped, "bull": 1, "bear": 99,
                                          "sectors": ["旧板块"],
                                          "top_themes": [("旧板块", 3, 9)]})
        self.assertTrue(ok)
        ana2 = sources.analyze_brief(self._brief())
        self.assertIsNotNone(ana2["changes"])
        self.assertIn(flipped, ana2["changes"]["text"])

    def test_sector_entry_expires_and_track_shape(self):
        ana = sources.analyze_brief(self._brief())
        self.assertTrue(ana["opportunity_sectors"] or ana["pressure_sectors"])
        for entry in ana["opportunity_sectors"] + ana["pressure_sectors"]:
            self.assertRegex(entry["expires"], r"^\d{4}-\d{2}-\d{2}$")
            track = entry["track"]
            self.assertTrue(track is None or
                            all(key in track for key in ("n", "hits", "rate")))
            self.assertIn(entry["trend"], (None, "↑", "→", "↓"))


class EvidenceDebateClusterTests(unittest.TestCase):
    """证据角标 / 多空辩论 / 聚类去重 / 分层与多样性（FinRobot + GPT-Researcher）。"""

    def test_evidence_badge_link_and_plain(self):
        linked = sources.evidence_badge("https://example.com/a", "路透")
        self.assertIn('href="https://example.com/a"', linked)
        self.assertIn("[路透]", linked)
        plain = sources.evidence_badge("", "路透")
        self.assertEqual(plain, "[路透]")
        self.assertNotIn("href", plain)

    def test_compose_debate_keeps_bounds_and_judge(self):
        debate = sources.compose_debate(["多1", "多2", "多3", "多4"], ["空1"], "裁决：中性")
        self.assertEqual(len(debate["bull"]), 3)
        self.assertEqual(debate["bear"], ["空1"])
        self.assertEqual(debate["judge"], "裁决：中性")

    def test_policy_has_debate_counter_and_boundary_shape(self):
        brief = {name: sources._demo_items(name)[:3] for name in sources.SOURCES}
        policy = sources.analyze_policy(brief)
        self.assertTrue(policy["debate"]["judge"])
        self.assertIsInstance(policy["counter"], list)
        for counter in policy["counter"]:
            self.assertTrue(counter["text"].startswith("反方"))
        self.assertIsInstance(policy["boundary"], list)
        for boundary in policy["boundary"]:
            self.assertIn("near", boundary)

    def test_cluster_news_items_merges_similar_titles(self):
        items = [
            {"title": "美联储如期降息25个基点", "source": "A", "url": "https://a/1"},
            {"title": "美联储如期降息 25 个基点", "source": "B", "url": "https://b/1"},
            {"title": "黄金期货创三个月新高", "source": "A", "url": "https://a/2"},
        ]
        clustered = sources.cluster_news_items(items)
        self.assertEqual(len(clustered), 2)
        self.assertEqual(clustered[0]["cluster_size"], 2)
        self.assertEqual(len(clustered[0]["cluster_sources"]), 2)

    def test_news_layer_and_diversity_note(self):
        self.assertEqual(sources.news_layer("https://www.xueqiu.com/123", ""), "社区")
        self.assertEqual(sources.news_layer("https://random-blog.example.com/x", ""), "媒体")
        same = [{"url": "https://site-a.com/1", "title": "t1"},
                {"url": "https://site-a.com/2", "title": "t2"},
                {"url": "https://site-a.com/3", "title": "t3"},
                {"url": "https://site-a.com/4", "title": "t4"},
                {"url": "https://site-b.com/5", "title": "t5"}]
        note = sources.news_diversity_note(same)
        self.assertIn("site-a.com", note)
        self.assertEqual(sources.news_diversity_note(same[:2]), "")

    def test_review_line_renders_in_brief_card(self):
        brief = {name: sources._demo_items(name)[:2] for name in sources.SOURCES}
        out = sources.build_html(
            brief, review_line="复盘：昨日 3 项判断命中 2", radar={},
            review=sources.analyze_ashare(market=sources._ASHARE_SNAPSHOT),
            hk_review=sources.analyze_hk(market=sources._HK_SNAPSHOT),
            us_review=sources.analyze_us(market=sources._US_SNAPSHOT))
        self.assertIn("复盘：昨日 3 项判断命中 2", out)
        self.assertIn("置信", out)
        self.assertIn("证伪", out)


class QualityMetricsTests(unittest.TestCase):
    """输出质量指标回归（FinRpt 11 指标的本地子集）：数值密度 / 引用覆盖 / 独立源数。"""

    def test_numeric_ratio_and_evidence_coverage(self):
        brief = {name: sources._demo_items(name)[:3] for name in sources.SOURCES}
        hm = sources.analyze_keyword_heatmap(brief)
        self.assertGreaterEqual(hm["numeric_ratio"], 0.0)
        self.assertLessEqual(hm["numeric_ratio"], 1.0)
        for kw in hm["keywords"]:
            numeric = kw.get("numeric")
            self.assertTrue(numeric is None or 0.0 <= numeric <= 1.0)
            for ev in kw.get("evidence") or []:
                self.assertTrue(ev.get("source"))   # 引用覆盖：每条证据可溯源
                self.assertIn("url", ev)            # URL 可为空，但字段必须在
        ana = sources.analyze_brief(brief)
        if ana["top_themes"]:
            self.assertGreaterEqual(ana["top_themes"][0][1], 1)  # 独立源计数 ≥1
        for entry in ana["opportunity_sectors"]:
            self.assertGreaterEqual(entry["sources"], 1)
            for ev in entry["evidence"]:
                self.assertTrue(ev.get("source"))


class HithinkCoverageTest(_HeatmapOn, unittest.TestCase):
    """同花顺数据覆盖审查落地（docs/hithink_coverage.md）：
    看盘维度③ 涨停池尾注与兜底、热力图「市场热度」渲染与无 key 降级。"""

    def setUp(self):
        super().setUp()
        # 清同花顺扩展缓存：夹具结果不能跨用例串味（与雷达缓存同款的隔离手法）
        sources._HITHINK_CACHE.update(
            {"stats_at": 0.0, "stats_done": False, "stats": None,
             "hot_at": 0.0, "hot_done": False, "hot": None,
             "val_at": 0.0, "val_done": False, "val": None,
             "ano_at": 0.0, "ano_done": False, "ano": None,
             "dt_at": 0.0, "dt_done": False, "dt": None})

    def tearDown(self):
        sources._HITHINK_CACHE.update(
            {"stats_at": 0.0, "stats_done": False, "stats": None,
             "hot_at": 0.0, "hot_done": False, "hot": None,
             "val_at": 0.0, "val_done": False, "val": None,
             "ano_at": 0.0, "ano_done": False, "ano": None,
             "dt_at": 0.0, "dt_done": False, "dt": None})
        super().tearDown()

    # ---------- 看盘 breadth × limit_stats ----------
    def test_breadth_tail_with_limit_stats(self):
        ls = {"ok": True, "up": 62, "down": 5, "broken": 12, "max_streak": 5,
              "reasons": [{"reason": "存储芯片", "count": 12},
                          {"reason": "机器人", "count": 9}],
              "partial": False}
        text = sources._compose_ashare_breadth(
            {"up_text": "3200", "limit_up": 60, "limit_down": 5}, ls=ls)
        self.assertIn("涨停 60 家", text)             # 东财口径优先
        self.assertIn("同花顺涨停池：最高 5 连板", text)
        self.assertIn("存储芯片 ×12", text)
        self.assertNotIn("首页样本", text)

    def test_breadth_fallback_when_eastmoney_missing(self):
        ls = {"ok": True, "up": 62, "down": 5, "broken": 12, "max_streak": 4,
              "reasons": [{"reason": "AI", "count": 3}], "partial": True}
        text = sources._compose_ashare_breadth(None, ls=ls)
        self.assertIn("涨停 62 家（同花顺实测）", text)   # 实测兜底带来源标注
        self.assertIn("跌停 5 家", text)
        self.assertIn("首页样本", text)                 # partial 如实标注

    def test_breadth_unchanged_without_limit_stats(self):
        text = sources._compose_ashare_breadth(
            {"up_text": "3200", "limit_up": 60, "limit_down": 5})
        self.assertNotIn("同花顺", text)
        self.assertIn("涨停 60 家", text)
        # 无 ls 时缺数文案与既有口径一致
        self.assertEqual(sources._compose_ashare_breadth(None),
                         "涨跌家数盘后口径暂缺，以涨停/跌停与指数方向综合判断。")

    # ---------- 热力图 market_hot ----------
    def _brief(self):
        return {"金十数据": [
            {"title": "半导体板块大涨 5%，多股涨停", "url": ""},
            {"title": "机器人概念继续活跃，板块掀涨停潮", "url": ""},
        ]}

    def _hot_fixture(self):
        return {"stocks": [{"thscode": "603822.SH", "ticker": "603822",
                            "name": "嘉澳环保", "rank": 1, "heat": "1941909",
                            "rank_change": 7, "rank_trend": "up"}],
                "topics": [{"id": "5093", "title": "MiniMax M4 发布：显存压力转给SSD",
                            "url": "https://news.10jqka.com.cn/x",
                            "important_flag": 1, "pinned_flag": 1,
                            "pin_label": "", "propagation_chain": None,
                            "source_created_at": "2026-12-04 10:43:34"}],
                "source": "同花顺金融数据"}

    def test_market_hot_none_without_key(self):
        saved = os.environ.pop("HITHINK_FINANCE_API_KEY", None)
        try:
            self.assertIsNone(sources.analyze_keyword_heatmap(self._brief())["market_hot"])
        finally:
            if saved is not None:
                os.environ["HITHINK_FINANCE_API_KEY"] = saved
        out = sources.build_html(self._brief())
        self.assertNotIn("市场热度", out)              # 无 key 不渲染

    def test_market_hot_render_with_fixtures(self):
        import hithink_feeds
        from unittest import mock
        with mock.patch.dict(os.environ, {"HITHINK_FINANCE_API_KEY": "k"}), \
             mock.patch.object(hithink_feeds, "hot_stocks",
                               return_value={"ok": True, "source": "同花顺金融数据",
                                             "items": self._hot_fixture()["stocks"],
                                             "error": ""}), \
             mock.patch.object(hithink_feeds, "topic_topics",
                               return_value={"ok": True, "source": "同花顺金融数据",
                                             "items": self._hot_fixture()["topics"],
                                             "error": ""}), \
             mock.patch.object(sources, "_hithink_pv", return_value=None), \
             mock.patch.object(sources, "_hithink_limit_stats", return_value=None), \
             mock.patch.object(sources, "_hithink_anomaly", return_value=None), \
             mock.patch.object(sources, "_hithink_valuation", return_value=None), \
             mock.patch.object(sources, "_hithink_dragon_tiger", return_value=None):
            heatmap = sources.analyze_keyword_heatmap(self._brief())
            out = sources.build_html(self._brief())
        mh = heatmap["market_hot"]
        self.assertEqual(len(mh["stocks"]), 1)
        self.assertEqual(len(mh["topics"]), 1)
        self.assertIn("市场热度", out)
        self.assertIn("嘉澳环保↑", out)                # 趋势箭头
        self.assertIn("（同花顺热榜）", out)
        self.assertIn("MiniMax M4", out)

    def test_market_hot_single_side_ok(self):
        import hithink_feeds
        from unittest import mock
        with mock.patch.dict(os.environ, {"HITHINK_FINANCE_API_KEY": "k"}), \
             mock.patch.object(hithink_feeds, "hot_stocks",
                               return_value={"ok": False, "source": "同花顺金融数据",
                                             "items": [], "error": "boom"}), \
             mock.patch.object(hithink_feeds, "topic_topics",
                               return_value={"ok": True, "source": "同花顺金融数据",
                                             "items": self._hot_fixture()["topics"],
                                             "error": ""}):
            mh = sources._market_hot()
        self.assertIsNotNone(mh)                       # 单边成功也返回
        self.assertEqual(mh["stocks"], [])
        self.assertEqual(len(mh["topics"]), 1)

    def test_market_hot_both_fail_none(self):
        import hithink_feeds
        from unittest import mock
        with mock.patch.dict(os.environ, {"HITHINK_FINANCE_API_KEY": "k"}), \
             mock.patch.object(hithink_feeds, "hot_stocks",
                               return_value={"ok": False, "error": "x"}), \
             mock.patch.object(hithink_feeds, "topic_topics",
                               return_value={"ok": False, "error": "y"}):
            self.assertIsNone(sources._market_hot())


    # ---------- 估值温度 / 异动解读 / 龙虎榜佐证（2026-12 覆盖审查第二批） ----------
    def test_valuation_point_renders_and_degrades(self):
        from unittest import mock
        fixture = {"ok": True, "source": "同花顺金融数据", "error": "", "items": [
            {"thscode": "600519.SH", "name": "贵州茅台", "pe_ttm": 21.4,
             "pe_mrq": 20.9, "pb_mrq": 7.2, "ps_ttm": 10.3, "pcf_ttm": 19.8},
            {"thscode": "601398.SH", "name": "工商银行", "pe_ttm": 7.1,
             "pe_mrq": 6.9, "pb_mrq": 0.7, "ps_ttm": 3.0, "pcf_ttm": 5.0},
            {"thscode": "600036.SH", "name": "招商银行", "pe_ttm": 9.8,
             "pe_mrq": 9.5, "pb_mrq": 1.1, "ps_ttm": 4.2, "pcf_ttm": 8.1},
        ]}
        with mock.patch.object(sources, "_hithink_valuation", return_value=fixture), \
             mock.patch.object(sources, "_hithink_anomaly", return_value=None), \
             mock.patch.object(sources, "_hithink_pv", return_value=None), \
             mock.patch.object(sources, "_hithink_limit_stats", return_value=None):
            review = sources.analyze_ashare(market=sources._ASHARE_SNAPSHOT)
        text = next(p["text"] for p in review["points"]
                    if p["key"] == "valuation")
        # 中位数纯算术：PE 排序 7.1/9.8/21.4 → 中位 9.8；区间如实；不作高低估结论
        self.assertIn("篮子 3 只", text)
        self.assertIn("PE-TTM 中位 9.8", text)
        self.assertIn("7.1–21.4", text)
        self.assertIn("PB 中位 1.10", text)
        self.assertIn("仅指标不作高低估结论", text)
        # 无 key / 失败 → 缺数文案，维度仍在（标签稳定）
        self.assertIn("暂缺", sources._compose_ashare_valuation(None))
        self.assertIn("暂无有效指标",
                      sources._compose_ashare_valuation(
                          {"ok": True, "items": [{"thscode": "x"}]}))

    def test_breadth_anomaly_tail_and_dedup(self):
        an = {"ok": True, "counts": {"大涨": 12, "大跌": 3,
                                     "快速拉升": 5, "快速下挫": 2}}
        text = sources._compose_ashare_breadth(
            {"up_text": "3200", "limit_up": 60, "limit_down": 5}, an=an)
        self.assertIn("同花顺异动解读：大涨 12 家、大跌 3 家、"
                      "快速拉升 5 家、快速下挫 2 家", text)
        # 无 an 尾注不出现（既有口径不变）
        plain = sources._compose_ashare_breadth(
            {"up_text": "3200", "limit_up": 60, "limit_down": 5})
        self.assertNotIn("异动解读", plain)
        # 失败 / 空计数不渲染
        self.assertNotIn("异动解读", sources._compose_ashare_breadth(
            {"up_text": "3200", "limit_up": 60}, an={"ok": False}))

    def test_dragon_tiger_row_in_sector_card(self):
        from unittest import mock
        fixture = {"ok": True, "source": "同花顺金融数据", "error": "",
                   "trade_date": "2026-12-11", "stock_count": 75, "top": [
            {"name": "多氟多", "net_yi": 17.9, "change_pct": 9.99,
             "reason": "六氟磷酸锂涨价", "range_days": 1},
            {"name": "贵州茅台", "net_yi": 5.0, "change_pct": 2.0,
             "reason": "", "range_days": 3},
        ]}
        brief = {"金十数据": [{"title": "半导体板块大涨，算力需求旺盛", "url": ""}]}
        with mock.patch.object(sources, "_hithink_dragon_tiger", return_value=fixture):
            out = sources.build_html(brief)
        self.assertIn("龙虎榜佐证（同花顺 · 2026-12-11）", out)
        self.assertIn("多氟多 净买 17.9 亿（六氟磷酸锂涨价）", out)
        self.assertIn("贵州茅台 净买 5.0 亿", out)
        # 无 key / 失败 → 整行省略
        with mock.patch.object(sources, "_hithink_dragon_tiger", return_value=None):
            out2 = sources.build_html(brief)
        self.assertNotIn("龙虎榜佐证", out2)


class Jin10SummaryTest(unittest.TestCase):
    """jin10_theme_summaries：标题转文字分主题概括——不贴全文、数字只取自条目。"""

    def _items(self):
        return [
            {"time": "2026-12-13T14:21:23+08:00",
             "content": "黄金价格大涨1.28%，报4520美元/盎司，再创历史新高",
             "url": "https://flash.jin10.com/detail/1", "important": 1},
            {"time": "2026-12-13T13:02:00+08:00",
             "content": "白银同步走高，银价上涨2.05%",
             "url": "https://flash.jin10.com/detail/2"},
            {"time": "2026-12-13T11:40:00+08:00",
             "content": "美联储维持利率不变，鲍威尔称通胀仍处高位，降息预期后移",
             "url": "https://flash.jin10.com/detail/3"},
        ]

    def test_groups_counts_mood_and_latest(self):
        groups = sources.jin10_theme_summaries(self._items())
        by_theme = {g["theme"]: g for g in groups}
        self.assertEqual(by_theme["贵金属"]["count"], 2)
        self.assertEqual(by_theme["美联储"]["count"], 1)
        self.assertTrue(by_theme["贵金属"]["important"])
        self.assertIn("整体偏强", by_theme["贵金属"]["summary"])   # 大涨/上涨/新高计票占优
        self.assertEqual(by_theme["贵金属"]["latest"], "14:21")
        self.assertIn("黄金价格大涨1.28%", by_theme["贵金属"]["summary"])  # 标题转文字进概括
        self.assertIn("白银同步走高", by_theme["贵金属"]["summary"])

    def test_numbers_only_from_items(self):
        import re as _re

        pattern = r"[-+]?\d+(?:\.\d+)?\s*(?:%|％|个基点|亿美元|万亿美元|亿元|美元/桶|美元/盎司|元/吨|万吨|亿吨|点)"
        src_nums = {_re.sub(r"\s+", "", n) for n in _re.findall(
            pattern, " ".join(i["content"] for i in self._items()))}
        for g in sources.jin10_theme_summaries(self._items()):
            for num in _re.findall(pattern, g["summary"]):
                self.assertIn(_re.sub(r"\s+", "", num), src_nums)

    def test_headline_to_text_no_cliche_and_third_sentence_cut(self):
        items = [{"time": "2026-12-13T10:00:00+08:00",
                  "content": "值得注意的是，原油价格单日暴涨5.6%，布伦特原油收于每桶82美元。期货市场同步走强反映供应预期变化。第三句是正文长尾，不进入概括。",
                  "url": "https://flash.jin10.com/detail/9"}]
        [g] = sources.jin10_theme_summaries(items)
        self.assertNotIn("值得注意的是", g["summary"])           # 开头套话清洗
        self.assertIn("原油价格单日暴涨5.6%", g["summary"])      # 标题首句转文字进概括
        self.assertIn("期货市场同步走强", g["summary"])          # 第二句同样进概括
        self.assertNotIn("第三句是正文长尾", g["summary"])        # 第三句长尾不贴全文
        self.assertNotIn("flash.jin10.com", g["summary"])
        self.assertIn("5.6%", g["summary"])                      # 关键数字保留（在标题句内）

    def test_max_themes_cap_and_other_bucket(self):
        items = self._items() + [
            {"time": "2026-12-13T09:00:00+08:00", "content": "周末天气晴好，适合出行", "url": ""}]
        self.assertLessEqual(len(sources.jin10_theme_summaries(items, max_themes=2)), 2)
        full = sources.jin10_theme_summaries(items)
        self.assertIn("其他动态", {g["theme"] for g in full})


class Jin10CardTest(_HeatmapOn, unittest.TestCase):
    """「金十快讯」主题速览卡（jin10 参数）：无报告省略、无链接、标题转文字分主题概括、位置。"""

    def _brief(self):
        return {"金十数据": [{"title": "半导体板块大涨", "url": ""}]}

    def _jin10(self, **over):
        report = {
            "ok": True, "source": "金十数据", "via": "mcp", "n": 3,
            "has_more": True, "as_of": "2026-12-13T14:21:23+08:00", "error": "",
            "items": [
                {"time": "2026-12-13T14:21:23+08:00",
                 "content": "【中国铁建电池包批量下线】金十数据12月13日讯，测试正文内容。",
                 "url": "https://flash.jin10.com/detail/20261213142123490800",
                 "important": 1, "source": "人民财讯"},
                {"time": "2026-12-13 14:06:50", "content": "第二条快讯", "url": ""},
                {"time": "2026-12-13T13:58:38+08:00", "content": "第三条快讯",
                 "url": "https://flash.jin10.com/detail/3"},
            ],
        }
        report.update(over)
        return report

    def test_no_report_omitted(self):
        out = sources.build_html(self._brief(), jin10=None, max_length=100000)
        self.assertNotIn('<span class="tag">金十快讯</span>', out)
        out = sources.build_html(self._brief(), jin10={"ok": False, "items": []},
                                 max_length=100000)
        self.assertNotIn('<span class="tag">金十快讯</span>', out)

    def test_no_links_headline_to_text(self):
        """改版口徑：卡片只給分主題概括——標題轉文字進概括、不貼全文、不掛原文鏈接、不標星、不帶來源尾巴。"""
        out = sources.build_html(self._brief(), jin10=self._jin10(),
                                 max_length=100000)
        seg = self._jin10_seg(out)
        self.assertIn('<span class="tag">金十快讯</span>', seg)
        self.assertIn("3 条", seg)
        self.assertIn("截至 14:21", seg)
        self.assertNotIn("flash.jin10.com", seg)        # 不掛原文鏈接
        self.assertNotIn("<a href", seg)
        self.assertIn("测试正文内容", seg)             # 標題清洗後轉文字進概括
        self.assertNotIn("中国铁建电池包批量下线", seg)
        self.assertNotIn("金十数据12月13日讯", seg)        # 訊頭不進概括
        self.assertIn("第二条快讯", seg)                  # 無標題條目取正文首句
        self.assertNotIn("<b>★</b>", seg)                 # 不標星，重要性寫進概括句
        self.assertNotIn("人民财讯", seg)                 # 不顯示來源尾巴
        self.assertIn("其他动态", seg)                    # 無主題命中歸「其他動態」
        self.assertIn("里面有重要消息", seg)              # important 條目並入概括

    def test_fallback_still_no_links_no_star(self):
        items = [{"time": "2026-12-13 14:21:23", "content": "公开快讯条",
                  "url": "https://flash.jin10.com/detail/9"}]
        out = sources.build_html(self._brief(),
                                 jin10=self._jin10(via="newest", items=items, n=1),
                                 max_length=100000)
        seg = self._jin10_seg(out)
        self.assertIn('<span class="tag">金十快讯</span>', seg)
        self.assertNotIn("来源 公开快讯", seg)
        self.assertNotIn("flash.jin10.com", seg)
        self.assertNotIn("<b>★</b>", seg)
        self.assertIn("公开快讯条", seg)               # 兜底條目標題同樣轉文字

    def test_position_after_heatmap_before_news(self):
        # 信息验证层：金十在复盘层（热力图）之后、全网快讯之前。
        original = sources.NEWS_CARD_ENABLED
        sources.NEWS_CARD_ENABLED = True
        try:
            out = sources.build_html(self._brief(), jin10=self._jin10(),
                                     max_length=100000)
        finally:
            sources.NEWS_CARD_ENABLED = original
        j_pos = out.index('<span class="tag">金十快讯</span>')
        h_pos = out.index('<span class="tag">AI 情绪热力图</span>')
        self.assertLess(h_pos, j_pos)                 # 金十在热力图之后
        self.assertLess(j_pos, out.index('<span class="tag">全网快讯</span>'))

    @staticmethod
    def _jin10_seg(text: str) -> str:
        """只取金十快讯卡片段（.ev 行样式被其他卡共用，不能全文计数）。"""
        start = text.index('<span class="tag">金十快讯</span>')
        nxt = text.find('<div class="card', start)
        return text[start:nxt] if nxt >= 0 else text[start:]

    def test_theme_row_cap_by_level(self):
        # 主题数随容量档收敛：深度档最多 6 个主题行，摘要档（容量极小）最多 2 行
        contents = [
            "美联储利率决议维持不变，鲍威尔称通胀仍处高位",
            "黄金价格上涨，白银同步走高",
            "英伟达芯片订单暴增，半导体景气继续上行",
            "AI 大模型新版本发布，算力需求进一步扩大",
            "伊朗局势再度升级，霍尔木兹海峡航运受阻",
            "诺和诺德减肥药临床三期数据公布",
            "楼市销售回暖，房价企稳迹象出现",
            "零售消费增长，电商平台大促开启",
        ]
        items = [{"time": f"2026-12-13T{8 + i:02d}:00:00+08:00",
                  "content": c, "url": f"https://flash.jin10.com/detail/{i}"}
                 for i, c in enumerate(contents)]
        out = sources.build_html(self._brief(),
                                 jin10=self._jin10(items=items, n=len(items)),
                                 max_length=100000)
        seg = self._jin10_seg(out)
        self.assertLessEqual(seg.count('class="jin10-sum"'), 6)
        self.assertIn("半导体", seg)                      # 入选主题有代表即可（同票按最新排序截断）
        self.assertIn("英伟达芯片订单暴增", seg)     # 標題轉文字進概括（入選組）
        self.assertNotIn("flash.jin10.com", seg)
        # 摘要档（容量极小）收敛到 2 个主题行
        small = sources.build_html(self._brief(),
                                   jin10=self._jin10(items=items, n=len(items)),
                                   max_length=4000)
        self.assertLessEqual(self._jin10_seg(small).count('class="jin10-sum"'), 2)


class AhCardTest(unittest.TestCase):
    """「A+H 溢价看板」卡（ah 参数）：无报告整卡省略、行数据与缺数行渲染、位置在看盘之后。"""

    def _brief(self):
        return {"金十数据": [{"title": "半导体板块大涨，算力需求旺盛", "url": ""}]}

    def _ah(self):
        return {
            "ok": True, "column": "A+H 溢价看板", "as_of": "2026-12-12",
            "rows": [
                {"name": "工商银行", "a_code": "601398.SH", "h_code": "01398.HK",
                 "a": 6.05, "a_pct": 1.2, "h": 5.02, "h_pct": -0.4,
                 "h_cny": 4.62, "premium": 30.9, "premium_prev": 28.7,
                 "premium_delta": 2.2},
                {"name": "中国平安", "a_code": "601318.SH", "h_code": "02318.HK",
                 "a": 52.1, "a_pct": -0.5, "h": 44.3, "h_pct": 0.3,
                 "h_cny": None, "premium": None, "premium_prev": None,
                 "premium_delta": None},
            ],
            "stats": {"n": 2, "pairs_total": 30, "missing": 28,
                      "missing_a": 0, "missing_h": 28, "median": 30.9},
            "fx": {"rate": 0.92, "label": "港币兑人民币中间价"},
            "sources": {"a": "同花顺金融数据", "h": "东方财富", "fx": "东方财富汇率"},
            "missing_names": ["中国银行"],
            "error": "", "disclaimer": "仅作观察，不构成投资建议。",
        }

    def test_no_ah_no_card(self):
        out = sources.build_html(self._brief())
        self.assertNotIn("A+H 溢价看板", out)
        # 空行报告同样省略
        out2 = sources.build_html(self._brief(), ah={"ok": False, "rows": []})
        self.assertNotIn("A+H 溢价看板", out2)

    def test_card_renders_rows_and_missing(self):
        out = sources.build_html(self._brief(), ah=self._ah())
        self.assertIn("A+H 溢价看板", out)
        self.assertIn("30 对 · 有行情 2", out)
        self.assertIn("溢价中位 30.9%", out)
        self.assertIn("汇率 0.92", out)
        self.assertIn("工商银行", out)
        self.assertIn("溢价 +30.90%", out)
        self.assertIn("（+2.20）", out)          # 日变化
        self.assertIn("中国平安", out)
        self.assertIn("溢价 —", out)             # 无汇率不编数
        self.assertIn("缺数", out)
        self.assertIn("28 对无双边行情", out)
        self.assertIn("H 侧缺 28", out)

    def test_card_after_kanpan(self):
        out = sources.build_html(self._brief(), ah=self._ah())
        self.assertLess(out.index("AI 看盘"), out.index("A+H 溢价看板"))

    def test_fx_missing_shows_placeholder(self):
        ah = self._ah()
        ah["fx"] = None
        out = sources.build_html(self._brief(), ah=ah)
        self.assertIn("汇率暂缺", out)
        self.assertNotIn("汇率 0.92", out)


class SinaAhCardTest(_HeatmapOn, unittest.TestCase):
    """新浪财经 · A+H 量价卡（替换原 hq 重要指标卡）：周期档位、缺失、省略、位置。"""

    MCP = {
        "ok": True, "via": "mcp", "n": 8, "pulled_at": "10:10",
        "errors": {}, "error": "",
        "ah_vp": {"n_pairs": 2, "periods": ["week", "month", "quarter"],
                  "errors": [], "pairs": [
            {"name": "工商银行",
             "a": {"symbol": "sh601398", "as_of": "2026-12-11",
                   "week": {"pct": 1.2, "vol_pct": -5.3},
                   "month": {"pct": 3.1, "vol_pct": 2.0},
                   "quarter": {"pct": -0.4, "vol_pct": -8.1}},
             "h": {"symbol": "01398", "as_of": "2026-12-11",
                   "week": {"pct": 0.8, "vol_pct": -2.1},
                   "month": {"pct": 2.4, "vol_pct": 1.0},
                   "quarter": {"pct": 1.1, "vol_pct": -3.5}}},
            {"name": "中国银行",
             "a": {"symbol": "sh601988", "as_of": "2026-12-11",
                   "week": {"pct": -0.5, "vol_pct": 1.2},
                   "month": {"pct": 1.0, "vol_pct": -0.3},
                   "quarter": {"pct": 2.2, "vol_pct": 4.4}},
             "h": {"symbol": "03988", "as_of": "2026-12-11",
                   "week": None,
                   "month": {"pct": 0.9, "vol_pct": 0.4},
                   "quarter": {"pct": 1.5, "vol_pct": -2.0}}},
        ]},
    }

    def _render(self, **kwargs):
        kwargs.setdefault("max_length", 100000)
        return sources.build_html({"金十数据": [{"title": "x", "url": ""}]},
                                  **kwargs)

    def test_full_rows_both_sides(self):
        out = self._render(sina_mcp=self.MCP)
        self.assertIn("新浪财经 · A+H 量价", out)
        self.assertIn('<table class="sina-ah-push-table"', out)
        self.assertIn("<b>工商银行·A</b>", out)
        self.assertIn("周 +1.20% / -5.30%", out)
        self.assertIn("月 +3.10% / +2.00%", out)
        self.assertIn("季 -0.40% / -8.10%", out)
        self.assertIn('aria-label="工商银行·H"', out)
        self.assertNotIn("<b>工商银行·H</b>", out)
        self.assertIn("周 +0.80% / -2.10%", out)
        self.assertIn("月 +2.40% / +1.00%", out)
        self.assertIn("季 +1.10% / -3.50%", out)
        self.assertIn("<b>中国银行·A</b>", out)
        # 单周期缺失 → 明确缺数（不补零）；H 侧仍保留月季。
        h = out.split('<tbody data-pair="中国银行">', 1)[1].split('</tbody>', 1)[0]
        self.assertIn('aria-label="中国银行·H"', h)
        self.assertNotIn("<b>中国银行·H</b>", h)
        self.assertIn("周缺数", h)
        self.assertIn("月 +0.90% / +0.40%", h)
        self.assertIn("季 +1.50% / -2.00%", h)
        self.assertIn("2 对", out)
        self.assertIn("拉取 10:10", out)

    def test_level_gates_periods(self):
        # 档位由容量收敛决定（超长才降档）：动态定位 L0/L1/L2 的 cap。
        # L0：cap 极小 → 周与逐对 AI 必保；月/季可收敛。
        lvl0 = self._render(sina_mcp=self.MCP, max_length=1)
        seg = lvl0[lvl0.index("新浪财经 · A+H 量价"):]
        first_pair = seg.split('<tbody data-pair="工商银行">', 1)[1].split('</tbody>', 1)[0]
        self.assertIn("周 +1.20%", first_pair)
        self.assertIn("AI 周解读", first_pair)
        self.assertNotIn("月 +3.10%", seg)
        self.assertNotIn("季 -0.40%", seg)
        # L2：cap 足够 → 周/月/季全出。
        lvl2 = self._render(sina_mcp=self.MCP, max_length=10 ** 6)
        self.assertIn("周 +1.20%", lvl2)
        self.assertIn("月 +3.10%", lvl2)
        # L1：cap = len(L2)-1 → L2 放不下、L1 必放得下（L1 比 L2 只少季）。
        lvl1 = self._render(sina_mcp=self.MCP, max_length=len(lvl2) - 1)
        self.assertIn("周 +1.20%", lvl1)
        self.assertIn("月 +3.10%", lvl1)
        self.assertNotIn("季 -0.40%", lvl1)

    def test_omitted_when_bad(self):
        for bad in (None, {}, {"ok": False}, {"ok": True},
                    {"ok": True, "ah_vp": {"pairs": []}}):
            self.assertNotIn("新浪财经 · A+H 量价",
                             self._render(sina_mcp=bad))

    def test_position_last_after_heatmap_and_no_hq_card(self):
        # 量价 30 对压到全文最后作数据附录：在热力图之后（旧「热力图之前」口径已变更）。
        out = self._render(sina_mcp=self.MCP)
        self.assertLess(out.index("AI 情绪热力图"),
                        out.index("新浪财经 · A+H 量价"))
        # 原 hq「重要指标」12 项卡已下线
        self.assertNotIn("重要指标", out)


class SinaMcpCardTest(_HeatmapOn, unittest.TestCase):
    """新浪财经 · 市场透视卡（MCP 七组）：渲染、档位、省略、位置。"""

    MCP = {
        "ok": True, "via": "mcp", "n": 7, "pulled_at": "17:05",
        "errors": {}, "error": "",
        "cn_breadth": {"date": "2026-12-11", "time": "15:01:05", "up": 2959,
                       "flat": 186, "down": 2511, "total": 5656,
                       "up_extreme": 42, "down_extreme": 7},
        "us_breadth": {"rise": 2803, "ping": 868, "fall": 2939,
                       "up_extreme": 203, "down_extreme": 251,
                       "time": "Dec 11 07:09PM EST"},
        "cn_hot": [{"name": "九阳股份", "symbol": "sz002242", "pv": 4346,
                    "title": "下周一停牌"},
                   {"name": "中际旭创", "symbol": "sz300308", "pv": 4150}],
        "hk_hot": [{"name": "MINIMAX-W", "symbol": "00100", "pct": 22.103},
                   {"name": "腾讯控股", "symbol": "00700", "pct": -0.6296}],
        "events": {"date": "2026-12-12",
                   "items": [{"name": "*ST南置", "title": "停复牌",
                              "symbol": "sz002305"},
                             {"name": "晶华微", "title": "停复牌",
                              "symbol": "sh688130"}]},
        "rating": {"symbol": "sz000002",
                   "years": [{"year": "2025", "level": "C",
                              "descrip": "合格"},
                             {"year": "2024", "level": "B",
                              "descrip": "良好"}]},
        "us_flow": {"symbol": "AAPL", "date": "2026-12-11",
                    "amount": 4696212623.174, "net": 91615834.3163,
                    "transcnt": 423817},
    }

    def _render(self, **kwargs):
        kwargs.setdefault("max_length", 100000)
        return sources.build_html({"金十数据": [{"title": "x", "url": ""}]},
                                  **kwargs)

    def test_full_groups(self):
        out = self._render(sina_mcp=self.MCP)
        self.assertIn("新浪财经 · 市场透视", out)
        self.assertIn("<b>A股涨跌</b> 上涨2959 · 平盘186 · 下跌2511"
                      "（共5656 · 2026-12-11）", out)
        self.assertIn("≥10%区间42家 / ≤-10%区间7家", out)
        self.assertIn("<b>美股涨跌</b> 涨2803 · 平868 · 跌2939"
                      "（Dec 11 07:09PM EST）", out)
        self.assertIn("<b>A股热搜·热度</b> 九阳股份 4346 · 中际旭创 4150", out)
        self.assertIn("<b>港股热度</b> MINIMAX-W ↑ +22.10% · "
                      "腾讯控股 ↓ -0.63%", out)
        self.assertIn("<b>重大事项</b> 2026-12-12：*ST南置 停复牌 · "
                      "晶华微 停复牌", out)
        self.assertIn("<b>信披考评</b> sz000002 2025 C合格 · 2024 B良好", out)
        # 金额：成交额不带符号、净流入带符号
        self.assertIn("<b>美股资金</b> AAPL 成交额46.96亿 · "
                      "净流入+9161.58万 · 42.4万笔（2026-12-11）", out)
        self.assertNotIn("成交额+46.96亿", out)
        self.assertIn("7 项", out)
        self.assertIn("拉取 17:05", out)

    def test_negative_net_signed(self):
        mcp = dict(self.MCP)
        mcp["us_flow"] = dict(self.MCP["us_flow"], net=-9333665.695)
        out = self._render(sina_mcp=mcp)
        self.assertIn("净流入-933.37万", out)

    def test_level0_only_breadth(self):
        out = sources.build_html({"金十数据": [{"title": "x", "url": ""}]},
                                 sina_mcp=self.MCP, max_length=3500)
        self.assertIn("新浪财经 · 市场透视", out)
        seg = out[out.index("新浪财经 · 市场透视"):]
        self.assertIn("上涨2959", seg[:700])
        self.assertNotIn("九阳股份", seg[:700])     # 热榜 level1 才出
        self.assertNotIn("信披考评", seg[:700])     # 考评 level2 才出
        self.assertNotIn("≥10%区间", seg[:700])     # 极端区间 level1 才出

    def test_partial_groups_render(self):
        mcp = {"ok": True, "n": 2, "pulled_at": "17:05",
               "cn_breadth": self.MCP["cn_breadth"],
               "us_flow": self.MCP["us_flow"]}
        out = self._render(sina_mcp=mcp)
        self.assertIn("A股涨跌", out)
        self.assertIn("美股资金", out)
        self.assertNotIn("港股热度", out)

    def test_omitted_when_bad(self):
        for bad in (None, {}, {"ok": False},
                    {"ok": True, "n": 0}):
            self.assertNotIn("新浪财经 · 市场透视",
                             self._render(sina_mcp=bad))

    def test_position_after_heatmap_in_review_layer(self):
        # 复盘层：看盘 → 热力图 → 市场透视（当日市场结构数据归复盘验证，旧「透视在热力图前」已变更）。
        out = self._render(sina_mcp=self.MCP)
        b = out.index("新浪财经 · 市场透视")
        c = out.index("AI 情绪热力图")
        self.assertLess(c, b)


if __name__ == "__main__":
    unittest.main(verbosity=2)
