# 11 playbook 12 条逐条、supervisor health 状态机、探针联动闭环

本页覆盖「显示内容的**知识层**」：哪些取数/字段契约是已确认的、失败时
系统如何建议探针、探针如何读回知识。对应 alpha-lab Phase3 的 Playbook
（知识累积）与 Supervisor（观测-建议），全部为纯 Python 实现。

## 一、`docs/sina_playbook.jsonl` 格式

- **JSONL**：一行一个 JSON 对象，UTF-8，无空行要求（空行跳过）。
- **坏行容忍**：`json.loads` 失败的行跳过（不阻塞加载）——知识文件
  允许人工编辑中的半成品。
- **条目 schema**：

| 键 | 类型 | 含义 |
|---|---|---|
| `date` | str | 记录日期（`YYYY-MM-DD`） |
| `round` | str | 来源轮次（`hq-1`、`mcp-1`…`mcp-4`） |
| `kind` | str | 类别：`auth`/`transport`/`args`/`schema` |
| `status` | str | `confirmed`（实测确认）\| `inferred`（推断，未证伪） |
| `finding` | str | 契约正文 |
| `evidence` | str | 证据（探针轮次/文件） |
| `applies_to` | list[str] | 适用组键（`hq` 为已下线列的历史组） |
| `action` | str | 落地动作（固化在哪个函数/配置） |

- **加载函数**（`sina_adapter`）：
  - `load_playbook(path=None)` → `list[dict]`（坏行跳过、缺文件 `[]`）；
  - `playbook_covered_groups(path=None)` → 只取
    `status=="confirmed"` 条目的 `applies_to` 字符串 → `set`。

## 二、12 条逐条（当前全量，均 confirmed）

### 条 1 — hq 鉴权（round hq-1, kind auth）
- **finding**：`hq.sinajs.cn` 分节行情无 Referer 头直接 HTTP 403；带
  `Referer: https://finance.sina.com.cn` 返回 GBK 文本。
- **evidence**：probe/sina 首轮。
- **applies_to**：`["hq"]`（历史组，列名保留供检索）。
- **action**：hq 下线后仅存档；新栏目一律走新浪 MCP。

### 条 2 — hq 文本结构（hq-1, schema）
- **finding**：hq 文本 = 6 列表头行（`s_sh000001/s_sz399001/s_sz399006/
  s_sh000300/s_hkHSI/s_DJIA`）+ 8 个 11 字段分节（`sh_/sz_/hk_/gb_`）；
  空节为 `var name=""`。
- **evidence**：probe/sina 首轮。
- **applies_to**：`["hq"]`；**action**：档案见 `docs/sina_column.md`。

### 条 3 — MCP 传输链（mcp-1, transport）
- **finding**：`mcp.finance.sina.com.cn/mcp-http`（Streamable HTTP）：
  `initialize`(2024-11-05) → 回 `mcp-session-id` 响应头 →
  `notifications/initialized` → `tools/call`；鉴权 header
  `X-Auth-Token`（**非** Bearer）。
- **evidence**：github.com/sinafinance/mcpserver + probe 实测。
- **applies_to**：全部 8 组。
- **action**：引擎 `_open_session`/`_rpc` 固化。

### 条 4 — 重大事项参数（mcp-2, args）
- **finding**：`globalStockMajorEvents` 必填 `market/pageSize/symbols`，
  `symbols=空串` 合法。
- **evidence**：probe 二轮（四轮探针复测）。
- **applies_to**：`["events"]`；**action**：注册表 args 固化。

### 条 5 — 热搜 type（mcp-2, args）
- **finding**：`globalStockHotBoard` `type=d`（天级日榜）；`type=h` 为
  分时榜——展示取天级。
- **evidence**：probe 二轮。
- **applies_to**：`["cn_hot"]`；**action**：注册表 args 固化 `type=d`。

### 条 6 — symbol 参数名（mcp-3, args）
- **finding**：`cnStockRatingHistory` / `usTradingFundFlow1Day` 必填
  参数名是 `symbol` 不是 `code`；无值时报错。
- **evidence**：probe 三轮。
- **applies_to**：`["rating", "us_flow"]`；**action**：默认
  `sz000002`/`AAPL`，`SINA_RATING_SYMBOL`/`SINA_USFLOW_SYMBOL` 可覆盖。

