"""金十数据接口探针（一次性诊断，跑在 GitHub Actions，token 来自 secrets.j10_token）。

目的：在真实出网环境里确认 j10_token 对应哪种接入方式，并把返回结构打进日志。
候选（按可能性排序）：
  A. 金十 MCP 开放平台 https://mcp.jin10.com/mcp （Authorization: Bearer <token>）
  B. 公开快讯接口 https://flash-api.jin10.com/get_flash_list （x-app-id，无 token）
  C. 公开最新快讯 https://www.jin10.com/flash_newest.js （无鉴权，50 条）

输出：每步一行 `PROBE:<name> ...` + 截断后的响应体；绝不打印 token 本体。
"""
import json
import os
import ssl
import urllib.error
import urllib.request

TOKEN = os.environ.get("J10_TOKEN", "").strip()
CTX = ssl.create_default_context()
UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0 Safari/537.36")


def _req(url, *, data=None, headers=None, timeout=12, method=None):
    """返回 (status, response_headers_dict, body_text)；网络错返回 (-1, {}, 错误文本)。"""
    body = None if data is None else json.dumps(data).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers=headers or {}, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=CTX) as resp:
            return (resp.status, dict(resp.headers),
                    resp.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as exc:
        try:
            text = exc.read().decode("utf-8", "replace")
        except Exception:
            text = ""
        return (exc.code, dict(exc.headers or {}), text)
    except Exception as exc:                     # 网络层错误如实打印
        return (-1, {}, f"{type(exc).__name__}: {exc}")


def _cut(text, limit=2600):
    text = text or ""
    return text if len(text) <= limit else text[:limit] + f"...<{len(text)} chars total>"


def _sse_json(text):
    """SSE 正文 → 最后一条 data: JSON（MCP streamable HTTP 常见返回）。"""
    payloads = []
    for line in (text or "").splitlines():
        if line.startswith("data:"):
            payloads.append(line[5:].strip())
    for raw in reversed(payloads):
        try:
            return json.loads(raw)
        except Exception:
            continue
    try:
        return json.loads(text)
    except Exception:
        return None


def probe(name, url, **kwargs):
    status, headers, body = _req(url, **kwargs)
    ctype = headers.get("Content-Type") or headers.get("content-type") or ""
    session = headers.get("Mcp-Session-Id") or headers.get("mcp-session-id") or ""
    print(f"PROBE:{name} status={status} ctype={ctype} "
          f"session={session[:12] + '…' if session else '-'}", flush=True)
    print(f"PROBE:{name} body={_cut(body)}", flush=True)
    return status, headers, body


def _save(name, text):
    with open(name, "w", encoding="utf-8") as fh:
        fh.write(text or "")
    print(f"PROBE:save {name} bytes={len(text or '')}", flush=True)


def main():
    print(f"PROBE:env token_present={bool(TOKEN)} len={len(TOKEN)}", flush=True)

    # ── A. MCP 开放平台 ─────────────────────────────────────────────
    mcp_headers = {
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
        "User-Agent": UA,
    }
    if TOKEN:
        mcp_headers["Authorization"] = f"Bearer {TOKEN}"

    init_body = {
        "jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {
            "protocolVersion": "2025-03-26",
            "capabilities": {},
            "clientInfo": {"name": "repo-probe", "version": "0.1"},
        },
    }
    status, headers, body = probe("mcp.initialize", "https://mcp.jin10.com/mcp",
                                  data=init_body, headers=mcp_headers)
    session = (headers.get("Mcp-Session-Id") or headers.get("mcp-session-id") or "").strip()
    if status == 200:
        rpc_headers = dict(mcp_headers)
        if session:
            rpc_headers["Mcp-Session-Id"] = session
        # initialized 通知（部分服务端要求，失败不致命）
        _req("https://mcp.jin10.com/mcp",
             data={"jsonrpc": "2.0", "method": "notifications/initialized"},
             headers=rpc_headers)
        # 工具清单（全量落盘，提取 list_flash 的 inputSchema）
        _, _, tl_body = probe("mcp.tools_list", "https://mcp.jin10.com/mcp",
                              data={"jsonrpc": "2.0", "id": 2, "method": "tools/list",
                                    "params": {}},
                              headers=rpc_headers)
        _save("jin10_probe_tools.txt", tl_body)
        # list_flash：空参 / limit 变体（schema 为准，全量落盘）
        for tag, args in (("empty", {}), ("limit30", {"limit": 30}),
                          ("count30", {"count": 30})):
            _, _, fl_body = probe(f"mcp.list_flash.{tag}", "https://mcp.jin10.com/mcp",
                                  data={"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                                        "params": {"name": "list_flash", "arguments": args}},
                                  headers=rpc_headers)
            _save(f"jin10_probe_flash_{tag}.txt", fl_body)
    elif not TOKEN:
        print("PROBE:env 无 J10_TOKEN——MCP Bearer 探测跳过鉴权路径", flush=True)

    # ── B. flash-api（公开 x-app-id，带 vip=1）─────────────────────
    for app_id in ("bV2RRTlTMDhUbWd1eEtI", "SO1EJGmNgCtmpcPF"):
        probe(f"flash_api.{app_id[:6]}",
              "https://flash-api.jin10.com/get_flash_list?channel=-8200&vip=1",
              headers={"x-app-id": app_id, "x-version": "1.0.0", "User-Agent": UA})

    # ── C. 无鉴权最新快讯 ───────────────────────────────────────────
    probe("flash_newest", "https://www.jin10.com/flash_newest.js",
          headers={"User-Agent": UA})

    # ── D. token 直接当 Bearer 打 flash-api（兜底尝试）──────────────
    if TOKEN:
        probe("flash_api.bearer",
              "https://flash-api.jin10.com/get_flash_list?channel=-8200&vip=1",
              headers={"Authorization": f"Bearer {TOKEN}",
                       "x-version": "1.0.0", "User-Agent": UA})
    print("PROBE:done", flush=True)


if __name__ == "__main__":
    main()
