#!/usr/bin/env python3
"""AlphaPilot 官方 MCP 数据接入（A/H 日K 兜底；零第三方依赖）。

官方数据目录：https://www.alphapilot.tech/zh-CN/data
官方插件：https://github.com/AlphaPilotHQ/alphapilot-plugin
远程 MCP：https://api.alphapilot.tech/mcp（OAuth，无静态 API Key）。

配置 ALPHAPILOT_ACCESS_TOKEN，或 ALPHAPILOT_REFRESH_TOKEN +
ALPHAPILOT_CLIENT_ID（若 OAuth 客户端需要密钥，再配 ALPHAPILOT_CLIENT_SECRET）。
不在日志或接口中回显凭据。工具名通过 MCP tools/list 动态发现；可用
ALPHAPILOT_DATA_TOOL/ALPHAPILOT_CODE_TOOL 显式指定。行情主源仍是新浪。
"""
from __future__ import annotations

import csv
import io
import json
import math
import os
import re
import threading
import time
from datetime import date, datetime, timedelta
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import ah_beginner

SOURCE = "AlphaPilot"
DATA_URL = "https://www.alphapilot.tech/zh-CN/data"
AUTH_URL = "https://www.alphapilot.tech/zh-CN/agent-setup"
MCP_URL = "https://api.alphapilot.tech/mcp"
TOKEN_URL = "https://api.alphapilot.tech/token"
PROTOCOL = "2025-03-26"
TIMEOUT = 30.0
MARKER = "ALPHAPILOT_AH_JSON"
POST_JSON = None  # 注入点：(url, headers, payload, timeout) -> (status, headers, body)
POST_FORM = None  # 注入点：(url, headers, encoded_body, timeout) -> (status, headers, body)


def _env(name: str) -> str:
    return os.environ.get(name, "").strip()


def _endpoint() -> str:
    return _env("ALPHAPILOT_MCP_URL") or MCP_URL


def _timeout() -> float:
    try:
        return max(1.0, float(_env("ALPHAPILOT_TIMEOUT") or TIMEOUT))
    except ValueError:
        return TIMEOUT


def enabled() -> bool:
    return _env("ALPHAPILOT").lower() not in ("0", "false", "off", "no")


def is_configured() -> bool:
    return bool(_env("ALPHAPILOT_ACCESS_TOKEN") or
                (_env("ALPHAPILOT_REFRESH_TOKEN") and _env("ALPHAPILOT_CLIENT_ID")))


def status() -> dict:
    return {"source": SOURCE, "enabled": enabled(), "configured": is_configured(),
            "ok": False, "checked": False, "endpoint": _endpoint(), "docs": DATA_URL, "auth_url": AUTH_URL,
            "datasets": {"a": "kline/1d/cn", "h": "kline/1d/hk"},
            "auth": "oauth", "error": "disabled" if not enabled() else ("" if is_configured() else
            "not configured: OAuth authorization required")}


def canonical_symbol(symbol, market: str = "") -> str:
    """AlphaPilot 官方代码口径：A 000002.SZ；H 通常为四位，如 1398.HK / 0939.HK。"""
    value = str(symbol or "").strip().upper()
    if value.startswith(("SH", "SZ")) and value[2:].isdigit():
        return f"{value[2:]}.{value[:2]}"
    if value.startswith(("SH.", "SZ.")):
        return f"{value[3:]}.{value[:2]}"
    if value.endswith(".HK") or market.lower() == "hk":
        value = value.removesuffix(".HK")
        if value.isdigit():
            if len(value) > 4 and value.startswith("0"):
                value = value[1:]
            if len(value) < 4:
                value = value.zfill(4)
        return value + ".HK" if value else ""
    if value.endswith((".SH", ".SZ")):
        return value
    if value.isdigit() and market.lower() == "cn":
        return value + (".SH" if value.startswith(("6", "9", "5")) else ".SZ")
    return value


def _safe_error(error, extra="") -> str:
    text = str(error)
    secrets = [_env(name) for name in ("ALPHAPILOT_ACCESS_TOKEN", "ALPHAPILOT_REFRESH_TOKEN", "ALPHAPILOT_CLIENT_SECRET")]
    secrets.append(extra)
    for secret in secrets:
        if secret:
            text = text.replace(secret, "[redacted]")
    return text[:240]


