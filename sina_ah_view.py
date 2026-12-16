#!/usr/bin/env python3
"""新浪 A+H 量价的字符图与 PushPlus 表格；不生成行情。"""
from __future__ import annotations

import math
import unicodedata
from html import escape

import ah_analysis
import ah_pairs

PERIODS = (("week", "周"), ("month", "月"), ("quarter", "季"))
SIDES = (("a", "A"), ("h", "H"))
STATUSES = (("up", "同涨", "#5f8f00"), ("down", "同跌", "#b3343b"),
            ("mixed", "分歧", "#9a6500"), ("flat", "持平", "#52614f"),
            ("missing", "单边/缺数", "#718078"))
COLORS = {"up": "#28651f", "down": "#a52e36", "flat": "#52614f", "missing": "#52614f"}
STRIPES = ("#f1f6e9", "#ffffff")
AI_STRIPES = ("#e5efda", "#edf3e6")
CHART_WIDTH = 5
PUSH_BATCH = 5
_CATALOG = {pair["name"]: pair for pair in ah_pairs.PAIRS}


def number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return value if math.isfinite(value) else None


def tone(value) -> str:
    value = number(value)
    if value is None:
        return "missing"
    return "up" if value > 0 else ("down" if value < 0 else "flat")


def pct(value, decimals: int = 2) -> str:
    value = number(value)
    if value is None:
        return "—"
    if value == 0:
        value = 0
    decimals = max(0, min(6, int(decimals))) if isinstance(decimals, int) else 2
    return f"{value:+.{decimals}f}%" if value else f"{value:.{decimals}f}%"


def bar(value, width: int = CHART_WIDTH) -> str:
    """零轴字符图：每侧 5 格，每格 1%，满格 5%；非零不足一格仍显示一格。"""
    value = number(value)
    if value is None:
        return "—"
    width = max(1, min(10, int(width)))
    empty = "·" * width
    if value == 0:
        return empty + "┼" + empty
    filled = min(width, max(1, math.ceil(abs(value))))
    if value < 0:
        return "·" * (width - filled) + "▰" * filled + "│" + empty
    return empty + "│" + "▰" * filled + "·" * (width - filled)


def metric(data, period: str) -> dict:
    value = data.get(period) if isinstance(data, dict) else None
    return value if isinstance(value, dict) else {}


def overview(pairs) -> dict:
    out = {key: 0 for key, _, _ in STATUSES}
    out.update(total=0, complete=0)
    for pair in pairs if isinstance(pairs, list) else []:
        if not isinstance(pair, dict) or not pair.get("name"):
            continue
        out["total"] += 1
        a = number(metric(pair.get("a"), "week").get("pct"))
        h = number(metric(pair.get("h"), "week").get("pct"))
        if a is None or h is None:
            out["missing"] += 1
        elif a == h == 0:
            out["flat"] += 1
            out["complete"] += 1
        elif a > 0 and h > 0:
            out["up"] += 1
            out["complete"] += 1
        elif a < 0 and h < 0:
            out["down"] += 1
            out["complete"] += 1
        else:
            out["mixed"] += 1
            out["complete"] += 1
    return out


def pair_ai(pair: dict) -> dict:
    ai = ah_analysis.rule_pair(pair)
    if isinstance(pair.get("ai"), dict):
        ai.update({key: value for key, value in pair["ai"].items()
                   if value is not None and value != ''})
    enhanced = ai.get("llm") if isinstance(ai.get("llm"), dict) else {}
    summary = str(enhanced.get("summary") or ai.get("summary") or "本周数据不足，暂不判断。")
    signal = str(ai.get("signal") or "")
    if signal and signal not in summary:
        summary = f"{signal}；{summary}"
    return {"summary": summary, "risk": str(enhanced.get("risk") or ai.get("risk") or "")}


def _width(value: str) -> int:
    return sum(2 if unicodedata.east_asian_width(char) in ("W", "F") else 1 for char in value)


def _pad(value: str, width: int) -> str:
    return value + " " * max(0, width - _width(value))


def _signal(pair: dict, static: bool) -> str:
    if static:
        return "待行情"
    signal = str((pair.get("ai") or {}).get("signal") or "") if isinstance(pair.get("ai"), dict) else ""
    if not signal:
        signal = str(pair_ai(pair).get("summary") or "")
    if "同涨" in signal:
        return "同涨"
    if "同跌" in signal:
        return "同跌"
    if "分歧" in signal:
        return "分歧"
    if "持平" in signal:
        return "持平"
    if "仅A" in signal:
        return "仅A"
    if "仅H" in signal:
        return "仅H"
    return "缺数"


