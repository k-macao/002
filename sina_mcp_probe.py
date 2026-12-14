#!/usr/bin/env python3
"""新浪财经 MCP 探针（2026-12-13）——确认 sina_token 对应的 MCP 接入与红圈工具契约。

背景：hq.sinajs 公开端点不校验 token（见 sina_probe）；官方文档
（github.com/sinafinance/mcpserver）表明 token 用于新浪财经 MCP：
  - Streamable HTTP：https://mcp.finance.sina.com.cn/mcp-http
  - 鉴权：header ``X-Auth-Token: <TOKEN>``（或 query ``?token=``）——与金十的
    Authorization Bearer 字段名不同，两种都探。
本探针做四件事（结果落 probe/sina-mcp 分支）：
  1. initialize → 记录状态 / 是否回 ``mcp-session-id`` / 正文形态（JSON or SSE）
  2. tools/list → 全量工具名 + inputSchema（定位红圈工具的准确名与必填参数）
  3. 对 7 个红圈工具逐一 tools/call（按 schema 填参；示例代码取自描述）
  4. 汇总 ``sina_mcp_out.txt`` + 每工具原始返回 ``sina_mcp_<name>.txt``

安全：token 只经 env 注入，任何输出不打印 token 值。
"""
import json
import os
import re
import sys
import time
import urllib.error
from urllib.request import Request, urlopen

ENDPOINTS = [
    ("mcp_http", "https://mcp.finance.sina.com.cn/mcp-http"),
    ("mcp_http_insecure", "http://mcp.finance.sina.com.cn/mcp-http"),
]
TOKEN_ENV = "SINA_TOKEN"
TIMEOUT = 30.0
UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0 Safari/537.36")

# 红圈 7 工具：(标签, 描述匹配关键词[], 无码时跳过说明, 兜底参数序列)
# 参数在 tools/list 后按 schema 精确填充；这里给兜底尝试序列。
TARGETS = [
    ("cn_updown", ["涨跌分布", "A股全市场"], [{}]),
    ("us_updown", ["美股市场涨跌分布"], [{}]),
    ("hk_hot", ["港股热度榜"], [{}, {"pageIndex": "1", "pageSize": "8"}]),
    # type 必填且取值 d(天级)/h(小时级)——二轮修正（传 1 得空数据）
    ("global_hot", ["股票热搜榜"],
     [{"type": "d", "num": "10"}, {"type": "h", "num": "10"},
      {"type": "d"}, {"type": "h"}]),
    # schema required=[market, symbols, pageSize]（字符串）；symbols 空 = 全市场
    ("major_events", ["重大事项"],
     [{"market": "0", "symbols": "", "pageSize": "10"},
      {"market": "0", "symbols": ""}, {"market": 0, "code": "sz000002"}]),
    # 二轮修正：必填字段名是 symbol（传 code 被 Go 校验拒绝）
    ("disclosure", ["考评", "信披"],
     [{"symbol": "sz000002", "page": "1", "num": "5"},
      {"symbol": "sz000002"}, {"symbol": "600519"}]),
    # 二轮修正：必填字段名是 symbol
    ("us_moneyflow", ["美股", "资金"],
     [{"symbol": "AAPL"}, {"symbol": "TSLA"}, {"symbol": "NVDA"}]),
    # 三轮（A+H 量价）：日K工具实测——num=140（约两季度）能否一次取回、
    # 字段名与排序；A/H 两侧各一探（对子宇宙复用 ah_pairs.PAIRS 的 tx/h 代码）
    ("kline_cn", ["全市场股票日K"],
     [{"market": "cn", "symbol": "sh601398", "num": "140", "fq_type": "qfq"},
      {"market": "cn", "symbol": "sh601398", "num": "140"}]),
    ("kline_hk", ["全市场股票日K"],
     [{"market": "hk", "symbol": "01398", "num": "140", "fq_type": "qfq"},
      {"market": "hk", "symbol": "01398", "num": "140"}]),
    # A+H 量价另两对（ah_pairs.PAIRS 第 2/3 对）
    ("kline_cn_601988", ["全市场股票日K"],
     [{"market": "cn", "symbol": "sh601988", "num": "140", "fq_type": "qfq"}]),
    ("kline_hk_03988", ["全市场股票日K"],
     [{"market": "hk", "symbol": "03988", "num": "140", "fq_type": "qfq"}]),
    ("kline_cn_601939", ["全市场股票日K"],
     [{"market": "cn", "symbol": "sh601939", "num": "140", "fq_type": "qfq"}]),
    ("kline_hk_00939", ["全市场股票日K"],
     [{"market": "hk", "symbol": "00939", "num": "140", "fq_type": "qfq"}]),
]