def _http(url: str, headers: dict, payload, timeout: float):
    data = payload if isinstance(payload, bytes) else json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = Request(url, data=data, headers=headers, method="POST")
    try:
        with urlopen(request, timeout=timeout) as response:
            return response.status, dict(response.headers), response.read().decode("utf-8", "replace")
    except HTTPError as error:
        return error.code, dict(error.headers), error.read().decode("utf-8", "replace")


def _header(headers: dict, name: str):
    return next((v for k, v in (headers or {}).items() if k.lower() == name.lower()), None)


def _json_response(body):
    if isinstance(body, (dict, list)):
        return body
    if not isinstance(body, str) or not body.strip():
        return None
    # MCP Streamable HTTP 可返回 JSON 或 SSE；取最后一个有效 JSON-RPC 响应。
    lines = [line[5:].strip() for line in body.splitlines() if line.startswith("data:")]
    for part in reversed(lines or [body]):
        try:
            value = json.loads(part)
        except (TypeError, ValueError):
            continue
        if isinstance(value, dict) and ("result" in value or "error" in value):
            return value
        if isinstance(value, (dict, list)) and not lines:
            return value
    return None


class AlphaPilotError(RuntimeError):
    pass


class Client:
    def __init__(self):
        self.token = _env("ALPHAPILOT_ACCESS_TOKEN")
        self.session = ""
        self.initialized = False
        self.protocol = PROTOCOL
        self.tools = []
        self._id = 0
        self._lock = threading.Lock()

    def _refresh(self):
        refresh = _env("ALPHAPILOT_REFRESH_TOKEN")
        client = _env("ALPHAPILOT_CLIENT_ID")
        if not (refresh and client):
            raise AlphaPilotError("OAuth access token missing/expired; configure refresh token and client ID")
        values = {"grant_type": "refresh_token", "refresh_token": refresh, "client_id": client}
        secret = _env("ALPHAPILOT_CLIENT_SECRET")
        if secret:
            values["client_secret"] = secret
        url = _env("ALPHAPILOT_TOKEN_URL") or TOKEN_URL
        post = POST_FORM or _http
        status, _, body = post(url, {"Content-Type": "application/x-www-form-urlencoded",
                                     "Accept": "application/json"}, urlencode(values).encode(), _timeout())
        obj = _json_response(body)
        if status not in (200, 201) or not isinstance(obj, dict) or not obj.get("access_token"):
            raise AlphaPilotError(f"OAuth refresh failed (HTTP {status})")
        self.token = str(obj["access_token"])
        return self.token

    def _post(self, payload):
        if not self.token:
            self._refresh()
        post = POST_JSON or _http
        for attempt in range(2):
            headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream",
                       "Authorization": f"Bearer {self.token}", "MCP-Protocol-Version": self.protocol}
            if self.session:
                headers["Mcp-Session-Id"] = self.session
            status, rh, body = post(_endpoint(), headers, payload, _timeout())
            if status == 401 and attempt == 0 and _env("ALPHAPILOT_REFRESH_TOKEN") and _env("ALPHAPILOT_CLIENT_ID"):
                self._refresh()
                continue
            if status == 401:
                raise AlphaPilotError("OAuth token invalid/expired; reauthorize (MCP HTTP 401)")
            if status not in (200, 201, 202):
                raise AlphaPilotError(f"MCP HTTP {status}")
            self.session = _header(rh, "Mcp-Session-Id") or self.session
            return _json_response(body)
        raise AlphaPilotError("MCP authentication failed")

    def _rpc(self, method, params=None, notification=False):
        with self._lock:
            self._id += 1
            ident = self._id
        payload = {"jsonrpc": "2.0", "method": method}
        if not notification:
            payload["id"] = ident
        if params is not None:
            payload["params"] = params
        obj = self._post(payload)
        if notification:
            return None
        if not isinstance(obj, dict):
            raise AlphaPilotError(f"MCP empty response: {method}")
        if obj.get("error"):
            error = obj["error"]
            message = error.get("message") if isinstance(error, dict) else str(error)
            raise AlphaPilotError(_safe_error(message or "MCP error", self.token))
        return obj.get("result")

    def initialize(self):
        if self.initialized:
            return
        result = self._rpc("initialize", {"protocolVersion": PROTOCOL, "capabilities": {},
                            "clientInfo": {"name": "octopus-ah-volume", "version": "1.0"}})
        if not isinstance(result, dict):
            raise AlphaPilotError("MCP initialize returned no result")
        if isinstance(result.get("protocolVersion"), str) and result["protocolVersion"]:
            self.protocol = result["protocolVersion"]
        self._rpc("notifications/initialized", notification=True)
        self.initialized = True

    def list_tools(self):
        self.initialize()
        if self.tools:
            return self.tools
        cursor = None
        for _ in range(10):
            result = self._rpc("tools/list", {"cursor": cursor} if cursor else {})
            if not isinstance(result, dict) or not isinstance(result.get("tools"), list):
                raise AlphaPilotError("MCP tools/list returned no tools")
            self.tools.extend(t for t in result["tools"] if isinstance(t, dict) and t.get("name"))
            cursor = result.get("nextCursor")
            if not cursor:
                break
        return self.tools

    def call(self, name: str, arguments: dict):
        self.initialize()
        result = self._rpc("tools/call", {"name": name, "arguments": arguments})
        if not isinstance(result, dict):
            raise AlphaPilotError(f"MCP tool {name} returned no result")
        if result.get("isError"):
            message = _content_text(result) or "tool error"
            raise AlphaPilotError(_safe_error(message, self.token))
        return result


