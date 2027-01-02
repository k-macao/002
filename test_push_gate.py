#!/usr/bin/env python3
"""push_brief.py 推送闸门测试：大盘数据不是最新就不推（退出码 3）；
敏感词残留则退出码 4。

零第三方依赖，直接运行：
    python3 test_push_gate.py

思路：本地假 PushPlus（mock_pushplus.py）接收推送并写“假文件”，
把 sources 的大盘采集与新闻源全部替换为本地注入，验证：
- 大盘数据非最新 → 退出码 3，且假 PushPlus 收不到任何请求（真的没推）；
- 大盘数据最新   → 退出码 0，假文件生成且载荷正确；默认一对一（载荷不带群组编码 topic）；
- SKIP_MARKET_CHECK=1 → 跳过闸门照常推送（测试/应急通道）；
- 违规快讯被 filter_brief 剔除后仍可推送；HTML 残留敏感词 → 退出码 4；
- SKIP_SENSITIVE_CHECK / SENSITIVE_FORCE 与新鲜度闸门同一套环境变量风格。
- 推送分页：正文超单页上限（PUSHPLUS_MAX_CHARS）→ 按卡片边界切 N 页逐页发送，
  每页 ≤ 上限、标题带「第 i/N 页」；单页装得下时只发一次且标题不变。
"""
import json
import os
import tempfile
import unittest

import push_brief
import sources

from test_server import free_port, start_mock


def _demo_brief():
    """18 个源全部用内置演示数据，测试不依赖外网。"""
    return {name: sources._demo_items(name)[:2] for name in sources.SOURCES}


def _injected_freshness(ok: bool):
    """注入 (market, freshness)：market 用内置快照，freshness 按需标最新/非最新。"""
    market = dict(sources._ASHARE_SNAPSHOT)
    freshness = {
        "ok": ok,
        "reason": "测试注入：" + ("大盘数据为最新" if ok else "大盘数据非最新"),
        "market_date": market["date"],
        "source": market["source"],
        "latest_kline_date": market["date"],
        "expected_date": market["date"],
        "checked_at": "2026-08-31 20:00:00",
    }
    return market, freshness


