#!/usr/bin/env python3
"""indicator_lab 离线回归：注入 hithink_feeds.GET_JSON 固定报文，不打真实接口。

覆盖点：
- analyze() 形状：4 指数 × 10 行、近似口径标记、as_of 日期格式、确定性；
- 无 key → {ok: False, error: "no key"}（缓存不污染后续用例）；
- 单指数缺数 → 其余指数照算 + notes 里如实带缺数；
- 指标数学：MACD 底背离 / 绿柱收缩计数、ATR 分档止损、Vegas 样本门槛、
  超级趋势方向、SMC 摆动结构、POC 量能峰、努力与结果吸收、洛伦兹投票、
  三十合一共振触发；
- hithink_feeds.index_klines 扩展出的 open/high/low 字段（指标实验室的输入契约）。
"""
from __future__ import annotations

import math
import os
import unittest

import hithink_feeds as hf
import indicator_lab as il

# 合成日 K 的四个基准价（与 LAB_INDICES 对齐）
BASES = {"000001.SH": 3200.0, "399001.SZ": 10500.0, "399006.SZ": 2100.0, "000688.SH": 950.0}


def synth_bars(code: str, n: int = 760) -> list:
    """确定性合成 OHLCV：慢趋势 + 双频正弦噪音，760 根（2022-01-04 起）。"""
    price = BASES.get(code, 1000.0)
    seed = sum(ord(ch) for ch in code) % 7
    out = []
    for i in range(n):
        drift = 0.0004 + 0.0006 * math.sin(i / 40)
        noise = 0.004 * math.sin(i * 1.7 + seed) + 0.002 * math.cos(i * 0.6)
        open_ = price
        close = price * (1 + drift + noise)
        high = max(open_, close) * (1 + 0.003 + 0.002 * abs(math.sin(i)))
        low = min(open_, close) * (1 - 0.003 - 0.002 * abs(math.cos(i)))
        out.append({
            "date_ms": 1640995200000 + i * 86400000,
            "open_price": open_, "high_price": high,
            "low_price": low, "close_price": close,
            "volume": 1e8 * (1 + 0.3 * math.sin(i / 7)),
            "turnover": 2e11,
        })
        price = close
    return out


def make_fake(fail: tuple = ()):
    """注入用假出口：fail 里的 thscode 返回 3002（数据未就绪），其余正常。"""
    def fake(url, headers=None, params=None):
        if "historical-batch" in url:
            item = [{"thscode": c, "timestamp": None, "item": synth_bars(c, 40)}
                    for c in BASES]
            return {"code": 0, "data": {"item": item}}
        if "historical" in url:
            code = (params or {}).get("thscode", "000001.SH")
            if code in fail:
                return {"code": 3002, "message": "data not ready", "data": None}
            return {"code": 0, "data": {"item": synth_bars(code)}}
        if "snapshot" in url:
            item = [{"thscode": c, "last_price": b, "prev_price": b * 0.999,
                     "price_change_ratio_pct": 0.1, "turnover": 3e11}
                    for c, b in BASES.items()]
            return {"code": 0, "data": {"item": item}}
        return {"code": 0, "data": {}}
    return fake


class FakeHithinkMixin:
    """setUp 注入 key + 假报文并清缓存，tearDown 原样恢复（测试隔离）。"""

    def setUp(self):
        super().setUp()
        self._saved_env = os.environ.get(hf.API_KEY_ENV)
        self._saved_get = hf.GET_JSON
        os.environ[hf.API_KEY_ENV] = "test-key"
        hf.GET_JSON = make_fake()
        il.clear_cache()

    def tearDown(self):
        hf.GET_JSON = self._saved_get
        if self._saved_env is None:
            os.environ.pop(hf.API_KEY_ENV, None)
        else:
            os.environ[hf.API_KEY_ENV] = self._saved_env
        il.clear_cache()
        super().tearDown()


