#!/usr/bin/env python3
"""指标公式库 × 同花顺日K 实测：10 个指标 → 看盘四指数的「结果 / 解读 / 调研」。

定位（2026-12-07 用户需求）：推送要的不是公式库本身（那是过程），而是**用公式库
分析同花顺数据的结果**——每个指标在每个指数上给出可复算的结论，再汇总解读与调研。

数据与口径：

- 同花顺 a-share-index 日 K（2022-01-04 起，OHLCV），看盘四指数：
  上证指数 000001.SH / 深证成指 399001.SZ / 创业板指 399006.SZ / 科创50 000688.SH。
- 直接计算：半神 MACD、ATR、Vegas 隧道、ADX、超级趋势、努力与结果（日K近似）、
  成交量分布 POC（60 日量能按振幅均摊近似）。
- 近似代理（结果里显式标「近似」）：洛伦兹分类 → 库内方向指标的一致性投票；
  聪明钱 SMC → 日K摆动结构（BOS / CHoCH / 平衡区）；三十合一 → 领先 + 确认共振计数。
- 无 key / 接口失败 → ``{ok: False, error}``；上层不放卡，绝不阻塞推送。
- 结果只陈述计算事实与库内规则的对照；卡片文字遵守 meta_text 规则（不写说明 / 注解类句式）。

命令行：``python3 indicator_lab.py [--json]``（需要 HITHINK_FINANCE_API_KEY）。
"""
from __future__ import annotations

import json
import time
from concurrent.futures import ThreadPoolExecutor

import hithink_feeds

SOURCE = hithink_feeds.SOURCE
# (thscode, 全名, 卡片短名) —— 顺序即卡片展示顺序
LAB_INDICES = (
    ("000001.SH", "上证指数", "上证"),
    ("399001.SZ", "深证成指", "深成"),
    ("399006.SZ", "创业板指", "创业板"),
    ("000688.SH", "科创50", "科创50"),
)
LOOKBACK_DAYS = 1830           # 覆盖 2022-01-04 起全部日K（Vegas EMA676 需要长样本）
CACHE_TTL_S = 600              # 同一次生成内多档重渲染只打一次接口
_EPS = 1e-12

_CACHE: dict = {"key": None, "ts": 0.0, "value": None}


def clear_cache() -> None:
    """清掉 analyze() 缓存（测试注入 GET_JSON 前后调用）。"""
    _CACHE["key"] = None
    _CACHE["ts"] = 0.0
    _CACHE["value"] = None


# ---------------------------------------------------------------- 基础序列计算
def _ema(values: list, n: int) -> list:
    """EMA（SMA 种子）；样本不足返回等长 None。"""
    out = [None] * len(values)
    if len(values) < n:
        return out
    seed = sum(values[:n]) / n
    out[n - 1] = seed
    k = 2.0 / (n + 1)
    prev = seed
    for i in range(n, len(values)):
        prev = values[i] * k + prev * (1 - k)
        out[i] = prev
    return out


def _ema_from(values: list, n: int) -> list:
    """对带 None 前缀的序列（如 MACD 线）在非 None 段上求 EMA，再对齐回原长度。"""
    start = 0
    while start < len(values) and values[start] is None:
        start += 1
    run = values[start:]
    if len(run) < n:
        return [None] * len(values)
    return [None] * start + _ema(run, n)


def _atr(bars: list, n: int = 14) -> list:
    """Wilder ATR；返回与 bars 等长的序列（前 n-1 根为 None）。"""
    length = len(bars)
    out = [None] * length
    if length < n:
        return out
    trs = []
    for i, bar in enumerate(bars):
        if i == 0:
            trs.append(bar["high"] - bar["low"])
        else:
            pc = bars[i - 1]["close"]
            trs.append(max(bar["high"] - bar["low"],
                           abs(bar["high"] - pc), abs(bar["low"] - pc)))
    prev = sum(trs[:n]) / n
    out[n - 1] = prev
    for i in range(n, length):
        prev = (prev * (n - 1) + trs[i]) / n
        out[i] = prev
    return out


