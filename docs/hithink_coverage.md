# 同花顺 API × 栏目数据覆盖审查（2026-12-12）

> 审查对象：`Hithink-Tech-Org/Financial-API` 的 `docs/api` 契约目录（83 份文档）
> × 本仓库 14 个栏目（index.html h2 顺序）的数据需求。
> 结论与落地见「三、本次落地」；不接的栏目都给了明确理由，后续复查从这里出发。

## 一、契约目录审查

### 1. 端内专用禁区（9 份文档，**不接**）

`docs/api/README.md`「端内能力说明」：标记端内专用的接口**不赋予 API Key 调用权限**
（2004 无权限），文档仅供理解字段。以下 9 个已确认排除：

| 文档 | 数据 | 曾考虑的栏目 |
|---|---|---|
| a-share/capital-flow | 主力资金快照/历史/分钟 | 看盘资金维度 |
| a-share/chip-shape | 筹码分布 | 指标公式库 |
| a-share/high-frequency | 高频数据 | 量化日报 |
| a-share/special-data-turnover-prediction-snapshot | 成交额预测 | 量化日报 |
| fund/etf-flow-net-inflow-historical | 宽基 ETF 申赎净流入 | 港股 ETF 双标的 |
| futures/fundamentals-indicators-historical | 期货基本面 | — |
| index/baseinfo-new-concepts | 同花顺新增概念 | **AI 板块机会**（题材线索） |
| index/capital-flow-intraday | 指数资金分钟序列 | 看盘 |
| news/events-search | 事件检索 | 全网搜索 |

### 2. 公开端点池（key 可用，按域）

| 域 | 端点 | 说明 |
|---|---|---|
| meta | tickers-list / tickers-search | 标的目录与搜索 |
| index | a-share-index（快照 / 日K / 批量日K） | **已接入**（量价、指标实测） |
| a-share | prices、auction、anomaly-analysis、calendar、financials(-indicators)、valuations-snapshot、ipo-calendar、limit-up-data、hot-list-data、dragon-tiger×2、special-data-limit-up-statistics、auction-opportunities、corporate-actions | 个股行情/财务/估值/特色数据 |
| news | **topic-hot-list**、**news-flash**（6 栏目）、news-notice、article-detail、stock-timeline、anomaly-analysis | 资讯事件 |
| fund | fund-market/performance/portfolio/holdings/managers/quota/offering/diagnostics/news-article… | 公募基金全系 |
| futures / options / hk-share | 各域参考与行情 | 期货/期权/港股新股 |
| 其它 | market-dumps（全市场导出，须落盘） | 建库级数据 |

（加粗 = 本次审查后新接入；错误码/重试/信封约定见 `hithink_feeds.py` 模块注释。）

## 二、栏目 × 数据覆盖矩阵

| # | 栏目 | 数据需求 | 现有来源 | 同花顺可用端点 | 结论 |
|---|---|---|---|---|---|
| 1 | 推送计划 | 无（编排） | — | — | 不适用 |
| 2 | 推送前·去AI味体检 | 文本规则 | hallmark_deai | — | 不适用 |
| 3 | 推送前·文本去AI味 | 文本规则 | humanizer_zh | — | 不适用 |
| 4 | AI 量化日报 | 策略量价实测 | **已用** price_volume | limit-up-statistics 等 | **已用**；涨停情绪可作 regime 输入但会改 61 测试的策略口径 → 暂不接 |
| 5 | AI 每日总结 | 主题/多空样本 | 新闻标题词库 | topic-hot-list 可作主题证据 | **不接**：加源改变 bias 样本口径（词库统计口径是既定验收项） |
| 6 | AI 看盘 | 量价 + 广度 | **已用** price_volume；广度走东财 | limit-up-pool / limit-down-pool / limit-break-pool | **落地 ①**：维度③ 涨停归因尾注 + 东财缺数时实测兜底 |
| 7 | AI 情绪热力图 | 关键词热度（新闻） | 标题词库 | **hot-stock-list、topic-hot-list** | **落地 ②**：「市场热度」块（热股 Top5 + 专题 Top3） |
| 8 | AI 政策分析 | 政策文本 + 指数分位 | 自算 | — | 不适用（行情数据无诉求） |
| 9 | AI 政策深度 | 政策文本 | 自算 | — | 不适用 |
| 10 | AI 板块机会 | 板块线索 + 盘面验证 | 标题词库 30 板块 | limit_up_reason 归因 | **经看盘维度③统一呈现**（归因即板块线索），机会卡不加块：避免动容量与证据口径；新概念端点在端内禁区 |
| 11 | AI 独立开发雷达 | 海外社区信号 | 19 源抓取 | — | 不适用 |
| 12 | 大 V 分析 | 社媒帖 | 抓取 + 解析 | — | 不适用 |
| 13 | 全网搜索 | 检索结果 | Google News RSS / DeepSeek | news-flash 可作快讯源 | **不接**：快讯卡「不标注来源」是既定口径，搜索源结构变动需单独评审 |
| 14 | 指标公式库 | 指数日K | **已用** index_klines ×4 指数 ×10 指标 | prices（个股） | **不接**：指标实测口径=四指数日K，扩个股属口径扩张 |