class AnalyzeShapeTest(FakeHithinkMixin, unittest.TestCase):
    def test_analyze_ok_shape(self):
        report = il.analyze(force=True)
        self.assertTrue(report["ok"], report.get("error"))
        self.assertEqual(len(report["indices"]), 4)
        self.assertEqual([m["name"] for m in report["indices"]],
                         ["上证指数", "深证成指", "创业板指", "科创50"])
        self.assertRegex(report["as_of"], r"^\d{4}-\d{2}-\d{2}$")
        self.assertEqual(len(report["rows"]), 10)
        keys = [r["key"] for r in report["rows"]]
        self.assertEqual(keys, ["macd", "atr", "vegas", "adx", "supertrend",
                                "lorenz", "smc", "poc", "effort", "thirty"])
        for row in report["rows"]:
            self.assertEqual(len(row["by_code"]), 4)
            for state in row["by_code"].values():
                self.assertIn(state["signal"], ("看多", "看空", "中性"))
                self.assertTrue(state["result"])
            self.assertTrue(row["interp"])
        self.assertTrue(report["synthesis"])
        self.assertTrue(any("近似口径" in n for n in report["notes"]))

    def test_approx_flags_only_on_proxies(self):
        report = il.analyze(force=True)
        flags = {r["key"]: r["approx"] for r in report["rows"]}
        for key in ("lorenz", "smc", "poc", "thirty"):
            self.assertTrue(flags[key], key)
        for key in ("macd", "atr", "vegas", "adx", "supertrend", "effort"):
            self.assertFalse(flags[key], key)

    def test_analyze_is_deterministic(self):
        first = il.analyze(force=True)
        second = il.analyze(force=True)
        self.assertEqual([r["by_code"] for r in first["rows"]],
                         [r["by_code"] for r in second["rows"]])

    def test_cache_hit_skips_refetch(self):
        calls = []
        inner = hf.GET_JSON

        def counting(url, headers=None, params=None):
            calls.append(url)
            return inner(url, headers=headers, params=params)

        hf.GET_JSON = counting
        il.analyze(force=True)
        baseline = len(calls)
        self.assertGreater(baseline, 0)
        il.analyze()          # 缓存命中，不再打接口
        self.assertEqual(len(calls), baseline)

    def test_partial_index_failure_keeps_rest(self):
        hf.GET_JSON = make_fake(fail=("000688.SH",))
        report = il.analyze(force=True)
        self.assertTrue(report["ok"])
        self.assertEqual(len(report["indices"]), 3)
        self.assertTrue(any("科创50" in n for n in report["notes"]))

    def test_no_key_fails_cleanly(self):
        os.environ.pop(hf.API_KEY_ENV, None)
        il.clear_cache()
        report = il.analyze(force=True)
        self.assertFalse(report["ok"])
        self.assertEqual(report["error"], "no key")


