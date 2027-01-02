#!/usr/bin/env python3
"""「AI 港股周度走势」因果模型、框架融合、留痕与页面/推送接线测试。"""
import copy
import json
import math
import os
import sys
import tempfile
import unittest
from datetime import datetime
from unittest import mock

import hk_weekly_forecast as hk
import sources


class CausalModelTest(unittest.TestCase):
    def setUp(self):
        self.bars = hk.demo_bars_by_symbol(180)
        self.closes = [row["close"] for row in self.bars["^HSI"]]

    def test_no_lookahead_at_multiple_cutoffs_and_horizons(self):
        ok, note = hk.check_no_lookahead(self.closes)
        self.assertTrue(ok, note)
        self.assertIn("7 个视界", note)

    def test_future_rows_cannot_change_today_signal(self):
        path = hk.compute_path_signals(self.closes)
        cut = 140
        truncated = hk.compute_path_signals(self.closes[:cut + 1])
        for horizon in range(1, 8):
            full_sig = path["signals_by_h"][horizon][cut]
            cut_sig = truncated["signals_by_h"][horizon][cut]
            self.assertEqual(full_sig, cut_sig)

    def test_labels_are_settled_before_entering_sample(self):
        path = hk.compute_path_signals(self.closes)
        h = 7
        first = path["first_signal"][h]
        sig = path["signals_by_h"][h][first]
        # 特征窗口 20 根，第 s+h 根结算；首次信号只能使用已经可观测的标签。
        self.assertGreaterEqual(first, hk.WINDOW + h + hk.MIN_RESOLVED - 1)
        self.assertEqual(sig["n_resolved"], hk.MIN_RESOLVED)
        self.assertLess(first + h, len(self.closes) + 1)

    def test_short_history_returns_no_numeric_prediction(self):
        report = hk.analyze({"^HSI": [{"date": f"2026-01-{i+1:02d}", "close": 100 + i}
                                      for i in range(20)]}, demo=True)
        self.assertFalse(report["available"])
        self.assertEqual(report["targets"], [])
        self.assertIn("足够", report["reason"] + "、".join(report["missing"]))

    def test_probability_is_bounded_and_fusion_has_small_delta(self):
        report = hk.analyze(
            self.bars, big_v=hk.demo_big_v(),
            policy={"market_impact": {"markets": [
                {"name": "港股", "score": 5, "bias": "偏多"}]}},
            us_market={"source": "live", "indices": [{"pct": 9.0}]}, demo=True)
        self.assertTrue(report["available"])
        for target in report["targets"]:
            self.assertGreaterEqual(target["p_up"], hk.PROB_FLOOR)
            self.assertLessEqual(target["p_up"], hk.PROB_CAP)
            self.assertLessEqual(abs(target["fusion_delta"]), 0.12)
            self.assertGreaterEqual(target["band80"]["high"], target["band80"]["low"])
            self.assertEqual(len(target["daily"]), 7)
            self.assertTrue(target["self_check"]["ok"])

    def test_big_v_falsifiers_are_preserved_and_technical_levels_are_per_index(self):
        report = hk.analyze(
            self.bars, big_v={"status": "有证据", "risk_score": 66,
                              "risk_label": "升级压力偏高",
                              "falsifiers": ["FOMC 措辞", "若海峡通行与保险费率回落，应下调升级情景。"]},
            demo=True)
        text = "\n".join(report["falsifiers"])
        self.assertIn("若海峡通行与保险费率回落", text)
        for target in report["targets"]:
            self.assertIn(target["name"], text)
        self.assertNotIn("FOMC 措辞", text)  # 观察指标不是条件句，优先真证伪

    def test_missing_layer_does_not_get_directional_score(self):
        report = hk.analyze(self.bars, big_v={"status": "证据不足", "risk_score": None},
                            policy={}, us_market={"source": "snapshot", "indices": []},
                            demo=True)
        components = {row["key"]: row for row in report["targets"][0]["fusion"]["components"]}
        self.assertFalse(components["big_v"]["present"])
        self.assertFalse(components["policy"]["present"])
        self.assertFalse(components["carry"]["present"])
        self.assertEqual(components["big_v"]["score"], 0)
        self.assertEqual(components["carry"]["score"], 0)

    def test_daily_path_has_ascending_sessions(self):
        report = hk.analyze(self.bars, big_v=hk.demo_big_v(), demo=True)
        daily = report["targets"][0]["daily"]
        self.assertEqual([row["step"] for row in daily], list(range(1, 8)))
        self.assertEqual(daily[0]["date"], "2027-01-04")
        self.assertEqual(daily[-1]["date"], "2027-01-12")