覆盖率结论：**有行情/榜单数据诉求且不碰既定口径的栏目全部接上**（看盘、热力图、
量化、指标库）；文本/社媒类栏目与口径锁定类栏目如实标注不接原因。

## 三、本次落地

### 新增端点（`hithink_feeds.py`，全部公开、带重试、无 key 降级）

| 函数 | 端点 | 返回 |
|---|---|---|
| `hot_stocks(period, limit)` | `GET /api/a-share/special-data/hot-stock-list` | `{ok, items:[{name, rank, heat, rank_trend, …}]}`；period 归一 day/hour，limit 夹取 1..100 |
| `limit_stats()` | `limit-up-pool`（按连板数倒序 ≤200）+ `limit-down-pool` + `limit-break-pool` | `{ok, up, down, broken, max_streak, reasons, partial}`；计数=服务端 `pagination.total`，归因/连板取首页样本，超出标 `partial` |
| `topic_topics(limit)` | `GET /api/news/topic/hot-list` | `{ok, items:[{title, url, important_flag, propagation_chain, …}]}`；**列表键是 `data.items`（复数）**，limit 夹取 1..10 |

### 栏目接线（`sources.py`）

1. **AI 看盘维度③** `_compose_ashare_breadth(breadth, ls)`：
   - 东财广度缺涨停计数 → 同花顺实测兜底（标注「同花顺实测」）；
   - 可用时句尾追加「同花顺涨停池：最高 X 连板、归因 A ×n、B ×m」，
     `partial` 时标「首页样本」；情绪句在实测计数下同样生效。
2. **AI 情绪热力图「市场热度」**：`analyze_keyword_heatmap` 新增 `market_hot`
   （`_market_hot()`：热股 Top5 + 专题 Top5，单边失败带单边，全失败 → None），
   渲染 `_hot_block` 一行（热股带 ↑↓ 趋势箭头、专题截断 26 字，标「同花顺热榜」）；
   **level 0 摘要版不渲染**（19,500 字符配额口径）。`/api/heatmap` 自动携带该字段。

### 防限流与降级

- `_hithink_limit_stats` / `_market_hot` 结果（含失败）**进程内缓存 900s**
  （与雷达同款；无 key 不写缓存，key 不会被缓存锁死）。
- 无 key / 接口失败 → 看盘维度③退回东财口径、热力图块不渲染，**永不阻塞推送**。
- 每次推送新增 ≤5 次调用（热股 1 + 专题 1 + 涨停池 3）；自检
  `python3 hithink_feeds.py --check` 现为 **7 项**（原 4 项 + 3 新端点）。

### 测试

- `test_hithink_feeds.py` +8（NoKey×3、HotListLimitTopicTest×5：参数夹取/解析/
  partial/子调用失败降级；verify 总数 4→7）→ 25 OK。
- `test_sources.py` `HithinkCoverageTest` ×7（尾注/兜底/无 ls 不变、
  market_hot 无 key 降级/夹具渲染/单边成功/双失败 None；setUp/tearDown 清缓存
  隔离，夹具测试拦截看盘侧真实网络）。

## 四、后续可接清单（需要时从这里开工）

| 端点 | 潜在栏目 | 前提 |
|---|---|---|
| news-flash（6 栏目快讯） | 全网搜索新源 / 每日总结主题 | 单独评审来源标注与 bias 口径 |
| a-share/limit-up-statistics | 量化日报 regime 输入 | 61 个 quant 测试的策略口径评审 |
| a-share/valuations-snapshot（≤100 只批量） | 看盘估值温度 / 板块机会排序佐证 | 选样规则（宽基成分 or 机会 Top 板块龙头） |
| a-share/anomaly-analysis | 看盘异动解读维度 | 字段与东财广度的去重 |
| dragon-tiger（席位） | 板块机会资金佐证 | 盘后数据时点与推送时间匹配 |
| meta/tickers-search | 看盘/热力图个股名消歧 | 仅在出现裸代码时按需调用 |
| ~~a-share/prices 批量快照~~ | **已落地**：A+H 溢价看板 A 侧（2026-12-12，见 docs/ah_pairs.md） | 同花顺无港股行情 → H 侧走东财、汇率走候选序列 |
