#!/usr/bin/env python3
"""「同花顺金融数据」接入（fuyao.aicubes.cn）：指数快照 / 日 K / 量价分析。

契约（Hithink-Tech-Org/Financial-API，docs/api）：

- Base: ``https://fuyao.aicubes.cn``，只走 GET，鉴权走 Header ``X-api-key``
  = 环境变量 ``HITHINK_FINANCE_API_KEY``（已存 GitHub Secrets）。
- **成功** = HTTP 200 且 body ``code == 0``，数据在 ``data``；``data`` 恒为对象。
- **重试**：仅网络错误 / ``4001``（限流）/ ``5001-5003``（服务端）指数退避重试 ≤3；
  ``1xxx``（参数）/ ``2xxx``（鉴权）/ ``3xxx``（数据就绪）业务错**不重试**；
  ``3002`` = 数据未就绪，如实报错不补零。
- 无 key → ``{ok: False, error: "no key"}``，上层降级东方财富 → 腾讯（本模块
  永不抛异常）；全部返回 ``{ok, source, error, ...}`` 统一形状。
- 指数 thscode 形如 ``000001.SH`` / ``399001.SZ``（trim + toUpperCase）；
  interval 只支持 ``1d``；指数日 K 起点不早于 2022-01-04；批量 ≤10 个 code。

字段口径（docs/api/index/a-share-index.md）：

- 快照 ``GET /api/a-share-index/prices/snapshot?thscodes=<csv>``
  → ``data.item[]`` = {thscode, ticker, last_price, price_change,
  price_change_ratio_pct, open/high/low_price, prev_price, volume, turnover}
- 日 K ``GET /api/a-share-index/prices/historical?thscode=&interval=1d&start=<ms>&end=<ms>``
  → ``data.item[]`` = {date_ms, open/high/low/close_price, volume, turnover}
- 批量日 K ``historical-batch?thscodes=<csv>&...``（≤10）→
  ``item[]={thscode, timestamp|null, item[]}``

用途（2026-12-07 用户需求「同花顺行情接入后，本项目策略给出量价」）：

- ``price_volume()`` 两市量价：价 = 指数涨跌均值，量 = 两市成交额 / 5 日均额
  → 四象限 ``classify_pv()``（量价齐升 / 缩量上涨 / 放量下跌 / 缩量下跌…）。
- AI 看盘维度 ② 与量化日报策略区都读它；无 key 时用成交额环比代理，不阻塞。

2026-12-12 栏目数据覆盖审查（docs/hithink_coverage.md）后新增三个公开端点：

- ``hot_stocks()`` 热股榜 ``GET /api/a-share/special-data/hot-stock-list``
  → 情绪热力图「市场热度」的个股注意力维度（热度值保留上游原始字符串）。
- ``limit_stats()`` 涨停池三连 ``limit-up-pool / limit-down-pool / limit-break-pool``
  → AI 看盘维度 ③ 的涨停归因与最高连板（计数以 pagination.total 为准，
  归因/连板取首页 ≤200 条，超出时 ``partial=True`` 如实标注）。
- ``topic_topics()`` 热门深度专题 ``GET /api/news/topic/hot-list``
  → 情绪热力图的题材热度与传播链（``propagation_chain``）。

端内专用端点（capital-flow / chip-shape / events-search 等 9 个）**不接**：
API Key 不赋予其调用权限（docs/api/README.md「端内能力说明」）。

2026-12-12 A+H 栏目（docs/ah_pairs.md）新增：

- ``stock_quotes(codes)`` A 股批量快照 ``GET /api/a-share/prices/snapshot``
  （``thscodes`` 按 10 个一批分块，防未声明的批量上限）→ A+H 看板 A 侧价格。

命令行：``python3 hithink_feeds.py --check [--json]``
"""
from __future__ import annotations

import json
import os
import re
import time
from urllib.parse import urlencode
from urllib.request import Request, urlopen

BASE = "https://fuyao.aicubes.cn"
API_KEY_ENV = "HITHINK_FINANCE_API_KEY"
SOURCE = "同花顺金融数据"
TIMEOUT = 4.0
MAX_RETRY = 3                      # 仅网络 / 4001 / 5001-5003；业务错不重试
RETRY_CODES = {4001, 5001, 5002, 5003}
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 quant-daily/1.0"