def _adx(bars: list, n: int = 14):
    """标准 ADX（Wilder）→ (adx, +DI, -DI) 末值；样本不足 → (None, None, None)。"""
    length = len(bars)
    if length < 2 * n + 2:
        return None, None, None
    pdm = [0.0] * length
    ndm = [0.0] * length
    trs = [0.0] * length
    for i in range(1, length):
        up = bars[i]["high"] - bars[i - 1]["high"]
        dn = bars[i - 1]["low"] - bars[i]["low"]
        pdm[i] = up if (up > dn and up > 0) else 0.0
        ndm[i] = dn if (dn > up and dn > 0) else 0.0
        pc = bars[i - 1]["close"]
        trs[i] = max(bars[i]["high"] - bars[i]["low"],
                     abs(bars[i]["high"] - pc), abs(bars[i]["low"] - pc))

    def wilder(series: list) -> list:
        out = [None] * length
        acc = sum(series[1:n + 1])
        out[n] = acc
        for i in range(n + 1, length):
            acc = acc - acc / n + series[i]
            out[i] = acc
        return out

    str_, spdm, sndm = wilder(trs), wilder(pdm), wilder(ndm)
    pdi = [None] * length
    mdi = [None] * length
    dx = [None] * length
    for i in range(n, length):
        if not str_[i]:
            continue
        pdi[i] = 100.0 * spdm[i] / str_[i]
        mdi[i] = 100.0 * sndm[i] / str_[i]
        total = pdi[i] + mdi[i]
        dx[i] = 100.0 * abs(pdi[i] - mdi[i]) / total if total > _EPS else 0.0
    start = 2 * n
    if any(dx[i] is None for i in range(n, start + 1)):
        return None, None, None
    first = sum(dx[n:start]) / n
    adx_val = first
    for i in range(start + 1, length):
        adx_val = (adx_val * (n - 1) + dx[i]) / n
    return adx_val, pdi[-1], mdi[-1]


def _supertrend(bars: list, period: int = 10, mult: float = 2.5):
    """超级趋势 → (方向 ±1, 线值, 最近翻转 bar 下标)；样本不足 → (None, None, None)。"""
    atr = _atr(bars, period)
    length = len(bars)
    if length < period + 3 or atr[-1] is None:
        return None, None, None
    final_u = [None] * length
    final_l = [None] * length
    trend = [1] * length
    last_flip = None
    for i in range(length):
        if atr[i] is None:
            continue
        mid = (bars[i]["high"] + bars[i]["low"]) / 2.0
        basic_u = mid + mult * atr[i]
        basic_l = mid - mult * atr[i]
        if final_u[i - 1] is None if i > 0 else True:
            final_u[i] = basic_u
            final_l[i] = basic_l
        else:
            prev_close = bars[i - 1]["close"]
            final_u[i] = basic_u if (basic_u < final_u[i - 1]
                                     or prev_close > final_u[i - 1]) else final_u[i - 1]
            final_l[i] = basic_l if (basic_l > final_l[i - 1]
                                     or prev_close < final_l[i - 1]) else final_l[i - 1]
        if i == 0 or final_u[i - 1] is None:
            trend[i] = 1
            continue
        close = bars[i]["close"]
        if close > final_u[i - 1]:
            trend[i] = 1
        elif close < final_l[i - 1]:
            trend[i] = -1
        else:
            trend[i] = trend[i - 1]
        if trend[i] != trend[i - 1]:
            last_flip = i
    line = final_l[-1] if trend[-1] == 1 else final_u[-1]
    return trend[-1], line, last_flip


def _pivots(bars: list, k: int = 3):
    """分形摆动点 → (highs: [(idx, price)], lows: [(idx, price)])。"""
    highs, lows = [], []
    for i in range(k, len(bars) - k):
        window = bars[i - k:i + k + 1]
        if bars[i]["high"] >= max(w["high"] for w in window):
            highs.append((i, bars[i]["high"]))
        if bars[i]["low"] <= min(w["low"] for w in window):
            lows.append((i, bars[i]["low"]))
    return highs, lows


# ---------------------------------------------------------------- 单指标计算
def _macd_state(bars: list) -> dict:
    closes = [b["close"] for b in bars]
    e12, e26 = _ema(closes, 12), _ema(closes, 26)
    macd = [None] * len(closes)
    for i in range(len(closes)):
        if e12[i] is not None and e26[i] is not None:
            macd[i] = e12[i] - e26[i]
    signal_line = _ema_from(macd, 9)
    hist = [None] * len(closes)
    for i in range(len(closes)):
        if macd[i] is not None and signal_line[i] is not None:
            hist[i] = macd[i] - signal_line[i]
    if hist[-1] is None or hist[-2] is None:
        return {"signal": "中性", "result": "样本不足，柱体不可算", "streak": 0, "div": False}

    # 绿柱连续收缩计数（库规：第 1 根观察、第 2 根确认）
    streak = 0
    i = len(hist) - 1
    while i > 0 and hist[i] is not None and hist[i - 1] is not None:
        if hist[i] < 0 and abs(hist[i]) < abs(hist[i - 1]):
            streak += 1
            i -= 1
        else:
            break

    # 底背离：后 30 根低点更低、对应绿柱更高（两处都在绿柱区）
    div = False
    n = len(closes)
    if n >= 65:
        mid = n - 30
        i1 = min(range(n - 60, mid), key=lambda j: closes[j])
        i2 = min(range(mid, n), key=lambda j: closes[j])
        if (i2 > i1 and closes[i2] < closes[i1] * 0.998
                and hist[i1] is not None and hist[i2] is not None
                and hist[i1] < 0 and hist[i2] < 0 and hist[i2] > hist[i1]):
            div = True

    h = hist[-1]
    parts = []
    if h < 0:
        if streak >= 2:
            parts.append(f"绿柱收缩第 {streak} 根（库规已确认 → 次日开盘进场窗口）")
        elif streak == 1:
            parts.append("绿柱收缩第 1 根（库规观察期）")
        else:
            parts.append("绿柱放大")
        signal = "看多" if (div and streak >= 2) else "看空"
    else:
        growing = abs(h) > abs(hist[-2])
        parts.append("红柱放大" if growing else "红柱收缩")
        signal = "看多"
    if div:
        parts.append("60 日内底背离（低点更低、绿柱更高）")
    return {"signal": signal, "result": " · ".join(parts), "streak": streak, "div": div}


