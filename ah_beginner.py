#!/usr/bin/env python3
"""A+H 量价「入门白话」：把既有周/月/季数字翻译成普通投资者能读懂的话。

参考的免费开源项目（均为 MIT，许可证全文见 ``licenses/``）：

- `xiaomutou02/hk-stock-volume-analyzer`：先用成交额门槛过滤，再比较
  「最近完整交易日成交额 / 前一完整交易日成交额 − 1」，并按 50% / 100% /
  200% 分档；成交额 = 成交量 × 收盘价。这里不照搬全市场扫描和绝对金额门槛，
  只把「成交额增长」与分档思路适配到既有 A+H 目录的周/月/季口径，避免把
  A 股与港股成交量直接相加。
- `zhushen12580/ashare-skills` 的个股技术面：量比 = 最新成交量 /
  前 5 个交易日平均成交量，大于 1 表示放量。这里转写为纯标准库函数，
  缺量、不足 6 根或前 5 日均量为 0 时返回 ``None``，不补零。

只解释已经算好的数字，不生成行情、目标价、资金净流入或买卖指令；
「放量」只表示成交活跃，不等于一定上涨，也不等于主力流入。
"""
from __future__ import annotations

VOLUME_RATIO_LOOKBACK = 5
GROWTH_TIERS = ((200.0, "成交额增至三倍以上"), (100.0, "成交额翻倍以上"),
                (50.0, "成交额增加五成以上"))


def _number(value):
    if isinstance(value, bool) or value is None:
        return None
    try:
        value = float(value)
    except (TypeError, ValueError):
        return None
    return value if value == value and abs(value) != float("inf") else None


def _volumes(bars) -> list[float] | None:
    """最近 6 根完整成交量；任一缺失返回 None（不补零）。"""
    rows = [bar for bar in (bars or []) if isinstance(bar, dict)]
    if len(rows) < VOLUME_RATIO_LOOKBACK + 1:
        return None
    values = []
    for bar in rows[-(VOLUME_RATIO_LOOKBACK + 1):]:
        value = _number(bar.get("volume"))
        if value is None or value < 0:
            return None
        values.append(value)
    return values


def volume_ratio(bars, lookback: int = VOLUME_RATIO_LOOKBACK):
    """量比 = 最新一日成交量 / 前 ``lookback`` 个交易日平均成交量。

    口径仿自 ashare-skills：大于 1 为放量，小于 1 为缩量；样本不足或
    前 5 日均量为 0 时返回 ``None``。传入 ``lookback`` 仅用于研究复核，
    产品展示固定使用前 5 日。
    """
    if not isinstance(lookback, int) or isinstance(lookback, bool) or lookback <= 0:
        return None
    if lookback != VOLUME_RATIO_LOOKBACK:
        rows = [bar for bar in (bars or []) if isinstance(bar, dict)]
        if len(rows) < lookback + 1:
            return None
        values = []
        for bar in rows[-(lookback + 1):]:
            value = _number(bar.get("volume"))
            if value is None or value < 0:
                return None
            values.append(value)
    else:
        values = _volumes(bars)
    if not values:
        return None
    base = sum(values[:-1]) / lookback
    if base <= 0:
        return None
    return round(values[-1] / base, 2)


def turnover_pct(cur_bars, prev_bars):
    """日均成交额环比 = 本期日均成交额 / 上期日均成交额 − 1（百分数）。

    成交额按参考项目的公开公式 ``成交量 × 收盘价`` 逐日估算；仅当两期
    每天都有收盘价与成交量、且上期成交额大于 0 时返回数值。A/H 两侧
    仍按各自币种计算，不跨市场相加。
    """
    def amounts(bars):
        rows = [bar for bar in (bars or []) if isinstance(bar, dict)]
        if not rows:
            return None
        values = []
        for bar in rows:
            close, volume = _number(bar.get("close")), _number(bar.get("volume"))
            if close is None or close <= 0 or volume is None or volume < 0:
                return None
            values.append(close * volume)
        return values

    cur, prev = amounts(cur_bars), amounts(prev_bars)
    if cur is None or prev is None:
        return None
    prev_avg = sum(prev) / len(prev)
    if prev_avg <= 0:
        return None
    return round(((sum(cur) / len(cur)) / prev_avg - 1.0) * 100.0, 2)


def growth_tier(value) -> str:
    """参考项目 50% / 100% / 200% 分档的白话标签；无数据返回空串。"""
    number = _number(value)
    if number is None:
        return ""
    for threshold, label in GROWTH_TIERS:
        if number >= threshold:
            return label
    return ""


def ratio_note(value) -> str:
    ratio = _number(value)
    if ratio is None:
        return "量比暂缺（需要连续 6 个有成交量的交易日）"
    if ratio > 1:
        return f"量比 {ratio:.2f}：最新一日比前 5 日更活跃"
    if ratio < 1:
        return f"量比 {ratio:.2f}：最新一日比前 5 日更清淡"
    return f"量比 {ratio:.2f}：最新一日与前 5 日大体相当"


