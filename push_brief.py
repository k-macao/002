#!/usr/bin/env python3
"""每日简报推送脚本：供 GitHub Actions 定时（09:00 / 12:30 / 19:30 北京时间／澳门时间）或手动触发。

用法：
    PUSHPLUS_TOKEN=xxx python3 push_brief.py
可选：
    PUSHPLUS_API_URL=...     覆盖推送地址（测试时指向本地假 PushPlus）
    PUSHPLUS_TOPIC=...       群组编码（默认空 = 一对一，仅发给自己；填了才是一对多群组推送）
    MARKET_FRESHNESS_FORCE=fresh|stale  强制大盘数据检查结果（测试/应急用）
    SKIP_MARKET_CHECK=1      跳过大盘数据新鲜度检查（测试/应急用，不建议日常开启）
    SKIP_SENSITIVE_CHECK=1   跳过敏感词检测（测试/应急用，不建议日常开启）
    SENSITIVE_FORCE=pass|block
                             强制敏感词闸门结果（测试用）
    SENSITIVE_LEXICON=/path/to.txt
                             外掛敏感词（一行一词；``block:词`` 为高严重度）
    DEAI_MODE=polish|audit|off
                             推送前「去 AI 味」闸门（``hallmark_deai.py``，规则取自
                             GitHub 上的 Nutlope/hallmark，MIT 许可）。默认 polish：
                             体检 + 自动改写装饰层；audit 只体检不改写；off 跳过。
    SKIP_DEAI_CHECK=1        跳过去 AI 味闸门（测试/应急）
    DEAI_FORCE=pass|block    强制放行/拦截去 AI 味闸门（测试/应急）
    DEAI_STRICT=1            改写后仍有未修复的 Floor 命中就拦截推送（退出码 5）
    HUMANIZER_MODE=polish|audit|off
                             推送前「文本内容去 AI 味」闸门（``humanizer_zh.py``，规则取自
                             GitHub 上的 op7418/Humanizer-zh 等 MIT 项目）。默认 polish：
                             体检 + 删除零信息纯套话；audit 只体检；off 跳过。
    SKIP_HUMANIZER_CHECK=1   跳过文本去 AI 味闸门（测试/应急）
    HUMANIZER_FORCE=pass|block  强制放行/拦截（测试/应急）
    HUMANIZER_STRICT=1       改写后仍有未修复的强信号命中就拦截推送（退出码 6）
    RETRO_THEME=random       每次推送随机套用 Retro Design System 的 53 套主题之一
    RETRO_THEME=off          关闭随机主题，保留原现代金融 App 样式
    RETRO_THEME=02-windows-95 / 2
                             指定主题（slug 或编号，调试/回归用）
    HK_WEEKLY=0              关闭「AI 港股周度走势」卡片
    HK_WEEKLY_RECORD=1       推送时登记预测留痕，供后续 7 交易日真实结算

推送前闸门顺序（与 server.py ``POST /api/run`` 完全一致）：
① 大盘数据新鲜度检查 → ② 敏感词快讯过滤 → ③ 去 AI 味·设计层（Hallmark）
→ ④ **去 AI 味·文本内容层（Humanizer-zh）** → ⑤ 敏感词终检（在改写后的最终 HTML 上执行）
→ ⑥ 推送。

第 ① 步：简报里的 A 股复盘数据必须来自实时行情接口
（东方财富主源，失联时自动切换腾讯证券备用源）、且复盘日等于最近一个可复盘交易日；
不是最新（主备行情接口均不可用 / 回退内置快照 /
接口数据滞后）就放弃本次推送，退出码 3（GitHub Actions 显示为失败，便于发现）。

第 ④ 步：敏感词检测（``sensitive.py``，对齐《网络信息内容生态治理规定》）：先按条剔除违规快讯，
再扫描标题 + HTML；残留命中则放弃本次推送，退出码 4。正常财经 / 地缘新闻（战争、制裁、Iran 等）不会误伤。

推送分页（2026-12-12）：正文超过单页上限（会员 10 万字 / 普通 2 万字，
``PUSHPLUS_MAX_CHARS`` 可覆盖）时不再靠容量收敛砍内容，而是按顶层卡片边界
切成 N 页逐页发送，每页带「第 i/N 页」页眉与标题后缀；单页装得下时逐字节
保持原行为。``AH_PAIRS=0`` 关闭「A+H 溢价看板」取数；
``JIN10=0`` 关闭「金十快讯」独立栏目取数（J10_TOKEN → MCP，公开快讯兜底）；
``SINA=0`` 关闭「新浪财经」取数（市场透视走新浪 MCP；A+H 量价 MCP 主源
+ AlphaPilot / 东财公开日K兜底，``SINA_PUBLIC_FALLBACK=0`` 关公开源兜底）。

退出码：0 成功，1 未配置 token，2 推送失败，3 大盘数据非最新（已跳过推送），
4 内容未通过敏感词检测（已跳过推送），5 设计层去 AI 味严格模式拦截（已跳过推送），
6 文本层去 AI 味严格模式拦截（已跳过推送）。
"""
import json
import os
import re
from datetime import datetime
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

