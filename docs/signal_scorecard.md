# 判断信号记分系统 + 研报栏目方案改进（2026-12-11）

> 背景：考察 GitHub 研报 / 多智能体项目的可迁移机制（见文末对照表），
> 落地「5 项公共机制 + 13 个栏目」的方案改进。**全部为确定性计算与本地账本，
> 不引入新外部 API，不改变既有统计口径。**

## 一、判断信号记分系统（`signal_scorecard.py`）

### 为什么

借鉴 **TradingAgents**（分析师 → 多空辩论 → 风控 → 决策）与 **ai-hedge-fund**
（信号 `{sig, conf}` → 内置回测、Sharpe/回撤）的闭环：本仓库的判断型栏目
（看盘 / 政策 / 板块机会 / 大 V / 量化 / 指标）原先「说完就忘」——
每天给方向，但从不回头核对对错。记分系统把每条判断登记为
**带方向、置信度与到期日的信号**，到期后用大盘指数涨跌结算，页面与推送
从同一份账本读「记分卡」与「昨日复盘」。

### 口径（全部可复算）

- **账本**：纯本地 JSON（`signal_scorecard_state.json`，已 gitignore）。
  环境变量 `SIGNAL_SCORECARD_PATH` 可改路径（测试注入临时文件）。
  文件不存在 = 空账，**绝不阻塞推送**。
- **登记**：`record(entries, as_of)`；同一 `(as_of, section, key)` 幂等去重；
  **中性判断（direction=0）不登记**——没有方向就没有可结算的对错。
- **结算**：`resolve(index_pct, as_of)`；到期（`as_of + horizon_days`）后用
  当日主指数涨跌结算：`方向 × 涨跌幅 ≥ +0.05%` 记命中，`≤ -0.05%` 记未命中，
  其间记**平盘**（平盘不进命中率分母）。缺市场的条目保持 pending，下次再算。
- **代理结算**：板块 / 大 V / 量化 / 指标没有一一对应的指数，用宽基指数代理，
  条目里显式标注 `proxy=True`（页面文案「记分 n/m」不冒充精确匹配）。
- **复盘行**：`review_line(as_of)` = 当天结算掉的判断命中情况，
  由 `push_brief.main()` 传入 `build_html(review_line=...)` 渲染到开篇卡。

### 信号来源（`sources.scorecard_entries`，仅推送调用，页面只读）

| 栏目 | 方向判定 | 市场 | 到期 | 代理 |
|---|---|---|---|---|
| AI 看盘 ×3 市 | 主指数涨跌（±0.05% 容差） | ashare / hk / us | 1 天 | 否 |
| AI 政策分析 ×3 市 | 指数分 ≥+0.45 / ≤-0.45 | ashare / hk / us | 3 天 | 否 |
| AI 板块机会 | 净多 Top2（+1）/ 净空 Top1（-1） | ashare | 3 天 | 是 |
| 大 V 分析 | 风险评分 ≥60 看空 / ≤40 看多 | ashare | 5 天 | 是 |
| AI 量化日报 | 权益仓位 >55% 看多 / <45% 看空 | ashare | 3 天 | 是 |
| 指标实测 | 10 指标×4 指数投票差 ≥6 | ashare | 2 天 | 是 |

### 持久化

- 本地：三个账本（记分 / 开篇历史 / 雷达轨迹）均 gitignore。
- CI（`.github/workflows/daily-push.yml`）：`actions/cache` 前缀键
  `column-state-` 跨运行恢复与存回，记分卡按日累计不归零。
- 开篇历史 `brief_history.json`（`BRIEF_HISTORY_PATH`）：存 bias / 热点主题，
  供「变化：情绪 偏多→中性」与板块「提及 ↑↓→」对比。
- 雷达轨迹 `radar_history.json`（`RADAR_HISTORY_PATH`）：存当日标题，
  供 `/api/radar` 的「续报 n/m 条昨日已见」趋势。

## 二、5 项公共机制落点

| 机制 | 借鉴 | 落点 |
|---|---|---|
| 证据角标 | FinRobot numeric provenance / GPT-Researcher citations | `sources.evidence_badge()`：有原文链接输出可点击 `[源]`，无链接退化纯文本，**绝不编造 URL**；用于板块机会证据、热力图 Top3 证据 |
| 多空辩论 | TradingAgents 多空研究员 + FinRobot debate agents | `sources.compose_debate()`；政策分析（`policy["debate"]`）与政策深度卡「多空辩论 · 证据与裁决」层；大 V / 板块机会由既有证据模板化组装 |
| 记分系统 | ai-hedge-fund 回测 + FinRpt 评级校正 | 上表；量化卡展示「记分卡：近 n 项判断命中 m」，板块行展示「记分 m/n（x%）」 |
| 大纲先行 | STORM outline-first | `analyze_brief()["outline"]`：情绪 / 板块 / 政策 / 大V / 热力各一句话，开篇卡 level≥2 渲染 |
| 质量评测回归 | FinRpt 11 指标 | `test_sources.QualityMetricsTests`：数值密度（0–1）、证据引用覆盖（每条必有 source）、独立源计数 ≥1 |

