#!/usr/bin/env python3
"""A+H 一周量价 AI 解读：确定性规则始终可用，DeepSeek 只增强文字（可选）。

不生成行情、目标价或买卖指令。模型只收到已计算的周涨跌幅/日均量变，输出
不能含数字；数值与排名始终由本地代码计算。无模型 Key 时明确标为规则分析。
"""
from __future__ import annotations

import json
import math
import os
import re
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import ah_beginner

MODEL = "deepseek-chat"
API_PATH = "/v1/chat/completions"
TIMEOUT = 25.0
POST_JSON = None  # 测试注入；生产使用 _post_json


def _env(name: str) -> str:
    return os.environ.get(name, "").strip()


def _number(value):
    if isinstance(value, bool) or value is None:
        return None
    try:
        value = float(value)
        return value if math.isfinite(value) else None
    except (ValueError, TypeError):
        return None


def _enabled() -> bool:
    return _env("SINA_AH_AI").lower() not in ("0", "false", "off", "no")


def _model() -> str:
    return _env("SINA_AH_AI_MODEL") or MODEL


def _url() -> str:
    base = _env("DEEPSEEK_API_BASE_URL") or _env("DEEPSEEK_SEARCH_BASE_URL") \
        or "https://api.deepseek.com"
    return base.rstrip("/") + API_PATH


