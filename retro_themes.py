#!/usr/bin/env python3
"""Retro Design System 主题引擎：每次推送随机套用一种复古视觉语言。

风格参考与授权：
    NovusGFX/retro-design-system（MIT）
    https://github.com/NovusGFX/retro-design-system
    https://novusgfx.github.io/retro-design-system/

仓库只内置主题名、语义色与本地系统字体栈，不运行时抓取上游，也不加载
第三方字体、图片或脚本。53 个主题对应上游的 53 个 style slug；配色按
推送场景重新映射为「页面底色 / 卡片纸色 / 正文墨色 / 强调色」，并派生
满足正文可读性的次级文字、边框、涨跌色。未改写任何事实内容。

环境变量：
    RETRO_THEME=random       默认：每次推送随机一套
    RETRO_THEME=off          关闭随机主题，沿用原现代金融 App 样式
    RETRO_THEME=02-windows-95 / 2   指定某一套（编号或 slug，调试/回归用）
"""
from __future__ import annotations

import html
import random
import re

ENGINE = "retro-design-system"
VERSION = "1.0"
SOURCE = {
    "project": "NovusGFX/retro-design-system",
    "url": "https://github.com/NovusGFX/retro-design-system",
    "showcase": "https://novusgfx.github.io/retro-design-system/",
    "license": "MIT",
    "license_file": "licenses/retro-design-system-MIT.txt",
    "adaptation": "内置 53 套语义色 / 字体 / 边框 / 背景纹理映射；推送内容只改装饰层。",
}

# 本地字体栈不依赖 Web Font；中文优先使用阅读端已有字体。
_FONT_STACKS = {
    "sys": 'Tahoma,"PingFang SC","Microsoft YaHei","Noto Sans SC",sans-serif',
    "mac": '"Geneva","Helvetica Neue","PingFang SC","Microsoft YaHei",sans-serif',
    "modern": '"Helvetica Neue",Arial,"PingFang SC","Microsoft YaHei","Noto Sans SC",sans-serif',
    "serif": 'Georgia,"Times New Roman","Songti SC","Noto Serif SC",serif',
    "times": '"Times New Roman",Times,"Songti SC","Noto Serif SC",serif',
    "mono": '"Courier New",Consolas,"PingFang SC","Microsoft YaHei",monospace',
    "terminal": '"VT323","Courier New",Consolas,"PingFang SC",monospace',
    "pixel": '"Courier New",Consolas,"PingFang SC","Microsoft YaHei",monospace',
}
_BASE_FONT = 'Arial,"PingFang SC","Microsoft YaHei","Noto Sans SC",sans-serif'

