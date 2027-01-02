#!/usr/bin/env python3
"""「AI 港股周度走势」：大 V 六步框架 × 政策 / 跨市场数据 × 因果量价。

输出未来 7 个交易日的**研究概率**与 80% 统计区间；页面和推送用极简方向字符图展示。

方法边界
--------
1. 大 V 只使用 :mod:`big_v_analysis` 的可复核六步框架与当日新闻证据，不冒充任何个人观点。
2. 量化底座只用 t 及以前的日 K：视界 h 的标签必须满足 s + h ≤ t 才能进入样本；
   特征均值 / 方差逐期扩张，绝不做全样本标准化；运行时再做截断不变性自检。
3. 大 V 风险、政策港股指数分、美股隔夜与量能只做**有界融合修正**，不改写历史频率，
   不生成交易指令。概率是未经校准的研究估计，不是收益保证或统计置信承诺。
4. 数据不足 / 自检不通过时不给数值预测，不用旧行情或合成数据冒充实时结果。

对外接口
--------
    compute_path_signals(closes)          视界 1..7 的因果信号
    check_no_lookahead(closes)            截断不变性自检
    analyze(bars_by_symbol, ...)          结构化周度报告
    build_report(brief, ...)              接入 002 的大 V / 政策 / 行情数据
    fetch_bars(limit=260)                 复用 sources 的港股指数日 K 链路
    demo_bars_by_symbol()                 明确标注的确定性示例数据
"""
from __future__ import annotations

import json
import math
import os
from datetime import date, datetime, timedelta, timezone

COLUMN = "AI 港股周度走势"
CST = timezone(timedelta(hours=8))
HORIZON = 7
WINDOW = 20
MIN_BARS = 60
MIN_RESOLVED = 30
ANALOG_K = 8
MIN_ANALOGS = 4
PROB_FLOOR = 0.05
PROB_CAP = 0.95
DIR_UP = 0.58
DIR_DOWN = 0.42
BAND_Z = 1.2816                 # 80% 中心区间
TRADING_DAYS = 252
FEATURE_KEYS = ("ret5", "ret10", "ret20", "vol20", "dd20")
JOURNAL_FILENAME = "hk_weekly_forecast.json"
JOURNAL_MAX_ENTRIES = 240
MIN_JOURNAL_FOR_HITRATE = 10

# 当前预测窗内可确认的港交所全日休市日。未覆盖的日期按工作日顺推；
# 生产环境可在 ``next_weekdays(..., holidays=...)`` 注入完整港交所日历。
HK_MARKET_HOLIDAYS = frozenset({"2027-01-01"})

TARGETS = (
    {"key": "hsi", "symbol": "^HSI", "name": "恒生指数", "short": "恒指",
     "eastmoney": "100.HSI", "tencent": "hkHSI", "beta": 0.55, "sigma": 0.012},
    {"key": "hstech", "symbol": "^HSTECH", "name": "恒生科技", "short": "恒科",
     "eastmoney": "100.HSTECH", "tencent": "hkHSTECH", "beta": 0.75, "sigma": 0.018},
    {"key": "hsce", "symbol": "^HSCE", "name": "国企指数", "short": "国企",
     "eastmoney": "100.HSCEI", "tencent": "hkHSCEI", "beta": 0.50, "sigma": 0.013},
)

ALIASES = {
    "^HSI": "^HSI", "HSI": "^HSI", "hsi": "^HSI", "恒生指数": "^HSI",
    "^HSTECH": "^HSTECH", "HSTECH": "^HSTECH", "hstech": "^HSTECH", "恒生科技": "^HSTECH",
    "^HSCE": "^HSCE", "^HSCEI": "^HSCE", "HSCE": "^HSCE", "HSCEI": "^HSCE",
    "hsce": "^HSCE", "国企指数": "^HSCE",
}

DISCLAIMER = (
    "研究概率由历史频率与规则融合得到，未经样本外校准；大 V 情景关注度不是统计概率，"
    "区间只描述波动、不预测必然路径。仅供研究，不构成投资建议。"
)


# ======================================================================
# 数值 / 日期 / 日 K
# ======================================================================
def _num(value):
    if isinstance(value, bool) or value is None:
        return None
    try:
        value = float(value)
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) else None


def _clamp(value, low=PROB_FLOOR, high=PROB_CAP):
    return max(low, min(high, float(value)))


def _mean(values):
    values = list(values)
    return sum(values) / len(values) if values else None


def _pstdev(values):
    values = list(values)
    if len(values) < 2:
        return 0.0
    avg = sum(values) / len(values)
    return math.sqrt(sum((v - avg) ** 2 for v in values) / len(values))


def _round(value, digits=4):
    value = _num(value)
    return None if value is None else round(value, digits)


def _as_date(value):
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return datetime.strptime(str(value or "")[:10], "%Y-%m-%d").date()
    except ValueError:
        return None


def normalize_bars(rows) -> list:
    """归一化为升序日 K，按日期去重；坏行跳过，绝不补造价格。"""
    by_day = {}
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        day = _as_date(row.get("date") or row.get("day"))
        close = _num(row.get("close"))
        if day is None or close is None or close <= 0:
            continue
        by_day[day.isoformat()] = {
            "date": day.isoformat(),
            "open": _num(row.get("open")),
            "high": _num(row.get("high")),
            "low": _num(row.get("low")),
            "close": close,
            "volume": _num(row.get("volume")),
            "amount": _num(row.get("amount")),
            "source": str(row.get("source") or ""),
        }
    return [by_day[key] for key in sorted(by_day)]


def next_weekdays(base_date, n=HORIZON, holidays=None) -> list:
    """顺推 T+1..T+n，跳过周末与已知休市日（默认含 2027-01-01 元旦）。"""
    day = _as_date(base_date)
    if day is None:
        return []
    closed = set(HK_MARKET_HOLIDAYS if holidays is None else holidays)
    out = []
    while len(out) < int(n):
        day += timedelta(days=1)
        if day.weekday() < 5 and day.isoformat() not in closed:
            out.append(day.isoformat())
    return out