import hallmark_deai
import humanizer_zh
import indie_radar
import push_ui
import retro_themes
import sensitive
import signal_scorecard
import sources

API_URL = os.environ.get("PUSHPLUS_API_URL", "https://www.pushplus.plus/send")
# 群组编码：留空（默认）= 一对一推送，消息只发给 token 所属账号自己；
# 只有显式配置 PUSHPLUS_TOPIC=oai.1 才切回一对多群组推送（群成员扫码入群后均可收到）。
TOPIC = os.environ.get("PUSHPLUS_TOPIC", "").strip()
# 推送标题：脚本定时推送与本地服务 POST /api/run 手动推送共用同一常量，
# 改一处两条链路同步（原 PR #40 的结构性改进，标题值随当前口径）。
PUSH_TITLE = "八爪 AI·全景分析（对冲组合002）"
SOURCES = sources.SOURCES

# PushPlus 官方返回码 → 排查建议（https://www.pushplus.plus/doc/guide/code.html）
PUSHPLUS_ERROR_HINTS = {
    302: "未登录",
    401: "请求未授权：请到 pushplus.plus 个人中心确认「开放接口」已启用",
    403: "请求 IP 未授权：若开启了 IP 白名单，请将 GitHub Actions 出口 IP 加入白名单（或直接关闭白名单）",
    500: "PushPlus 系统异常，请稍后重试",
    888: "积分不足：免费额度用尽，需等待额度恢复或充值",
    900: "请求次数过多、账号被限流：降低推送频率后再试",
    903: "无效的用户令牌：token 不正确或已失效，请重新登录 www.pushplus.plus 复制最新 token 并更新仓库 Secret PUSHPLUS_TOKEN",
    905: "账户未完成实名认证：到 pushplus.plus 完成实名认证后即可发送",
    999: (
        "服务端验证错误（具体原因在完整返回内容里，见上一行）。常见原因："
        "① 推送内容过大（PushPlus 限制：会员 10 万字、普通账号 2 万字。本仓库默认按 10 万字口径生成；"
        "若账号未开通会员，设 PUSHPLUS_MEMBER=0 即退回 2 万字精选口径，或用 PUSHPLUS_MAX_CHARS 自定义上限）；"
        "② 账号实名认证过期，需重新认证；"
        "③ token 已失效，重新登录 www.pushplus.plus 复制最新 token"
    ),
}


def collect_brief():
    """真实抓取六大板块全部数据源（网络不可用时自动回退内置演示数据）。"""
    try:
        return sources.collect_all()
    except Exception:
        return {}


def build_content(now, review=None, brief=None, hk_review=None, us_review=None,
                  review_line=None, quant=None, indicator=None, radar=None,
                  ah=None, jin10=None, sina_mcp=None, hk_weekly=None,
                  max_length=None, retro_theme=None, research_risk=None):
    """渲染 HTML 简报。``brief`` 缺省时现场抓取；推送路径先过敏感词过滤再传入。

    ``review_line`` 为记分系统生成的「昨日复盘」行；``quant`` / ``indicator`` /
    ``radar`` / ``ah`` / ``jin10`` / ``sina_mcp`` 由 main 预先算好传入
    （同一进程只算一次），
    ``max_length`` 用于 ``PUSH_TIER=summary`` 摘要版口径。
    ``hk_weekly`` 为「AI 港股周度走势」报告（大 V 框架 × 数据）；缺省整卡省略。
    ``retro_theme`` 为本次推送选定的 Retro 主题；缺省不覆盖原样式。
    """
    if brief is None:
        brief = collect_brief()
    return sources.build_html(brief, now=now, review=review,
                              hk_review=hk_review, us_review=us_review,
                              review_line=review_line, quant=quant,
                              indicator=indicator, radar=radar, ah=ah,
                              jin10=jin10, sina_mcp=sina_mcp,
                              hk_weekly=hk_weekly,
                              max_length=max_length, retro_theme=retro_theme,
                              research_risk=research_risk)


