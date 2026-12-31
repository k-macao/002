#!/usr/bin/env python3
"""k-macao/007「研报 AI 风险点提示」原文模板。

用户明确要求：002 的「研报 ai 分析 / AI 风险点」直接抄 007 仓库原文，
不要再做摘要、风险句筛选、评论尾巴删除，或拿当日新闻改写替换。

主来源：``foreign_institution_weekly.py`` 的 ``risk_lines`` 段。
运行时优先从实时拉取的 007 源码提取原文；下方常量是同一提交的固定副本，
用于网络失败兜底，避免整节退回占位文案。
"""
from __future__ import annotations

import ast
import re

SOURCE_REPO = "k-macao/007"
SOURCE_FILE = "foreign_institution_weekly.py"
SOURCE_COMMIT = "0a95344ac45182b529825042485c3613d423a524"

# 逐字复制自上述 007 提交的 risk_lines；不要做“去 AI 味”式改写。
FALLBACK_TEMPLATE = {
    "heading": "## ⚠️ 研报 AI 风险点提示",
    "intro": (
        "先把防线划清楚。翻开这周外资大行的研报夹，唱多声里其实夹着几记颇为冷静的刹车声——"
        "凡是机构主动下调评级或改口观望的地方，往往正对着市场最脆弱的预期软肋："
    ),
    "no_hits": (
        "说起来，这周命中的外资研报表面上一团和气，没看到密集的下调评级。"
        "但恰恰是这种一致看好的时候，更得在心里打个问号：热门资产的溢价是不是已经透支得差不多了？"
        "一旦利率路径或盈利指引稍有闪失，原本拥挤的多头筹码随时可能反手兑现。"
    ),
    "empty": (
        "坦白讲，这周窗口里还没抓到足够多的外资研报样本。"
        "在信息偏薄的空档期，海外宏观数据与跨市场波动很容易放大盘面噪音，仓位上不妨多留一分余地。"
    ),
    "stats": (
        "从样本冷暖来看，这 {n} 篇外资报告里利空占 {neg} 篇、中性 {neu} 篇、利好 {pos} 篇。"
        "在多数情况下，大行的纸面评级只是参考坐标，真正在牌桌上决定方向的，"
        "还得看资金愿不愿意掏真金白银跟进。"
    ),
    # Markdown 的 ** 只是 007 的强调标记；002 用 HTML 渲染时保留同样的前缀结构。
    "hit": "- **[国外投行 · {institution}]** {title}{tag}",
}

# 与 007 foreign_institution_weekly._score_text / _mk_item 同口径。
POS_WORDS = ["上调", "增持", "买入", "利好", "超配", "看好", "上行", "增长", "乐观",
             "upgrade", "overweight", "buy", "bullish", "outperform"]
NEG_WORDS = ["下调", "减持", "卖出", "利空", "低配", "看空", "下行", "风险", "悲观",
             "downgrade", "underweight", "sell", "bearish", "underperform"]
CAUTION_RX = re.compile(
    r"下调|减持|卖出|中性|谨慎|风险|承压|回调|"
    r"underweight|sell|neutral|downgrade", re.I)
RATING_RX = re.compile(
    r"(增持|买入|中性|减持|卖出|上调|下调|overweight|underweight|buy|sell|"
    r"neutral|outperform)", re.I)


def score_text(text: str) -> tuple[float, str]:
    """复制 007 ``_score_text``：利好/中性/利空计数。"""
    t = str(text or "").lower()
    pos = sum(t.count(word.lower()) for word in POS_WORDS)
    neg = sum(t.count(word.lower()) for word in NEG_WORDS)
    total = pos + neg
    score = 0.0 if total == 0 else max(-1.0, min(1.0, (pos - neg) / total))
    label = "利好" if score > 0.15 else ("利空" if score < -0.15 else "中性")
    return round(score, 2), label


def rating_of(text: str) -> str:
    match = RATING_RX.search(str(text or ""))
    return match.group(1) if match else ""


def is_risk_hit(title: str, rating: str = "", summary: str = "") -> bool:
    """复制 007 risk_hits 的入选条件。"""
    score, label = score_text(f"{title} {summary}")
    hay = f"{title} {rating} {summary}"
    return label == "利空" or score < 0 or bool(CAUTION_RX.search(hay))


