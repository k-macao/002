"""港股社区热度雷达（7 个标的 · 含指数）

新增独立栏目：挖掘过去 30 天 Reddit、GitHub、Hacker News、𝕏 以及社区媒体/网络平台
（富途牛牛、长桥、东方财富、新浪财经、Substack OrientInk 等）反复讨论的
**7 个港股标的（含 2 个核心指数）**。

设计原则（与 indie_radar.py 保持一致）：
- 纯标准库实现，无第三方依赖。
- 诚实缺口：需要 Key 或沙箱无外网时，实时抓取源如实标注 `skipped` / `error` / `timeout`，
  不编造实时热度数字，也不拿旧数据冒充实时 API 结果。
- 研究快照（`CURATED_TARGETS`）明确标注 `as_of` 日期与来源 URL，每条论点均指向真实报道或讨论。
- 信号整理，不构成投资建议。

命令行用法：
  python3 hk_radar.py             # 输出 JSON 报告
  python3 hk_radar.py --prompt    # 输出 AI 提示词（含 7 个标的与真实来源）
  python3 hk_radar.py --html      # 输出页面 <section> HTML 片段
"""
from __future__ import annotations

import concurrent.futures
import html
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlencode

COLUMN_NAME = "挖掘机技术哪家强？"
DISCLAIMER = (
    "每次整理，不构成投资建议；价格优先实时行情并标注，"
    "取不到用快照并标「非实时」；其余引自来源，不推算补值。"
)

# 栏目级时间节点：按当日动态计算，不再硬编码（避免每次推送停在旧日期）。
# 标的级 price_ref / ytd_ref 是引用真实来源的研究快照：价格行会先被实时行情刷新
# （见 fetch_live_prices），刷新失败才回退快照并标注非实时；ytd_ref 仍为快照口径，
# 其「截至 X 月 X 日」标注不动。
WINDOW_DAYS = 30


def _as_of_today() -> str:
    """栏目 as_of = 当日日期（本地时区，与推送时间一致）。"""
    return datetime.now().strftime("%Y-%m-%d")


def _window_label() -> str:
    """滚动窗口标签：过去 30 天（起 ~ 止），按当日动态计算。"""
    from datetime import timedelta
    end = datetime.now()
    start = end - timedelta(days=WINDOW_DAYS)
    return f"过去 {WINDOW_DAYS} 天（{start.strftime('%Y-%m-%d')} ~ {end.strftime('%Y-%m-%d')}）"

CACHE_TTL = int(os.environ.get("HK_RADAR_CACHE_TTL", "1800"))
FETCH_TIMEOUT = int(os.environ.get("HK_RADAR_TIMEOUT", "10"))
FETCH_BUDGET = int(os.environ.get("HK_RADAR_BUDGET", "15"))

_CACHE: dict[str, Any] = {"ts": 0.0, "live": None}