class DailyChartTest(unittest.TestCase):
    def test_chart_uses_existing_directions_without_daily_numbers(self):
        targets = [{"short": "恒指", "daily": [
            {"step": 1, "direction": "up", "p_up": 0.66},
            {"step": 2, "direction": "neutral", "p_up": 0.50},
            {"step": 3, "direction": "down", "p_up": 0.35},
        ]}]
        chart = hk.daily_chart(targets, horizon=4)
        self.assertEqual(chart.splitlines(), [
            "未来 4 个交易日　T+1 至 T+4",
            "恒指　↑ → ↓ —",
        ])
        self.assertNotIn("%", chart)
        self.assertNotIn("0.66", chart)


class ForecastJournalTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "forecasts.json")
        self.bars = hk.demo_bars_by_symbol(180)
        self.report = hk.analyze(self.bars, big_v=hk.demo_big_v(), demo=True)

    def tearDown(self):
        self.tmp.cleanup()

    def test_issue_is_idempotent(self):
        first = hk.update_journal(self.path, self.report, self.bars,
                                  now=datetime(2026, 12, 31, 20, 0))
        second = hk.update_journal(self.path, self.report, self.bars,
                                   now=datetime(2026, 12, 31, 21, 0))
        self.assertEqual(first["issued"], 3)
        self.assertEqual(second["issued"], 0)
        self.assertEqual(len(hk.load_journal(self.path)["entries"]), 3)

    def test_settles_after_seven_real_sessions(self):
        hk.update_journal(self.path, self.report, self.bars,
                          now=datetime(2026, 12, 31, 20, 0))
        future = copy.deepcopy(self.bars)
        for rows in future.values():
            last = rows[-1]
            base = last["close"]
            for i in range(1, 8):
                rows.append({"date": f"2027-01-{i+1:02d}", "close": base * 1.01,
                             "source": "test"})
        stats = hk.update_journal(self.path, {"available": False},
                                  future, now=datetime(2027, 1, 12, 20, 0))
        self.assertEqual(stats["resolved"], 3)
        self.assertEqual(stats["n"], 3)
        # 3 < 10：只报样本量，不展示单次命中率。
        self.assertIsNone(stats["hit_rate"])
        self.assertIn("样本 <10", stats["note"])

    def test_journal_does_not_settle_early(self):
        hk.update_journal(self.path, self.report, self.bars)
        future = copy.deepcopy(self.bars)
        for rows in future.values():
            rows.append({"date": "2027-01-04", "close": rows[-1]["close"] * 1.01,
                         "source": "test"})
        stats = hk.update_journal(self.path, {"available": False}, future)
        self.assertEqual(stats["resolved"], 0)
        self.assertEqual(stats["standing"], 3)