class IndicatorMathTest(unittest.TestCase):
    """纯计算（不联网）：合成 K 线上的指标数学与门槛。"""

    @staticmethod
    def _flat_bars(n=40, price=100.0, range_pct=0.01):
        bars = []
        for i in range(n):
            span = price * range_pct
            bars.append({"date_ms": 1640995200000 + i * 86400000,
                         "open": price, "high": price + span / 2,
                         "low": price - span / 2, "close": price,
                         "volume": 1e8, "turnover": 1e10})
        return bars

    def test_macd_uptrend_is_red_and_long(self):
        bars = []
        price = 100.0
        for i in range(120):
            high = price * 1.004
            low = price * 0.996
            bars.append({"date_ms": 1640995200000 + i * 86400000,
                         "open": price, "high": high, "low": low,
                         "close": price * 1.003, "volume": 1e8, "turnover": 1e10})
            price *= 1.003
        state = il._macd_state(bars)
        self.assertEqual(state["signal"], "看多")
        self.assertIn("红柱", state["result"])

    def test_macd_bottom_divergence_detected(self):
        # 平盘 → 急跌（绿柱很深）→ 反弹 → 缓跌创更低低点（动能更弱）= 底背离形态
        bars = []
        price = 100.0
        t = 0

        def add(p, hi_f=1.002, lo_f=0.997, vol=1e8):
            nonlocal t
            bars.append({"date_ms": 1640995200000 + t * 86400000, "open": p,
                         "high": p * hi_f, "low": p * lo_f, "close": p,
                         "volume": vol, "turnover": 1e10})
            t += 1

        for _ in range(40):                      # 平盘
            add(price)
        for _ in range(20):                      # 急跌 100 → 74（绿柱极深）
            price *= 0.985
            add(price, 1.004, 0.994, 1.5e8)
        for _ in range(6):                       # 反弹
            price *= 1.006
            add(price)
        for _ in range(23):                      # 缓跌创更低低点（绿柱更浅）
            price *= 0.999
            add(price, 1.001, 0.996)
        state = il._macd_state(bars)
        self.assertTrue(state["div"], state)
        self.assertIn("底背离", state["result"])
        # 两处 trough 均在绿柱区；当前已回红柱 → 按库内柱体口径偏多
        self.assertEqual(state["signal"], "看多")
        self.assertIn("红柱", state["result"])

    def test_atr_step_scales_with_amplitude(self):
        bars = self._flat_bars(30)                # 日常振幅 ≈ 1% ATR
        last = dict(bars[-1])
        last["high"] = last["close"] * 1.02       # 当日 4% 振幅 → 3 倍档
        last["low"] = last["close"] * 0.98
        bars.append(last)
        state = il._atr_state(bars)
        self.assertIn("3 倍档止损", state["result"])
        self.assertEqual(state["signal"], "中性")

    def test_vegas_needs_700_bars(self):
        bars = []
        price = 100.0
        for i in range(500):
            bars.append({"date_ms": 1640995200000 + i * 86400000,
                         "open": price, "high": price * 1.005, "low": price * 0.995,
                         "close": price, "volume": 1e8, "turnover": 1e10})
        state = il._vegas_state(bars)
        self.assertEqual(state["signal"], "中性")
        self.assertIn("不足 700", state["result"])

    def test_vegas_bull_alignment_on_uptrend(self):
        bars = []
        price = 100.0
        for i in range(760):
            bars.append({"date_ms": 1640995200000 + i * 86400000,
                         "open": price, "high": price * 1.004, "low": price * 0.996,
                         "close": price * 1.0015, "volume": 1e8, "turnover": 1e10})
            price *= 1.0015
        state = il._vegas_state(bars)
        self.assertEqual(state["signal"], "看多")
        self.assertIn("多头排列", state["result"])

    def test_supertrend_direction_on_trend_series(self):
        bars = []
        price = 100.0
        for i in range(80):
            bars.append({"date_ms": 1640995200000 + i * 86400000,
                         "open": price, "high": price * 1.006, "low": price * 0.994,
                         "close": price * 1.004, "volume": 1e8, "turnover": 1e10})
            price *= 1.004
        direction, _line, _flip = il._supertrend(bars, 10, 2.5)
        self.assertEqual(direction, 1)
        state = il._supertrend_state(bars)
        self.assertEqual(state["signal"], "看多")

    def test_smc_marks_approx_and_structure(self):
        # 阶梯上行：每次回撤更浅 → HH/HL 结构
        bars = []
        price = 100.0
        for i in range(90):
            step = 0.01 if i % 7 in (0, 1, 2, 3) else -0.004
            price *= (1 + step)
            bars.append({"date_ms": 1640995200000 + i * 86400000,
                         "open": price * 0.999, "high": price * 1.003,
                         "low": price * 0.996, "close": price,
                         "volume": 1e8, "turnover": 1e10})
        state = il._smc_state(bars)
        self.assertIn("近似", state["result"])
        self.assertIn(state["signal"], ("看多", "看空", "中性"))
        self.assertTrue(state["result"])

    def test_poc_reports_peak_and_approx(self):
        bars = []
        price = 102.0
        for i in range(60):
            bars.append({"date_ms": 1640995200000 + i * 86400000,
                         "open": price, "high": 105.0, "low": 100.0,
                         "close": price, "volume": 1e8, "turnover": 1e10})
        state = il._poc_state(bars)
        self.assertEqual(state["signal"], "中性")
        self.assertIn("近似：日K均摊", state["result"])
        self.assertIn("POC", state["result"])

    def test_effort_flags_absorption(self):
        bars = []
        price = 100.0
        for i in range(25):
            move = 0.001 if i % 2 else -0.001
            new = price * (1 + move)
            bars.append({"date_ms": 1640995200000 + i * 86400000,
                         "open": price, "high": max(price, new) * 1.001,
                         "low": min(price, new) * 0.999, "close": new,
                         "volume": 1e8, "turnover": 1e10})
            price = new
        last = dict(bars[-1])
        last["volume"] = 3e8                     # 3 倍量、几乎零位移 → 吸收
        last["high"] = last["close"] * 1.0005
        last["low"] = last["close"] * 0.9995
        bars.append(last)
        state = il._effort_state(bars)
        self.assertIn("吸收", state["result"])

    def test_lorenz_vote_majority(self):
        votes = {"macd": "看多", "vegas": "看多", "supertrend": "看空", "smc": "看多"}
        state = il._lorenz_state(votes)
        self.assertEqual(state["signal"], "看多")
        self.assertIn("3/4", state["result"])
        self.assertIn("近似", state["result"])

    def test_thirty_trigger_requires_confirmation(self):
        lead_up = {"macd": "看多", "vegas": "看多", "supertrend": "中性",
                   "adx": "看空", "smc": "看多"}
        fired = il._thirty_state(lead_up, "macd")
        self.assertEqual(fired["signal"], "看多")
        self.assertIn("共振触发", fired["result"])
        no_lead = {"macd": "中性", "vegas": "看多", "supertrend": "中性",
                   "adx": "看多", "smc": "中性"}
        idle = il._thirty_state(no_lead, "macd")   # 领先中性 → 换 supertrend 仍中性
        self.assertEqual(idle["signal"], "中性")
        self.assertIn("作废", idle["result"])


