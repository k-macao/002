"""新浪财经 MCP「市场透视」数据源（2026-12-13，见 docs/sina_column.md）。

`SINA_TOKEN`（GitHub secret ``sina_token``）的真实用途——新浪财经 MCP
（芝麻开门智研平台，官方文档 github.com/sinafinance/mcpserver）：

- 端点：``https://mcp.finance.sina.com.cn/mcp-http``（Streamable HTTP）
- 鉴权：header ``X-Auth-Token: <TOKEN>``（**不是** Authorization Bearer）
- 会话：initialize 回 ``mcp-session-id`` 响应头，后续请求必须携带
  （探针实测必需）；随后发 ``notifications/initialized``，再 ``tools/call``。
- 响应：JSON 或 SSE（``data:`` 行）双形态，按最后一条 data 解析。

七个红圈工具（2026-12-13 探针逐一真实调通，参数为实测 schema）：
  1. cnMarketUpdownDistribution {}           A股全市场涨跌分布
  2. usMarketStatisticsUpdown {}             美股市场涨跌分布
  3. hkStockHotBoard {}                      港股热度榜
  4. globalStockHotBoard {type:"d",num:"10"} 股票热搜榜（天级）
  5. globalStockMajorEvents {market:"0",symbols:"",pageSize:"10"} 重大事项
  6. cnStockRatingHistory {symbol,page,num}  信披考评（必填 symbol，非 code）
  7. usTradingFundFlow1Day {symbol}          美股个股今日资金（必填 symbol）

A+H 量价（2026-12-13 三轮探针）：``globalStockKlineDaily``
``{market:cn|hk, symbol, num:"140", fq_type:"qfq"}`` → ``{"code":0,"data":[...]}``
**倒序**日K（字段 day/open/high/low/close/volume/amount 全字符串），140 根
覆盖约两季度；对子宇宙复用 ``ah_pairs.PAIRS`` 全 30 对（tx=sh…、h=01398.HK）。
周/月/季口径（本地聚合，公式公开）：
  - 涨跌幅 = 本周期末收盘 / 上一周期末收盘 − 1（进行中周期含最新收盘）
  - 量变   = 本周期日均成交量 / 上一周期日均成交量 − 1（日均口径，进行中周期公平）
  - 上一周期缺失（上市不足两周期）→ None（不补零）

公开源兜底（2026-12-30 修）：此前 MCP 会话不可用（token 缺失/过期/端点异常）且
AlphaPilot 未配置时，整份报告 ok=False，微信推送里「A+H 量价 30 对」整卡静默消失。
现 A+H 日K 另有公开源兜底：新浪 MCP 主源 → 已授权 AlphaPilot 补缺 → 东方财富公开
日K（push2his，fqt=1 前复权）→ 腾讯公开日K（web.ifzq.gtimg.cn，qfq 复权）逐侧补缺
（东财、腾讯均与 MCP 同为 qfq 口径），侧级 `source` 如实标注；MCP 全灭时仅量价组可用公开源恢复（七组仍如实缺席）。开关
``SINA_PUBLIC_FALLBACK=0`` 可关。会话失败不再短路整报，只有全部组都失败才 ok=False，
且失败原因进 errors（含 session），推送侧打印诊断，不再静默丢卡。

口径（不编造）：
- A股分布字段序 = schema「up10」首位 + 围绕 flat 对称推断（up 降序 / down 升序），
  涨/平/跌总数自洽（探针样本 2959+186+2511=5656 家）；极端区间按该序取首尾桶。
- 美股资金只报**可自证**的合计口径：成交额 amount、净流入 = Σ(r*_in)−Σ(r*_out)
  （= 末行 r0，探针样本自洽）、成交笔数 transcnt——**不标注小单/大单分档**
  （r0..r3 与档位的映射无文档可证，不猜）。
- 单工具失败 → 该组省略、其余照常（组级降级）；全部失败 → ok False。
"""
import itertools
import json
import math
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import ah_analysis
import ah_beginner
import alphapilot_feeds
import sina_adapter as _adapter
import tsmom

BASE = "https://mcp.finance.sina.com.cn/mcp-http"
TOKEN_ENV = "SINA_TOKEN"
RATING_SYMBOL_ENV = "SINA_RATING_SYMBOL"      # 信披考评标的（默认描述示例 sz000002）
USFLOW_SYMBOL_ENV = "SINA_USFLOW_SYMBOL"      # 美股资金标的（默认 AAPL）
SOURCE = "新浪财经MCP"
TIMEOUT = 20.0
MAX_RETRY = 2
CACHE_TTL = 300.0                               # 组级默认 TTL（单次工具组）
REPORT_TTL = 60.0                              # 报告级缓存 TTL（降低，避免 pulled_at 滞后）
TOP_N = 5                                      # 热榜类展示条数
AH_TOP_N = 30                                  # A+H 全量对数；按 ah_pairs.PAIRS 顺序
KLINE_NUM = "140"                              # 日K根数：约两季度（探针实测满额返回）
KLINE_TOOL = "globalStockKlineDaily"
AH_WORKERS = 6                                 # 并发上限；共享同一 MCP 会话
_RPC_IDS = itertools.count(2)
_AH_SIDE_CACHE: dict = {}
_AH_SIDE_TTL = 3600.0                          # A/H 单侧日K缓存 TTL（缩短至 1h，避免 as_of 滞后）
UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0 Safari/537.36")

