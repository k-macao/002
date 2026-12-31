#!/usr/bin/env python3
"""本地/容器运行的八爪 AI·全景分析 API 与静态文件服务。

启动：PUSHPLUS_TOKEN=... python3 server.py
可选：PORT=4173

POST /api/run 推送前闸门与 ``push_brief.py`` 相同：
大盘数据非最新 → 409；敏感词检测未通过 → 422；去 AI 味严格模式拦截 → 422。
闸门顺序：大盘新鲜度 → 敏感词快讯过滤 → **去 AI 味体检 + 改写** → 敏感词终检 → 推送。
推送默认一对一（只发给 token 所属账号）；显式设 PUSHPLUS_TOPIC=oai.1 才是一对多群组推送。
诊断：GET /api/market、GET /api/sensitive。

去 AI 味（Hallmark 反 AI-slop 静态闸门，规则取自 GitHub 上 Nutlope/hallmark，MIT）：
GET  /api/hallmark（或 /api/deai）两面体检报告 + 改写预览：推送 HTML 与管理页各一份。
      ?surface=push|page|all（默认 all）、?mode=polish|audit|off 可临时切换模式。
DEAI_MODE / SKIP_DEAI_CHECK / DEAI_FORCE / DEAI_STRICT 环境变量见 hallmark_deai.py。

文本内容层去 AI 味（规则取自 op7418/Humanizer-zh 等 MIT 项目）：
GET  /api/humanizer（或 /api/text-deai）推送 HTML 与管理页的文本体检报告 + 清理预览。
      ?surface=push|page|all、?mode=polish|audit|off 同上。
HUMANIZER_MODE / SKIP_HUMANIZER_CHECK / HUMANIZER_FORCE / HUMANIZER_STRICT 见 humanizer_zh.py。

DeepSeek Search & Fetch（2026-10-17 新 API，需 DEEPSEEK_API_KEY）：
GET  /api/big-v（或 /api/bigv）「大 V 分析」结构化 AI 框架推演（政治 / 地缘 / 经济）
GET  /api/radar 「AI 独立开发雷达」7 模块 + 心法（?format=prompt 取当日 AI 提示词）
GET  /api/ah 「A+H 溢价看板」30 对 AH 现价与折溢价（模块内 900s 缓存）
GET  /api/jin10 「金十快讯」实时快讯流（J10_TOKEN → MCP，公开快讯兜底，300s 缓存）
GET  /api/sina 新浪财经 MCP 总报告：A+H 30 对（ah_vp，周 AI + 周/月/季日K）
GET  /api/alphapilot AlphaPilot OAuth/MCP 状态（?check=1 动态发现工具）
    + 市场透视七工具（SINA_TOKEN → X-Auth-Token；组级降级，300s 缓存）
    + display_config（sina_adapter 显示配置管道，前端动态渲染）
    + health（supervisor：degraded/probe_needed/consecutive）
     方法来自 github.com/susumr/radar-dashboard；?format=prompt 直接给任意大模型复用。
GET  /api/deepseek/status 配置自检（不泄漏 Key）
GET  /api/search?q=...&count=10&need_content=0 全网搜索
POST /api/search {"query": ..., "count": ...} 同上
GET  /api/fetch?url=... / POST /api/fetch {"url": ...} 抓单页 Markdown 正文
未配置 Key 时搜索/抓取返回 503，其余接口不受影响。

公众号排版（WeChat Formatter 集成，页面 /wechat-formatter/）：
GET  /api/wechat-format/status 引擎与 AI / 微信能力自检
POST /api/wechat-format/ai {"markdown": ..., ...} 流式 AI 结构排版（DeepSeek 默认，兼容第三方 Provider）
POST /api/wechat-format/local {"markdown": ...} 离线结构整理
POST /api/wechat/sync {"html": ..., "config": ...} 转存图片、上传封面并创建公众号草稿
POST /api/wechat/ip-diagnostic {"config": ...} 微信授权 / 出口 IP 白名单诊断
"""
import json
import os
import time
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs
from urllib.request import Request, urlopen

import ah_pairs
import alphapilot_feeds
import jin10_feeds
import sina_mcp_feeds
# 推送标题与 push_brief.py 共用同一常量，两条推送链路标题保持一致。
from push_brief import PUSH_TITLE
import deepseek_search
import hallmark_deai
import humanizer_zh
import quant_daily
import sensitive
import sources
import wechat_formatter

ROOT = Path(__file__).resolve().parent
# 推送地址可用环境变量覆盖，默认走真实 PushPlus；测试时指向本地假服务。
PUSHPLUS_API_URL = os.environ.get("PUSHPLUS_API_URL", "https://www.pushplus.plus/send")
# 群组编码：留空（默认）= 一对一推送，消息只发给 token 所属账号自己；
# 只有显式配置 PUSHPLUS_TOPIC=oai.1 才切回一对多群组推送。
PUSHPLUS_TOPIC = os.environ.get("PUSHPLUS_TOPIC", "").strip()
SOURCES = sources.SOURCES