# 两市口径：上证指数 + 深证成指（与东方财富日 K 两市成交额同口径约定）
TWO_MARKET_CODES = ("000001.SH", "399001.SZ")
HIST_START_MS = 1640995200000      # 2022-01-04 00:00:00 UTC（指数日 K 起点限制）
AVG_DAYS = 5                       # 量比基线：前 5 个交易日均额


# ---------------------------------------------------------------- 网络出口
def _http_json(url: str, headers: dict | None = None, params: dict | None = None) -> dict:
    full = f"{url}?{urlencode(params)}" if params else url
    request = Request(full, headers={"User-Agent": UA, **(headers or {})})
    with urlopen(request, timeout=TIMEOUT) as response:
        return json.loads(response.read().decode("utf-8", "replace"))


# 测试注入点：替换即可离线跑全部解析与重试逻辑。
GET_JSON = _http_json


def is_enabled() -> bool:
    """是否配置了同花顺 key（GitHub Secrets → Actions env / 本地 export）。"""
    return bool(os.environ.get(API_KEY_ENV, "").strip())


def _api_key() -> str:
    return os.environ.get(API_KEY_ENV, "").strip()


# ---------------------------------------------------------------- 底层调用
def _call(path: str, params: dict | None = None) -> dict:
    """带鉴权 + 受限重试地调一次接口。

    成功 = HTTP 200 且 ``code == 0`` → ``{ok: True, data: ...}``；
    网络错 / 4001 / 5001-5003 指数退避重试 ≤3；其余错误与业务错立即返回
    ``{ok: False, error, code}``。永不抛异常。
    """
    if not is_enabled():
        return {"ok": False, "error": "no key", "code": None}
    url = f"{BASE}{path}"
    headers = {"X-api-key": _api_key()}
    last_error = "unknown"
    for attempt in range(MAX_RETRY):
        try:
            payload = GET_JSON(url, headers=headers, params=params)
        except Exception as exc:                     # 网络层错误：可重试
            last_error = f"network: {exc}"
            if attempt < MAX_RETRY - 1:
                time.sleep(0.5 * (2 ** attempt))
            continue
        if not isinstance(payload, dict):
            last_error = "bad payload: not an object"
            break
        code = payload.get("code")
        if code == 0:
            return {"ok": True, "data": payload.get("data") or {}, "code": 0}
        last_error = str(payload.get("message") or payload.get("msg") or f"code {code}")
        try:
            code_i = int(code)
        except (TypeError, ValueError):
            break                                # 业务错 / 参数错：不重试
        if code_i in RETRY_CODES and attempt < MAX_RETRY - 1:
            time.sleep(0.5 * (2 ** attempt))      # 4001 限流 / 5xxx 服务端
            continue
        return {"ok": False, "error": last_error, "code": code_i}
    return {"ok": False, "error": last_error, "code": None}


# ---------------------------------------------------------------- 解析
def _num(value):
    """宽松转数值：只认真数字 / 数字字符串，其余 None（不补零）。"""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    try:
        return float(str(value).strip())
    except (TypeError, ValueError):
        return None


def _norm_code(code: str) -> str:
    return str(code or "").strip().upper()


def _snapshot_items(data: dict) -> list[dict]:
    """快照 data.item[] → 原样列表（缺 item → []，不补零）。"""
    items = (data or {}).get("item")
    return items if isinstance(items, list) else []


def index_snapshot(codes: tuple | list = TWO_MARKET_CODES) -> dict:
    """指数快照：``{ok, source, quotes: {code: {...}}, error}``。

    quotes 保留原始数值字段（last_price / price_change / volume / turnover…），
    数值缺失保持 None——3002「数据未就绪」等场景不补零。
    """
    codes = tuple(_norm_code(c) for c in codes if _norm_code(c))
    if not codes:
        return {"ok": False, "source": SOURCE, "quotes": {}, "error": "no codes"}
    result = _call("/api/a-share-index/prices/snapshot", {"thscodes": ",".join(codes)})
    if not result["ok"]:
        return {"ok": False, "source": SOURCE, "quotes": {}, "error": result["error"],
                "code": result.get("code")}
    quotes = {}
    for row in _snapshot_items(result.get("data") or {}):
        code = _norm_code(row.get("thscode") or row.get("ticker"))
        if code:
            quotes[code] = row
    return {"ok": True, "source": SOURCE, "quotes": quotes, "error": ""}