# slug | 名称 | 卡片纸色 | 正文墨色 | 强调色 | 页面底色 | 造型 | 字体
# 名称与编号沿用上游 manifest.json；颜色为推送阅读场景的语义映射。
_RAW_THEMES = """
01-mac-system-7|Mac System 7|#ffffff|#000000|#000000|#a8a8a8|bevel|mac
02-windows-95|Windows 95|#c0c0c0|#000000|#000080|#008080|bevel|sys
03-windows-xp-luna|Windows XP Luna|#ece9d8|#10245c|#2a5fd7|#5a7edb|glossy|sys
04-aqua-osx|Mac OS X Aqua|#f4f8ff|#10233f|#2057c2|#b8c9e0|soft|mac
05-amiga-workbench|Amiga Workbench|#ffffff|#000000|#0055aa|#0055aa|bevel|sys
06-nextstep|NeXTSTEP|#d0d0d4|#111111|#3c3c40|#555561|bevel|sys
07-beos|BeOS|#e8e8e8|#111111|#ffcc00|#2a5556|bevel|sys
08-teletext|Teletext|#000000|#ffffff|#00ffff|#000000|terminal|terminal
09-crt-phosphor|CRT Phosphor Terminal|#001a00|#33ff33|#ffb400|#001a00|terminal|terminal
10-dos-cga|DOS CGA|#0000aa|#ffffff|#55ffff|#000000|terminal|terminal
11-8bit-arcade|8-Bit Arcade|#0b0b1e|#ffffff|#ff2d95|#0b0b1e|pixel|pixel
12-frutiger-aero|Frutiger Aero|#f2fbff|#0b2a3c|#0ea5ff|#7fcfff|soft|modern
13-winamp-skin|Winamp Skin|#1a1a1a|#00ff33|#00ff33|#3c3c3c|terminal|terminal
14-geocities-web10|GeoCities Web 1.0|#ffffff|#000000|#0000ee|#000000|sharp|times
15-cassette-futurism|Cassette Futurism|#1a1510|#ffd470|#ffb000|#0a0704|terminal|terminal
16-vaporwave|Vaporwave|#1a0b2e|#f8f8ff|#ff71ce|#0d051a|soft|serif
17-memphis|Memphis|#ffffff|#000000|#ff4fa3|#12c3ce|brutal|modern
18-ps1-tech|PS1 Tech|#0a0a10|#e8e8f0|#00ffff|#0a0a10|terminal|mono
19-os2-warp|OS/2 Warp|#c0c0c0|#000000|#00007f|#2d7a7a|bevel|sys
20-macos9-platinum|Mac OS 9 Platinum|#f5f5f5|#111111|#3a62ab|#808080|bevel|mac
21-web20-glossy|Web 2.0 Glossy|#ffffff|#18334d|#2a7ac9|#e8f0f7|glossy|modern
22-gameboy-dmg|Game Boy DMG|#9bbc0f|#0f380f|#0f380f|#b8b0a4|pixel|pixel
23-braun-rams|Braun / Dieter Rams|#f4f3f0|#1a1a1a|#f2642a|#e4e3e0|flat|modern
24-tron-vector|Tron Vector|#000008|#a0f4ff|#00e4ff|#000008|terminal|mono
25-vhs-tracking|VHS Tracking|#141014|#f4f4f4|#ff1a1a|#0a0a0a|terminal|terminal
26-risograph|Risograph|#f3efe4|#1a1a1a|#ff4fa5|#e6dfcb|sharp|modern
27-ibm-3270|IBM 3270 Mainframe|#000000|#00d4d4|#00d400|#000000|terminal|terminal
28-nethack-ascii|NetHack ASCII|#000000|#c8c8c8|#ffff00|#000000|terminal|mono
29-templeos|TempleOS|#0000aa|#ffffff|#ffff00|#0000aa|terminal|terminal
30-bbs-ansi|BBS ANSI Art|#000000|#aaaaaa|#55ff55|#000000|terminal|mono
31-midnight-commander|Midnight Commander|#0000aa|#ffffff|#ffff55|#0000aa|terminal|mono
32-matrix-rain|Matrix Rain|#000000|#62ff9d|#00a830|#000000|terminal|terminal
33-btop-meters|btop Meters|#1a1c30|#e8ecff|#00e4ff|#131424|soft|mono
34-c64-basic|Commodore 64 BASIC|#443ec4|#c8c0ff|#a8a0ff|#9692d9|terminal|terminal
35-flat-2013|Flat Design 2013|#ffffff|#34495e|#1abc9c|#ecf0f1|soft|modern
36-glassmorphism|Glassmorphism|#24243e|#ffffff|#ff6ec4|#0f0c29|soft|modern
37-neumorphism|Neumorphism|#e0e5ec|#4a5568|#6c8cff|#e0e5ec|soft|modern
38-blueprint-cad|Blueprint / CAD|#0d3a6b|#eaf2fb|#ffe066|#082852|terminal|mono
39-claymorphism|Claymorphism|#f0e9ff|#3a2e5c|#c9a8ff|#e0d4ff|soft|modern
40-brutalist-web|Brutalist Web|#ffffff|#000000|#0000ee|#ffffff|brutal|times
41-swiss-intl|Swiss Style|#f4f3ee|#0a0a0a|#e63946|#f4f3ee|flat|modern
42-bauhaus|Bauhaus|#f0ebe0|#0a0a0a|#d32027|#f0ebe0|sharp|modern
43-pop-art-lichtenstein|Pop Art|#fffef8|#0a0a0a|#ed1c24|#ffde00|brutal|modern
44-op-art|Op Art|#f5f5f5|#0a0a0a|#ec1e23|#0a0a0a|sharp|modern
45-hypnagogic|Hypnagogic|#e8d8b0|#2a2418|#3d5a80|#dcc89a|flat|serif
46-monochrome-zen|Monochrome Zen|#fafaf7|#0a0a0a|#0a0a0a|#fafaf7|zen|serif
47-default-browser|Default Browser|#ffffff|#000000|#0000ee|#ffffff|sharp|times
48-wireframe-sketch|Wireframe Sketch|#fbfaf4|#2a2a2a|#2a2a2a|#fbfaf4|sketch|serif
49-glitch-databend|Glitch Databend|#0a0a0a|#f0f0f0|#00f4ff|#0a0a0a|terminal|mono
50-y2k-chrome|Y2K Chrome|#f4f8ff|#202030|#ff6ab8|#d7f0ff|soft|modern
51-duotone-poster|Duotone Poster|#f4ead3|#1a1a3a|#ff3a38|#f4ead3|flat|modern
52-grid-paper|Grid Paper|#fafaf0|#1a2847|#c83030|#fafaf0|sketch|serif
53-maximalist-banners|Maximalist 90s Banner|#000000|#ffffff|#ffff00|#ff00ff|brutal|pixel
""".strip()

