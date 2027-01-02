#!/usr/bin/env python3
"""推送界面的小型设计系统：统一图标、标题装饰与语义色入口。

设计约束（对应五步改造）：
1. 间距：4 / 8 / 12 / 16 / 24 / 32 px 六档，卡片只保留一个主结论。
2. 配色：中性色承担结构，强调色只标主数据；涨跌色只表达方向。
3. 图标：20×20 画布、16×16 展示、1.5px 圆头描边，不使用 emoji。
4. 字体：主结论 15px、正文 13px、辅助 11px，数字统一等宽数字特性。
5. 图表：热度 / 量能共用同一套轨道与刻度语言，真实值决定长度。

图标是内联 SVG，标题文字仍由原 ``<span class="tag">`` 承载；即使阅读端
剥离 SVG，信息层级与可访问性也不受影响。图标不携带文字，事实清洗与
数字保真不需要为装饰路径放宽。
"""
from __future__ import annotations

import re

ICON_VIEWBOX = 20
ICON_SIZE = 16
ICON_STROKE = 1.5
SPACING = (4, 8, 12, 16, 24, 32)

# 全部路径使用 20×20 线性网格；只用 path/circle，不用填充型彩色插画。
_ICON_SHAPES = {
    "summary": '<path d="M5 3.5h7l3 3V16.5H5z"/><path d="M12 3.5v3h3M8 10h4M8 13h4M8 16h2"/>',
    "weekly": '<rect x="3.5" y="4.5" width="13" height="12" rx="1.5"/><path d="M6.5 3v3M13.5 3v3M3.5 8h13M6 12l2 2 5-5"/>',
    "quant": '<path d="M4 16V9M10 16V4M16 16v-5"/><path d="M2.5 16.5h15"/>',
    "market": '<path d="M3 15l4-4 3 2 6-7"/><path d="M12.5 6H17v4.5"/><path d="M3 17.5h14"/>',
    "heat": '<rect x="3.5" y="3.5" width="5" height="5"/><rect x="11.5" y="3.5" width="5" height="5"/><rect x="3.5" y="11.5" width="5" height="5"/><rect x="11.5" y="11.5" width="5" height="5"/>',
    "policy": '<path d="M3 7h14M5 7v8M10 7v8M15 7v8M3 16.5h14M4 4.5h12"/>',
    "framework": '<circle cx="10" cy="10" r="6.5"/><path d="M10 3.5v13M3.5 10h13M6 6l8 8M14 6l-8 8"/>',
    "opportunity": '<circle cx="10" cy="10" r="6.5"/><circle cx="10" cy="10" r="2.5"/><path d="M10 2v2.5M10 15.5V18M2 10h2.5M15.5 10H18"/>',
    "radar": '<circle cx="10" cy="10" r="6.5"/><circle cx="10" cy="10" r="2.5"/><path d="M10 10l4-4M10 1.5v2M18.5 10h-2"/>',
    "news": '<path d="M4 4.5h12v11H4z"/><path d="M7 8h6M7 11h6M7 14h3"/>',
    "flash": '<path d="M10.5 2.5L4.5 11h4l-1 6.5L14 9.5h-4z"/>',
    "lab": '<path d="M8 3.5h4M9 3.5v5l-4 7.5h10l-4-7.5v-5"/><path d="M7.5 13h5"/>',
    "layers": '<path d="M10 3L18 7l-8 4-8-4z"/><path d="M3 11l7 3.5 7-3.5M3 15l7 3.5 7-3.5"/>',
    "momentum": '<path d="M3 15.5h14"/><path d="M4 13l4-4 3 2 5-6"/><path d="M12.5 5H16v3.5"/>',
    "globe": '<circle cx="10" cy="10" r="7"/><path d="M3 10h14M10 3c2 2 3 4.3 3 7s-1 5-3 7c-2-2-3-4.3-3-7s1-5 3-7z"/>',
    "risk": '<path d="M10 3L18 17H2z"/><path d="M10 8v4M10 15h.01"/>',
    "data": '<ellipse cx="10" cy="5" rx="6" ry="2.5"/><path d="M4 5v5c0 1.4 2.7 2.5 6 2.5s6-1.1 6-2.5V5M4 10v5c0 1.4 2.7 2.5 6 2.5s6-1.1 6-2.5v-5"/>',
}