def index_klines(code: str, days: int = 12) -> dict:
    """单指数日 K：``{ok, source, bars: [{date_ms, open, high, low, close, volume, turnover}], error}``。

    open/high/low 供指标实验室（indicator_lab）算 ATR / 超级趋势 / POC 等；缺字段保持 None 不补零。
    """
    code = _norm_code(code)
    if not code:
        return {"ok": False, "source": SOURCE, "bars": [], "error": "no code"}
    now_ms = int(time.time() * 1000)
    start_ms = now_ms - (days + 10) * 86400000
    result = _call("/api/a-share-index/prices/historical",
                   {"thscode": code, "interval": "1d",
                    "start": max(start_ms, HIST_START_MS), "end": now_ms})
    if not result["ok"]:
        return {"ok": False, "source": SOURCE, "bars": [], "error": result["error"],
                "code": result.get("code")}
    items = (result.get("data") or {}).get("item")
    bars = []
    for row in items if isinstance(items, list) else []:
        bars.append({
            "date_ms": _num(row.get("date_ms")),
            "open": _num(row.get("open_price")),
            "high": _num(row.get("high_price")),
            "low": _num(row.get("low_price")),
            "close": _num(row.get("close_price")),
            "volume": _num(row.get("volume")),
            "turnover": _num(row.get("turnover")),
        })
    return {"ok": True, "source": SOURCE, "bars": bars, "error": ""}


def _prev_days_turnover(days: int = AVG_DAYS) -> list[float]:
    """取两市各指数「最近 days 个非今日交易日」的成交额合计序列（升序）。"""
    now_ms = int(time.time() * 1000)
    today_ms = now_ms - (now_ms % 86400000)
    result = _call("/api/a-share-index/prices/historical-batch",
                   {"thscodes": ",".join(TWO_MARKET_CODES), "interval": "1d",
                    "start": max(HIST_START_MS, now_ms - 40 * 86400000), "end": now_ms})
    if not result["ok"]:
        return []
    per_day: dict[float, float] = {}
    for group in (result.get("data") or {}).get("item") or []:
        if not isinstance(group, dict):
            continue
        for row in group.get("item") or []:
            if not isinstance(row, dict):
                continue
            date_ms = _num(row.get("date_ms"))
            turnover = _num(row.get("turnover"))
            if date_ms is None or turnover is None:
                continue
            day = date_ms - (date_ms % 86400000)
            if day >= today_ms:                # 今日 bar 不进基线
                continue
            per_day[day] = per_day.get(day, 0.0) + turnover
    values = [per_day[d] for d in sorted(per_day)]
    return values[-days:] if len(values) >= days else []


# ---------------------------------------------------------------- 量价
def classify_pv(price_pct, vol_change):
    """量价四象限 → ``(signal, label)``；任一缺失 → ``(中性, 数据暂缺)``。

    价涨 × 量增 → 看多「量价齐升」；价涨 × 量缩 → 中性「缩量上涨」；
    价跌 × 量增 → 看空「放量下跌」；价跌 × 量缩 → 中性「缩量下跌」；
    价平 → 放量「放量滞涨」/ 平量「量价平稳」。信号只有看多/中性/看空三档。
    """
    if price_pct is None or vol_change is None:
        return "中性", "数据暂缺"
    if price_pct > 0:
        return ("看多", "量价齐升") if vol_change > 0 else ("中性", "缩量上涨")
    if price_pct < 0:
        return ("看空", "放量下跌") if vol_change > 0 else ("中性", "缩量下跌")
    return ("中性", "放量滞涨") if vol_change > 0 else ("中性", "量价平稳")


