#!/usr/bin/env python3
"""「A+H 溢价看板」：30 对 A+H 双重上市公司的折溢价实时看板（新栏目）。

数据拼法（2026-12-12 同花顺数据覆盖审查后的落地，见 docs/hithink_coverage.md）：

- **A 侧**：同花顺 ``GET /api/a-share/prices/snapshot`` 批量快照（10 个/块）；
  无 key / 失败退回腾讯证券批量行情 ``qt.gtimg.cn/q=sh...,sz...``（单次请求）。
  同花顺契约无港股资产类型（meta/tickers-list 资产枚举无 HK、hk-share 域只有
  新股三件套），所以 **H 侧不能用同花顺**。
- **H 侧**：东方财富 ``push2.eastmoney.com/api/qt/ulist.np/get``
  （secid 市场位 116 = 港股，``f13.f12`` 重建 secid），单次批量请求。
- **汇率**：东财行情 ``stock/get`` 逐候选尝试（人民币汇率中间价 → 交叉盘 →
  离岸），全部失败则 ``fx=None``——溢价率如实标「汇率暂缺」，**不编汇率**。
- 溢价率 = (A 价 − H 价折 CNY) / H 价折 CNY × 100%；昨日溢价同理由前收盘
  与昨日汇率可算时给出 ``premium_prev`` / ``premium_delta``。

约定（与仓库其他模块一致）：

- 本模块**永不抛异常**：任何一路取数失败都降级为缺数，``analyze`` 返回
  ``{ok: False, error}`` 时页面与推送整卡省略。
- 结果进程内缓存 900 秒（``_CACHE``，测试用 ``clear_cache()`` 重置）。
- 环境变量 ``AH_PAIRS_PATH`` 不需要——本模块无落盘账本；``AH_PAIRS_TTL``
  可覆盖缓存秒数（测试/联调用）。
- 注入点：``GET_JSON`` / ``GET_TEXT``（测试替换即可全离线）。

命令行：``python3 ah_pairs.py [--json]`` 输出一次看板报告。
"""
from __future__ import annotations

import json
import os
import time
from urllib.parse import urlencode
from urllib.request import Request, urlopen

SOURCE_A = "同花顺金融数据"
SOURCE_A_FALLBACK = "腾讯证券"
SOURCE_H = "东方财富"
SOURCE_FX = "东方财富汇率"
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 ah-pairs/1.0"
TIMEOUT = 4.0

EM_ULIST_URL = "https://push2.eastmoney.com/api/qt/ulist.np/get"
EM_QUOTE_URL = "https://push2.eastmoney.com/api/qt/stock/get"
TX_QUOTE_URL = "https://qt.gtimg.cn/q="
# akshare / 仓库既有 ut（sources._ASHARE_UT 同值），东财批量行情必带。
EM_UT = "fa5fd1943c7b386f172d6893dbfba10b"

# 港币 → 人民币候选（按优先级逐个尝试，取第一个数值落在合理区间的）：
# 中间价（人民币汇率中间价含 HKD）→ 交叉盘 → 离岸。全部失败 = 汇率暂缺。
FX_CANDIDATES = (
    ("120.HKDCNYC", "港币兑人民币中间价"),
    ("120.HKDCNY", "港币兑人民币"),
    ("119.HKDCNY", "港币兑人民币"),
    ("133.HKDCNH", "港币兑离岸人民币"),
)
FX_RANGE = (0.5, 2.0)          # HKD/CNY 历史区间约 0.80–0.95，留足余量防错值
CACHE_TTL_DEFAULT = 900.0

