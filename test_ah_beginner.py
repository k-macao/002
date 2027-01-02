#!/usr/bin/env python3
"""A+H 入门量价：开源口径适配、白话分类与页面/推送接线（离线）。"""
import json
import unittest
from pathlib import Path

import ah_analysis
import ah_beginner as beginner
import sina_ah_view
import sina_mcp_feeds as sina

ROOT = Path(__file__).resolve().parent


def bars(volumes, closes=None):
    closes = closes or [10 + i * 0.1 for i in range(len(volumes))]
    return [{"day": f"2026-12-{i + 1:02d}", "close": closes[i], "volume": volumes[i]}
            for i in range(len(volumes))]


class VolumeRatioTest(unittest.TestCase):
    def test_latest_over_previous_five(self):
        rows = bars([100, 100, 100, 100, 100, 150])
        self.assertEqual(beginner.volume_ratio(rows), 1.5)
        self.assertIn("更活跃", beginner.ratio_note(1.5))
        self.assertIn("更清淡", beginner.ratio_note(0.8))
        self.assertIn("大体相当", beginner.ratio_note(1.0))

    def test_missing_and_short_never_backfill_zero(self):
        self.assertIsNone(beginner.volume_ratio(bars([100, 100, 100, 100, 100])))
        self.assertIsNone(beginner.volume_ratio(bars([100, 100, 100, 100, 100, None])))
        self.assertIsNone(beginner.volume_ratio(bars([0, 0, 0, 0, 0, 10])))
        self.assertIsNone(beginner.volume_ratio(bars([100] * 7), lookback=0))
        self.assertIsNone(beginner.volume_ratio(bars([100] * 7), lookback=True))
        self.assertIn("暂缺", beginner.ratio_note(None))

    def test_turnover_growth_uses_price_times_volume(self):
        prev = bars([100, 100], [10, 10])
        cur = bars([120, 120], [10, 10])
        self.assertEqual(beginner.turnover_pct(cur, prev), 20.0)
        self.assertEqual(beginner.turnover_pct(cur, bars([100, 100], [10, None])), None)
        # 进行中的周只有 2 个交易日，也先取日均再比较，不因天数少被误判为缩量。
        partial = bars([150, 150], [10, 10])
        full = bars([100, 100, 100, 100, 100], [10, 10, 10, 10, 10])
        self.assertEqual(beginner.turnover_pct(partial, full), 50.0)
        self.assertEqual(beginner.growth_tier(49.9), "")
        self.assertEqual(beginner.growth_tier(50), "成交额增加五成以上")
        self.assertEqual(beginner.growth_tier(100), "成交额翻倍以上")
        self.assertEqual(beginner.growth_tier(200), "成交额增至三倍以上")


class BeginnerWordingTest(unittest.TestCase):
    def test_four_quadrants_and_boundaries(self):
        cases = [
            ({"pct": 2, "vol_pct": 3}, "放量上涨"),
            ({"pct": 2, "vol_pct": -3}, "缩量上涨"),
            ({"pct": -2, "vol_pct": 3}, "放量下跌"),
            ({"pct": -2, "vol_pct": -3}, "缩量下跌"),
            ({"pct": 0, "vol_pct": 3}, "横盘放量"),
            ({"pct": 0, "vol_pct": -3}, "横盘缩量"),
            ({"pct": 2, "vol_pct": 0}, "上涨、量能持平"),
            ({"pct": -2, "vol_pct": 0}, "下跌、量能持平"),
            ({"pct": 0, "vol_pct": 0}, "价量持平"),
        ]
        for metric, label in cases:
            view = beginner.classify(metric)
            self.assertEqual(view["label"], label)
            self.assertTrue(view["plain"])
            self.assertNotIn("必涨", view["plain"])
            self.assertNotIn("建议买入", view["plain"])

    def test_missing_is_not_zero(self):
        self.assertEqual(beginner.classify({})["label"], "周数据不足")
        self.assertEqual(beginner.classify({"pct": 1})["label"], "量能待确认")
        self.assertIn("不等于资金净流入", beginner.guide())
        self.assertIn("前 5 个交易日平均成交量", beginner.guide())
        self.assertIn("A 是内地上市", beginner.guide())

    def test_pair_line_and_summary(self):
        pair = {"name": "测试", "a": {"week": {"pct": 1, "vol_pct": 2}},
                "h": {"week": {"pct": -1, "vol_pct": -2}}}
        self.assertEqual(beginner.pair_line(pair), "A 放量上涨；H 缩量下跌。")
        summary = beginner.summarize([pair])
        self.assertEqual(summary["covered"], 2)
        self.assertEqual(summary["counts"]["放量上涨"], 1)
        self.assertEqual(summary["counts"]["缩量下跌"], 1)
        self.assertIn("2 侧", summary["summary"])