def _atr_state(bars: list) -> dict:
    atr = _atr(bars, 14)
    if atr[-1] is None or bars[-1]["close"] <= 0:
        return {"signal": "中性", "result": "样本不足，ATR 不可算", "atr_pct": None}
    close = bars[-1]["close"]
    atr_pct = atr[-1] / close * 100.0
    amp = (bars[-1]["high"] - bars[-1]["low"]) / close * 100.0
    ratio = amp / atr_pct if atr_pct > _EPS else 0.0
    step = 1 if ratio <= 1 else (2 if ratio <= 2 else 3)
    stop_pct = step * atr_pct
    return {"signal": "中性",
            "result": (f"ATR14 {atr_pct:.2f}% · 当日振幅 {ratio:.1f}×ATR → "
                       f"{step} 倍档止损（约 {stop_pct:.1f}%）"),
            "atr_pct": atr_pct}


def _vegas_state(bars: list) -> dict:
    closes = [b["close"] for b in bars]
    if len(closes) < 700:
        return {"signal": "中性", "result": f"样本 {len(closes)} 根不足 700，长 EMA 未收敛"}
    e12 = _ema(closes, 12)[-1]
    e144, e169 = _ema(closes, 144)[-1], _ema(closes, 169)[-1]
    e576, e676 = _ema(closes, 576)[-1], _ema(closes, 676)[-1]
    close = closes[-1]
    top, bot = max(e144, e169), min(e144, e169)
    big_up = e576 > e676
    above = close > top
    e12_above = e12 > top
    mid = (e144 + e169) / 2.0
    dist = (close - mid) / close * 100.0
    if above and e12_above and big_up:
        return {"signal": "看多",
                "result": f"多头排列（价与 EMA12 在主隧道上方，576/676 向上）· 距隧道中轴 {dist:+.1f}%"}
    if close < bot and not e12_above and not big_up:
        return {"signal": "看空",
                "result": f"空头排列（价与 EMA12 在主隧道下方，576/676 向下）· 距隧道中轴 {dist:+.1f}%"}
    return {"signal": "中性",
            "result": f"隧道纠缠（价在 144/169 隧道带内或 EMA12 交叉不一致）· 距隧道中轴 {dist:+.1f}%"}


def _adx_state(bars: list) -> dict:
    adx, pdi, mdi = _adx(bars, 14)
    if adx is None:
        return {"signal": "中性", "result": "样本不足，ADX 不可算"}
    tier = "强趋势" if adx >= 50 else ("趋势成形" if adx >= 25 else "震荡")
    side = "+DI 上方" if pdi > mdi else "-DI 上方"
    signal = "中性" if adx < 25 else ("看多" if pdi > mdi else "看空")
    extra = " · 过库规 50 门槛（标准口径）" if adx >= 50 else ""
    return {"signal": signal,
            "result": f"ADX {adx:.0f}（{tier}）· {side}（+DI {pdi:.0f} / -DI {mdi:.0f}）{extra}"}


def _supertrend_state(bars: list) -> dict:
    direction, _line, flip = _supertrend(bars, 10, 2.5)
    if direction is None:
        return {"signal": "中性", "result": "样本不足，超级趋势不可算"}
    if flip is not None and 0 <= flip < len(bars):
        flip_ms = bars[flip].get("date_ms")
        flip_day = time.strftime("%m-%d", time.gmtime(flip_ms / 1000)) if flip_ms else "?"
        flip_text = f"最近翻转 {flip_day}"
    else:
        flip_text = "样本内未翻转"
    if direction == 1:
        return {"signal": "看多", "result": f"线在价下（偏多）· {flip_text}"}
    return {"signal": "看空", "result": f"线在价上（偏空）· {flip_text}"}