# ---------------------------------------------------------------- 目录
# 30 对 A+H 双重上市（流动性最好的主流标的）：name / A 股 thscode / 腾讯 A 码 / H 股代码。
# H 代码取港交所 5 位格式；单边行情取不到时该对如实进 missing，不参与溢价。
PAIRS: tuple[dict, ...] = (
    {"name": "工商银行", "a": "601398.SH", "tx": "sh601398", "h": "01398.HK"},
    {"name": "中国银行", "a": "601988.SH", "tx": "sh601988", "h": "03988.HK"},
    {"name": "建设银行", "a": "601939.SH", "tx": "sh601939", "h": "00939.HK"},
    {"name": "农业银行", "a": "601288.SH", "tx": "sh601288", "h": "01288.HK"},
    {"name": "交通银行", "a": "601328.SH", "tx": "sh601328", "h": "03328.HK"},
    {"name": "招商银行", "a": "600036.SH", "tx": "sh600036", "h": "03968.HK"},
    {"name": "中国平安", "a": "601318.SH", "tx": "sh601318", "h": "02318.HK"},
    {"name": "中国人寿", "a": "601628.SH", "tx": "sh601628", "h": "02628.HK"},
    {"name": "中国太保", "a": "601601.SH", "tx": "sh601601", "h": "02601.HK"},
    {"name": "中国石化", "a": "600028.SH", "tx": "sh600028", "h": "00386.HK"},
    {"name": "中国石油", "a": "601857.SH", "tx": "sh601857", "h": "00857.HK"},
    {"name": "中国神华", "a": "601088.SH", "tx": "sh601088", "h": "01088.HK"},
    {"name": "中国铝业", "a": "601600.SH", "tx": "sh601600", "h": "02600.HK"},
    {"name": "宝钢股份", "a": "600019.SH", "tx": "sh600019", "h": "00323.HK"},
    {"name": "南方航空", "a": "600029.SH", "tx": "sh600029", "h": "01055.HK"},
    {"name": "中国国航", "a": "601111.SH", "tx": "sh601111", "h": "00753.HK"},
    {"name": "中国中铁", "a": "601390.SH", "tx": "sh601390", "h": "00390.HK"},
    {"name": "中国铁建", "a": "601186.SH", "tx": "sh601186", "h": "01186.HK"},
    {"name": "中国移动", "a": "600941.SH", "tx": "sh600941", "h": "00941.HK"},
    {"name": "中国电信", "a": "601728.SH", "tx": "sh601728", "h": "00728.HK"},
    {"name": "中国联通", "a": "600050.SH", "tx": "sh600050", "h": "00762.HK"},
    {"name": "中信证券", "a": "600030.SH", "tx": "sh600030", "h": "06030.HK"},
    {"name": "中国中免", "a": "601888.SH", "tx": "sh601888", "h": "01880.HK"},
    {"name": "海螺水泥", "a": "600585.SH", "tx": "sh600585", "h": "00914.HK"},
    {"name": "比亚迪", "a": "002594.SZ", "tx": "sz002594", "h": "01211.HK"},
    {"name": "潍柴动力", "a": "000338.SZ", "tx": "sz000338", "h": "02338.HK"},
    {"name": "紫金矿业", "a": "601899.SH", "tx": "sh601899", "h": "02899.HK"},
    {"name": "万科A", "a": "000002.SZ", "tx": "sz000002", "h": "02202.HK"},
    {"name": "上海医药", "a": "601607.SH", "tx": "sh601607", "h": "02607.HK"},
    {"name": "华能国际", "a": "600011.SH", "tx": "sh600011", "h": "00902.HK"},
)

COLUMN_TITLE = "A+H 溢价看板"
DISCLAIMER = "溢价率按两侧现价与港币兑人民币汇率折算，仅作观察，不构成投资建议。"


# ---------------------------------------------------------------- 网络出口（测试注入点）
def _http_json(url: str, params: dict | None = None) -> dict:
    full = f"{url}?{urlencode(params)}" if params else url
    request = Request(full, headers={"User-Agent": UA})
    with urlopen(request, timeout=TIMEOUT) as response:
        return json.loads(response.read().decode("utf-8", "replace"))


def _http_text(url: str) -> str:
    request = Request(url, headers={"User-Agent": UA})
    with urlopen(request, timeout=TIMEOUT) as response:
        return response.read().decode("utf-8", "replace")