# A股分布桶标签（与字段序推断一致，见模块 docstring）
_CN_BUCKET_LABELS = ("≥10%", "7-10%", "5-7%", "2-5%", "0-2%", "平",
                     "0~-2%", "-2~-5%", "-5~-7%", "-7~-10%", "≤-10%")


# ---------------------------------------------------------------- 网络出口（可注入）
def _http_post_json(url: str, headers: dict, data: dict,
                    timeout: float = TIMEOUT):
    """POST JSON → (status, response_headers_dict, body_text)。"""
    req = Request(url, data=json.dumps(data).encode("utf-8"),
                  headers=headers, method="POST")
    try:
        with urlopen(req, timeout=timeout) as resp:
            return resp.status, dict(resp.headers), resp.read().decode(
                "utf-8", "replace")
    except Exception:
        # urllib 的 HTTPError 也带响应头（session/错误体），尽量带回
        raise


POST_JSON = _http_post_json          # 测试注入点


# 公开源兜底（东方财富公开日K，与 sources._ASHARE_KLINE_URL 同端点/参数口径）：
# fqt=1 前复权与 MCP 侧 qfq 同口径；lmt=140 与 MCP num=140 对齐（约两季度）。
EM_KLINE_URL = "https://push2his.eastmoney.com/api/qt/stock/kline/get"
EM_UT = "fa5fd1943c7b386f172d6893dbfba10b"
PUBLIC_SOURCE = "东方财富"
TX_KLINE_URL = "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get"  # 腾讯公开日K（东财失联时兜底）
TX_SOURCE = "腾讯财经"
PUBLIC_SOURCES = (PUBLIC_SOURCE, TX_SOURCE)
PUBLIC_FALLBACK_ENV = "SINA_PUBLIC_FALLBACK"
PUBLIC_TIMEOUT = 6.0


def _http_get_json(url: str, params: dict | None = None,
                   timeout: float = PUBLIC_TIMEOUT) -> dict:
    full = f"{url}?{urlencode(params)}" if params else url
    req = Request(full, headers={"User-Agent": UA})
    with urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", "replace"))


GET_JSON = _http_get_json            # 测试注入点（公开源兜底）


def _public_fallback_enabled() -> bool:
    return os.environ.get(PUBLIC_FALLBACK_ENV, "1").strip().lower() not in (
        "0", "false", "off", "no")


def _token() -> str:
    return os.environ.get(TOKEN_ENV, "").strip()


def _sse_payload(text: str):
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


# ---------------------------------------------------------------- MCP 会话
class _McpError(Exception):
    pass


def _rpc(payload: dict, session: str | None, token: str,
         with_session: bool = True) -> tuple[dict | None, str]:
    """一次 JSON-RPC POST → (obj, new_session)；业务/协议错抛 _McpError。"""
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
        "X-Auth-Token": token,
        "User-Agent": UA,
    }
    if session and with_session:
        headers["Mcp-Session-Id"] = session
    last_error = "unknown"
    for attempt in range(MAX_RETRY):
        try:
            status, rh, body = POST_JSON(BASE, headers, payload, TIMEOUT)
        except Exception as exc:
            last_error = f"network: {exc}"
            if attempt < MAX_RETRY - 1:
                time.sleep(0.5)
            continue
        new_session = rh.get("mcp-session-id") or rh.get("Mcp-Session-Id") \
            or session
        if status not in (200, 202):
            detail = body[:160].replace(token, "[redacted]") if token else body[:160]
            raise _McpError(f"http {status}: {detail}")
        obj = _sse_payload(body)
        if obj is None:
            # notifications 常回空体 / 202
            return None, new_session
        if obj.get("error"):
            err = obj["error"] if isinstance(obj["error"], dict) else {}
            raise _McpError(str(err.get("message") or obj["error"]))
        return obj, new_session
    raise _McpError(last_error)


def _open_session() -> tuple[str, str]:
    """initialize → (session, token)；无 token / 协议错抛 _McpError。"""
    token = _token()
    if not token:
        raise _McpError("no token")
    init = {"jsonrpc": "2.0", "id": 1, "method": "initialize",
            "params": {"protocolVersion": "2024-11-05", "capabilities": {},
                       "clientInfo": {"name": "sina-column", "version": "1.0"}}}
    _, session = _rpc(init, None, token, with_session=False)
    if not session:
        raise _McpError("no session id from initialize")
    _rpc({"jsonrpc": "2.0", "method": "notifications/initialized"},
         session, token)                              # 空体 → obj None
    return session, token


def _tool_call(name: str, args: dict, session: str, token: str) -> str:
    """tools/call → 工具文本载荷（内层 JSON 或 var 字符串正文）。"""
    payload = {"jsonrpc": "2.0", "id": next(_RPC_IDS),
               "method": "tools/call",
               "params": {"name": name, "arguments": args}}
    obj, _ = _rpc(payload, session, token)
    if not isinstance(obj, dict):
        raise _McpError("empty response")
    result = obj.get("result") or {}
    if result.get("isError"):
        blocks = result.get("content") or []
        text = next((b.get("text") for b in blocks
                     if isinstance(b, dict)), None)
        raise _McpError(f"tool isError: {str(text)[:160]}")
    blocks = result.get("content") or []
    text = next((b.get("text") for b in blocks
                 if isinstance(b, dict) and b.get("type") == "text"), None)
    if not text:
        raise _McpError("empty content")
    return text


