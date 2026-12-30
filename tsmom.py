#!/usr/bin/env python3
"""时序动量（Time-Series Momentum, TSMOM）信号计算。

纯计算模块：不抓取、不生成行情或买卖指令。策略口径见模块底部注释。

核心逻辑（绝对动量 / 多头-空仓版本，适用于股票现货）：
  1. 回看窗口收益：选定回看根数 L，收益 = 末根收盘 / L 根前收盘 − 1。
  2. 方向判定：主窗口（最长可用窗口）收益 > 0 → 持有（up），< 0 → 空仓（down），
     = 0 → 观望（flat）。只看标的自身历史，不与其它标的比较（时序动量，非横截面）。
  3. 波动率缩放：日收益率年化波动率；仓位 = 目标波动率 / 实际波动率，封顶 1.0。
     波动率变大自动降仓，变小适度加仓。
  4. 波动率状态：近段波动率 vs 前段，标记收缩 / 扩张 / 持平，供观察面板底色。

不编造口径：回看窗口不足则该窗口 ``available=False``，不补零；波动率样本不足返回 None。
"""
from __future__ import annotations

import math

# 回看根数 → 标签。1M≈21、3M≈63、6M≈126 根；日K约 140 根覆盖约两季度，12M(252) 不足。
WINDOW_LABELS = {21: "1M", 63: "3M", 126: "6M", 252: "12M"}
DEFAULT_WINDOWS = (21, 63, 126)   # 默认 1M / 3M / 6M
DEFAULT_TARGET_VOL = 0.20          # 年化目标波动率（仓位缩放基准）
DEFAULT_VOL_LOOKBACK = 60          # 波动率计算回看根数（约 3 个月）
TRADING_DAYS = 252                 # 年化因子


def _num(value):
    if isinstance(value, bool) or value is None:
        return None
    try:
        value = float(value)
        return value if math.isfinite(value) else None
    except (ValueError, TypeError):
        return None


def _return(bars: list, lookback: int):
    """回看 ``lookback`` 根的简单收益率；样本不足或前收非正返回 None。"""
    if len(bars) < lookback + 1:
        return None
    current = _num(bars[-1].get("close"))
    previous = _num(bars[-lookback].get("close"))
    if current is None or previous is None or previous <= 0:
        return None
    return current / previous - 1.0


def _annualized_vol(bars: list, lookback: int):
    """日收益率年化波动率（样本标准差 × √252）；样本不足返回 None。"""
    if len(bars) < lookback + 1:
        return None
    closes = [_num(b.get("close")) for b in bars[-(lookback + 1):]]
    closes = [c for c in closes if c is not None and c > 0]
    if len(closes) < 3:
        return None
    returns = [closes[i] / closes[i - 1] - 1.0 for i in range(1, len(closes))]
    if len(returns) < 2:
        return None
    mean = sum(returns) / len(returns)
    variance = sum((r - mean) ** 2 for r in returns) / (len(returns) - 1)
    return math.sqrt(variance) * math.sqrt(TRADING_DAYS)


def _vol_state(bars: list, short: int = 20, long: int = 40):
    """波动率状态：近段 vs 前段。收缩 / 扩张 / 持平 / 不足。"""
    if len(bars) < long + 1:
        return "不足"
    recent = _annualized_vol(bars, short)
    prior = _annualized_vol(bars[:-short], long - short) if len(bars) > long + short else None
    if recent is None or prior is None or prior <= 0:
        return "不足"
    if recent < prior * 0.9:
        return "收缩"
    if recent > prior * 1.1:
        return "扩张"
    return "持平"


def compute_tsmom(bars, windows=DEFAULT_WINDOWS, target_vol=DEFAULT_TARGET_VOL,
                  vol_lookback=DEFAULT_VOL_LOOKBACK):
    """单侧日K → TSMOM 信号。

    ``bars`` 升序 ``[{day, close, volume}]``。返回::

        {as_of, windows:{label:{lookback,return,available}},
         direction, primary_label, volatility, vol_state, position, target_vol}

    direction: ``up`` 持有 / ``down`` 空仓 / ``flat`` 观望 / ``missing`` 数据不足。
    position: 0.0（空仓）到 1.0（满仓）的波动率缩放仓位；无法计算时为 None。
    """
    bars = [b for b in (bars or []) if isinstance(b, dict)]
    if not bars:
        return {"as_of": "", "windows": {}, "direction": "missing",
                "primary_label": "", "volatility": None, "vol_state": "不足",
                "position": None, "target_vol": target_vol}
    as_of = str(bars[-1].get("day") or "")

    window_data = {}
    for lookback in windows:
        ret = _return(bars, lookback)
        label = WINDOW_LABELS.get(lookback, f"{lookback}B")
        window_data[label] = {"lookback": lookback, "return": ret,
                              "available": ret is not None}

    # 主方向：取最长可用窗口（最稳定、噪声最小）
    available = [(label, data) for label, data in window_data.items() if data["available"]]
    if available:
        primary_label, primary = max(available, key=lambda kv: kv[1]["lookback"])
        ret = primary["return"]
        direction = "up" if ret > 0 else ("down" if ret < 0 else "flat")
    else:
        primary_label = ""
        direction = "missing"

    volatility = _annualized_vol(bars, vol_lookback)
    if direction == "down":
        position = 0.0                       # 空仓
    elif direction == "flat":
        position = 0.0                       # 无正向动量，观望
    elif volatility is not None and volatility > 0:
        position = round(min(1.0, target_vol / volatility), 2)
    else:
        position = None

    return {"as_of": as_of, "windows": window_data, "direction": direction,
            "primary_label": primary_label,
            "volatility": round(volatility, 4) if volatility is not None else None,
            "vol_state": _vol_state(bars), "position": position,
            "target_vol": target_vol}


def summarize(sides: list) -> dict:
    """汇总一组侧的 TSMOM 信号，供卡片头部概览。

    ``sides`` 为 ``compute_tsmom`` 输出的列表。返回方向计数、平均仓位、覆盖数。
    """
    total = len(sides)
    counts = {"up": 0, "down": 0, "flat": 0, "missing": 0}
    positions = []
    for item in sides:
        if not isinstance(item, dict):
            counts["missing"] += 1
            continue
        direction = item.get("direction") or "missing"
        counts[direction] = counts.get(direction, 0) + 1
        position = item.get("position")
        if isinstance(position, (int, float)):
            positions.append(position)
    covered = total - counts["missing"]
    avg_position = round(sum(positions) / len(positions), 2) if positions else None
    return {"total": total, "covered": covered, "counts": counts,
            "avg_position": avg_position}


# 策略口径注释：
# - 回看窗口默认 1M/3M/6M，由日K根数（约 140，两季度）决定；12M 需约 252 根，当前不足，
#   不编造、不外推，窗口 available=False 即数据不足。
# - 方向用最长可用窗口（主窗口），避免短窗口噪声频繁翻转（whipsaw）。
# - 波动率缩放为多头-空仓版本：仅正向动量时持仓，仓位随波动率反向调整，封顶 1.0。
# - 本模块只给信号与仓位建议，不构成投资建议；不生成买卖指令。