class KlinesContractTest(FakeHithinkMixin, unittest.TestCase):
    def test_index_klines_exposes_ohlc(self):
        result = hf.index_klines("000001.SH", 30)
        self.assertTrue(result["ok"], result.get("error"))
        self.assertGreater(len(result["bars"]), 0)
        bar = result["bars"][-1]
        for field in ("date_ms", "open", "high", "low", "close", "volume"):
            self.assertIsNotNone(bar.get(field), field)


class PerfShapeTest(FakeHithinkMixin, unittest.TestCase):
    """历史绩效回测（qlib 因子评测思路）：逐日重放信号对次日收益结算胜率。"""

    def test_perf_and_leaderboard_shape(self):
        report = il.analyze(force=True)
        self.assertTrue(report["ok"], report.get("error"))
        self.assertIn("leaderboard", report)
        self.assertIsInstance(report["leaderboard"], list)
        for row in report["rows"]:
            self.assertIn("perf", row)
            self.assertIn("perf_summary", row)
            for state in row["perf"].values():
                for key in ("n", "hits", "misses", "rate"):
                    self.assertIn(key, state)
                self.assertEqual(state["hits"] + state["misses"], state["n"])
            summary = row["perf_summary"]
            if summary is not None:
                self.assertGreaterEqual(summary["n"], 5)  # 样本不足不给胜率
                self.assertEqual(summary["rate"],
                                 round(summary["hits"] / summary["n"] * 100))
        # 合成 760 根 K 线必须产生真实回放样本
        self.assertTrue(report["leaderboard"], report["leaderboard"])
        top = report["leaderboard"][0]
        for key in ("key", "title", "n", "hits", "rate"):
            self.assertIn(key, top)


if __name__ == "__main__":
    unittest.main(verbosity=2)
