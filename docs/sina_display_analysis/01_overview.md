# 01 总览：alpha-lab 结构映射、数据流全景、三层显示结构

## 一、任务背景

新浪财经栏目由两张卡组成：

1. **「新浪财经 · A+H 量价」卡**（`#sinaAhCard`）——工商银行/中国银行/
   建设银行三对标的 × A/H 两侧 × 周/月/季涨跌幅与量变，来源为新浪 MCP
   `globalStockKlineDaily` 前复权日K（140 根）本地聚合。
2. **「新浪财经 · 市场透视」卡**（`#sinaMcpCard`）——七个红圈工具组：
   A股涨跌分布、美股涨跌分布、A股热搜、港股热度、重大事项、信披考评、
   美股个股资金。

2026-12-13 PR #98 按 MSML alpha-lab 的结构代码方法完成重构：**数据与口径
不变，显示内容结构化**——所有「显示什么、怎么显示」的决策从渲染代码中抽出，
集中到 `sina_adapter.py` 注册表，经报告的 `display_config` 键管道到两套渲染
消费方。这正对应 alpha-lab 仓库 dd3d493 的修法：MetricConfig 管道到前端。

## 二、alpha-lab 结构 ↔ 本栏目实现映射

| alpha-lab（`projects/alpha-lab`） | 本栏目实现 | 承载的显示内容/行为 |
|---|---|---|
| `MetricConfig(primary_metric, direction, extract_key, display_name, secondary_metrics)` | `sina_adapter.MetricConfig`，扩展 `unit`、`decimals` | 每指标的展示名、单位、小数位、方向 |
| `DomainAdapter{prompts, metric, experiment, domain_knowledge}`（稳定内核不动） | `sina_adapter.SinaAdapter{specs, periods, sides, fetch_budget, domain_knowledge, …}` | 域注册表与域知识摘要；内核（agent loop/providers）对应本仓的取数-渲染管线不动 |
| Phase0 manifest-resume（存在即恢复） | adapter 模块加载即 `ADAPTER.validate()` 自校验 | 坏配置启动即抛错，而非运行时才发现 |
| Phase2 Builder / Critic / Tester（fresh context 对抗，全绿才过） | `sina_verify.py`：Builder=`sina_mcp_feeds` 解析器；Critic=独立重算代码路径；Tester=CLI + 不变式 | 显示数据的正确性对抗（零 LLM 确定性实现） |
| Phase3 Strategist / Worker / 纯 Python Dispatcher + Playbook（20 次无改进收敛） | 取数 dispatcher=`plan()` 按注册表分发；知识=`docs/sina_playbook.jsonl`；探针先读 playbook | 跨轮契约累积，探针-Actions 取数模式照旧 |
| Supervisor（观测-建议） | `report["health"]{degraded, probe_needed, consecutive}` | 组失败观测与探针建议（不直接上卡片） |
| dd3d493：MetricConfig 管道至 API→前端动态渲染 | `overview()` 注入 `display_config` → `/api/sina` → `sources.py` / `app.js` | 标签、模板、精度全部配置驱动，缺配置回退字面量 |

## 三、数据流全景（取数 → 配置 → 渲染）

```
                    ┌─────────────────────────────────────────────┐
                    │ sina_adapter.py（唯一事实源，加载即自校验） │
                    │  SPECS: 8 × ToolSpec(tool/args/parser/card/  │
                    │    label/fetch_order/card_order/level/       │
                    │    templates/metrics/group_ttl)              │
                    │  MetricConfig × ~30（display_name/unit/      │
                    │    decimals/direction/extract_key）          │
                    │  PERIODS/PERIOD_LEVEL/SIDES/fetch_budget     │
                    └───────────────┬─────────────────────────────┘
                                    │ plan() / PARSERS / TTL / 预算
                                    ▼
   SINA_TOKEN ──► sina_mcp_feeds.overview(force)
                   ├─ 7 单次组（_tool_call → _group_* 解析器）
                   ├─ ah_vp 多调用组（3 对 × 2 侧日K → _period_metric）
                   ├─ 按组缓存（单次 300s / ah_vp 43200s）+ fetch 预算 13
                   ├─ health：consecutive/degraded/probe_needed
                   └─ 报告 = {ok,n,pulled_at,各组…,errors,
                              display_config, health}
                                    │
              ┌─────────────────────┼──────────────────────┐
              ▼                     ▼                      ▼
      /api/sina（server 直返）  push_brief（档位取 L0/L1/L2）  CLI --check
              │                     │
      ┌───────┴───────┐             ▼
      ▼               ▼       sources.render(level)
  app.js（页面全量）  （同一 display_config）
  renderAh/renderMcp   _render_sina_ah / _render_sina_mcp
  labelOf/tplOf/decOf  _lbl/_tpl/_dec（缺配置回退字面量）
```