# 7 个深度调研港股标的（含 2 个指数 + 5 只核心个股）
CURATED_TARGETS: list[dict[str, Any]] = [
    {
        "rank": 1,
        "code": "800000.HK",
        "symbol": "HSI",
        "name": "恒生指数",
        "kind": "index",
        "kind_label": "指数",
        "price_ref": "22,674.88 点（12月24日午盘）",
        "ytd_ref": "约 -12.87%（截至12月14日）",
        "heat_tier": "极高",
        "platforms": ["社区媒体", "Reddit", "𝕏", "东方财富"],
        "thesis": "在美债 10Y 重返 5%、美联储 2027 年 1 月加息预期升温（约 81%-83%）背景下，恒指于 22,000 点附近反复拉锯并重返 20 日均线（22,377 点）。",
        "catalyst": "南向资金逢低托底（部分交易日净买入 90-103 亿港元）叠加互联网巨头 AI 商业化预期推动修复。",
        "risk": "高美债收益率压制估值弹性，若外资继续净流出或美联储再超预期转鹰，指数仍面临二次探底。",
        "bull_view": "高股息红利资产（五大行等）创新高提供防御垫，估值处于历史低位区间。",
        "bear_view": "内需与盈利修复斜率仍偏缓，短期反弹更偏超跌修复而非趋势反转。",
        "sources": [
            {
                "title": "US Export Curbs and GPT-Ada Claim Split Hong Kong (2026-12-22)",
                "platform": "Substack · OrientInk",
                "url": "https://orientink.substack.com/p/us-export-curbs-and-gpt-ada-claim",
            },
            {
                "title": "港股午评：香港恒生指数涨0.36% (2026-12-24)",
                "platform": "财联社 / 腾讯新闻",
                "url": "https://news.qq.com/rain/a/20261224A08WTB00",
            },
            {
                "title": "Year in Review | 2026 Hong Kong Stock Market Sector Recap",
                "platform": "富途牛牛 Futunn",
                "url": "https://news.futunn.com/en/post/1007339096/year-in-review-2026-hong-kong-stock-market-sector-recap",
            },
        ],
    },
    {
        "rank": 2,
        "code": "800700.HK",
        "symbol": "HSTECH",
        "name": "恒生科技指数",
        "kind": "index",
        "kind_label": "指数",
        "price_ref": "3,618.08 点（12月24日午盘）",
        "ytd_ref": "约 -34.14%（截至12月14日）",
        "heat_tier": "极高",
        "platforms": ["社区媒体", "Reddit", "𝕏", "东方财富"],
        "thesis": "12 月 7 日完成重大扩容，成份股从 30 只增至 50 只（新增中际旭创、宁德时代、立讯精密、优必选、禾赛-W 等硬科技标的），触发约 12% 被动调仓。",
        "catalyst": "PE-TTM 约 17.17 倍（近 10 年 2.8% 分位），Michael Burry 公开看多，扩容后从“文娱平台”转向“泛硬科技+AI核心资产”。",
        "risk": "美国《2026 出口管制现代化法案》与 OpenAI GPT-Ada 推理降本叙事，短期压制算力与半导体权重股。",
        "bull_view": "低于近 10 年 97% 以上时间的极端低估值 + 扩容提升硬科技含量。",
        "bear_view": "外围芯片管制与高利率双重压制，反弹易在 3,600-3,700 点区域反复。",
        "sources": [
            {
                "title": "港股，重大调整！明日生效！（恒科扩容 30→50 只）",
                "platform": "券商中国 / 东方财富",
                "url": "https://finance.eastmoney.com/a/202612063948493766.html",
            },
            {
                "title": "港股三大指数集体回落，恒科估值10年低位",
                "platform": "金融界",
                "url": "https://fund.jrj.com.cn/2026/12/16105659525398.shtml",
            },
        ],
    },
    {
        "rank": 3,
        "code": "00700.HK",
        "symbol": "TENCENT",
        "name": "腾讯控股",
        "kind": "stock",
        "kind_label": "个股",
        "price_ref": "HK$357（12月24日早盘）",
        "ytd_ref": "约 -40%（截至12月14日）",
        "heat_tier": "极高",
        "platforms": ["社区媒体", "Reddit", "Hacker News", "𝕏"],
        "thesis": "全市场流动性与讨论度绝对核心；即便在 12 月 22 日南向整体净卖出背景下，腾讯仍逆势获 HK$22.62 亿净流入。",
        "catalyst": "首个金融 Personal Agent「Rena 览财」月底上线预期 + 计划采购 Intel Crescent Island AI 芯片，市场重估生态级 AI 商业化。",
        "risk": "AI 资本开支短期侵蚀自由现金流，叠加海外算力采购政策不确定性。",
        "bull_view": "社交/游戏护城河最稳，AI Agent 直接接入微信与金融场景变现路径最清晰。",
        "bear_view": "CapEx 上行周期下利润增速承压，反弹受外围宏观利率掣肘。",
        "sources": [
            {
                "title": "港股大爆发！（腾讯领涨 + Rena 览财预期）",
                "platform": "格隆汇 / 新浪财经",
                "url": "https://finance.sina.com.cn/stock/bxjj/2026-12-23/doc-inkfasik7836078.shtml",
            },
            {
                "title": "Hang Seng Index Trend | Morning Session Up 477 Points",
                "platform": "长桥 Longbridge",
                "url": "https://longbridge.com/en/news/309552340",
            },
        ],
    },
    {
        "rank": 4,
        "code": "09988.HK",
        "symbol": "BABA",
        "name": "阿里巴巴-W",
        "kind": "stock",
        "kind_label": "个股",
        "price_ref": "HK$83.4（12月24日早盘）",
        "ytd_ref": "约 -40%（截至12月14日）",
        "heat_tier": "高",
        "platforms": ["Reddit", "𝕏", "社区媒体", "GitHub"],
        "thesis": "海外 Reddit/ValueInvesting 与中文社区长期高频争论的“深度价值 vs 资本开支陷阱”标的，12 月波动剧烈。",
        "catalyst": "阿里云与 AI 基础设施持续投入，市场关注其采购 Intel Crescent Island AI 芯片后的推理成本优化。",
        "risk": "电商增速放缓与 AI 资本开支攀升，且在 12 月 22 日美出口管制冲击下录得南向净流出。",
        "bull_view": "低估值叠加云与开源大模型生态影响力（GitHub 活跃度高）。",
        "bear_view": "模型开源不等于短期利润兑现，电商主业面临激烈竞争。",
        "sources": [
            {
                "title": "Hong Kong Stock Market Trends (2026-12-24)",
                "platform": "长桥 Longbridge",
                "url": "https://longbridge.com/en/news/309644458",
            },
            {
                "title": "r/ValueInvesting: Chinese tech stocks & 9988.HK discussion",
                "platform": "Reddit",
                "url": "https://www.reddit.com/r/ValueInvesting/comments/1jdd3d7/i_am_a_value_us_stock_investor_from_china/",
            },
        ],
    },
    {
        "rank": 5,
        "code": "03690.HK",
        "symbol": "MEITUAN",
        "name": "美团-W",
        "kind": "stock",
        "kind_label": "个股",
        "price_ref": "HK$71.2（12月24日早盘）",
        "ytd_ref": "约 -30%（截至12月14日）",
        "heat_tier": "高",
        "platforms": ["社区媒体", "Reddit", "𝕏"],
        "thesis": "机构与社区共识度较高的“EPS 触底改善”候选标的，Michael Burry 公开点名关注其风险收益比。",
        "catalyst": "国信证券 12 月互联网策略优先推荐美团，关注本地生活盈利能力修复。",
        "risk": "外卖行业竞争加剧与内需消费复苏偏缓，短期压制客单价与利润率。",
        "bull_view": "即时配送履约网络壁垒深，若竞争缓和则利润弹性最大。",
        "bear_view": "宏观偏弱环境下，消费平台估值修复需要连续两个季度数据验证。",
        "sources": [
            {
                "title": "Year in Review | Michael Burry bullish on Meituan & JD",
                "platform": "富途牛牛 Futunn",
                "url": "https://news.futunn.com/en/post/1007339096/year-in-review-2026-hong-kong-stock-market-sector-recap",
            },
            {
                "title": "港股，重大调整！（国信证券12月策略推荐美团）",
                "platform": "券商中国 / 东方财富",
                "url": "https://finance.eastmoney.com/a/202612063948493766.html",
            },
        ],
    },
    {
        "rank": 6,
        "code": "01810.HK",
        "symbol": "XIAOMI",
        "name": "小米集团-W",
        "kind": "stock",
        "kind_label": "个股",
        "price_ref": "HK$24.86（12月24日早盘）",
        "ytd_ref": "约 -35%（截至12月14日）",
        "heat_tier": "高",
        "platforms": ["社区媒体", "𝕏", "Reddit"],
        "thesis": "成交额长期位居港股前列（12 月 14 日成交 HK$38.4 亿居第二），是“手机+智能EV+生态”多线叙事代表。",
        "catalyst": "12 月 24 日斥资 HK$7.79 亿增持中创新航 (03931.HK)，强化汽车供应链绑定。",
        "risk": "2027 年新能源车渗透率见顶与价格战担忧拖累整车估值。",
        "bull_view": "现金流与硬件生态协同强，新能源车板块分化中仍具品牌溢价。",
        "bear_view": "年内回撤后上方套牢盘较重，EV 竞争加剧可能挤压毛利率。",
        "sources": [
            {
                "title": "HK Close: Xiaomi Turnover HK$3.84B Ranks #2 (2026-12-14)",
                "platform": "长桥 Longbridge",
                "url": "https://longbridge.com/en/news/308643565",
            },
            {
                "title": "Hong Kong Stock Market Trends (Xiaomi HK$779M CALB stake)",
                "platform": "长桥 Longbridge",
                "url": "https://longbridge.com/en/news/309644458",
            },
        ],
    },
    {
        "rank": 7,
        "code": "00981.HK",
        "symbol": "SMIC",
        "name": "中芯国际",
        "kind": "stock",
        "kind_label": "个股",
        "price_ref": "HK$44.34（12月24日早盘）",
        "ytd_ref": "近5日急跌约 11%（截至12月23日）",
        "heat_tier": "高",
        "platforms": ["社区媒体", "Hacker News", "GitHub", "𝕏"],
        "thesis": "12 月多空分歧最剧烈的硬科技标的：一方面受美国《2026 出口管制现代化法案》与 GPT-Ada 冲击急跌，另一方面承载国产替代核心预期。",
        "catalyst": "国产算力与晶圆代工替代逻辑未改，跌回 20 日低点附近后社区开始博弈情绪超跌修复。",
        "risk": "PE 约 71.4 倍估值并不便宜，叠加南向资金在 12 月 22-23 日集中净卖出与 BIS 新规扰动。",
        "bull_view": "政策底与国产替代刚需支撑长期订单可见度。",
        "bear_view": "短期高估值遇上出口管制升级，情绪退潮阶段不宜盲目左侧抄底。",
        "sources": [
            {
                "title": "Papa Ba's Investment Diary: SMIC falls 11% in 5 sessions (PE 71.43)",
                "platform": "长桥 Longbridge",
                "url": "https://longbridge.com/en/topics/45990781",
            },
            {
                "title": "US Export Curbs and GPT-Ada Claim: SMIC slides >6%",
                "platform": "Substack · OrientInk",
                "url": "https://orientink.substack.com/p/us-export-curbs-and-gpt-ada-claim",
            },
        ],
    },
]