class IntegrationTest(unittest.TestCase):
    def test_period_metric_adds_volume_ratio_and_turnover(self):
        rows = []
        for index, volume in enumerate([100, 100, 100, 100, 100, 120, 120, 120, 120, 180]):
            rows.append({"day": f"2026-12-{index + 1:02d}", "close": 10 + index,
                         "volume": volume})
        metric = sina._period_metric(rows, "week")
        self.assertIn("volume_ratio", metric)
        self.assertIn("turnover_pct", metric)
        self.assertIsNotNone(metric["volume_ratio"])
        self.assertIsNotNone(metric["turnover_pct"])

    def test_rule_pair_attaches_beginner_without_changing_signal(self):
        pair = {"name": "工商银行", "a": {"week": {"pct": 1, "vol_pct": 2}},
                "h": {"week": {"pct": -1, "vol_pct": -2}}}
        base = ah_analysis._rule_pair_base(pair)
        result = ah_analysis.rule_pair(pair)
        self.assertEqual(result["signal"], base["signal"])
        self.assertEqual(result["summary"], base["summary"])
        self.assertEqual(result["beginner"]["a"]["label"], "放量上涨")
        self.assertEqual(result["beginner"]["h"]["label"], "缩量下跌")
        group = ah_analysis.analyze_group({"pairs": [pair]}, llm=False)
        self.assertIn("beginner", group["ai"])
        self.assertEqual(group["ai"]["beginner"]["covered"], 2)

    def test_push_has_guide_example_and_plain_labels(self):
        pair = {"name": "工商银行",
                "a": {"week": {"pct": 1.2, "vol_pct": 55.0, "volume_ratio": 1.6,
                               "turnover_pct": 60.0}},
                "h": {"week": {"pct": -0.8, "vol_pct": -2.1, "volume_ratio": 0.9,
                               "turnover_pct": -1.0}}}
        group = ah_analysis.analyze_group({"pairs": [pair]}, llm=False)
        html = sina_ah_view.push_html(group, pulled_at="10:10")
        self.assertIn("data-sina-ah-guide", html)
        self.assertIn("小白先看", html)
        self.assertIn("不等于资金净流入", html)
        self.assertIn("例如 工商银行·A", html)
        self.assertIn("放量上涨", html)
        self.assertIn("成交额增加五成以上", html)
        self.assertIn("量比 1.60", html)
        self.assertIn("data-sina-ah-beginner-summary", html)
        self.assertIn("data-sina-ah-beginner=\"true\"", html)

    def test_page_skeleton_has_beginner_guide(self):
        markup = (ROOT / "index.html").read_text(encoding="utf-8")
        self.assertIn('id="sinaAhBeginner"', markup)
        self.assertIn("30 秒看懂量价", markup)
        self.assertIn("放量上涨", markup)
        self.assertIn("缩量下跌", markup)
        self.assertIn('id="sinaAhBeginnerExample"', markup)
        self.assertIn("hk-stock-volume-analyzer", markup)
        self.assertIn("ashare-skills", markup)


if __name__ == "__main__":
    unittest.main(verbosity=2)