两条渲染路径消费**同一份配置**：页面与推送的标签、模板、精度天然一致；
任何一侧缺配置（静态骨架、手造 dict 测试）都回退到与配置值逐字节相同的
字面量，因此输出恒等。

## 四、三层显示结构（本目录的组织方式）

### 4.1 配置层：声明「显示什么」

`sina_adapter.py` 中每个 `ToolSpec` 声明：

- **card**：`"ah"` 或 `"mcp"` —— 归属哪张卡；
- **label**：卡内行首 `<b>` 标签（如「A股涨跌」）；
- **level**：推送档位下限（0=基础、1=中档、2=高档）；
- **card_order**：卡内行顺序（mcp 卡 10/20/30/40/50/60/70）；
- **fetch_order**：取数顺序（10/20/30/40/50/60/70/80，与卡序不同：
  取数时港股热榜先于 A股热搜，展示时 A股热搜在前——两个顺序字段解耦）；
- **templates**：行模板字符串（`{key}` 占位）；
- **metrics**：指标字典（`MetricConfig` 全字段）；
- **group_ttl**：组级缓存秒数（仅 ah_vp 显式 43200，其余默认 300）；
- **multi**：是否多调用组（仅 ah_vp 为 True）。

### 4.2 管道层：装配「显示配置随报告走」

`overview()` 的 `_base()` 把 `display_config` 放进每个报告（包括失败早退的
base），`server.py /api/sina` 直返——前端零额外请求拿到全部显示配置。
`health` 同层装配，但只供运维观测，不参与渲染。

### 4.3 渲染层：执行「怎么显示」

- `sources.py`（推送）：`_render_sina_ah(level)` / `_render_sina_mcp(level)`
  ——有档位参数，按 L0/L1/L2 收敛周期与组；
- `app.js`（页面）：`renderAh(rep)` / `renderMcp(mcp)` ——无档位参数，
  始终全量（页面是参考位，不按推送档位收敛）。

## 五、档位体系（推送三档 × 页面全量）

| 档位 | 触发 | A+H 量价卡 | 市场透视卡 |
|---|---|---|---|
| L0 | `PUSH_TIER` 默认低档/敏感词收紧等 | 仅「季」周期位 | 仅两市涨跌分布（无极端区间） |
| L1 | 中档 | 「月+季」 | + 极端区间、两热榜 |
| L2 | 高档（完整版默认） | 「周+月+季」 | + 重大事项、信披考评、美股资金 |

档位收敛的实现全部来自配置：周期收敛用 `PERIOD_LEVEL`（week=2/month=1/
quarter=0，`period_level <= level` 过滤再按 level 降序）；组收敛用
`ToolSpec.level`。页面侧不传 level，等价于恒 L2 展示。

推送档位的具体判定在 `push_brief.py` / `sources.py`（既有机制，PR #98 未改）；
本栏目只消费 level 参数。

## 六、术语表（本目录统一用语）

| 术语 | 含义 |
|---|---|
| 组（group） | 一个 ToolSpec 对应的报告键，如 `cn_breadth`；共 8 组 |
| 单次组 | 一次 `tools/call` 完成的 7 组；`multi=False` |
| 多调用组 | `ah_vp`：3 对 × A/H 两侧共 6 次日K调用 |
| Builder | `sina_mcp_feeds` 的生产解析器（被校验方） |
| Critic | `sina_verify.py` 的独立重算实现（对抗方） |
| display_config | 报告中的显示配置键：`{组键: {label, card, level, card_order, templates, metrics}, periods: […], sides: […]}` |
| 行模板（template） | `{key}` 占位的行内文本，如 A股涨跌的 row/extreme |
| 回退字面量 | 消费方在 display_config 缺失时使用的、与配置值逐字节相同的默认字符串 |
| 档位（level） | 0/1/2；推送收敛用，页面恒全量 |
| playbook | `docs/sina_playbook.jsonl` 跨轮已确认契约（12 条） |
| probe_needed | supervisor 建议跑探针的组清单（连续失败 ≥2 或 playbook 未覆盖） |
| 逐字节一致 | 重构前后同一输入的渲染输出字符串完全相等（测试断言） |

## 七、约束回顾（贯穿全部页面）

1. **零第三方依赖**：全部实现基于标准库（json/re/os/time/datetime/urllib）。
2. **管线内不调 LLM**：Critic 是纯 Python 重算，不是模型评审。
3. **17 文件全绿**：门禁为全部 `test_*.py`（当前 17 个文件、688 用例）。
4. **对外行为先逐字节一致**：卡片文案、API 形状、推送档位在重构中不变。
5. **不编造**：URL/数据/公式不臆造；null 不补零，缺数展示「—」。
6. **探针-Actions 取数模式照旧**：沙箱出网走 GitHub Actions dispatch。