# 实时公开信号源（无 Key 即可探测；受限环境如实标注 error/timeout/skipped）
LIVE_SOURCES: list[dict[str, str]] = [
    {
        "key": "hn_hk_stocks",
        "name": "Hacker News (Algolia)",
        "url": "https://hn.algolia.com/api/v1/search_by_date?query=Hang%20Seng%20OR%20Tencent%20OR%20Alibaba&tags=story&hitsPerPage=5",
        "kind": "json_hn",
    },
    {
        "key": "github_hk_quant",
        "name": "GitHub Search (HK stocks)",
        "url": "https://api.github.com/search/repositories?q=hong+kong+stock+OR+hsi+OR+hstech&sort=updated&per_page=5",
        "kind": "json_gh",
    },
    {
        "key": "reddit_chinastocks",
        "name": "Reddit r/ChinaStocks",
        "url": "https://www.reddit.com/r/ChinaStocks/search.json?q=HSI%20OR%20HSTECH%20OR%20Tencent%20OR%200700&restrict_sr=1&sort=new&t=month&limit=5",
        "kind": "json_reddit",
    },
    {
        "key": "x_twitter",
        "name": "𝕏 (Twitter API)",
        "url": "",
        "kind": "needs_key",
    },
]


def _fetch_one_source(src: dict[str, str]) -> dict[str, Any]:
    if src["kind"] == "needs_key":
        if not os.environ.get("X_BEARER_TOKEN"):
            return {
                "key": src["key"],
                "name": src["name"],
                "status": "skipped",
                "count": 0,
                "note": "未配置 X_BEARER_TOKEN，跳过实时抓取（已保留研究快照引用）",
                "items": [],
            }
    req = urllib.request.Request(
        src["url"],
        headers={"User-Agent": "hk-radar-mvp/1.0 (+https://github.com/k-macao/002)"},
    )
    try:
        with urllib.request.urlopen(req, timeout=FETCH_TIMEOUT) as resp:
            raw = resp.read(256_000).decode("utf-8", errors="replace")
            data = json.loads(raw)
    except urllib.error.HTTPError as e:
        return {
            "key": src["key"],
            "name": src["name"],
            "status": "error",
            "count": 0,
            "note": f"HTTP {e.code}",
            "items": [],
        }
    except Exception as e:  # noqa: BLE001
        return {
            "key": src["key"],
            "name": src["name"],
            "status": "error",
            "count": 0,
            "note": type(e).__name__,
            "items": [],
        }

    items: list[dict[str, Any]] = []
    if src["kind"] == "json_hn":
        for hit in (data.get("hits") or [])[:5]:
            title = str(hit.get("title") or "").strip()
            url = hit.get("url") or f"https://news.ycombinator.com/item?id={hit.get('objectID')}"
            if title:
                items.append({
                    "title": title,
                    "url": url,
                    "points": hit.get("points") or 0,
                    "source": src["name"],
                })
    elif src["kind"] == "json_gh":
        for repo in (data.get("items") or [])[:5]:
            name = str(repo.get("full_name") or "").strip()
            url = repo.get("html_url") or ""
            if name and url:
                items.append({
                    "title": name,
                    "url": url,
                    "points": repo.get("stargazers_count") or 0,
                    "source": src["name"],
                })
    elif src["kind"] == "json_reddit":
        children = ((data.get("data") or {}).get("children")) or []
        for ch in children[:5]:
            d = ch.get("data") or {}
            title = str(d.get("title") or "").strip()
            permalink = d.get("permalink") or ""
            if title and permalink:
                items.append({
                    "title": title,
                    "url": f"https://www.reddit.com{permalink}",
                    "points": d.get("score") or 0,
                    "source": src["name"],
                })

    return {
        "key": src["key"],
        "name": src["name"],
        "status": "ok" if items else "empty",
        "count": len(items),
        "note": f"{len(items)} 条" if items else "抓通但近 30 天无匹配条目",
        "items": items,
    }


