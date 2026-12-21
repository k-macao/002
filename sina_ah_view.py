#!/usr/bin/env python3
"""新浪 A+H 量价的字符图与 PushPlus 表格；不生成行情。"""
from __future__ import annotations

import math
import re
import unicodedata
from collections import Counter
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
RISK_BOILERPLATE = {
    "等待双边日K；缺数不视作零。", "两市场方向不一致，单边信号不能代表整对。",
    "量能缺失时不能确认资金配合。", "若后续缩量或回落，需重新评估。",
    "若后续继续放量下跌，需留意承压延续。", "仅描述周量价，不代表下一周方向。",
}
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


def side_data(pair: dict, side: str) -> dict:
    value = pair.get(side) if isinstance(pair, dict) else None
    return value if isinstance(value, dict) else {}


def side_available(data: dict, periods=PERIODS) -> bool:
    return any(number(metric(data, key).get(field)) is not None
               for key, _ in periods for field in ("pct", "vol_pct"))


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


def _clean_missing(summary: str) -> str:
    summary = re.sub(r'^仅[AH]侧有数据[；;：: ]*', '', summary)
    summary = re.sub(r'[；;，,]?[AH]侧缺数(?:，无法验证共振)?[。.]?', '', summary)
    summary = re.sub(r'[；;，,]?无法验证共振[。.]?', '', summary)
    return summary.strip('；;，,。. ')


def pair_ai(pair: dict) -> dict:
    rule = ah_analysis.rule_pair(pair)
    ai = dict(rule)
    if isinstance(pair.get("ai"), dict):
        ai.update({key: value for key, value in pair["ai"].items()
                   if value is not None and value != ''})
    enhanced = ai.get("llm") if isinstance(ai.get("llm"), dict) else {}
    summary = str(enhanced.get("summary") or ai.get("summary") or "A/H 周数据不足")
    signal = str(ai.get("signal") or "")
    a = number(metric(side_data(pair, "a"), "week").get("pct"))
    h = number(metric(side_data(pair, "h"), "week").get("pct"))
    if a is None and h is None:
        volume = any(number(metric(side_data(pair, side), "week").get("vol_pct")) is not None
                     for side in ("a", "h"))
        summary = "A/H 周价缺数" if volume else "A/H 周数据不足"
    elif a is None or h is None:
        present = "A" if a is not None else "H"
        if not enhanced.get("summary") and summary == rule.get("summary"):
            summary = f'{present}侧{rule["sides"][present.lower()]}'
        else:
            summary = _clean_missing(summary)
        if not summary:
            summary = f'{present}侧{rule["sides"][present.lower()]}'
    else:
        summary = re.sub(r'^A/H\s*', '', summary)
        signal = re.sub(r'^A/H\s*', '', signal)
        if signal and signal not in summary:
            summary = f"{signal}；{summary}"
    risk = str(enhanced.get("risk") or "").strip()
    if risk in RISK_BOILERPLATE or risk == summary:
        risk = ""
    return {"summary": summary, "risk": risk}


def group_summary(ai) -> str:
    if not isinstance(ai, dict):
        return ""
    top = ai.get("top") if isinstance(ai.get("top"), list) else []
    names = [str(name) for name in top if name]
    if names:
        return "异动：" + "、".join(names)
    summary = str(ai.get("summary") or "")
    match = re.search(r'量价异动优先观察：([^。]+)', summary)
    if match:
        return "异动：" + match.group(1)
    if summary and not any(word in summary for word in ("至少一侧", "同涨", "同跌", "方向分歧")):
        return summary
    return ""


def _width(value: str) -> int:
    return sum(2 if unicodedata.east_asian_width(char) in ("W", "F") else 1 for char in value)


def _pad(value: str, width: int) -> str:
    return value + " " * max(0, width - _width(value))


def _signal(pair: dict, static: bool) -> str:
    if static:
        return "待行情"
    a = number(metric(side_data(pair, "a"), "week").get("pct"))
    h = number(metric(side_data(pair, "h"), "week").get("pct"))
    if a is not None and h is None:
        return "仅A"
    if h is not None and a is None:
        return "仅H"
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


def _text_value(data: dict, decimals: int, compact: bool) -> str:
    week = metric(data, "week")
    price, volume = week.get("pct"), week.get("vol_pct")
    if number(price) is None and number(volume) is None:
        return "—"
    def value_text(value):
        text = pct(value, decimals)
        return text[:-1] if compact and text.endswith('%') else text
    if number(price) is None:
        return f'量{value_text(volume)}'
    if number(volume) is None:
        return value_text(price)
    separator = '/' if compact else ' / '
    return f'{value_text(price)}{separator}{value_text(volume)}'