# /api/brief 的结果缓存（并发抓取六大板块 69 个源仍需数秒，5 分钟内不重复抓取）。
_BRIEF_CACHE = {"at": 0.0, "data": None}
_BRIEF_TTL = 300
# /api/market 与推送闸门共用的大盘数据缓存（东方财富日 K + 新鲜度检查）。
_MARKET_CACHE = {"at": 0.0, "payload": None}
_MARKET_TTL = 300
# /api/search 的结果缓存：DeepSeek Search 按成功请求计费（$0.75/千次），
# 同一查询 5 分钟内复用结果，避免页面刷新重复计费。
_SEARCH_CACHE: dict = {}
_SEARCH_TTL = 300
# /api/hallmark 与 /api/humanizer 的体检报告缓存（推送 HTML 生成较重，30 秒内复用）。
_HALLMARK_CACHE: dict = {"at": 0.0, "payload": None}
_HALLMARK_TTL = 30
_HUMANIZER_CACHE: dict = {"at": 0.0, "payload": None}
_HUMANIZER_TTL = 30
# /api/quant 的日报缓存：五维分析本身是纯计算，但会带一次行情抓取（已另有 5 分钟缓存）。
_QUANT_CACHE: dict = {"at": 0.0, "payload": None, "key": None}
_QUANT_TTL = 60
# /api/radar：采集 19 个独立开发信号源较重，5 分钟内复用同一份结果。
_RADAR_CACHE: dict = {"at": 0.0, "payload": None}
_RADAR_TTL = 300


def _read_surface(name: str) -> str:
    """读取静态页面的源码，供去 AI 味体检使用；文件缺失时返回空串。"""
    try:
        return (ROOT / name).read_text(encoding="utf-8")
    except OSError:
        return ""


def hallmark_report(surface: str = "all", mode: str | None = None) -> dict:
    """生成两面（推送 HTML / 管理页）的 Hallmark 去 AI 味体检报告。

    ``surface=push`` 只体检推送 HTML，``page`` 只体检 index.html + styles.css，
    ``all`` 两面都出（默认）。推送 HTML 复用 ``get_brief()`` 缓存，离线时回退演示数据。
    """
    now = time.time()
    if (_HALLMARK_CACHE["payload"] is not None and surface == "all"
            and mode is None and now - _HALLMARK_CACHE["at"] < _HALLMARK_TTL):
        return _HALLMARK_CACHE["payload"]

    push_html = page_html = page_css = ""
    if surface in ("all", "push"):
        try:
            brief = get_brief()
            push_html = sources.build_html(brief, review=sources.analyze_ashare(get_market()["market"]))
        except Exception as error:  # 抓取/渲染异常也要给出可用的体检结果
            push_html = _read_surface("brief-output.html")
            if not push_html:
                push_html = f"<div>简报渲染失败：{error}</div>"
    if surface in ("all", "page"):
        page_html = _read_surface("index.html")
        page_css = _read_surface("styles.css")

    payload = hallmark_deai.reports(push_html, page_html, page_css)
    payload["surface"] = surface
    if mode is not None:
        payload["config"] = dict(payload.get("config", {}), requested_mode=str(mode))
    if surface == "all" and mode is None:
        _HALLMARK_CACHE["at"] = now
        _HALLMARK_CACHE["payload"] = payload
    return payload


def humanizer_report(surface: str = "all", mode: str | None = None) -> dict:
    """生成两面（推送 HTML / 管理页）的文本内容去 AI 味体检报告。

    与 ``hallmark_report`` 共用同一份 ``get_brief()`` 缓存；``hallmark_deai`` 管视觉层，
    ``humanizer_zh`` 管文字层，两者报告结构一致，便于前端并排展示。
    """
    now = time.time()
    if (_HUMANIZER_CACHE["payload"] is not None and surface == "all"
            and mode is None and now - _HUMANIZER_CACHE["at"] < _HUMANIZER_TTL):
        return _HUMANIZER_CACHE["payload"]

    push_html = page_html = ""
    if surface in ("all", "push"):
        try:
            brief = get_brief()
            push_html = sources.build_html(brief, review=sources.analyze_ashare(get_market()["market"]))
        except Exception as error:
            push_html = _read_surface("brief-output.html")
            if not push_html:
                push_html = f"<div>简报渲染失败：{error}</div>"
    if surface in ("all", "page"):
        page_html = _read_surface("index.html")

    payload = humanizer_zh.reports(push_html, page_html)
    payload["surface"] = surface
    if mode is not None:
        payload["config"] = dict(payload.get("config", {}), requested_mode=str(mode))
    if surface == "all" and mode is None:
        _HUMANIZER_CACHE["at"] = now
        _HUMANIZER_CACHE["payload"] = payload
    return payload


def cached_web_search(query: str, count: int, need_content: bool) -> tuple:
    """带 5 分钟缓存的 DeepSeek 全网搜索，返回 (items, cache_hit)。"""
    key = (query, count, bool(need_content))
    now = time.time()
    hit = _SEARCH_CACHE.get(key)
    if hit and now - hit["at"] < _SEARCH_TTL:
        return hit["items"], True
    items = sources.web_search(query, limit=count, need_content=need_content)
    _SEARCH_CACHE[key] = {"at": now, "items": items}
    return items, False


def _deepseek_error_response(handler, error: deepseek_search.DeepSeekSearchError):
    """把 DeepSeek 客户端异常映射为 HTTP 响应（未配置 503 / 参数错误 400 / 上游失败 502）。"""
    if isinstance(error, deepseek_search.DeepSeekNotConfigured):
        return handler.send_json(HTTPStatus.SERVICE_UNAVAILABLE, {
            "message": "服务端未配置 DEEPSEEK_API_KEY，DeepSeek Search/Fetch 未启用。"
                       "申请 Key 后以 DEEPSEEK_API_KEY=... 启动服务即可；"
                       "未配置时全部搜索型数据源自动回退原 RSS 通道。",
            "docs": deepseek_search.DOCS_URL,
        })
    status = HTTPStatus.BAD_REQUEST if error.status == 400 else HTTPStatus.BAD_GATEWAY
    return handler.send_json(status, {
        "message": f"DeepSeek API 调用失败：{error}",
        "upstream_status": error.status, "upstream_code": error.code,
    })