def _content_text(result):
    if isinstance(result, dict):
        if isinstance(result.get("structuredContent"), (dict, list)):
            return result["structuredContent"]
        for item in result.get("content") or []:
            if isinstance(item, dict) and item.get("type") == "text" and item.get("text"):
                return item["text"]
    return result


def _schema(tool):
    value = tool.get("inputSchema") or tool.get("input_schema") or {}
    return value if isinstance(value, dict) else {}


def _properties(tool):
    props = _schema(tool).get("properties") or {}
    return props if isinstance(props, dict) else {}


def _name(tool):
    return str(tool.get("name") or "").lower().replace("-", "_")


def _pick(tools, explicit: str, kind: str):
    if explicit:
        for tool in tools:
            if tool.get("name") == explicit:
                return tool
        raise AlphaPilotError(f"configured {kind} tool not found: {explicit}")
    candidates = []
    for tool in tools:
        name = _name(tool)
        props = set(_properties(tool))
        if kind == "data":
            if any(x in name for x in ("catalog", "list", "describe", "schema", "profile", "fundamental")):
                continue
            if "search" in name and not (props & {"symbol", "symbols", "coin", "coins", "dataset", "path"} and props & {"start", "start_date", "interval", "frequency"}):
                continue
            score = 0
            if any(x in name for x in ("kline", "candle", "bar", "historical", "market_data", "price", "ohlcv")):
                score += 4
            if any(x in name for x in ("data", "query", "download")):
                score += 2
            if props & {"symbol", "symbols", "coin", "coins", "instrument", "instruments", "ticker", "tickers", "series", "dataset", "path", "query"}:
                score += 3
            if score >= 5:
                candidates.append((score, tool))
        else:
            if any(x in name for x in ("strategy", "backtest", "factor", "trade", "order", "cancel", "delete")):
                continue
            if props & {"code", "script", "source", "python_code", "python", "command"}:
                score = 5 if any(x in name for x in ("code", "python", "sandbox", "execute", "shell", "terminal", "run")) else 1
                candidates.append((score, tool))
    return max(candidates, key=lambda x: x[0])[1] if candidates else None


def _extra(name):
    try:
        value = json.loads(_env(name) or "{}")
        return value if isinstance(value, dict) else {}
    except ValueError:
        return {}