def _joined_template(src: str, node: ast.AST) -> str:
    """把 007 的 f-string 还原成可填充的原文模板。"""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if not isinstance(node, ast.JoinedStr):
        return ""
    mapping = {
        "a.get('n', 0)": "{n}",
        "a.get('neg', 0)": "{neg}",
        "a.get('neu', 0)": "{neu}",
        "a.get('pos', 0)": "{pos}",
        "it.institution": "{institution}",
        "it.title": "{title}",
        "tag": "{tag}",
    }
    parts: list[str] = []
    for value in node.values:
        if isinstance(value, ast.Constant) and isinstance(value.value, str):
            parts.append(value.value)
        elif isinstance(value, ast.FormattedValue):
            expr = (ast.get_source_segment(src, value.value) or "").strip()
            if expr not in mapping:
                return ""
            parts.append(mapping[expr])
    return "".join(parts)


def extract_template(src_text: str) -> dict | None:
    """从 007 ``foreign_institution_weekly.py`` 抽取完整 risk_lines 原文。

    与旧实现不同，这里不按风险词、句号或“评论尾巴”过滤：007 原文的分支引子、
    空样本提示和结尾评论都属于「AI 风险点提示」的一部分，应整段保留。
    """
    try:
        tree = ast.parse(src_text)
    except Exception:
        return None
    found: dict[str, str] = {}

    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and any(
                isinstance(t, ast.Name) and t.id == "risk_lines"
                for t in node.targets):
            if isinstance(node.value, (ast.List, ast.Tuple)):
                for elt in node.value.elts:
                    if isinstance(elt, ast.Constant) and isinstance(elt.value, str):
                        if "研报 AI 风险点提示" in elt.value:
                            found["heading"] = elt.value
        if not isinstance(node, ast.Expr) or not isinstance(node.value, ast.Call):
            continue
        call = node.value
        if not isinstance(call.func, ast.Attribute):
            continue
        owner = call.func.value
        if not isinstance(owner, ast.Name):
            continue
        arg = call.args[0] if call.args else None
        if owner.id == "risk_lines" and call.func.attr == "append":
            text = _joined_template(src_text, arg)
            if not text:
                continue
            if text.startswith("先把防线"):
                found["intro"] = text
            elif text.startswith("说起来"):
                found["no_hits"] = text
            elif text.startswith("坦白讲"):
                found["empty"] = text
            elif "从样本冷暖来看" in text and "在多数情况下" in text:
                found["stats"] = text
        elif owner.id == "risk_hits" and call.func.attr == "append":
            text = _joined_template(src_text, arg)
            if "国外投行" in text and "{institution}" in text and "{title}" in text:
                found["hit"] = text

    if not all(key in found for key in ("intro", "no_hits", "empty", "stats")):
        return None
    if "{n}" not in found["stats"]:
        return None
    # 007 的命中行是运行时按 pack 生成的，只有源码里能抄到格式；
    # 旧版/裁剪版源码可能没有，回退时仍须使用原文命中模板。
    found.setdefault("hit", FALLBACK_TEMPLATE["hit"])
    found.setdefault("heading", FALLBACK_TEMPLATE["heading"])
    return found


def fill_template(template: str, **values) -> str:
    """只替换已知的具名占位符，不对远端文本做 ``str.format`` 求值。"""
    out = str(template or "")
    for key, value in values.items():
        out = out.replace("{" + key + "}", str(value))
    return out


def render_blocks(template: dict | None, *, n: int, pos: int, neg: int,
                  neu: int, hits: list[str]) -> list[dict]:
    """按 007 原始分支顺序生成段落；每段文字都保持 007 原文。"""
    tpl = template or FALLBACK_TEMPLATE
    intro_key = "intro" if hits else ("no_hits" if n > 0 else "empty")
    stats = fill_template(tpl.get("stats") or FALLBACK_TEMPLATE["stats"],
                          n=n, pos=pos, neg=neg, neu=neu)
    return [
        {"kind": "paragraph", "text": tpl.get(intro_key) or FALLBACK_TEMPLATE[intro_key]},
        {"kind": "hits", "items": list(hits[:5])},
        {"kind": "paragraph", "text": stats},
    ]
