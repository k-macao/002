#!/usr/bin/env python3
"""判断信号记分系统（signal_scorecard.py）。

借鉴 TradingAgents（多空辩论 → 风控 → 决策）与 ai-hedge-fund（信号 {sig, conf}
→ 回测记分）的闭环思路：每个判断型栏目（AI 看盘 / AI 政策分析 / AI 板块机会 /
大 V 分析 / AI 量化日报 / 指标实测）把当日结论登记为一条**带方向、置信度与到期日**
的信号；到期后用大盘指数涨跌结算「命中 / 未命中 / 平盘」，页面与推送从同一份账本
读取「记分卡」与「昨日复盘」。

口径（全部确定性、可复算）：
- 账本是纯本地 JSON（无外部 API）；文件不存在 = 空账，绝不阻塞推送。
- 结算规则：``方向 × 指数涨跌幅`` ≥ +0.05% 记命中，≤ -0.05% 记未命中，其间记平盘
  （平盘不进命中率分母）。``proxy=True`` 的信号（板块 / 大 V / 量化 / 指标等没有
  一一对应指数的判断）用宽基指数代理结算，条目里显式标注 ``proxy``，不冒充精确匹配。
- 到期口径：``as_of + horizon_days`` 当天（或之后）用该日指数涨跌结算；跨假期时
  以推送拿到的最近交易日涨跌为准（``resolve`` 的 ``as_of`` 传大盘复盘日）。
- 环境变量 ``SIGNAL_SCORECARD_PATH`` 可改账本路径（测试注入临时文件）。
"""
from __future__ import annotations

import json
import os
from datetime import date, datetime, timedelta
from pathlib import Path

__all__ = ["record", "resolve", "scorecard", "review_line", "default_path"]

# 平盘阈值（百分点）：|涨跌幅| < 0.05% 视为不动，不计命中也不计未命中。
FLAT_EPS = 0.05


def default_path() -> Path:
    """账本路径：环境变量优先，缺省落仓库根（已 gitignore）。"""
    env = (os.environ.get("SIGNAL_SCORECARD_PATH") or "").strip()
    if env:
        return Path(env)
    return Path(__file__).with_name("signal_scorecard_state.json")


def _load(path: Path | None = None) -> dict:
    target = Path(path) if path else default_path()
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("entries"), list):
            return data
    except Exception:
        pass
    return {"entries": []}


def _save(state: dict, path: Path | None = None) -> Path:
    target = Path(path) if path else default_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(target.suffix + ".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(target)
    return target


def record(entries: list, as_of: str | None = None, path: Path | None = None) -> int:
    """登记当日信号；同一 (as_of, section, key) 幂等去重，返回本次新增条数。"""
    if not entries:
        return 0
    day = str(as_of or date.today().isoformat())
    state = _load(path)
    seen = {(e.get("as_of"), e.get("section"), e.get("key")) for e in state["entries"]}
    added = 0
    for raw in entries:
        if not isinstance(raw, dict):
            continue
        direction = raw.get("direction")
        if direction not in (1, -1):
            continue          # 中性判断不登记：没有方向就没有可结算的对错
        entry = {
            "as_of": day,
            "section": str(raw.get("section") or ""),
            "key": str(raw.get("key") or ""),
            "label": str(raw.get("label") or ""),
            "direction": int(direction),
            "market": str(raw.get("market") or "ashare"),
            "horizon_days": max(1, int(raw.get("horizon_days") or 1)),
            "confidence": str(raw.get("confidence") or "中"),
            "proxy": bool(raw.get("proxy")),
            "status": "pending",
        }
        ident = (entry["as_of"], entry["section"], entry["key"])
        if ident in seen:
            continue
        seen.add(ident)
        state["entries"].append(entry)
        added += 1
    if added:
        _save(state, path)
    return added


def resolve(index_pct: dict, as_of: str | None = None, path: Path | None = None) -> dict:
    """结算已到期的 pending 信号。

    ``index_pct``：当日各市场主指数涨跌幅（百分点），如 ``{"ashare": 0.83}``；
    缺的市场留待下次结算。``as_of``：结算所用交易日（默认今天）。
    返回 ``{"resolved": n, "hit": n, "miss": n, "flat": n}``。
    """
    if not isinstance(index_pct, dict):
        return {"resolved": 0, "hit": 0, "miss": 0, "flat": 0}
    day = str(as_of or date.today().isoformat())
    state = _load(path)
    stats = {"resolved": 0, "hit": 0, "miss": 0, "flat": 0}
    for entry in state["entries"]:
        if entry.get("status") != "pending":
            continue
        try:
            due = (datetime.strptime(entry["as_of"], "%Y-%m-%d").date()
                   + timedelta(days=int(entry.get("horizon_days") or 1)))
        except Exception:
            continue
        if datetime.strptime(day, "%Y-%m-%d").date() < due:
            continue
        market = entry.get("market") or "ashare"
        if market not in index_pct:
            continue
        try:
            pct = float(index_pct[market])
        except (TypeError, ValueError):
            continue
        move = entry["direction"] * pct
        if move >= FLAT_EPS:
            result = "hit"
        elif move <= -FLAT_EPS:
            result = "miss"
        else:
            result = "flat"
        entry.update(status="resolved", resolved_on=day, pct=round(pct, 4), result=result)
        stats["resolved"] += 1
        stats[result] += 1
    if stats["resolved"]:
        _save(state, path)
    return stats


def scorecard(section: str | None = None, path: Path | None = None,
              recent: int = 20) -> dict:
    """读记分卡：``{pending, resolved, hits, misses, flats, hit_rate, recent[]}``。

    ``section`` 过滤栏目；``hit_rate = hits / (hits + misses)``（平盘不进分母，
    分母为 0 时为 None）。``recent`` 为最近结算条目（新的在前）。
    """
    state = _load(path)
    rows = [e for e in state["entries"]
            if not section or e.get("section") == section]
    resolved = [e for e in rows if e.get("status") == "resolved"]
    hits = sum(1 for e in resolved if e.get("result") == "hit")
    misses = sum(1 for e in resolved if e.get("result") == "miss")
    flats = sum(1 for e in resolved if e.get("result") == "flat")
    denom = hits + misses
    return {
        "pending": sum(1 for e in rows if e.get("status") == "pending"),
        "resolved": len(resolved),
        "hits": hits,
        "misses": misses,
        "flats": flats,
        "hit_rate": round(hits / denom * 100) if denom else None,
        "recent": list(reversed(resolved))[:max(0, int(recent))],
    }


def review_line(as_of: str | None = None, path: Path | None = None) -> str:
    """「昨日复盘」一行文案：``as_of`` 当天结算掉的判断 命中情况；无则空串。"""
    day = str(as_of or date.today().isoformat())
    state = _load(path)
    done = [e for e in state["entries"]
            if e.get("status") == "resolved" and e.get("resolved_on") == day]
    if not done:
        return ""
    hits = sum(1 for e in done if e.get("result") == "hit")
    flats = sum(1 for e in done if e.get("result") == "flat")
    text = f"复盘：昨日 {len(done)} 项判断命中 {hits}"
    if flats:
        text += f"（平 {flats}）"
    return text


if __name__ == "__main__":  # pragma: no cover - 手动对账入口
    print(json.dumps(scorecard(), ensure_ascii=False, indent=1))