def collect_live_signals(force: bool = False) -> list[dict[str, Any]]:
    now = time.time()
    if not force and _CACHE["live"] is not None and (now - _CACHE["ts"]) < CACHE_TTL:
        return _CACHE["live"]

    results: list[dict[str, Any]] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(LIVE_SOURCES)) as ex:
        futs = {ex.submit(_fetch_one_source, src): src for src in LIVE_SOURCES}
        done, not_done = concurrent.futures.wait(futs.keys(), timeout=FETCH_BUDGET)
        for fut in done:
            results.append(fut.result())
        for fut in not_done:
            src = futs[fut]
            results.append({
                "key": src["key"],
                "name": src["name"],
                "status": "timeout",
                "count": 0,
                "note": f"超过整轮预算 {FETCH_BUDGET}s",
                "items": [],
            })
            fut.cancel()

    order = {s["key"]: i for i, s in enumerate(LIVE_SOURCES)}
    results.sort(key=lambda r: order.get(r["key"], 99))
    _CACHE["ts"] = now
    _CACHE["live"] = results
    return results


# ---------------------------------------------------------------- 价格实时刷新
# 其它模块同款拼法（ah_pairs._h_quotes / sources._HK_INDICES）：东方财富批量行情
# ulist（指数市场位 100、港股个股市场位 116）主源，腾讯证券批量行情备用。
# 一次请求取全 7 个标的；任一源失败不抛异常，取不到的标的回退研究快照并标注。
EM_ULIST_URL = "https://push2.eastmoney.com/api/qt/ulist.np/get"
EM_UT = "fa5fd1943c7b386f172d6893dbfba10b"      # 与 ah_pairs/sources 同值，东财批量行情必带
TX_QUOTE_URL = "https://qt.gtimg.cn/q="
PRICE_SOURCE_EM = "东方财富实时行情"
PRICE_SOURCE_TX = "腾讯证券行情"
PRICE_SOURCE_SNAPSHOT = "研究快照"
_QUOTE_TIMEOUT = int(os.environ.get("HK_RADAR_QUOTE_TIMEOUT", "6"))
_PRICE_TTL = int(os.environ.get("HK_RADAR_PRICE_TTL", "600"))
_PRICE_CACHE: dict[str, Any] = {"ts": 0.0, "quotes": {}}
_QUOTE_UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 hk-radar/1.0"