# 全量渲染的构建上限：分页在发送侧做，这里只防病态内容把构建拖垮。
PUSH_BUILD_CAP = 600_000
# 每页给页眉留的预算（含 Retro 主题变量与长页眉；实际约 300 字符，留冗余避免装页后超限）。
_PAGE_BANNER_BUDGET = 400


def _top_level_blocks(body: str) -> list[str]:
    """把 ``<div class="bg">`` 内的正文按**顶层块**切开（深度计数，不猜类名）。

    块间空白/文本并入前一块，尾部残留并入最后一块——各块拼接 == 原文，
    分页不丢任何字符。
    """
    cuts: list[tuple[int, int]] = []
    depth = 0
    start = None
    index = 0
    length = len(body)
    while index < length:
        if body.startswith("<div", index):
            if depth == 0:
                start = index
            depth += 1
            index += 4
        elif body.startswith("</div>", index):
            depth -= 1
            index += 6
            if depth == 0 and start is not None:
                cuts.append((start, index))
                start = None
        else:
            index += 1
    if not cuts:
        return [body] if body.strip() else []
    blocks = []
    prev_end = 0
    for block_start, block_end in cuts:
        blocks.append(body[prev_end:block_end])
        prev_end = block_end
    if prev_end < length:
        blocks.append(body[prev_end:])
    return blocks


def _split_sina_ah_card(block: str, available: int) -> list[str]:
    """超长 A+H 卡按完整对子拆分，重复表头但不重复共振汇总。"""
    if 'data-sina-ah-part=' not in block:
        return []
    table = block.find('<table class="sina-ah-push-table"')
    if table < 0:
        return []
    open_end = block.find('>', table)
    close = block.find('</table>', open_end)
    if open_end < 0 or close < 0:
        return []
    pairs = list(re.finditer(r'<tbody data-pair="[^"]*">.*?</tbody>', block[open_end + 1:close], re.S))
    if len(pairs) < 2:
        return []
    prefix = block[:open_end + 1]
    head = block[open_end + 1:open_end + 1 + pairs[0].start()]
    suffix = block[close:]
    continuation = re.sub(r'<div class="ev" data-sina-ah-(?:summary|overview|legend)="true">.*?</div>',
                          '', prefix, flags=re.S)
    # 首卡标题按数据来源走（新浪 MCP / 公开源日K），续表统一只留「续表」
    continuation = re.sub(r'<span class="tag">[^<]*A\+H 量价[^<]*</span>',
                          '<span class="tag">续表</span>', continuation)
    continuation = re.sub(r'<span class="sub" data-sina-ah-meta="true"[^>]*>.*?</span>',
                          '', continuation, flags=re.S)
    chunks, current = [], []
    for match in pairs:
        pair = match.group(0)
        base = prefix if not chunks else continuation
        if current and len(base) + len(head) + sum(map(len, current)) + len(pair) + len(suffix) > available:
            chunks.append(base + head + ''.join(current) + suffix)
            current = []
            base = continuation
        if len(base) + len(head) + len(pair) + len(suffix) > available:
            return []
        current.append(pair)
    if current:
        base = prefix if not chunks else continuation
        chunks.append(base + head + ''.join(current) + suffix)
    return chunks if len(chunks) > 1 else []


def _compact_paginated_shell(content: str) -> str:
    """分页时把重复页壳收敛到当前正文实际用到的样式。

    完整推送保留完整设计系统；一旦需要分页，每页都会重复同一份 CSS。
    用 ``push_ui`` 的容量档裁掉当前正文没用到的组件规则，避免页壳挤占
    8,000 字这类自定义上限；不改变卡片文字、顺序或主题。
    """
    match = re.search(r"<style>.*?</style>", content, re.S)
    if not match or "五步设计系统" not in match.group(0):
        return content
    compact = push_ui.base_css(compact=True, markup=content)
    if len(compact) >= len(match.group(0)):
        return content
    return content[:match.start()] + compact + content[match.end():]