def text_table(pairs, *, static: bool = False, decimals: int = 2) -> str:
    """可复制的字符表：一对一行，保留周价/量及共振状态。"""
    entries = []
    for pair in pairs if isinstance(pairs, list) else []:
        if not isinstance(pair, dict) or not pair.get("name"):
            continue
        values = []
        for side in ("a", "h"):
            data = pair.get(side) if isinstance(pair.get(side), dict) else {}
            week = metric(data, "week")
            values.append(f'{pct(week.get("pct"), decimals)} / {pct(week.get("vol_pct"), decimals)}')
        entries.append((pair, values))
    name_width = max([10] + [_width(str(pair['name'])) for pair, _ in entries])
    field_width = max([18] + [_width(value) for _, values in entries for value in values])
    rows = [f'{_pad("标的", name_width)}│{_pad("A 周价 / 量", field_width)}│'
            f'{_pad("H 周价 / 量", field_width)}│共振',
            f'{"─" * name_width}┼{"─" * field_width}┼{"─" * field_width}┼────────']
    for pair, values in entries:
        rows.append(f'{_pad(str(pair["name"]), name_width)}│{_pad(values[0], field_width)}│'
                    f'{_pad(values[1], field_width)}│{_signal(pair, static)}')
    return "\n".join(rows)


def _esc(value) -> str:
    return escape(str(value if value is not None else ""), quote=True)


def _code(pair: dict, side: str) -> str:
    codes = pair.get("codes") if isinstance(pair.get("codes"), dict) else {}
    if codes.get(side):
        return str(codes[side])
    catalog = _CATALOG.get(pair.get("name")) or {}
    if catalog.get(side):
        return str(catalog[side])
    data = pair.get(side) if isinstance(pair.get(side), dict) else {}
    value = str(data.get("symbol") or "")
    if not value:
        return ""
    if side == "a" and len(value) == 8 and value[:2].lower() in ("sh", "sz") and value[2:].isdigit():
        return f"{value[2:]}.{value[:2].upper()}"
    if side == "h" and value.isdigit():
        return f"{value.zfill(5)}.HK"
    return value


def _source(data: dict) -> str:
    source = str(data.get("source") or "")
    return "新浪财经MCP" if source.lower() == "sina" else source


def _metric_text(data: dict, key: str, label: str, decimals: int) -> str:
    value = metric(data, key)
    if not value:
        return f"{label} —"
    price, volume = value.get("pct"), value.get("vol_pct")
    if number(price) is None and number(volume) is None:
        return f"{label} —"
    return f"{label} {pct(price, decimals)}（量{pct(volume, decimals)}）"


def _push_metric(data: dict, key: str, label: str, decimals: int) -> str:
    value = metric(data, key)
    text = _metric_text(data, key, label, decimals)
    color = COLORS[tone(value.get("pct"))]
    return (f'<td data-period="{_esc(key)}" style="white-space:nowrap;">'
            f'<span style="color:{color};font-weight:700;">{_esc(text)}</span></td>')


def _push_chart(data: dict) -> str:
    week = metric(data, "week")
    lines = []
    for key, label in (("pct", "价"), ("vol_pct", "量")):
        value = week.get(key)
        text = bar(value)
        color = COLORS[tone(value)]
        description = f"周{label} {pct(value)}" if number(value) is not None else f"周{label}缺数"
        lines.append(f'<div style="color:{color};font:11px/1.15 Consolas,monospace;white-space:nowrap;" '
                     f'title="{_esc(description)}">{label} {_esc(text)}</div>')
    return f'<td data-chart="week">{"".join(lines)}</td>'


def _push_overview(pairs) -> str:
    counts = overview(pairs)
    bits = []
    for key, label, color in STATUSES:
        bits.append(f'<span style="color:{color};font-weight:700;">{label} {counts[key]}</span>')
    return '<div class="ev" data-sina-ah-overview="true"><b>共振</b> ' + ' / '.join(bits) + '</div>'