_SCANLINE_SLUGS = {
    "08-teletext", "09-crt-phosphor", "10-dos-cga", "11-8bit-arcade",
    "13-winamp-skin", "15-cassette-futurism", "24-tron-vector",
    "25-vhs-tracking", "27-ibm-3270", "28-nethack-ascii", "29-templeos",
    "30-bbs-ansi", "31-midnight-commander", "32-matrix-rain",
    "34-c64-basic", "38-blueprint-cad", "49-glitch-databend",
}
_GRID_SLUGS = {"24-tron-vector", "38-blueprint-cad", "44-op-art", "52-grid-paper"}
_DOT_SLUGS = {"01-mac-system-7", "05-amiga-workbench", "20-macos9-platinum", "50-y2k-chrome"}


def _hex_rgb(value: str) -> tuple[int, int, int]:
    value = value.strip().lstrip("#")
    if len(value) == 3:
        value = "".join(ch * 2 for ch in value)
    if not re.fullmatch(r"[0-9a-fA-F]{6}", value):
        raise ValueError(f"非法颜色：{value!r}")
    return tuple(int(value[i:i + 2], 16) for i in (0, 2, 4))


def _hex(rgb: tuple[int, int, int]) -> str:
    return "#" + "".join(f"{max(0, min(255, round(v))):02x}" for v in rgb)


def _mix(a: str, b: str, amount: float) -> str:
    """``amount`` 份 b 混入 a；amount=0 为 a，1 为 b。"""
    amount = max(0.0, min(1.0, float(amount)))
    ar, ag, ab = _hex_rgb(a)
    br, bg, bb = _hex_rgb(b)
    return _hex((ar + (br - ar) * amount, ag + (bg - ag) * amount,
                 ab + (bb - ab) * amount))


def _luminance(value: str) -> float:
    def channel(v: int) -> float:
        c = v / 255.0
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = _hex_rgb(value)
    return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b)


def _contrast(a: str, b: str) -> float:
    hi, lo = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def _on_color(background: str) -> str:
    """强调色上的文字：选黑/白中对比度更高者。"""
    return "#000000" if _contrast(background, "#000000") >= _contrast(background, "#ffffff") else "#ffffff"


def _lift_for(paper: str, ink: str, dark: bool) -> str:
    """卡片内的次级底色；逐级收敛，避免深底主题上与正文墨色糊在一起。"""
    amounts = ((0.09, 0.07, 0.05, 0.03, 0.02, 0.01, 0.005)
               if dark else (0.055, 0.04, 0.03, 0.02, 0.01))
    for amount in amounts:
        candidate = _mix(paper, ink, amount)
        if _contrast(ink, candidate) >= 4.5:
            return candidate
    return paper