def _inner(text: str) -> dict:
    """工具文本 → 内层 JSON；解析失败（var 字符串类）原样包 dict。"""
    try:
        obj = json.loads(text)
    except ValueError:
        return {"_raw": text}
    return obj if isinstance(obj, dict) else {"_raw": text}


def _data_of(obj: dict):
    """内层 JSON → data 载荷（兼容 result.data / data 两层）。"""
    holder = obj.get("result") if isinstance(obj.get("result"), dict) else obj
    data = holder.get("data") if isinstance(holder, dict) else None
    status = holder.get("status") if isinstance(holder, dict) else None
    if isinstance(status, dict) and status.get("code") not in (None, 0):
        raise _McpError(f"status {status.get('code')}: "
                        f"{str(status.get('msg'))[:120]}")
    if data is None and "_raw" in obj:
        return obj["_raw"]
    if isinstance(data, (list, dict)) and not data:
        raise _McpError("empty data")
    return data


# ---------------------------------------------------------------- 组解析
def _num(value):
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = float(value)
        return number if math.isfinite(number) else None
    except (TypeError, ValueError):
        return None


def _group_cn_breadth(text: str) -> dict:
    """A股涨跌分布：``var hq_str_zdp_updown="id,date,11桶,time"``。"""
    m = re.search(r'zdp_updown="([^"]+)"', text or "")
    if not m:
        raise _McpError("zdp_updown not found")
    fields = [f.strip() for f in m.group(1).split(",")]
    if len(fields) < 14:
        raise _McpError(f"bad zdp_updown fields: {len(fields)}")
    buckets = []
    for label, raw in zip(_CN_BUCKET_LABELS, fields[2:13]):
        value = _num(raw)
        if value is None:
            raise _McpError(f"bad bucket value: {raw}")
        buckets.append({"label": label, "n": int(value)})
    up = sum(b["n"] for b in buckets[:5])
    flat = buckets[5]["n"]
    down = sum(b["n"] for b in buckets[6:])
    return {"date": fields[1], "time": fields[-1], "up": up, "flat": flat,
            "down": down, "total": up + flat + down,
            "up_extreme": buckets[0]["n"], "down_extreme": buckets[-1]["n"],
            "buckets": buckets}


def _group_us_breadth(text: str) -> dict:
    """美股涨跌分布：rise/ping/fall + 明名桶。"""
    data = _data_of(_inner(text))
    if not isinstance(data, dict):
        raise _McpError("bad us breadth payload")
    rise, ping, fall = (_num(data.get("rise")), _num(data.get("ping")),
                        _num(data.get("fall")))
    if None in (rise, ping, fall):
        raise _McpError("us breadth missing rise/ping/fall")
    return {"rise": int(rise), "ping": int(ping), "fall": int(fall),
            "up_extreme": int(_num(data.get("up_10")) or 0),
            "down_extreme": int(_num(data.get("down_10")) or 0),
            "time": str(data.get("time") or "")}


def _group_hot(text: str, key_pct: bool) -> list[dict]:
    """热榜类：result.data 列表 → top N。key_pct=True 带涨跌幅（港股），否则热度 pv。"""
    data = _data_of(_inner(text))
    if not isinstance(data, list):
        raise _McpError("hot board payload not list")
    rows = []
    for item in data[:TOP_N]:
        if not isinstance(item, dict):
            continue
        row = {"name": str(item.get("name") or "").strip(),
               "symbol": str(item.get("symbol") or "").strip()}
        if not row["name"]:
            continue
        if key_pct:
            pct = _num(item.get("percent"))
            row["pct"] = round(pct, 2) if pct is not None else None
        else:
            pv = _num(item.get("pv"))
            row["pv"] = int(pv) if pv is not None else None
            news = item.get("news")
            if isinstance(news, dict):
                row["title"] = str(news.get("title") or "").strip()
        rows.append(row)
    if not rows:
        raise _McpError("hot board empty rows")
    return rows


def _group_events(text: str) -> dict:
    """重大事项：按日期分组 → 取最新日期组 top 3（name+title）。"""
    data = _data_of(_inner(text))
    if not isinstance(data, list) or not data:
        raise _McpError("events payload not list")
    latest = data[0]
    if not isinstance(latest, dict):
        raise _McpError("bad events group")
    items = []
    for item in (latest.get("value") or [])[:3]:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        title = str(item.get("title") or "").strip()
        if name:
            items.append({"name": name, "title": title,
                          "symbol": str(item.get("symbol") or "").strip()})
    if not items:
        raise _McpError("events empty items")
    return {"date": str(latest.get("date") or ""), "items": items}


def _group_rating(text: str) -> dict:
    """信披考评：按年倒序 top 3（year/level/descrip）。"""
    obj = _inner(text)
    data = obj.get("data") if isinstance(obj.get("data"), list) else None
    status = obj.get("status")
    if isinstance(status, dict) and status.get("code") not in (None, 0):
        raise _McpError(f"rating status {status.get('code')}: "
                        f"{str(status.get('msg'))[:120]}")
    if not isinstance(data, list) or not data:
        raise _McpError("rating empty")
    years = []
    for item in data[:3]:
        if not isinstance(item, dict):
            continue
        years.append({"year": str(item.get("year_span") or "").strip(),
                      "level": str(item.get("level") or "").strip(),
                      "descrip": str(item.get("level_descrip") or "").strip()})
    if not years:
        raise _McpError("rating no years")
    return {"years": years}