GET_JSON = _http_json
GET_TEXT = _http_text


def _num(value):
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    try:
        return float(str(value).strip())
    except (TypeError, ValueError):
        return None


def _pct(value):
    """fltt=2 口径下 f170 / tencent 字段已是百分数，不做量级猜测。"""
    number = _num(value)
    return None if number is None else round(number, 2)


# ---------------------------------------------------------------- 三路取数
def _a_quotes() -> tuple[dict, str]:
    """A 侧：同花顺批量快照 → 腾讯批量兜底。返回 ({thscode: quote}, source)。"""
    codes = [pair["a"] for pair in PAIRS]
    try:
        import hithink_feeds
        if hithink_feeds.is_enabled():
            result = hithink_feeds.stock_quotes(codes)
            if isinstance(result, dict) and result.get("ok") and result.get("quotes"):
                return result["quotes"], SOURCE_A
    except Exception:
        pass
    # 腾讯兜底：单次批量（sh601398,sz000002,...），v_<code>="市场~名称~代码~现价~昨收~..."
    quotes: dict = {}
    try:
        text = GET_TEXT(TX_QUOTE_URL + ",".join(pair["tx"] for pair in PAIRS))
        for pair in PAIRS:
            marker = f'v_{pair["tx"]}="'
            start = text.find(marker)
            if start < 0:
                continue
            body = text[start + len(marker):].split('"', 1)[0]
            fields = body.split("~")
            if len(fields) < 33:
                continue
            last = _num(fields[3])
            prev = _num(fields[4])
            if last is None:
                continue
            pct = _pct(fields[32])
            if pct is None and last and prev:
                pct = round((last - prev) / prev * 100, 2)
            quotes[pair["a"]] = {"last": last, "pct": pct, "prev": prev,
                                 "volume": None, "turnover": None}
    except Exception:
        pass
    if quotes:
        return quotes, SOURCE_A_FALLBACK
    return {}, ""


def _h_quotes() -> tuple[dict, str]:
    """H 侧：东财 ulist 批量（secid 市场位 116）。返回 ({thscode: quote}, source)。"""
    secids = ",".join("116." + pair["h"].split(".")[0] for pair in PAIRS)
    try:
        payload = GET_JSON(EM_ULIST_URL, {
            "ut": EM_UT, "fltt": 2, "invt": 2,
            "fields": "f12,f13,f14,f43,f60,f170",
            "secids": secids,
        })
    except Exception:
        return {}, ""
    diff = ((payload or {}).get("data") or {}).get("diff")
    if not isinstance(diff, list):
        return {}, ""
    quotes: dict = {}
    for row in diff:
        if not isinstance(row, dict):
            continue
        code, market = row.get("f12"), row.get("f13")
        if code is None or market is None:
            continue
        h_code = f"{code}.HK"
        last = _num(row.get("f43"))
        if last is None:
            continue
        quotes[h_code] = {"last": last, "pct": _pct(row.get("f170")),
                          "prev": _num(row.get("f60")),
                          "name": str(row.get("f14") or "")}
    return (quotes, SOURCE_H) if quotes else ({}, "")


def _fx_rate() -> dict | None:
    """港币 → 人民币：候选 secid 逐个尝试，数值须落在 FX_RANGE，否则换下一个。"""
    for secid, label in FX_CANDIDATES:
        try:
            payload = GET_JSON(EM_QUOTE_URL, {
                "ut": EM_UT, "secid": secid, "fltt": 2, "invt": 2,
                "fields": "f43,f58,f60",
            })
        except Exception:
            continue
        data = (payload or {}).get("data") or {}
        rate = _num(data.get("f43"))
        if rate is None or not FX_RANGE[0] <= rate <= FX_RANGE[1]:
            continue
        return {"rate": round(rate, 4), "prev": _num(data.get("f60")),
                "secid": secid, "label": str(data.get("f58") or label),
                "source": SOURCE_FX}
    return None