def _lorenz_state(votes: dict) -> dict:
    """洛伦兹代理：库内方向指标（MACD / Vegas / 超级趋势 / SMC）一致性投票。"""
    bull = sum(1 for v in votes.values() if v == "看多")
    bear = sum(1 for v in votes.values() if v == "看空")
    if bull > bear:
        signal, lean = "看多", "偏多"
    elif bear > bull:
        signal, lean = "看空", "偏空"
    else:
        signal, lean = "中性", "分歧"
    return {"signal": signal,
            "result": f"方向投票 看涨 {bull}/4 · 看跌 {bear}/4 → {lean}（近似：投票代理特征检索）"}


def _smc_state(bars: list) -> dict:
    highs, lows = _pivots(bars, 3)
    if len(highs) < 2 or len(lows) < 2:
        return {"signal": "中性", "result": "样本内摆动点不足（近似：日K结构不可算）"}
    h2, h1 = highs[-1][1], highs[-2][1]
    l2, l1 = lows[-1][1], lows[-2][1]
    close = bars[-1]["close"]
    up = h2 > h1 and l2 > l1
    down = h2 < h1 and l2 < l1
    bos_up = close > h2
    bos_down = close < l2
    choc = (down and bos_up) or (up and bos_down)
    if bos_up:
        struct = "CHoCH 上（结构翻多）" if choc else "BOS 上（延续上行）"
        signal = "看多"
    elif bos_down:
        struct = "CHoCH 下（结构翻空）" if choc else "BOS 下（延续下行）"
        signal = "看空"
    elif up:
        struct, signal = "HH/HL 上行结构", "看多"
    elif down:
        struct, signal = "LH/LL 下行结构", "看空"
    else:
        struct, signal = "结构混杂", "中性"
    eq = (h2 + l2) / 2.0
    eq_dist = (close - eq) / close * 100.0
    eq_pos = "平衡区上方" if close >= eq else "平衡区下方"
    return {"signal": signal,
            "result": f"{struct} · 价在{eq_pos}（{eq_dist:+.1f}%）（近似：日K摆动结构）"}


def _poc_state(bars: list) -> dict:
    look = min(60, len(bars))
    seg = bars[-look:]
    lo = min(b["low"] for b in seg)
    hi = max(b["high"] for b in seg)
    close = bars[-1]["close"]
    if hi <= lo or close <= 0:
        return {"signal": "中性", "result": "价格区间退化，POC 不可算"}
    bins = 40
    width = (hi - lo) / bins
    vol_bins = [0.0] * bins
    for bar in seg:
        if not bar.get("volume"):
            continue
        a = max(0, min(bins - 1, int((bar["low"] - lo) / width)))
        z = max(0, min(bins - 1, int((bar["high"] - lo) / width)))
        share = bar["volume"] / (z - a + 1)
        for j in range(a, z + 1):
            vol_bins[j] += share
    poc = lo + (vol_bins.index(max(vol_bins)) + 0.5) * width
    dist = (close - poc) / close * 100.0
    if abs(dist) < 0.5:
        place, role = "与现价粘合", "先看触及反应"
    elif dist > 0:
        place, role = f"POC 在现价下方 {dist:.1f}%", "峰下沿转支撑"
    else:
        place, role = f"POC 在现价上方 {-dist:.1f}%", "峰上沿转阻力"
    return {"signal": "中性",
            "result": f"POC {poc:.0f}（{look} 日量能峰）· {place} → {role}（近似：日K均摊）"}


def _effort_state(bars: list) -> dict:
    if len(bars) < 22:
        return {"signal": "中性", "result": "样本不足，努力/结果不可算"}
    vols = [b.get("volume") or 0.0 for b in bars]
    chgs = [abs(bars[i]["close"] - bars[i - 1]["close"]) for i in range(1, len(bars))]
    vol_base = sum(vols[-21:-1]) / 20.0
    chg_base = sum(chgs[-21:-1]) / 20.0
    if vol_base <= _EPS or chg_base <= _EPS:
        return {"signal": "中性", "result": "基线为零，努力/结果不可算"}
    effort = vols[-1] / vol_base
    result = chgs[-1] / chg_base
    osc = 30.0 * (effort - result) / (effort + result)
    if osc >= 10:
        read = "放量但位移不足 → 吸收 / 阻力迹象"
    elif osc <= -10:
        read = "低努力大位移 → 位移顺畅"
    else:
        read = "努力与结果匹配"
    return {"signal": "中性",
            "result": (f"振荡 {osc:+.0f}（±30 档）· 量 {effort:.2f}×20 日均量、"
                       f"波幅 {result:.2f}×20 日均波幅 → {read}")}