def _group_us_flow(text: str) -> dict:
    """美股个股今日资金：末行汇总（成交额 / 净流入 / 笔数）。

    净流入 = Σ(r*__in) − Σ(r*__out)（自证口径；= 末行 r0，探针样本一致）。
    """
    data = _data_of(_inner(text))
    if not isinstance(data, list) or not data:
        raise _McpError("us flow payload not list")
    last = data[-1]
    if not isinstance(last, dict):
        raise _McpError("bad us flow row")
    ins = [_num(last.get(f"r{i}_in")) for i in range(4)]
    outs = [_num(last.get(f"r{i}_out")) for i in range(4)]
    if any(v is None for v in ins + outs):
        raise _McpError("us flow missing r*_in/out on summary row")
    net = sum(ins) - sum(outs)
    amount = _num(last.get("amount"))
    if amount is None:
        raise _McpError("us flow missing amount")
    transcnt = _num(last.get("transcnt"))
    return {"date": str(last.get("date") or ""), "amount": amount,
            "net": net, "transcnt": int(transcnt) if transcnt else None}


# 解析器注册表（alpha-lab Builder 的按键解析；engine 只按键分发）
PARSERS: dict = {
    "cn_breadth": _group_cn_breadth,
    "us_breadth": _group_us_breadth,
    "hk_hot": lambda t: _group_hot(t, key_pct=True),
    "cn_hot": lambda t: _group_hot(t, key_pct=False),
    "events": _group_events,
    "rating": _group_rating,
    "us_flow": _group_us_flow,
    "ah_vp": None,          # 多调用组：_fetch_ah_vp 直接产出（不走 plan 单次循环）
}


def _bucket(day: str, gran: str) -> str:
    """交易日 → 周期桶键：ISO 周 / 月 / 季。"""
    year, month, date = (int(x) for x in day.split("-"))
    if gran == "week":
        iso = __import__("datetime").date(year, month, date).isocalendar()
        return f"{iso[0]}-W{iso[1]:02d}"
    if gran == "month":
        return f"{year:04d}-{month:02d}"
    return f"{year:04d}-Q{(month - 1) // 3 + 1}"


def _parse_kline(text: str) -> list[dict]:
    """日K工具载荷 → 按日期升序的 ``[{day, close, volume}]``（float）。"""
    obj = _inner(text)
    if obj.get("code") not in (None, 0):
        raise _McpError(f"kline code {obj.get('code')}")
    data = obj.get("data")
    if not isinstance(data, list) or not data:
        raise _McpError("kline empty")
    bars = []
    for item in data:
        if not isinstance(item, dict):
            continue
        day = str(item.get("day") or "").strip()
        close, volume = _num(item.get("close")), _num(item.get("volume"))
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day) or close is None or close <= 0:
            continue
        bars.append({"day": day, "close": close,
                     "volume": volume if volume is not None and volume >= 0 else None})
    if not bars:
        raise _McpError("kline no usable bars")
    bars.sort(key=lambda b: b["day"])
    unique = {}
    for bar in bars:
        unique[bar["day"]] = bar
    return list(unique.values())


def _period_metric(bars: list[dict], gran: str) -> dict | None:
    """升序日K → 单周期量价：涨跌幅（周期末收盘环比）+ 量变（日均量环比）。

    上一周期缺失 → None（不补零）。桶按日期升序连续切分。
    """
    if not bars:
        return None
    buckets: list = []
    for bar in bars:
        key = _bucket(bar["day"], gran)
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
    return {"pct": round(pct, 2),
            "vol_pct": round(vol_pct, 2) if vol_pct is not None else None,
            "turnover_pct": ah_beginner.turnover_pct(cur, prev),
            "volume_ratio": ah_beginner.volume_ratio(bars) if gran == "week" else None,
            "period": cur_key, "prev_period": prev_key,
            "bars": len(cur), "prev_bars": len(prev)}


def _fetch_ah_side(session: str, token: str, market: str,
                   symbol: str) -> dict:
    """单侧日K → 周/月/季三周期量价 + 时序动量（TSMOM）信号（含 as_of）。"""
    text = _tool_call(KLINE_TOOL,
                      {"market": market, "symbol": symbol,
                       "num": KLINE_NUM, "fq_type": "qfq"},
                      session, token)
    bars = _parse_kline(text)
    return {"symbol": symbol, "as_of": bars[-1]["day"],
            "week": _period_metric(bars, "week"),
            "month": _period_metric(bars, "month"),
            "quarter": _period_metric(bars, "quarter"),
            "tsmom": tsmom.compute_tsmom(bars),
            "source": "新浪财经MCP", "adjustment": "qfq"}


def _parse_em_kline(payload) -> list[dict]:
    """东财日K载荷 → 按日期升序的 ``[{day, close, volume}]``（与 _parse_kline 同形状）。

    klines 行格式：date,open,close,high,low,volume,amount,...（升序返回）。
    """
    klines = ((payload or {}).get("data") or {}).get("klines") or []
    bars = []
    for line in klines if isinstance(klines, list) else []:
        parts = str(line or "").split(",")
        if len(parts) < 6:
            continue
        day = parts[0].strip()
        close, volume = _num(parts[2]), _num(parts[5])
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day) or close is None or close <= 0:
            continue
        bars.append({"day": day, "close": close,
                     "volume": volume if volume is not None and volume >= 0 else None})
    if not bars:
        raise _McpError("em kline no usable bars")
    bars.sort(key=lambda b: b["day"])
    unique = {}
    for bar in bars:
        unique[bar["day"]] = bar
    return list(unique.values())