## 三、逐栏目改进对照

| 栏目 | 新增 | 说明 |
|---|---|---|
| AI 每日总结 | `outline` / `confidence` / `changes` / `falsifiers` + 复盘行 | 置信 = 样本量×主题覆盖（≥30 且 ≥3 主题=高，≥12=中）；变化需有历史；证伪条件按情绪给定 |
| AI 看盘 | 结论·强度·置信（`market_verdict`） | 强度 = 主指数 \|pct\| 分档（≥1.5 强 / ≥0.5 中）；置信 = 六维度数据齐全度 |
| AI 情绪热力图 | `numeric_ratio`（数值密度）、关键词 `numeric`、Top3 证据行 | 热度公式本就含跨源加权（`提及×(1+ln(跨源+1))`），本次补 NumberRate 与可溯源证据 |
| AI 政策分析 | `boundary`（阈值 ±0.05 边界提示）、`counter`（反方论据）、`debate` | 阈值 0.45 / 1.2（见 docs/ai_policy_section.md）；反方为确定性模板 |
| AI 政策深度 | 「多空辩论 · 证据与裁决」层 | 多 = support_events Top2，空 = pressure_events Top2，裁决 = 鹰鸽取向 |
| AI 板块机会 | `expires`（3 天有效期）、`track`（记分，样本 <3 = 待积累）、`trend`（提及 ↑↓→） | 证据行附「[原文]」角标 |
| 大 V 分析 | 情景 `window_days` / `deadline`（base30 / escalation14 / detente21 天） | 记分卡由 risk_score 信号累计；既有 falsifiers / 权重不动 |
| 全网搜索 | 聚类去重（difflib ≥0.62）、`layer`（官方/社区/媒体）、`diversity_note` | GET+POST `/api/search`；app.js 显示分层 chip 与「同事件 n 源」。快讯卡维持「不标注来源」既有口径 |
| AI 量化日报 | 记分卡行、数据溯源行（`provenance_stats` 实时/代理/缺）、风险闸门（仓位 ≥70% 且有高风险 → 降档提示） | 复用既有字段，不改日报本体 |
| AI 独立开发雷达 | `tiers`（1 官方 / 2 社区 / 3 聚合）、`clusters`（跨源同项目）、`trend`（续报） | 页面与 `/api/radar` 展示；历史读写 `radar_history.json` |
| 指标公式库 | 每行 `perf`（近 40 交易日逐日重放、对次日收益结算胜率）+ `leaderboard` | 样本 <5 不给胜率；760 根合成 K 线下必有真实样本 |
| 去 AI 味体检 | `numbers_preserved` / `numbers_lost`（改写前后数字序列比对） | 事实保护的可回归断言（`test_hallmark_deai.NumbersPreservedTest`） |
| 推送计划 | `PUSH_TIER=summary` 摘要版（12,000 字）+ 复盘行 + 账本登记/落盘编排 | `push_brief.main()`：结算 → 复盘行 → 渲染 → 登记 → 落盘 |

## 四、开关与环境变量

| 变量 | 作用 | 默认 |
|---|---|---|
| `SIGNAL_SCORECARD_PATH` | 记分账本路径 | 仓库根 `signal_scorecard_state.json` |
| `BRIEF_HISTORY_PATH` | 开篇历史路径 | 仓库根 `brief_history.json` |
| `RADAR_HISTORY_PATH` | 雷达轨迹路径 | 仓库根 `radar_history.json` |
| `PUSH_TIER=summary` | 推送摘要版（12,000 字符口径） | 未设 = 完整版 |

## 五、考察对象 → 机制对照

| 项目 | star 量级 | 迁移的机制 |
|---|---|---|
| AI4Finance-Foundation/FinRobot | — | 数字代码算 / 叙述才交给 LLM、数值 provenance、13 章置信+证伪、debate agents |
| FinRpt（arXiv 2511.07322） | — | 六段式研报、11 指标评测、评级与历史走势一致性（→ 记分卡）、NumberRate（→ 数值密度） |
| assafelovic/gpt-researcher | ~29k | 引用第一（证据角标）、Reviewer 校验（→ 去 AI 味数字保真）、独立源计数与多样性提示 |
| stanford-oval/storm | ~31k | 大纲先行（→ 开篇 outline） |
| TauricResearch/TradingAgents | ~80k | 多空辩论、深度分级（→ PUSH_TIER） |
| virattt/ai-hedge-fund | ~59k | `{sig, conf}` 信号流、回测记分卡（→ signal_scorecard） |