def _thirty_state(votes: dict, leading: str) -> dict:
    """三十合一代理：1 个领先（MACD / 超级趋势）+ 确认指标同向 → 共振触发。"""
    bull = sum(1 for v in votes.values() if v == "看多")
    bear = sum(1 for v in votes.values() if v == "看空")
    lead_signal = votes.get(leading, "中性")
    confirm_keys = [k for k in ("vegas", "adx", "smc") if k != leading]
    confirmed = any(votes.get(k) == lead_signal and lead_signal != "中性"
                    for k in confirm_keys)
    trigger = lead_signal != "中性" and confirmed
    if trigger:
        signal = lead_signal
        verdict = "共振触发"
    else:
        signal = "中性"
        verdict = "不触发，按库规作废"
    return {"signal": signal,
            "result": (f"多 {bull} : 空 {bear}（领先 {leading.upper()} {lead_signal}）"
                       f" · {verdict}（近似：单日快照代替 3 根 K 线窗口）")}


# ---------------------------------------------------------------- 解读与调研
def _interp_macd(items: list) -> str:
    parts = []
    confirmed = [n for n, s in items if s.get("div") and s.get("streak", 0) >= 2]
    watching = [n for n, s in items
                if not s.get("div") and s.get("streak", 0) == 1]
    red = [n for n, s in items if "红柱" in s.get("result", "")]
    green_out = [n for n, s in items
                 if s.get("streak", 0) == 0 and "绿柱放大" in s.get("result", "")]
    if confirmed:
        parts.append(f"{'、'.join(confirmed)} 满足库规进场条件（底背离 + 绿柱第 2 根确认），"
                     "下一根开盘为执行窗口")
    if watching:
        parts.append(f"{'、'.join(watching)} 绿柱第 1 根收缩，按库规先观察不进场")
    if red:
        parts.append(f"{'、'.join(red)} 红柱区间，多头动能延续")
    if green_out:
        parts.append(f"{'、'.join(green_out)} 绿柱放大，空头动能占优")
    return "；".join(parts) + "。" if parts else "四指数柱体均在中性区间。"


def _interp_atr(items: list) -> str:
    valid = [(n, s["atr_pct"]) for n, s in items if s.get("atr_pct") is not None]
    if not valid:
        return "ATR 样本不足，本行不作解读。"
    hot = max(valid, key=lambda x: x[1])
    cold = min(valid, key=lambda x: x[1])
    return (f"{hot[0]} 波动最高（ATR {hot[1]:.2f}%），按库规宽止损必须同步缩仓位；"
            f"{cold[0]} 波动最低（{cold[1]:.2f}%），1 倍档止损即可承接。")


def _interp_vegas(items: list) -> str:
    bulls = [n for n, s in items if s["signal"] == "看多"]
    bears = [n for n, s in items if s["signal"] == "看空"]
    if bulls and bears:
        return (f"{'、'.join(bulls)} 多头排列 vs {'、'.join(bears)} 空头排列，指数间趋势分裂，"
                "按库规纠缠期少做、单段趋势最多进场 2 次。")
    if bulls:
        return (f"{'、'.join(bulls)} 多头排列：价与 EMA12 在主隧道上方且 576/676 向上，"
                "按库规回踩隧道只做多。")
    if bears:
        return (f"{'、'.join(bears)} 空头排列：价与 EMA12 在主隧道下方，"
                "按库规反弹回隧道不接、跌破先看量。")
    return "四指数均在隧道纠缠区，均线无序，按库规等待价与 EMA12 重新站稳主隧道。"


def _interp_adx(items: list) -> str:
    strong = [n for n, s in items if "强趋势" in s.get("result", "")]
    forming = [n for n, s in items if "趋势成形" in s.get("result", "")]
    weak = [n for n, s in items if "震荡" in s.get("result", "")]
    parts = []
    if strong:
        parts.append(f"{'、'.join(strong)} 标准 ADX ≥50，过库规强趋势门槛（社区版数值只会更高）")
    if forming:
        parts.append(f"{'、'.join(forming)} 趋势成形未达 50，按库规须与其它信号共振才进")
    if weak:
        parts.append(f"{'、'.join(weak)} ADX<25 震荡，按库规不做趋势进场")
    return "；".join(parts) + "。"


def _interp_supertrend(items: list) -> str:
    bulls = [n for n, s in items if s["signal"] == "看多"]
    bears = [n for n, s in items if s["signal"] == "看空"]
    if bulls and bears:
        return (f"{'、'.join(bulls)} 线在价下（偏多）、{'、'.join(bears)} 线在价上（偏空），"
                "翻转不同步，按库规只跟随最新翻转的一侧、线兼作移动止损。")
    if bulls:
        return f"{'、'.join(bulls)} 线均在价下，超级趋势翻多，收盘在线上方持有、跌破翻转离场。"
    if bears:
        return f"{'、'.join(bears)} 线均在价上，超级趋势翻空，按库规不抢反弹。"
    return "超级趋势样本不足，本行不作解读。"