### 条 7 — A股桶序（mcp-3, schema）
- **finding**：A股分布 `zdp_updown` 字段序 = `up10` 首位 + 围绕 flat
  对称推断（up 降序/down 升序）；`up+flat+down=total` 自洽（样本
  2959+186+2511=5656）。
- **evidence**：probe 三轮 + `fixtures/sina/sina_mcp_cn_updown.txt`。
- **applies_to**：`["cn_breadth"]`；**action**：分档求和 +
  `_CN_BUCKET_LABELS`。
- **status 注**：字段序本身是**推断**（schema 无序说明），但求和自洽
  与 extreme 首尾一致性使展示正确性可证——条目按 confirmed 记录的是
  「按此序展示且自洽」的可证部分。

### 条 8 — 美股资金口径（mcp-3, schema）
- **finding**：只报可自证合计口径：`amount` / `net=Σ(r*_in)−Σ(r*_out)`
  （= 末行 r0 自洽）/ `transcnt`；`r0..r3` 档位映射无文档——**不标注
  小单/大单分档**。
- **evidence**：probe 三轮 + `sina_mcp_us_moneyflow.txt`。
- **applies_to**：`["us_flow"]`；**action**：已入档
  `docs/sina_column.md`（美股资金不标注分档——用户口径，不猜）。

### 条 9 — 热榜结构（mcp-3, schema）
- **finding**：热榜类 `result.data` 列表取 top5：`name` 必填；港股项带
  `percent`（涨跌幅）、A股项带 `pv`（热度）。
- **evidence**：probe 二/三轮。
- **applies_to**：`["hk_hot", "cn_hot"]`；**action**：
  `_group_hot(key_pct)` 分派。

### 条 10 — 事项分组（mcp-3, schema）
- **finding**：重大事项 payload = 按日期分组列表，取最新日期组 top3
  （`name+title`）。
- **evidence**：probe 三轮。
- **applies_to**：`["events"]`；**action**：`_group_events` 固化。

### 条 11 — 考评字段（mcp-3, schema）
- **finding**：信披考评 `data` 按年倒序 top3：
  `year_span/level/level_descrip`。
- **evidence**：probe 三轮。
- **applies_to**：`["rating"]`；**action**：`_group_rating` 固化。

### 条 12 — 日K契约（mcp-4, schema）
- **finding**：`globalStockKlineDaily {market:cn|hk, symbol, num:"140",
  fq_type:"qfq"}` → `code=0` + `data` **倒序**满额 140 根
  （`day/open/high/low/close/volume/amount` 全字符串）；量价桶键 =
  ISO 周/月/季。
- **evidence**：6 条日K载荷 `fixtures/sina/sina_mcp_kline_*.txt`。
- **applies_to**：`["ah_vp"]`；**action**：`_parse_kline`/
  `_period_metric`；`sina_verify` 双路径比对。

### 覆盖核验

`playbook_covered_groups()` = `{hq, cn_breadth, us_breadth, hk_hot,
cn_hot, events, rating, us_flow, ah_vp}` ——**8 个在役组全部 confirmed
覆盖**（+1 历史组）。含义：supervisor 的 `probe_needed` 第二条件
（playbook 未覆盖）当前永不触发，实际生效条件是「连续失败 ≥2」。

## 三、supervisor health 状态机（完整版）

### 3.1 状态存储

```python
_HEALTH = {"consecutive": {}, "degraded": [], "probe_needed": []}
```

- `consecutive`：**跨轮持久**（进程级），成功清零、失败 +1；
- `degraded` / `probe_needed`：**每轮重算**（本轮视图）；
- `clear_cache()`：三者全清（测试隔离；生产不清）。

### 3.2 每轮转移（开会话成功后，对 8 组逐组）

```
本轮失败? ── 否 ─► consecutive[k] = 0
    │
   是
    ▼
consecutive[k] += 1; degraded += k
    │
    ▼
consecutive[k] ≥ 2  或  k ∉ playbook_covered_groups()
    │
   是 ──► probe_needed += k
```

### 3.3 工作示例（kline 连续故障）

| 轮 | kline 状态 | consecutive.ah_vp | degraded | probe_needed |
|---|---|---|---|---|
| 1 | 成功 | 0 | [] | [] |
| 2 | 失败 | 1 | [ah_vp] | []（未达 2；已覆盖） |
| 3 | 失败 | 2 | [ah_vp] | [ah_vp] ← **建议跑探针** |
| 4 | 成功 | 0 | [] | []（恢复即退出建议） |