def classify(metric) -> dict:
    """单侧周/月/季量价的白话分类。

    返回 ``{label, tone, plain, ratio_note, growth_tier}``；``plain`` 只描述
    当前数字，不预测下一周，也不把成交量解释成资金净流入。
    """
    metric = metric if isinstance(metric, dict) else {}
    price, volume = _number(metric.get("pct")), _number(metric.get("vol_pct"))
    tier = growth_tier(metric.get("turnover_pct"))
    note = ratio_note(metric.get("volume_ratio"))
    base = {"ratio_note": note, "growth_tier": tier}
    if price is None:
        return {**base, "label": "周数据不足", "tone": "missing",
                "plain": "本周价格数据不足，先不判断量价关系。"}
    if volume is None:
        return {**base, "label": "量能待确认", "tone": "missing",
                "plain": "有价格、没有成交量，不能判断量能是否配合。"}
    if price > 0 and volume > 0:
        label, tone = "放量上涨", "up"
        plain = "价格上涨，成交也更活跃，量能配合；但不等于下一周还会继续涨。"
    elif price > 0 and volume < 0:
        label, tone = "缩量上涨", "up"
        plain = "价格上涨，但成交转淡、参与度下降；持续性要再看后面的量能。"
    elif price > 0:
        label, tone = "上涨、量能持平", "up"
        plain = "价格上涨，成交活跃度与上一周期大体相当。"
    elif price < 0 and volume > 0:
        label, tone = "放量下跌", "down"
        plain = "价格下跌且成交放大，分歧和抛压增加，先注意波动风险。"
    elif price < 0 and volume < 0:
        label, tone = "缩量下跌", "down"
        plain = "价格下跌但成交转淡，不能直接理解为抛压结束或即将反弹。"
    elif price < 0:
        label, tone = "下跌、量能持平", "down"
        plain = "价格下跌，成交活跃度与上一周期大体相当。"
    elif volume > 0:
        label, tone = "横盘放量", "flat"
        plain = "价格基本持平、成交放大，多空分歧加大，方向尚未明确。"
    elif volume < 0:
        label, tone = "横盘缩量", "flat"
        plain = "价格基本持平、成交转淡，观望气氛较重，方向尚未明确。"
    else:
        label, tone = "价量持平", "flat"
        plain = "价格和成交活跃度都与上一周期大体相当。"
    if tier:
        plain += tier + "，活跃度变化较大。"
    return {**base, "label": label, "tone": tone, "plain": plain}


def side_view(side: dict) -> dict:
    """读取单侧周指标并生成白话；没有周指标时不编造。"""
    side = side if isinstance(side, dict) else {}
    return classify(side.get("week") if isinstance(side.get("week"), dict) else {})


def pair_line(pair: dict) -> str:
    """逐对一行白话：A/H 各是什么量价关系，缺侧明确写出。"""
    pair = pair if isinstance(pair, dict) else {}
    a = side_view(pair.get("a") if isinstance(pair.get("a"), dict) else {})
    h = side_view(pair.get("h") if isinstance(pair.get("h"), dict) else {})
    return f"A {a['label']}；H {h['label']}。"


def guide() -> str:
    """页面与推送共用的短口径：先解释数字，再提醒量能的边界。"""
    return ("入门先看：A 是内地上市、H 是香港上市，同一家公司两地报价可能不同。"
            "再看两行：① 周涨跌 = 本周最后收盘价 ÷ 上周最后收盘价 − 1；"
            "② 量变 = 本周日均成交量 ÷ 上周日均成交量 − 1。"
            "放量上涨 = 价涨、成交更活跃；缩量上涨 = 价涨、成交转淡；"
            "放量下跌 = 价跌、成交放大；缩量下跌 = 价跌、成交转淡。"
            "量比 = 最新一日成交量 ÷ 前 5 个交易日平均成交量，大于 1 更活跃、小于 1 更清淡。"
            "成交量只代表活跃度，不等于资金净流入，也不单独构成买卖依据。")


def summarize(pairs) -> dict:
    """全市场（本目录）白话计数：先看整体活跃度，再看逐对关系。"""
    labels = ("放量上涨", "缩量上涨", "放量下跌", "缩量下跌")
    counts = {label: 0 for label in labels}
    covered = 0
    active_50 = 0
    for pair in pairs if isinstance(pairs, list) else []:
        if not isinstance(pair, dict):
            continue
        for side in ("a", "h"):
            data = pair.get(side) if isinstance(pair.get(side), dict) else {}
            week = data.get("week") if isinstance(data.get("week"), dict) else {}
            if _number(week.get("pct")) is None:
                continue
            covered += 1
            view = classify(week)
            if view["label"] in counts:
                counts[view["label"]] += 1
            if (_number(week.get("turnover_pct")) or 0) >= 50:
                active_50 += 1
    if covered:
        summary = (f"本周 {covered} 侧有价格数据：放量上涨 {counts['放量上涨']} 侧、"
                   f"缩量上涨 {counts['缩量上涨']} 侧、放量下跌 {counts['放量下跌']} 侧、"
                   f"缩量下跌 {counts['缩量下跌']} 侧。")
        other = covered - sum(counts.values())
        if other:
            summary += f"其余 {other} 侧为量能持平或量能暂缺。"
        if active_50:
            summary += f"其中 {active_50} 侧成交额较上周增加五成以上，活跃度明显升温。"
    else:
        summary = "本周量价数据不足，暂时不能做白话统计。"
    return {"covered": covered, "counts": counts, "active_50": active_50,
            "summary": summary}