def _interp_lorenz(items: list) -> str:
    leans = [n for n, s in items if s["signal"] == "看多"]
    against = [n for n, s in items if s["signal"] == "看空"]
    if leans and against:
        return (f"{'、'.join(leans)} 投票偏多、{'、'.join(against)} 投票偏空，"
                "按库规只作方向过滤、不单独充当完整策略。")
    if leans:
        return f"{'、'.join(leans)} 投票偏多，按库规顺最新多空倾向与领先信号同图执行。"
    if against:
        return f"{'、'.join(against)} 投票偏空，按库规不与领先信号逆势对冲。"
    return "四指数投票分歧或样本不足，按库规过滤器放行空仓等待。"


def _interp_smc(items: list) -> str:
    up = [n for n, s in items if "上" in s["result"].split(" · ")[0]]
    down = [n for n, s in items if "下" in s["result"].split(" · ")[0]]
    eq_below = [n for n, s in items if "平衡区下方" in s["result"]]
    parts = []
    if up:
        parts.append(f"{'、'.join(up)} 结构向上（BOS/CHoCH 上破），做多优先回踩订单区")
    if down:
        parts.append(f"{'、'.join(down)} 结构向下，按库规只找下沿止损之上的空头延续")
    if eq_below:
        parts.append(f"{'、'.join(eq_below)} 价在平衡区下方，按库规属回踩做多区")
    return "；".join(parts) + "。" if parts else "结构信号混杂，按库规等 BOS 方向确认。"


def _interp_poc(items: list) -> str:
    near = []
    for name, s in items:
        text = s.get("result", "")
        if "粘合" in text:
            near.append(name)
    if near:
        return (f"{'、'.join(near)} 现价贴近 60 日 POC，按库规触及先观察反应再定方向；"
                "峰上沿阻力、峰下沿支撑。")
    return "四指数现价均离 POC 有一段距离，按库规 POC 只在触及当天参与判定。"


def _interp_effort(items: list) -> str:
    absorb = [n for n, s in items if "吸收" in s.get("result", "")]
    smooth = [n for n, s in items if "顺畅" in s.get("result", "")]
    parts = []
    if absorb:
        parts.append(f"{'、'.join(absorb)} 放量但位移不足，威科夫口径属吸收 / 阻力迹象，"
                     "结合 MACD 背离再定进出")
    if smooth:
        parts.append(f"{'、'.join(smooth)} 低努力大位移，走势顺畅")
    return "；".join(parts) + "。" if parts else "努力与结果匹配，无异常信号。"


def _interp_thirty(items: list) -> str:
    trig_bull = [n for n, s in items if s["signal"] == "看多"]
    trig_bear = [n for n, s in items if s["signal"] == "看空"]
    parts = []
    if trig_bull:
        parts.append(f"{'、'.join(trig_bull)} 领先与确认指标同向共振，按库规触发买卖信号")
    if trig_bear:
        parts.append(f"{'、'.join(trig_bear)} 空头共振触发，按库规执行减仓 / 规避")
    idle = [n for n, s in items if s["signal"] == "中性"]
    if idle:
        parts.append(f"{'、'.join(idle)} 未形成共振，按库规作废不进")
    return "；".join(parts) + "。"


_INTERP = {
    "macd": _interp_macd,
    "atr": _interp_atr,
    "vegas": _interp_vegas,
    "adx": _interp_adx,
    "supertrend": _interp_supertrend,
    "lorenz": _interp_lorenz,
    "smc": _interp_smc,
    "poc": _interp_poc,
    "effort": _interp_effort,
    "thirty": _interp_thirty,
}

# 卡片行顺序与展示名（与页面公式库一致）
_ROWS = (
    ("macd", "半神 MACD", "进场时机", False),
    ("atr", "ATR", "止损距离与仓位缩放", False),
    ("vegas", "Vegas 隧道", "趋势通道与回踩进场", False),
    ("adx", "ADX 社区版", "强趋势过滤", False),
    ("supertrend", "超级趋势", "量价 + AI 版 · 震荡过滤", False),
    ("lorenz", "洛伦兹分类", "机器学习方向过滤器", True),
    ("smc", "聪明钱 SMC", "BOS / CHoCH / 订单块", True),
    ("poc", "成交量分布", "Volume Profile / POC", True),
    ("effort", "努力与结果", "威科夫量价", False),
    ("thirty", "三十合一", "多指标集成与去重", True),
)