class MarketGateTest(unittest.TestCase):
    def setUp(self):
        self._orig_collect_all = sources.collect_all
        self._orig_collect_market = sources.collect_market_for_push
        self._orig_build_html = sources.build_html
        self._orig_api_url = push_brief.API_URL
        # 推送模式是模块级常量（import 时绑定），测试期内固定为默认的一对一。
        self._orig_topic = push_brief.TOPIC
        push_brief.TOPIC = ""
        sources.collect_all = _demo_brief
        self._tmp = tempfile.TemporaryDirectory()
        self.record_file = os.path.join(self._tmp.name, "pushplus_record.json")
        # 记分系统 / 开篇历史 / 雷达轨迹的账本写进临时目录：不污染仓库与后续用例。
        self._old_state_env = {
            key: os.environ.get(key)
            for key in ("SIGNAL_SCORECARD_PATH", "BRIEF_HISTORY_PATH", "RADAR_HISTORY_PATH")}
        os.environ["SIGNAL_SCORECARD_PATH"] = os.path.join(self._tmp.name, "signal.json")
        os.environ["BRIEF_HISTORY_PATH"] = os.path.join(self._tmp.name, "brief_history.json")
        os.environ["RADAR_HISTORY_PATH"] = os.path.join(self._tmp.name, "radar_history.json")
        os.environ["PUSHPLUS_TOKEN"] = "fake-token-gate"
        os.environ["JIN10"] = "0"               # 闸门用例不带金十取数（离线确定性）
        os.environ["SINA"] = "0"                # 闸门用例不带新浪取数（离线确定性）
        os.environ["OCTOPUS_007_OFFLINE"] = "1"  # 007 原文取数走本地模板，不跨仓跑子进程
        os.environ.pop("SKIP_MARKET_CHECK", None)
        os.environ.pop("MARKET_FRESHNESS_FORCE", None)
        os.environ.pop("SKIP_SENSITIVE_CHECK", None)
        os.environ.pop("SENSITIVE_FORCE", None)
        os.environ.pop("SENSITIVE_LEXICON", None)

    def tearDown(self):
        sources.collect_all = self._orig_collect_all
        sources.collect_market_for_push = self._orig_collect_market
        sources.build_html = self._orig_build_html
        push_brief.API_URL = self._orig_api_url
        push_brief.TOPIC = self._orig_topic
        for key, value in self._old_state_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        self._tmp.cleanup()
        for key in ("PUSHPLUS_TOKEN", "PUSHPLUS_API_URL", "PUSHPLUS_TOPIC",
                    "JIN10",
                    "SINA",
                    "OCTOPUS_007_OFFLINE",
                    "SKIP_MARKET_CHECK", "MARKET_FRESHNESS_FORCE",
                    "SKIP_SENSITIVE_CHECK", "SENSITIVE_FORCE", "SENSITIVE_LEXICON"):
            os.environ.pop(key, None)

    def _push_once(self, fresh: bool) -> int:
        """注入大盘检查结果后执行一次 push_brief.main()，返回退出码。"""
        sources.collect_market_for_push = lambda: _injected_freshness(fresh)
        mock_port = free_port()
        mock = start_mock(mock_port, self.record_file)
        try:
            # API_URL 是模块级常量（import 时绑定），须直接改属性而非环境变量。
            push_brief.API_URL = f"http://127.0.0.1:{mock_port}/send"
            return push_brief.main()
        finally:
            mock.terminate()
            mock.wait(timeout=5)

    def test_stale_market_blocks_push(self):
        # 大盘数据非最新 → 退出码 3，且不发出任何推送请求（假文件不应生成）。
        rc = self._push_once(fresh=False)
        self.assertEqual(rc, 3)
        self.assertFalse(os.path.exists(self.record_file),
                         "大盘数据非最新时不应发出推送")

    def test_fresh_market_pushes(self):
        # 大盘数据最新 → 正常推送：假文件生成且载荷正确。
        rc = self._push_once(fresh=True)
        self.assertEqual(rc, 0)
        self.assertTrue(os.path.exists(self.record_file), "推送似乎没有发出")
        with open(self.record_file, encoding="utf-8") as f:
            payload = json.load(f)["payload"]
        self.assertEqual(payload["token"], "fake-token-gate")
        # 默认一对一推送：载荷不带群组编码。
        self.assertNotIn("topic", payload)
        self.assertIn("八爪", payload["title"])
        # 推送标题与 push_brief.PUSH_TITLE 共用常量一致（两条推送链路不跑偏）。
        self.assertEqual(payload["title"], push_brief.PUSH_TITLE)
        self.assertIn("AI 看盘", payload["content"])  # 看盘板块随简报一同推送
        self.assertIn("AI 板块机会", payload["content"])  # 板块机会清单随简报一同推送
        # 推送必须带 007 全市场简报风险段原文，而不是 PR #138 抄错的另一栏模板。
        self.assertIn('id="aiRiskPoints"', payload["content"])
        self.assertIn("研报 AI 风险点提示", payload["content"])
        self.assertNotIn("先把防线划清楚", payload["content"])

    def test_skip_market_check_bypasses_gate(self):
        # SKIP_MARKET_CHECK=1（测试/应急）→ 即便非最新也照常推送。
        os.environ["SKIP_MARKET_CHECK"] = "1"
        rc = self._push_once(fresh=False)
        self.assertEqual(rc, 0)
        self.assertTrue(os.path.exists(self.record_file))

    def test_sensitive_item_dropped_then_push(self):
        # 单条违规快讯被剔除后，其余干净内容照常推送，正文不再出现该标题。
        def brief_with_hit():
            data = _demo_brief()
            data["金十数据"] = (
                [{"title": "推荐网络赌场开户送彩金", "url": "https://bad.example"}]
                + data["金十数据"]
            )
            return data
        sources.collect_all = brief_with_hit
        rc = self._push_once(fresh=True)
        self.assertEqual(rc, 0)
        self.assertTrue(os.path.exists(self.record_file))
        with open(self.record_file, encoding="utf-8") as f:
            payload = json.load(f)["payload"]
        self.assertNotIn("网络赌场", payload["content"])
        self.assertNotIn("开户送彩金", payload["content"])

    def test_sensitive_remaining_blocks_push(self):
        # 渲染后的 HTML 仍残留敏感词 → 退出码 4，不发出推送。
        orig = sources.build_html

        def poisoned(*args, **kwargs):
            return orig(*args, **kwargs) + "<p>颠覆国家政权</p>"

        sources.build_html = poisoned
        rc = self._push_once(fresh=True)
        self.assertEqual(rc, 4)
        self.assertFalse(os.path.exists(self.record_file),
                         "敏感词残留时不应发出推送")

    def test_sensitive_force_block(self):
        os.environ["SENSITIVE_FORCE"] = "block"
        rc = self._push_once(fresh=True)
        self.assertEqual(rc, 4)
        self.assertFalse(os.path.exists(self.record_file))

    def test_skip_sensitive_check_bypasses_gate(self):
        os.environ["SKIP_SENSITIVE_CHECK"] = "1"
        orig = sources.build_html

        def poisoned(*args, **kwargs):
            return orig(*args, **kwargs) + "<p>网络赌场</p>"

        sources.build_html = poisoned
        rc = self._push_once(fresh=True)
        self.assertEqual(rc, 0)
        self.assertTrue(os.path.exists(self.record_file))