_TITLE_ICONS = (
    (("港股周度", "周度走势"), "weekly"),
    (("每日总结",), "summary"),
    (("量化", "时序动量"), "quant"),
    (("看盘", "市场透视"), "market"),
    (("热力",), "heat"),
    (("政策",), "policy"),
    (("大 V", "大V"), "framework"),
    (("板块机会", "机会"), "opportunity"),
    (("挖掘机", "独立开发", "雷达"), "radar"),
    (("金十", "快讯"), "flash"),
    (("指标", "实验"), "lab"),
    (("A+H", "量价", "溢价"), "layers"),
    (("动量",), "momentum"),
    (("风险", "预警"), "risk"),
    (("数据", "溯源"), "data"),
    (("新闻", "资讯", "全球"), "globe"),
)

_HEADER_RE = re.compile(
    r'(?P<open><div class="hdr"[^>]*>)(?!<span class="section-head">)'
    r'(?P<tag><span class="tag">(?P<title>[^<]+)</span>)'
)


def icon_name_for(title: str) -> str:
    """按栏目名选择功能图标；未知栏目回落到中性数据图标。"""
    text = str(title or "")
    for needles, name in _TITLE_ICONS:
        if any(needle in text for needle in needles):
            return name
    return "news"


def icon(name: str) -> str:
    """返回统一风格的装饰性 SVG；不带 title，避免读屏重复栏目名。"""
    shape = _ICON_SHAPES.get(name) or _ICON_SHAPES["news"]
    return (
        f'<svg class="ui-icon" viewBox="0 0 {ICON_VIEWBOX} {ICON_VIEWBOX}" '
        f'aria-hidden="true">{shape}</svg>'
    )


def decorate_headers(markup: str) -> str:
    """给每张卡的主栏目标题加统一图标，标题文字与标签结构原样保留。

    只在推送最终渲染层做一次，避免各业务模块各自挑选 emoji / 尺寸；已经包装过
    的标题不重复处理，保证分页后再次调用也稳定。
    """
    def _replace(match: re.Match) -> str:
        title = match.group("title")
        return (match.group("open")
                + f'<span class="section-head">{icon(icon_name_for(title))}'
                + match.group("tag") + "</span>")

    return _HEADER_RE.sub(_replace, markup or "")


def tone_class(value, *, missing: str = "") -> str:
    """数值方向 → 语义色类；零 / 缺数不借用涨跌色。"""
    if value is None:
        return missing
    try:
        value = float(value)
    except (TypeError, ValueError):
        return missing
    if value > 0:
        return "tone-up"
    if value < 0:
        return "tone-down"
    return "tone-flat"


def _compact_for(css: str, markup: str) -> str:
    """按当前真实正文裁剪未使用组件，避免容量档为不存在的卡片付样式成本。"""
    classes = set()
    for found in re.findall(r'class="([^"]*)"', markup or ""):
        classes.update(found.split())
    if not classes:
        return css

    def _keep(match: re.Match) -> str:
        selector = match.group(1)
        needed = re.findall(r"\.([A-Za-z][\w-]*)", selector)
        if not needed or any(name in classes for name in needed):
            return match.group(0)
        return ""

    return re.sub(r"([^{}]+)\{([^{}]*)\}", _keep, css)