def _muted_for(paper: str, ink: str, lift: str | None = None) -> str:
    """次级文字同时在纸面和次级底色上至少 4.5:1。"""
    backgrounds = (paper, lift) if lift else (paper,)
    for amount in (0.68, 0.72, 0.78, 0.84, 0.9, 0.94, 1.0):
        candidate = _mix(paper, ink, amount)
        if all(_contrast(candidate, bg) >= 4.5 for bg in backgrounds):
            return candidate
    return _mix(paper, ink, 1.0)


def _semantic_color(paper: str, lift: str, base: str) -> str:
    """涨跌色保留色相倾向，同时与纸面/次级底色保持 4.5:1。"""
    target = _on_color(paper)
    for step in range(21):
        candidate = _mix(base, target, step / 20)
        if (_contrast(candidate, paper) >= 4.5
                and _contrast(candidate, lift) >= 4.5):
            return candidate
    return target


def _rgba(value: str, alpha: float) -> str:
    r, g, b = _hex_rgb(value)
    return f"rgba({r},{g},{b},{alpha:.3f})"


def _theme_from_line(line: str) -> dict:
    slug, name, paper, ink, accent, page, shape, font = line.split("|")
    if shape not in _SHAPES:
        raise ValueError(f"未知造型：{shape}")
    if font not in _FONT_STACKS:
        raise ValueError(f"未知字体：{font}")
    dark = _luminance(paper) < 0.35
    lift = _lift_for(paper, ink, dark)
    muted = _muted_for(paper, ink, lift)
    rule = _mix(paper, ink, 0.24 if not dark else 0.38)
    shadow = _rgba(ink, 0.20 if not dark else 0.45)
    up_base = "#79e29a" if dark else "#176b3a"
    down_base = "#ff9b94" if dark else "#a12622"
    return {
        "id": int(slug[:2]),
        "slug": slug,
        "name": name,
        "paper": paper,
        "ink": ink,
        "accent": accent,
        "page": page,
        "shape": shape,
        "font_key": font,
        "font": _FONT_STACKS[font],
        "muted": muted,
        "lift": lift,
        "rule": rule,
        "shadow_color": shadow,
        "on_accent": _on_color(accent),
        "up": _semantic_color(paper, lift, up_base),
        "down": _semantic_color(paper, lift, down_base),
        "dark": dark,
        "path": f"styles/{slug}/index.html",
        "url": f"https://github.com/NovusGFX/retro-design-system/tree/main/styles/{slug}",
        "source": SOURCE["project"],
    }