_INDEX_SECIDS = {"800000.HK": "100.HSI", "800700.HK": "100.HSTECH"}
_INDEX_TX = {"800000.HK": "hkHSI", "800700.HK": "hkHSTECH"}


def _http_get_json(url: str, params: dict | None = None) -> dict:
    full = f"{url}?{urlencode(params)}" if params else url
    req = urllib.request.Request(full, headers={"User-Agent": _QUOTE_UA})
    with urllib.request.urlopen(req, timeout=_QUOTE_TIMEOUT) as resp:
        return json.loads(resp.read().decode("utf-8", "replace"))


def _http_get_text(url: str) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": _QUOTE_UA})
    with urllib.request.urlopen(req, timeout=_QUOTE_TIMEOUT) as resp:
        return resp.read().decode("utf-8", "replace")


GET_JSON = _http_get_json                       # 测试注入点（与 ah_pairs 同惯例）
GET_TEXT = _http_get_text


def _num(value: Any):
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = float(str(value).strip())
    except (TypeError, ValueError):
        return None
    return number if number == number and number not in (float("inf"), float("-inf")) else None


def _em_secid(code: str) -> str:
    return _INDEX_SECIDS.get(code) or "116." + code.split(".")[0]


def _tx_symbol(code: str) -> str:
    return _INDEX_TX.get(code) or "hk" + code.split(".")[0]


def _quote_date_from_ts(ts: Any) -> str:
    """东财 f86（秒级时间戳）→ 北京时间日期；不可用时回退当日。"""
    epoch = _num(ts)
    if epoch and epoch > 0:
        try:
            return datetime.fromtimestamp(int(epoch),
                                          tz=timezone(timedelta(hours=8))).strftime("%Y-%m-%d")
        except (OverflowError, OSError, ValueError):
            pass
    return datetime.now().strftime("%Y-%m-%d")


def _fetch_prices_eastmoney(codes: list[str]) -> dict[str, dict[str, Any]]:
    secids = ",".join(_em_secid(c) for c in codes)
    payload = GET_JSON(EM_ULIST_URL, {
        "ut": EM_UT, "fltt": 2, "invt": 2,
        "fields": "f12,f13,f14,f43,f60,f170,f86",
        "secids": secids,
    })
    diff = (((payload or {}).get("data") or {}).get("diff")) or []
    by_secid = {_em_secid(c): c for c in codes}
    quotes: dict[str, dict[str, Any]] = {}
    for row in diff if isinstance(diff, list) else []:
        if not isinstance(row, dict):
            continue
        code = by_secid.get(f"{row.get('f13')}.{row.get('f12')}")
        price = _num(row.get("f43"))
        if not code or price is None or price <= 0:
            continue
        prev = _num(row.get("f60"))
        pct = _num(row.get("f170"))
        if pct is None and prev:
            pct = round((price - prev) / prev * 100, 2)
        quotes[code] = {"price": price, "prev": prev, "pct": pct,
                        "date": _quote_date_from_ts(row.get("f86")),
                        "source": PRICE_SOURCE_EM}
    return quotes


def _parse_tx_quote_date(raw: str) -> tuple[str, Any]:
    """腾讯行情第 31 字段（``YYYY/MM/DD HH:MM:SS``）→ (日期, 时间戳)；解析失败回退当日。"""
    text = (raw or "").strip()
    try:
        dt = datetime.strptime(text, "%Y/%m/%d %H:%M:%S")
        return dt.strftime("%Y-%m-%d"), dt.replace(
            tzinfo=timezone(timedelta(hours=8))).timestamp()
    except (TypeError, ValueError):
        return datetime.now().strftime("%Y-%m-%d"), None