def paginate_content(content: str, cap: int) -> list[str]:
    """推送分页：超 ``cap`` 时按顶层卡片边界切分，每页 ≤ cap。

    - 单页装得下 → ``[content]`` 原样（既有单页行为逐字节不变）。
    - 结构识别不了（没有 ``<div class="bg">``）→ 保守不切。
    - 单个顶层块超限 → 按字符硬切（病态兜底，宁可拦腰也先发得出去）。
    - 分页前收敛重复 CSS 页壳，自定义小上限仍按真实上限分页。
    """
    if cap <= 0:
        return [content]
    if len(content) > cap:
        content = _compact_paginated_shell(content)
    if len(content) <= cap:
        return [content]
    open_marker = '<div class="bg">'
    marker_index = content.find(open_marker)
    if marker_index < 0:
        return [content]
    head = content[: marker_index + len(open_marker)]
    close = "</div>"
    body = content[marker_index + len(open_marker):].rstrip()
    if body.endswith(close):
        body = body[: -len(close)]
    blocks = _top_level_blocks(body)
    if not blocks:
        return [content]
    available = cap - len(head) - len(close) - _PAGE_BANNER_BUDGET
    if available < 400:
        return [content]          # cap 比页壳还紧，切了也发不出去
    pieces: list[str] = []
    for block in blocks:
        if len(block) > available:
            split = _split_sina_ah_card(block, available)
            pieces.extend(split or [block[offset:offset + available]
                                    for offset in range(0, len(block), available)])
        else:
            pieces.append(block)
    pages: list[list[str]] = []
    current: list[str] = []
    current_len = 0
    for piece in pieces:
        if current and current_len + len(piece) > available:
            pages.append(current)
            current, current_len = [], 0
        current.append(piece)
        current_len += len(piece)
    if current:
        pages.append(current)
    if len(pages) <= 1:
        return [content]          # 切完仍只有一页 → 原样，避免无谓变化
    total = len(pages)
    result = []
    for page_no, chunk in enumerate(pages, 1):
        banner = (
            f'<div style="margin:0 0 8px;padding:8px 12px;'
            f'border:1px solid var(--rule,#dfe3dc);'
            f'border-radius:var(--radius,8px);'
            f'background:var(--lift,#f6f7f4);font-size:11px;'
            f'color:var(--muted,#66706a);text-align:center;'
            f'font-weight:700;">八爪 AI·全景分析 · 第 {page_no}/{total} 页'
            f'（共 {total} 页，超长自动分页）</div>'
        )
        result.append(head + banner + "".join(chunk) + close)
    return result


def _skip_market_check() -> bool:
    """SKIP_MARKET_CHECK=1/true/yes/on 时跳过大盘数据新鲜度检查（测试/应急）。"""
    return os.environ.get("SKIP_MARKET_CHECK", "").strip().lower() in ("1", "true", "yes", "on")