测试锚点：`PerGroupCacheAndSupervisorTest.test_health_degraded_and_probe_needed`
（首败不升级、两败升级、成功组计数清零、`display_config` 恒在）。

### 3.4 早退路径

`_open_session` 失败（无 token/网络/协议错）→ 返回 `base`：
`health = {degraded: [], probe_needed: [], consecutive: {}}`（空视图）。
语义：会话级故障在 `error` 字段全局可见，**不逐组归因**（避免把
「没开会话」记成 8 组各自失败）。

### 3.5 组缓存与 health 的交互

组缓存复用（TTL 内）视为成功 → `consecutive` 清零。含义：300s/12h 窗口
内的「静默」不累计故障——只有**真实取数失败**才计数。`force=True`
绕过缓存时的失败照常计数。

## 四、探针联动（Phase3 闭环）

### 4.1 探针先读 playbook（PR #98 接入）

`sina_mcp_probe.main()` 开头：

```python
import sina_adapter
entries = sina_adapter.load_playbook()
covered = sina_adapter.playbook_covered_groups()
print(f"PROBE:playbook entries={len(entries)} "
      f"covered={','.join(sorted(covered)) or '-'}")
```

- 每次 dispatch 先打印知识现状——探针执行者（人/CI 日志）开工前看到
  「哪些契约已确认」，避免重复验证已知项；
- 读取失败不阻塞探针（`try/except` 降级打印）。

### 4.2 探针执行流（dispatch-only workflow）

```
gh workflow run sina-mcp-probe.yml（仅 dispatch，不响应 push——PR #97 收口）
  → runner: 设置 SINA_TOKEN
  → probe 读 playbook（打印 entries/covered）
  → initialize → tools/list（75 工具 schema 存档）
  → 逐工具 tools/call（红圈 7 + 日K，参数按 playbook 已确认契约）
  → 产物写 probe/sina-mcp 分支：
      sina_mcp_*.txt（载荷+溯源头）/ log.txt / out.txt / tools.txt
  → 人工审阅 → 新发现追加 docs/sina_playbook.jsonl（status 按证据定）
  → 新载荷拉入 fixtures/sina/ + Critic 表加行
```

### 4.3 知识闭环（谁写谁读）

```
playbook ──读──► probe（先读再打点，避免重复验证）
   ▲                    │
   │ 追加 confirmed      │ 产出载荷/新发现
   │                    ▼
   └──── 人工审阅 ◄── probe/sina-mcp 分支
   │
   ├──读──► supervisor（covered_groups → probe_needed 判定）
   └──读──► 本分析文档 / docs/sina_column.md（口径正文引用）
```

写入纪律：**只有探针/真实载荷支持的发现才进 playbook**；`status`
不轻易标 `confirmed`（`inferred` 保留推断态——如 A股桶序的「序」部分，
见条 7 注）。这与「不编造」口径同源：知识层同样不编造。

### 4.4 与 alpha-lab 的对应

| alpha-lab Phase3 | 本实现 |
|---|---|
| Playbook（策略/教训 JSONL 累积） | `docs/sina_playbook.jsonl` 12 条 |
| Worker 执行动作 | 探针 dispatch（tools/call 序列） |
| Strategist 复盘 | 人工审阅 probe 分支 → 追加 playbook |
| Dispatcher（纯 Python 路由） | `plan()` 注册表分发 + probe workflow_dispatch |
| 收敛条件（20 次无改进） | playbook 无新条目 = 该组知识收敛（confirmed 全覆盖） |
| Supervisor 建议 | `health.probe_needed` |

## 五、扩展指引（新增组/新发现时改哪里）

1. **新组**：`sina_adapter.SPECS` 加 `ToolSpec` → engine `PARSERS`
   加解析键 → 渲染层加行（读 label/模板）→ playbook 加 confirmed 条目
   → fixtures 加载荷 → Critic 加比对行 → 测试加断言。
2. **新发现（既有组）**：probe 复测 → playbook 追加条目（kind 按
   auth/transport/args/schema 归类）→ 若影响展示，改注册表配置（唯一
   改显示的地方）。
3. **契约失效**（上游改版）：probe 先读 playbook 发现实测与条目不符 →
   旧条目标 `superseded`（人工）→ 新条目 → 配置/解析器跟进 → 门禁全绿。