def _tool_args(tool, values):
    schema = _schema(tool)
    properties = _properties(tool)
    required = set(schema.get("required") or [])
    args = dict(_extra("ALPHAPILOT_DATA_ARGS"))
    singular_required = any(k.lower() in ("symbol", "ticker", "coin", "instrument", "instrument_id") and k in required for k in properties)
    plural_required = any(k.lower() in ("symbols", "tickers", "coins", "instruments", "instrument_ids") and k in required for k in properties)
    for key, spec in properties.items():
        low = key.lower().replace("-", "_")
        if key in args:
            continue
        if not isinstance(spec, dict):
            spec = {}
        if low in ("symbol", "ticker", "coin", "instrument", "instrument_id"):
            if key not in required and any(k.lower() in ("symbols", "tickers", "coins", "instruments", "instrument_ids") for k in properties):
                continue
            args[key] = values["symbols"][0] if len(values["symbols"]) == 1 or key in required else values["symbols"]
        elif low in ("symbols", "tickers", "coins", "instruments", "instrument_ids"):
            if singular_required and not plural_required:
                continue
            args[key] = values["symbols"] if len(values["symbols"]) > 1 else (values["symbols"][0] if spec.get("type") == "string" else values["symbols"])
        elif low in ("market", "venue", "exchange"):
            options = spec.get("enum") if isinstance(spec, dict) else None
            args[key] = next((x for x in options if str(x).lower() in (values["market"], "china" if values["market"] == "cn" else "hongkong", "hong_kong" if values["market"] == "hk" else "a股")), values["market"]) if isinstance(options, list) else values["market"]
        elif low in ("series", "dataset", "path", "table"):
            args[key] = f"kline/1d/{values['market']}"
        elif low in ("interval", "frequency", "period", "timeframe"):
            args[key] = "1d"
        elif low in ("query", "prompt", "question"):
            args[key] = (f"查询 {values['market']} 市场 kline/1d/{values['market']} 日K，代码 "
                         f"{','.join(values['symbols'])}，日期 {values['start']} 至 {values['end']}，"
                         "请返回 JSON 数组，字段 datetime、coin、close、volume。")
        elif low in ("start", "start_date", "from", "from_date", "start_time"):
            args[key] = values["start"]
        elif low in ("end", "end_date", "to", "to_date", "end_time", "end_exclusive"):
            args[key] = values["end"]
        elif low in ("columns", "fields"):
            args[key] = ["datetime", "coin", "close", "volume"]
        elif low in ("limit", "count", "num", "bars") and key in required:
            args[key] = 140
        elif low in ("adjustment", "adjust", "fq_type") and key in required:
            args[key] = "qfq"
    if not args and not properties:
        args = {"market": values["market"], "symbols": values["symbols"], "interval": "1d",
                "start": values["start"], "end": values["end"]}
    return args


def _number(value):
    if isinstance(value, bool) or value is None:
        return None
    try:
        value = float(value)
        return value if math.isfinite(value) else None
    except (TypeError, ValueError):
        return None


def _day(value):
    if isinstance(value, (datetime, date)):
        return value.date().isoformat() if isinstance(value, datetime) else value.isoformat()
    value = str(value or "")[:10]
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError:
        return ""


def _metric(bars, gran):
    buckets = []
    for bar in bars:
        day = date.fromisoformat(bar["day"])
        if gran == "week":
            iso = day.isocalendar()
            key = f"{iso[0]}-W{iso[1]:02d}"
        elif gran == "month":
            key = f"{day.year:04d}-{day.month:02d}"
        else:
            key = f"{day.year:04d}-Q{(day.month - 1) // 3 + 1}"
        if buckets and buckets[-1][0] == key:
            buckets[-1][1].append(bar)
        else:
            buckets.append((key, [bar]))
    if len(buckets) < 2 or not buckets[-2][1][-1]["close"]:
        return None
    (cur_key, cur), (prev_key, prev) = buckets[-1], buckets[-2]
    pct = (cur[-1]["close"] / prev[-1]["close"] - 1) * 100
    cur_vol = [b["volume"] for b in cur if b["volume"] is not None]
    prev_vol = [b["volume"] for b in prev if b["volume"] is not None]
    vol = None
    if len(cur_vol) == len(cur) and len(prev_vol) == len(prev) and sum(prev_vol) > 0:
        vol = (sum(cur_vol) / len(cur_vol) / (sum(prev_vol) / len(prev_vol)) - 1) * 100
    return {"pct": round(pct, 2), "vol_pct": round(vol, 2) if vol is not None else None,
            "turnover_pct": ah_beginner.turnover_pct(cur, prev),
            "volume_ratio": ah_beginner.volume_ratio(bars) if gran == "week" else None,
            "period": cur_key, "prev_period": prev_key, "bars": len(cur), "prev_bars": len(prev)}


def summarize_bars(symbol, rows):
    bars = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        day = _day(row.get("day") or row.get("date") or row.get("datetime") or row.get("time"))
        close = _number(row.get("close") if "close" in row else row.get("c"))
        volume = _number(row.get("volume") if "volume" in row else row.get("v"))
        if day and close is not None and close > 0:
            bars[day] = {"day": day, "close": close,
                         "volume": volume if volume is not None and volume >= 0 else None}
    values = [bars[k] for k in sorted(bars)]
    if not values:
        return None
    return {"symbol": symbol, "as_of": values[-1]["day"],
            **{g: _metric(values, g) for g in ("week", "month", "quarter")},
            "source": "AlphaPilot", "adjustment": "unknown"}