# ---------------------------------------------------------------- 汇总
def _build() -> dict:
    a_quotes, a_src = _a_quotes()
    h_quotes, h_src = _h_quotes()
    fx = _fx_rate()

    rows = []
    missing = []
    missing_a = missing_h = 0
    for pair in PAIRS:
        a = a_quotes.get(pair["a"])
        h = h_quotes.get(pair["h"])
        if not a or not a.get("last") or not h or not h.get("last"):
            missing.append(pair["name"])
            if not a or not a.get("last"):
                missing_a += 1
            if not h or not h.get("last"):
                missing_h += 1
            continue
        row = {
            "name": pair["name"], "a_code": pair["a"], "h_code": pair["h"],
            "a": round(a["last"], 3), "a_pct": a.get("pct"),
            "h": round(h["last"], 3), "h_pct": h.get("pct"),
            "h_cny": None, "premium": None,
            "premium_prev": None, "premium_delta": None,
        }
        if fx:
            h_cny = h["last"] * fx["rate"]
            row["h_cny"] = round(h_cny, 3)
            row["premium"] = round((a["last"] - h_cny) / h_cny * 100, 2)
            a_prev, h_prev = a.get("prev"), h.get("prev")
            fx_prev = fx.get("prev")
            if a_prev and h_prev and fx_prev and FX_RANGE[0] <= fx_prev <= FX_RANGE[1]:
                h_cny_prev = h_prev * fx_prev
                prev_premium = round((a_prev - h_cny_prev) / h_cny_prev * 100, 2)
                row["premium_prev"] = prev_premium
                row["premium_delta"] = round(row["premium"] - prev_premium, 2)
        rows.append(row)

    # 溢价降序（缺汇率的行 premium=None 排最后）
    rows.sort(key=lambda r: (r["premium"] is None, -(r["premium"] or 0)))
    stats = {"n": len(rows), "pairs_total": len(PAIRS), "missing": len(missing),
             "missing_a": missing_a, "missing_h": missing_h,
             # 双缺计数：A、H 缺数之和 − 缺数对数（每对贡献 1 或 2）
             "missing_both": max(0, missing_a + missing_h - len(missing))}
    if rows:
        priced = [r for r in rows if r["premium"] is not None]
        if priced:
            values = sorted(r["premium"] for r in priced)
            mid = len(values) // 2
            median = (values[mid] if len(values) % 2
                      else (values[mid - 1] + values[mid]) / 2)
            stats["median"] = round(median, 2)
            stats["avg"] = round(sum(values) / len(values), 2)
            stats["top"] = {"name": priced[0]["name"], "premium": priced[0]["premium"]}
            stats["bottom"] = {"name": priced[-1]["name"],
                               "premium": priced[-1]["premium"]}
    ok = bool(rows)
    return {
        "ok": ok, "column": COLUMN_TITLE,
        "as_of": time.strftime("%Y-%m-%d"),
        "rows": rows, "stats": stats,
        "missing_names": missing,
        "fx": fx,
        "sources": {"a": a_src, "h": h_src, "fx": (fx or {}).get("source", "")},
        "error": "" if ok else "no rows: A/H 行情均未取得",
        "disclaimer": DISCLAIMER,
    }


_CACHE: dict = {"at": 0.0, "payload": None}


def clear_cache() -> None:
    """清进程内缓存（测试隔离用）。"""
    _CACHE.update({"at": 0.0, "payload": None})


def analyze(force: bool = False) -> dict:
    """看板报告（进程内缓存 900s；``force=True`` 绕过缓存）。永不抛异常。"""
    try:
        ttl = float(os.environ.get("AH_PAIRS_TTL", "") or CACHE_TTL_DEFAULT)
    except ValueError:
        ttl = CACHE_TTL_DEFAULT
    if not force and _CACHE.get("payload") is not None:
        if time.time() - _CACHE.get("at", 0.0) < ttl:
            return _CACHE["payload"]
    try:
        payload = _build()
    except Exception as error:
        payload = {"ok": False, "column": COLUMN_TITLE, "rows": [],
                   "stats": {}, "missing_names": [], "fx": None,
                   "sources": {}, "error": f"build failed: {error}",
                   "disclaimer": DISCLAIMER, "as_of": time.strftime("%Y-%m-%d")}
    _CACHE.update({"at": time.time(), "payload": payload})
    return payload