def _fetch_prices_tencent(codes: list[str]) -> dict[str, dict[str, Any]]:
    url = TX_QUOTE_URL + ",".join(_tx_symbol(c) for c in codes)
    text = GET_TEXT(url)
    quotes: dict[str, dict[str, Any]] = {}
    for code in codes:
        market_code = _tx_symbol(code)
        marker = f'v_{market_code}="'
        start = text.find(marker)
        if start < 0:
            continue
        body = text[start + len(marker):].split('"', 1)[0]
        fields = body.split("~")
        if len(fields) < 5:
            continue
        price = _num(fields[3])
        if price is None or price <= 0:
            continue
        prev = _num(fields[4])
        pct = round((price - prev) / prev * 100, 2) if prev else None
        date, _ts = _parse_tx_quote_date(fields[30] if len(fields) > 30 else "")
        quotes[code] = {"price": price, "prev": prev, "pct": pct,
                        "date": date, "source": PRICE_SOURCE_TX}
    return quotes


def fetch_live_prices(codes: list[str] | None = None, force: bool = False) -> dict[str, dict[str, Any]]:
    """7 个标的（缺省全量）的最新行情：东财批量主源 → 腾讯批量备用。

    返回 ``{code: {price, prev, pct, date, source}}``；全部失败返回 ``{}``
    （调用方回退研究快照并标注）。结果进程内缓存 ``HK_RADAR_PRICE_TTL`` 秒
    （失败也缓存，避免容量收敛多次渲染时反复等超时）；``force=True`` 绕过缓存。
    永不抛异常。
    """
    wanted = list(codes) if codes else [t["code"] for t in CURATED_TARGETS]
    now = time.time()
    cached = _PRICE_CACHE.get("quotes") or {}
    if not force and _PRICE_CACHE.get("ts") and (now - _PRICE_CACHE["ts"]) < _PRICE_TTL:
        return {c: cached[c] for c in wanted if c in cached}
    quotes: dict[str, dict[str, Any]] = {}
    try:
        quotes = _fetch_prices_eastmoney(wanted)
    except Exception:                       # noqa: BLE001  降级备用源
        quotes = {}
    missing = [c for c in wanted if c not in quotes]
    if missing:
        try:
            quotes.update(_fetch_prices_tencent(missing))
        except Exception:                   # noqa: BLE001  如实回退快照
            pass
    picked = {c: quotes[c] for c in wanted if c in quotes}
    _PRICE_CACHE.update({"ts": now, "quotes": picked})
    return picked


def clear_price_cache() -> None:
    """清价格缓存（测试隔离用）。"""
    _PRICE_CACHE.update({"ts": 0.0, "quotes": {}})


def _fmt_stock_price(value: float) -> str:
    return f"{value:.2f}".rstrip("0").rstrip(".")


def _apply_live_prices(target: dict[str, Any], quotes: dict[str, Any]) -> dict[str, Any]:
    """单个标的的拷贝：命中实时行情 → 刷新 price_ref 并记来源/日期；未命中 → 快照标注。"""
    item = dict(target)
    quote = quotes.get(item.get("code")) if isinstance(quotes, dict) else None
    price = (quote or {}).get("price") if isinstance(quote, dict) else None
    item["price_snapshot_ref"] = item.get("price_ref")
    if isinstance(price, (int, float)) and price > 0:
        date = str(quote.get("date") or datetime.now().strftime("%Y-%m-%d"))
        if item.get("kind") == "index":
            item["price_ref"] = f"{price:,.2f} 点（{date}最新）"
        else:
            item["price_ref"] = f"HK${_fmt_stock_price(price)}（{date}最新）"
        item["price_live"] = True
        item["price_source"] = str(quote.get("source") or PRICE_SOURCE_EM)
        item["price_as_of"] = date
        item["price_pct"] = quote.get("pct")
    else:
        item["price_live"] = False
        item["price_source"] = PRICE_SOURCE_SNAPSHOT
        item["price_ref"] = f"{item.get('price_ref') or ''}·研究快照（非实时）"
    return item


def _price_freshness_note(targets: list[dict[str, Any]]) -> str:
    """标题行的价格新鲜度短句（来源/日期在各标的 price_source/price_as_of 字段；
    句首固定「；价格」以便最紧容量档可整句剥除，见 sources._render_hk_radar）。"""
    live = [t for t in targets if t.get("price_live")]
    if not targets:
        return ""
    if len(live) == len(targets):
        dates = sorted({str(t.get("price_as_of")) for t in live if t.get("price_as_of")})
        tail = f"（{'/'.join(dates)}）" if dates else ""
        return f"；价格已刷新 {len(live)}/{len(targets)}{tail}"
    if live:
        return f"；价格刷新 {len(live)}/{len(targets)}，余为快照（已标注）"
    return "；价格未刷新，用快照（已标注非实时）"