def _em_secid(pair: dict, side: str) -> str:
    """A+H 对的一侧 → 东财 secid（A 侧按 tx 前缀市场位，H 侧市场位 116）。"""
    if side == "a":
        tx = str(pair.get("tx") or "")
        digits = "".join(ch for ch in tx if ch.isdigit())
        return f"{'1' if tx.startswith('sh') else '0'}.{digits}"
    return "116." + str(pair.get("h") or "").split(".")[0]


def _fetch_public_side(pair: dict, side: str) -> dict:
    """公开源单侧日K → 与 MCP 侧同形状（含三周期 + TSMOM），source 如实标公开源。"""
    payload = GET_JSON(EM_KLINE_URL, {
        "ut": EM_UT, "secid": _em_secid(pair, side),
        "klt": 101, "fqt": 1, "end": "20500101", "lmt": int(KLINE_NUM),
        "fields1": "f1,f2,f3,f4,f5,f6",
        "fields2": "f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61",
    })
    bars = _parse_em_kline(payload)
    if side == "a":
        symbol = str(pair.get("tx") or "")
    else:
        symbol = str(pair.get("h") or "").split(".")[0]
    return {"symbol": symbol, "as_of": bars[-1]["day"],
            "week": _period_metric(bars, "week"),
            "month": _period_metric(bars, "month"),
            "quarter": _period_metric(bars, "quarter"),
            "tsmom": tsmom.compute_tsmom(bars),
            "source": PUBLIC_SOURCE, "adjustment": "qfq"}


def _parse_tx_kline(payload, code: str) -> list[dict]:
    """腾讯公开日K载荷 → 按日期升序的 ``[{day, close, volume}]``（与 _parse_em_kline 同形状）。

    行格式：[date, open, close, high, low, volume, ...]。
    """
    data = (payload or {}).get("data") or {}
    node = data.get(code) if isinstance(data, dict) else None
    rows = (node or {}).get("qfqday") or (node or {}).get("day") or []
    bars = []
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, (list, tuple)) or len(row) < 6:
            continue
        day = str(row[0] or "").strip()
        close, volume = _num(row[2]), _num(row[5])
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day) or close is None or close <= 0:
            continue
        bars.append({"day": day, "close": close,
                     "volume": volume if volume is not None and volume >= 0 else None})
    if not bars:
        raise _McpError("tx kline no usable bars")
    bars.sort(key=lambda b: b["day"])
    unique = {}
    for bar in bars:
        unique[bar["day"]] = bar
    return list(unique.values())


def _fetch_tencent_side(pair: dict, side: str) -> dict:
    """腾讯公开源单侧日K → 与 MCP 侧同形状（source 如实标腾讯财经）。"""
    if side == "a":
        symbol = str(pair.get("tx") or "")
        code = symbol
    else:
        symbol = str(pair.get("h") or "").split(".")[0]
        code = "hk" + symbol.zfill(5)
    payload = GET_JSON(TX_KLINE_URL, {"param": f"{code},day,,,{int(KLINE_NUM)},qfq"})
    bars = _parse_tx_kline(payload, code)
    return {"symbol": symbol, "as_of": bars[-1]["day"],
            "week": _period_metric(bars, "week"),
            "month": _period_metric(bars, "month"),
            "quarter": _period_metric(bars, "quarter"),
            "tsmom": tsmom.compute_tsmom(bars),
            "source": TX_SOURCE, "adjustment": "qfq"}


def _fill_public_sides(entries: list, pairs: list) -> tuple[int, list]:
    """用公开源补齐仍缺的侧（并发同 _workers）；返回 (成功侧数, 错误串列表)。"""
    missing = [(index, side) for index, entry in enumerate(entries)
               for side in ("a", "h") if not entry.get(side)]
    if not missing:
        return 0, []

    def fetch(item):
        index, side = item
        errors = []
        for fetcher in (_fetch_public_side, _fetch_tencent_side):
            try:
                return index, side, fetcher(pairs[index], side), ""
            except Exception as exc:            # 单源失败换下一公开源（东财→腾讯）
                errors.append(str(exc))
        return index, side, None, "; ".join(errors)

    filled, errors = 0, []
    with ThreadPoolExecutor(max_workers=_workers()) as pool:
        for future in as_completed([pool.submit(fetch, item) for item in missing]):
            index, side, value, error = future.result()
            if value:
                entries[index][side] = value
                filled += 1
            else:
                errors.append(f"{pairs[index].get('name')}.{side}: public: {error}")
    return filled, errors


def _pairs():
    import ah_pairs
    return list(ah_pairs.PAIRS[:AH_TOP_N])


def _workers() -> int:
    try:
        return max(1, min(12, int(os.environ.get("SINA_AH_WORKERS", AH_WORKERS))))
    except ValueError:
        return AH_WORKERS


def _alpha_symbols(missing):
    symbols, markets = [], {}
    for pair, side, _ in missing:
        if side == "a":
            value = str(pair.get("a") or "")
            market = "cn"
        else:
            value = str(pair.get("h") or "")
            market = "hk"
        if value:
            value = alphapilot_feeds.canonical_symbol(value, market)
            symbols.append(value)
            markets[value] = market
    return symbols, markets