def _post_json(url: str, headers: dict, payload: dict, timeout: float):
    request = Request(url, data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                      headers=headers, method="POST")
    try:
        with urlopen(request, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8", "replace"))
    except HTTPError as error:
        raise RuntimeError(f"DeepSeek HTTP {error.code}") from error


def side_signal(metric) -> str:
    """单侧量价四象限；缺量不假设为缩量，价格持平不猜方向。"""
    if not isinstance(metric, dict):
        return "周数据不足"
    price = _number(metric.get("pct"))
    volume = _number(metric.get("vol_pct"))
    if price is None:
        return "周数据不足"
    if volume is None:
        return "涨跌有数据，量能暂缺" if price else "价格持平，量能暂缺"
    if price > 0:
        if volume > 0:
            return "量价齐升"
        if volume < 0:
            return "缩量上涨"
        return "上涨，量能持平"
    if price < 0:
        if volume > 0:
            return "放量下跌"
        if volume < 0:
            return "缩量下跌"
        return "下跌，量能持平"
    if volume > 0:
        return "价格持平，放量"
    if volume < 0:
        return "价格持平，缩量"
    return "价量持平"


def _direction(value):
    if value is None:
        return None
    return 1 if value > 0 else (-1 if value < 0 else 0)


def _week(pair, side):
    data = pair.get(side) if isinstance(pair, dict) else None
    return data.get("week") if isinstance(data, dict) else None


def _rule_pair_base(pair: dict) -> dict:
    """一对 A/H 的规则分析；不对缺数据补零，也不跨市场相加成交量。"""
    a, h = _week(pair, "a"), _week(pair, "h")
    a_price = _number(a.get("pct")) if isinstance(a, dict) else None
    h_price = _number(h.get("pct")) if isinstance(h, dict) else None
    a_vol = _number(a.get("vol_pct")) if isinstance(a, dict) else None
    h_vol = _number(h.get("vol_pct")) if isinstance(h, dict) else None
    sides = {"a": side_signal(a), "h": side_signal(h)}
    da, dh = _direction(a_price), _direction(h_price)
    va, vh = _direction(a_vol), _direction(h_vol)
    if da is None and dh is None:
        return {"signal": "数据不足", "direction": "unknown", "summary": "A/H 本周量价数据不足，暂不判断。",
                "risk": "等待双边日K；缺数不视作零。", "sides": sides, "score": None,
                "agreement": None, "source": "rules"}
    if da is None or dh is None:
        present = "A" if da is not None else "H"
        direction = "up" if (da if da is not None else dh) == 1 else (
            "down" if (da if da is not None else dh) == -1 else "flat")
        signal = f"仅{present}侧有数据"
        other = "H" if present == "A" else "A"
        summary = f"{present}侧{sides[present.lower()]}；{other}侧缺数，无法验证共振。"
        agreement = None
    elif da == dh == 1:
        direction, signal, agreement = "up", "A/H 同涨", True
        summary = "A/H 同涨；"
    elif da == dh == -1:
        direction, signal, agreement = "down", "A/H 同跌", True
        summary = "A/H 同跌；"
    elif da == dh == 0:
        direction, signal, agreement = "flat", "A/H 持平", True
        summary = "A/H 周涨跌持平；"
    else:
        direction, signal, agreement = "mixed", "A/H 方向分歧", False
        summary = "A/H 周涨跌方向分歧；"
    if da is not None and dh is not None:
        if va is not None and vh is not None:
            if va == vh == 1:
                summary += "双边放量。"
            elif va == vh == -1:
                summary += "双边缩量。"
            elif va == vh == 0:
                summary += "双边量能持平。"
            else:
                summary += "双边量能分歧。"
        elif va is None or vh is None:
            summary += "量能覆盖不全。"
    if a_price is not None and h_price is not None and direction == "mixed":
        risk = "两市场方向不一致，单边信号不能代表整对。"
    elif a_vol is None or h_vol is None:
        risk = "量能缺失时不能确认资金配合。"
    elif direction == "up":
        risk = "若后续缩量或回落，需重新评估。"
    elif direction == "down":
        risk = "若后续继续放量下跌，需留意承压延续。"
    else:
        risk = "仅描述周量价，不代表下一周方向。"
    # 只用于异动优先级，不是概率或买卖评分；同向双边加一点权重。
    p = [abs(x) for x in (a_price, h_price) if x is not None]
    v = [abs(x) for x in (a_vol, h_vol) if x is not None]
    score = round(sum(p) / len(p) + (sum(v) / len(v) * .10 if v else 0)
                  + (1.0 if agreement and da in (-1, 1) else 0), 2)
    return {"signal": signal, "direction": direction, "summary": summary, "risk": risk,
            "sides": sides, "score": score, "agreement": agreement, "source": "rules"}


def rule_pair(pair: dict) -> dict:
    """规则分析 + 入门白话；白话只解释周指标，不改变原有排序与信号。"""
    result = _rule_pair_base(pair)
    pair = pair if isinstance(pair, dict) else {}
    result["beginner"] = {
        "a": ah_beginner.side_view(pair.get("a") if isinstance(pair.get("a"), dict) else {}),
        "h": ah_beginner.side_view(pair.get("h") if isinstance(pair.get("h"), dict) else {}),
        "summary": ah_beginner.pair_line(pair),
    }
    return result


def _safe_text(value) -> str:
    if not isinstance(value, str):
        return ""
    value = re.sub(r"\s+", " ", value).strip()
    # 模型不许写数字/代码/日期/收益承诺；可接受纯中文文字解读。
    if not value or len(value) > 140 or re.search(r"\d|[％%<>]|买入|卖出|做多|做空|目标价|保证收益|必涨|必跌", value):
        return ""
    return value


def _llm(pairs: list[dict]) -> tuple[dict, str]:
    """一次批量文字解读。返回 {name: {summary,risk}}，以及状态。"""
    if not _enabled():
        return {}, "disabled"
    key = _env("DEEPSEEK_API_KEY")
    if not key:
        return {}, "not_configured"
    observations = []
    for pair in pairs:
        a, h = _week(pair, "a"), _week(pair, "h")
        if not any(isinstance(x, dict) and _number(x.get("pct")) is not None for x in (a, h)):
            continue
        def compact(metric):
            return {k: metric.get(k) for k in ("pct", "vol_pct", "period", "prev_period", "bars", "prev_bars")} if isinstance(metric, dict) else None
        observations.append({"name": pair.get("name"), "a": compact(a), "h": compact(h),
                             "rule": (pair.get("ai") or {}).get("signal")})
    if not observations:
        return {}, "no_data"
    prompt = ("你是量价观察助手。只根据输入的 A/H 一周涨跌幅及日均成交量变化，逐只写简短中文解读。"
              "必须返回 JSON：{\"items\":[{\"name\":\"原名称\",\"summary\":\"一句解读\","
              "\"risk\":\"一句风险\"}]}。只输出输入中的 name；不要数字、百分号、代码、日期、点位、目标价、"
              "买卖指令或收益承诺；缺数不能编，量能不能跨市场相加，不称之为资金流入。")
    payload = {"model": _model(), "temperature": .2, "max_tokens": 3500,
               "response_format": {"type": "json_object"},
               "messages": [{"role": "system", "content": prompt},
                            {"role": "user", "content": json.dumps(observations, ensure_ascii=False)}]}
    try:
        post = POST_JSON or _post_json
        result = post(_url(), {"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                      payload, TIMEOUT)
        text = result["choices"][0]["message"]["content"]
        if isinstance(text, str):
            text = text.strip()
            if text.startswith("```"):
                text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.I)
            result = json.loads(text)
        else:
            result = text
        rows = result.get("items") if isinstance(result, dict) else result
        names = {str(p.get("name")) for p in pairs}
        out = {}
        for row in rows if isinstance(rows, list) else []:
            if not isinstance(row, dict) or row.get("name") not in names:
                continue
            summary, risk = _safe_text(row.get("summary")), _safe_text(row.get("risk"))
            if summary and risk:
                out[row["name"]] = {"summary": summary, "risk": risk}
        return out, "ok" if out else "invalid_response"
    except (KeyError, IndexError, TypeError, ValueError, RuntimeError, OSError):
        return {}, "error"


def analyze_group(group: dict, llm: bool = True) -> dict:
    """原地增强 A+H 组；规则与排序可离线复算，LLM 失败不影响数据。"""
    pairs = group.get("pairs") if isinstance(group, dict) else None
    if not isinstance(pairs, list):
        return group
    for pair in pairs:
        if isinstance(pair, dict):
            pair["ai"] = rule_pair(pair)
    ranked = sorted((p for p in pairs if isinstance(p, dict) and
                     isinstance(p.get("ai"), dict) and p["ai"].get("score") is not None),
                    key=lambda p: -p["ai"]["score"])
    for rank, pair in enumerate(ranked, 1):
        pair["ai"]["rank"] = rank
    for pair in pairs:
        if isinstance(pair, dict) and isinstance(pair.get("ai"), dict):
            pair["ai"].setdefault("rank", None)
    generated, status = _llm(pairs) if llm else ({}, "disabled")
    for pair in pairs:
        if not isinstance(pair, dict) or pair.get("name") not in generated:
            continue
        pair["ai"]["llm"] = generated[pair["name"]]
    both_up = sum(p["ai"].get("direction") == "up" and p["ai"].get("agreement") is True
                  for p in ranked)
    both_down = sum(p["ai"].get("direction") == "down" and p["ai"].get("agreement") is True
                    for p in ranked)
    mixed = sum(p["ai"].get("direction") == "mixed" for p in ranked)
    top = [p["name"] for p in ranked[:5] if p.get("name")]
    summary = f"至少一侧有周涨跌数据 {len(ranked)} 对；A/H 同涨 {both_up} 对、同跌 {both_down} 对、方向分歧 {mixed} 对。"
    if top:
        summary += "量价异动优先观察：" + "、".join(top) + "。"
    # 时序动量（TSMOM）汇总：逐侧信号方向计数与平均仓位
    tsmom_sides = []
    for pair in pairs:
        if not isinstance(pair, dict):
            continue
        for side in ("a", "h"):
            data = pair.get(side)
            if isinstance(data, dict) and isinstance(data.get("tsmom"), dict):
                tsmom_sides.append(data["tsmom"])
    tsmom_summary = ""
    if tsmom_sides:
        import tsmom as _tsmom
        tsum = _tsmom.summarize(tsmom_sides)
        counts = tsum["counts"]
        tsmom_summary = (f"时序动量 {tsum['covered']}/{tsum['total']} 侧有信号："
                         f"持有 {counts.get('up', 0)}、空仓 {counts.get('down', 0)}、"
                         f"观望 {counts.get('flat', 0)}；"
                         + (f"平均仓位 {tsum['avg_position']}。" if tsum["avg_position"] is not None
                            else "仓位待波动率。"))
    group["ai"] = {"engine": "rules+deepseek" if generated else "rules",
                    "llm": {"status": status, "model": _model() if generated else "",
                            "count": len(generated)},
                    "summary": summary, "top": top, "ranked": len(ranked),
                    "same_up": both_up, "same_down": both_down, "mixed": mixed,
                    "beginner": ah_beginner.summarize(pairs),
                    "tsmom_summary": tsmom_summary,
                    "method": "周涨跌幅绝对值与日均量变绝对值排序；不构成投资建议"}
    return group