def build_report(include_live: bool = False, force_live: bool = False,
                 include_prices: bool = False) -> dict[str, Any]:
    """栏目报告。``include_prices=True`` 时用实时行情刷新各标的 price_ref
    （``discover_fresh`` 默认开启；静态快照路径保持离线、快照价已标注非实时）。"""
    live_sources = collect_live_signals(force=force_live) if include_live else []
    live_ok = sum(1 for s in live_sources if s["status"] == "ok")
    live_items = sum(s["count"] for s in live_sources)
    indices = [t for t in CURATED_TARGETS if t["kind"] == "index"]
    stocks = [t for t in CURATED_TARGETS if t["kind"] == "stock"]
    quotes = fetch_live_prices() if include_prices else {}
    targets = [_apply_live_prices(t, quotes) for t in CURATED_TARGETS]
    prices_live = sum(1 for t in targets if t.get("price_live"))

    headline = (
        f"锁定 {len(CURATED_TARGETS)} 个港股高热标的"
        f"（{len(indices)} 个指数 + {len(stocks)} 只个股），"
        "主线聚焦「恒科 30→50 扩容 + AI Agent 商业化 vs 美出口管制与高利率」"
    )
    if include_live:
        headline += f"；实时探测 {live_ok}/{len(live_sources)} 源可用（{live_items} 条）"
    if include_prices:
        headline += _price_freshness_note(targets)

    return {
        "column": COLUMN_NAME,
        "as_of": _as_of_today(),
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "window": _window_label(),
        "mode": "curated_plus_live" if include_live else "curated_snapshot",
        "headline": headline,
        "counts": {
            "targets": len(CURATED_TARGETS),
            "indices": len(indices),
            "stocks": len(stocks),
            "live_sources_total": len(live_sources),
            "live_sources_ok": live_ok,
            "live_items": live_items,
            "prices_live": prices_live,
            "prices_total": len(targets),
        },
        "targets": targets,
        "live_sources": live_sources,
        "disclaimer": DISCLAIMER,
    }


TICKER_LEXICON: dict[str, list[str]] = {
    "800000.HK": ["hang seng index", "hsi", "恒生指数", "800000"],
    "800700.HK": ["hang seng tech", "hstech", "恒生科技", "800700"],
    "00700.HK": ["tencent", "0700", "00700", "tcehy", "腾讯"],
    "09988.HK": ["alibaba", "baba", "9988", "09988", "阿里"],
    "03690.HK": ["meituan", "3690", "03690", "美团"],
    "01810.HK": ["xiaomi", "1810", "01810", "小米"],
    "00981.HK": ["smic", "0981", "00981", "中芯国际"],
}


def discover_fresh(force: bool = True, include_prices: bool = True) -> dict[str, Any]:
    """每次新鲜出炉挖掘 7 个港股标的（含指数），再推入内容栏目。

    优先使用实时公开源（Hacker News / GitHub / Reddit / 𝕏）命中的最新讨论条目
    对候选池重新打分排序；当环境无外网或源不可用时，如实标注 fallback_snapshot。
    价格行默认同步刷新实时行情（include_prices，缓存 TTL 见 fetch_live_prices），
    刷新失败时快照价已标注非实时——不再拿写死的旧价冒充当日价。
    """
    live_sources = collect_live_signals(force=force)
    all_hits: list[dict[str, Any]] = []
    for src in live_sources:
        if src.get("status") == "ok":
            all_hits.extend(src.get("items") or [])

    scored: list[tuple[int, int, dict[str, Any]]] = []
    for idx, t in enumerate(CURATED_TARGETS):
        kws = TICKER_LEXICON.get(t["code"], [t["name"].lower(), t["symbol"].lower()])
        live_score = 0
        matched_hits: list[dict[str, Any]] = []
        for h in all_hits:
            title_low = (h.get("title") or "").lower()
            if any(k in title_low for k in kws):
                live_score += 1 + int(h.get("points") or 0)
                matched_hits.append(h)
        item = dict(t)
        item["live_hits"] = matched_hits[:3]
        item["live_score"] = live_score
        scored.append((live_score, -idx, item))

    scored.sort(key=lambda x: (x[0], x[1]), reverse=True)
    quotes = fetch_live_prices() if include_prices else {}
    fresh_targets: list[dict[str, Any]] = []
    for rank, (_, _, item) in enumerate(scored[:7], start=1):
        item = _apply_live_prices(item, quotes)
        item["rank"] = rank
        fresh_targets.append(item)
    prices_live = sum(1 for t in fresh_targets if t.get("price_live"))

    live_ok = sum(1 for s in live_sources if s["status"] == "ok")
    live_items = sum(s["count"] for s in live_sources)
    is_fresh = live_ok > 0 and live_items > 0
    indices = [t for t in fresh_targets if t["kind"] == "index"]
    stocks = [t for t in fresh_targets if t["kind"] == "stock"]

    freshness_note = (
        f"新鲜出炉：已实时扫描 {live_ok}/{len(live_sources)} 源、捕获 {live_items} 条讨论并重新排序"
        if is_fresh
        else f"离线快照：本次实时探测 {live_ok}/{len(live_sources)} 源可用，已按最近一次调研快照保底呈现"
    )

    return {
        "column": COLUMN_NAME,
        "as_of": _as_of_today(),
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "window": _window_label(),
        "mode": "fresh_live" if is_fresh else "fallback_snapshot",
        "freshness_note": freshness_note,
        "headline": (f"{freshness_note}；当前推送 {len(fresh_targets)} 个标的"
                     f"（{len(indices)} 指数 + {len(stocks)} 个股）"
                     + (_price_freshness_note(fresh_targets) if include_prices else "")),
        "counts": {
            "targets": len(fresh_targets),
            "indices": len(indices),
            "stocks": len(stocks),
            "live_sources_total": len(live_sources),
            "live_sources_ok": live_ok,
            "live_items": live_items,
            "prices_live": prices_live,
            "prices_total": len(fresh_targets),
        },
        "targets": fresh_targets,
        "live_sources": live_sources,
        "disclaimer": DISCLAIMER,
    }