def _fetch_ah_vp(session: str, token: str, force: bool = False, budget: int | None = None) -> dict:
    """全 30 对并发取数。成功侧缓存，失败侧可在短 TTL 后重试；Alpha 只补缺。"""
    pairs = _pairs()
    entries = [{"name": str(p.get("name") or ""), "a": None, "h": None,
                "codes": {"a": p.get("a", ""), "h": p.get("h", "")}} for p in pairs]
    by_index = {}
    side_errors = []
    for index, pair in enumerate(pairs):
        h_symbol = str(pair.get("h") or "").split(".")[0]
        for side, market, symbol in (("a", "cn", str(pair.get("tx") or "")),
                                     ("h", "hk", h_symbol)):
            if not symbol:
                side_errors.append(f"{entries[index]['name']}.{side}: no symbol")
                continue
            key = (market, symbol)
            cached = _AH_SIDE_CACHE.get(key)
            if not force and cached and time.time() - cached[0] < _AH_SIDE_TTL:
                entries[index][side] = cached[1]
            else:
                by_index[(index, side)] = (market, symbol)
    requested = list(by_index.items())
    if budget is not None:
        requested = requested[:max(0, budget)]
    if session and budget is not None and len(requested) < len(by_index):
        side_errors.append("fetch budget exceeded")
    attempts = len(requested)
    failures = {}

    def fetch(item):
        (index, side), (market, symbol) = item
        try:
            value = _fetch_ah_side(session, token, market, symbol)
            return index, side, (market, symbol), value, ""
        except Exception as exc:
            return index, side, (market, symbol), None, str(exc)

    if requested and session and token:
        with ThreadPoolExecutor(max_workers=_workers()) as pool:
            futures = [pool.submit(fetch, item) for item in requested]
            for future in as_completed(futures):
                index, side, key, value, error = future.result()
                if value:
                    _AH_SIDE_CACHE[key] = (time.time(), value)
                    entries[index][side] = value
                else:
                    failures[(index, side)] = error
    elif requested:
        for (index, side), _ in requested:
            failures[(index, side)] = "no Sina session"

    missing = [(pairs[index], side, entries[index]) for index in range(len(pairs))
               for side in ("a", "h") if not entries[index][side]]
    alpha = alphapilot_feeds.status()
    if missing and alphapilot_feeds.enabled() and alphapilot_feeds.is_configured():
        symbols, markets = _alpha_symbols(missing)
        try:
            alpha = alphapilot_feeds.fetch_symbols(symbols, markets)
        except Exception as exc:
            alpha["error"] = alphapilot_feeds._safe_error(exc)
        for pair, side, entry in missing:
            raw = pair.get("a") if side == "a" else pair.get("h")
            canonical = alphapilot_feeds.canonical_symbol(raw, "cn" if side == "a" else "hk")
            value = (alpha.get("sides") or {}).get(canonical)
            if isinstance(value, dict):
                value = dict(value)
                value.setdefault("source", "AlphaPilot")
                value.setdefault("adjustment", "unknown")
                entry[side] = value
    # 公开源兜底（最后一档）：MCP/AlphaPilot 仍缺的侧用东财→腾讯公开日K补齐。
    # MCP 会话整体不可用时 requested 已按 no-session 计价，这里是量价组唯一恢复路径。
    if _public_fallback_enabled() and any(not e[side] for e in entries for side in ("a", "h")):
        _filled, public_errors = _fill_public_sides(entries, pairs)
        side_errors.extend(public_errors)
    for index, pair in enumerate(pairs):
        for side in ("a", "h"):
            if entries[index][side] is None:
                key = (index, side)
                if key in failures:
                    side_errors.append(f"{pair.get('name')}.{side}: {failures[key]}")
                elif not (pair.get("a") if side == "a" else pair.get("h")):
                    continue
                elif session and budget is not None and len(requested) < len(by_index):
                    side_errors.append(f"{pair.get('name')}.{side}: fetch budget exceeded")
                elif alpha.get("errors", {}).get(alphapilot_feeds.canonical_symbol(
                        pair.get("a") if side == "a" else pair.get("h"), "cn" if side == "a" else "hk")):
                    side_errors.append(f"{pair.get('name')}.{side}: AlphaPilot no data")
    covered = sum(bool(e["a"] or e["h"]) for e in entries)
    if not covered:
        raise _McpError("; ".join(side_errors) or alpha.get("error") or "no ah pairs")
    complete = sum(bool(e["a"] and e["h"]) for e in entries)
    group = {"pairs": entries, "n_pairs": len(entries), "expected_pairs": len(pairs),
             "covered_pairs": covered, "complete_pairs": complete,
             "periods": ["week", "month", "quarter"], "errors": side_errors,
             "alphapilot": {k: v for k, v in alpha.items() if k != "sides"},
             "attempts": attempts, "sina_sides": sum(1 for e in entries for side in ("a", "h")
                                                    if (e[side] or {}).get("source") == "新浪财经MCP"),
             "alpha_sides": sum(1 for e in entries for side in ("a", "h")
                                                 if (e[side] or {}).get("source") == "AlphaPilot"),
             "public_sides": sum(1 for e in entries for side in ("a", "h")
                                                 if (e[side] or {}).get("source") in PUBLIC_SOURCES)}
    return ah_analysis.analyze_group(group)