def main():
    token = os.environ.get("PUSHPLUS_TOKEN")
    if not token:
        print("错误：未配置 PUSHPLUS_TOKEN（请在仓库 Secrets 中设置）", flush=True)
        return 1

    # 诊断：打印 token 长度，帮助排查空白字符问题
    token = token.strip()
    print(f"诊断：PUSHPLUS_TOKEN 长度={len(token)}", flush=True)
    max_chars, items_per_source = sources.pushplus_quota()
    tier = "会员 10 万字" if sources._is_pushplus_member() else "普通账号 2 万字"
    # 正文最后的「全网快讯」列表固定每源 3 条（隐藏来源）；推送口径只能把条数往下压。
    news_per_source = (sources.NEWS_ITEMS_PER_SOURCE if items_per_source is None
                       else min(items_per_source, sources.NEWS_ITEMS_PER_SOURCE))
    print(f"诊断：推送容量 {max_chars:,} 字符（{tier}上限，各留 2,000 安全余量）· "
          f"正文末尾快讯每源 {news_per_source} 条（不标注来源）· "
          f"每源抓取 {sources.default_fetch_limit()} 条", flush=True)
    print("诊断：数据板块 " + "｜".join(f"{sec['label']} {sec['count']} 源" for sec in sources.section_catalog())
          + f"（共 {len(sources.SOURCES)} 源，{sources.fetch_workers()} 线程并发抓取）", flush=True)
    if not sources._is_pushplus_member():
        print("诊断：检测到 PUSHPLUS_MEMBER=0，已按普通账号 2 万字精选口径生成；"
              "删除该变量即恢复 10 万字全量推送", flush=True)
    if TOPIC:
        print(f"诊断：本次为一对多推送（群组编码 topic={TOPIC}）", flush=True)
    else:
        print("诊断：本次为一对一推送（未配置群组编码，消息只发给自己）", flush=True)

    # ── 推送前检查：大盘数据必须是最新，不是最新就不推 ──
    market, freshness = sources.collect_market_for_push()
    print(
        "大盘数据检查：复盘日 {market_date}｜来源 {source}｜"
        "接口最新日K {latest_kline_date}｜应复盘交易日 {expected_date}".format(
            market_date=freshness.get("market_date") or "未知",
            source=freshness.get("source") or "未知",
            latest_kline_date=freshness.get("latest_kline_date") or "无",
            expected_date=freshness.get("expected_date") or "未知",
        ),
        flush=True,
    )
    if _skip_market_check():
        print("警告：SKIP_MARKET_CHECK 已启用，跳过大盘数据新鲜度检查（仅限测试/应急）", flush=True)
    elif not freshness.get("ok"):
        print(f"跳过推送：大盘数据非最新——{freshness.get('reason')}", flush=True)
        print(f"诊断：{json.dumps(freshness, ensure_ascii=False)}", flush=True)
        return 3
    else:
        print(f"大盘数据检查通过：{freshness.get('reason')}", flush=True)

    if not sensitive.skip_enabled() and os.environ.get("SENSITIVE_FORCE", "").strip().lower() == "block":
        gate = sensitive.check_push("", "")
        print(f"敏感词检测：{gate['reason']}", flush=True)
        print("跳过推送：内容未通过敏感词检测，本次不推。", flush=True)
        print(f"诊断：{json.dumps(gate, ensure_ascii=False)}", flush=True)
        return 4

    brief = collect_brief()
    if sensitive.skip_enabled():
        print("警告：SKIP_SENSITIVE_CHECK 已启用，跳过敏感词检测（仅限测试/应急）", flush=True)
    else:
        brief, filtered = sensitive.filter_brief(brief)
        if filtered["dropped_count"]:
            print(f"敏感词检测：{filtered['reason']}", flush=True)

    # ── AI 风险点：优先直搬 007 最新真实推送的同一栏目 ──
    # 定时推送与 POST /api/run 共用这条取数逻辑；普通 build_html 调用不触网。
    research_risk = sources.build_research_risk(
        brief, now=datetime.now(), allow_network=True)
    rr_remote = research_risk.get("remote") or {}
    rr_detail = rr_remote.get("source_label") or rr_remote.get("reason") or ""
    print(
        f"诊断：007 AI 风险点来源={research_risk.get('verbatim_source') or '—'}"
        f"{(' · ' + str(rr_detail)) if rr_detail else ''}"
        f"｜摘要={(research_risk.get('summary') or '')[:120]}",
        flush=True,
    )

    # ── 判断信号记分系统：先用今日大盘涨跌结算到期判断，生成「昨日复盘」行 ──
    market_date = str(freshness.get("market_date") or datetime.now().strftime("%Y-%m-%d"))
    review_line = ""
    try:
        idx_pct = {}
        indices = market.get("indices") or []
        if indices:
            try:
                idx_pct["ashare"] = float(indices[0].get("pct") or 0)
            except (TypeError, ValueError):
                pass
        signal_scorecard.resolve(idx_pct, as_of=market_date)
        review_line = signal_scorecard.review_line(as_of=market_date)
    except Exception as error:
        print(f"记分卡结算跳过：{error}", flush=True)

    # 摘要版 / 完整版：PUSH_TIER=summary 走 12,000 字精选口径（TradingAgents
    # research-depth 分级思路——浅档省字符，深档全量）。
    tier_max = None
    tier_name = os.environ.get("PUSH_TIER", "").strip().lower()
    if tier_name in ("summary", "brief"):
        tier_max = 12000
        print("诊断：PUSH_TIER=summary，按摘要版 12,000 字符口径生成（删除该变量恢复完整版）",
              flush=True)

    review = sources.analyze_ashare(market)
    try:
        hk_review = sources.analyze_hk()
    except Exception:
        hk_review = None
    try:
        us_review = sources.analyze_us()
    except Exception:
        us_review = None
    # AI 港股周度走势：大 V 六步框架 × 政策 / 跨市场 / 长历史因果日 K。
    # HK_WEEKLY=0 关闭；HK_WEEKLY_RECORD=1 才写入预测留痕，普通渲染不改文件。
    hk_weekly_report = None
    hk_weekly_enabled = os.environ.get("HK_WEEKLY", "1").strip().lower() not in (
        "0", "false", "off", "no")
    if hk_weekly_enabled:
        try:
            record_weekly = os.environ.get("HK_WEEKLY_RECORD", "").strip().lower() in (
                "1", "true", "yes", "on")
            hk_weekly_report = sources.build_hk_weekly_forecast(
                brief, us_market=us_review, record=record_weekly)
            if hk_weekly_report.get("available"):
                print("诊断：" + str(hk_weekly_report.get("headline") or ""), flush=True)
            else:
                print("港股周度走势：数据不足，本次只显示说明卡——"
                      + str(hk_weekly_report.get("reason") or ""), flush=True)
        except Exception as error:
            print(f"港股周度走势计算跳过：{error}", flush=True)
    try:
        quant = sources._quant_report(brief, review)
    except Exception:
        quant = None
    try:
        import indicator_lab
        indicator_report = indicator_lab.analyze()
    except Exception:
        indicator_report = None
    try:
        radar_report = (sources.analyze_indie_radar(history=indie_radar.load_history())
                        if sources.INDIE_RADAR_ENABLED else None)
    except Exception:
        radar_report = None
    # A+H 溢价看板：AH_PAIRS=0 关闭；无双边行情时 analyze 返回 ok=False → 整卡省略。
    ah_report = None
    ah_enabled = os.environ.get("AH_PAIRS", "1").strip().lower() not in (
        "0", "false", "off", "no")
    if ah_enabled:
        try:
            import ah_pairs
            candidate = ah_pairs.analyze()
            if isinstance(candidate, dict) and candidate.get("ok"):
                ah_report = candidate
        except Exception as error:
            print(f"A+H 看板取数跳过：{error}", flush=True)

    # 金十快讯独立栏目：JIN10=0 关闭；MCP（J10_TOKEN）与公开快讯都失败 →
    # ok=False → 整卡省略。内容超单页上限时由下方既有分页机制逐页发送。
    jin10_report = None
    jin10_enabled = os.environ.get("JIN10", "1").strip().lower() not in (
        "0", "false", "off", "no")
    if jin10_enabled:
        try:
            import jin10_feeds
            candidate = jin10_feeds.flash_report()
            if isinstance(candidate, dict) and candidate.get("ok"):
                jin10_report = candidate
        except Exception as error:
            print(f"金十快讯取数跳过：{error}", flush=True)

    # 新浪财经（MCP 总报告）：A+H 30 对逐对一周 AI 量价 + 市场透视七组。
    # SINA=0 关闭；MCP 不可用时 AlphaPilot / 东财公开日K 兜底量价组（见 sina_mcp_feeds）。
    # 取数结果必须打诊断：此前 ok=False 静默丢卡，Actions 日志里看不到任何原因。
    sina_mcp_report = None
    sina_enabled = os.environ.get("SINA", "1").strip().lower() not in (
        "0", "false", "off", "no")
    if sina_enabled:
        try:
            import sina_mcp_feeds
            candidate = sina_mcp_feeds.overview_report(force=True)
            if isinstance(candidate, dict) and candidate.get("ok"):
                sina_mcp_report = candidate
                ah_vp = candidate.get("ah_vp") if isinstance(candidate.get("ah_vp"), dict) else None
                ah_desc = "无"
                if ah_vp:
                    ah_desc = "有（public_sides=%s）" % ah_vp.get("public_sides")
                print("诊断：新浪取数 OK，组数 "
                      f"{candidate.get('n')}｜A+H 量价 {ah_desc}"
                      f"｜拉取 {candidate.get('pulled_at') or '-'}", flush=True)
                if not ah_vp:
                    print("诊断：新浪 MCP 本轮无 A+H 量价组，推送将不带量价卡；"
                          f"errors={candidate.get('errors')} "
                          f"sina_error={candidate.get('sina_error') or '-'}", flush=True)
            else:
                cand = candidate if isinstance(candidate, dict) else {}
                print("诊断：新浪取数未取得总报告（ok=False），本轮推送不带新浪两卡；"
                      f"error={cand.get('error') or cand.get('sina_error') or '-'}；"
                      f"errors={cand.get('errors') or '-'}；"
                      f"SINA_TOKEN 已配置={'是' if os.environ.get('SINA_TOKEN', '').strip() else '否'}；"
                      f"公开源兜底={'关' if os.environ.get('SINA_PUBLIC_FALLBACK', '1').strip().lower() in ('0', 'false', 'off', 'no') else '开'}",
                      flush=True)
        except Exception as error:
            print(f"新浪MCP取数跳过：{error}", flush=True)

    # 每次推送只抽一次主题；同一轮多页、重试与去 AI 味改写都沿用这一套，
    # 避免正文页和续页风格漂移。RETRO_THEME=off 可回退原现代金融样式。
    retro_theme = retro_themes.theme_for_push()
    if retro_theme:
        print(f"视觉风格：Retro Design System · {retro_theme['name']} "
              f"（{retro_theme['slug']}）", flush=True)
    else:
        print("视觉风格：原现代金融 App 样式（RETRO_THEME=off）", flush=True)

    # 完整版按 PUSH_BUILD_CAP 全量渲染（不再向容量收敛要空间），超单页上限时
    # 发送侧分页；PUSH_TIER=summary 仍按 12,000 收敛成单页。
    content = build_content(datetime.now(), review=review, brief=brief,
                            hk_review=hk_review, us_review=us_review,
                            review_line=review_line, quant=quant,
                            indicator=indicator_report, radar=radar_report,
                            ah=ah_report, jin10=jin10_report,
                            sina_mcp=sina_mcp_report,
                            hk_weekly=hk_weekly_report,
                            max_length=tier_max or PUSH_BUILD_CAP,
                            retro_theme=retro_theme,
                            research_risk=research_risk)

    # ── 登记今日判断 + 落盘开篇历史 / 雷达轨迹（页面与明日推送只读）──
    try:
        entries = sources.scorecard_entries(
            brief, review=review, hk_review=hk_review, us_review=us_review,
            quant=quant, indicator=indicator_report)
        added = signal_scorecard.record(entries, as_of=market_date)
        print(f"记分卡：登记 {added} 项新判断（候选 {len(entries)} 条）", flush=True)
    except Exception as error:
        print(f"记分卡登记跳过：{error}", flush=True)
    try:
        sources.write_brief_history(sources.analyze_brief(brief))
    except Exception as error:
        print(f"开篇历史落盘跳过：{error}", flush=True)
    try:
        if radar_report:
            indie_radar.write_history(radar_report)
    except Exception as error:
        print(f"雷达历史落盘跳过：{error}", flush=True)

    # ── 推送前闸门（新增）：去 AI 味体检 + 改写。规则取自 Nutlope/hallmark（MIT）。
    # 只改装饰层（眉标 / 装饰符号 / 中点元信息 / 追踪字距 / 单斜体词），
    # 事实保护：不动新闻正文、数字、日期、人名、引用与链接。
    # 默认 polish（改写）；DEAI_MODE=audit 只体检；off / SKIP_DEAI_CHECK 跳过。
    deai = hallmark_deai.check_push("", content)
    print(f"去 AI 味：{deai['reason'] or deai['mode']}", flush=True)
    if not deai["ok"]:
        print("跳过推送：去 AI 味严格模式拦截，本次不推。", flush=True)
        print(f"诊断：{json.dumps(deai.get('report', {}).get('after', {}), ensure_ascii=False)[:800]}",
              flush=True)
        return 5
    content = deai["content"]

    # ── 推送前闸门：文本内容层「去 AI 味」（规则取自 op7418/Humanizer-zh 等 MIT 项目）。
    # 只删零信息纯套话（升华结尾 / 客服腔 / 假互动 / 讲义腔路标词）；
    # 逐字新闻标题、证据行、数字、日期、引号原话与链接全部受保护，签名漂移整体回滚。
    human = humanizer_zh.check_push("", content)
    print(f"文本去 AI 味：{human['reason'] or human['mode']}", flush=True)
    if not human["ok"]:
        print("跳过推送：文本去 AI 味严格模式拦截，本次不推。", flush=True)
        print(f"诊断：{json.dumps(human.get('report', {}).get('after', {}), ensure_ascii=False)[:800]}",
              flush=True)
        return 6
    content = human["content"]

    # 敏感词对**全文**检测一次：分页后的每页都是全文子集 + 固定页眉，子集性质保证
    # 全文通过则每页通过（页眉文案是仓库固定文本，不含敏感词）。
    title = PUSH_TITLE
    gate = sensitive.check_push(title, content)
    print(f"敏感词检测：{gate['reason']}", flush=True)
    if not gate["ok"]:
        print("跳过推送：内容未通过敏感词检测，本次不推。", flush=True)
        print(f"诊断：{json.dumps(gate, ensure_ascii=False)}", flush=True)
        return 4

    # 验收探针：把最终推送正文里的 AI 风险点实际可见文字打进日志，
    # 便于直接核对定时/手动推送，而不是只看源码或单测。
    risk_text = sources.research_risk_section_text(content)
    if risk_text:
        print(f"诊断：推送正文 AI 风险点实文：{risk_text[:240]}", flush=True)
    else:
        print("警告：推送正文未找到 AI 风险点段落（aiRiskPoints）", flush=True)

    pages = paginate_content(content, max_chars)
    total_pages = len(pages)
    if total_pages > 1:
        print(f"诊断：正文 {len(content):,} 字符超过单页上限 {max_chars:,}，"
              f"按卡片边界分 {total_pages} 页发送", flush=True)

    for page_no, page in enumerate(pages, 1):
        payload = {
            "token": token,
            "title": title + (f"（第{page_no}/{total_pages}页）" if total_pages > 1 else ""),
            "content": page,
            "template": "html",
        }
        # 默认一对一：不带 topic 字段；只有显式配置群组编码才走一对多。
        if TOPIC:
            payload["topic"] = TOPIC

        try:
            request = Request(
                API_URL,
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urlopen(request, timeout=15) as response:
                result = json.loads(response.read().decode("utf-8"))
        except HTTPError as error:
            # HTTP 层失败时也尽量读出服务端返回体，避免丢失错误详情。
            detail = ""
            try:
                detail = error.read().decode("utf-8", "replace")
            except Exception:
                pass
            print(f"错误：PushPlus 请求失败（第 {page_no}/{total_pages} 页）：{error}；"
                  f"返回内容：{detail}", flush=True)
            return 2
        except (URLError, TimeoutError, json.JSONDecodeError) as error:
            print(f"错误：PushPlus 请求失败（第 {page_no}/{total_pages} 页）：{error}",
                  flush=True)
            return 2

        if result.get("code") != 200:
            code = result.get("code")
            data_detail = result.get("data")
            print(f"错误：PushPlus 拒绝：code={code}, msg={result.get('msg', '')}；"
                  f"第 {page_no}/{total_pages} 页", flush=True)
            # 官方文档：code=999 等错误需「具体查看返回内容」，打印完整返回体定位根因。
            print(f"诊断：PushPlus 完整返回={json.dumps(result, ensure_ascii=False)}", flush=True)
            if data_detail and any(kw in str(data_detail) for kw in ("过大", "超长", "限制", "大小")):
                hint = (f"推送内容超过 PushPlus 限制（{data_detail}）。本仓库默认按 10 万字会员口径生成；"
                        f"若账号实际未开通会员，请在 Secrets 中设 PUSHPLUS_MEMBER=0 退回 2 万字精选口径，"
                        f"或用 PUSHPLUS_MAX_CHARS 指定字符上限")
            else:
                hint = PUSHPLUS_ERROR_HINTS.get(code)
                if hint and data_detail and str(data_detail) not in hint:
                    hint += f"｜服务端返回：{data_detail}"
            if hint:
                print(f"排查建议：{hint}", flush=True)
            return 2

    print(f"推送成功：{title}" + (f"（共 {total_pages} 页）" if total_pages > 1 else ""),
          flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