def _compute_index(code: str, name: str, bars: list) -> dict:
    """单指数 10 指标计算（含跨指标依赖的洛伦兹 / 三十合一）。"""
    as_of = time.strftime("%Y-%m-%d", time.gmtime((bars[-1]["date_ms"] or 0) / 1000))
    states = {
        "macd": _macd_state(bars),
        "atr": _atr_state(bars),
        "vegas": _vegas_state(bars),
        "adx": _adx_state(bars),
        "supertrend": _supertrend_state(bars),
        "smc": _smc_state(bars),
        "poc": _poc_state(bars),
        "effort": _effort_state(bars),
    }
    direction_votes = {
        "macd": states["macd"]["signal"],
        "vegas": states["vegas"]["signal"],
        "supertrend": states["supertrend"]["signal"],
        "smc": states["smc"]["signal"],
    }
    states["lorenz"] = _lorenz_state(direction_votes)
    thirty_votes = dict(direction_votes)
    thirty_votes["adx"] = states["adx"]["signal"]
    leading = "macd" if states["macd"]["signal"] != "中性" else "supertrend"
    states["thirty"] = _thirty_state(thirty_votes, leading)
    return {"code": code, "name": name, "as_of": as_of, "close": bars[-1]["close"],
            "bars": len(bars), "states": states}


def _synthesis(computed: list) -> str:
    """调研：跨指数综述（共振、分歧、波动），事实全部来自上面的计算结果。"""
    parts = []
    names = [c["name"] for c in computed]
    thirty_bull = [c["name"] for c in computed
                   if c["states"]["thirty"]["signal"] == "看多"]
    thirty_bear = [c["name"] for c in computed
                   if c["states"]["thirty"]["signal"] == "看空"]
    if thirty_bull:
        parts.append(f"三十合一共振看多：{'、'.join(thirty_bull)}")
    if thirty_bear:
        parts.append(f"三十合一共振看空：{'、'.join(thirty_bear)}")
    idle = [c["name"] for c in computed if c["states"]["thirty"]["signal"] == "中性"]
    if idle:
        parts.append(f"未共振（按库规作废）：{'、'.join(idle)}")
    # 方向分歧：超级趋势两侧都有人
    st_bull = [c["name"] for c in computed if c["states"]["supertrend"]["signal"] == "看多"]
    st_bear = [c["name"] for c in computed if c["states"]["supertrend"]["signal"] == "看空"]
    if st_bull and st_bear:
        parts.append(f"超级趋势分歧（{'、'.join(st_bull)} 多 vs {'、'.join(st_bear)} 空），"
                     "按库规分歧期降仓位、只跟翻转同步的一侧")
    # 波动极值
    atrs = [(c["name"], c["states"]["atr"].get("atr_pct"))
            for c in computed if c["states"]["atr"].get("atr_pct") is not None]
    if atrs:
        hot = max(atrs, key=lambda x: x[1])
        cold = min(atrs, key=lambda x: x[1])
        parts.append(f"波动区间 {cold[0]} {cold[1]:.2f}% ~ {hot[0]} {hot[1]:.2f}%（ATR14）")
    bars_range = f"{min(c['bars'] for c in computed)}~{max(c['bars'] for c in computed)} 根"
    as_of = max(c["as_of"] for c in computed)
    parts.append(f"数据：同花顺日K × {len(computed)} 指数（{ '、'.join(names) }），"
                 f"截至 {as_of}，每指数 {bars_range}（2022-01-04 起）")
    return "；".join(parts) + "。"