class IntegrationTest(unittest.TestCase):
    def test_build_html_only_renders_when_report_is_injected(self):
        brief = {"金十数据": [{"title": "港股市场测试", "url": ""}]}
        self.assertNotIn("AI 港股周度走势", sources.build_html(brief))
        report = hk.analyze(hk.demo_bars_by_symbol(), big_v=hk.demo_big_v(), demo=True)
        out = sources.build_html(brief, hk_weekly=report)
        self.assertIn("AI 港股周度走势", out)
        self.assertIn("未来 7 个交易日", out)
        self.assertIn("方向字符图", out)
        self.assertIn("不是实际行情", out)
        self.assertNotIn("P(当日收盘相对锚定日上涨)", out)
        self.assertIn("证伪条件", out)
        self.assertLess(out.index("AI 港股周度走势"), out.index("AI 每日总结"))
        self.assertIn("3032", out) if "proxy" in out else None

    def test_static_page_column_is_before_daily_summary(self):
        from pathlib import Path
        root = Path(__file__).resolve().parent
        html = (root / "index.html").read_text(encoding="utf-8")
        self.assertLess(html.index('id="hkWeeklySection"'), html.index('<h2>AI 每日总结</h2>'))
        self.assertIn('id="hkWeeklyPath"', html)
        self.assertIn("字符是模型方向，不是实际行情", html)
        self.assertNotIn('<table class="quant-action-table" id="hkWeeklyPath"', html)
        app = (root / "app.js").read_text(encoding="utf-8")
        self.assertIn("pathEl.textContent=lines.join", app)
        self.assertNotIn("P(涨)</th>", app)

    def test_unavailable_card_does_not_fabricate_numbers(self):
        report = {"column": "AI 港股周度走势", "available": False,
                  "reason": "主备行情接口均不可用", "missing": [],
                  "disclaimer": "仅供研究"}
        out = sources.build_html({}, hk_weekly=report)
        self.assertIn("本次不生成数值预测", out)
        self.assertIn("主备行情接口均不可用", out)
        self.assertNotIn("P(7日涨)", out)

    def test_fetch_hk_weekly_klines_uses_primary_and_backup(self):
        primary = {"恒生指数": [{"date": "2026-12-31", "open": 1, "high": 2,
                                "low": .5, "close": 1.5, "volume": 10,
                                "amount": 100, "source": "eastmoney"}]}
        backup = {"恒生科技": [{"date": "2026-12-31", "open": 2, "high": 3,
                               "low": 1, "close": 2.5, "volume": 20,
                               "amount": None, "source": "tencent"}]}
        with mock.patch.object(sources, "_fetch_hk_weekly_eastmoney", return_value=primary), \
             mock.patch.object(sources, "_fetch_hk_weekly_tencent", return_value=backup), \
             mock.patch.object(sources, "_save_hk_weekly_cache", return_value=True):
            bars = sources.fetch_hk_weekly_klines()
        self.assertEqual(bars["恒生指数"][0]["close"], 1.5)
        self.assertEqual(bars["恒生科技"][0]["close"], 2.5)
        self.assertEqual(bars["恒生科技"][0]["source"], "tencent")

    def test_long_candle_parsers(self):
        row = sources._weekly_candle_eastmoney(
            "2026-12-31,10,11,12,9,12345,6789000,1,2,0.2,0.1")
        self.assertEqual(row["close"], 11)
        self.assertEqual(row["amount"], 6789000)
        self.assertEqual(row["source"], "eastmoney")
        tx = sources._weekly_candle_tencent(["2026-12-31", 10, 11, 12, 9, 12345])
        self.assertEqual(tx["close"], 11)
        self.assertIsNone(tx["amount"])
        self.assertEqual(tx["source"], "tencent")

    def test_push_and_server_pass_same_report(self):
        import push_brief
        import server
        fake = {"column": "AI 港股周度走势", "available": False,
                "reason": "测试", "targets": [], "missing": []}
        with mock.patch.object(push_brief.sources, "build_html",
                               return_value="<p>ok</p>") as render:
            html = push_brief.build_content(datetime(2026, 12, 31), brief={},
                                            hk_weekly=fake)
        self.assertEqual(html, "<p>ok</p>")
        self.assertIs(render.call_args.kwargs["hk_weekly"], fake)
        with mock.patch.object(server.sources, "build_hk_weekly_forecast",
                               return_value=fake), \
             mock.patch.object(server.sources, "analyze_big_v", return_value={}), \
             mock.patch.object(server.sources, "analyze_policy", return_value={}):
            report = server.get_hk_weekly({"金十数据": []}, force=True)
        self.assertIs(report, fake)


if __name__ == "__main__":
    unittest.main()
