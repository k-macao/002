"""港股社区热度雷达（动态选股 · 含指数锚）

新增独立栏目：扫描过去 30 天 Reddit、GitHub、Hacker News、𝕏 以及社区媒体/网络平台
（富途牛牛、长桥、东方财富、新浪财经、Substack OrientInk 等）的讨论，
从候选池中**动态选出**港股高热标的（默认 7 个：2 个锚定指数 + 5 只动态个股）。

底层架构（四层）：
- 目录层：`CURATED_TARGETS` 核心 7（含深度调研画像，仅作先验与回退）+
  `CANDIDATE_POOL` 动态候选池（代码/名称/主题/别名/ADR 代号）；
- 信号层：宽口径实时源（HN/GitHub/Reddit，条目带时间戳），不再用写死公司名
  的窄查询绑架发现面；
- 评分层：代码直提 / ADR 代号 / 别名匹配 → 对数热度 + 时效衰减 +
  跨平台共振 + 代码直提加权 + 核心先验 + 上期入选历史迟滞；
- 选择层：指数锚定恒定入选，个股按最终分动态 TopN（`HK_RADAR_TOP_N`），
  新入选者画像由命中证据合成；无信号时按先验回退核心 7。

设计原则（与 indie_radar.py 保持一致）：
- 纯标准库实现，无第三方依赖。
- 诚实缺口：需要 Key 或沙箱无外网时，实时抓取源如实标注 `skipped` / `error` / `timeout`，
  不编造实时热度数字，也不拿旧数据冒充实时 API 结果。
- 研究快照（`CURATED_TARGETS`）明确标注 `as_of` 日期与来源 URL，每条论点均指向真实报道或讨论。
- 价格优先实时行情刷新（东方财富主源 → 腾讯备用源），取不到才回退快照并标「非实时」。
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
import math
import os
import re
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

# ---------------------------------------------------------------- 候选池（动态选股目录层）
# 动态选股的发现面：不再写死「就这 7 个」。核心 7（`core=True`）的完整画像仍来自
# CURATED_TARGETS（深度调研快照）；池内其余个股只登记目录信息
# （代码/名称/主题/别名），入选后画像由实时命中证据合成（见 _dynamic_profile）。
# 别名口径：拉丁词按单词边界匹配、中文按子串；易歧义的裸词（如「理想」单独指车企）
# 收进「理想汽车」这类完整表述。ADR 代号走 `$BABA` 式大写 cashtag 通道（见 ADR_TICKERS）。
CANDIDATE_POOL: list[dict[str, Any]] = [
    {"code": "800000.HK", "symbol": "HSI", "name": "恒生指数", "kind": "index",
     "theme": "大盘基准", "core": True, "anchor": True,
     "aliases": ["hang seng index", "hsi", "恒生指数", "800000"]},
    {"code": "800700.HK", "symbol": "HSTECH", "name": "恒生科技指数", "kind": "index",
     "theme": "大盘基准", "core": True, "anchor": True,
     "aliases": ["hang seng tech", "hstech", "恒生科技", "800700"]},
    {"code": "00700.HK", "symbol": "TENCENT", "name": "腾讯控股", "kind": "stock",
     "theme": "社交·游戏·AI", "core": True,
     "aliases": ["tencent", "腾讯", "0700", "00700"]},
    {"code": "09988.HK", "symbol": "BABA", "name": "阿里巴巴-W", "kind": "stock",
     "theme": "电商·云·AI", "core": True,
     "aliases": ["alibaba", "阿里巴巴", "阿里", "9988", "09988"]},
    {"code": "03690.HK", "symbol": "MEITUAN", "name": "美团-W", "kind": "stock",
     "theme": "本地生活", "core": True,
     "aliases": ["meituan", "美团", "3690", "03690"]},
    {"code": "01810.HK", "symbol": "XIAOMI", "name": "小米集团-W", "kind": "stock",
     "theme": "手机·汽车·生态", "core": True,
     "aliases": ["xiaomi", "小米", "1810", "01810"]},
    {"code": "00981.HK", "symbol": "SMIC", "name": "中芯国际", "kind": "stock",
     "theme": "半导体制造", "core": True,
     "aliases": ["smic", "中芯国际", "中芯", "0981", "00981"]},
    {"code": "01211.HK", "symbol": "BYD", "name": "比亚迪股份", "kind": "stock",
     "theme": "新能源车·电池", "aliases": ["比亚迪", "byd"]},
    {"code": "02015.HK", "symbol": "LI", "name": "理想汽车", "kind": "stock",
     "theme": "新能源车·整车", "aliases": ["理想汽车", "li auto"]},
    {"code": "09866.HK", "symbol": "NIO", "name": "蔚来-SW", "kind": "stock",
     "theme": "新能源车·整车", "aliases": ["蔚来", "nio"]},
    {"code": "09868.HK", "symbol": "XPEV", "name": "小鹏汽车", "kind": "stock",
     "theme": "新能源车·整车", "aliases": ["小鹏汽车", "xpeng"]},
    {"code": "03750.HK", "symbol": "CATL", "name": "宁德时代", "kind": "stock",
     "theme": "锂电·电池", "aliases": ["宁德时代", "宁德", "catl"]},
    {"code": "09618.HK", "symbol": "JD", "name": "京东集团-SW", "kind": "stock",
     "theme": "电商·物流", "aliases": ["京东集团", "京东", "jd.com"]},
    {"code": "01024.HK", "symbol": "KUAISHOU", "name": "快手-W", "kind": "stock",
     "theme": "短视频·直播", "aliases": ["快手", "kuaishou"]},
    {"code": "09999.HK", "symbol": "NTES", "name": "网易-S", "kind": "stock",
     "theme": "游戏", "aliases": ["网易", "netease"]},
    {"code": "09888.HK", "symbol": "BIDU", "name": "百度集团-SW", "kind": "stock",
     "theme": "AI·搜索", "aliases": ["百度集团", "百度", "baidu"]},
    {"code": "09992.HK", "symbol": "POPMART", "name": "泡泡玛特", "kind": "stock",
     "theme": "消费·潮玩", "aliases": ["泡泡玛特", "pop mart", "popmart"]},
    {"code": "02020.HK", "symbol": "ANTA", "name": "安踏体育", "kind": "stock",
     "theme": "消费·运动", "aliases": ["安踏体育", "安踏", "anta"]},
    {"code": "02331.HK", "symbol": "LI NING", "name": "李宁", "kind": "stock",
     "theme": "消费·运动", "aliases": ["李宁", "li ning"]},
    {"code": "01299.HK", "symbol": "AIA", "name": "友邦保险", "kind": "stock",
     "theme": "保险", "aliases": ["友邦保险", "友邦"]},
    {"code": "02628.HK", "symbol": "CHINALIFE", "name": "中国人寿", "kind": "stock",
     "theme": "保险", "aliases": ["中国人寿", "china life"]},
    {"code": "02318.HK", "symbol": "PINGAN", "name": "中国平安", "kind": "stock",
     "theme": "保险·金融", "aliases": ["中国平安", "ping an"]},
    {"code": "01398.HK", "symbol": "ICBC", "name": "工商银行", "kind": "stock",
     "theme": "银行", "aliases": ["工商银行"]},
    {"code": "00939.HK", "symbol": "CCB", "name": "建设银行", "kind": "stock",
     "theme": "银行", "aliases": ["建设银行"]},
    {"code": "03988.HK", "symbol": "BOC", "name": "中国银行", "kind": "stock",
     "theme": "银行", "aliases": ["中国银行", "bank of china"]},
    {"code": "00883.HK", "symbol": "CNOOC", "name": "中国海洋石油", "kind": "stock",
     "theme": "能源·油气", "aliases": ["中国海洋石油", "中海油", "cnooc"]},
    {"code": "01093.HK", "symbol": "CSPC", "name": "石药集团", "kind": "stock",
     "theme": "医药", "aliases": ["石药集团", "石药"]},
    {"code": "01801.HK", "symbol": "INNOVENT", "name": "信达生物", "kind": "stock",
     "theme": "医药·创新药", "aliases": ["信达生物", "innovent"]},
    {"code": "06160.HK", "symbol": "BEIGENE", "name": "百济神州", "kind": "stock",
     "theme": "医药·创新药", "aliases": ["百济神州", "beigene"]},
    {"code": "09626.HK", "symbol": "BILI", "name": "哔哩哔哩", "kind": "stock",
     "theme": "视频社区", "aliases": ["哔哩哔哩", "bilibili"]},
    {"code": "03888.HK", "symbol": "KINGSOFT", "name": "金山软件", "kind": "stock",
     "theme": "软件·游戏", "aliases": ["金山软件", "kingsoft"]},
    {"code": "02057.HK", "symbol": "ZTO", "name": "中通快递", "kind": "stock",
     "theme": "物流", "aliases": ["中通快递", "zto"]},
    {"code": "01928.HK", "symbol": "SANDS", "name": "金沙中国", "kind": "stock",
     "theme": "澳门·博彩", "aliases": ["金沙中国", "sands china"]},
    {"code": "00027.HK", "symbol": "GALAXY", "name": "银河娱乐", "kind": "stock",
     "theme": "澳门·博彩", "aliases": ["银河娱乐"]},
    {"code": "00941.HK", "symbol": "CMOBILE", "name": "中国移动", "kind": "stock",
     "theme": "运营商", "aliases": ["中国移动"]},
]

POOL_BY_CODE: dict[str, dict[str, Any]] = {e["code"]: e for e in CANDIDATE_POOL}
ANCHOR_CODES: tuple[str, ...] = tuple(e["code"] for e in CANDIDATE_POOL if e.get("anchor"))
CORE_CODES: tuple[str, ...] = tuple(e["code"] for e in CANDIDATE_POOL if e.get("core"))
_CURATED_BY_CODE: dict[str, dict[str, Any]] = {t["code"]: t for t in CURATED_TARGETS}

# 美股 ADR 代号 → 港股代码：只认标题里的大写 cashtag（$BABA），避免裸词误伤
ADR_TICKERS: dict[str, str] = {
    "BABA": "09988.HK", "TCEHY": "00700.HK", "BYDDY": "01211.HK",
    "BIDU": "09888.HK", "NTES": "09999.HK", "JD": "09618.HK",
    "LI": "02015.HK", "NIO": "09866.HK", "XPEV": "09868.HK",
    "BILI": "09626.HK",
}
_HK_CODE_RE = re.compile(r"\b(\d{4,5})(\.HK)?\b", re.I)
_ADR_RE = re.compile(r"\$([A-Z]{2,6})\b")

# 评分常量（口径公开，见 docs/hk_radar.md）
CORE_PRIOR_BONUS = 3.0        # 核心标的先验：新人需真信号才挤得动核心
HISTORY_BONUS = 2.0           # 上期入选迟滞：已入选者有粘性，防止名单每期跳动
PLATFORM_BONUS = 1.5          # 每多一个平台发声 +1.5（封顶 _PLATFORM_BONUS_CAP）
_PLATFORM_BONUS_CAP = 4.5
CODE_MENTION_MULT = 1.5       # 代码/ADR 直提的命中权重倍率


def _top_n() -> int:
    """动态选股总数（HK_RADAR_TOP_N，默认 7，钳制 3–12；含 2 个锚定指数）。"""
    try:
        value = int(os.environ.get("HK_RADAR_TOP_N", "7"))
    except ValueError:
        value = 7
    return max(3, min(12, value))


# 实时公开信号源（无 Key 即可探测；受限环境如实标注 error/timeout/skipped）
# 查询口径宽口径（港股/恒生/HKEX），不写死公司名——发现面归候选池匹配层，
# 窄查询会让动态选股永远只看见名单内公司。
LIVE_SOURCES: list[dict[str, str]] = [
    {
        "key": "hn_hk_stocks",
        "name": "Hacker News (Algolia)",
        "url": "https://hn.algolia.com/api/v1/search_by_date?query=Hong%20Kong%20stock%20OR%20Hang%20Seng%20OR%20HKEX&tags=story&hitsPerPage=20",
        "kind": "json_hn",
    },
    {
        "key": "github_hk_quant",
        "name": "GitHub Search (HK stocks)",
        "url": "https://api.github.com/search/repositories?q=hong+kong+stock+OR+hkex+OR+hang+seng&sort=updated&per_page=10",
        "kind": "json_gh",
    },
    {
        "key": "reddit_chinastocks",
        "name": "Reddit r/ChinaStocks",
        "url": "https://www.reddit.com/r/ChinaStocks/search.json?q=Hong%20Kong%20OR%20HSI%20OR%20HKEX&restrict_sr=1&sort=new&t=month&limit=10",
        "kind": "json_reddit",
    },
    {
        "key": "x_twitter",
        "name": "𝕏 (Twitter API)",
        "url": "",
        "kind": "needs_key",
    },
]


def _iso_to_epoch(value: Any):
    """ISO 时间串（GitHub pushed_at）→ 秒级时间戳；解析失败返回 None。"""
    text = str(value or "").strip()
    if not text:
        return None
    try:
        dt = datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        return int(dt.timestamp())
    except (TypeError, ValueError):
        return None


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
        for hit in (data.get("hits") or [])[:20]:
            title = str(hit.get("title") or "").strip()
            url = hit.get("url") or f"https://news.ycombinator.com/item?id={hit.get('objectID')}"
            if title:
                items.append({
                    "title": title,
                    "url": url,
                    "points": hit.get("points") or 0,
                    "source": src["name"],
                    # created_at_i 秒级时间戳 → 评分层时效衰减用；缺失为 None（按新鲜计）
                    "ts": hit.get("created_at_i") or None,
                })
    elif src["kind"] == "json_gh":
        for repo in (data.get("items") or [])[:10]:
            name = str(repo.get("full_name") or "").strip()
            url = repo.get("html_url") or ""
            if name and url:
                # 仓库名没有讨论标题：把 description 并入 title 供别名匹配（仍是同一条目）
                desc = str(repo.get("description") or "").strip()
                items.append({
                    "title": f"{name} {desc}".strip() if desc else name,
                    "url": url,
                    "points": repo.get("stargazers_count") or 0,
                    "source": src["name"],
                    "ts": _iso_to_epoch(repo.get("pushed_at") or repo.get("updated_at")),
                })
    elif src["kind"] == "json_reddit":
        children = ((data.get("data") or {}).get("children")) or []
        for ch in children[:10]:
            d = ch.get("data") or {}
            title = str(d.get("title") or "").strip()
            permalink = d.get("permalink") or ""
            if title and permalink:
                items.append({
                    "title": title,
                    "url": f"https://www.reddit.com{permalink}",
                    "points": d.get("score") or 0,
                    "source": src["name"],
                    "ts": d.get("created_utc") or None,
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
    """任意标的集合（缺省核心 7）的最新行情：东财批量主源 → 腾讯批量备用。

    返回 ``{code: {price, prev, pct, date, source}}``；全部失败返回 ``{}``
    （调用方回退研究快照并标注）。结果进程内缓存 ``HK_RADAR_PRICE_TTL`` 秒
    （失败也缓存，避免容量收敛多次渲染时反复等超时）；``force=True`` 绕过缓存。
    动态选股入选新代码时只补取缓存未覆盖的代码并合并回缓存。
    永不抛异常。
    """
    wanted_all = list(codes) if codes else [t["code"] for t in CURATED_TARGETS]
    wanted = list(wanted_all)
    now = time.time()
    cached = dict(_PRICE_CACHE.get("quotes") or {})
    cache_fresh = bool(not force and _PRICE_CACHE.get("ts")
                       and (now - _PRICE_CACHE["ts"]) < _PRICE_TTL)
    if cache_fresh:
        missing_cached = [c for c in wanted if c not in cached]
        if not missing_cached:
            return {c: cached[c] for c in wanted}
        wanted = missing_cached          # 只补取未覆盖代码，命中后与缓存合并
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
    if cache_fresh:
        cached.update(picked)
        _PRICE_CACHE.update({"ts": now, "quotes": cached})
        return {c: cached[c] for c in wanted_all if c in cached}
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
        # 动态入选标的无调研快照：如实标「无快照」，不冒充研究快照价
        tail = "·无快照（非实时）" if item.get("no_snapshot") else "·研究快照（非实时）"
        item["price_ref"] = f"{item.get('price_ref') or ''}{tail}"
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


# 兼容旧接口：核心标的关键词表（动态选股的实际匹配以 CANDIDATE_POOL 别名为准）
TICKER_LEXICON: dict[str, list[str]] = {
    code: list(POOL_BY_CODE[code]["aliases"]) for code in CORE_CODES
}

_HK_NUM_TO_CODE: dict[int, str] = {
    int(e["code"].split(".")[0]): e["code"] for e in CANDIDATE_POOL
}
_CURATED_ORDER: dict[str, int] = {t["code"]: i for i, t in enumerate(CURATED_TARGETS)}
_POOL_ORDER: dict[str, int] = {e["code"]: i for i, e in enumerate(CANDIDATE_POOL)}
_LATIN_ALIAS_RE = re.compile(r"[a-z0-9][a-z0-9 .+\-]*")


def _alias_match(title_low: str, alias: str) -> bool:
    """别名匹配：拉丁词按单词边界（避免 `nio` 命中 `scenario` 类子串），中文按子串。"""
    a = (alias or "").strip().lower()
    if not a:
        return False
    if _LATIN_ALIAS_RE.fullmatch(a):
        pattern = r"\b" + re.escape(a).replace(r"\ ", r"\s+") + r"\b"
        return re.search(pattern, title_low) is not None
    return a in title_low


def _match_hit(title: str) -> dict[str, dict[str, Any]]:
    """单条讨论标题 → ``{code: {"direct": bool, "via": str}}``（空字典 = 无候选池命中）。

    三条通道：① 候选池别名/名称；② 港股代码直提（``09988.HK`` 或五位补零码，
    裸四位数字不认——年份误伤风险，如 2020）；③ 美股 ADR cashtag（``$BABA``）。
    """
    found: dict[str, dict[str, Any]] = {}
    text = title or ""
    low = text.lower()
    if not low:
        return found
    for entry in CANDIDATE_POOL:
        for alias in entry["aliases"]:
            if _alias_match(low, alias):
                found[entry["code"]] = {"direct": False, "via": alias}
                break
    for m in _HK_CODE_RE.finditer(text):
        token, suffix = m.group(1), m.group(2)
        if not suffix and len(token) != 5:
            continue
        code = _HK_NUM_TO_CODE.get(int(token))
        if code:
            found[code] = {"direct": True, "via": token.upper()}
    for m in _ADR_RE.finditer(text):
        code = ADR_TICKERS.get(m.group(1))
        if code:
            found[code] = {"direct": True, "via": "$" + m.group(1)}
    return found


def _recency_decay(ts: Any, now: float) -> float:
    """时效衰减：7 天半衰期，下限 0.15；无时间戳按新鲜计（1.0），不惩罚缺字段源。"""
    epoch = _num(ts)
    if not epoch or epoch <= 0:
        return 1.0
    age_days = max(0.0, (now - epoch) / 86400.0)
    return max(0.15, 0.5 ** (age_days / 7.0))


def _score_candidates(all_hits: list[dict[str, Any]],
                      prev_codes: list[str] | tuple[str, ...] = (),
                      now: float | None = None) -> dict[str, dict[str, Any]]:
    """候选池全量评分：对数热度 + 时效衰减 + 跨平台共振 + 代码直提 + 核心先验 + 历史迟滞。

    只返回有命中的代码；每项分量都留在 `parts` 里随报告输出（口径可审计）。
    """
    now = time.time() if now is None else now
    prev = set(prev_codes or ())
    agg: dict[str, dict[str, Any]] = {}
    for h in all_hits:
        matches = _match_hit(str(h.get("title") or ""))
        if not matches:
            continue
        points = _num(h.get("points")) or 0.0
        base = 1.0 + min(math.log1p(max(points, 0.0)), 4.0)
        decay = _recency_decay(h.get("ts"), now)
        for code, info in matches.items():
            slot = agg.setdefault(code, {"heat": 0.0, "hits": [],
                                         "platforms": set(), "direct": False})
            slot["heat"] += base * decay * (CODE_MENTION_MULT if info["direct"] else 1.0)
            slot["hits"].append(h)
            slot["platforms"].add(str(h.get("source") or ""))
            slot["direct"] = slot["direct"] or bool(info["direct"])
    scored: dict[str, dict[str, Any]] = {}
    for code, slot in agg.items():
        entry = POOL_BY_CODE[code]
        parts = {
            "heat": round(2.0 * math.log1p(slot["heat"]), 2),
            "platform": round(min(_PLATFORM_BONUS_CAP,
                                  PLATFORM_BONUS * max(0, len(slot["platforms"]) - 1)), 2),
            "direct": 1.5 if slot["direct"] else 0.0,
            "core_prior": CORE_PRIOR_BONUS if entry.get("core") else 0.0,
            "history": HISTORY_BONUS if code in prev else 0.0,
        }
        slot["parts"] = parts
        slot["score"] = round(sum(parts.values()), 2)
        slot["platforms"] = sorted(p for p in slot["platforms"] if p)
        scored[code] = slot
    return scored


def _selection_reason(code: str, slot: dict[str, Any] | None,
                      prev_codes: list[str] | tuple[str, ...]) -> str:
    """一句话入选理由（数字全部来自真实命中统计，不编造）。"""
    entry = POOL_BY_CODE[code]
    if entry.get("anchor"):
        return "锚定指数，恒定入选"
    if slot is None:
        return "核心先验保底入选（本期无直接命中）"
    bits = [f"命中 {len(slot['hits'])} 条讨论"]
    if slot["platforms"]:
        bits.append("跨平台：" + "/".join(slot["platforms"]))
    if slot["direct"]:
        bits.append("代码直提")
    if entry.get("core"):
        bits.append("核心先验")
    if code in set(prev_codes or ()):
        bits.append("上期入选")
    return "动态评分 " + f"{slot['score']:.1f}" + "（" + " · ".join(bits) + "）"


def _dynamic_profile(code: str, slot: dict[str, Any]) -> dict[str, Any]:
    """动态入选个股画像：只用池目录信息 + 真实命中证据合成，不编造基本面数字。"""
    entry = POOL_BY_CODE[code]
    hits = slot["hits"]
    plats = slot["platforms"] or ["实时源"]
    titles = "；".join(str(h.get("title") or "")[:60] for h in hits[:2] if h.get("title"))
    sources = []
    seen_urls: set[str] = set()
    for h in hits:
        url = str(h.get("url") or "")
        if url.startswith("https://") and url not in seen_urls:
            seen_urls.add(url)
            sources.append({"platform": str(h.get("source") or "实时源"), "url": url})
        if len(sources) >= 3:
            break
    return {
        "code": code,
        "symbol": entry["symbol"],
        "name": entry["name"],
        "kind": entry["kind"],
        "kind_label": "指数" if entry["kind"] == "index" else "个股",
        "theme": entry.get("theme", ""),
        "price_ref": "无调研快照价",
        "no_snapshot": True,
        "ytd_ref": "—（动态入选，无调研快照）",
        "thesis": (f"动态入选：近 30 天在 {'/'.join(plats)} 累计 {len(hits)} 条讨论命中"
                   f"（主题：{entry.get('theme', '—')}），热度分居候选池前列；深度画像待调研补齐。"),
        "catalyst": titles or "见下方命中讨论原文",
        "risk": "新入选标的，尚无深度调研画像；仅信号整理，不构成投资建议。",
        "platforms": plats,
        "sources": sources,
    }


# ---------------------------------------------------------------- 选股历史（迟滞记忆层）
def _history_path() -> str:
    env = os.environ.get("HK_RADAR_HISTORY_PATH", "").strip()
    if env:
        return env
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "hk_radar_history.json")


def load_selection_history() -> dict[str, Any]:
    """读取选股历史（上期清单在 ``last_selection``）；文件缺失/损坏如实返回空。"""
    try:
        with open(_history_path(), "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except Exception:                       # noqa: BLE001  历史只是迟滞偏置，缺失不影响选股
        return {}


def _prev_selection_codes(history: dict[str, Any] | None = None) -> list[str]:
    data = load_selection_history() if history is None else history
    codes = data.get("last_selection") if isinstance(data, dict) else None
    if not isinstance(codes, list):
        return []
    return [c for c in codes if isinstance(c, str) and c in POOL_BY_CODE]


def save_selection_history(codes: list[str], when: str | None = None) -> bool:
    """原子落盘本期清单（tmp + replace，与 indie_radar 同惯例）；``HK_RADAR_HISTORY=0`` 关闭。

    只保留最近 60 天记录。失败静默返回 False（迟滞记忆可缺失，选股不依赖它）。
    """
    if os.environ.get("HK_RADAR_HISTORY", "").strip().lower() in ("0", "false", "no", "off"):
        return False
    try:
        path = _history_path()
        data = load_selection_history()
        hist = data.get("history") if isinstance(data.get("history"), dict) else {}
        hist[when or _as_of_today()] = list(codes)
        for old in sorted(hist)[:-60]:
            del hist[old]
        payload = {
            "updated": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "last_selection": list(codes),
            "history": hist,
        }
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=1)
        os.replace(tmp, path)
        return True
    except Exception:                       # noqa: BLE001
        return False


def _select_targets(scored: dict[str, dict[str, Any]],
                    prev_codes: list[str]) -> list[dict[str, Any]]:
    """选择层：锚定指数恒定 + 个股按动态分 TopN + 无信号时核心先验保底填充。"""
    top_n = _top_n()
    stock_slots = max(0, top_n - len(ANCHOR_CODES))

    def stock_key(code: str):
        slot = scored.get(code)
        score = slot["score"] if slot else 0.0
        return (-score, 0 if POOL_BY_CODE[code].get("core") else 1,
                _CURATED_ORDER.get(code, 1000 + _POOL_ORDER.get(code, 0)))

    scored_stocks = sorted((c for c in scored if POOL_BY_CODE[c]["kind"] == "stock"),
                           key=stock_key)
    chosen_stocks = scored_stocks[:stock_slots]
    if len(chosen_stocks) < stock_slots:
        # 无信号/信号不足：按调研顺序用核心个股保底（名单只会来自已知核心，不编造）
        for t in CURATED_TARGETS:
            if t["kind"] == "stock" and t["code"] not in chosen_stocks:
                chosen_stocks.append(t["code"])
            if len(chosen_stocks) >= stock_slots:
                break

    ordered_codes = list(ANCHOR_CODES) + chosen_stocks
    targets: list[dict[str, Any]] = []
    for code in ordered_codes:
        slot = scored.get(code)
        base = _CURATED_BY_CODE.get(code)
        item = dict(base) if base else _dynamic_profile(code, slot or {"hits": [], "platforms": [], "score": 0.0})
        item["dynamic"] = base is None
        item["live_score"] = slot["score"] if slot else 0.0
        item["score_parts"] = slot.get("parts") if slot else {}
        item["live_hits"] = (sorted(slot["hits"],
                                    key=lambda h: _num(h.get("points")) or 0.0,
                                    reverse=True)[:3] if slot else [])
        item["selection_reason"] = _selection_reason(code, slot, prev_codes)
        targets.append(item)
    return targets


def discover_fresh(force: bool = True, include_prices: bool = True) -> dict[str, Any]:
    """每次新鲜出炉：全候选池动态评分 → 选出本期清单，再推入内容栏目。

    四层架构：目录层（`CANDIDATE_POOL`）→ 信号层（宽口径实时源，条目带时间戳）
    → 评分层（`_score_candidates`，分量随报告审计）→ 选择层（`_select_targets`：
    指数锚定 + 个股 TopN）。实时源全挂/无命中时按核心先验回退核心 7 并如实标注
    `fallback_snapshot`。价格行默认同步刷新实时行情（``include_prices``），
    动态新入选代码按需补取——刷新失败时快照价标非实时、无快照标「无快照」。
    """
    live_sources = collect_live_signals(force=force)
    all_hits: list[dict[str, Any]] = []
    for src in live_sources:
        if src.get("status") == "ok":
            all_hits.extend(src.get("items") or [])

    prev_codes = _prev_selection_codes()
    scored = _score_candidates(all_hits, prev_codes)
    selected = _select_targets(scored, prev_codes)

    quotes = fetch_live_prices([t["code"] for t in selected]) if include_prices else {}
    fresh_targets: list[dict[str, Any]] = []
    for rank, item in enumerate(selected, start=1):
        item = _apply_live_prices(item, quotes)
        item["rank"] = rank
        fresh_targets.append(item)
    prices_live = sum(1 for t in fresh_targets if t.get("price_live"))

    live_ok = sum(1 for s in live_sources if s["status"] == "ok")
    live_items = sum(s["count"] for s in live_sources)
    is_fresh = bool(scored)
    if is_fresh:
        save_selection_history([t["code"] for t in fresh_targets])
    indices = [t for t in fresh_targets if t["kind"] == "index"]
    stocks = [t for t in fresh_targets if t["kind"] == "stock"]
    new_entries = [t for t in fresh_targets if t.get("dynamic")]

    freshness_note = (
        f"新鲜出炉：已实时扫描 {live_ok}/{len(live_sources)} 源、捕获 {live_items} 条讨论，动态选股"
        if is_fresh
        else f"离线快照：本次实时探测 {live_ok}/{len(live_sources)} 源可用，已按最近一次调研快照保底呈现"
    )
    # 新入选提示放在价格短句之后：sources level=0 剥除「；价格…」时一并剥除，不撑紧容量档
    new_suffix = ""
    if new_entries:
        new_suffix = (
            f"；本期新入选 {'、'.join(t['name'] for t in new_entries)}"
            f"（{len(new_entries)} 只个股由动态评分挤入）"
        )

    return {
        "column": COLUMN_NAME,
        "as_of": _as_of_today(),
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "window": _window_label(),
        "mode": "fresh_live" if is_fresh else "fallback_snapshot",
        "selection": "dynamic" if is_fresh else "core_fallback",
        "pool_size": len(CANDIDATE_POOL),
        "candidates_scored": len(scored),
        "prev_selection": prev_codes,
        "freshness_note": freshness_note + new_suffix,
        "headline": (f"{freshness_note}；当前推送 {len(fresh_targets)} 个标的"
                     f"（{len(indices)} 指数 + {len(stocks)} 个股）"
                     + (_price_freshness_note(fresh_targets) if include_prices else "")
                     + new_suffix),
        "counts": {
            "targets": len(fresh_targets),
            "indices": len(indices),
            "stocks": len(stocks),
            "pool": len(CANDIDATE_POOL),
            "candidates_scored": len(scored),
            "new_entries": len(new_entries),
            "live_sources_total": len(live_sources),
            "live_sources_ok": live_ok,
            "live_items": live_items,
            "prices_live": prices_live,
            "prices_total": len(fresh_targets),
        },
        "targets": fresh_targets,
        "scores": {code: slot["score"] for code, slot in scored.items()},
        "live_sources": live_sources,
        "disclaimer": DISCLAIMER,
    }


def prompt_today() -> str:
    """AI 周报提示词：基于本期动态选股清单（实时源全挂时回退核心快照并注明）。"""
    try:
        report = discover_fresh(force=True, include_prices=False)
    except Exception:                       # noqa: BLE001  动态层异常不阻断提示词出口
        report = build_report(include_live=False)
    counts = report.get("counts") or {}
    dynamic = report.get("selection") == "dynamic"
    intro = (
        f"{report['window']} 的 {counts.get('targets', len(report['targets']))} 个港股高热标的"
        f"（含 {counts.get('indices', 2)} 个指数），由 {report.get('pool_size', len(CANDIDATE_POOL))} 候选池动态评分选出"
        if dynamic else
        f"{report['window']} 的 {counts.get('targets', len(report['targets']))} 个港股高热标的"
        f"（含 {counts.get('indices', 2)} 个指数，本期离线按核心先验保底）"
    )
    lines = [
        f"你是港股社区研究助手。请基于以下 {intro}，",
        "输出结构化周报，严格遵守：",
        "1. 不编造价格、成交额、估值分位或财报数字；只引用下面给出的事实。",
        "2. 每个标的必须同时写出多头逻辑、空头风险与一个可验证的观察指标。",
        "3. 不构成投资建议。",
        "",
        f"标的清单（{report['as_of']}）：",
    ]
    for t in report["targets"]:
        src_urls = "；".join(f"{s['platform']}: {s['url']}" for s in t.get("sources") or [])
        reason = t.get("selection_reason")
        lines.append(
            f"{t['rank']}. [{t['kind_label']}] {t['name']} ({t['code']} / {t['symbol']}) | "
            f"参考价：{t['price_ref']} | 年内：{t['ytd_ref']} | 平台：{'/'.join(t.get('platforms') or [])}\n"
            f"   核心主线：{t['thesis']}\n"
            f"   催化：{t['catalyst']}\n"
            f"   风险：{t['risk']}\n"
            + (f"   入选理由：{reason}\n" if reason else "")
            + f"   来源：{src_urls or '实时讨论命中（见 /api/hk-radar 的 live_hits）'}"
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
            for s in t.get("sources") or []
        )
        dyn_badge = (' <span class="hk-radar-badge hk-radar-badge-dynamic">动态入选</span>'
                     if t.get("dynamic") else "")
        reason = t.get("selection_reason") or ""
        reason_html = (f'<p class="hk-radar-reason">{_esc(reason)}</p>' if reason else "")
        cards_html.append(
            f'<div class="radar-module hk-radar-card" data-code="{_esc(t["code"])}">'
            f'<h3><span class="radar-no">{t["rank"]}</span>{_esc(t["name"])}'
            f' <small class="hk-radar-code">{_esc(t["code"])}</small>'
            f' <span class="hk-radar-badge hk-radar-badge-{_esc(t["kind"])}">{badge}</span>{dyn_badge}</h3>'
            f'<p class="hk-radar-meta">{_esc(t["price_ref"])} · 年内 {_esc(t["ytd_ref"])}</p>'
            f'{reason_html}'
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
