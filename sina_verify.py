"""新浪财经 MCP Builder/Critic/Tester 对抗校验（零第三方、零 LLM）。

对应 alpha-lab Phase2（Builder/Critic/Tester）的确定性实现：

- **Builder** = ``sina_mcp_feeds`` 的生产解析器（被校验方）；
- **Critic**  = 本文件的**独立代码路径**——量价周期、A股分布、美股资金等
  在这里重新实现一遍再与 Builder 输出比对（两套代码同真，改坏任何一边
  即出现差异；不 import Builder 的解析函数）；
- **Tester**  = CLI ``python3 sina_verify.py --fixtures fixtures/sina``：
  逐件真实载荷过两边 + 报告不变式；有差异 → 非零退出。

fixtures 为 2026-12-13 探针（probe/sina-mcp）真实工具载荷 13 件，另含
30 对 A/H 合成回归样本（明确标注 synthetic，非实时行情）。
口径见 docs/sina_column.md；跨轮契约见 docs/sina_playbook.jsonl。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from datetime import date

FIXTURES_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            "fixtures", "sina")

# ------------------------------------------------------------------ Critic：独立重算


def _critic_bucket(day: str, gran: str) -> str:
    """交易日 → 周期桶键（独立实现，与 Builder 同口径、不同代码）。"""
    year, month, dom = (int(x) for x in day.split("-"))
    if gran == "week":
        iso = date(year, month, dom).isocalendar()
        return f"{iso[0]}-W{iso[1]:02d}"
    if gran == "month":
        return f"{year:04d}-{month:02d}"
    return f"{year:04d}-Q{(month - 1) // 3 + 1}"


def _critic_kline(text: str) -> list[dict]:
    """日K载荷 → 升序 [{day, close, volume}]（独立解析，严格 JSON）。"""
    obj = json.loads(text)
    if not isinstance(obj, dict) or obj.get("code") not in (None, 0):
        raise ValueError("kline code != 0")
    data = obj.get("data")
    if not isinstance(data, list) or not data:
        raise ValueError("kline empty")
    bars = []
    for item in data:
        if not isinstance(item, dict):
            continue
        day = str(item.get("day") or "").strip()
        if not day or item.get("close") in (None, ""):
            continue
        volume = item.get("volume")
        bars.append({"day": day,
                     "close": float(item["close"]),
                     "volume": float(volume) if volume not in (None, "") else None})
    bars.sort(key=lambda b: b["day"])
    return bars


def _critic_period(bars: list[dict], gran: str) -> dict | None:
    """升序日K → 单周期量价（独立公式实现，与 Builder 比对）。"""
    if not bars:
        return None
    buckets: list = []
    for bar in bars:
        key = _critic_bucket(bar["day"], gran)
        if buckets and buckets[-1][0] == key:
            buckets[-1][1].append(bar)
        else:
            buckets.append((key, [bar]))
    if len(buckets) < 2:
        return None
    (cur_key, cur), (prev_key, prev) = buckets[-1], buckets[-2]
    prev_close = prev[-1]["close"]
    if not prev_close:
        return None
    pct = (cur[-1]["close"] / prev_close - 1.0) * 100.0
    cur_vol = [b["volume"] for b in cur if b["volume"] is not None]
    prev_vol = [b["volume"] for b in prev if b["volume"] is not None]
    vol_pct = None
    if len(cur_vol) == len(cur) and len(prev_vol) == len(prev) and sum(prev_vol) > 0:
        cur_avg = sum(cur_vol) / len(cur_vol)
        prev_avg = sum(prev_vol) / len(prev_vol)
        vol_pct = (cur_avg / prev_avg - 1.0) * 100.0
    cur_amount = [b["close"] * b["volume"] for b in cur
                  if b["close"] > 0 and b["volume"] is not None]
    prev_amount = [b["close"] * b["volume"] for b in prev
                   if b["close"] > 0 and b["volume"] is not None]
    turnover = None
    if len(cur_amount) == len(cur) and len(prev_amount) == len(prev) and sum(prev_amount) > 0:
        turnover = ((sum(cur_amount) / len(cur_amount))
                    / (sum(prev_amount) / len(prev_amount)) - 1.0) * 100.0
    ratio = None
    if gran == "week" and len(bars) >= 6:
        recent = bars[-6:]
        volumes = [b["volume"] for b in recent]
        if all(v is not None and v >= 0 for v in volumes) and sum(volumes[:-1]) > 0:
            ratio = volumes[-1] / (sum(volumes[:-1]) / 5)
    return {"pct": round(pct, 2),
            "vol_pct": round(vol_pct, 2) if vol_pct is not None else None,
            "turnover_pct": round(turnover, 2) if turnover is not None else None,
            "volume_ratio": round(ratio, 2) if ratio is not None else None,
            "period": cur_key, "prev_period": prev_key,
            "bars": len(cur), "prev_bars": len(prev)}


def _critic_cn_updown(text: str) -> dict:
    """A股分布：11 桶独立解析 + 分档求和（不复用 Builder 代码）。"""
    m = re.search(r'zdp_updown="([^"]+)"', text or "")
    if not m:
        raise ValueError("zdp_updown not found")
    fields = [f.strip() for f in m.group(1).split(",")]
    if len(fields) < 14:
        raise ValueError("fields < 14")
    nums = [int(float(fields[i])) for i in range(2, 13)]
    up, flat, down = sum(nums[:5]), nums[5], sum(nums[6:])
    return {"date": fields[1], "time": fields[-1], "up": up, "flat": flat,
            "down": down, "total": up + flat + down,
            "up_extreme": nums[0], "down_extreme": nums[-1],
            "buckets": [{"label": lab, "n": n} for lab, n in
                        zip(("≥10%", "7-10%", "5-7%", "2-5%", "0-2%", "平",
                             "0~-2%", "-2~-5%", "-5~-7%", "-7~-10%", "≤-10%"),
                            nums)]}


def _critic_us_flow(text: str) -> dict:
    """美股资金：净流入 = Σin − Σout 独立重算（末行汇总）。"""
    obj = json.loads(text)
    holder = obj.get("result") if isinstance(obj.get("result"), dict) else obj
    data = holder.get("data") if isinstance(holder, dict) else None
    if not isinstance(data, list) or not data:
        raise ValueError("us flow empty")
    last = data[-1]
    net = sum(float(last[f"r{i}_in"]) for i in range(4)) \
        - sum(float(last[f"r{i}_out"]) for i in range(4))
    trans = last.get("transcnt")
    return {"date": str(last.get("date") or ""), "amount": float(last["amount"]),
            "net": net,
            "transcnt": int(float(trans)) if trans else None}


def _critic_hot(text: str, top: int = 5) -> list[dict]:
    """热榜独立解析：top N，name 必填。"""
    obj = json.loads(text)
    holder = obj.get("result") if isinstance(obj.get("result"), dict) else obj
    data = holder.get("data") if isinstance(holder, dict) else None
    if not isinstance(data, list):
        raise ValueError("hot not list")
    rows = []
    for item in data[:top]:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        if not name:
            continue
        rows.append(item)
    return rows


# ------------------------------------------------------------------ 不变式（报告级）


def critic_report(report: dict) -> list[str]:
    """报告不变式检查 → findings（空 = 通过）。"""
    findings: list[str] = []
    if not isinstance(report, dict):
        return ["report not dict"]
    errors = report.get("errors") or {}
    known = {"cn_breadth", "us_breadth", "hk_hot", "cn_hot", "events",
             "rating", "us_flow", "ah_vp"}
    for key in errors:
        if key not in known:
            findings.append(f"unknown error key: {key}")
    # n = 现存组数
    present = [k for k in known if k in report]
    if report.get("ok") and report.get("n") != len(present):
        findings.append(f"n={report.get('n')} != present {len(present)}")
    # health.degraded 与 errors 同集合
    health = report.get("health") or {}
    if set(health.get("degraded") or []) != set(errors):
        findings.append("health.degraded != errors keys")
    # display_config 覆盖全部组
    disp = report.get("display_config") or {}
    for key in known:
        if key not in disp:
            findings.append(f"display_config missing {key}")
    if "periods" not in disp or "sides" not in disp:
        findings.append("display_config missing periods/sides")
    # A股分布自洽
    cn = report.get("cn_breadth")
    if isinstance(cn, dict):
        if cn["up"] + cn["flat"] + cn["down"] != cn["total"]:
            findings.append("cn up+flat+down != total")
        buckets = cn.get("buckets") or []
        if len(buckets) != 11:
            findings.append(f"cn buckets={len(buckets)} != 11")
        else:
            if sum(b["n"] for b in buckets[:5]) != cn["up"]:
                findings.append("cn up != sum(first 5 buckets)")
            if buckets[0]["n"] != cn["up_extreme"] or \
                    buckets[-1]["n"] != cn["down_extreme"]:
                findings.append("cn extreme mismatch")
    # 美股分布非负
    us = report.get("us_breadth")
    if isinstance(us, dict):
        for k in ("rise", "ping", "fall", "up_extreme", "down_extreme"):
            if us.get(k, -1) < 0:
                findings.append(f"us {k} negative")
    # 量价：周期与数值域
    ah = report.get("ah_vp")
    if isinstance(ah, dict):
        for pair in ah.get("pairs") or []:
            for side in ("a", "h"):
                data = pair.get(side)
                if data is None:
                    continue
                for gran in ("week", "month", "quarter"):
                    metric = data.get(gran)
                    if metric is None:
                        continue
                    pct, vol = metric.get("pct"), metric.get("vol_pct")
                    if not isinstance(pct, (int, float)) or abs(pct) > 10000:
                        findings.append(f"ah pct out of range: "
                                        f"{pair.get('name')}.{side}.{gran}")
                    if vol is not None and (not isinstance(vol, (int, float))
                                            or abs(vol) > 10000):
                        findings.append(f"ah vol_pct out of range: "
                                        f"{pair.get('name')}.{side}.{gran}")
                    turnover = metric.get("turnover_pct")
                    if turnover is not None and (
                            not isinstance(turnover, (int, float))
                            or abs(turnover) > 10000):
                        findings.append(f"ah turnover_pct out of range: "
                                        f"{pair.get('name')}.{side}.{gran}")
                    ratio = metric.get("volume_ratio")
                    if ratio is not None and (
                            not isinstance(ratio, (int, float))
                            or ratio < 0 or ratio > 10000):
                        findings.append(f"ah volume_ratio out of range: "
                                        f"{pair.get('name')}.{side}.{gran}")
                    if metric.get("bars", 0) < 1:
                        findings.append("ah bars < 1")
    return findings


# ------------------------------------------------------------------ Tester：fixtures 对抗


def _load(name: str) -> str:
    """读 fixture；probe 存档带 ``# tool=... args=...`` 溯源头（args 契约
    证据），解析前剥掉——载荷本体逐字节保留。"""
    with open(os.path.join(FIXTURES_DIR, name), encoding="utf-8") as fh:
        text = fh.read()
    lines = text.splitlines()
    while lines and lines[0].lstrip().startswith("#"):
        lines.pop(0)
    return "\n".join(lines)


def critic_fixtures() -> list[str]:
    """13 件真实载荷 + 30 对合成样本：Builder 与独立 Critic 双路径。"""
    import sina_mcp_feeds as builder   # 延迟 import：CLI 帮助可无依赖
    findings: list[str] = []

    def eq(tag: str, got, want, tol: float = 1e-9):
        if isinstance(want, float) and isinstance(got, (int, float)):
            if abs(got - want) > tol:
                findings.append(f"{tag}: builder={got} critic={want}")
        elif got != want:
            findings.append(f"{tag}: builder={got!r} critic={want!r}")

    # --- A股分布
    try:
        text = _load("sina_mcp_cn_updown.txt")
        b = builder._group_cn_breadth(text)
        c = _critic_cn_updown(text)
        for k in ("date", "time", "up", "flat", "down", "total",
                  "up_extreme", "down_extreme"):
            eq(f"cn_updown.{k}", b.get(k), c.get(k))
        eq("cn_updown.buckets", b.get("buckets"), c.get("buckets"))
    except Exception as exc:
        findings.append(f"cn_updown: {type(exc).__name__}: {exc}")
    # --- 美股分布
    try:
        text = _load("sina_mcp_us_updown.txt")
        b = builder._group_us_breadth(text)
        obj = json.loads(text)
        holder = obj.get("result") if isinstance(obj.get("result"), dict) else obj
        data = holder.get("data") or {}
        for k in ("rise", "ping", "fall"):
            eq(f"us_updown.{k}", b.get(k), int(float(data.get(k))))
        eq("us_updown.up_extreme", b.get("up_extreme"),
           int(float(data.get("up_10") or 0)))
        eq("us_updown.down_extreme", b.get("down_extreme"),
           int(float(data.get("down_10") or 0)))
    except Exception as exc:
        findings.append(f"us_updown: {type(exc).__name__}: {exc}")
    # --- 热榜（港股带 pct / A股带 pv）
    for name, key_pct in (("sina_mcp_hk_hot.txt", True),
                          ("sina_mcp_global_hot.txt", False)):
        try:
            text = _load(name)
            b = builder._group_hot(text, key_pct=key_pct)
            c = _critic_hot(text)
            if len(b) != min(len(c), builder.TOP_N):
                findings.append(f"{name}: rows {len(b)} vs critic {len(c)}")
            for i, (br, cr) in enumerate(zip(b, c)):
                eq(f"{name}[{i}].name", br.get("name"),
                   str(cr.get("name") or "").strip())
                if key_pct:
                    pct = cr.get("percent")
                    eq(f"{name}[{i}].pct", br.get("pct"),
                       round(float(pct), 2) if pct not in (None, "") else None)
                else:
                    pv = cr.get("pv")
                    eq(f"{name}[{i}].pv", br.get("pv"),
                       int(float(pv)) if pv not in (None, "") else None)
        except Exception as exc:
            findings.append(f"{name}: {type(exc).__name__}: {exc}")
    # --- 重大事项
    try:
        text = _load("sina_mcp_major_events.txt")
        b = builder._group_events(text)
        obj = json.loads(text)
        holder = obj.get("result") if isinstance(obj.get("result"), dict) else obj
        latest = (holder.get("data") or [])[0]
        eq("events.date", b.get("date"), str(latest.get("date") or ""))
        want_names = [str(i.get("name") or "").strip()
                      for i in (latest.get("value") or [])[:3]
                      if isinstance(i, dict)
                      and str(i.get("name") or "").strip()]
        eq("events.names", [i["name"] for i in b["items"]], want_names)
    except Exception as exc:
        findings.append(f"events: {type(exc).__name__}: {exc}")
    # --- 信披考评
    try:
        text = _load("sina_mcp_disclosure.txt")
        b = builder._group_rating(text)
        obj = json.loads(text)
        data = obj.get("data") or []
        eq("rating.years", [y["year"] for y in b["years"]],
           [str(i.get("year_span") or "").strip() for i in data[:3]
            if isinstance(i, dict)])
        eq("rating.levels", [y["level"] for y in b["years"]],
           [str(i.get("level") or "").strip() for i in data[:3]
            if isinstance(i, dict)])
    except Exception as exc:
        findings.append(f"rating: {type(exc).__name__}: {exc}")
    # --- 美股资金（净流入独立重算）
    try:
        text = _load("sina_mcp_us_moneyflow.txt")
        b = builder._group_us_flow(text)
        c = _critic_us_flow(text)
        eq("us_flow.date", b.get("date"), c.get("date"))
        eq("us_flow.amount", b.get("amount"), c.get("amount"), tol=1e-6)
        eq("us_flow.net", b.get("net"), c.get("net"), tol=1e-6)
        eq("us_flow.transcnt", b.get("transcnt"), c.get("transcnt"))
    except Exception as exc:
        findings.append(f"us_flow: {type(exc).__name__}: {exc}")
    # --- 日K × 6：bars + 周/月/季双路径
    kline_files = ["sina_mcp_kline_cn.txt", "sina_mcp_kline_hk.txt",
                   "sina_mcp_kline_cn_601939.txt", "sina_mcp_kline_hk_00939.txt",
                   "sina_mcp_kline_cn_601988.txt", "sina_mcp_kline_hk_03988.txt"]
    for name in kline_files:
        try:
            text = _load(name)
            b_bars = builder._parse_kline(text)
            c_bars = _critic_kline(text)
            if len(b_bars) != len(c_bars):
                findings.append(f"{name}: bars {len(b_bars)} vs "
                                f"critic {len(c_bars)}")
                continue
            for i, (bb, cb) in enumerate(zip(b_bars, c_bars)):
                if bb["day"] != cb["day"] or abs(bb["close"] - cb["close"]) > 1e-9 \
                        or (bb["volume"] is None) != (cb["volume"] is None) \
                        or (bb["volume"] is not None and cb["volume"] is not None
                            and abs(bb["volume"] - cb["volume"]) > 1e-9):
                    findings.append(f"{name}: bar[{i}] mismatch "
                                    f"{bb} vs {cb}")
                    break
            for gran in ("week", "month", "quarter"):
                bm = builder._period_metric(b_bars, gran)
                cm = _critic_period(c_bars, gran)
                if (bm is None) != (cm is None):
                    findings.append(f"{name}.{gran}: None mismatch "
                                    f"builder={bm} critic={cm}")
                    continue
                if bm is None:
                    continue
                for k in ("pct", "vol_pct", "turnover_pct", "volume_ratio",
                          "period", "prev_period", "bars", "prev_bars"):
                    eq(f"{name}.{gran}.{k}", bm.get(k), cm.get(k), tol=1e-9)
        except Exception as exc:
            findings.append(f"{name}: {type(exc).__name__}: {exc}")
    # --- 合成全量 30 对：保留旧真实 fixture，同时覆盖目录全部 A/H 双侧。
    try:
        import ah_pairs
        synthetic = json.loads(_load("ah_30_synthetic.json"))
        if synthetic.get("synthetic") is not True:
            findings.append("synthetic: missing explicit marker")
        rows = synthetic.get("pairs") or []
        eq("synthetic.names", [p.get("name") for p in rows], [p["name"] for p in ah_pairs.PAIRS])
        for pair in rows:
            for side in ("a", "h"):
                data = pair.get(side) or {}
                text = json.dumps({"code": 0, "data": data.get("bars") or []})
                b = builder._parse_kline(text)
                c = _critic_kline(text)
                eq(f"synthetic.{pair.get('name')}.{side}.bars", b, c)
                for gran in ("week", "month", "quarter"):
                    eq(f"synthetic.{pair.get('name')}.{side}.{gran}",
                       builder._period_metric(b, gran), _critic_period(c, gran))
    except Exception as exc:
        findings.append(f"synthetic: {type(exc).__name__}: {exc}")
    return findings


# ------------------------------------------------------------------ CLI


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="新浪 MCP Builder/Critic 对抗校验（fixtures + 报告不变式）")
    parser.add_argument("--fixtures", action="store_true",
                        default=True, help="跑 13 件真实载荷及 30 对合成样本（默认）")
    parser.add_argument("--no-fixtures", action="store_true",
                        help="只跑报告不变式")
    parser.add_argument("--report", help="overview JSON 文件路径：跑不变式")
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args(argv)
    findings: list[str] = []
    if not args.no_fixtures:
        findings += critic_fixtures()
    if args.report:
        with open(args.report, encoding="utf-8") as fh:
            findings += critic_report(json.load(fh))
    if findings:
        for line in findings:
            print(f"[critic] {line}", file=sys.stderr)
        print(f"CRITIC FAIL: {len(findings)} findings", file=sys.stderr)
        return 1
    if not args.quiet:
        print("CRITIC OK：fixtures 双路径一致"
              + (" + 报告不变式通过" if args.report else ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