def text_table(pairs, *, static: bool = False, decimals: int = 2, compact: bool = False) -> str:
    """可复制的字符表：一对一行，缺侧只用一个占位。"""
    entries = []
    for pair in pairs if isinstance(pairs, list) else []:
        if not isinstance(pair, dict) or not pair.get("name"):
            continue
        values = [_text_value(side_data(pair, side), decimals, compact) for side in ("a", "h")]
        entries.append((pair, values))
    name_width = max([10] + [_width(str(pair['name'])) for pair, _ in entries])
    field_width = max([14 if compact else 16] + [_width(value) for _, values in entries for value in values])
    unit = '%' if compact else ''
    rows = [f'{_pad("标的", name_width)}│{_pad("A 价/量" + unit, field_width)}│'
            f'{_pad("H 价/量" + unit, field_width)}│共振',
            f'{"─" * name_width}┼{"─" * field_width}┼{"─" * field_width}┼──────']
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
    value = str(side_data(pair, side).get("symbol") or "")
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


def metadata(pairs, sides=SIDES) -> dict:
    pairs = pairs if isinstance(pairs, list) else []
    sources, dates = [], []
    by_side = {}
    for side, _ in sides:
        by_side[side] = {"sources": [], "dates": []}
        for pair in pairs:
            data = side_data(pair, side)
            source, date = _source(data), str(data.get("as_of") or "")
            if source:
                sources.append(source)
                if source not in by_side[side]["sources"]:
                    by_side[side]["sources"].append(source)
            if date:
                dates.append(date)
                if date not in by_side[side]["dates"]:
                    by_side[side]["dates"].append(date)
    def common(values):
        return Counter(values).most_common(1)[0][0] if values else ""
    def unique(values):
        return list(dict.fromkeys(values))
    def side_common(field):
        result = {}
        for side, _ in sides:
            values = []
            for pair in pairs:
                data = side_data(pair, side)
                value = _source(data) if field == 'sources' else str(data.get('as_of') or '')
                if value:
                    values.append(value)
            result[side] = common(values)
        return result
    source_side_common, date_side_common = side_common('sources'), side_common('dates')
    def exceptions(field, side_values):
        for side, _ in sides:
            values = by_side[side][field]
            expected = side_values.get(side) or common(sources if field == 'sources' else dates)
            if len(values) > 1 and any(value != expected for value in values):
                return True
        return False
    return {"sources": unique(sources), "dates": unique(dates),
            "source": sources[0] if len(unique(sources)) == 1 else "",
            "date": dates[0] if len(unique(dates)) == 1 else "",
            "source_common": common(sources), "date_common": common(dates),
            "source_by_side": {side: entry['sources'] for side, entry in by_side.items()},
            "date_by_side": {side: entry['dates'] for side, entry in by_side.items()},
            "source_side_common": source_side_common, "date_side_common": date_side_common,
            "source_exceptions": exceptions('sources', source_side_common),
            "date_exceptions": exceptions('dates', date_side_common)}


def meta_text(meta: dict, field: str, sides=SIDES) -> str:
    values = meta.get(field + 's') or []
    if len(values) == 1:
        return values[0]
    if len(values) < 2:
        return ""
    grouped = meta.get(field + '_side_common') or {}
    if len(set(value for value in grouped.values() if value)) > 1:
        return ' / '.join(f'{label} {grouped[side]}' for side, label in sides if grouped.get(side))
    return str(meta.get(field + '_common') or values[0])


def row_meta(meta: dict, data: dict, side: str) -> dict:
    source, date = _source(data), str(data.get("as_of") or "")
    expected_source = (meta.get('source_side_common') or {}).get(side) or meta.get('source_common')
    expected_date = (meta.get('date_side_common') or {}).get(side) or meta.get('date_common')
    return {'source': source if source and source != expected_source else '',
            'date': date if date and date != expected_date else ''}


def _push_metric(data: dict, key: str, label: str, decimals: int) -> str:
    value = metric(data, key)
    price, volume = value.get("pct"), value.get("vol_pct")
    if number(price) is None and number(volume) is None:
        if key != 'week':
            return ''
        return (f'<div data-period="{_esc(key)}" aria-label="{_esc(label)}缺数" '
                f'style="color:{COLORS["missing"]};white-space:nowrap;">{_esc(label)}缺数</div>')
    color = COLORS[tone(price if number(price) is not None else volume)]
    title = '；'.join(part for part in (
        f'{label}涨跌 {pct(price, decimals)}' if number(price) is not None else '',
        f'{label}日均量变 {pct(volume, decimals)}' if number(volume) is not None else '') if part)
    if number(price) is None:
        text = f'{label} 量 {pct(volume, decimals)}'
    elif number(volume) is None:
        text = f'{label} {pct(price, decimals)}'
    else:
        text = f'{label} {pct(price, decimals)} / {pct(volume, decimals)}'
    return (f'<div data-period="{_esc(key)}" title="{_esc(title)}" '
            f'style="color:{color};font-weight:700;white-space:normal;word-break:normal;overflow-wrap:normal;">'
            f'{_esc(text)}</div>')