def get_brief():
    """抓取并缓存全量简报数据：{name: [item, ...]}。"""
    now = time.time()
    if _BRIEF_CACHE["data"] is not None and now - _BRIEF_CACHE["at"] < _BRIEF_TTL:
        return _BRIEF_CACHE["data"]
    data = sources.collect_all()
    _BRIEF_CACHE["at"] = now
    _BRIEF_CACHE["data"] = data
    return data


def get_market():
    """抓取并缓存大盘数据 + 新鲜度检查结果：{"market": ..., "freshness": ...}。"""
    now = time.time()
    if _MARKET_CACHE["payload"] is not None and now - _MARKET_CACHE["at"] < _MARKET_TTL:
        return _MARKET_CACHE["payload"]
    market, freshness = sources.collect_market_for_push()
    payload = {"market": market, "freshness": freshness}
    _MARKET_CACHE["at"] = now
    _MARKET_CACHE["payload"] = payload
    return payload


def _skip_market_check() -> bool:
    """SKIP_MARKET_CHECK=1/true/yes/on 时跳过大盘数据新鲜度检查（测试/应急）。"""
    return os.environ.get("SKIP_MARKET_CHECK", "").strip().lower() in ("1", "true", "yes", "on")


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(ROOT), **kwargs)

    def end_headers(self):
        # The UI and API can be placed behind a preview proxy without stale index.html.
        # API 响应可能含账号配置状态，一律 no-store；静态资源保留短缓存。
        no_store = self.path in ("/", "/index.html") or self.path.startswith("/api/")
        self.send_header("Cache-Control", "no-store" if no_store else "public, max-age=300")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        super().end_headers()

    def do_OPTIONS(self):
        self.send_response(HTTPStatus.NO_CONTENT)
        self.end_headers()

    def do_GET(self):
        path, _, query = self.path.partition("?")
        if path == "/api/sources":
            return self.send_json(HTTPStatus.OK, SOURCES)
        if path == "/api/sections":
            # 板块目录：[{key, label, note, sources, count}]，六大板块与各自的数据源清单。
            return self.send_json(HTTPStatus.OK, sources.section_catalog())
        if path == "/api/sensitive":
            # 敏感词检测诊断：与推送闸门同一套词库，只扫不改，供排障。
            if sensitive.skip_enabled():
                return self.send_json(HTTPStatus.OK, {
                    "ok": True, "skipped": True,
                    "reason": "SKIP_SENSITIVE_CHECK 已启用，跳过敏感词检测（仅限测试/应急）",
                    "dropped_count": 0, "dropped": [], "categories": [],
                    "lexicon_size": 0,
                })
            try:
                brief = get_brief()
            except Exception as error:
                return self.send_json(HTTPStatus.OK, {"error": str(error)})
            return self.send_json(HTTPStatus.OK, sensitive.inspect_brief(brief))
        if path == "/api/market":
            # 大盘数据新鲜度状态：推送闸门「不是最新就不推」同一套检查结果，供页面展示。
            try:
                payload = get_market()
            except Exception as error:
                return self.send_json(HTTPStatus.OK, {"error": str(error)})
            review = sources.analyze_ashare(payload["market"])
            return self.send_json(HTTPStatus.OK, {
                "freshness": payload["freshness"],
                "date": review.get("date"),
                "source": review.get("source"),
                "bias": review.get("bias"),
                "indices": review.get("indices"),
            })
        if path == "/api/heatmap":
            # 情绪热力图：关键词级热度与情绪（面向股市投资）
            # 每个关键词含 热度/情绪/共振/分歧/爆发/资金倾向/评级/风险 等 9 维指标；
            # 线索新闻（标题/来源/链接/情绪标签）仅由本数据接口返回，页面与推送均不展示线索列表。
            try:
                brief = get_brief()
            except Exception as error:
                return self.send_json(HTTPStatus.OK, {"error": str(error)})
            # ?top=40 控制返回关键词数，默认 40；?brief=1 连同简报一起返回便于调试
            qs = parse_qs(query)
            try:
                top_n = int((qs.get("top") or ["40"])[0])
            except ValueError:
                top_n = 40
            top_n = max(1, min(top_n, 100))
            heatmap = sources.analyze_keyword_heatmap(brief, top_n=top_n)
            if (qs.get("brief") or [""])[0].strip().lower() in ("1", "true", "yes", "on"):
                heatmap = dict(heatmap)
                heatmap["brief"] = brief
            return self.send_json(HTTPStatus.OK, heatmap)
        if path == "/api/policy":
            # 「AI 政策分析」：政策维度统计 + 近30日全球政策对股市的影响。
            # deep=1 再叠加知识库检索、修饰词、舆情、传导图谱、推理链（研报与模型已随栏目下线）。
            # ?deep=0 不跑模型，但仍返回 market_impact。走 /api/brief 同一份缓存。
            deep = (parse_qs(query).get("deep") or ["1"])[0].strip().lower() not in ("0", "false", "no")
            try:
                brief = get_brief()
            except Exception as error:
                return self.send_json(HTTPStatus.OK, {"error": str(error)})
            return self.send_json(HTTPStatus.OK, sources.analyze_policy(brief, deep=deep))
        if path in ("/api/big-v", "/api/bigv"):
            # 「大 V 分析」：预测历史框架启发的政治 / 地缘 / 经济推演。
            # 走 /api/brief 同一份缓存；离线时自动回退演示数据并在响应里注明证据强度。
            try:
                brief = get_brief()
            except Exception as error:
                return self.send_json(HTTPStatus.OK, {"error": str(error)})
            return self.send_json(HTTPStatus.OK, sources.analyze_big_v(brief))
        if path in ("/api/radar", "/api/indie-radar"):
            # 「AI 独立开发雷达」：方法来自 github.com/susumr/radar-dashboard。
            # ?format=prompt 直接返回当日 AI 提示词（把 19 个源的条目拼进去，可喂给任意大模型）。
            qs = parse_qs(query)
            fmt = (qs.get("format") or ["json"])[0].strip().lower()
            now = time.time()
            if _RADAR_CACHE["payload"] is not None and now - _RADAR_CACHE["at"] < _RADAR_TTL:
                report = _RADAR_CACHE["payload"]
            else:
                try:
                    import indie_radar
                    report = indie_radar.analyze(history=indie_radar.load_history())
                except Exception as error:
                    return self.send_json(HTTPStatus.OK, {"error": str(error)})
                _RADAR_CACHE.update({"at": now, "payload": report})
            if fmt in ("prompt", "ai", "ai-prompt"):
                import indie_radar
                # 提示词复用上面那次采集（缓存 30 分钟），不重复打 19 个源。
                return self.send_text(HTTPStatus.OK, indie_radar.prompt_today(),
                                      "text/plain; charset=utf-8")
            return self.send_json(HTTPStatus.OK, report)
        if path in ("/api/hk-radar", "/api/hk-community-radar"):
            # 「挖掘机技术哪家强？」：候选池动态选股（含指数锚）每次新鲜出炉再推入栏目。
            # ?format=prompt 返回 AI 提示词；?force=0 可复用短期缓存。
            qs = parse_qs(query)
            fmt = (qs.get("format") or ["json"])[0].strip().lower()
            force_live = (qs.get("force") or ["1"])[0].strip().lower() not in ("0", "false", "no", "off")
            try:
                import hk_radar
                if fmt in ("prompt", "ai", "ai-prompt"):
                    return self.send_text(HTTPStatus.OK, hk_radar.prompt_today(),
                                          "text/plain; charset=utf-8")
                report = hk_radar.discover_fresh(force=force_live)
            except Exception as error:
                return self.send_json(HTTPStatus.OK, {"error": str(error)})
            return self.send_json(HTTPStatus.OK, report)
        if path == "/api/ah":
            # 「A+H 溢价看板」：A 侧同花顺（腾讯兜底）× H 侧东财 × 汇率中间价，
            # 模块内 900s 缓存；无双边行情时 ok=False 如实返回，页面整段省略。
            # ?demo=1 用内置示例包（离线预览模板，demo=True 显式标注）。
            qs = parse_qs(query)
            demo = (qs.get("demo") or [""])[0].strip().lower() in ("1", "true", "yes", "on")
            try:
                report = ah_pairs.demo_report() if demo else ah_pairs.analyze()
            except Exception as error:
                return self.send_json(HTTPStatus.OK, {"error": str(error)})
            return self.send_json(HTTPStatus.OK, report)
        if path == "/api/jin10":
            # 「金十快讯」独立栏目：J10_TOKEN 走金十 MCP，无 token 退回公开最新
            # 快讯；模块内 300s 缓存；失败 ok=False 如实返回，页面整段省略。
            # 页面「全量全文」默认取 50 条（?limit= 可收窄），推送仍用 20 条摘要档。
            qs = parse_qs(query)
            try:
                page_limit = int((qs.get("limit") or ["50"])[0])
            except (TypeError, ValueError):
                page_limit = 50
            page_limit = max(1, min(page_limit, 50))
            try:
                report = jin10_feeds.flash_report(limit=page_limit)
            except Exception as error:
                return self.send_json(HTTPStatus.OK, {"error": str(error)})
            # 分主题概括随接口下发（页面主题速览 + 推送摘要共用；全量全文直接渲染 items）。
            # 概括失败不影响 items 主数据，页面回退旧列表渲染。
            if isinstance(report, dict) and report.get("ok") and report.get("items"):
                try:
                    report["summaries"] = [
                        {"theme": g["theme"], "count": g["count"],
                         "summary": g["summary"], "latest": g["latest"],
                         "important": g["important"]}
                        for g in sources.jin10_theme_summaries(report["items"], max_themes=6)
                    ]
                except Exception:                       # noqa: BLE001
                    report["summaries"] = []
            return self.send_json(HTTPStatus.OK, report)
        if path == "/api/alphapilot":
            qs = parse_qs(query)
            check = (qs.get("check") or [""])[0].strip().lower() in ("1", "true", "yes", "on")
            try:
                report = alphapilot_feeds.check() if check else alphapilot_feeds.status()
            except Exception as error:
                report = {"ok": False, "error": str(error)}
            return self.send_json(HTTPStatus.OK, report)
        if path == "/api/sina":
            # 新浪财经 MCP 总报告：A+H 量价（ah_vp）+ 市场透视七组。
            # SINA_TOKEN → X-Auth-Token 会话鉴权；报告 300s + 按组 TTL 缓存；
            # 直返含 display_config（前端标签/模板/精度）与 health（探针建议）；
            # 无 token / 全组失败 → ok=False 如实返回，页面整段省略。
            try:
                report = sina_mcp_feeds.overview_report()
            except Exception as error:
                report = {"ok": False, "error": str(error)}
            return self.send_json(HTTPStatus.OK, report)
        if path == "/api/quant":
            # 「AI 量化日报」：五维分析 + 策略信号 + 风险 + 100 字摘要 + 42 个原子动作方案。
            # ?demo=1 用内置示例数据包（离线预览模板）；?format=markdown 直接返回归档用 Markdown；
            # ?date=YYYY-MM-DD 指定交易日（非交易日返回 status=skipped）。
            qs = parse_qs(query)
            demo = (qs.get("demo") or [""])[0].strip().lower() in ("1", "true", "yes", "on")
            fmt = (qs.get("format") or ["json"])[0].strip().lower()
            as_of = (qs.get("date") or [""])[0].strip() or None
            cache_key = (as_of, demo)
            now = time.time()
            cached = _QUANT_CACHE["payload"]
            if (cached is not None and _QUANT_CACHE["key"] == cache_key
                    and now - _QUANT_CACHE["at"] < _QUANT_TTL):
                report = cached
            else:
                try:
                    if demo:
                        report = quant_daily.daily(as_of=as_of, demo=True)
                    elif not quant_daily.trading_day(as_of)["is_trading_day"]:
                        # 非交易日先判掉：不必为了「无日报」去抓行情和 69 个快讯源。
                        report = quant_daily.daily(as_of=as_of)
                    else:
                        payload = get_market()
                        brief = get_brief()
                        report = quant_daily.daily(as_of=as_of,
                                                   market=payload["market"], brief=brief)
                except Exception as error:
                    return self.send_json(HTTPStatus.OK, {"error": str(error)})
                _QUANT_CACHE.update({"at": now, "payload": report, "key": cache_key})
            if fmt in ("markdown", "md"):
                return self.send_text(HTTPStatus.OK, report.get("markdown") or report.get("summary", ""),
                                      "text/markdown; charset=utf-8")
            return self.send_json(HTTPStatus.OK, report)
        if path in ("/api/hallmark", "/api/deai"):
            # 去 AI 味体检：规则取自 Nutlope/hallmark（MIT）。
            # ?surface=push|page|all，?mode=polish|audit|off（仅报告里回显请求模式）。
            qs = parse_qs(query)
            surface = (qs.get("surface") or ["all"])[0].strip().lower()
            if surface not in ("push", "page", "all"):
                return self.send_json(HTTPStatus.BAD_REQUEST, {
                    "message": "surface 只能是 push / page / all",
                    "surfaces": ["push", "page", "all"],
                })
            mode = (qs.get("mode") or [None])[0]
            try:
                return self.send_json(HTTPStatus.OK, hallmark_report(surface, mode))
            except Exception as error:
                return self.send_json(HTTPStatus.OK, {"error": str(error), "status": "error"})
        if path in ("/api/humanizer", "/api/text-deai"):
            # 文本内容层去 AI 味体检：规则取自 op7418/Humanizer-zh 等 MIT 项目。
            qs = parse_qs(query)
            surface = (qs.get("surface") or ["all"])[0].strip().lower()
            if surface not in ("push", "page", "all"):
                return self.send_json(HTTPStatus.BAD_REQUEST, {
                    "message": "surface 只能是 push / page / all",
                    "surfaces": ["push", "page", "all"],
                })
            mode = (qs.get("mode") or [None])[0]
            try:
                return self.send_json(HTTPStatus.OK, humanizer_report(surface, mode))
            except Exception as error:
                return self.send_json(HTTPStatus.OK, {"error": str(error), "status": "error"})
        if path == "/api/deepseek/status":
            # DeepSeek Search & Fetch 配置自检（2026-10-17 新 API）：不泄漏 Key，
            # 附全部已接入搜索的数据源清单，供页面状态与排障。
            payload = deepseek_search.status()
            payload["search_backed_sources"] = sources.deepseek_search_sources()
            payload["fallback"] = "未启用/搜索失败时搜索型源回退 Google News RSS，再回退演示数据"
            return self.send_json(HTTPStatus.OK, payload)
        if path == "/api/search":
            # DeepSeek 全网搜索：?q=关键词&count=10&need_content=0（支持 site:/lang:/after: 算子）。
            qs = parse_qs(query)
            q = (qs.get("q") or qs.get("query") or [""])[0].strip()
            if not q:
                return self.send_json(HTTPStatus.BAD_REQUEST,
                                      {"message": "缺少搜索关键词：请传 q（1-128 字符，可用 site:/lang:/after: 算子）"})
            try:
                count = int((qs.get("count") or ["10"])[0])
            except ValueError:
                count = 10
            need_content = (qs.get("need_content") or [""])[0].strip().lower() in ("1", "true", "yes", "on")
            try:
                items, cache_hit = cached_web_search(q, deepseek_search.clamp_count(count), need_content)
            except deepseek_search.DeepSeekSearchError as error:
                return _deepseek_error_response(self, error)
            # 改进（研报栏目方案）：跨源同事件聚类去重 + 官方/社区/媒体分层 + 多样性提示。
            items = sources.cluster_news_items(items)
            for item in items:
                if isinstance(item, dict):
                    item["layer"] = sources.news_layer(item.get("url") or "",
                                                       item.get("site_name") or "")
            return self.send_json(HTTPStatus.OK, {
                "query": q, "count": len(items), "cached": cache_hit,
                "provider": "deepseek-search", "results": items,
                "diversity_note": sources.news_diversity_note(items),
            })
        if path in ("/api/wechat-format/status", "/api/wechat/status"):
            return self.send_json(HTTPStatus.OK, {
                "ok": True,
                "engine": "WeChat Formatter 0.6.6",
                "templates": 72,
                "categories": 6,
                "ai": {
                    "default_provider": "deepseek",
                    "deepseek_configured": bool(os.environ.get("DEEPSEEK_API_KEY", "").strip()),
                    "providers": list(wechat_formatter.AI_PROVIDERS),
                },
                "wechat": {
                    "draft_sync": True,
                    "credentials_persisted": False,
                    "max_sync_images": wechat_formatter.MAX_SYNC_IMAGES,
                },
            })
        if path == "/api/fetch":
            # DeepSeek Fetch：抓单页 Markdown 正文（?url=...）。
            target = (parse_qs(query).get("url") or [""])[0].strip()
            if not target:
                return self.send_json(HTTPStatus.BAD_REQUEST, {"message": "缺少 url 参数"})
            try:
                page = sources.fetch_web_page(target)
            except deepseek_search.DeepSeekSearchError as error:
                return _deepseek_error_response(self, error)
            return self.send_json(HTTPStatus.OK, page)
        if path == "/api/brief":
            # 可选 ?section=policy|world|civic|finance|trending：只返回该板块的源（走同一份缓存）。
            section = (parse_qs(query).get("section") or [""])[0].strip()
            if section and section not in sources.SECTION_KEYS:
                return self.send_json(HTTPStatus.NOT_FOUND, {"message": f"板块不存在：{section}",
                                                             "sections": sources.SECTION_KEYS})
            try:
                brief = get_brief()
            except Exception as error:  # 抓取异常也返回可用结果
                brief = {"error": str(error)}
            if section and "error" not in brief:
                brief = {name: brief.get(name, []) for name in sources.sources_in_section(section)}
            return self.send_json(HTTPStatus.OK, brief)
        return super().do_GET()

    def _read_json_body(self) -> dict:
        """读取 POST JSON body；无 body / 非法 JSON 返回 {}（供各接口自行报缺参）。"""
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length <= 0:
            return {}
        try:
            parsed = json.loads(self.rfile.read(length).decode("utf-8"))
        except (ValueError, UnicodeDecodeError, OSError):
            return {}
        return parsed if isinstance(parsed, dict) else {}

    def do_POST(self):
        path = self.path.split("?", 1)[0]
        if path in ("/api/wechat-format/ai", "/api/wechat/ai-format",
                    "/api/wechat-format/local", "/api/wechat/sync", "/api/wechat/draft",
                    "/api/wechat/ip-diagnostic", "/api/wechat/ip"):
            try:
                request_size = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                request_size = 0
            small_json = path in ("/api/wechat-format/ai", "/api/wechat/ai-format",
                                  "/api/wechat-format/local")
            limit = 1024 * 1024 if small_json else 80 * 1024 * 1024
            if request_size > limit:
                return self.send_json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {
                    "success": False, "error": "请求体过大，请减少图片或拆分文章"
                })
        if path in ("/api/wechat-format/ai", "/api/wechat/ai-format"):
            body = self._read_json_body()
            if not self._same_origin_or_local():
                return self.send_json(HTTPStatus.FORBIDDEN, {"error": "拒绝跨站请求"})
            markdown = body.get("markdown")
            if not isinstance(markdown, str) or not markdown.strip():
                return self.send_json(HTTPStatus.BAD_REQUEST, {"error": "请提供需要排版的 Markdown 内容"})
            if len(markdown) > wechat_formatter.MAX_AI_INPUT_LENGTH:
                return self.send_json(HTTPStatus.BAD_REQUEST, {
                    "error": f"内容过长（{len(markdown)} 字符），请控制在 "
                             f"{wechat_formatter.MAX_AI_INPUT_LENGTH} 字符以内"
                })
            try:
                config = wechat_formatter.resolve_ai_config(body)
                upstream = wechat_formatter.open_ai_stream(config, markdown)
            except wechat_formatter.WeChatFormatterError as error:
                return self.send_json(error.status, {"error": error.message, "code": error.code})
            content_type = upstream.headers.get("content-type") or "text/event-stream; charset=utf-8"
            return self.send_stream(upstream, content_type)
        if path in ("/api/wechat/sync", "/api/wechat/draft"):
            if not self._same_origin_or_local():
                return self.send_json(HTTPStatus.FORBIDDEN, {"success": False, "error": "拒绝跨站请求"})
            body = self._read_json_body()
            try:
                result = wechat_formatter.sync_wechat_draft(body)
            except wechat_formatter.WeChatFormatterError as error:
                return self.send_json(error.status, {
                    "success": False, "error": error.message, "code": error.code
                })
            except Exception as error:  # noqa: BLE001 - 不向前端泄漏堆栈
                print(f"WeChat sync error: {error}", flush=True)
                return self.send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {
                    "success": False, "error": "服务器异常", "details": "草稿同步失败"
                })
            status = HTTPStatus.OK if result.get("success") else HTTPStatus.BAD_REQUEST
            if result.get("error") == "微信授权失败":
                status = HTTPStatus.UNAUTHORIZED
            return self.send_json(status, result)
        if path in ("/api/wechat/ip-diagnostic", "/api/wechat/ip"):
            if not self._same_origin_or_local():
                return self.send_json(HTTPStatus.FORBIDDEN, {"success": False, "error": "拒绝跨站请求"})
            try:
                result = wechat_formatter.diagnose_wechat_ip(self._read_json_body())
            except Exception as error:  # noqa: BLE001
                print(f"WeChat IP diagnostic error: {error}", flush=True)
                return self.send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {
                    "success": False, "status": "error", "message": "诊断请求失败，请稍后重试"
                })
            status = HTTPStatus.OK if result.get("success") else HTTPStatus.BAD_REQUEST
            return self.send_json(status, result)
        if path == "/api/wechat-format/local":
            body = self._read_json_body()
            markdown = body.get("markdown")
            if not isinstance(markdown, str):
                return self.send_json(HTTPStatus.BAD_REQUEST, {"error": "缺少 markdown"})
            if len(markdown) > wechat_formatter.MAX_AI_INPUT_LENGTH:
                return self.send_json(HTTPStatus.BAD_REQUEST, {"error": "内容过长"})
            return self.send_json(HTTPStatus.OK, {
                "markdown": wechat_formatter.format_markdown_locally(markdown)
            })
        if path == "/api/search":
            # DeepSeek 全网搜索（POST 版）：{"query": ..., "count": 10, "need_content": false}
            body = self._read_json_body()
            q = str(body.get("query") or body.get("q") or "").strip()
            if not q:
                return self.send_json(HTTPStatus.BAD_REQUEST,
                                      {"message": "缺少搜索关键词：请在 JSON body 传 query（1-128 字符）"})
            try:
                items, cache_hit = cached_web_search(
                    q, deepseek_search.clamp_count(body.get("count", 10)),
                    bool(body.get("need_content", False)))
            except deepseek_search.DeepSeekSearchError as error:
                return _deepseek_error_response(self, error)
            # 改进（研报栏目方案）：跨源同事件聚类去重 + 官方/社区/媒体分层 + 多样性提示。
            items = sources.cluster_news_items(items)
            for item in items:
                if isinstance(item, dict):
                    item["layer"] = sources.news_layer(item.get("url") or "",
                                                       item.get("site_name") or "")
            return self.send_json(HTTPStatus.OK, {
                "query": q, "count": len(items), "cached": cache_hit,
                "provider": "deepseek-search", "results": items,
                "diversity_note": sources.news_diversity_note(items),
            })
        if path == "/api/fetch":
            # DeepSeek Fetch（POST 版）：{"url": "https://..."} → 单页 Markdown 正文。
            body = self._read_json_body()
            target = str(body.get("url") or "").strip()
            if not target:
                return self.send_json(HTTPStatus.BAD_REQUEST, {"message": "缺少 url 参数"})
            try:
                page = sources.fetch_web_page(target)
            except deepseek_search.DeepSeekSearchError as error:
                return _deepseek_error_response(self, error)
            return self.send_json(HTTPStatus.OK, page)
        if path != "/api/run":
            return self.send_json(HTTPStatus.NOT_FOUND, {"message": "接口不存在"})

        token = os.environ.get("PUSHPLUS_TOKEN")
        if not token:
            return self.send_json(HTTPStatus.SERVICE_UNAVAILABLE, {
                "message": "服务端未配置 PUSHPLUS_TOKEN，未执行推送。"
            })
        token = token.strip()  # 防止环境变量混入空白字符

        # ── 推送前检查：大盘数据必须是最新，不是最新就不推（与 push_brief.py 同一套闸门）──
        market_payload = get_market()
        freshness = market_payload["freshness"]
        if _skip_market_check():
            print("警告：SKIP_MARKET_CHECK 已启用，跳过大盘数据新鲜度检查（仅限测试/应急）", flush=True)
        elif not freshness.get("ok"):
            return self.send_json(HTTPStatus.CONFLICT, {
                "message": f"已取消推送：大盘数据非最新——{freshness.get('reason')}",
                "freshness": freshness,
            })

        # ── 推送前检查：敏感词检测（与 push_brief.py 同一套闸门，对齐国家互联网信息规定）──
        if not sensitive.skip_enabled() and os.environ.get("SENSITIVE_FORCE", "").strip().lower() == "block":
            gate = sensitive.check_push("", "")
            return self.send_json(HTTPStatus.UNPROCESSABLE_ENTITY, {
                "message": f"已取消推送：内容未通过敏感词检测——{gate.get('reason')}",
                "sensitive": gate,
            })

        # 真实抓取六大板块全部数据源并生成 HTML 简报（网络不可用时自动回退内置演示数据）。
        try:
            brief = get_brief()
        except Exception:
            brief = sources.collect_all()
        if sensitive.skip_enabled():
            print("警告：SKIP_SENSITIVE_CHECK 已启用，跳过敏感词检测（仅限测试/应急）", flush=True)
        else:
            brief, filtered = sensitive.filter_brief(brief)
            if filtered["dropped_count"]:
                print(f"敏感词检测：{filtered['reason']}", flush=True)
        sina_mcp = None
        if os.environ.get("SINA", "1").strip().lower() not in ("0", "false", "off", "no"):
            try:
                candidate = sina_mcp_feeds.overview_report(force=True)
                if isinstance(candidate, dict) and candidate.get("ok"):
                    sina_mcp = candidate
                    if not isinstance(candidate.get("ah_vp"), dict):
                        print("诊断：新浪 MCP 本轮无 A+H 量价组（ah_vp 缺失），"
                              f"errors={candidate.get('errors')}", flush=True)
                else:
                    cand = candidate if isinstance(candidate, dict) else {}
                    print("诊断：新浪取数未取得总报告（ok=False），本轮不带新浪两卡；"
                          f"error={cand.get('error') or cand.get('sina_error') or '-'}；"
                          f"errors={cand.get('errors') or '-'}", flush=True)
            except Exception as error:
                print(f"新浪MCP取数跳过：{error}", flush=True)
        content = sources.build_html(brief, review=sources.analyze_ashare(market_payload["market"]),
                                     sina_mcp=sina_mcp)

        # ── 推送前检查：去 AI 味（与 push_brief.py 同一套闸门，规则取自 Nutlope/hallmark）──
        # 支持前端临时切换模式：POST body {"deai_mode": ..., "humanizer_mode": ...}。
        deai_mode = humanizer_mode = None
        try:
            length = int(self.headers.get("Content-Length") or 0)
            if length > 0:
                body = json.loads(self.rfile.read(length).decode("utf-8"))
                if isinstance(body, dict):
                    if body.get("deai_mode"):
                        deai_mode = str(body["deai_mode"]).strip().lower()
                    if body.get("humanizer_mode"):
                        humanizer_mode = str(body["humanizer_mode"]).strip().lower()
        except (ValueError, UnicodeDecodeError, OSError):
            deai_mode = humanizer_mode = None
        deai = hallmark_deai.check_push("", content, mode=deai_mode)
        print(f"去 AI 味：{deai['reason'] or deai['mode']}", flush=True)
        if not deai["ok"]:
            return self.send_json(HTTPStatus.UNPROCESSABLE_ENTITY, {
                "message": f"已取消推送：去 AI 味严格模式拦截——{deai['reason']}",
                "hallmark": deai.get("report", {}).get("after", {}),
            })
        content = deai["content"]

        # ── 文本内容层去 AI 味（Humanizer-zh 静态子集），与 push_brief.py 同一套闸门。
        human = humanizer_zh.check_push("", content, mode=humanizer_mode)
        print(f"文本去 AI 味：{human['reason'] or human['mode']}", flush=True)
        if not human["ok"]:
            return self.send_json(HTTPStatus.UNPROCESSABLE_ENTITY, {
                "message": f"已取消推送：文本去 AI 味严格模式拦截——{human['reason']}",
                "humanizer": human.get("report", {}).get("after", {}),
            })
        content = human["content"]

        payload = {
            "token": token,
            "title": PUSH_TITLE,
            "content": content,
            "template": "html",
        }
        gate = sensitive.check_push(payload["title"], payload["content"])
        print(f"敏感词检测：{gate['reason']}", flush=True)
        if not gate["ok"]:
            return self.send_json(HTTPStatus.UNPROCESSABLE_ENTITY, {
                "message": f"已取消推送：内容未通过敏感词检测——{gate.get('reason')}",
                "sensitive": gate,
            })
        # 默认一对一：不带 topic 字段；只有显式配置群组编码才走一对多。
        if PUSHPLUS_TOPIC:
            payload["topic"] = PUSHPLUS_TOPIC
        try:
            request = Request(
                PUSHPLUS_API_URL,
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"}, method="POST",
            )
            with urlopen(request, timeout=15) as response:
                result = json.loads(response.read().decode("utf-8"))
            if result.get("code") != 200:
                # 官方文档：code=999 等错误需「具体查看返回内容」，把完整返回体与排查建议一并透出。
                from push_brief import PUSHPLUS_ERROR_HINTS
                code = result.get("code")
                data_detail = result.get("data")
                message = f"PushPlus 拒绝（code={code}）：{result.get('msg', '')}"
                if data_detail and any(kw in str(data_detail) for kw in ("过大", "超长", "限制", "大小")):
                    hint = (f"推送内容超过 PushPlus 限制（{data_detail}）。默认按 10 万字会员口径生成；"
                            f"若账号未开通会员请设 PUSHPLUS_MEMBER=0 退回 2 万字精选口径，"
                            f"或用 PUSHPLUS_MAX_CHARS 指定字符上限")
                else:
                    hint = PUSHPLUS_ERROR_HINTS.get(code)
                    if hint and data_detail and str(data_detail) not in hint:
                        hint += f"｜服务端返回：{data_detail}"
                if hint:
                    message += f"｜排查建议：{hint}"
                message += f"｜完整返回：{json.dumps(result, ensure_ascii=False)}"
                return self.send_json(HTTPStatus.BAD_GATEWAY, {"message": message})
        except HTTPError as error:
            detail = ""
            try:
                detail = error.read().decode("utf-8", "replace")
            except Exception:
                pass
            return self.send_json(HTTPStatus.BAD_GATEWAY, {
                "message": f"PushPlus 请求失败：{error}；返回内容：{detail}"
            })
        except (URLError, TimeoutError, json.JSONDecodeError) as error:
            return self.send_json(HTTPStatus.BAD_GATEWAY, {"message": f"PushPlus 请求失败：{error}"})

        return self.send_json(HTTPStatus.OK, {"message": "简报已推送至 PushPlus"})

    def _same_origin_or_local(self) -> bool:
        """浏览器跨站 POST 必须同源；无 Origin 的命令行/测试调用放行。"""
        origin = (self.headers.get("Origin") or "").strip()
        if not origin:
            return True
        try:
            from urllib.parse import urlparse
            origin_host = urlparse(origin).netloc.lower()
        except ValueError:
            return False
        request_host = (self.headers.get("Host") or "").strip().lower()
        forwarded_host = (self.headers.get("X-Forwarded-Host") or "").strip().lower()
        return bool(origin_host) and origin_host in {request_host, forwarded_host}

    def send_stream(self, upstream, content_type: str):
        """透传模型 SSE/JSON 流；不落盘、不缓存，断流时由前端提示保留原文。"""
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", content_type)
        self.send_header("X-WeChat-Formatter-Stream", "raw-upstream")
        self.end_headers()
        try:
            while True:
                chunk = upstream.read(8192)
                if not chunk:
                    break
                self.wfile.write(chunk)
                self.wfile.flush()
        except Exception:
            # 客户端中断或上游断流时无法再补发状态码；前端会保留原文。
            pass
        finally:
            try:
                upstream.close()
            except Exception:
                pass

    def send_text(self, status, body: str, content_type: str = "text/plain; charset=utf-8"):
        payload = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def send_json(self, status, data):
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "4173"))
    print(f"Serving 八爪 AI·全景分析 at http://0.0.0.0:{port}")
    ThreadingHTTPServer(("0.0.0.0", port), Handler).serve_forever()