def analyze(force: bool = False) -> dict:
    """跑一遍 10 指标 × 4 指数：``{ok, rows, synthesis, notes, as_of, ...}``。

    无 key → ``{ok: False, error: "no key"}``；接口失败 → 如实带 error，不补数。
    结果缓存 CACHE_TTL_S 秒（同一次推送生成多档重渲染只打一次接口）。
    """
    if not hithink_feeds.is_enabled():
        return {"ok": False, "source": SOURCE, "error": "no key"}
    key = tuple(code for code, _n, _s in LAB_INDICES)
    now = time.time()
    if (not force and _CACHE["key"] == key
            and _CACHE["value"] is not None
            and now - _CACHE["ts"] < CACHE_TTL_S):
        return _CACHE["value"]

    def fetch(entry):
        code, name, _short = entry
        return entry, hithink_feeds.index_klines(code, LOOKBACK_DAYS)

    with ThreadPoolExecutor(max_workers=4) as pool:
        fetched = list(pool.map(fetch, LAB_INDICES))

    computed = []
    raw_bars = {}
    errors = []
    for (code, name, _short), result in fetched:
        if not result.get("ok"):
            errors.append(f"{name} {result.get('error')}")
            continue
        bars = [b for b in result.get("bars") or []
                if b.get("date_ms") and b.get("open") is not None
                and b.get("high") is not None and b.get("low") is not None
                and b.get("close") is not None and b.get("volume") is not None]
        bars.sort(key=lambda b: b["date_ms"])
        if len(bars) < 60:
            errors.append(f"{name} 有效K线 {len(bars)} 根")
            continue
        computed.append(_compute_index(code, name, bars))
        raw_bars[code] = bars
    if not computed:
        return {"ok": False, "source": SOURCE,
                "error": "；".join(errors) or "no data"}

    # 行 = 指标；每行带各指数状态
    rows = []
    for key_, title, sub, approx in _ROWS:
        by_code = {c["code"]: c["states"][key_] for c in computed}
        interp = _INTERP[key_]([(c["name"], c["states"][key_]) for c in computed])
        rows.append({"key": key_, "title": title, "sub": sub,
                     "approx": approx or any("近似" in s.get("result", "")
                                             for s in by_code.values()),
                     "by_code": by_code, "interp": interp})
    # 历史绩效（研报栏目改进，qlib 因子评测思路）：近 40 个交易日逐日重放信号、
    # 对次日收益结算胜率——确定性回测，不引入外部数据；总样本 <5 不给胜率。
    perf_window = 40
    perf_hits = {}
    for c in computed:
        bars_all = raw_bars.get(c["code"]) or []
        n = len(bars_all)
        if n < 70:
            continue
        for i in range(max(1, n - perf_window), n - 1):
            states = (_compute_index(c["code"], c["name"], bars_all[:i + 1])
                      .get("states") or {})
            ret = bars_all[i + 1]["close"] / bars_all[i]["close"] - 1
            for row in rows:
                sig = (states.get(row["key"]) or {}).get("signal")
                direction = 1 if sig == "看多" else (-1 if sig == "看空" else 0)
                if not direction:
                    continue
                slot = perf_hits.setdefault((c["code"], row["key"]), [0, 0])
                if direction * ret > 0:
                    slot[0] += 1
                elif direction * ret < 0:
                    slot[1] += 1
    for row in rows:
        perf_by_code = {}
        for c in computed:
            hits, misses = perf_hits.get((c["code"], row["key"]), (0, 0))
            total = hits + misses
            perf_by_code[c["code"]] = {
                "n": total, "hits": hits, "misses": misses,
                "rate": round(hits / total * 100) if total else None}
        row["perf"] = perf_by_code
        tot = sum(p["n"] for p in perf_by_code.values())
        tot_hits = sum(p["hits"] for p in perf_by_code.values())
        row["perf_summary"] = ({"n": tot, "hits": tot_hits,
                                "rate": round(tot_hits / tot * 100)}
                               if tot >= 5 else None)
    leaderboard = sorted(
        ({"key": r["key"], "title": r["title"], **(r["perf_summary"] or {})}
         for r in rows if r.get("perf_summary")),
        key=lambda x: x.get("rate") or 0, reverse=True)

    notes = [
        "近似口径：洛伦兹 = 方向指标投票；SMC = 日K摆动结构；POC = 60 日量能均摊；"
        "三十合一 = 单日快照（库规 3 根 K 线窗口的静态近似）；ADX 为标准算法，社区版数值更高",
        "ATR / 超级趋势 / 努力与结果按日K计算，15 分钟级别的库内用法不在此口径",
    ]
    if errors:
        notes.append("缺数：" + "；".join(errors))
    report = {
        "ok": True, "source": SOURCE, "error": "",
        "as_of": max(c["as_of"] for c in computed),
        "indices": [{"code": c["code"], "name": c["name"], "as_of": c["as_of"],
                     "close": c["close"], "bars": c["bars"]} for c in computed],
        "rows": rows,
        "leaderboard": leaderboard,
        "synthesis": _synthesis(computed),
        "notes": notes,
    }
    _CACHE.update(key=key, ts=now, value=report)
    return report


def main(argv=None) -> int:
    import argparse
    parser = argparse.ArgumentParser(description="指标公式库 × 同花顺日K 实测")
    parser.add_argument("--json", action="store_true", help="输出 JSON")
    args = parser.parse_args(argv)
    report = analyze(force=True)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2, default=str))
    else:
        if not report.get("ok"):
            print(f"ERR {report.get('error')}")
            return 1
        print(f"指标实测 · 截至 {report['as_of']}")
        for row in report["rows"]:
            print(f"[{row['title']}]")
            for meta in report["indices"]:
                state = row["by_code"].get(meta["code"]) or {}
                print(f"  {meta['name']}: {state.get('signal')} {state.get('result')}")
            print(f"  解读：{row['interp']}")
        print(f"调研：{report['synthesis']}")
    return 0 if report.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
