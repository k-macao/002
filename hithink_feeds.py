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


# ---------------------------------------------------------------- 自检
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
                       if k in ("signal", "label", "vol_ratio", "price_pct", "quotes") or k == "bars" and ok}}


def verify() -> dict:
    """逐项自检：key / 指数快照 / 单指数日 K / 两市量价（需要外网 + key）。"""
    start = time.perf_counter()
    checks = [
        {"name": f"API key（{API_KEY_ENV}）", "ok": is_enabled(),
         "error": "" if is_enabled() else "no key", "elapsed_ms": 0, "detail": {}},
        _probe("指数快照（上证 + 深成）", index_snapshot),
        _probe("上证指数日 K", lambda: index_klines("000001.SH", 12)),
        _probe("两市量价（价 × 量四象限）", price_volume),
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