def _push_table(pairs, start: int, periods, sides, decimals: int, level: int) -> str:
    headers = ['标的 / 市场'] + [f'{label}涨跌 / 量变' for _, label in periods] + ['周字符图', '来源 / 截至']
    head = ''.join(f'<th scope="col" style="color:#ffffff;text-align:left;white-space:nowrap;">{_esc(label)}</th>'
                   for label in headers)
    rows = []
    for index, pair in enumerate(pairs, start):
        name = str(pair.get("name") or "")
        stripe = STRIPES[index % 2]
        ai_stripe = AI_STRIPES[index % 2]
        cells = []
        for side, side_label in sides:
            data = pair.get(side) if isinstance(pair.get(side), dict) else {}
            code = _code(pair, side)
            source = _source(data)
            as_of = str(data.get("as_of") or "")
            code_html = f'<br><small style="color:#52614f;">{_esc(code)}</small>' if code else ''
            date_html = f'<br><small>{_esc(as_of)}</small>' if as_of else ''
            metrics_html = ''.join(_push_metric(data, key, label, decimals) for key, label in periods)
            cells.append(
                f'<tr data-side="{_esc(side)}" bgcolor="{stripe}" style="background:{stripe};">'
                f'<th scope="row" style="text-align:left;color:#172019;white-space:nowrap;">'
                f'<b>{_esc(name)}·{_esc(side_label)}</b>{code_html}</th>'
                f'{metrics_html}{_push_chart(data)}'
                f'<td style="color:#52614f;white-space:nowrap;">{_esc(source or "—")}{date_html}</td></tr>')
        ai = pair_ai(pair)
        risk = f'；{_esc(ai["risk"])}' if level >= 1 and ai["risk"] else ''
        cells.append(f'<tr data-ai="true" bgcolor="{ai_stripe}" style="background:{ai_stripe};">'
                     f'<td colspan="{len(headers)}" style="color:#172019;">'
                     f'<b>{_esc(name)}·AI 周解读</b> {_esc(ai["summary"])}{risk}</td></tr>')
        rows.append(f'<tbody data-pair="{_esc(name)}">{"".join(cells)}</tbody>')
    return (f'<table class="sina-ah-push-table" role="table" cellpadding="4" cellspacing="0" '
            f'style="width:100%;border-collapse:collapse;font-size:11px;line-height:1.4;">'
            f'<thead><tr bgcolor="#172019" style="background:#172019;">{head}</tr></thead>'
            f'{"".join(rows)}</table>')


def push_html(ah: dict, *, level: int = 2, periods=PERIODS, sides=SIDES,
              decimals: int = 2, pulled_at: str = "") -> str:
    """每 5 对一个顶层卡片，便于 PushPlus 分页时保持表格完整。"""
    if not isinstance(ah, dict):
        return ""
    pairs = [pair for pair in (ah.get("pairs") or [])
             if isinstance(pair, dict) and pair.get("name")]
    if not pairs:
        return ""
    periods = list(periods or PERIODS)
    sides = list(sides or SIDES)
    count = ah.get("n_pairs") or len(pairs)
    sub = [f'{count} 对', '/'.join(label for _, label in periods)]
    if pulled_at:
        sub.append(f'拉取 {_esc(pulled_at)}')
    sina_sides = ah.get("sina_sides")
    alpha_sides = ah.get("alpha_sides")
    if not isinstance(sina_sides, int):
        sina_sides = sum(_source(pair.get(side) if isinstance(pair.get(side), dict) else {}) == '新浪财经MCP'
                         for pair in pairs for side in ('a', 'h'))
    if not isinstance(alpha_sides, int):
        alpha_sides = sum(_source(pair.get(side) if isinstance(pair.get(side), dict) else {}) == 'AlphaPilot'
                          for pair in pairs for side in ('a', 'h'))
    if alpha_sides and sina_sides:
        sub.append('来源 新浪财经MCP / AlphaPilot')
    elif alpha_sides:
        sub.append('来源 AlphaPilot')
    else:
        sub.append('来源 新浪财经MCP')
    if isinstance(ah.get("complete_pairs"), int) and isinstance(ah.get("expected_pairs"), int):
        sub.append(f'双边 {ah["complete_pairs"]}/{ah["expected_pairs"]}')
    group_ai = ah.get("ai") if isinstance(ah.get("ai"), dict) else {}
    summary = str(group_ai.get("summary") or "")
    batches = [pairs[i:i + PUSH_BATCH] for i in range(0, len(pairs), PUSH_BATCH)]
    output = []
    for index, batch in enumerate(batches):
        title = '新浪财经 · A+H 量价' if index == 0 else 'A+H 量价续表'
        continuation = f'第 {index + 1}/{len(batches)} 组' if index else ''
        intro = ''
        if index == 0 and summary:
            intro += f'<div class="ev" data-sina-ah-summary="true"><b>AI 周量价</b> {_esc(summary)}</div>'
        if index == 0:
            intro += _push_overview(pairs)
        legend = '<div class="ev" data-sina-ah-legend="true"><b>字符图</b> 价 / 量：右涨或放量，左跌或缩量；每格 1%，满格 5%；— 缺数。</div>'
        output.append(f'<div class="card" data-sina-ah-part="{index + 1}"><div class="hdr">'
                      f'<span class="tag">{title}</span><span class="sub">'
                      f'{" · ".join(sub + ([continuation] if continuation else []))}</span></div>'
                      f'{intro}{legend}{_push_table(batch, index * PUSH_BATCH, periods, sides, decimals, level)}</div>')
    text = text_table(pairs, decimals=decimals)
    output.append('<div class="card" data-sina-ah-text="true"><div class="hdr">'
                  '<span class="tag">A+H 量价字符表</span></div>'
                  '<pre style="margin:5px 0 0;padding:6px;background:#172019;color:#ffffff;'
                  'font:11px/1.5 Consolas,monospace;white-space:pre;overflow:auto;">'
                  f'{_esc(text)}</pre></div>')
    return ''.join(output)