def post(url, payload, headers, timeout=TIMEOUT):
    req = Request(url, data=json.dumps(payload).encode("utf-8"),
                  headers=headers, method="POST")
    try:
        with urlopen(req, timeout=timeout) as resp:
            return resp.status, dict(resp.headers), resp.read().decode(
                "utf-8", "replace")
    except urllib.error.HTTPError as exc:
        return exc.code, dict(exc.headers or {}), exc.read().decode(
            "utf-8", "replace")


def sse_payload(text):
    """SSE → 最后一条 data: JSON；否则直接 JSON。"""
    last = None
    for line in (text or "").splitlines():
        if line.startswith("data:"):
            last = line[5:].strip()
    if last is not None:
        try:
            return json.loads(last)
        except ValueError:
            return None
    try:
        return json.loads(text or "")
    except ValueError:
        return None


def main():
    # Phase3 知识累积：先读 playbook（已确认契约）再打点——新发现若不在
    # playbook 内，结束时输出 playbook_additions 供人工合并 jsonl。
    try:
        import sina_adapter
        entries = sina_adapter.load_playbook()
        covered = sina_adapter.playbook_covered_groups()
        print(f"PROBE:playbook entries={len(entries)} "
              f"covered={','.join(sorted(covered)) or '-'}")
    except Exception as exc:
        print(f"PROBE:playbook read failed: {exc}")
        entries, covered = [], set()
    token = os.environ.get(TOKEN_ENV, "").strip()
    print(f"PROBE:env token_present={bool(token)} len={len(token)}")
    if not token:
        print("PROBE:FATAL no SINA_TOKEN")
        return 1

    tools_out = []
    lines = []
    session_id = None
    chosen = None

    # ---- 1) initialize + 2) tools/list（对候选端点逐一尝试）----
    for tag, url in ENDPOINTS:
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "X-Auth-Token": token,
            "User-Agent": UA,
        }
        init = {"jsonrpc": "2.0", "id": 1, "method": "initialize",
                "params": {"protocolVersion": "2024-11-05",
                           "capabilities": {},
                           "clientInfo": {"name": "sina-mcp-probe",
                                          "version": "1.0"}}}
        st, rh, body = post(url, init, headers)
        sid = rh.get("mcp-session-id") or rh.get("Mcp-Session-Id")
        print(f"PROBE:init[{tag}] status={st} session={bool(sid)} "
              f"ctype={rh.get('Content-Type','')} len={len(body)}")
        lines.append(f"== init[{tag}] {url} status={st} session={sid} ==")
        lines.append(body[:1200])
        if st != 200:
            continue
        session_id = sid
        if session_id:
            headers["Mcp-Session-Id"] = session_id
        # initialized 通知（部分服务要求）
        note = {"jsonrpc": "2.0", "method": "notifications/initialized"}
        post(url, note, headers)
        st2, rh2, body2 = post(url, {"jsonrpc": "2.0", "id": 2,
                                     "method": "tools/list", "params": {}},
                               headers)
        print(f"PROBE:tools[{tag}] status={st2} len={len(body2)}")
        obj = sse_payload(body2)
        if isinstance(obj, dict) and isinstance(obj.get("result"), dict):
            chosen = (tag, url, headers)
            tools_out = obj["result"].get("tools") or []
            print(f"PROBE:tools count={len(tools_out)}")
            break
        lines.append(f"tools/list[{tag}] failed: {body2[:600]}")

    if not chosen:
        print("PROBE:FATAL no endpoint answered tools/list")
        with open("sina_mcp_out.txt", "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
        return 1

    tag, url, headers = chosen

    # 工具清单落盘（名 + 描述 + schema 摘要）
    with open("sina_mcp_tools.txt", "w", encoding="utf-8") as f:
        for t in tools_out:
            f.write(json.dumps(
                {"name": t.get("name"), "description": (t.get("description") or "")[:400],
                 "inputSchema": t.get("inputSchema")}, ensure_ascii=False) + "\n")
    print(f"PROBE:tools saved {len(tools_out)} -> sina_mcp_tools.txt")

    # ---- 3) 红圈工具：按描述关键词定位准确名 ----
    summary = [f"PROBE:endpoint[{tag}] {url} session={bool(session_id)}",
               f"PROBE:tools_total={len(tools_out)}"]
    req_id = 10
    for label, keys, arg_trials in TARGETS:
        match = None
        for t in tools_out:
            desc = (t.get("description") or "") + (t.get("name") or "")
            if all(k in desc for k in keys):
                match = t
                break
        if match is None:                       # 放宽：任一关键词命中
            for t in tools_out:
                desc = (t.get("description") or "") + (t.get("name") or "")
                if any(k in desc for k in keys):
                    match = t
                    break
        if match is None:
            summary.append(f"TARGET:{label} NOT_FOUND keys={keys}")
            print(f"PROBE:{label} NOT_FOUND")
            continue
        name = match.get("name")
        # 从描述提取示例代码
        desc = match.get("description") or ""
        example = re.search(r"\b(?:sz|sh)\d{6}\b", desc)
        trials = list(arg_trials)
        if example and example.group(0) not in json.dumps(trials,
                                                          ensure_ascii=False):
            trials.append({k: example.group(0)
                           for k in ("code", "symbol") } )
        ok = False
        last_err = ""
        fallback_text = None
        fallback_args = None

        def _good(text):
            """业务错 / 空列表 → 不算成功（非 JSON 如 var hq_str 视为有效）。"""
            try:
                obj = json.loads(text)
            except ValueError:
                return True
            if not isinstance(obj, dict):
                return True
            status = obj.get("status")
            if isinstance(status, dict) and status.get("code") not in (None, 0):
                return False
            holder = obj.get("result") if isinstance(obj.get("result"), dict) \
                else obj
            data = holder.get("data") if isinstance(holder, dict) else None
            if isinstance(data, (list, dict)) and not data:
                return False
            return True

        for args in trials:
            req_id += 1
            st, rh, body = post(url, {"jsonrpc": "2.0", "id": req_id,
                                      "method": "tools/call",
                                      "params": {"name": name,
                                                 "arguments": args}},
                                headers)
            obj = sse_payload(body)
            text = None
            if isinstance(obj, dict):
                if obj.get("error"):
                    last_err = f"rpc {obj['error'].get('message')}"
                    continue
                result = obj.get("result") or {}
                if result.get("isError"):
                    blocks = result.get("content") or []
                    text = next((b.get("text") for b in blocks
                                 if isinstance(b, dict)), None)
                    last_err = f"isError {str(text)[:160]}"
                    continue
                blocks = result.get("content") or []
                text = next((b.get("text") for b in blocks
                             if isinstance(b, dict) and b.get("type") == "text"),
                            None)
                if text is None:
                    last_err = "empty content"
                    continue
                fallback_text, fallback_args = text, args
                if not _good(text):
                    last_err = f"bad data: {text[:160]}"
                    continue
                with open(f"sina_mcp_{label}.txt", "w", encoding="utf-8") as f:
                    f.write(f"# tool={name} args={json.dumps(args, ensure_ascii=False)}\n")
                    f.write(text)
                summary.append(f"TARGET:{label} OK tool={name} "
                               f"args={json.dumps(args, ensure_ascii=False)} "
                               f"len={len(text)}")
                print(f"PROBE:{label} OK tool={name} len={len(text)}")
                ok = True
                break
            else:
                last_err = f"http {st}: {body[:160]}"
        if not ok:
            if fallback_text is not None:       # 保存最后一组（含空/错）供诊断
                with open(f"sina_mcp_{label}.txt", "w", encoding="utf-8") as f:
                    f.write(f"# tool={name} args="
                            f"{json.dumps(fallback_args, ensure_ascii=False)}\n")
                    f.write(fallback_text)
            summary.append(f"TARGET:{label} FAIL tool={name} err={last_err}")
            print(f"PROBE:{label} FAIL tool={name} err={last_err}")
        time.sleep(0.3)

    with open("sina_mcp_out.txt", "w", encoding="utf-8") as f:
        f.write("\n".join(summary + ["", "==== init/tools raw ===="]
                          + lines) + "\n")
    print("PROBE:done")
    return 0


if __name__ == "__main__":
    sys.exit(main())