# 造型只使用邮件/阅读端友好的静态 CSS，不引入动画、外部字体或脚本。
_SHAPES = {
    "flat": {
        "radius": "2px", "border": "1px", "border_style": "solid",
        "shadow": "none", "header": "", "tag": "",
    },
    "soft": {
        "radius": "12px", "border": "1px", "border_style": "solid",
        "shadow": "0 7px 20px {shadow}", "header": "",
        "tag": "border-radius:4px;",
    },
    "glossy": {
        "radius": "10px", "border": "1px", "border_style": "solid",
        "shadow": "0 4px 12px {shadow}",
        "header": "background:var(--rz-accent);color:var(--rz-on-accent);padding:6px 8px;border-radius:7px 7px 0 0;",
        "tag": "border:1px solid var(--rz-on-accent);",
    },
    "bevel": {
        "radius": "0px", "border": "2px", "border_style": "solid",
        "shadow": "inset 1px 1px 0 {bevel_light},inset -1px -1px 0 {bevel_dark}",
        "header": "background:var(--rz-accent);color:var(--rz-on-accent);padding:6px 8px;",
        "tag": "border-radius:0;border:1px solid var(--rz-rule);",
    },
    "terminal": {
        "radius": "0px", "border": "1px", "border_style": "solid",
        "shadow": "none", "header": "border-bottom:1px dashed var(--rz-rule);",
        "tag": "border-radius:0;background:transparent;color:var(--rz-accent);border:1px solid var(--rz-accent);",
    },
    "pixel": {
        "radius": "0px", "border": "3px", "border_style": "solid",
        "shadow": "4px 4px 0 {shadow}", "header": "border-bottom:3px solid var(--rz-rule);",
        "tag": "border-radius:0;border:2px solid var(--rz-on-accent);",
    },
    "sharp": {
        "radius": "0px", "border": "2px", "border_style": "solid",
        "shadow": "3px 3px 0 {shadow}", "header": "border-bottom:2px solid var(--rz-rule);",
        "tag": "border-radius:0;",
    },
    "brutal": {
        "radius": "0px", "border": "3px", "border_style": "solid",
        "shadow": "5px 5px 0 {shadow}",
        "header": "border-bottom:3px solid var(--rz-rule);",
        "tag": "border-radius:0;border:2px solid var(--rz-ink);",
    },
    "zen": {
        "radius": "0px", "border": "0px", "border_style": "solid",
        "shadow": "none", "header": "border-bottom:1px solid var(--rz-rule);",
        "tag": "background:transparent;color:var(--rz-ink);border-bottom:1px solid var(--rz-ink);border-radius:0;padding-left:0;padding-right:0;",
        "card": "background:transparent;border-width:0 0 1px;padding-left:0;padding-right:0;",
    },
    "sketch": {
        "radius": "2px", "border": "1px", "border_style": "dashed",
        "shadow": "none", "header": "border-bottom:2px dashed var(--rz-rule);",
        "tag": "border-radius:0;border:1px dashed var(--rz-ink);",
    },
}


def _build_catalog() -> list[dict]:
    themes = [_theme_from_line(line) for line in _RAW_THEMES.splitlines() if line.strip()]
    if len(themes) != 53:
        raise RuntimeError(f"Retro Design System 主题数应为 53，实际 {len(themes)}")
    if len({t["slug"] for t in themes}) != len(themes):
        raise RuntimeError("Retro Design System slug 重复")
    return themes


THEMES = _build_catalog()
THEME_BY_SLUG = {theme["slug"]: theme for theme in THEMES}
THEME_BY_ID = {theme["id"]: theme for theme in THEMES}


def list_themes() -> list[dict]:
    """返回可公开的主题目录（不含内部派生字段也保留，便于调试/文档）。"""
    return [dict(theme) for theme in THEMES]


def get_theme(value) -> dict | None:
    """按 slug / 编号 / 主题字典解析；``None/off/0`` 表示不套主题。"""
    if value is None or value is False:
        return None
    if isinstance(value, dict):
        slug = str(value.get("slug") or "")
        return THEME_BY_SLUG.get(slug)
    raw = str(value).strip()
    if not raw or raw.lower() in {"off", "none", "false", "no", "0"}:
        return None
    if raw.lower() == "random":
        return random_theme()
    if raw.isdigit():
        return THEME_BY_ID.get(int(raw))
    if raw in THEME_BY_SLUG:
        return THEME_BY_SLUG[raw]
    lowered = raw.lower()
    for theme in THEMES:
        if theme["slug"].lower() == lowered or theme["name"].lower() == lowered:
            return theme
    return None


def random_theme(rng=None) -> dict:
    """均匀随机选一套；可注入 ``random.Random(seed)`` 供回归测试。"""
    chooser = rng if rng is not None else random.SystemRandom()
    return chooser.choice(THEMES)


def theme_for_push(env=None, rng=None) -> dict | None:
    """读取 ``RETRO_THEME``：默认随机、off 关闭、非法值安全回退随机。"""
    import os
    env = env if env is not None else os.environ
    raw = str(env.get("RETRO_THEME", "random") or "random").strip()
    if raw.lower() in {"off", "none", "false", "no", "0"}:
        return None
    if raw.lower() in {"", "random"}:
        return random_theme(rng)
    theme = get_theme(raw)
    return theme if theme is not None else random_theme(rng)