def _push_chart(data: dict) -> str:
    week = metric(data, "week")
    lines = []
    for key, label in (("pct", "价"), ("vol_pct", "量")):
        value = week.get(key)
        if number(value) is None:
            continue
        description = f"周{label} {pct(value)}"
        lines.append(f'<div style="color:{COLORS[tone(value)]};font:9px/1.2 Consolas,PingFang SC,Microsoft YaHei,monospace;'
                     f'white-space:nowrap;word-break:normal;overflow-wrap:normal;" '
                     f'title="{_esc(description)}">{label} {_esc(bar(value))}</div>')
    return ''.join(lines)


def _push_overview(pairs) -> str:
    counts = overview(pairs)
    bits = [f'<span style="color:{color};font-weight:700;">{label} {counts[key]}</span>'
            for key, label, color in STATUSES if counts[key]]
    return '<div class="ev" data-sina-ah-overview="true"><b>共振</b> ' + ' / '.join(bits) + '</div>'


def _push_table(pairs, start: int, periods, sides, decimals: int, level: int, meta: dict) -> str:
    headers = (('标的', '24%'), ('价 / 量', '48%'), ('周图', '28%'))
    head = ''.join(f'<th scope="col" style="width:{width};color:#ffffff;text-align:left;'
                   f'white-space:nowrap;word-break:normal;">{_esc(label)}</th>'
                   for label, width in headers)
    rows = []
    for index, pair in enumerate(pairs, start):
        name = str(pair.get("name") or "")
        stripe, ai_stripe = STRIPES[index % 2], AI_STRIPES[index % 2]
        cells = []
        pair_available = any(side_available(side_data(pair, side), periods) for side, _ in sides)
        if not pair_available:
            cells.append(f'<tr data-empty-pair="true" bgcolor="{stripe}" style="background:{stripe};">'
                         f'<th scope="row" style="text-align:left;color:#172019;white-space:nowrap;">'
                         f'<b>{_esc(name)}</b></th><td colspan="2" data-empty="true" '
                         f'style="color:#52614f;">A/H 暂无行情</td></tr>')
            rows.append(f'<tbody data-pair="{_esc(name)}">{"".join(cells)}</tbody>')
            continue
        for position, (side, side_label) in enumerate(sides):
            data = side_data(pair, side)
            code = _code(pair, side)
            available = side_available(data, periods)
            exceptions = row_meta(meta, data, side)
            details = [f'<small style="display:block;color:#52614f;font-size:9px;line-height:1.2;">{_esc(code)}</small>'] if code and available else []
            for field, value in exceptions.items():
                if value:
                    details.append(f'<small style="display:block;color:#52614f;font-size:8px;line-height:1.2;white-space:nowrap;">{_esc(value)}</small>')
            visible_name = f'{name}·{side_label}' if position == 0 else side_label
            name_html = (f'<th scope="row" aria-label="{_esc(name)}·{_esc(side_label)}" '
                         f'style="text-align:left;color:#172019;white-space:nowrap;word-break:normal;">'
                         f'<b>{_esc(visible_name)}</b>{"".join(details)}</th>')
            if available:
                metrics_html = ''.join(_push_metric(data, key, label, decimals) for key, label in periods)
                cells.append(f'<tr data-side="{_esc(side)}" bgcolor="{stripe}" style="background:{stripe};">'
                             f'{name_html}<td style="padding:4px 3px;">{metrics_html}</td>'
                             f'<td data-chart="week" style="padding:4px 3px;">{_push_chart(data)}</td></tr>')
            else:
                cells.append(f'<tr data-side="{_esc(side)}" data-empty="true" bgcolor="{stripe}" style="background:{stripe};">'
                             f'{name_html}<td colspan="2" data-empty="true" style="color:#52614f;">暂无行情</td></tr>')
        ai = pair_ai(pair)
        risk = f'；{_esc(ai["risk"])}' if level >= 1 and ai['risk'] else ''
        cells.append(f'<tr data-ai="true" bgcolor="{ai_stripe}" style="background:{ai_stripe};">'
                     f'<td colspan="3" style="color:#172019;word-break:normal;">'
                     f'<b aria-label="AI 周解读">AI</b> {_esc(ai["summary"])}{risk}</td></tr>')
        rows.append(f'<tbody data-pair="{_esc(name)}">{"".join(cells)}</tbody>')
    return (f'<table class="sina-ah-push-table" role="table" cellpadding="4" cellspacing="0" '
            f'style="width:100%;table-layout:fixed;border-collapse:collapse;font-size:11px;line-height:1.35;'
            f'word-break:normal;overflow-wrap:normal;"><thead><tr bgcolor="#172019" '
            f'style="background:#172019;">{head}</tr></thead>{"".join(rows)}</table>')