def price_volume() -> dict:
    """两市量价实测（同花顺）：价 = 指数涨跌均值，量 = 今日两市成交额 / 5 日均额。

    返回 ``{ok, source, price_pct, amount, vol_ratio, signal, label, error}``；
    无 key → ``{ok: False, error: "no key"}``（上层用成交额环比代理，不阻塞）。
    数值缺失（快照未就绪 / 样本不足）→ ``ok: False`` 如实报错，不补零。
    """
    if not is_enabled():
        return {"ok": False, "source": SOURCE, "error": "no key"}
    snap = index_snapshot()
    if not snap["ok"]:
        return {"ok": False, "source": SOURCE, "error": snap["error"],
                "code": snap.get("code")}
    quotes = snap["quotes"]
    if len(quotes) < len(TWO_MARKET_CODES):
        missing = [c for c in TWO_MARKET_CODES if c not in quotes]
        return {"ok": False, "source": SOURCE, "error": f"snapshot missing: {','.join(missing)}"}

    # 价：优先 last/prev 自算（口径最稳），退回 price_change_ratio_pct
    pcts = []
    amount = 0.0
    amount_ok = True
    for code in TWO_MARKET_CODES:
        row = quotes[code]
        last, prev = _num(row.get("last_price")), _num(row.get("prev_price"))
        pct = None
        if last is not None and prev:
            pct = (last - prev) / prev * 100
        else:
            # 官方示例：0.3617 = +0.3617%，字段即百分数口径
            pct = _num(row.get("price_change_ratio_pct"))
        if pct is not None:
            pcts.append(pct)
        turnover = _num(row.get("turnover"))
        if turnover is None:
            amount_ok = False
        else:
            amount += turnover
    if not pcts:
        return {"ok": False, "source": SOURCE, "error": "price unavailable"}
    price_pct = sum(pcts) / len(pcts)

    if not amount_ok:
        return {"ok": False, "source": SOURCE, "error": "turnover unavailable"}
    history = _prev_days_turnover(AVG_DAYS)
    if len(history) < AVG_DAYS:
        return {"ok": False, "source": SOURCE,
                "error": f"baseline needs {AVG_DAYS} days, got {len(history)}"}
    avg5 = sum(history) / AVG_DAYS
    if avg5 <= 0:
        return {"ok": False, "source": SOURCE, "error": "baseline turnover invalid"}
    vol_ratio = amount / avg5
    signal, label = classify_pv(price_pct, vol_ratio - 1)
    return {
        "ok": True, "source": SOURCE, "error": "",
        "price_pct": round(price_pct, 3),
        "amount": round(amount, 0),
        "vol_ratio": round(vol_ratio, 3),
        "signal": signal, "label": label,
    }


def stock_quotes(codes) -> dict:
    """A 股批量行情快照：``{ok, source, quotes, error}``。

    ``GET /api/a-share/prices/snapshot?thscodes=...``；契约未声明批量上限，
    按 10 个一块分块请求（A+H 目录 30 对 → 3 次调用），任一块失败即整体失败
    （上层会退回腾讯批量口径，不补零）。quotes = ``{thscode: {last, pct, prev,
    volume, turnover}}``，数值缺失保持 None。
    """
    normalized = [_norm_code(c) for c in (codes or []) if _norm_code(c)]
    if not normalized:
        return {"ok": False, "source": SOURCE, "quotes": {}, "error": "no codes"}
    quotes: dict = {}
    for start in range(0, len(normalized), 10):
        chunk = normalized[start:start + 10]
        result = _call("/api/a-share/prices/snapshot", {"thscodes": ",".join(chunk)})
        if not result["ok"]:
            return {"ok": False, "source": SOURCE, "quotes": {},
                    "error": result["error"], "code": result.get("code")}
        for row in _items(result.get("data") or {}):
            if not isinstance(row, dict):
                continue
            code = _norm_code(row.get("thscode"))
            if not code:
                continue
            quotes[code] = {
                "last": _num(row.get("last_price")),
                "pct": _num(row.get("price_change_ratio_pct")),
                "prev": _num(row.get("prev_price")),
                "volume": _num(row.get("volume")),
                "turnover": _num(row.get("turnover")),
            }
    if not quotes:
        return {"ok": False, "source": SOURCE, "quotes": {}, "error": "empty snapshot"}
    return {"ok": True, "source": SOURCE, "quotes": quotes, "error": ""}