def _walk(value, path=()):
    if isinstance(value, dict):
        yield path, value
        parent_symbol = value.get("symbol") or value.get("coin") or value.get("instrument_id")
        for key, child in value.items():
            child_path = (*path, str(key))
            if parent_symbol and str(parent_symbol) not in path:
                child_path = (*path, str(parent_symbol), str(key))
            yield from _walk(child, child_path)
    elif isinstance(value, list):
        for child in value:
            yield from _walk(child, path)
    elif isinstance(value, str):
        match = re.search(rf"{MARKER}_BEGIN\s*(.*?)\s*{MARKER}_END", value, re.S)
        if match:
            try:
                yield from _walk(json.loads(match.group(1)), path)
                return
            except (TypeError, ValueError):
                pass
        if value.strip().startswith(("{", "[")):
            try:
                yield from _walk(json.loads(value), path)
            except (TypeError, ValueError):
                pass
        elif "," in value and any(x in value.splitlines()[0].lower() for x in ("datetime", "close", "volume")):
            try:
                reader = csv.DictReader(io.StringIO(value.strip()))
                if reader.fieldnames:
                    reader.fieldnames = [x.strip().lstrip("\ufeff") for x in reader.fieldnames]
                if reader.fieldnames and any(x in reader.fieldnames for x in ("datetime", "day", "date", "close")):
                    yield from _walk(list(reader), path)
            except (csv.Error, TypeError, ValueError):
                pass