# ---------------------------------------------------------------- 总取数
#: 按组缓存：{组键: (at, parsed)}——组级 TTL（ah_vp 日K 12h，其余 300s）
_GROUP_CACHE: dict = {}
#: supervisor 观测：连续失败计数（跨轮记忆）；degraded/probe_needed 每轮重算
_HEALTH: dict = {"consecutive": {}, "degraded": [], "probe_needed": []}


def plan() -> list[tuple[str, str, dict, object]]:
    """取数组：(组键, 工具名, 参数, 解析器)——注册表驱动（sina_adapter.SPECS）。

    顺序 = 注册表 fetch_order（实测语义与 12-13 inline 版逐项一致；
    rating/us_flow 的 symbol 走环境变量覆盖，见下）。
    """
    rating_symbol = os.environ.get(RATING_SYMBOL_ENV, "").strip() or "sz000002"
    usflow_symbol = os.environ.get(USFLOW_SYMBOL_ENV, "").strip() or "AAPL"
    out = []
    for spec in _adapter.ADAPTER.single_specs():
        args = dict(spec.args)
        if spec.key == "rating":
            args["symbol"] = rating_symbol
        elif spec.key == "us_flow":
            args["symbol"] = usflow_symbol
        out.append((spec.key, spec.tool, args, PARSERS[spec.parser]))
    return out


def _base() -> dict:
    display = _adapter.ADAPTER.display_config()
    display["ah_target"] = AH_TOP_N
    return {"ok": False, "via": "mcp", "n": 0, "pulled_at": "",
            "errors": {}, "error": "", "ah_target": AH_TOP_N,
            "alphapilot": alphapilot_feeds.status(),
            "display_config": display,
            "health": {"degraded": [], "probe_needed": [], "consecutive": {}}}


def overview(force: bool = False) -> dict:
    """拉全组「市场透视」→ 分组报告（组级降级，永不抛异常）。

    ``{ok, via, n, pulled_at, <各组>, errors, error,
       display_config, health}`` —— 缺失组不带键。

    - registry 驱动：组清单/参数/解析器来自 sina_adapter（唯一事实源）
    - 按组 TTL：单次组 300s、ah_vp 43200s（日K 按 as_of 收敛）
    - fetch 预算：单轮 ≤ adapter.fetch_budget（7 单次 + 60 日K，缓存命中不计）
    - ``force=True`` 绕过组缓存（回归/探针用）
    """
    base = _base()
    session = token = ""
    session_error = ""
    try:
        session, token = _open_session()
    except _McpError as exc:
        session_error = str(exc)
        # 会话失败（无 token / 过期 / 端点异常）不再短路整报：市场透视七组跳过，
        # A+H 量价组继续走 AlphaPilot → 公开源兜底。仅当兜底也全不可用时快败，
        # 保持无 token + 无兜底环境的旧语义（error=no token 立即返回）。
        if not (alphapilot_feeds.enabled() and alphapilot_feeds.is_configured()) \
                and not _public_fallback_enabled():
            base["error"] = str(exc)
            return base

    budget = _adapter.ADAPTER.fetch_budget
    used = 0
    report = dict(base)
    single_keys = [spec.key for spec in _adapter.ADAPTER.single_specs()]
    ttl_by_key = {spec.key: (spec.group_ttl or CACHE_TTL)
                  for spec in _adapter.ADAPTER.specs}
    now = time.time()

    for key, tool, args, parse in plan():
        if not session:
            continue
        cached = _GROUP_CACHE.get(key)
        if not force and cached and now - cached[0] < ttl_by_key[key]:
            report[key] = cached[1]
            continue
        if used >= budget:
            report["errors"][key] = "fetch budget exceeded"
            continue
        try:
            used += 1
            text = _tool_call(tool, args, session, token)
            parsed = parse(text)
            if key in ("rating", "us_flow") and isinstance(parsed, dict):
                parsed["symbol"] = (args.get("symbol") or "")
            _GROUP_CACHE[key] = (now, parsed)
            report[key] = parsed
        except _McpError as exc:
            report["errors"][key] = str(exc)
        except Exception as exc:                      # 解析兜底，不中断其余组
            report["errors"][key] = f"{type(exc).__name__}: {exc}"
    # A+H 量价（多调用组：全 30 对 × A/H 两侧日K → 周/月/季）
    ah_ttl = ttl_by_key["ah_vp"]
    ah_cached = _GROUP_CACHE.get("ah_vp")
    if not force and ah_cached and now - ah_cached[0] < (ah_ttl if ah_cached[1].get("complete_pairs") == len(_pairs()) else min(CACHE_TTL, ah_ttl)):
        report["ah_vp"] = ah_cached[1]
    else:
        try:
            refresh_sides = force or bool(ah_cached and ah_cached[1].get("complete_pairs") == len(_pairs())
                                          and now - ah_cached[0] >= ah_ttl)
            parsed = _fetch_ah_vp(session, token, force=refresh_sides, budget=max(0, budget - used) if session else 0)
            used += parsed.get("attempts", 0)
            _GROUP_CACHE["ah_vp"] = (now, parsed)
            report["ah_vp"] = parsed
        except _McpError as exc:
            report["errors"]["ah_vp"] = str(exc)
        except Exception as exc:
            report["errors"]["ah_vp"] = f"{type(exc).__name__}: {exc}"
    report["fetch_used"] = used
    if "ah_vp" in report:
        report["alphapilot"] = report["ah_vp"].get("alphapilot", report["alphapilot"])
    if session_error:
        report["sina_error"] = session_error
        report["errors"].setdefault("session", session_error)
    if "ah_vp" not in report and alphapilot_feeds.enabled() and alphapilot_feeds.is_configured():
        report["alphapilot"]["error"] = report["errors"].get("ah_vp", "")

    # supervisor：degraded = 本轮失败；probe_needed = 连续失败 ≥2 或 playbook
    # 未覆盖该组（Phase3 知识缺失 → 首败即建议探针）
    covered = _adapter.playbook_covered_groups()
    consecutive = _HEALTH["consecutive"]
    degraded, probe_needed = [], []
    for key in single_keys + ["ah_vp"]:
        if key in report["errors"]:
            consecutive[key] = consecutive.get(key, 0) + 1
            degraded.append(key)
            if consecutive[key] >= _adapter.ADAPTER.probe_needed_after \
                    or key not in covered:
                probe_needed.append(key)
        else:
            consecutive[key] = 0
    report["health"] = {"degraded": degraded, "probe_needed": probe_needed,
                        "consecutive": dict(consecutive)}

    groups = [k for k, *_ in plan() if k in report]
    if "ah_vp" in report:
        groups.append("ah_vp")
    if not groups:
        report["error"] = "; ".join(f"{k}: {v}"
                                    for k, v in report["errors"].items()) \
            or "no groups"
        return report
    report["ok"] = True
    report["n"] = len(groups)
    report["pulled_at"] = time.strftime("%H:%M:%S")
    report["error"] = ""
    return report