# ---------------------------------------------------------------- 热榜 / 涨停池 / 专题
def _items(data: dict) -> list:
    """data.item[] → 列表（缺 item / 非列表 → []，不补零）。"""
    value = (data or {}).get("item")
    return value if isinstance(value, list) else []


def _clamp(value, low: int, high: int, default: int) -> int:
    """整数参数夹取到 [low, high]；非法值用 default（防 1002/1003 参数错）。"""
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    return max(low, min(high, number))


def hot_stocks(period: str = "day", limit: int = 10) -> dict:
    """同花顺热股榜：``{ok, source, items, error}``。

    ``GET /api/a-share/special-data/hot-stock-list``；``period`` 只认
    ``day``（24 小时级）/ ``hour``（小时级），其余归一为 ``day``；
    ``limit`` 夹取 1..100。items 字段：thscode / ticker / name / rank /
    heat（上游原始字符串）/ rank_change（可 None）/ rank_trend。
    """
    period = period if period in ("day", "hour") else "day"
    limit = _clamp(limit, 1, 100, 30)
    result = _call("/api/a-share/special-data/hot-stock-list",
                   {"period": period, "limit": limit})
    if not result["ok"]:
        return {"ok": False, "source": SOURCE, "items": [],
                "error": result["error"], "code": result.get("code")}
    items = []
    for row in _items(result.get("data") or {}):
        if not isinstance(row, dict):
            continue
        name = str(row.get("name") or "").strip()
        if not name:
            continue
        items.append({
            "thscode": str(row.get("thscode") or ""),
            "ticker": str(row.get("ticker") or ""),
            "name": name,
            "rank": row.get("rank"),
            "heat": str(row.get("heat") or ""),
            "rank_change": row.get("rank_change"),
            "rank_trend": str(row.get("rank_trend") or "unknown"),
        })
    return {"ok": True, "source": SOURCE, "items": items, "error": ""}


def limit_stats() -> dict:
    """涨停池三连：``{ok, source, up, down, broken, max_streak, reasons, partial, error}``。

    - 计数（up/down/broken）取各池 ``pagination.total``（服务端总数，精确）。
    - 涨停池按 ``continue_day_cnt`` 倒序取首页 ≤200 条，用于最高连板与
      涨停原因归因（``limit_up_reason`` 为 null 的不计）；``total > len(item)``
      时 ``partial=True``——归因与连板基于首页样本，如实标注。
    - 任一子请求失败 → ``ok: False``（上层降级，不补零）。
    """
    up_result = _call("/api/a-share/special-data/limit-up-pool",
                      {"page": 1, "size": 200,
                       "sort_field": "continue_day_cnt", "sort_dir": "desc"})
    if not up_result["ok"]:
        return {"ok": False, "source": SOURCE, "error": up_result["error"],
                "code": up_result.get("code")}
    down_result = _call("/api/a-share/special-data/limit-down-pool",
                        {"page": 1, "size": 1})
    if not down_result["ok"]:
        return {"ok": False, "source": SOURCE, "error": down_result["error"],
                "code": down_result.get("code")}
    break_result = _call("/api/a-share/special-data/limit-break-pool",
                         {"page": 1, "size": 1})
    if not break_result["ok"]:
        return {"ok": False, "source": SOURCE, "error": break_result["error"],
                "code": break_result.get("code")}

    def _total(payload: dict) -> int | None:
        pagination = (payload or {}).get("pagination") or {}
        total = _num(pagination.get("total"))
        return int(total) if total is not None else None

    up_data = up_result.get("data") or {}
    up_total = _total(up_data)
    up_items = [row for row in _items(up_data) if isinstance(row, dict)]

    max_streak = 0
    reason_counts: dict[str, int] = {}
    for row in up_items:
        streak = _num(row.get("continue_day_cnt"))
        if streak is not None and streak > max_streak:
            max_streak = int(streak)
        reason = str(row.get("limit_up_reason") or "").strip()
        if reason:
            reason_counts[reason] = reason_counts.get(reason, 0) + 1
    reasons = [{"reason": reason, "count": count}
               for reason, count in sorted(
                   reason_counts.items(), key=lambda kv: (-kv[1], kv[0]))[:4]]

    down_total = _total(down_result.get("data") or {})
    break_total = _total(break_result.get("data") or {})
    return {
        "ok": True, "source": SOURCE, "error": "",
        "up": up_total, "down": down_total, "broken": break_total,
        "max_streak": max_streak, "reasons": reasons,
        "partial": bool(up_total is not None and up_total > len(up_items)),
    }