def _symbol_from(row, path, market):
    value = row.get("symbol") or row.get("coin") or row.get("instrument_id") or row.get("instrument")
    if not value:
        value = next((p for p in reversed(path) if re.search(r"\d", p) and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", p)), "")
    value = str(value or "")
    if "-" in value and value.endswith(("-STOCK", "-STOCKS")):
        value = value.split("-", 1)[0]
    return canonical_symbol(value, market)


def _extract(value, symbols, market):
    found = {}
    raw = {symbol: [] for symbol in symbols}
    for path, row in _walk(value):
        symbol = _symbol_from(row, path, market)
        if symbol not in raw and len(symbols) == 1 and any(k in row for k in ("day", "date", "datetime", "close")):
            symbol = symbols[0]
        if symbol not in raw:
            continue
        if "week" in row and (row.get("as_of") or row.get("symbol")):
            out = {"symbol": symbol, "as_of": _day(row.get("as_of")), "source": "AlphaPilot",
                   "adjustment": str(row.get("adjustment") or "unknown")}
            for g in ("week", "month", "quarter"):
                metric = row.get(g)
                if isinstance(metric, dict) and _number(metric.get("pct")) is not None:
                    out[g] = {k: metric.get(k) for k in ("period", "prev_period", "bars", "prev_bars")}
                    out[g]["pct"] = _number(metric.get("pct"))
                    out[g]["vol_pct"] = _number(metric.get("vol_pct"))
                else:
                    out[g] = None
            if out["as_of"]:
                found[symbol] = out
        elif any(k in row for k in ("day", "date", "datetime", "close")):
            raw[symbol].append(row)
    for symbol, rows in raw.items():
        if symbol not in found and rows:
            side = summarize_bars(symbol, rows)
            if side:
                found[symbol] = side
    return found


SANDBOX_CODE = '''import json, math
from datetime import datetime, timedelta, date
from apilot.constant import Interval
from apilot.datafeed import bars, store
markets = __MARKETS__
end = datetime.combine(date.today() + timedelta(days=1), datetime.min.time())
start = end - timedelta(days=210)
index = store.load_index(store.R2Store())
result = {}
def metric(rows, gran):
    buckets = []
    for r in rows:
        d = r['datetime'].date()
        if gran == 'week':
            y, w, _ = d.isocalendar(); key = f'{y}-W{w:02d}'
        elif gran == 'month': key = f'{d.year:04d}-{d.month:02d}'
        else: key = f'{d.year:04d}-Q{(d.month-1)//3+1}'
        if buckets and buckets[-1][0] == key: buckets[-1][1].append(r)
        else: buckets.append((key, [r]))
    if len(buckets) < 2 or not buckets[-2][1][-1]['close']: return None
    (ck, cur), (pk, prev) = buckets[-1], buckets[-2]
    pct = (cur[-1]['close']/prev[-1]['close']-1)*100
    cv = [r['volume'] for r in cur if r['volume'] is not None]
    pv = [r['volume'] for r in prev if r['volume'] is not None]
    vol = (sum(cv)/len(cv)/(sum(pv)/len(pv))-1)*100 if len(cv)==len(cur) and len(pv)==len(prev) and sum(pv)>0 else None
    ca = [r['close']*r['volume'] for r in cur if r['volume'] is not None]
    pa = [r['close']*r['volume'] for r in prev if r['volume'] is not None]
    to = (sum(ca)/len(ca)/(sum(pa)/len(pa))-1)*100 if len(ca)==len(cur) and len(pa)==len(prev) and sum(pa)>0 else None
    vr = None
    if len(rows) >= 6:
        vv = [r['volume'] for r in rows[-6:]]
        if all(v is not None for v in vv) and sum(vv[:-1]) > 0:
            vr = round(vv[-1]/(sum(vv[:-1])/5), 2)
    return {'pct':round(pct,2),'vol_pct':round(vol,2) if vol is not None else None,'turnover_pct':round(to,2) if to is not None else None,'volume_ratio':vr if gran=='week' else None,'period':ck,'prev_period':pk,'bars':len(cur),'prev_bars':len(prev)}
for market, symbols in markets.items():
    series = index.get('kline/1d/' + market)
    if series is None: continue
    ids = {}
    for symbol in symbols:
        if symbol in series.coins:
            ids[series.market.instrument(symbol).id] = symbol
        elif symbol.endswith('.HK') and symbol[:-3].zfill(5)+'.HK' in series.coins:
            alt = symbol[:-3].zfill(5)+'.HK'
            ids[series.market.instrument(alt).id] = symbol
    if not ids: continue
    data = bars.load_bars(list(ids), Interval.DAILY, start=start, end_exclusive=end).df
    for iid, symbol in ids.items():
        frame = data.filter(data['instrument_id'] == iid).sort('datetime')
        rows = frame.select('datetime','close','volume').to_dicts()
        rows = [r for r in rows if r['close'] is not None and math.isfinite(r['close']) and r['close'] > 0]
        for r in rows:
            v = r['volume']
            r['volume'] = v if v is not None and math.isfinite(v) and v >= 0 else None
        if not rows: continue
        result[symbol] = {'symbol':symbol,'as_of':rows[-1]['datetime'].date().isoformat(),'source':'AlphaPilot','adjustment':'split',
                          **{g:metric(rows,g) for g in ('week','month','quarter')}}
print('ALPHAPILOT_AH_JSON_BEGIN')
print(json.dumps(result, ensure_ascii=False, allow_nan=False))
print('ALPHAPILOT_AH_JSON_END')'''


def _code_args(tool, markets):
    args = dict(_extra("ALPHAPILOT_CODE_ARGS"))
    code = SANDBOX_CODE.replace("__MARKETS__", json.dumps(markets, ensure_ascii=False))
    for key, spec in _properties(tool).items():
        if key in args:
            continue
        low = key.lower().replace("-", "_")
        if low in ("code", "script", "source", "python_code", "python"):
            args[key] = code
        elif low == "command":
            args[key] = "python -c " + __import__("shlex").quote(code)
        elif low in ("language", "lang", "runtime"):
            args[key] = "python"
        elif low in ("timeout", "timeout_seconds", "timeout_s") and key in (_schema(tool).get("required") or []):
            args[key] = 120
    if not args:
        args = {"code": code}
    return args


def fetch_symbols(symbols, markets=None, client=None) -> dict:
    """拉官方 A/H 日K（缺失不补零）；默认工具发现，支持直接数据或代码工具。"""
    state = status()
    if not enabled():
        return state
    if not is_configured():
        return state
    symbols = list(dict.fromkeys(str(x) for x in (symbols or []) if x))
    if not symbols:
        state["error"] = "no symbols"
        return state
    markets = markets or {}
    grouped = {"cn": [], "hk": []}
    for raw in symbols:
        market = markets.get(raw) or ("hk" if str(raw).upper().endswith(".HK") else "cn")
        grouped.setdefault(market, []).append(canonical_symbol(raw, market))
    grouped = {k: v for k, v in grouped.items() if v}
    try:
        client = client or Client()
        tools = client.list_tools()
        data_tool = _pick(tools, _env("ALPHAPILOT_DATA_TOOL"), "data") if _env("ALPHAPILOT_DATA_TOOL") else _pick(tools, "", "data")
        code_tool = _pick(tools, _env("ALPHAPILOT_CODE_TOOL"), "code") if _env("ALPHAPILOT_CODE_TOOL") else _pick(tools, "", "code")
        if not data_tool and not code_tool:
            raise AlphaPilotError("MCP has no data or Python code tool")
        found, errors = {}, {}
        if data_tool:
            for market, codes in grouped.items():
                values = {"market": market, "symbols": codes, "start": (date.today() - timedelta(days=210)).isoformat(),
                          "end": (date.today() + timedelta(days=1)).isoformat()}
                props = _properties(data_tool)
                singular = next((k for k in props if k.lower() in ("symbol", "ticker", "coin", "instrument", "instrument_id")), None)
                plural = any(k.lower() in ("symbols", "tickers", "coins", "instruments", "instrument_ids") for k in props)
                required = _schema(data_tool).get("required") or []
                plural_required = any(k.lower() in ("symbols", "tickers", "coins", "instruments", "instrument_ids") and k in required for k in props)
                batches = [[s] for s in codes] if singular and (not plural or (singular in required and not plural_required)) and len(codes) > 1 else [codes]
                for batch in batches:
                    values["symbols"] = batch
                    try:
                        result = client.call(data_tool["name"], _tool_args(data_tool, values))
                        found.update(_extract(_content_text(result), batch, market))
                    except (AlphaPilotError, OSError, ValueError) as exc:
                        errors[market + ":" + ",".join(batch)] = _safe_error(exc)
        missing = {market: [s for s in codes if s not in found] for market, codes in grouped.items()}
        missing = {k: v for k, v in missing.items() if v}
        if code_tool and missing:
            try:
                result = client.call(code_tool["name"], _code_args(code_tool, missing))
                for market, codes in missing.items():
                    found.update(_extract(_content_text(result), codes, market))
            except (AlphaPilotError, OSError, ValueError) as exc:
                errors["code"] = _safe_error(exc)
        for market, codes in grouped.items():
            for symbol in codes:
                if symbol not in found and not any(symbol in k for k in errors):
                    errors[symbol] = "no data"
        state.update({"ok": bool(found), "checked": True, "sides": found, "errors": errors,
                      "tool": data_tool.get("name") if data_tool else (code_tool.get("name") if code_tool else ""),
                      "code_tool": code_tool.get("name") if code_tool else "", "checked_at": time.strftime("%Y-%m-%d %H:%M")})
        state["error"] = "" if found else ("; ".join(errors.values())[:240] or "no data")
        return state
    except (AlphaPilotError, OSError, ValueError) as exc:
        state["error"] = _safe_error(exc)
        state["checked"] = True
        return state


def check() -> dict:
    state = status()
    if not enabled() or not is_configured():
        state["checked"] = True
        return state
    try:
        tools = Client().list_tools()
        state.update({"ok": True, "checked": True, "error": "", "tools": [t["name"] for t in tools],
                      "data_tool": (_pick(tools, _env("ALPHAPILOT_DATA_TOOL"), "data") or {}).get("name", ""),
                      "code_tool": (_pick(tools, _env("ALPHAPILOT_CODE_TOOL"), "code") or {}).get("name", "")})
    except (AlphaPilotError, OSError, ValueError) as exc:
        state["error"] = _safe_error(exc)
        state["checked"] = True
    return state


def main(argv=None):
    import argparse
    parser = argparse.ArgumentParser(description="AlphaPilot 官方 MCP 数据自检")
    parser.add_argument("--check", action="store_true", help="只发现工具，不下载行情")
    parser.add_argument("--symbols", nargs="+", help="测试日K（默认两只 A/H 示例）")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    report = fetch_symbols(args.symbols or ["601398.SH", "01398.HK"]) if args.symbols or not args.check else check()
    if args.json or args.check:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(f"AlphaPilot: {'OK' if report.get('ok') else 'FAIL'} {report.get('error') or ''}")
    return 0 if report.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
