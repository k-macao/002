import os
import tempfile
import unittest
from datetime import datetime, timedelta

import hk_radar


def _boom(*args, **kwargs):
    raise OSError("offline stub")


class TestHkRadar(unittest.TestCase):
    def setUp(self):
        self._orig_json, self._orig_text = hk_radar.GET_JSON, hk_radar.GET_TEXT
        hk_radar.GET_JSON = _boom
        hk_radar.GET_TEXT = _boom
        hk_radar.clear_price_cache()
        # 历史落盘隔离：指向临时目录，避免测试读写仓库内 hk_radar_history.json
        self._tmpdir = tempfile.mkdtemp(prefix="hk_radar_test_")
        self._saved_env = {k: os.environ.get(k) for k in
                           ("HK_RADAR_HISTORY_PATH", "HK_RADAR_HISTORY", "HK_RADAR_TOP_N")}
        os.environ["HK_RADAR_HISTORY_PATH"] = os.path.join(self._tmpdir, "hist.json")
        os.environ.pop("HK_RADAR_HISTORY", None)
        os.environ.pop("HK_RADAR_TOP_N", None)

    def tearDown(self):
        hk_radar.GET_JSON, hk_radar.GET_TEXT = self._orig_json, self._orig_text
        hk_radar.clear_price_cache()
        for key, value in self._saved_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    def test_as_of_and_window_are_dynamic(self):
        """as_of = 当日，window = 按当日滚动 30 天，不再硬编码。"""
        today = datetime.now()
        rep = hk_radar.build_report(include_live=False)
        self.assertEqual(rep["as_of"], today.strftime("%Y-%m-%d"))
        start = today - timedelta(days=hk_radar.WINDOW_DAYS)
        self.assertIn(start.strftime("%Y-%m-%d"), rep["window"])
        self.assertIn(today.strftime("%Y-%m-%d"), rep["window"])
        self.assertIn(f"过去 {hk_radar.WINDOW_DAYS} 天", rep["window"])

    def test_discover_fresh_uses_dynamic_time_nodes(self):
        """discover_fresh 的 as_of / window 同样动态。"""
        today = datetime.now()
        orig = hk_radar.collect_live_signals
        try:
            hk_radar.collect_live_signals = lambda force=True: []
            rep = hk_radar.discover_fresh(force=True)
            self.assertEqual(rep["as_of"], today.strftime("%Y-%m-%d"))
            self.assertIn(today.strftime("%Y-%m-%d"), rep["window"])
        finally:
            hk_radar.collect_live_signals = orig
    def test_report_has_seven_targets_including_indices(self):
        rep = hk_radar.build_report(include_live=False)
        self.assertEqual(rep["counts"]["targets"], 7)
        self.assertEqual(rep["counts"]["indices"], 2)
        self.assertEqual(rep["counts"]["stocks"], 5)
        self.assertEqual(len(rep["targets"]), 7)
        codes = {t["code"] for t in rep["targets"]}
        self.assertIn("800000.HK", codes)
        self.assertIn("800700.HK", codes)
        self.assertIn("00700.HK", codes)
        self.assertIn("09988.HK", codes)
        self.assertIn("03690.HK", codes)
        self.assertIn("01810.HK", codes)
        self.assertIn("00981.HK", codes)

    def test_every_target_has_https_sources(self):
        rep = hk_radar.build_report(include_live=False)
        for t in rep["targets"]:
            self.assertGreaterEqual(len(t["sources"]), 1, t["name"])
            for s in t["sources"]:
                self.assertTrue(s["url"].startswith("https://"), s["url"])

    def test_prompt_contains_all_targets_and_disclaimer(self):
        # 动态层离线 → 核心先验保底，提示词应包含全部核心标的（确定性回退）
        orig = hk_radar.collect_live_signals
        try:
            hk_radar.collect_live_signals = lambda force=True: []
            text = hk_radar.prompt_today()
        finally:
            hk_radar.collect_live_signals = orig
        self.assertIn("不构成投资建议", text)
        for t in hk_radar.CURATED_TARGETS:
            self.assertIn(t["name"], text)
            self.assertIn(t["code"], text)

    def test_render_section_html_structure(self):
        html = hk_radar.render_section_html()
        self.assertIn('id="hkRadarSection"', html)
        self.assertIn("恒生指数", html)
        self.assertIn("恒生科技指数", html)
        self.assertIn("/api/hk-radar", html)
        self.assertIn("hk-radar-badge-index", html)
        self.assertIn("hk-radar-badge-stock", html)

    def test_missing_x_token_is_skipped_honestly(self):
        src = {"key": "x_twitter", "name": "𝕏 (Twitter API)", "url": "", "kind": "needs_key"}
        res = hk_radar._fetch_one_source(src)
        self.assertEqual(res["status"], "skipped")
        self.assertEqual(res["count"], 0)

    def test_column_name_is_excavator(self):
        self.assertEqual(hk_radar.COLUMN_NAME, "挖掘机技术哪家强？")
        html = hk_radar.render_section_html()
        self.assertIn("挖掘机技术哪家强？", html)
        self.assertNotIn("港股社区热度雷达", html)

    def test_snapshot_price_labelled_not_live_when_offline(self):
        """实时取数全失败 → 快照价显式标注非实时，不再拿 12 月 24 日旧价冒充最新。"""
        rep = hk_radar.build_report(include_prices=True)
        self.assertEqual(rep["counts"]["prices_live"], 0)
        baba = next(t for t in rep["targets"] if t["code"] == "09988.HK")
        self.assertFalse(baba["price_live"])
        self.assertIn("研究快照（非实时）", baba["price_ref"])
        self.assertIn("HK$83.4（12月24日早盘）", baba["price_ref"])
        self.assertEqual(baba["price_snapshot_ref"], "HK$83.4（12月24日早盘）")
        self.assertIn("用快照（已标注非实时）", rep["headline"])

    def test_live_prices_refresh_from_eastmoney(self):
        """东财批量命中 → 09988 价格行刷新为当日最新价并记来源/日期，旧快照留存备查。"""
        ts = 1798435200  # 2026-12-30 12:00 北京时间附近
        hk_radar.GET_JSON = lambda url, params=None: {"data": {"diff": [
            {"f12": "HSI", "f13": 100, "f43": 26000.12, "f60": 25800.0,
             "f170": 0.78, "f86": ts},
            {"f12": "09988", "f13": 116, "f43": 85.25, "f60": 83.4,
             "f170": 2.22, "f86": ts},
        ]}}

        def no_discussion(force=True):
            return []
        orig = hk_radar.collect_live_signals
        try:
            hk_radar.collect_live_signals = no_discussion
            rep = hk_radar.discover_fresh(force=True)
        finally:
            hk_radar.collect_live_signals = orig
        by_code = {t["code"]: t for t in rep["targets"]}
        baba = by_code["09988.HK"]
        self.assertTrue(baba["price_live"])
        self.assertTrue(baba["price_ref"].startswith("HK$85.25（"), baba["price_ref"])
        self.assertTrue(baba["price_ref"].endswith("最新）"), baba["price_ref"])
        self.assertEqual(baba["price_source"], hk_radar.PRICE_SOURCE_EM)
        self.assertEqual(baba["price_as_of"], hk_radar._quote_date_from_ts(ts))
        self.assertEqual(baba["price_snapshot_ref"], "HK$83.4（12月24日早盘）")
        hsi = by_code["800000.HK"]
        self.assertTrue(hsi["price_ref"].startswith("26,000.12 点（"), hsi["price_ref"])
        self.assertEqual(rep["counts"]["prices_live"], 2)
        self.assertIn("价格刷新 2/7", rep["headline"])
        # 未命中的标的仍是已标注的快照价
        self.assertIn("研究快照（非实时）", by_code["00700.HK"]["price_ref"])

    def test_live_prices_fall_back_to_tencent(self):
        """东财失败 → 腾讯批量兜底命中（hk00700），价格行同样刷新。"""
        fields = ["x"] * 35
        fields[3], fields[4] = "362.5", "357"
        fields[30] = "2026/12/30 10:00:00"
        hk_radar.GET_TEXT = lambda url: f'v_hk00700="{"~".join(fields)}";'
        quotes = hk_radar.fetch_live_prices(["00700.HK"], force=True)
        self.assertEqual(quotes["00700.HK"]["price"], 362.5)
        self.assertEqual(quotes["00700.HK"]["source"], hk_radar.PRICE_SOURCE_TX)
        self.assertEqual(quotes["00700.HK"]["date"], "2026-12-30")
        self.assertAlmostEqual(quotes["00700.HK"]["pct"], 1.54, places=2)

    def test_price_cache_fetches_only_missing_codes(self):
        """动态选股入选新代码时，价格缓存只补取未覆盖代码并合并，不重复打已缓存代码。"""
        seen_secids = []

        def fake_json(url, params=None):
            seen_secids.append(params["secids"])
            rows = []
            for secid in params["secids"].split(","):
                market, code = secid.split(".")
                rows.append({"f12": code, "f13": int(market), "f43": 100.0,
                             "f60": 99.0, "f170": 1.01, "f86": 1798435200})
            return {"data": {"diff": rows}}

        hk_radar.GET_JSON = fake_json
        hk_radar.fetch_live_prices(["00700.HK"])
        quotes = hk_radar.fetch_live_prices(["00700.HK", "09992.HK"])
        self.assertEqual(len(seen_secids), 2)          # 第二次只补取新代码
        self.assertIn("116.00700", seen_secids[0])
        self.assertIn("116.09992", seen_secids[1])
        self.assertNotIn("00700", seen_secids[1])
        self.assertEqual(set(quotes), {"00700.HK", "09992.HK"})   # 合并后全量返回

    def test_discover_fresh_scores_live_hits(self):
        orig = hk_radar.collect_live_signals
        try:
            hk_radar.collect_live_signals = lambda force=True: [
                {
                    "key": "hn_hk_stocks",
                    "name": "Hacker News",
                    "status": "ok",
                    "count": 1,
                    "note": "1 条",
                    "items": [{"title": "SMIC 00981 discussion", "url": "https://news.ycombinator.com/item?id=1", "points": 99}],
                }
            ]
            rep = hk_radar.discover_fresh(force=True)
            self.assertEqual(rep["mode"], "fresh_live")
            self.assertEqual(rep["column"], "挖掘机技术哪家强？")
            self.assertEqual(rep["counts"]["targets"], 7)
            # 动态架构：两指数锚定恒居首位，个股按评分排——中芯凭唯一强命中居个股第一
            self.assertEqual([t["code"] for t in rep["targets"][:2]],
                             ["800000.HK", "800700.HK"])
            self.assertEqual(rep["targets"][2]["code"], "00981.HK")
            self.assertGreater(rep["targets"][2]["live_score"], 0)
        finally:
            hk_radar.collect_live_signals = orig

    # ---------------------------------------------------------- 动态选股（2026-12-30 架构）
    def _stub_sources(self, hits_by_source):
        sources = []
        for key, items in hits_by_source.items():
            sources.append({
                "key": key, "name": key, "status": "ok",
                "count": len(items), "note": "", "items": items,
            })
        return sources

    def test_dynamic_selection_displaces_silent_core_stock(self):
        """候选池新人跨平台爆热 → 挤入名单并合成画像；无信号核心个股被挤出；指数锚定不变。"""
        import time as _time
        now = _time.time()
        orig = hk_radar.collect_live_signals
        try:
            hk_radar.collect_live_signals = lambda force=True: self._stub_sources({
                "Hacker News": [
                    {"title": "Pop Mart 09992.HK viral sales", "url": "https://news.ycombinator.com/item?id=1",
                     "points": 120, "source": "Hacker News", "ts": now - 3600},
                ],
                "Reddit": [
                    {"title": "泡泡玛特为什么又涨停讨论", "url": "https://www.reddit.com/r/x/2",
                     "points": 80, "source": "Reddit", "ts": now - 7200},
                ],
            })
            rep = hk_radar.discover_fresh(force=True)
        finally:
            hk_radar.collect_live_signals = orig
        self.assertEqual(rep["mode"], "fresh_live")
        self.assertEqual(rep["selection"], "dynamic")
        self.assertEqual(rep["pool_size"], len(hk_radar.CANDIDATE_POOL))
        codes = [t["code"] for t in rep["targets"]]
        self.assertEqual(codes[:2], ["800000.HK", "800700.HK"])      # 锚定指数恒在首位
        self.assertIn("09992.HK", codes)                              # 新人挤入
        self.assertNotIn("00981.HK", codes)                           # 无信号核心被挤出
        self.assertGreaterEqual(rep["counts"]["new_entries"], 1)
        pop = next(t for t in rep["targets"] if t["code"] == "09992.HK")
        self.assertTrue(pop["dynamic"])
        self.assertIn("动态入选", pop["thesis"])
        self.assertIn("无快照（非实时）", pop["price_ref"])            # 无快照如实标注
        self.assertIn("无调研快照", pop["ytd_ref"])
        self.assertGreaterEqual(len(pop["sources"]), 1)               # 证据来源真实可达
        # 动态画像排在无信号保底个股之前
        self.assertLess(codes.index("09992.HK"), codes.index("01810.HK"))

    def test_no_signals_falls_back_to_core_seven(self):
        """实时源全挂 → 核心 7 保底，模式如实标注 fallback_snapshot，不假装动态选股。"""
        orig = hk_radar.collect_live_signals
        try:
            hk_radar.collect_live_signals = lambda force=True: [
                {"key": "x", "name": "x", "status": "error", "count": 0, "note": "", "items": []},
            ]
            rep = hk_radar.discover_fresh(force=True)
        finally:
            hk_radar.collect_live_signals = orig
        self.assertEqual(rep["mode"], "fallback_snapshot")
        self.assertEqual(rep["selection"], "core_fallback")
        self.assertEqual([t["code"] for t in rep["targets"]],
                         [t["code"] for t in hk_radar.CURATED_TARGETS])
        self.assertTrue(all(not t["dynamic"] for t in rep["targets"]))

    def test_match_hit_channels(self):
        """匹配三通道：港股代码直提（带 .HK 或五位码）/ ADR cashtag / 别名；年份不误伤。"""
        by_code = hk_radar._match_hit("09992.HK 暴涨")
        self.assertTrue(by_code["09992.HK"]["direct"])
        by_code = hk_radar._match_hit("$BABA earnings tomorrow")
        self.assertTrue(by_code["09988.HK"]["direct"])
        by_code = hk_radar._match_hit("Tencent cloud growth")
        self.assertIn("00700.HK", by_code)
        self.assertFalse(by_code["00700.HK"]["direct"])
        self.assertEqual(hk_radar._match_hit("markets in 2020 and 2026 rose"), {})
        self.assertEqual(hk_radar._match_hit("scenario planning session"), {})

    def test_recency_decay_prefers_fresh_hits(self):
        """同时点同热度：新鲜讨论评分必须高于 30 天前旧讨论（时效衰减生效）。"""
        import time as _time
        now = _time.time()
        fresh = [{"title": "Pop Mart sales", "url": "https://x/1", "points": 50,
                  "source": "Hacker News", "ts": now}]
        old = [dict(fresh[0], ts=now - 30 * 86400)]
        fresh_score = hk_radar._score_candidates(fresh, now=now)["09992.HK"]["score"]
        old_score = hk_radar._score_candidates(old, now=now)["09992.HK"]["score"]
        self.assertGreater(fresh_score, old_score)

    def test_history_persistence_and_bonus(self):
        """选股历史落盘后可读回；上期入选者在评分中获得迟滞加成。"""
        self.assertTrue(hk_radar.save_selection_history(
            ["800000.HK", "09992.HK"], when="2026-12-29"))
        self.assertEqual(hk_radar._prev_selection_codes(), ["800000.HK", "09992.HK"])
        hits = [{"title": "Pop Mart sales", "url": "https://x/1", "points": 10,
                 "source": "Hacker News", "ts": None}]
        with_bonus = hk_radar._score_candidates(hits, ["09992.HK"])["09992.HK"]["score"]
        without = hk_radar._score_candidates(hits, [])["09992.HK"]["score"]
        self.assertAlmostEqual(with_bonus - without, hk_radar.HISTORY_BONUS, places=2)

    def test_top_n_env_controls_selection_size(self):
        """HK_RADAR_TOP_N 控制名单大小（含 2 锚定），并钳制在 3–12。"""
        os.environ["HK_RADAR_TOP_N"] = "5"
        self.assertEqual(hk_radar._top_n(), 5)
        orig = hk_radar.collect_live_signals
        try:
            hk_radar.collect_live_signals = lambda force=True: []
            rep = hk_radar.discover_fresh(force=True)
        finally:
            hk_radar.collect_live_signals = orig
        self.assertEqual(rep["counts"]["targets"], 5)
        self.assertEqual(rep["counts"]["indices"], 2)
        os.environ["HK_RADAR_TOP_N"] = "99"
        self.assertEqual(hk_radar._top_n(), 12)
        os.environ["HK_RADAR_TOP_N"] = "bogus"
        self.assertEqual(hk_radar._top_n(), 7)


if __name__ == "__main__":
    unittest.main()