def topic_topics(limit: int = 10) -> dict:
    """热门深度专题：``{ok, source, items, error}``。

    ``GET /api/news/topic/hot-list``；``limit`` 夹取 1..10（契约上限）。
    items 字段：id / title / url / important_flag / pinned_flag / pin_label /
    propagation_chain（题材传播链，可 None）/ source_created_at。
    """
    limit = _clamp(limit, 1, 10, 10)
    result = _call("/api/news/topic/hot-list", {"limit": limit})
    if not result["ok"]:
        return {"ok": False, "source": SOURCE, "items": [],
                "error": result["error"], "code": result.get("code")}
    items = []
    # 契约注意：topic/hot-list 的列表键是 data.items（复数），其余端点为 data.item
    data = result.get("data") or {}
    rows = data.get("items") if isinstance(data.get("items"), list) else _items(data)
    for row in rows:
        if not isinstance(row, dict):
            continue
        title = str(row.get("title") or "").strip()
        if not title:
            continue
        items.append({
            "id": str(row.get("id") or ""),
            "title": title,
            "url": str(row.get("url") or ""),
            "important_flag": row.get("important_flag"),
            "pinned_flag": row.get("pinned_flag"),
            "pin_label": str(row.get("pin_label") or ""),
            "propagation_chain": row.get("propagation_chain"),
            "source_created_at": str(row.get("source_created_at") or ""),
        })
    return {"ok": True, "source": SOURCE, "items": items, "error": ""}


# ---------------------------------------------------------------- 自检
# ---------------------------------------------------------------- 估值 / 异动解读 / 龙虎榜
# 2026-12 覆盖审查「后续可接」落地（docs/hithink_coverage.md）：
# - valuations-snapshot → 看盘「估值温度」维度（选样规则：与 A+H 看板同一批 30 只大盘篮子）
# - anomaly-analysis     → 看盘异动解读尾注（只取非涨跌停标签，涨停/跌停已由涨停池+东财广度覆盖）
# - dragon-tiger         → 板块机会资金佐证（省略 date = 最近交易日；12:30/19:30 推送时点
#                          拿到的都是最近一个完整交易日的盘后榜）

# 估值篮子：30 只大盘蓝筹（与 ah_pairs.PAIRS 的 A 侧同批，选样口径见 docs/ah_pairs.md）
VALUATION_CODES = (
    "601398.SH", "601988.SH", "601939.SH", "601288.SH", "601328.SH",
    "600036.SH", "601318.SH", "601628.SH", "601601.SH", "600028.SH",
    "601857.SH", "601088.SH", "601600.SH", "600019.SH", "600029.SH",
    "601111.SH", "601390.SH", "601186.SH", "600941.SH", "601728.SH",
    "600050.SH", "600030.SH", "601888.SH", "600585.SH", "002594.SZ",
    "000338.SZ", "601899.SH", "000002.SZ", "601607.SH", "600011.SH",
)
# 异动标签：只取四类非涨跌停异动（LIMIT_UP/LIMIT_DOWN 已由涨停池与东财广度覆盖 → 去重）
ANOMALY_TAGS = "SHARP_RISE,SHARP_FALL,RAPID_RALLY,RAPID_DECLINE"