class _FakeResponse:
    """替身 urlopen 的返回体：main() 只用 ``with ... as r: json.loads(r.read())``。"""

    def __init__(self, payload):
        self._data = json.dumps(payload).encode("utf-8")

    def read(self):
        return self._data

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class PaginationTest(unittest.TestCase):
    """推送分页：超上限按卡片边界切页逐页发送，单页时行为逐字节不变。"""

    def setUp(self):
        self._orig_collect_all = sources.collect_all
        self._orig_collect_market = sources.collect_market_for_push
        self._orig_build_html = sources.build_html
        self._orig_topic = push_brief.TOPIC
        push_brief.TOPIC = ""
        sources.collect_all = _demo_brief
        self._tmp = tempfile.TemporaryDirectory()
        self._old_state_env = {
            key: os.environ.get(key)
            for key in ("SIGNAL_SCORECARD_PATH", "BRIEF_HISTORY_PATH", "RADAR_HISTORY_PATH")}
        os.environ["SIGNAL_SCORECARD_PATH"] = os.path.join(self._tmp.name, "signal.json")
        os.environ["BRIEF_HISTORY_PATH"] = os.path.join(self._tmp.name, "brief_history.json")
        os.environ["RADAR_HISTORY_PATH"] = os.path.join(self._tmp.name, "radar_history.json")
        os.environ["PUSHPLUS_TOKEN"] = "fake-token-page"
        os.environ.pop("PUSHPLUS_MAX_CHARS", None)
        os.environ.pop("PUSH_TIER", None)
        os.environ["AH_PAIRS"] = "0"          # 分页用例不带 A+H 取数（离线确定性）
        os.environ["JIN10"] = "0"              # 分页用例不带金十取数（离线确定性）
        os.environ["SINA"] = "0"               # 分页用例不带新浪取数（离线确定性）
        os.environ["OCTOPUS_007_OFFLINE"] = "1"  # 分页用例不跨仓拉取 007
        for key in ("SKIP_MARKET_CHECK", "MARKET_FRESHNESS_FORCE",
                    "SKIP_SENSITIVE_CHECK", "SENSITIVE_FORCE", "SENSITIVE_LEXICON"):
            os.environ.pop(key, None)
        self.sent: list[dict] = []

    def tearDown(self):
        sources.collect_all = self._orig_collect_all
        sources.collect_market_for_push = self._orig_collect_market
        sources.build_html = self._orig_build_html
        push_brief.TOPIC = self._orig_topic
        for key, value in self._old_state_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        self._tmp.cleanup()
        for key in ("PUSHPLUS_TOKEN", "PUSHPLUS_MAX_CHARS", "PUSH_TIER", "AH_PAIRS",
                    "JIN10",
                    "SINA",
                    "OCTOPUS_007_OFFLINE",
                    "SKIP_MARKET_CHECK", "MARKET_FRESHNESS_FORCE",
                    "SKIP_SENSITIVE_CHECK", "SENSITIVE_FORCE", "SENSITIVE_LEXICON"):
            os.environ.pop(key, None)

    def _run_main(self, fake_urlopen):
        """注入大盘新鲜度 + 替身 urlopen 后执行 main()，返回退出码。"""
        sources.collect_market_for_push = lambda: _injected_freshness(True)
        import unittest.mock as mock
        with mock.patch.object(push_brief, "urlopen", fake_urlopen):
            return push_brief.main()

    def _capture(self):
        def fake_urlopen(request, timeout=None):
            self.sent.append(json.loads(request.data.decode("utf-8")))
            return _FakeResponse({"code": 200, "msg": "ok"})
        return fake_urlopen

    # ---------- 纯函数 ----------
    def test_paginate_single_page_passthrough(self):
        doc = "<style>x</style><div class=\"bg\"><div class=\"card\">a</div></div>"
        self.assertEqual(push_brief.paginate_content(doc, 10_000), [doc])
        self.assertEqual(push_brief.paginate_content("no-marker" * 100, 10), 
                         ["no-marker" * 100])   # 结构不认识 → 保守不切

    def test_paginate_splits_at_card_bounds(self):
        head = '<style>x</style><div class="bg">'
        cards = "".join(f'<div class="card"><div class="hdr">卡{i}</div>{"p" * 700}</div>'
                        for i in range(16))
        doc = head + cards + '<div class="foot">数据仅供参考</div></div>'
        cap = 3000
        pages = push_brief.paginate_content(doc, cap)
        self.assertGreater(len(pages), 1)
        for index, page in enumerate(pages, 1):
            self.assertLessEqual(len(page), cap)
            self.assertTrue(page.startswith(head))
            self.assertTrue(page.endswith("</div>"))
            self.assertIn(f"第 {index}/{len(pages)} 页", page)
        # 不丢字符：剥掉页眉后逐页拼接 == 原 body
        import re
        def strip(page):
            return re.sub(r'<div style="margin:0 0 \d+px.*?</div>', "", page,
                          count=1, flags=re.S)
        rebuilt = "".join(strip(p)[len(head):-len("</div>")] for p in pages)
        self.assertEqual(rebuilt, doc[len(head):-len("</div>")])

    def test_paginate_oversized_block_hard_splits(self):
        head = '<div class="bg">'
        doc = head + '<div class="card">' + "q" * 9000 + "</div></div>"
        pages = push_brief.paginate_content(doc, 3000)
        self.assertGreater(len(pages), 1)
        for page in pages:
            self.assertLessEqual(len(page), 3000)

    # ---------- main() 集成 ----------
    def test_default_single_send_unchanged(self):
        # 默认会员 10 万字口径：演示简报单页装得下 → 只发一次、标题不带页码。
        rc = self._run_main(self._capture())
        self.assertEqual(rc, 0)
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.sent[0]["title"], "八爪 AI·全景分析（对冲组合002）")
        self.assertNotIn("第 1/1 页", self.sent[0]["content"])

    def test_overflow_paginates_each_page_within_cap(self):
        # 把单页上限压到 8,000：演示简报必须切成多页，逐页 ≤ 上限。
        os.environ["PUSHPLUS_MAX_CHARS"] = "8000"
        rc = self._run_main(self._capture())
        self.assertEqual(rc, 0)
        self.assertGreater(len(self.sent), 1)
        total = len(self.sent)
        for index, payload in enumerate(self.sent, 1):
            self.assertLessEqual(len(payload["content"]), 8000)
            self.assertIn(f"（第{index}/{total}页）", payload["title"])
            self.assertEqual(payload["token"], "fake-token-page")
            self.assertNotIn("topic", payload)     # 仍是一对一
            self.assertIn(f"第 {index}/{total} 页", payload["content"])
        # 分页是全文子集：量化日报与靠后的大 V 分析都要在场（不丢卡）；
        # 第 1 页必带刊头。卡片落页随各卡体量在页界附近浮动，不再断言某卡必在第 1 页
        # （港股雷达快照标注变长后量化日报会顺延到第 2 页——分页契约不变）。
        joined = "".join(p["content"] for p in self.sent)
        self.assertIn("AI 量化日报", joined)
        self.assertIn("大 V 分析", joined)
        self.assertIn("八爪 AI·全景分析（对冲组合002）", self.sent[0]["content"])

    def test_ah_card_flows_into_push(self):
        # AH_PAIRS 开 + 夹具注入 → 推送正文带 A+H 溢价看板卡。
        os.environ.pop("AH_PAIRS", None)
        import ah_pairs
        import unittest.mock as mock
        fixture = {"ok": True, "column": "A+H 溢价看板", "as_of": "2026-12-12",
                   "rows": [{"name": "工商银行", "a_code": "601398.SH",
                             "h_code": "01398.HK", "a": 6.05, "a_pct": 1.2,
                             "h": 5.02, "h_pct": -0.4, "h_cny": 4.62,
                             "premium": 30.9, "premium_prev": 28.7,
                             "premium_delta": 2.2}],
                   "stats": {"n": 1, "pairs_total": 30, "missing": 29,
                             "missing_a": 0, "missing_h": 29, "median": 30.9},
                   "fx": {"rate": 0.92, "label": "港币兑人民币中间价"},
                   "sources": {"a": "同花顺金融数据", "h": "东方财富",
                               "fx": "东方财富汇率"},
                   "missing_names": [], "error": "",
                   "disclaimer": "仅作观察，不构成投资建议。"}
        with mock.patch.object(ah_pairs, "analyze", return_value=fixture):
            rc = self._run_main(self._capture())
        self.assertEqual(rc, 0)
        content = self.sent[0]["content"]
        self.assertIn("A+H 溢价看板", content)
        self.assertIn("工商银行", content)
        self.assertIn("溢价 +30.90%", content)

    def test_jin10_card_flows_into_push(self):
        # JIN10 开 + 夹具注入 → 推送正文带「金十快讯」独立栏目卡。
        os.environ.pop("JIN10", None)
        import jin10_feeds
        import unittest.mock as mock
        fixture = {"ok": True, "source": "金十数据", "via": "mcp", "n": 2,
                   "has_more": True, "as_of": "2026-12-13T14:21:23+08:00",
                   "error": "", "items": [
            {"time": "2026-12-13T14:21:23+08:00",
             "content": "【金十测试快讯】正文内容",
             "url": "https://flash.jin10.com/detail/20261213142123490800"},
            {"time": "2026-12-13T14:06:50+08:00", "content": "第二条快讯",
             "url": ""}]}
        with mock.patch.object(jin10_feeds, "flash_report", return_value=fixture):
            rc = self._run_main(self._capture())
        self.assertEqual(rc, 0)
        content = self.sent[0]["content"]
        self.assertIn('<span class="tag">金十快讯</span>', content)
        # 新口径：只渲染分主题概括（标题转文字），不挂链接
        self.assertIn("其他动态", content)
        self.assertIn("最新一条 14:21", content)
        self.assertNotIn("【金十测试快讯】", content)
        self.assertNotIn("flash.jin10.com", content)
        self.assertIn("第二条快讯", content)  # 无标题条目取正文首句转文字

    def test_sina_card_flows_into_push(self):
        # SINA 开 + 夹具注入 → 推送正文带「新浪财经 · A+H 量价」与
        # 「新浪财经 · 市场透视」两张卡；SINA=0 隔离态都不出现。
        import unittest.mock as mock
        import sina_mcp_feeds
        fixture = {
            "ok": True, "via": "mcp", "n": 8, "pulled_at": "10:10",
            "errors": {}, "error": "",
            "ah_vp": {"n_pairs": 1, "periods": ["week", "month", "quarter"],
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
            ]},
            "cn_breadth": {"date": "2026-12-11", "up": 2959, "flat": 186,
                           "down": 2511, "total": 5656, "up_extreme": 42,
                           "down_extreme": 7},
            "us_breadth": {"rise": 2803, "ping": 868, "fall": 2939,
                           "up_extreme": 203, "down_extreme": 251,
                           "time": "Dec 11 07:09PM EST"},
            "cn_hot": [{"name": "九阳股份", "symbol": "sz002242", "pv": 4346}],
            "hk_hot": [{"name": "MINIMAX-W", "symbol": "00100",
                        "pct": 22.103}],
            "events": {"date": "2026-12-12",
                       "items": [{"name": "*ST南置", "title": "停复牌",
                                  "symbol": "sz002305"}]},
            "rating": {"symbol": "sz000002",
                       "years": [{"year": "2025", "level": "C",
                                  "descrip": "合格"}]},
            "us_flow": {"symbol": "AAPL", "date": "2026-12-11",
                        "amount": 4696212623.174, "net": 91615834.3163,
                        "transcnt": 423817},
        }
        # 关闭态（setUp SINA=0）：两张新浪卡都不渲染
        rc = self._run_main(self._capture())
        self.assertEqual(rc, 0)
        closed = self.sent[0]["content"]
        self.assertNotIn("新浪财经 · A+H 量价", closed)
        self.assertNotIn("新浪财经 · 市场透视", closed)
        # 开启态 + 注入 → 两张卡与关键行都在场
        os.environ.pop("SINA", None)
        try:
            with mock.patch.object(sina_mcp_feeds, "overview_report",
                                   return_value=fixture):
                rc = self._run_main(self._capture())
            self.assertEqual(rc, 0)
            content = self.sent[-1]["content"]
            self.assertIn('<span class="tag">新浪财经 · A+H 量价</span>', content)
            self.assertIn("工商银行·A", content)
            self.assertIn("周 +1.20% / -5.30%", content)
            self.assertIn("季 -0.40% / -8.10%", content)
            self.assertIn('<span class="tag">新浪财经 · 市场透视</span>', content)
            self.assertIn("上涨2959 · 平盘186 · 下跌2511", content)
            self.assertNotIn("重要指标", content)
        finally:
            os.environ["SINA"] = "0"


if __name__ == "__main__":
    unittest.main(verbosity=2)
