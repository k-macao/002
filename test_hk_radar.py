import unittest
from datetime import datetime, timedelta

import hk_radar


class TestHkRadar(unittest.TestCase):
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
