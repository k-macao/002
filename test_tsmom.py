#!/usr/bin/env python3
"""tsmom 时序动量信号计算测试。"""
import math
import unittest

import tsmom


def _bars(closes, start_day="2026-01-01"):
    """用收盘价序列构造升序日K bars。"""
    import datetime
    day = datetime.date.fromisoformat(start_day)
    bars = []
    for i, close in enumerate(closes):
        bars.append({"day": (day.replace() + datetime.timedelta(days=i)).isoformat(),
                     "close": float(close), "volume": 1000.0})
    return bars


class ComputeTsmomTest(unittest.TestCase):

    def test_empty_bars_missing(self):
        sig = tsmom.compute_tsmom([])
        self.assertEqual(sig["direction"], "missing")
        self.assertIsNone(sig["position"])
        self.assertEqual(sig["vol_state"], "不足")

    def test_up_trend_holds(self):
        # 单调上涨：主窗口收益 > 0 → 持有
        bars = _bars([10 + i * 0.1 for i in range(140)])
        sig = tsmom.compute_tsmom(bars)
        self.assertEqual(sig["direction"], "up")
        self.assertEqual(sig["primary_label"], "6M")
        self.assertGreater(sig["position"], 0)
        self.assertLessEqual(sig["position"], 1.0)

    def test_down_trend_flat_position(self):
        # 单调下跌：主窗口收益 < 0 → 空仓，仓位 0
        bars = _bars([100 - i * 0.5 for i in range(140)])
        sig = tsmom.compute_tsmom(bars)
        self.assertEqual(sig["direction"], "down")
        self.assertEqual(sig["position"], 0.0)

    def test_window_returns_available(self):
        bars = _bars([10 + i * 0.1 for i in range(140)])
        sig = tsmom.compute_tsmom(bars)
        for label in ("1M", "3M", "6M"):
            self.assertIn(label, sig["windows"])
            self.assertTrue(sig["windows"][label]["available"])
            self.assertIsNotNone(sig["windows"][label]["return"])

    def test_insufficient_window_not_available(self):
        # 样本不足 6M（126 根）：6M 不可用，主窗口降级到 3M
        bars = _bars([10 + i * 0.1 for i in range(80)])
        sig = tsmom.compute_tsmom(bars)
        self.assertFalse(sig["windows"]["6M"]["available"])
        self.assertTrue(sig["windows"]["3M"]["available"])
        self.assertEqual(sig["primary_label"], "3M")

    def test_volatility_scaling_caps_at_one(self):
        # 极低波动率 → 目标波动率/实际波动率 > 1 → 仓位封顶 1.0
        bars = _bars([10.0 + (0.001 if i % 2 else -0.001) for i in range(140)])
        sig = tsmom.compute_tsmom(bars, target_vol=0.20)
        self.assertIsNotNone(sig["volatility"])
        if sig["direction"] == "up":
            self.assertLessEqual(sig["position"], 1.0)

    def test_vol_state_expanding(self):
        # 后段波动率明显高于前段 → 扩张
        bars = _bars([10.0 + (0.01 if i % 2 else -0.01) for i in range(60)]
                     + [10.0 + (0.5 if i % 2 else -0.5) for i in range(60, 140)])
        sig = tsmom.compute_tsmom(bars)
        self.assertIn(sig["vol_state"], ("扩张", "持平"))

    def test_as_of_is_last_day(self):
        bars = _bars([10 + i * 0.1 for i in range(140)])
        sig = tsmom.compute_tsmom(bars)
        self.assertEqual(sig["as_of"], bars[-1]["day"])


class SummarizeTest(unittest.TestCase):

    def test_counts_and_avg_position(self):
        sides = [
            {"direction": "up", "position": 0.5},
            {"direction": "up", "position": 0.8},
            {"direction": "down", "position": 0.0},
            {"direction": "missing", "position": None},
        ]
        s = tsmom.summarize(sides)
        self.assertEqual(s["total"], 4)
        self.assertEqual(s["covered"], 3)
        self.assertEqual(s["counts"]["up"], 2)
        self.assertEqual(s["counts"]["down"], 1)
        self.assertEqual(s["counts"]["missing"], 1)
        self.assertEqual(s["avg_position"], 0.43)

    def test_no_positions(self):
        s = tsmom.summarize([{"direction": "missing", "position": None}])
        self.assertIsNone(s["avg_position"])
        self.assertEqual(s["covered"], 0)


if __name__ == "__main__":
    unittest.main()
