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

    def tearDown(self):
        hk_radar.GET_JSON, hk_radar.GET_TEXT = self._orig_json, self._orig_text
        hk_radar.clear_price_cache()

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
        text = hk_radar.prompt_today()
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
            self.assertEqual(rep["targets"][0]["code"], "00981.HK")
        finally:
            hk_radar.collect_live_signals = orig


if __name__ == "__main__":
    unittest.main()