def valuations(thscodes=None) -> dict:
    """估值快照：``{ok, source, items, error}``。

    ``GET /api/a-share/valuations/snapshot``；契约上限 100 只/次（篮子 30 → 1 次）。
    items = ``[{thscode, name, pe_ttm, pe_mrq, pb_mrq, ps_ttm, pcf_ttm}]``，
    数值缺失保持 None（不补零）；接口不给高低估结论，只透传指标。
    """
    source_codes = VALUATION_CODES if thscodes is None else thscodes
    codes = [_norm_code(c) for c in source_codes if _norm_code(c)]
    if not codes:
        return {"ok": False, "source": SOURCE, "items": [], "error": "no codes"}
    if len(codes) > 100:                      # 契约硬上限，超出即参数错（1003）
        return {"ok": False, "source": SOURCE, "items": [], "error": "over 100 codes"}
    result = _call("/api/a-share/valuations/snapshot", {"thscodes": ",".join(codes)})
    if not result["ok"]:
        return {"ok": False, "source": SOURCE, "items": [],
                "error": result["error"], "code": result.get("code")}
    items = []
    for row in _items(result.get("data") or {}):
        if not isinstance(row, dict):
            continue
        code = _norm_code(row.get("thscode"))
        if not code:
            continue
        items.append({
            "thscode": code, "name": str(row.get("name") or ""),
            "pe_ttm": _num(row.get("pe_ttm")), "pe_mrq": _num(row.get("pe_mrq")),
            "pb_mrq": _num(row.get("pb_mrq")), "ps_ttm": _num(row.get("ps_ttm")),
            "pcf_ttm": _num(row.get("pcf_ttm")),
        })
    if not items:
        return {"ok": False, "source": SOURCE, "items": [], "error": "empty snapshot"}
    return {"ok": True, "source": SOURCE, "items": items, "error": ""}


def anomaly_counts(tag_codes: str = ANOMALY_TAGS) -> dict:
    """个股异动解读计数：``{ok, source, counts, total, error}``。

    ``GET /api/a-share/special-data/anomaly-analysis-list?tag_codes=...``（当日全量，
    不分页）；``counts`` = ``{展示名: 条数}``（如「大涨」），按请求标签顺序无关、
    服务端 ``tag_name`` 分组；``total`` = 当日命中总条数。业务错 3002（当日数据暂缺）
    如实返回 ok=False。
    """
    tags = str(tag_codes or "").strip()
    if not tags:
        return {"ok": False, "source": SOURCE, "counts": {}, "total": 0, "error": "no tags"}
    result = _call("/api/a-share/special-data/anomaly-analysis-list",
                   {"tag_codes": tags})
    if not result["ok"]:
        return {"ok": False, "source": SOURCE, "counts": {}, "total": 0,
                "error": result["error"], "code": result.get("code")}
    counts: dict = {}
    total = 0
    for row in _items(result.get("data") or {}):
        if not isinstance(row, dict):
            continue
        name = str(row.get("tag_name") or "").strip() or "未标注"
        counts[name] = counts.get(name, 0) + 1
        total += 1
    return {"ok": True, "source": SOURCE, "counts": counts, "total": total, "error": ""}


def dragon_tiger(board_type: str = "all") -> dict:
    """龙虎榜榜单：``{ok, source, trade_date, stock_count, top, error}``。

    ``GET /api/a-share/special-data/dragon-tiger-list?board_type=...``；省略 ``date``
    = 最近一个交易日（契约：今天是交易日则取上一交易日，否则取今天之前最近交易日），
    即盘后完整榜——与 12:30 / 19:30 推送时点匹配。``top`` = 股票维度按 ``net_value``
    （龙虎榜净买入，元）降序前 5，字段 ``{name, net_yi, change_pct, reason, range_days}``，
    ``net_yi`` 单位亿元（保留 1 位小数，纯算术换算）。
    """
    board = str(board_type or "all").strip()
    if board not in ("all", "org", "hot_money"):
        board = "all"
    result = _call("/api/a-share/special-data/dragon-tiger-list",
                   {"board_type": board})
    if not result["ok"]:
        return {"ok": False, "source": SOURCE, "trade_date": "", "stock_count": 0,
                "top": [], "error": result["error"], "code": result.get("code")}
    data = result.get("data") or {}
    rows = [r for r in _items(data) if isinstance(r, dict)]
    # stock_items / hot_money_items：普通榜与游资榜字段容器不同（契约：互斥填充）
    if not rows and isinstance(data.get("stock_items"), list):
        rows = [r for r in data["stock_items"] if isinstance(r, dict)]
    ranked = sorted(rows, key=lambda r: -(_num(r.get("net_value")) or 0.0))  # 净买入降序
    top = []
    for row in ranked[:5]:
        net = _num(row.get("net_value"))
        top.append({
            "name": str(row.get("name") or ""),
            "net_yi": round((net or 0.0) / 1e8, 1),
            "change_pct": round((_num(row.get("change")) or 0.0) * 100, 2),
            "reason": str(row.get("limit_reason") or ""),
            "range_days": int(_num(row.get("range_days")) or 1),
        })
    return {"ok": True, "source": SOURCE,
            "trade_date": str(data.get("trade_date") or ""),
            "stock_count": int(_num(data.get("stock_count")) or len(rows)),
            "top": top, "error": ""}