# ---------------------------------------------------------------- 缓存 + CLI
_CACHE: dict = {"at": 0.0, "done": False, "report": None}


def overview_report(force: bool = False) -> dict:
    """带缓存的 overview()：结果（含失败）进程内 60s；``force`` 绕过
    报告缓存与组缓存。"""
    if not force and _CACHE.get("done") and \
            time.time() - _CACHE.get("at", 0.0) < REPORT_TTL:
        cached = _CACHE.get("report")
        if isinstance(cached, dict):
            return cached
    try:
        report = overview(force=force)
    except Exception as exc:                         # 永不抛异常
        report = _base()
        report["error"] = f"{type(exc).__name__}: {exc}"
    _CACHE.update({"done": True, "report": report, "at": time.time()})
    return report


def clear_cache() -> None:
    """清报告缓存 + 组缓存 + supervisor 计数（回归/测试）。"""
    _CACHE.update({"done": False, "report": None, "at": 0.0})
    _GROUP_CACHE.clear()
    _AH_SIDE_CACHE.clear()
    _HEALTH["consecutive"].clear()
    _HEALTH["degraded"] = []
    _HEALTH["probe_needed"] = []


def main(argv=None) -> int:
    """命令行：``python3 sina_mcp_feeds.py --check [--json]``。"""
    import argparse
    parser = argparse.ArgumentParser(description="新浪财经 MCP 市场透视自检")
    parser.add_argument("--check", action="store_true", help="拉一次并报告")
    parser.add_argument("--json", action="store_true", help="输出 JSON")
    args = parser.parse_args(argv)
    if not args.check:
        parser.print_help()
        return 0
    report = overview_report(force=True)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=1))
    else:
        print(f"新浪MCP市场透视：{'OK' if report['ok'] else 'FAIL'} "
              f"n={report['n']} pulled_at={report['pulled_at'] or '-'}"
              + (f" error={report['error']}" if report["error"] else ""))
        for key, value in report.get("errors", {}).items():
            print(f"  [组失败] {key}: {value}")
        cb = report.get("cn_breadth")
        if cb:
            print(f"  A股涨跌: 涨{cb['up']} 平{cb['flat']} 跌{cb['down']} "
                  f"共{cb['total']}（{cb['date']}）")
        ub = report.get("us_breadth")
        if ub:
            print(f"  美股涨跌: 涨{ub['rise']} 平{ub['ping']} 跌{ub['fall']}")
        for key in ("cn_hot", "hk_hot"):
            rows = report.get(key) or []
            if rows:
                names = " · ".join(r["name"] for r in rows)
                print(f"  {key}: {names}")
        ev = report.get("events")
        if ev:
            items = " · ".join(f"{i['name']} {i['title']}" for i in ev["items"])
            print(f"  重大事项({ev['date']}): {items}")
        rt = report.get("rating")
        if rt:
            years = " · ".join(f"{y['year']} {y['level']}{y['descrip']}"
                               for y in rt["years"])
            print(f"  信披考评: {years}")
        ah = report.get("ah_vp")
        if ah:
            for pair in ah.get("pairs", []):
                for side in ("a", "h"):
                    data = pair.get(side)
                    if not data:
                        continue
                    bits = []
                    for gran in ("week", "month", "quarter"):
                        metric = data.get(gran)
                        if metric:
                            bits.append(
                                f'{gran} {metric["pct"]:+.2f}%'
                                f'（量{metric["vol_pct"]:+.2f}%）'
                                if metric.get("vol_pct") is not None
                                else f'{gran} {metric["pct"]:+.2f}%')
                        else:
                            bits.append(f"{gran} —")
                    print(f"  {pair['name']}.{side.upper()} "
                          f"{data.get('symbol', '')}: {' · '.join(bits)}")
        uf = report.get("us_flow")
        if uf:
            print(f"  美股资金({uf['symbol'] if 'symbol' in uf else ''}"
                  f"{uf['date']}): 成交额{uf['amount']:.0f} "
                  f"净流入{uf['net']:+.0f}")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