def public_theme(theme: dict | None) -> dict | None:
    """API/日志可返回的轻量主题信息。"""
    if not theme:
        return None
    return {"id": theme["id"], "slug": theme["slug"], "name": theme["name"],
            "source": SOURCE["project"]}


def _motif_css(theme: dict) -> str:
    slug = theme["slug"]
    if slug in _GRID_SLUGS:
        line = _rgba(theme["accent"], 0.10 if not theme["dark"] else 0.13)
        return (f"background-image:linear-gradient({line} 1px,transparent 1px),"
                f"linear-gradient(90deg,{line} 1px,transparent 1px);"
                "background-size:18px 18px;")
    if slug in _SCANLINE_SLUGS:
        line = _rgba(theme["ink"], 0.055 if theme["dark"] else 0.04)
        return (f"background-image:repeating-linear-gradient(0deg,transparent 0,"
                f"transparent 3px,{line} 3px,{line} 4px);")
    if slug in _DOT_SLUGS:
        dot = _rgba(theme["ink"], 0.10)
        return (f"background-image:radial-gradient({dot} 1px,transparent 1px);"
                "background-size:8px 8px;")
    return ""


def render_css(theme: dict | str | None, *, style_tag: bool = True) -> str:
    """生成一个主题的兼容 CSS；``None`` 返回空串。

    CSS 自定义属性都带原版字面色 fallback：阅读端不支持变量时，仍可回退到
    原有现代金融 App 样式，不把正文变成无样式文本。
    """
    theme = get_theme(theme) if not isinstance(theme, dict) else theme
    if not theme:
        return ""
    shape = _SHAPES[theme["shape"]]
    shadow = shape["shadow"].format(
        shadow=theme["shadow_color"],
        bevel_light=_rgba("#ffffff", 0.72),
        bevel_dark=_rgba("#000000", 0.42),
    )
    card_extra = shape.get("card", "")
    header_css = shape.get("header", "")
    tag_css = shape.get("tag", "")
    motif = _motif_css(theme)
    slug = html.escape(theme["slug"], quote=True)
    name = html.escape(theme["name"], quote=True)
    css = (
        f"/* Retro Design System · {name} · {slug} · MIT */"
        ":root{"
        f"--rz-paper:{theme['paper']};--rz-ink:{theme['ink']};"
        f"--rz-muted:{theme['muted']};--rz-lift:{theme['lift']};"
        f"--rz-rule:{theme['rule']};--rz-accent:{theme['accent']};"
        f"--rz-on-accent:{theme['on_accent']};--rz-page:{theme['page']};"
        f"--rz-up:{theme['up']};--rz-down:{theme['down']};"
        f"--rz-font:{theme['font']};--rz-radius:{shape['radius']};"
        f"--rz-border-w:{shape['border']};--rz-border-style:{shape['border_style']};"
        f"--rz-shadow:{shadow};"
        "}"
        # 每条 var() 都带本主题字面色 fallback：支持自定义属性的阅读端套新肤，
        # 不支持的阅读端则回退基底现代金融样式，不出现无颜色/无字体的裸文本。
        f"body,td,div,span,a{{font-family:var(--rz-font,{_BASE_FONT});}}"
        f".bg{{background-color:var(--rz-page,{theme['page']});color:var(--rz-ink,{theme['ink']});{motif}}}"
        f".card,.card-m{{background:var(--rz-paper,{theme['paper']});color:var(--rz-ink,{theme['ink']});"
        f"border:var(--rz-border-w,{shape['border']}) var(--rz-border-style,{shape['border_style']}) var(--rz-rule,{theme['rule']});"
        f"border-radius:var(--rz-radius,{shape['radius']});box-shadow:var(--rz-shadow,{shadow});{card_extra}}}"
        f".hdr{{{header_css}}}"
        + (".hdr .tag{background:var(--rz-paper);color:var(--rz-ink);border-color:var(--rz-rule);}"
           if theme["shape"] in {"bevel", "glossy"} else "")
        + f".tag{{background:var(--rz-accent,{theme['accent']});color:var(--rz-on-accent,{theme['on_accent']});{tag_css}}}"
        ".tag-d,.hl-d{background:var(--rz-lift);color:var(--rz-muted);}"
        ".tag-w{background:var(--rz-paper);color:var(--rz-ink);border-color:var(--rz-rule);}"
        ".tag.num,.hl.num{color:var(--rz-ink)!important;background:transparent!important;}"
        ".tag-d.num,.hl-d.num{color:var(--rz-muted)!important;background:transparent!important;}"
        ".sub,.td-n,.ev,.ftr,.idx-n{color:var(--rz-muted);}"
        ".txt,.td-t,.td-p,.idx-p,.idx-c,.hl{color:var(--rz-ink);}"
        ".lnk{color:var(--rz-ink);text-decoration-color:var(--rz-accent);}"
        ".up{color:var(--rz-up);}.dn{color:var(--rz-down);}"
        ".tbl-sub,.tbl{border-color:var(--rz-rule);}"
        ".tbl-idx{background:var(--rz-paper);border-color:var(--rz-rule);border-radius:var(--rz-radius);}"
        ".seg i{background:var(--rz-rule);border-radius:var(--rz-radius);}"
        ".seg i.on,.mtx i.on{background:var(--rz-accent);}"
        ".mtx i{background:var(--rz-rule);border-radius:var(--rz-radius);}"
        "a{color:var(--rz-ink);text-decoration-color:var(--rz-accent);}"
        ".sina-ah-push-table th,.sina-ah-push-table td{border-color:var(--rz-rule);}"
        ".sina-ah-push-table thead th{color:var(--rz-on-accent)!important;}"
        ".sina-ah-push-table thead tr{background:var(--rz-accent)!important;}"
        ".sina-ah-push-table small{color:inherit;}"
        ".bg pre{background:var(--rz-ink)!important;color:var(--rz-paper)!important;}"
        # 模块内仍有少量字面色内联样式；按原值做语义映射，避免为了主题
        # 改动各业务渲染器。其它动态颜色（涨跌、热力、评级）保持原语义。
        ".bg [style*='color:#111111'],.bg [style*='color:#111']{color:var(--rz-ink)!important;}"
        ".bg [style*='color:#6b6b6b'],.bg [style*='color:#9a9a9a']{color:var(--rz-muted)!important;}"
        ".bg [style*='color:#172019']{color:var(--rz-ink)!important;}"
        ".bg [style*='color:#52614f'],.bg [style*='color:#718078']{color:var(--rz-muted)!important;}"
        ".bg [style*='background:#ffffff'],.bg [style*='background:#fff']{background-color:var(--rz-paper)!important;}"
        ".bg [style*='background:#f4f4f4'],.bg [style*='background:#e8e8e8']{background-color:var(--rz-lift)!important;}"
        ".bg [style*='background:#ececec']{background-color:var(--rz-rule)!important;}"
        ".bg div[style*='background:#172019'],.bg pre[style*='background:#172019']{background:var(--rz-ink)!important;}"
        ".bg [style*='#e6e6e6'],.bg [style*='#d8e3cc']{border-color:var(--rz-rule)!important;}"
    )
    if not style_tag:
        return css
    return f'<style id="retro-theme" data-retro-theme="{slug}" data-retro-theme-name="{name}">{css}</style>'


def theme_css(theme: dict | str | None) -> str:
    """``render_css`` 的兼容别名，返回完整 ``<style>`` 标签。"""
    return render_css(theme)


def apply_to_html(html_text: str, theme: dict | str | None) -> str:
    """把主题样式插入推送 HTML 的 ``<div class="bg">`` 之前。"""
    if not theme:
        return html_text
    theme_tag = render_css(theme)
    marker = '<div class="bg">'
    if marker in html_text:
        return html_text.replace(marker, theme_tag + marker, 1)
    return html_text + theme_tag