def direction_of(p_up):
    p_up = _clamp(p_up)
    if p_up >= DIR_UP:
        return "up"
    if p_up <= DIR_DOWN:
        return "down"
    return "neutral"


def direction_glyph(direction) -> str:
    """方向字符：只画模型方向，不伪装成实际行情。"""
    return {"up": "↑", "down": "↓", "neutral": "→"}.get(str(direction or ""), "—")


def daily_chart(targets, horizon: int = HORIZON) -> str:
    """未来若干交易日的极简字符图；不展示逐日概率、区间或日期。

    只使用现有预测结果中的 ``daily[].direction``；缺日用 ``—``，不补方向。
    """
    lines = [f"未来 {int(horizon)} 个交易日　T+1 至 T+{int(horizon)}"]
    for target in targets if isinstance(targets, list) else []:
        if not isinstance(target, dict):
            continue
        by_step = {row.get("step"): row for row in (target.get("daily") or [])
                   if isinstance(row, dict)}
        glyphs = [direction_glyph((by_step.get(step) or {}).get("direction"))
                  for step in range(1, int(horizon) + 1)]
        name = str(target.get("short") or target.get("name") or target.get("symbol") or "")
        lines.append(f"{name}　{' '.join(glyphs)}")
    return "\n".join(lines)


def direction_label(p_up, horizon=HORIZON):
    p_up = _clamp(p_up)
    direction = direction_of(p_up)
    lean = "略偏多" if p_up > 0.5 else ("略偏空" if p_up < 0.5 else "五五开")
    label = {"up": "偏多", "down": "偏空", "neutral": f"中性（{lean}）"}[direction]
    return direction, f"{label} · P({horizon}日涨) {p_up * 100:.0f}%"


# ======================================================================
# 因果信号：基准率 + 扩张特征最近邻；任何标签都必须先结算
# ======================================================================
def _features(closes, t):
    c0 = closes[t]

    def ret(k):
        prev = closes[t - k] if t - k >= 0 else None
        return (c0 / prev - 1.0) if prev and prev > 0 else 0.0

    window = closes[t - WINDOW + 1:t + 1]
    returns = [window[i] / window[i - 1] - 1.0
               for i in range(1, len(window)) if window[i - 1] > 0]
    peak = max(window) if window else c0
    return {
        "ret5": ret(5),
        "ret10": ret(10),
        "ret20": ret(WINDOW),
        "vol20": _pstdev(returns),
        "dd20": (c0 / peak - 1.0) if peak > 0 else 0.0,
    }


def _blend(z_now, candidates, resolved):
    n_res = len(resolved)
    p_base = _clamp((sum(resolved) + 1.0) / (n_res + 2.0))
    ranked = sorted(candidates, key=lambda item: sum(
        (a - b) ** 2 for a, b in zip(item[0], z_now)))[:ANALOG_K]
    n_analog = len(ranked)
    if n_analog >= MIN_ANALOGS:
        p_sim = _clamp((sum(item[1] for item in ranked) + 1.0) / (n_analog + 2.0))
        p_up = _clamp((p_base + p_sim) / 2.0)
        blended = True
    else:
        p_sim, p_up, blended = None, p_base, False
    return {"p_up": p_up, "p_base": p_base, "p_sim": p_sim,
            "n_analog": n_analog, "n_resolved": n_res, "blended": blended}


def compute_path_signals(closes, max_horizon=HORIZON) -> dict:
    """一次前向扫描计算 h=1..max_horizon 的因果信号。

    对每个 t：先登记 t 当期特征，再结算 t-h 的标签；标签 y=1[close[t] > close[t-h]]
    在 t 时刻已经可观测。因此任何一条输入都不会用到自己的未来。
    """
    closes = [_num(c) for c in (closes or [])]
    closes = [c for c in closes if c is not None and c > 0]
    n = len(closes)
    horizons = tuple(range(1, int(max_horizon) + 1))
    empty = {h: [None] * n for h in horizons}
    if n < MIN_BARS:
        return {"ok": False, "reason": f"日线样本不足（{n} < {MIN_BARS} 根）",
                "signals_by_h": empty, "first_signal": {}, "horizons": horizons}

    stats = {key: [0, 0.0, 0.0] for key in FEATURE_KEYS}  # count / mean / M2
    z_at = {}
    candidates = {h: [] for h in horizons}
    resolved = {h: [] for h in horizons}
    signals = {h: [None] * n for h in horizons}
    vol_hist = []

    for t in range(WINDOW, n):
        feats = _features(closes, t)
        z_values = []
        for key in FEATURE_KEYS:
            count, mean, m2 = stats[key]
            x = feats[key]
            count += 1
            delta = x - mean
            mean += delta / count
            m2 += delta * (x - mean)
            stats[key] = [count, mean, m2]
            variance = m2 / count if count > 1 else 0.0
            sd = math.sqrt(max(0.0, variance))
            z_values.append(0.0 if sd < 1e-12 else (x - mean) / sd)
        z_now = tuple(z_values)
        z_at[t] = z_now
        vol_hist.append(feats["vol20"])

        for h in horizons:
            s = t - h
            if s >= WINDOW:
                y = 1.0 if closes[t] > closes[s] else 0.0
                candidates[h].append((z_at[s], y, s))
                resolved[h].append(y)
            if len(resolved[h]) < MIN_RESOLVED:
                continue
            sig = _blend(z_now, candidates[h], resolved[h])
            sig["features"] = feats
            signals[h][t] = sig

    first = {h: next((i for i, sig in enumerate(signals[h]) if sig), None)
             for h in horizons}
    if all(value is None for value in first.values()):
        return {"ok": False, "reason": f"已结算样本不足（<{MIN_RESOLVED} 个）",
                "signals_by_h": signals, "first_signal": first,
                "horizons": horizons, "vol_hist": vol_hist}
    return {"ok": True, "reason": "", "signals_by_h": signals,
            "first_signal": first, "horizons": horizons, "vol_hist": vol_hist}


def compute_signals(closes, horizon=HORIZON) -> dict:
    path = compute_path_signals(closes, max_horizon=max(1, int(horizon)))
    h = int(horizon)
    return {"ok": path["ok"], "reason": path.get("reason") or "",
            "signals": (path.get("signals_by_h") or {}).get(h) or [],
            "first_signal": (path.get("first_signal") or {}).get(h),
            "vol_hist": path.get("vol_hist") or []}


