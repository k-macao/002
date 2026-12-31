"""金十数据独立栏目数据源（2026-12-13，见 docs/jin10_column.md）。

接入链（全部为金十官方端点，token 只从环境变量读取、绝不回显）：
  1. 金十 MCP 开放平台 ``https://mcp.jin10.com/mcp``
     —— ``J10_TOKEN``（GitHub secret ``j10_token``）Bearer 鉴权，
     ``tools/call list_flash``（入参仅 ``cursor``，每页固定 20 条，SSE 返回）。
  2. 无 token / MCP 失败 → 公开最新快讯 ``https://www.jin10.com/flash_newest.js``
     （无鉴权，50 条，``var newest = [...]``），字段更全（source / important）。
  3. 都失败 → ``{ok: False}`` 如实报错，栏目整段省略（degrade-not-block，永不阻塞推送）。

口径：内容与时间原样透传不改写；链接回指金十原文（fallback 的 detail 链接由
条目 id 构造——与 MCP 返回的同条目 detail URL 完全一致，属数据内生映射）；
空内容条目（VIP 锁定等）直接跳过，不编造标题。
"""
import json
import os
import time
from urllib.request import Request, urlopen

BASE = "https://mcp.jin10.com/mcp"
NEWEST_URL = "https://www.jin10.com/flash_newest.js"
TOKEN_ENV = "J10_TOKEN"
SOURCE = "金十数据"
TIMEOUT = 8.0
MAX_RETRY = 2                       # MCP 网络错重试 1 次（业务错不重试）
CACHE_TTL = 300.0                   # 快讯有时效性：5 分钟（推送 / 页面 / 接口共用）
UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0 Safari/537.36")


# ---------------------------------------------------------------- 网络出口（可注入）
def _http_post_json(url: str, headers: dict, data: dict, timeout: float = TIMEOUT):
    """POST JSON → (status, body_text)；网络错抛异常（调用方兜底）。"""
    req = Request(url, data=json.dumps(data).encode("utf-8"),
                  headers=headers, method="POST")
    with urlopen(req, timeout=timeout) as resp:
        return resp.status, resp.read().decode("utf-8", "replace")


def _http_get_text(url: str, headers: dict, timeout: float = TIMEOUT) -> str:
    req = Request(url, headers=headers, method="GET")
    with urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", "replace")


POST_JSON = _http_post_json          # 测试注入点
GET_TEXT = _http_get_text            # 测试注入点


def _token() -> str:
    return os.environ.get(TOKEN_ENV, "").strip()


# ---------------------------------------------------------------- 解析
def _sse_payload(text: str):
    """SSE 正文 → 最后一条 data: JSON（也容忍直接 JSON 返回）。"""
    payload = None
    for line in (text or "").splitlines():
        if line.startswith("data:"):
            payload = line[5:].strip()
    if payload is not None:
        try:
            return json.loads(payload)
        except ValueError:
            return None
    try:
        return json.loads(text or "")
    except ValueError:
        return None


def _mcp_call(name: str, args: dict) -> dict:
    """一次 MCP 工具调用：initialize → tools/call（无会话态，两次独立 POST）。

    返回 ``{ok, inner, error}``；inner = 工具返回的内层 JSON（含 data/message/status）。
    """
    token = _token()
    if not token:
        return {"ok": False, "inner": None, "error": "no token"}
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
        "Authorization": f"Bearer {token}",
        "User-Agent": UA,
    }
    init = {"jsonrpc": "2.0", "id": 1, "method": "initialize",
            "params": {"protocolVersion": "2025-03-26", "capabilities": {},
                       "clientInfo": {"name": "j10-column", "version": "1.0"}}}
    call = {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
            "params": {"name": name, "arguments": args}}
    last_error = "unknown"
    for attempt in range(MAX_RETRY):
        try:
            status, body = POST_JSON(BASE, headers, init, TIMEOUT)
            if status != 200:
                last_error = f"initialize http {status}"
                continue
            status, body = POST_JSON(BASE, headers, call, TIMEOUT)
        except Exception as exc:                     # 网络层：重试一次
            last_error = f"network: {exc}"
            if attempt < MAX_RETRY - 1:
                time.sleep(0.5)
            continue
        if status != 200:
            return {"ok": False, "inner": None, "error": f"http {status}"}
        obj = _sse_payload(body)
        if not isinstance(obj, dict):
            return {"ok": False, "inner": None, "error": "bad payload"}
        if obj.get("error"):
            err = obj["error"] if isinstance(obj["error"], dict) else {}
            return {"ok": False, "inner": None,
                    "error": str(err.get("message") or obj["error"])}
        result = obj.get("result") or {}
        if result.get("isError"):
            return {"ok": False, "inner": None, "error": "tool isError"}
        blocks = result.get("content") or []
        text = next((b.get("text") for b in blocks
                     if isinstance(b, dict) and b.get("type") == "text"), None)
        if not text:
            return {"ok": False, "inner": None, "error": "empty content"}
        try:
            inner = json.loads(text)
        except ValueError:
            return {"ok": False, "inner": None, "error": "bad tool payload"}
        return {"ok": True, "inner": inner, "error": ""}
    return {"ok": False, "inner": None, "error": last_error}