def demo_report() -> dict:
    """内置示例数据包（``/api/ah?demo=1``，离线预览模板；与 quant 的 demo 同惯例）。

    数字是**示例**，``demo=True`` 显式标注，绝不冒充实时行情。
    """
    sample = [
        ("工商银行", "601398.SH", "01398.HK", 6.05, 1.20, 5.02, -0.40, 30.90, 2.20),
        ("中国平安", "601318.SH", "02318.HK", 52.10, -0.50, 44.30, 0.30, 4.15, -0.62),
        ("招商银行", "600036.SH", "03968.HK", 38.60, 0.85, 35.10, 0.57, 24.02, 0.31),
        ("中国中免", "601888.SH", "01880.HK", 64.20, 2.10, 55.90, 1.45, 23.63, 1.05),
        ("比亚迪", "002594.SZ", "01211.HK", 98.50, -1.10, 88.20, -0.68, 19.99, -0.44),
    ]
    rows = []
    for name, a_code, h_code, a, a_pct, h, h_pct, premium, delta in sample:
        rows.append({"name": name, "a_code": a_code, "h_code": h_code,
                     "a": a, "a_pct": a_pct, "h": h, "h_pct": h_pct,
                     "h_cny": round(h * 0.92, 3), "premium": premium,
                     "premium_prev": round(premium - delta, 2),
                     "premium_delta": delta})
    return {
        "ok": True, "column": COLUMN_TITLE, "demo": True,
        "as_of": time.strftime("%Y-%m-%d"),
        "rows": rows,
        "stats": {"n": len(rows), "pairs_total": len(PAIRS),
                  "missing": len(PAIRS) - len(rows),
                  "missing_a": 0, "missing_h": len(PAIRS) - len(rows),
                  "missing_both": 0, "median": 24.02, "avg": 20.54,
                  "top": {"name": "工商银行", "premium": 30.90},
                  "bottom": {"name": "比亚迪", "premium": 19.99}},
        "missing_names": [p["name"] for p in PAIRS if p["name"] not in
                          {row["name"] for row in rows}],
        "fx": {"rate": 0.92, "prev": 0.921, "secid": "120.HKDCNYC",
               "label": "港币兑人民币中间价（示例）", "source": SOURCE_FX},
        "sources": {"a": "示例数据（demo）", "h": "示例数据（demo）",
                    "fx": "示例数据（demo）"},
        "error": "", "disclaimer": DISCLAIMER,
    }


def main(argv=None) -> int:
    import argparse
    parser = argparse.ArgumentParser(description="A+H 溢价看板")
    parser.add_argument("--json", action="store_true", help="输出 JSON")
    args = parser.parse_args(argv)
    report = analyze(force=True)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        stats = report.get("stats") or {}
        print(f"{COLUMN_TITLE}：{stats.get('n', 0)}/{stats.get('pairs_total', 0)} 对有行情"
              + (f"，溢价中位 {stats.get('median')}%" if stats.get("median") is not None else "")
              + f"，缺 {stats.get('missing', 0)} 对"
              + (f"；汇率 {report['fx']['label']} {report['fx']['rate']}" if report.get("fx") else "；汇率暂缺"))
        for row in (report.get("rows") or [])[:5]:
            premium = (f"{row['premium']}%" if row["premium"] is not None else "—")
            print(f"  {row['name']}  A {row['a']}  H {row['h']}  溢价 {premium}")
        if report.get("error"):
            print(f"ERR: {report['error']}")
    return 0 if report.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
