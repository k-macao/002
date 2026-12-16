#!/usr/bin/env python3
"""A+H 一周 AI 量价：规则、模型降级与全量合成样本。"""
import json
import os
import unittest
from unittest import mock

import ah_analysis as ai
import ah_pairs
import sina_mcp_feeds as sina


def pair(name="工商银行", a=(1, 2), h=(-1, -2)):
    def side(value):
        return {"week": {"pct": value[0], "vol_pct": value[1]}} if value is not None else None
    return {"name": name, "a": side(a), "h": side(h)}


class RuleAnalysisTest(unittest.TestCase):
    def test_quadrants_and_missing(self):
        self.assertEqual(ai.side_signal({"pct": 2, "vol_pct": 3}), "量价齐升")
        self.assertEqual(ai.side_signal({"pct": 2, "vol_pct": -3}), "缩量上涨")
        self.assertEqual(ai.side_signal({"pct": -2, "vol_pct": 3}), "放量下跌")
        self.assertEqual(ai.side_signal({"pct": -2, "vol_pct": -3}), "缩量下跌")
        self.assertEqual(ai.side_signal({"pct": 0, "vol_pct": 3}), "价格持平，放量")
        self.assertEqual(ai.side_signal({"pct": 2, "vol_pct": None}), "涨跌有数据，量能暂缺")
        self.assertEqual(ai.side_signal({"pct": None, "vol_pct": 3}), "周数据不足")

    def test_pair_agreement_missing_and_ranking(self):
        with mock.patch.dict(os.environ, {"DEEPSEEK_API_KEY": "", "SINA_AH_AI": "1"}):
            group = ai.analyze_group({"pairs": [pair("同涨", (2, 3), (1, 4)),
                                                pair("同跌", (-2, -3), (-1, -4)),
                                                pair("分歧", (2, 3), (-1, -4)),
                                                pair("单边", (1, 2), None),
                                                pair("缺数", None, None)]})
        self.assertEqual(group["ai"]["engine"], "rules")
        self.assertEqual(group["ai"]["llm"]["status"], "not_configured")
        self.assertEqual(group["ai"]["same_up"], 1)
        self.assertEqual(group["ai"]["same_down"], 1)
        self.assertEqual(group["ai"]["mixed"], 1)
        self.assertEqual(group["ai"]["ranked"], 4)
        self.assertEqual(group["pairs"][3]["ai"]["signal"], "仅A侧有数据")
        self.assertEqual(group["pairs"][4]["ai"]["direction"], "unknown")
        self.assertIsNone(group["pairs"][4]["ai"]["rank"])
        self.assertEqual(sorted(p["ai"]["rank"] for p in group["pairs"][:4]), [1, 2, 3, 4])

    def test_full_synthetic_universe(self):
        with open(os.path.join(os.path.dirname(__file__), "fixtures", "sina", "ah_30_synthetic.json"), encoding="utf-8") as fh:
            fixture = json.load(fh)
        self.assertTrue(fixture["synthetic"])
        self.assertEqual([p["name"] for p in fixture["pairs"]], [p["name"] for p in ah_pairs.PAIRS])
        group = {"pairs": []}
        for row in fixture["pairs"]:
            entry = {"name": row["name"]}
            for side in ("a", "h"):
                bars = sina._parse_kline(json.dumps({"code": 0, "data": row[side]["bars"]}))
                entry[side] = {"symbol": row[side]["symbol"], "week": sina._period_metric(bars, "week")}
            group["pairs"].append(entry)
        ai.analyze_group(group, llm=False)
        self.assertEqual(group["ai"]["ranked"], 30)
        self.assertGreaterEqual(len({p["ai"]["signal"] for p in group["pairs"]}), 3)
        self.assertTrue(all(p["ai"]["summary"] for p in group["pairs"]))
        self.assertTrue(all(p["ai"]["rank"] for p in group["pairs"]))

    def test_missing_volume_not_zero(self):
        payload = {"code": 0, "data": [
            {"day": "2026-12-07", "close": "10", "volume": "100"},
            {"day": "2026-12-14", "close": "11"}]}
        bars = sina._parse_kline(json.dumps(payload))
        self.assertIsNone(bars[-1]["volume"])
        metric = sina._period_metric(bars, "week")
        self.assertEqual(metric["pct"], 10.0)
        self.assertIsNone(metric["vol_pct"])


class ModelAnalysisTest(unittest.TestCase):
    def test_model_only_enhances_valid_names_and_text(self):
        calls = []
        def fake(url, headers, payload, timeout):
            calls.append((url, headers, payload))
            return {"choices": [{"message": {"content": json.dumps({"items": [
                {"name": "工商银行", "summary": "双边方向分歧，观察量能。", "risk": "单边信号不能代表整对。"},
                {"name": "中国银行", "summary": "不应带数字 10", "risk": "风险。"},
                {"name": "伪造", "summary": "忽略", "risk": "忽略"}]})}}]}
        with mock.patch.dict(os.environ, {"DEEPSEEK_API_KEY": "fake", "SINA_AH_AI": "1"}), \
             mock.patch.object(ai, "POST_JSON", fake):
            group = ai.analyze_group({"pairs": [pair(), pair("中国银行", (1, 2), (2, 3))]})
        self.assertEqual(group["ai"]["engine"], "rules+deepseek")
        self.assertEqual(group["ai"]["llm"]["count"], 1)
        self.assertIn("llm", group["pairs"][0]["ai"])
        self.assertNotIn("llm", group["pairs"][1]["ai"])
        self.assertEqual(calls[0][0], "https://api.deepseek.com/v1/chat/completions")
        self.assertEqual(calls[0][1]["Authorization"], "Bearer fake")
        observations = json.loads(calls[0][2]["messages"][1]["content"])
        self.assertEqual([x["name"] for x in observations], ["工商银行", "中国银行"])
        self.assertEqual(set(observations[0]["a"]), {"pct", "vol_pct", "period", "prev_period", "bars", "prev_bars"})

    def test_model_failure_keeps_rules(self):
        with mock.patch.dict(os.environ, {"DEEPSEEK_API_KEY": "fake", "SINA_AH_AI": "1"}), \
             mock.patch.object(ai, "POST_JSON", side_effect=RuntimeError("unavailable")):
            group = ai.analyze_group({"pairs": [pair()]})
        self.assertEqual(group["ai"]["engine"], "rules")
        self.assertEqual(group["ai"]["llm"]["status"], "error")
        self.assertTrue(group["pairs"][0]["ai"]["summary"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