def _parse_newest(text: str) -> list[dict]:
    """``var newest = [...]`` → 原始条目列表（解析失败 → []）。"""
    raw = (text or "").strip()
    if raw.startswith("var newest"):
        raw = raw.split("=", 1)[1].strip()
    raw = raw.rstrip(";").strip()
    try:
        data = json.loads(raw)
    except ValueError:
        return []
    return data if isinstance(data, list) else []


def _norm_mcp(raw) -> dict | None:
    if not isinstance(raw, dict):
        return None
    content = str(raw.get("content") or "").strip()
    title = str(raw.get("title") or "").strip()
    body = content or title
    if not body:
        return None                                # VIP 锁定等空内容：跳过，不编造
    item = {"time": str(raw.get("time") or "").strip(),
            "content": body,
            "url": str(raw.get("url") or "").strip()}
    if title and content:
        item["title"] = title
    return item


def _norm_newest(raw) -> dict | None:
    if not isinstance(raw, dict):
        return None
    data = raw.get("data") if isinstance(raw.get("data"), dict) else {}
    content = str(data.get("content") or "").strip()
    title = str(data.get("title") or "").strip()
    body = content or title
    if not body:
        return None
    rid = str(raw.get("id") or "").strip()
    # detail 链接 = 数据内生映射：MCP 对同一 id 返回的正是这个 URL（探针实测一致）
    url = f"https://flash.jin10.com/detail/{rid}" if rid else \
        str(data.get("source_link") or "").strip()
    item = {"time": str(raw.get("time") or "").strip(), "content": body, "url": url}
    if title and content:
        item["title"] = title
    if data.get("source"):
        item["source"] = str(data.get("source"))
    if isinstance(raw.get("important"), int):
        item["important"] = raw["important"]
    return item


# ---------------------------------------------------------------- 取数
def _clamp_limit(limit) -> int:
    try:
        return max(1, min(int(limit or 20), 50))
    except (TypeError, ValueError):
        return 20