def base_css(*, compact: bool = False, markup: str = "") -> str:
    """推送基底 CSS；``compact`` 用于免费额度 / 分页前的容量收敛档。

    两档共用同一套语义 token、间距与字体层级。容量紧时只省略热力图、AH
    等可选组件的样式，不改变卡片结构，也不把彩色装饰塞回正文。
    """
    core = (
        '<style>/* Hallmark · de-AI floor · 五步设计系统：间距、配色、图标、字体、图表。\n'
        '   批评行：移除无数据装饰与彩色标签墙；涨跌色只表达方向。 */'
        ':root{--font:Arial,"PingFang SC","Microsoft YaHei",sans-serif;--page:#f3f4f1;'
        '--paper:#fff;--lift:#f6f7f4;--ink:#172019;--muted:#66706a;--rule:#dfe3dc;'
        '--accent:#b5e61d;--on-accent:#172019;--accent-ink:#4a6b16;--up:#28651f;'
        '--down:#a52e36;--warn:#93600a;--radius:12px;--bw:1px;--bs:solid}'
        '*{box-sizing:border-box}body,td,div,span,a{font-family:var(--font)}'
        'body,td{font-size:13px;line-height:1.6}a{color:var(--ink);text-decoration-color:var(--accent-ink)}'
        'a:focus-visible{outline:2px solid currentColor;outline-offset:3px}'
        '.bg{width:100%;margin:0;padding:12px;background:var(--page);color:var(--ink);word-break:break-word}'
        '.card,.card-m{margin:0 0 12px;padding:16px;background:var(--paper);color:var(--ink);'
        'border:var(--bw) var(--bs) var(--rule);border-radius:var(--radius)}'
        '.hdr{display:flex;justify-content:space-between;align-items:center;gap:8px;'
        'margin:0 0 12px;padding:0 0 12px;border-bottom:1px solid var(--rule)}'
        '.section-head{display:inline-flex;align-items:center;gap:8px;min-width:0}'
        '.ui-icon{width:16px;height:16px;flex:0 0 16px;color:var(--accent-ink);fill:none;'
        'stroke:currentColor;stroke-width:1.5;stroke-linecap:round;stroke-linejoin:round}'
        '.hdr .tag{font-size:15px;line-height:1.4;font-weight:750;letter-spacing:0}'
        '.tag,.tag-d,.tag-w,.spill{display:inline-block;border-radius:4px;font-size:10px;'
        'font-weight:600;line-height:1.5}.tag{padding:1px 0;color:var(--ink);font-size:11px;font-weight:700}'
        '.tag-d,.tag-w{padding:2px 6px;border:1px solid var(--rule);color:var(--muted)}'
        '.sub,.ev,.ftr,.td-n,.idx-n,.idx-c,.hmeta,.hdetail,.spill,.page-note,.bsub{color:var(--muted)}'
        '.sub,.ftr,.idx-n,.idx-c,.page-note,.page-author{font-size:11px}'
        '.sub,.ev,.ftr,.idx-n,.idx-c,.hread,.bsub{line-height:1.6}'
        '.txt{margin:0 0 12px;color:var(--ink);font-size:15px;line-height:1.65;font-weight:650}'
        '.metric-lg{font-size:20px;font-weight:800;color:var(--accent-ink);font-variant-numeric:tabular-nums}'
        '.ev{margin:8px 0 0;padding-left:12px;border-left:1px solid var(--rule);font-size:12px}'
        '.txt,.ev,.td-t,.td-p{word-break:break-word}'
        '.hl{color:var(--accent-ink);font-weight:700}.hl-d{color:var(--down);font-weight:700}'
        '.num,b,strong,.idx-p,.idx-c,.td-n,.ah-metric{font-variant-numeric:tabular-nums}'
        '.up,.tone-up{color:var(--up)}.dn,.tone-down{color:var(--down)}'
        '.tone-flat,.tone-missing{color:var(--muted)}.tone-mixed{color:var(--warn)}'
        '.tbl{width:100%;border-collapse:collapse;margin-top:8px}'
        '.tbl-sub{width:100%;border-collapse:collapse;margin-top:12px;border-top:1px solid var(--rule)}'
        '.td-n{width:24px;padding:8px 8px 8px 0;font-size:11px}'
        '.td-t,.td-p{padding:8px 0;color:var(--ink);font-size:13px;line-height:1.65;vertical-align:top}'
        '.td-hdr{padding:16px 0 8px}.td-bdr{border-bottom:1px solid var(--rule)}'
        '.ftr{margin-top:12px;padding-top:12px;border-top:1px solid var(--rule)}'
        '.tbl-idx{width:100%;border-collapse:separate;border-spacing:0;margin:12px 0 0;'
        'background:var(--paper);border:1px solid var(--rule);border-radius:8px;overflow:hidden}'
        '.idx-cell{text-align:center;width:25%;padding:12px 4px;vertical-align:middle}'
        '.idx-n{font-size:11px;line-height:1.4}.idx-p{font-size:20px;line-height:1.35;font-weight:750}'
        '.idx-c{font-size:11px;line-height:1.5}.bdr-l{border-left:1px solid var(--rule)}'
        '.mkt{margin-top:16px;padding-top:16px;border-top:1px solid var(--rule)}.mkt-h{margin:0 0 8px}'
        '.brow{display:flex;align-items:flex-start;gap:12px}'
        '.btitle{color:var(--ink);font-size:20px;line-height:1.35;font-weight:800}'
        '.bsub{font-size:12px;margin-top:4px}.page-note{margin:16px 0 0;text-align:center}'
        '.page-author{margin:8px 0 0;padding:12px 4px 0;border-top:1px solid var(--rule);'
        'color:var(--ink);text-align:center;font-weight:700}'
        '.meter{height:6px;background:var(--rule);border-radius:3px;margin:8px 0;overflow:hidden}'
        '.meter>i{display:block;height:100%;background:var(--accent-ink);border-radius:3px}'
        '.mt-1{margin-top:4px}.cell-pad{padding:8px 0}.verdict-sub{margin-left:8px}'
        '.chart-pre{margin:0;white-space:pre-wrap;font:11px/1.7 Consolas,"Courier New",monospace}'
    )
    risk = (
        '.risk-emphasis{font-weight:700}.risk-list{margin:4px 0 4px 16px;padding:0}'
        '.risk-evidence{margin-top:4px;padding-left:8px;border-left:2px solid var(--rule)}'
        '.risk-points{margin:8px 0;padding:8px 12px;border:1px dashed var(--rule);'
        'border-radius:8px;font-size:11px;line-height:1.6;color:var(--ink)}'
        '.risk-points-compact{margin:4px 0;padding:8px}'
        '.policy-step{font-size:10px;color:var(--muted);margin:8px 0 4px}'
        '.etf-note{border:1px dashed var(--rule);border-radius:8px;padding:8px 12px;'
        'margin:8px 0;background:var(--paper);font-size:11px;color:var(--ink);line-height:1.6}'
        '.hk-radar-row{padding:8px 0;border-top:1px dashed var(--rule);font-size:12px;line-height:1.6}'
        '.jin10-sum{display:grid;grid-template-columns:4.5em minmax(0,1fr);gap:8px;'
        'padding:8px 0;font-size:12px;line-height:1.55}'
        '.jin10-sum+.jin10-sum{border-top:1px dashed var(--rule)}'
    )
    heat = (
        '.heat-grid{width:100%;border-collapse:separate;border-spacing:8px;margin:0 -8px}'
        '.hcell{width:50%;vertical-align:top;padding:12px;border:1px solid var(--rule);'
        'border-top:3px solid var(--rule);border-radius:8px}'
        '.hcell.heat-up{border-top-color:var(--up)}.hcell.heat-down{border-top-color:var(--down)}'
        '.hhead{display:flex;justify-content:space-between;align-items:baseline;gap:8px}'
        '.hname{font-size:13px;font-weight:750}.hmeta{font-size:11px;margin-top:2px}'
        '.hdetail{font-size:11px;margin-top:4px;line-height:1.55}.hread{font-size:12px;color:var(--ink)}'
        '.srow{display:flex;flex-wrap:wrap;gap:4px;margin-top:8px}.spill{padding:2px 6px;border:1px solid var(--rule)}'
        '.spill.up{color:var(--up);border-color:var(--up)}.spill.down{color:var(--down);border-color:var(--down)}'
        '.hempty{width:50%}'
    )
    ah = (
        '.sina-ah-push-table{width:100%;table-layout:fixed;border-collapse:collapse;margin-top:8px;'
        'font-size:11px;line-height:1.5;color:var(--ink)}'
        '.sina-ah-push-table th,.sina-ah-push-table td{vertical-align:middle;'
        'border-bottom:1px solid var(--rule);padding:8px 4px;text-align:left}'
        '.sina-ah-push-table thead th{color:var(--muted);background:transparent;font-size:10px;'
        'font-weight:600;border-bottom:1px solid var(--ink)}'
        '.sina-ah-push-table tbody tr[data-side]{background:var(--paper)}'
        '.sina-ah-push-table tbody tr[data-ai]{background:var(--lift)}'
        '.ah-name{white-space:nowrap;text-align:left}.ah-code{display:block;color:var(--muted);'
        'font-size:9px;line-height:1.4;font-weight:400}'
        '.ah-metric{font-weight:700;white-space:normal;word-break:normal;overflow-wrap:normal}'
        '.ah-chart{font:10px/1.5 Consolas,monospace;white-space:nowrap;word-break:normal;overflow-wrap:normal}'
        '.ah-text{margin:8px 0 0;padding:12px;background:var(--lift);color:var(--ink);'
        'border:1px solid var(--rule);border-radius:8px;white-space:pre;overflow:auto}'
        '.ah-th{white-space:nowrap}.tsmom-row:nth-child(odd){background:var(--lift)}'
    )
    if compact:
        compact_core = core.replace(
            '.meter{height:6px;background:var(--rule);border-radius:3px;margin:8px 0;overflow:hidden}'
            '.meter>i{display:block;height:100%;background:var(--accent-ink);border-radius:3px}', '')
        # 容量档保留层级与语义色，省掉重复继承值和仅用于可选附录的选择器。
        for old, new in (
            ('.bg{width:100%;margin:0;padding:12px', '.bg{padding:12px'),
            ('a{color:var(--ink);text-decoration-color:var(--accent-ink)}', 'a{color:var(--ink)}'),
            ('.tag,.tag-d,.tag-w,.spill{display:inline-block;border-radius:4px;font-size:10px;'
             'font-weight:600;line-height:1.5}',
             '.tag,.tag-d,.tag-w,.spill{display:inline-block;border-radius:4px;font-size:10px;'
             'line-height:1.5}'),
            ('.risk-points{margin:8px 0;padding:8px 12px;border:1px dashed var(--rule);'
             'border-radius:8px;font-size:11px;line-height:1.6;color:var(--ink)}',
             '.risk-points{margin:8px 0;padding:8px 12px;border:1px dashed var(--rule);'
             'font-size:11px;line-height:1.6}'),
            ('.risk-points-compact{margin:4px 0;padding:8px}',
             '.risk-points-compact{padding:8px}'),
            ('.card,.card-m{margin:0 0 12px;padding:16px;background:var(--paper);color:var(--ink);',
             '.card,.card-m{margin:0 0 12px;padding:16px;background:var(--paper);'),
            ('.section-head{display:inline-flex;align-items:center;gap:8px;min-width:0}',
             '.section-head{display:inline-flex;align-items:center;gap:8px}'),
            ('.hdr .tag{font-size:15px;line-height:1.4;font-weight:750;letter-spacing:0}',
             '.hdr .tag{font-size:15px;line-height:1.4;font-weight:750}'),
            ('.txt{margin:0 0 12px;color:var(--ink);font-size:15px;',
             '.txt{margin:0 0 12px;font-size:15px;'),
            ('.metric-lg{font-size:20px;font-weight:800;color:var(--accent-ink);'
             'font-variant-numeric:tabular-nums}',
             '.metric-lg{font-size:20px;font-weight:800;color:var(--accent-ink)}'),
            ('.tbl-idx{width:100%;border-collapse:separate;border-spacing:0;margin:12px 0 0;'
             'background:var(--paper);border:1px solid var(--rule);',
             '.tbl-idx{width:100%;border-collapse:separate;border-spacing:0;margin:12px 0 0;'
             'border:1px solid var(--rule);'),
            ('.sub,.ev,.ftr,.td-n,.idx-n,.idx-c,.hmeta,.hdetail,.spill,.page-note,.bsub',
             '.sub,.ev,.ftr,.td-n,.idx-n,.idx-c,.page-note,.bsub'),
            ('.sub,.ev,.ftr,.idx-n,.idx-c,.hread,.bsub{line-height:1.6}',
             '.sub,.ev,.ftr,.idx-n,.idx-c,.bsub{line-height:1.6}'),
            ('.page-author{margin:8px 0 0;padding:12px 4px 0;border-top:1px solid var(--rule);'
             'color:var(--ink);text-align:center;font-weight:700}',
             '.page-author{margin:12px 0 0;text-align:center;font-weight:700}'),
        ):
            compact_core = compact_core.replace(old, new)
        compact_risk = (
            '.risk-emphasis{font-weight:700}.risk-list{margin:4px 0 4px 16px;padding:0}'
            '.risk-evidence{margin-top:4px;padding-left:8px;border-left:2px solid var(--rule)}'
            '.risk-points{margin:8px 0;padding:8px 12px;border:1px dashed var(--rule);'
            'border-radius:8px;font-size:11px;line-height:1.6;color:var(--ink)}'
            '.risk-points-compact{margin:4px 0;padding:8px}'
            '.policy-step{font-size:10px;color:var(--muted);margin:8px 0 4px}'
        )
        css = compact_core + compact_risk + heat + ah + '</style>'
        if not markup:
            return css
        # 非 lean 的免费额度档仍可能保留热力 / AH / 快讯；出现这些组件时
        # 使用完整组件规则，再按真实正文裁剪，避免把可选卡片渲染成裸表格。
        optional = ('heat-grid', 'sina-ah-push-table', 'etf-note', 'hk-radar-row',
                    'jin10-sum', 'meter')
        if any(token in markup for token in optional):
            css = core + risk + heat + ah + '</style>'
        return _compact_for(css, markup)
    return core + risk + heat + ah + '</style>'