def _probe(name: str, fn) -> dict:
    """跑一项并计时：不写死期望值，接口改字段这里立刻显示错误原文。"""
    start = time.perf_counter()
    try:
        result = fn()
        ok = bool(isinstance(result, dict) and result.get("ok"))
        error = "" if ok else str((result or {}).get("error") or "unknown")
    except Exception as exc:                     # 自检层兜底：把异常如实显示出来
        ok, error, result = False, f"{type(exc).__name__}: {exc}", {}
    return {"name": name, "ok": ok, "error": error,
            "elapsed_ms": round((time.perf_counter() - start) * 1000),
            "detail": {k: v for k, v in (result or {}).items()
                       if k in ("signal", "label", "vol_ratio", "price_pct", "quotes",
                     "up", "down", "broken", "max_streak", "partial",
                     "counts", "total", "trade_date", "stock_count")
            or k in ("items", "reasons", "top") and ok}}


def verify() -> dict:
    """逐项自检：key / 指数快照 / 单指数日 K / 两市量价（需要外网 + key）。"""
    start = time.perf_counter()
    checks = [
        {"name": f"API key（{API_KEY_ENV}）", "ok": is_enabled(),
         "error": "" if is_enabled() else "no key", "elapsed_ms": 0, "detail": {}},
        _probe("指数快照（上证 + 深成）", index_snapshot),
        _probe("上证指数日 K", lambda: index_klines("000001.SH", 12)),
        _probe("两市量价（价 × 量四象限）", price_volume),
        _probe("热股榜（Top10）", lambda: hot_stocks(limit=10)),
        _probe("涨停池（涨停/跌停/炸板 + 归因）", limit_stats),
        _probe("热门专题（Top5）", lambda: topic_topics(limit=5)),
        _probe("A 股批量快照（贵州茅台）", lambda: stock_quotes(("600519.SH",))),
        _probe("估值快照（大盘篮子）", lambda: valuations(VALUATION_CODES[:3])),
        _probe("异动解读（非涨跌停四类）", lambda: anomaly_counts()),
        _probe("龙虎榜（最近交易日）", dragon_tiger),
    ]
    passed = sum(1 for item in checks if item["ok"])
    return {
        "as_of": time.strftime("%Y-%m-%d"),
        "checked_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "passed": passed, "total": len(checks),
        "elapsed_ms": round((time.perf_counter() - start) * 1000),
        "checks": checks,
        "verdict": ("全部可用" if passed == len(checks)
                    else f"{len(checks) - passed} 项不可用（见 error 原文）"),
    }


def main(argv=None) -> int:
    """命令行：``python3 hithink_feeds.py --check [--json]``。"""
    import argparse
    parser = argparse.ArgumentParser(description="同花顺金融数据接入自检")
    parser.add_argument("--check", action="store_true", help="逐项自检（需要外网 + key）")
    parser.add_argument("--json", action="store_true", help="输出 JSON")
    args = parser.parse_args(argv)
    report = verify()
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        for item in report["checks"]:
            mark = "ok " if item["ok"] else "ERR"
            print(f"[{mark}] {item['name']}  {item['elapsed_ms']}ms"
                  + (f"  {item['error']}" if item["error"] else ""))
        print(report["verdict"])
    return 0 if report["passed"] == report["total"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