def flash(limit: int = 20) -> dict:
    """拉取金十快讯：``{ok, source, via, items, n, has_more, as_of, error}``。

    ``via`` = "mcp"（token 走 MCP list_flash）/ "newest"（公开最新快讯兜底）/ ""。
    ``items`` = ``[{time, content, url, title?, source?, important?}]``（时间倒序，
    截断到 ``limit``）；``as_of`` = 最新一条时间。任何失败都返回 ok=False 原文错误。

    ``limit <= 20`` 保持单页语义（与旧调用方 / 测试契约一致）；页面「全量全文」
    传 ``limit=50`` 时按 ``next_cursor`` 续拉，最多 3 页，仍截断到 50 条。
    """
    limit = _clamp_limit(limit)

    # 1) MCP（token 必需）：默认单页；全量档按 next_cursor 续拉。
    if _token():
        items: list[dict] = []
        has_more = False
        mcp_error = "empty items"
        cursor = ""
        max_pages = 1 if limit <= 20 else (limit + 19) // 20
        for _page in range(max_pages):
            args = {"cursor": cursor} if cursor else {}
            call = _mcp_call("list_flash", args)
            if not call["ok"]:
                mcp_error = call["error"]
                break
            inner = call["inner"] if isinstance(call["inner"], dict) else {}
            status = inner.get("status")
            data = inner.get("data") if isinstance(inner.get("data"), dict) else None
            if status != 200 or data is None:
                mcp_error = str(inner.get("message") or f"status {status}")
                break
            raw_items = data.get("items") if isinstance(data.get("items"), list) else []
            page_items = [x for x in (_norm_mcp(i) for i in raw_items) if x]
            if not page_items and not items:
                mcp_error = str(inner.get("message") or "empty items")
                break
            items.extend(page_items)
            has_more = bool(data.get("has_more"))
            next_cursor = str(data.get("next_cursor") or "").strip()
            # 不足一页通常是末页；无游标 / 已够 limit 也停止。
            if (len(items) >= limit or not has_more or not next_cursor
                    or len(raw_items) < 20):
                break
            cursor = next_cursor
        if items:
            return {"ok": True, "source": SOURCE, "via": "mcp",
                    "items": items[:limit], "n": min(len(items), limit),
                    "has_more": bool(has_more or len(items) > limit),
                    "as_of": items[0]["time"], "error": ""}
    else:
        mcp_error = "no token"

    # 2) 公开最新快讯兜底（无鉴权）
    try:
        text = GET_TEXT(NEWEST_URL, {"User-Agent": UA}, TIMEOUT)
    except Exception as exc:
        return {"ok": False, "source": SOURCE, "via": "", "items": [], "n": 0,
                "has_more": False, "as_of": "",
                "error": f"mcp: {mcp_error}; newest: {type(exc).__name__}: {exc}"}
    raw_items = _parse_newest(text)
    items = [x for x in (_norm_newest(i) for i in raw_items) if x]
    if not items:
        return {"ok": False, "source": SOURCE, "via": "", "items": [], "n": 0,
                "has_more": False, "as_of": "",
                "error": f"mcp: {mcp_error}; newest: empty"}
    return {"ok": True, "source": SOURCE, "via": "newest",
            "items": items[:limit], "n": min(len(items), limit),
            "has_more": len(raw_items) > limit,
            "as_of": items[0]["time"], "error": ""}


# ---------------------------------------------------------------- 缓存 + CLI
# 页面「全量全文」与推送摘要使用不同 limit，按档位分别缓存，避免互相覆盖。
_CACHE: dict = {}


def flash_report(limit: int = 20, force: bool = False) -> dict:
    """带缓存的 ``flash()``：结果（含失败）进程内 300s；``force`` 绕过。

    缓存按 ``limit`` 分档（20 条摘要档 / 50 条全量档），同档复用同一对象。
    """
    limit = _clamp_limit(limit)
    now = time.time()
    entry = _CACHE.get(limit)
    if not force and entry and now - entry.get("at", 0.0) < CACHE_TTL:
        return entry.get("report") or {"ok": False, "source": SOURCE, "via": "",
                                       "items": [], "n": 0, "has_more": False,
                                       "as_of": "", "error": "cache empty"}
    try:
        report = flash(limit)
    except Exception as exc:                        # 永不抛异常
        report = {"ok": False, "source": SOURCE, "via": "", "items": [], "n": 0,
                  "has_more": False, "as_of": "",
                  "error": f"{type(exc).__name__}: {exc}"}
    _CACHE[limit] = {"report": report, "at": time.time()}
    return report


def clear_cache() -> None:
    _CACHE.clear()


def main(argv=None) -> int:
    """命令行：``python3 jin10_feeds.py --check [--json]``。"""
    import argparse
    parser = argparse.ArgumentParser(description="金十数据快讯自检")
    parser.add_argument("--check", action="store_true", help="拉一次快讯并报告")
    parser.add_argument("--json", action="store_true", help="输出 JSON")
    args = parser.parse_args(argv)
    if not args.check:
        parser.print_help()
        return 0
    report = flash_report(force=True)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=1))
    else:
        print(f"金十快讯：{'OK' if report['ok'] else 'FAIL'}"
              f" via={report['via'] or '-'} n={report['n']}"
              f" as_of={report['as_of'] or '-'}"
              + (f" error={report['error']}" if report["error"] else ""))
        for item in report["items"][:5]:
            print(f"  [{item['time']}] {item['content'][:60]}")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