def prompt_today() -> str:
    report = build_report(include_live=False)
    lines = [
        f"你是港股社区研究助手。请基于以下 {report['window']} 的 7 个港股高热标的（含 2 个指数），",
        "输出结构化周报，严格遵守：",
        "1. 不编造价格、成交额、估值分位或财报数字；只引用下面给出的事实。",
        "2. 每个标的必须同时写出多头逻辑、空头风险与一个可验证的观察指标。",
        "3. 不构成投资建议。",
        "",
        f"标的清单（{report['as_of']}）：",
    ]
    for t in report["targets"]:
        src_urls = "；".join(f"{s['platform']}: {s['url']}" for s in t["sources"])
        lines.append(
            f"{t['rank']}. [{t['kind_label']}] {t['name']} ({t['code']} / {t['symbol']}) | "
            f"参考价：{t['price_ref']} | 年内：{t['ytd_ref']} | 平台：{'/'.join(t['platforms'])}\n"
            f"   核心主线：{t['thesis']}\n"
            f"   催化：{t['catalyst']}\n"
            f"   风险：{t['risk']}\n"
            f"   来源：{src_urls}"
        )
    return "\n".join(lines)


def _esc(s: Any) -> str:
    return html.escape(str(s or ""), quote=True)


def render_section_html(report: dict[str, Any] | None = None) -> str:
    rep = report or build_report(include_live=False)
    counts = rep["counts"]
    cards_html: list[str] = []
    for t in rep["targets"]:
        badge = "指数" if t["kind"] == "index" else "个股"
        plat_html = "".join(
            f'<span class="hk-radar-plat">{_esc(p)}</span>' for p in t["platforms"]
        )
        src_html = "".join(
            f'<a href="{_esc(s["url"])}" target="_blank" rel="noopener noreferrer">'
            f'{_esc(s["platform"])}</a>'
            for s in t["sources"]
        )
        cards_html.append(
            f'<div class="radar-module hk-radar-card" data-code="{_esc(t["code"])}">'
            f'<h3><span class="radar-no">{t["rank"]}</span>{_esc(t["name"])}'
            f' <small class="hk-radar-code">{_esc(t["code"])}</small>'
            f' <span class="hk-radar-badge hk-radar-badge-{_esc(t["kind"])}">{badge}</span></h3>'
            f'<p class="hk-radar-meta">{_esc(t["price_ref"])} · 年内 {_esc(t["ytd_ref"])}</p>'
            f'<p class="hk-radar-thesis">{_esc(t["thesis"])}</p>'
            f'<p class="hk-radar-kv"><b>催化：</b>{_esc(t["catalyst"])}</p>'
            f'<p class="hk-radar-kv"><b>风险：</b>{_esc(t["risk"])}</p>'
            f'<div class="hk-radar-plats">{plat_html}</div>'
            f'<div class="hk-radar-srcs">来源：{src_html}</div>'
            f'</div>'
        )
    return (
        f'<section class="pixel-section" id="hkRadarSection" data-column="{_esc(rep["column"])}">'
        '<div class="pixel-section-head">'
        f'<div><h2>{_esc(rep["column"])}</h2></div>'
        f'<span class="ai-pill" id="hkRadarPill">{counts["targets"]} 个标的（{counts["indices"]} 指数 + {counts["stocks"]} 个股）· 近 30 天</span>'
        '</div>'
        '<article class="insight-card">'
        f'<p class="quant-summary" id="hkRadarSummary"><mark class="num">{_esc(rep["as_of"])}</mark>'
        f'{_esc(rep["headline"])}</p>'
        f'<div class="radar-modules hk-radar-grid" id="hkRadarGrid">{"".join(cards_html)}</div>'
        '<div class="insight-foot" data-meta="1">'
        f'<span>{_esc(rep["disclaimer"])} 实时接口见 <code>/api/hk-radar</code>，'
        '提示词见 <code>/api/hk-radar?format=prompt</code>。</span>'
        '</div>'
        '</article>'
        '</section>'
    )


def main(argv: list[str] | None = None) -> int:
    args = argv if argv is not None else sys.argv[1:]
    if "--prompt" in args:
        print(prompt_today())
        return 0
    if "--html" in args:
        print(render_section_html(build_report(include_live="--live" in args)))
        return 0
    rep = build_report(include_live="--live" in args, force_live="--force" in args)
    print(json.dumps(rep, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