def push_html(ah: dict, *, level: int = 2, periods=PERIODS, sides=SIDES,
              decimals: int = 2, pulled_at: str = "") -> str:
    """每 5 对一个顶层卡片；续表只保留组号，来源与图例只出现一次。"""
    if not isinstance(ah, dict):
        return ""
    pairs = [pair for pair in (ah.get("pairs") or [])
             if isinstance(pair, dict) and pair.get("name")]
    if not pairs:
        return ""
    requested = list(periods or PERIODS)
    sides = list(sides or SIDES)
    periods = [(key, label) for key, label in requested if key == 'week' or any(
        number(metric(side_data(pair, side), key).get(field)) is not None
        for pair in pairs for side, _ in sides for field in ('pct', 'vol_pct'))] or requested
    count = ah.get("n_pairs") or len(pairs)
    meta = metadata(pairs, sides)
    has_data = any(side_available(side_data(pair, side), periods) for pair in pairs for side, _ in sides)
    if not has_data:
        has_other = any(side_available(side_data(pair, side), PERIODS) for pair in pairs for side, _ in sides)
        status = '暂无周行情' if has_other and all(key == 'week' for key, _ in periods) else '暂无行情'
        return ('<div class="card sina-ah-card" data-sina-ah-part="1" data-empty="true">'
                '<div class="hdr"><span class="tag">新浪财经 · A+H 量价</span></div>'
                f'<div class="ev">{_esc(count)} 对；{status}</div></div>')
    source_text = meta_text(meta, 'source', sides)
    if not source_text:
        if ah.get('alpha_sides') and not ah.get('sina_sides'):
            source_text = 'AlphaPilot'
        elif ah.get('alpha_sides') and ah.get('sina_sides'):
            source_text = '新浪财经MCP / AlphaPilot'
        else:
            source_text = '新浪财经MCP'
    sub = [f'{count} 对', '/'.join(label for _, label in periods)]
    if pulled_at:
        sub.append(f'拉取 {_esc(pulled_at)}')
    if source_text:
        sub.append('来源 ' + _esc(source_text))
    date_text = meta_text(meta, 'date', sides)
    if date_text:
        sub.append('截至 ' + _esc(date_text))
    if isinstance(ah.get("complete_pairs"), int) and isinstance(ah.get("expected_pairs"), int):
        complete, expected = ah['complete_pairs'], ah['expected_pairs']
        sub.append(f'双边 {complete}/{expected}')
    group_ai = ah.get("ai") if isinstance(ah.get("ai"), dict) else {}
    summary = group_summary(group_ai)
    batches = [pairs[i:i + PUSH_BATCH] for i in range(0, len(pairs), PUSH_BATCH)]
    has_week = any(number(metric(side_data(pair, side), 'week').get(field)) is not None
                   for pair in pairs for side, _ in sides for field in ('pct', 'vol_pct'))
    output = []
    for index, batch in enumerate(batches):
        title = '新浪财经 · A+H 量价' if index == 0 else f'续表 {index + 1}/{len(batches)}'
        intro = ''
        if index == 0 and summary:
            intro += f'<div class="ev" data-sina-ah-summary="true"><b>AI 周量价</b> {_esc(summary)}</div>'
        if index == 0:
            intro += _push_overview(pairs)
        if index == 0 and has_week:
            intro += '<div class="ev" data-sina-ah-legend="true"><b>图</b> 右涨/放量，左跌/缩量；每格1%，满5%。</div>'
        subtitle = (f'<span class="sub" data-sina-ah-meta="true" '
                    f'style="min-width:0;word-break:normal;">{" · ".join(sub)}</span>') if index == 0 else ''
        output.append(f'<div class="card sina-ah-card" data-sina-ah-part="{index + 1}">'
                      f'<div class="hdr" style="flex-wrap:wrap;gap:4px 8px;">'
                      f'<span class="tag">{title}</span>{subtitle}</div>'
                      f'{intro}{_push_table(batch, index * PUSH_BATCH, periods, sides, decimals, level, meta)}</div>')
    if has_week:
        text = text_table(pairs, decimals=decimals, compact=True)
        output.append('<div class="card sina-ah-card" data-sina-ah-text="true"><div class="hdr">'
                      '<span class="tag">A+H 量价字符表</span></div>'
                      '<pre style="margin:5px 0 0;padding:6px;background:#172019;color:#ffffff;'
                      'font:9px/1.5 Consolas,PingFang SC,Microsoft YaHei,monospace;font-size:clamp(8px,2.5vw,9px);white-space:pre;overflow:auto;">'
                      f'{_esc(text)}</pre></div>')
    return ''.join(output)