def check_no_lookahead(closes, cuts=None, max_horizon=HORIZON) -> tuple:
    """截断不变性：删掉切点之后的数据，切点信号必须逐位不变。

    默认切点按**每个视界各自的首次有效信号、首次至末尾的中点、最新日**选取。
    否则短历史里长视界在早期切点全是 None，看似「3 切点 × 7 视界」，实际没有
    真正检验到 T+7；这里让每个视界都有有效切点。
    """
    closes = [_num(c) for c in (closes or [])]
    closes = [c for c in closes if c is not None and c > 0]
    n = len(closes)
    full = compute_path_signals(closes, max_horizon=max_horizon)
    if not full.get("ok"):
        return False, full.get("reason") or "信号不可计算"
    horizons = tuple(full.get("horizons") or ())
    if cuts is None:
        cut_set = set()
        for h in horizons:
            first = (full.get("first_signal") or {}).get(h)
            if first is None:
                continue
            k0 = max(first, MIN_BARS - 1)
            cut_set.update((k0, k0 + max(0, (n - 1 - k0)) // 2, n - 1))
        cuts = sorted(cut_set)
    else:
        cuts = list(cuts)
    if not cuts:
        return False, "没有可用于截断自检的有效切点"
    keys = ("p_up", "p_base", "p_sim", "n_analog", "n_resolved")
    valid_pairs = 0
    for cut in cuts:
        if cut < MIN_BARS - 1 or cut >= n:
            return False, f"切点 {cut} 越界"
        truncated = compute_path_signals(closes[:cut + 1], max_horizon=max_horizon)
        for h in horizons:
            a = (full["signals_by_h"].get(h) or [None] * n)[cut]
            b = ((truncated.get("signals_by_h") or {}).get(h) or [None] * (cut + 1))[cut]
            if a is None and b is None:
                continue
            if a is None or b is None:
                return False, f"切点 {cut} 视界 {h} 信号存在性被未来数据改变"
            for key in keys:
                if a.get(key) != b.get(key):
                    return False, f"切点 {cut} 视界 {h} 的 {key} 被未来数据改变"
            valid_pairs += 1
    if valid_pairs < len(horizons):
        return False, f"有效截断检验不足（{valid_pairs} < {len(horizons)} 个视界）"
    return True, f"{len(cuts)} 个切点 × {len(horizons)} 个视界逐位一致"


def _rsi14(closes):
    if len(closes) < 15:
        return None
    gains, losses = [], []
    for i in range(1, len(closes)):
        change = closes[i] - closes[i - 1]
        gains.append(max(change, 0.0))
        losses.append(max(-change, 0.0))
    avg_gain = sum(gains[:14]) / 14
    avg_loss = sum(losses[:14]) / 14
    for gain, loss in zip(gains[14:], losses[14:]):
        avg_gain = (avg_gain * 13 + gain) / 14
        avg_loss = (avg_loss * 13 + loss) / 14
    if avg_loss <= 1e-12:
        return 100.0 if avg_gain > 0 else 50.0
    rs = avg_gain / avg_loss
    return 100.0 - 100.0 / (1.0 + rs)


def _historical_quantiles(closes, horizon=HORIZON, min_samples=30):
    returns = []
    for i in range(len(closes) - horizon):
        if closes[i] > 0:
            returns.append(closes[i + horizon] / closes[i] - 1.0)
    if len(returns) < min_samples:
        return None
    returns.sort()

    def quantile(p):
        pos = (len(returns) - 1) * p
        lo = int(math.floor(pos))
        hi = min(lo + 1, len(returns) - 1)
        return returns[lo] + (returns[hi] - returns[lo]) * (pos - lo)

    return {"q05": quantile(0.05), "q50": quantile(0.50),
            "q95": quantile(0.95), "n": len(returns)}


def _backtest(closes, signals, horizon=HORIZON):
    probs, outcomes = [], []
    for t, sig in enumerate(signals or []):
        if not sig or t + horizon >= len(closes):
            continue
        outcome = 1.0 if closes[t + horizon] > closes[t] else 0.0
        probs.append(sig["p_up"])
        outcomes.append(outcome)
    n = len(probs)
    result = {"n": n, "hit_rate": None, "brier": None, "up_rate": None,
              "base_rate": None, "note": ""}
    if not n:
        result["note"] = "尚无已到期样本"
        return result
    result["up_rate"] = sum(outcomes) / n
    result["base_rate"] = max(result["up_rate"], 1.0 - result["up_rate"])
    if n < 10:
        result["note"] = f"样本不足 10 期（{n} 期），只报样本量"
        return result
    hits = sum(1 for p, y in zip(probs, outcomes) if (p >= 0.5) == (y >= 0.5))
    result["hit_rate"] = hits / n
    result["brier"] = sum((p - y) ** 2 for p, y in zip(probs, outcomes)) / n
    result["note"] = "样本内推进式体检，不等于未来收益"
    return result


# ======================================================================
# 框架融合：技术面为主，大 V / 政策 / 美股 / 量能有界修正
# ======================================================================
def _policy_hk(policy):
    impact = (policy or {}).get("market_impact") or {}
    for market in impact.get("markets") or []:
        if str(market.get("name") or "") == "港股":
            score = _num(market.get("score"))
            if score is not None:
                return {"present": True, "score": score,
                        "bias": market.get("bias") or "中性",
                        "as_of": impact.get("as_of") or impact.get("end") or ""}
    return {"present": False, "score": None, "bias": "", "as_of": ""}


def _big_v_overlay(big_v):
    big_v = big_v or {}
    risk = _num(big_v.get("risk_score"))
    if risk is None or big_v.get("status") == "证据不足":
        return {"present": False, "risk_score": risk, "risk_label": "",
                "headline": "", "themes": [], "scenarios": []}
    themes = [str(x) for x in (big_v.get("themes") or [])[:3]]
    scenarios = [{"key": s.get("key"), "label": s.get("label"),
                  "weight": s.get("weight"), "trigger": s.get("trigger")}
                 for s in (big_v.get("scenarios") or []) if isinstance(s, dict)]
    falsifiers = [str(x) for x in (big_v.get("falsifiers") or []) if x]
    return {"present": True, "risk_score": risk,
            "risk_label": big_v.get("risk_label") or "",
            "headline": big_v.get("headline") or "", "themes": themes,
            "scenarios": scenarios, "falsifiers": falsifiers}


def _technical_scores(closes, bars, us_market, target):
    feats = _features(closes, len(closes) - 1)
    close = closes[-1]
    daily_vol = feats["vol20"]
    sigma20 = max(daily_vol * math.sqrt(WINDOW), 0.005)
    z = max(-4.0, min(4.0, feats["ret20"] / sigma20))
    if abs(z) <= 2.0:
        momentum = 0.30 * z
        momentum_desc = f"20 日动量 {feats['ret20'] * 100:+.1f}%（{z:+.2f}σ，延续区）"
    else:
        sign = 1.0 if z > 0 else -1.0
        momentum = sign * (0.60 - 0.35 * (abs(z) - 2.0))
        momentum_desc = f"20 日动量 {feats['ret20'] * 100:+.1f}%（{z:+.2f}σ，回归修正）"
    momentum = max(-1.5, min(1.5, momentum))

    ma20 = _mean(closes[-20:]) if len(closes) >= 20 else None
    ma60 = _mean(closes[-60:]) if len(closes) >= 60 else None
    lo20, hi20 = min(closes[-20:]), max(closes[-20:])
    trend = 0.0
    trend_bits = []
    if ma20:
        trend += math.tanh((close / ma20 - 1.0) * 15.0) * 0.6
        trend_bits.append(f"MA20 偏离 {(close / ma20 - 1.0) * 100:+.1f}%")
    if ma60:
        trend += math.tanh((close / ma60 - 1.0) * 10.0) * 0.4
    if hi20 > lo20:
        position = (close - lo20) / (hi20 - lo20)
        trend += (position - 0.5) * 0.8
        trend_bits.append(f"20 日通道 {position * 100:.0f}%")
    trend = max(-1.5, min(1.5, trend))

    rsi = _rsi14(closes)
    if rsi is None:
        reversal, reversal_desc, present_rev = 0.0, "RSI 样本不足", False
    elif rsi > 70:
        reversal = max(-1.5, -(rsi - 70.0) / 30.0 * 1.2)
        reversal_desc = f"RSI14 {rsi:.1f} 超买，回归压力"
        present_rev = True
    elif rsi < 30:
        reversal = min(1.5, (30.0 - rsi) / 30.0 * 1.2)
        reversal_desc = f"RSI14 {rsi:.1f} 超卖，反弹动能"
        present_rev = True
    else:
        reversal = (50.0 - rsi) / 50.0 * 0.25
        reversal_desc = f"RSI14 {rsi:.1f} 中性"
        present_rev = True

    us_pcts = []
    us_source = str((us_market or {}).get("source") or "")
    if us_source and us_source != "snapshot":
        for row in (us_market or {}).get("indices") or []:
            pct = _num(row.get("pct"))
            if pct is not None:
                us_pcts.append(pct)
    carry_present = bool(us_pcts)
    avg_us = _mean(us_pcts) or 0.0
    carry = max(-1.5, min(1.5, target["beta"] * avg_us / 1.1))
    carry_desc = (f"美股隔夜均值 {avg_us:+.2f}% × β{target['beta']:.2f}"
                  if carry_present else "实时美股隔夜数据缺席")

    amounts = [b.get("amount") for b in bars[-20:] if _num(b.get("amount")) and b["amount"] > 0]
    volume_present = len(amounts) >= 10
    volume = 0.0
    volume_desc = "成交额样本不足"
    if volume_present:
        recent = _mean(amounts[-5:])
        base = _mean(amounts)
        ratio = recent / base if base and base > 0 else 1.0
        ret5 = closes[-1] / closes[-6] - 1.0 if len(closes) > 5 and closes[-6] > 0 else 0.0
        sign = 1.0 if ret5 > 0 else (-1.0 if ret5 < 0 else 0.0)
        volume = max(-1.0, min(1.0, sign * math.tanh((ratio - 1.0) * 2.0) * 0.8))
        volume_desc = f"近 5 日均额 / 20 日均额 {ratio:.2f}，5 日涨跌 {ret5 * 100:+.1f}%"

    return {
        "momentum": {"score": momentum, "present": True, "driver": momentum_desc},
        "trend": {"score": trend, "present": True, "driver": " · ".join(trend_bits)},
        "reversal": {"score": reversal, "present": present_rev, "driver": reversal_desc},
        "carry": {"score": carry, "present": carry_present, "driver": carry_desc},
        "volume": {"score": volume, "present": volume_present, "driver": volume_desc},
        "indicators": {"ma20": ma20, "ma60": ma60, "lo20": lo20, "hi20": hi20,
                       "rsi14": rsi, "vol20_daily": daily_vol,
                       "vol20_ann": daily_vol * math.sqrt(TRADING_DAYS)},
    }


def _fuse_components(scores, big_v, policy, target):
    big_v_score = big_v_policy_score(big_v, policy)
    components = [
        ("momentum", "动量 / 回归", 0.25, scores["momentum"]),
        ("trend", "均线 / 通道", 0.20, scores["trend"]),
        ("reversal", "RSI 反转", 0.10, scores["reversal"]),
        ("carry", "美股隔夜", 0.10, scores["carry"]),
        ("volume", "量能确认", 0.05, scores["volume"]),
        ("big_v", "大 V 六步框架", 0.20, big_v_score),
        ("policy", "政策传导", 0.10, (policy or {}).get("overlay") or {}),
    ]
    rows = []
    weighted = 0.0
    total_weight = 0.0
    signed_weight = 0.0
    for key, label, weight, payload in components:
        present = bool((payload or {}).get("present"))
        score = max(-1.5, min(1.5, float((payload or {}).get("score") or 0.0)))
        rows.append({"key": key, "label": label, "weight": weight,
                     "present": present, "score": round(score, 3),
                     "driver": (payload or {}).get("driver") or ""})
        if not present:
            continue
        weighted += weight * score
        total_weight += weight
        signed_weight += weight * (1 if score > 0.05 else (-1 if score < -0.05 else 0))
    composite = weighted / total_weight if total_weight else 0.0
    agreement = abs(signed_weight) / total_weight if total_weight else 0.0
    shrink = 0.75 + 0.25 * agreement
    delta7 = 0.12 * math.tanh(composite) * shrink
    return {"components": rows, "composite": composite,
            "agreement": agreement, "shrink": shrink, "delta7": delta7,
            "weight_used": total_weight}


def big_v_policy_score(big_v, policy):
    if big_v.get("present"):
        risk = float(big_v.get("risk_score") or 50)
        score = max(-1.5, min(1.5, (50.0 - risk) / 30.0))
        theme = "、".join(big_v.get("themes") or []) or "跨领域"
        driver = f"风险评分 {risk:.0f}（{big_v.get('risk_label') or '—'}）· {theme}"
    else:
        score = 0.0
        driver = "当日大 V 证据不足，不参与方向修正"
    return {"present": bool(big_v.get("present")), "score": score, "driver": driver}


def _policy_overlay(policy):
    if not policy.get("present"):
        return {"present": False, "score": 0.0, "driver": "政策港股指数分缺席"}
    score = max(-1.5, min(1.5, float(policy.get("score") or 0.0) / 1.5))
    return {"present": True, "score": score,
            "driver": f"近 30 日政策港股指数分 {float(policy.get('score') or 0):+.2f}（{policy.get('bias') or '中性'}）"}


def _vol_percentile(vol_hist):
    if len(vol_hist) < 2:
        return None
    current = vol_hist[-1]
    past = vol_hist[:-1]
    return sum(1 for value in past if value <= current) / len(past)


def _target_report(target, bars, big_v, policy, us_market):
    closes = [bar["close"] for bar in bars]
    path = compute_path_signals(closes, max_horizon=HORIZON)
    if not path.get("ok"):
        return None, path.get("reason") or "因果信号不可计算"
    signals = path["signals_by_h"]
    if any(not signals[h][-1] for h in range(1, HORIZON + 1)):
        missing = [str(h) for h in range(1, HORIZON + 1) if not signals[h][-1]]
        return None, f"视界 {'、'.join(missing)} 的已结算样本不足"
    ok, check_note = check_no_lookahead(closes)
    if not ok:
        return None, f"未来函数自检未通过：{check_note}"

    scores = _technical_scores(closes, bars, us_market, target)
    policy_wrap = dict(policy or {})
    policy_wrap["overlay"] = _policy_overlay(policy)
    fusion = _fuse_components(scores, big_v, policy_wrap, target)
    indicators = scores["indicators"]
    base_date = bars[-1]["date"]
    target_dates = next_weekdays(base_date, HORIZON)
    quantiles = _historical_quantiles(closes, HORIZON)
    daily = []
    for h in range(1, HORIZON + 1):
        sig = signals[h][-1]
        delta = fusion["delta7"] * math.sqrt(h / HORIZON)
        p_final = _clamp(sig["p_up"] + delta)
        direction, label = direction_label(p_final, h)
        sigma = (sig.get("features") or {}).get("vol20") or 0.0
        span = BAND_Z * sigma * math.sqrt(h) if sigma else None
        daily.append({
            "step": h, "date": target_dates[h - 1] if h - 1 < len(target_dates) else "",
            "p_up": round(p_final, 4), "causal_p_up": round(sig["p_up"], 4),
            "fusion_delta": round(delta, 4), "direction": direction, "label": label,
            "band_low": round(closes[-1] * (1 - span), 2) if span else None,
            "band_high": round(closes[-1] * (1 + span), 2) if span else None,
            "p_base": sig.get("p_base"), "p_sim": sig.get("p_sim"),
            "n_resolved": sig.get("n_resolved"), "n_analog": sig.get("n_analog"),
            "blended": bool(sig.get("blended")),
        })
    weekly = daily[-1]
    close = closes[-1]
    ret5 = close / closes[-6] - 1.0 if len(closes) > 5 and closes[-6] > 0 else None
    ret20 = close / closes[-21] - 1.0 if len(closes) > 20 and closes[-21] > 0 else None
    ret60 = close / closes[-61] - 1.0 if len(closes) > 60 and closes[-61] > 0 else None
    causal7 = signals[HORIZON][-1]
    vol_pct = _vol_percentile(path.get("vol_hist") or [])
    technical = {
        "ret5": ret5, "ret20": ret20, "ret60": ret60,
        "rsi14": indicators["rsi14"], "vol20_ann": indicators["vol20_ann"],
        "vol_percentile": vol_pct, "ma20": indicators["ma20"],
        "ma60": indicators["ma60"], "lo20": indicators["lo20"],
        "hi20": indicators["hi20"],
        "support": indicators["lo20"], "resistance": indicators["hi20"],
    }
    report = {
        "key": target["key"], "symbol": target["symbol"], "name": target["name"],
        "short": target["short"], "close": round(close, 2), "as_of": base_date,
        "p_up": weekly["p_up"], "direction": weekly["direction"],
        "label": weekly["label"], "causal_p_up": weekly["causal_p_up"],
        "fusion_delta": round(weekly["p_up"] - weekly["causal_p_up"], 4),
        "daily": daily, "technical": technical,
        "causal": {"p_base": causal7.get("p_base"), "p_sim": causal7.get("p_sim"),
                   "n_resolved": causal7.get("n_resolved"),
                   "n_analog": causal7.get("n_analog"),
                   "blended": bool(causal7.get("blended"))},
        "fusion": {"composite": round(fusion["composite"], 4),
                   "agreement": round(fusion["agreement"], 3),
                   "shrink": round(fusion["shrink"], 3),
                   "delta7": round(fusion["delta7"], 4),
                   "components": fusion["components"]},
        "band80": {"low": weekly["band_low"], "high": weekly["band_high"],
                   "z": BAND_Z},
        "historical7": quantiles,
        "backtest": _backtest(closes, signals[HORIZON]),
        "self_check": {"ok": True, "note": check_note},
        "bars_n": len(bars),
        "data_source": bars[-1].get("source") or "",
    }
    return report, ""


def _summary(targets, big_v, policy, as_of):
    if not targets:
        return {"headline": "行情数据不足，不生成港股周度数值预测。",
                "consensus": "数据不足", "direction_counts": {"up": 0, "down": 0, "neutral": 0}}
    counts = {"up": 0, "down": 0, "neutral": 0}
    for target in targets:
        counts[target["direction"]] = counts.get(target["direction"], 0) + 1
    if counts["up"] == len(targets):
        consensus = "三指数共振偏多" if len(targets) == 3 else "主要指数偏多"
    elif counts["down"] == len(targets):
        consensus = "三指数同步偏空" if len(targets) == 3 else "主要指数偏空"
    else:
        consensus = "指数信号分化"
    lead = max(targets, key=lambda item: abs(item["p_up"] - 0.5))
    bits = [f"{t['short']} {t['p_up'] * 100:.0f}%" for t in targets]
    macro = ""
    if big_v.get("present"):
        macro = f"；大 V 风险 {big_v.get('risk_score'):.0f}（{big_v.get('risk_label') or '—'}）"
    if policy.get("present"):
        macro += f"，政策港股分 {float(policy.get('score') or 0):+.2f}"
    headline = (
        f"锚定 {as_of} 收盘，未来 7 个交易日研究概率：{'、'.join(bits)}"
        f"（{consensus}），{lead['short']}弹性最明显{macro}。"
        "数字表示上涨方向的研究估计，不是确定性点位预测。"
    )
    return {"headline": headline, "consensus": consensus, "direction_counts": counts,
            "lead": lead["short"], "average_p_up": round(_mean(t["p_up"] for t in targets) or 0.5, 4)}


def _framework_layers(big_v, policy, us_market, targets):
    lead = targets[0] if targets else {}
    components = (lead.get("fusion") or {}).get("components") or []
    by_key = {row["key"]: row for row in components}
    return [
        {"key": "big_v", "label": "大 V 六步框架",
         "role": "政治 / 地缘 / 经济 → 风险溢价修正",
         "present": bool(big_v.get("present")),
         "detail": (big_v.get("headline") or "") if big_v.get("present") else "当日证据不足",
         "weight": 0.20, "score": (by_key.get("big_v") or {}).get("score")},
        {"key": "policy", "label": "政策传导",
         "role": "近 30 日全球政策 → 港股贴现率 / 盈利预期",
         "present": bool(policy.get("present")),
         "detail": (by_key.get("policy") or {}).get("driver") or "政策港股分缺席",
         "weight": 0.10, "score": (by_key.get("policy") or {}).get("score")},
        {"key": "global", "label": "跨市场隔夜",
         "role": "美股三指 → 港股次日风险偏好",
         "present": bool((by_key.get("carry") or {}).get("present")),
         "detail": (by_key.get("carry") or {}).get("driver") or "实时数据缺席",
         "weight": 0.10, "score": (by_key.get("carry") or {}).get("score")},
        {"key": "causal", "label": "因果量价",
         "role": "扩张基准率 + 20 日特征最近邻 + 动量 / 均线 / RSI / 量能",
         "present": bool(targets),
         "detail": "每个视界独立结算，运行时通过截断不变性自检",
         "weight": 0.60, "score": (lead.get("fusion") or {}).get("composite")},
    ]


def _falsifiers(big_v, targets):
    """框架证伪 + 每个指数各自的技术失效位；触发后应改假设，不解释成噪声。"""
    out = []
    raw = [str(x).strip() for x in (big_v.get("falsifiers") or []) if str(x).strip()]
    # big_v_analysis 同时列「观察指标」和真正的条件句；周度卡优先带真正的证伪。
    conditional = [item for item in raw if item.startswith("若")]
    for item in (conditional or raw)[:2]:
        if item not in out:
            out.append(item)
    for target in targets:
        technical = target.get("technical") or {}
        name = target.get("name") or target.get("short") or "指数"
        if target.get("direction") == "up" and _num(technical.get("lo20")) is not None:
            item = (f"若{name}跌破 20 日低点 {float(technical['lo20']):.2f}，"
                    "当前偏多假设需下修，而不是把区间外波动解释成噪声。")
        elif target.get("direction") == "down" and _num(technical.get("ma20")) is not None:
            item = (f"若{name}重新站上 20 日均线 {float(technical['ma20']):.2f} 且量能确认，"
                    "当前偏空假设需下修。")
        else:
            item = (f"若{name}连续收于 80% 区间之外，应重估波动与模型，"
                    "不把单边突破解释成确定性趋势。")
        if item not in out:
            out.append(item)
    out.append("留痕满 7 个交易日后按真实收盘结算；样本 <10 只报样本量，"
               "不以单次命中或落空证明模型有效。")
    return out[:6]


# ======================================================================
# 留痕：先签发（settled=False），满 7 个交易日后用真实 K 线结算
# ======================================================================
def load_journal(path=None):
    if not path or not os.path.isfile(path):
        return {"version": 1, "entries": []}
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        if isinstance(data, dict) and isinstance(data.get("entries"), list):
            return data
    except (OSError, ValueError, TypeError):
        pass
    return {"version": 1, "entries": []}


def save_journal(path, journal):
    if not path:
        return False
    try:
        entries = journal.get("entries")
        if isinstance(entries, list) and len(entries) > JOURNAL_MAX_ENTRIES:
            journal["entries"] = entries[-JOURNAL_MAX_ENTRIES:]
        tmp = f"{path}.tmp"
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump(journal, handle, ensure_ascii=False, sort_keys=True)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
        return True
    except OSError:
        return False


def _settle_entries(entries, bars_by_symbol):
    resolved = 0
    for entry in entries:
        if not isinstance(entry, dict) or entry.get("settled"):
            continue
        bars = bars_by_symbol.get(entry.get("symbol")) or []
        dates = [bar["date"] for bar in bars]
        if entry.get("base_date") not in dates:
            continue
        base_index = dates.index(entry["base_date"])
        target_index = base_index + int(entry.get("target_sessions") or HORIZON)
        if target_index >= len(bars) or bars[base_index]["close"] <= 0:
            continue
        actual = bars[target_index]["close"] / bars[base_index]["close"] - 1.0
        p_up = float(entry.get("p_up") or 0.5)
        entry.update({
            "settled": True, "settle_date": bars[target_index]["date"],
            "actual_ret": actual,
            "actual_dir": "up" if actual > 0 else ("down" if actual < 0 else "flat"),
            "hit": bool(p_up >= 0.5) == (actual > 0),
            "brier": (p_up - (1.0 if actual > 0 else 0.0)) ** 2,
        })
        resolved += 1
    return resolved


def journal_stats(entries):
    settled = [entry for entry in entries if isinstance(entry, dict) and entry.get("settled")]
    n = len(settled)
    stats = {"n": n, "standing": len([e for e in entries if isinstance(e, dict)
                                       and not e.get("settled")]),
             "hit_rate": None, "brier": None, "hits": 0,
             "note": ""}
    if not n:
        stats["note"] = "暂无已满 7 个交易日的结算样本"
        return stats
    hits = sum(1 for entry in settled if entry.get("hit"))
    stats["hits"] = hits
    if n < MIN_JOURNAL_FOR_HITRATE:
        stats["note"] = f"已结算 {n} 条，样本 <{MIN_JOURNAL_FOR_HITRATE}，只报样本量"
        return stats
    stats["hit_rate"] = hits / n
    stats["brier"] = sum(float(entry.get("brier") or 0.0) for entry in settled) / n
    stats["note"] = "推进式真实结算；历史命中率不代表未来"
    return stats


def update_journal(path, report, bars_by_symbol, now=None):
    """先结算旧预测，再按最新收盘签发；同标的 + 同锚定日幂等。"""
    journal = load_journal(path)
    entries = journal.setdefault("entries", [])
    resolved = _settle_entries(entries, bars_by_symbol)
    now = now or datetime.now(CST)
    issued = 0
    if report.get("available"):
        for target in report.get("targets") or []:
            if any(isinstance(entry, dict)
                   and entry.get("symbol") == target.get("symbol")
                   and entry.get("base_date") == target.get("as_of")
                   for entry in entries):
                continue
            entries.append({
                "symbol": target["symbol"], "name": target["name"],
                "base_date": target["as_of"], "target_sessions": HORIZON,
                "p_up": target["p_up"], "causal_p_up": target["causal_p_up"],
                "fusion_delta": target["fusion_delta"],
                "issued_at": now.strftime("%Y-%m-%d %H:%M:%S%z"),
                "settled": False,
            })
            issued += 1
    if resolved or issued:
        journal["updated_cst"] = now.strftime("%Y-%m-%d %H:%M:%S%z")
        save_journal(path, journal)
    return {"resolved": resolved, "issued": issued, **journal_stats(entries)}


# ======================================================================
# 总报告
# ======================================================================
def _select_bars(bars_by_symbol):
    selected = {}
    aliases = {}
    for key, rows in (bars_by_symbol or {}).items():
        symbol = ALIASES.get(str(key), str(key))
        bars = normalize_bars(rows)
        if bars:
            aliases[symbol] = bars
    for target in TARGETS:
        bars = aliases.get(target["symbol"])
        if bars:
            selected[target["symbol"]] = bars
    return selected


def analyze(bars_by_symbol, big_v=None, policy=None, us_market=None,
            as_of=None, demo=False, journal_path=None, record=False,
            now=None):
    big_v = _big_v_overlay(big_v)
    policy = _policy_hk(policy)
    selected = _select_bars(bars_by_symbol)
    targets, missing, reasons = [], [], []
    for target in TARGETS:
        bars = selected.get(target["symbol"])
        if not bars:
            missing.append(target["name"])
            continue
        if as_of:
            bars = [bar for bar in bars if bar["date"] <= str(as_of)]
        if len(bars) < MIN_BARS:
            missing.append(f"{target['name']}（{len(bars)} 根）")
            continue
        item, reason = _target_report(target, bars, big_v, policy, us_market)
        if item:
            targets.append(item)
        else:
            missing.append(f"{target['name']}（{reason}）")
            reasons.append(reason)
    data_dates = sorted({bar["date"] for bars in selected.values() for bar in bars})
    latest = str(as_of or (data_dates[-1] if data_dates else ""))
    sources_used = sorted({bar.get("source") or "unknown" for bars in selected.values()
                           for bar in bars if bar.get("source")})
    if not targets:
        return {
            "column": COLUMN, "available": False, "as_of": latest,
            "horizon": HORIZON, "targets": [], "missing": missing,
            "reason": "；".join(reasons) or "三只港股指数均无足够日 K 数据",
            "big_v": big_v, "policy": policy, "demo": bool(demo),
            "disclaimer": DISCLAIMER,
        }
    summary = _summary(targets, big_v, policy, targets[0]["as_of"])
    report = {
        "column": COLUMN, "available": True, "as_of": targets[0]["as_of"],
        "horizon": HORIZON, "headline": summary["headline"],
        "summary": summary, "targets": targets, "missing": missing,
        "big_v": big_v, "policy": policy,
        "framework_layers": _framework_layers(big_v, policy, us_market, targets),
        "falsifiers": _falsifiers(big_v, targets),
        "data": {"sources": sources_used, "bars": {t["symbol"]: t["bars_n"] for t in targets},
                 "latest": latest, "live": not demo and bool(sources_used)
                 and "snapshot" not in sources_used and "demo" not in sources_used},
        "method": ("大 V 六步框架 / 政策 / 美股隔夜 / 量能做有界融合，"
                   "底座为每个视界独立结算的扩张基准率 + 20 日特征最近邻（s+h≤t）"
                   "与推进式截断自检；概率夹在 5%~95%。"),
        "disclaimer": DISCLAIMER, "demo": bool(demo),
    }
    if record and journal_path:
        report["journal"] = update_journal(journal_path, report, selected, now=now)
    elif journal_path:
        report["journal"] = journal_stats(load_journal(journal_path).get("entries") or [])
    return report


def fetch_bars(limit=260):
    """复用 sources 的港股指数日 K 主备链路（不在模块导入时触发网络）。"""
    import sources
    return sources.fetch_hk_weekly_klines(limit=limit)


def build_report(brief, bars_by_symbol=None, big_v=None, policy=None,
                 us_market=None, as_of=None, demo=False, journal_path=None,
                 record=False, now=None):
    """接入 002：大 V + 政策 + 实时港股日 K + 美股隔夜，生成周度报告。"""
    import sources
    if bars_by_symbol is None:
        bars_by_symbol = fetch_bars()
    if big_v is None:
        big_v = sources.analyze_big_v(brief or {})
    if policy is None:
        policy = sources.analyze_policy(brief or {}, deep=False)
    if us_market is None:
        try:
            us_market = sources.get_us_market()
        except Exception:
            us_market = None
    return analyze(bars_by_symbol, big_v=big_v, policy=policy,
                   us_market=us_market, as_of=as_of, demo=demo,
                   journal_path=journal_path, record=record, now=now)


# ======================================================================
# 明确标注的示例数据 / Markdown / CLI
# ======================================================================
def demo_bars_by_symbol(n=180):
    """确定性合成数据，仅用于页面与测试；报告会带 demo=True。"""
    end = date(2026, 12, 31)
    days = []
    cursor = end
    while len(days) < int(n):
        if cursor.weekday() < 5:
            days.append(cursor.isoformat())
        cursor -= timedelta(days=1)
    days.reverse()
    result = {}
    for target in TARGETS:
        base = {"^HSI": 22773.48, "^HSTECH": 3528.55, "^HSCE": 7753.47}[target["symbol"]]
        raw = []
        for i in range(len(days)):
            wave = 0.055 * math.sin(i / 13.0) + 0.018 * math.cos(i / 4.7)
            drift = 0.0007 * i
            raw.append(base * (0.89 + wave + drift))
        scale = base / raw[-1]
        rows = []
        for i, (day, value) in enumerate(zip(days, raw)):
            close = value * scale
            rows.append({"date": day, "open": close * 0.998,
                         "high": close * 1.008, "low": close * 0.992,
                         "close": round(close, 4), "volume": 1000000 + i * 1000,
                         "amount": 1.0e9 * (1.0 + 0.2 * math.sin(i / 6.0)),
                         "source": "demo"})
        result[target["symbol"]] = rows
    return result


def demo_big_v():
    return {"status": "有证据", "risk_score": 58, "risk_label": "胶着拉锯",
            "headline": "示例：能源与利率约束仍在，风险情景和缓和情景并存。",
            "themes": ["能源咽喉与基础设施", "通胀、央行与债务"],
            "scenarios": [
                {"key": "base", "label": "基准 · 边谈边压", "weight": 52,
                 "trigger": "谈判与有限压力并存"},
                {"key": "escalation", "label": "升级 · 基础设施受扰", "weight": 30,
                 "trigger": "实际供应中断或报复扩大"},
                {"key": "detente", "label": "缓和 · 风险溢价回落", "weight": 18,
                 "trigger": "可核查缓和与能源价格回落"}],
            "falsifiers": ["若可核查停火、能源价格与保险费率连续回落，应下调升级情景关注度。"],
            "counts": {"items": 3, "mentions": 4, "sources": 3}}


def to_markdown(report):
    lines = [f"# {report.get('column', COLUMN)}", ""]
    if not report.get("available"):
        lines.append(f"数据不足：{report.get('reason') or '不生成数值预测'}")
        return "\n".join(lines)
    lines += [report.get("headline") or "", "",
              "| 指数 | 收盘 | P(7日涨) | 方向 | 因果基准 | 融合修正 | 80% 区间 |",
              "|---|---:|---:|---|---:|---:|---|"]
    for target in report.get("targets") or []:
        band = target.get("band80") or {}
        lines.append(
            f"| {target['name']} | {target['close']:.2f} | {target['p_up'] * 100:.0f}% | "
            f"{target['direction']} | {target['causal_p_up'] * 100:.0f}% | "
            f"{target['fusion_delta'] * 100:+.1p}pp | "
            f"{band.get('low')} – {band.get('high')} |")
    lines += ["", "## 未来 7 个交易日"]
    for target in report.get("targets") or []:
        lines.append(f"\n### {target['name']}")
        for row in target.get("daily") or []:
            lines.append(f"- T+{row['step']} {row['date']}：P(涨) {row['p_up'] * 100:.0f}%"
                         f"，80% 区间 {row.get('band_low')} – {row.get('band_high')}")
    lines += ["", "## 融合框架"]
    for layer in report.get("framework_layers") or []:
        lines.append(f"- {layer['label']}：{'参与' if layer.get('present') else '缺席'}；"
                     f"{layer.get('detail') or ''}")
    lines += ["", "## 证伪条件"]
    for item in report.get("falsifiers") or []:
        lines.append(f"- {item}")
    lines += ["", report.get("disclaimer") or DISCLAIMER]
    return "\n".join(lines)


def main(argv=None):
    import argparse
    parser = argparse.ArgumentParser(description=COLUMN)
    parser.add_argument("--demo", action="store_true", help="使用明确标注的确定性合成数据")
    parser.add_argument("--json", action="store_true", help="输出 JSON")
    parser.add_argument("--record", action="store_true", help="写入预测留痕")
    parser.add_argument("--history", default=os.environ.get("HK_WEEKLY_FORECAST_PATH", ""))
    args = parser.parse_args(argv)
    if args.demo:
        report = analyze(demo_bars_by_symbol(), big_v=demo_big_v(),
                         policy={"market_impact": {"markets": [
                             {"name": "港股", "score": 0.6, "bias": "中性偏多"}]}},
                         us_market={"source": "demo", "indices": [
                             {"name": "标普500", "pct": 0.4},
                             {"name": "纳斯达克", "pct": 0.6},
                             {"name": "道琼斯", "pct": 0.2}]},
                         demo=True, journal_path=args.history, record=args.record)
    else:
        report = build_report({}, journal_path=args.history, record=args.record)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(to_markdown(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
