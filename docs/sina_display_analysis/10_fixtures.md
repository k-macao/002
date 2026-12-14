# 10 `fixtures/sina/` 13 件真实载荷逐件：schema、Builder/Critic 比对点

## 一、来源与目录约定

- **来源**：`probe/sina-mcp` 分支（2026-12-13 四轮探针产物），经
  `gh api …/contents/<file>?ref=probe/sina-mcp`（`Accept:
  application/vnd.github.raw`）原样拉入仓库。
- **路径**：`fixtures/sina/`（13 件载荷 + 无其他；共 216KB）。
- **文件头**：每件首行 `# tool=<工具名> args=<args JSON>` ——探针的
  溯源头（记录实测参数契约）。**载荷本体逐字节保留**；解析前由
  `sina_verify._load()` 剥掉连续 `#` 开头行（`while lines[0]` 循环）。
- **用途**：① `sina_verify.py` Builder/Critic 双路径输入；② 回归时
  人工对照真实结构；③ playbook evidence 引用对象。

## 二、总清单

| 文件 | 大小 | 工具 | Builder 解析器 | Critic 独立路径 |
|---|---|---|---|---|
| `sina_mcp_cn_updown.txt` | 672B | cnMarketUpdownDistribution | `_group_cn_breadth` | `_critic_cn_updown` |
| `sina_mcp_us_updown.txt` | 314B | usMarketStatisticsUpdown | `_group_us_breadth` | 直读 json 比对 |
| `sina_mcp_hk_hot.txt` | 2,901B | hkStockHotBoard | `_group_hot(key_pct=True)` | `_critic_hot` |
| `sina_mcp_global_hot.txt` | 6,471B | globalStockHotBoard | `_group_hot(key_pct=False)` | `_critic_hot` |
| `sina_mcp_major_events.txt` | 4,138B | globalStockMajorEvents | `_group_events` | 直读 json 比对 |
| `sina_mcp_disclosure.txt` | 497B | cnStockRatingHistory | `_group_rating` | 直读 json 比对 |
| `sina_mcp_us_moneyflow.txt` | 60,613B | usTradingFundFlow1Day | `_group_us_flow` | `_critic_us_flow` |
| `sina_mcp_kline_cn.txt` | 17,504B | globalStockKlineDaily (sh601398) | `_parse_kline`+`_period_metric` | `_critic_kline`+`_critic_period` |
| `sina_mcp_kline_hk.txt` | 17,457B | globalStockKlineDaily (01398) | 同上 | 同上 |
| `sina_mcp_kline_cn_601939.txt` | 17,881B | 同 (sh601939) | 同上 | 同上 |
| `sina_mcp_kline_hk_00939.txt` | 17,576B | 同 (00939) | 同上 | 同上 |
| `sina_mcp_kline_cn_601988.txt` | 17,502B | 同 (sh601988) | 同上 | 同上 |
| `sina_mcp_kline_hk_03988.txt` | 17,432B | 同 (03988) | 同上 | 同上 |

（另 probe 分支还有 `sina_mcp_tools.txt` 75 工具 schema 清单、`log.txt`
探针日志、`sina_mcp_out.txt` 汇总——非解析载荷，未入 fixtures；schema
清单位于会话记录与 `sina_mcp_feeds` docstring 摘要。）

## 三、逐件结构与比对点

### 3.1 `sina_mcp_cn_updown.txt` — A股分布

**结构**（var 包装文本，非纯 JSON——正是 `_group_cn_breadth` 用正则的
原因）：

```
结果：var hq_str_zdp_updown="4674043,2026-12-11,42,51,70,775,2021,186,1676,704,81,43,7,15:01:05";
```

字段位：`[0]` id、`[1]` date、`[2..12]` 11 桶、`[13]` time。

11 桶值与 `_CN_BUCKET_LABELS` 对位：

| 桶 | 值 | 桶 | 值 |
|---|---|---|---|
| ≥10% | 42 | 0~-2% | 704 |
| 7-10% | 51 | -2~-5% | 81 |
| 5-7% | 70 | -5~-7% | 43 |
| 2-5% | 775 | -7~-10% | 7 |
| 0-2% | 2021 | ≤-10% | 15 |
| 平 | 186 | | |

导出值：`up=42+51+70+775+2021=2959`、`flat=186`、
`down=704+81+43+7+15=2511`、`total=5656`、extreme 42/15。

**Critic 比对**：`date/time/up/flat/down/total/up_extreme/down_extreme`
逐键 + `buckets`（label+n 全列表）逐项。Critic 自己 split、自己
`int(float())`、自己分段求和——Builder 改桶序或求和范围即刻报警。

### 3.2 `sina_mcp_us_updown.txt` — 美股分布

**结构**（纯 JSON 双层）：

```json
{"code":0,"message":"","result":{"data":{
  "down_0_2":1396,"down_10":251,"down_2_5":855,"down_5_7":233,"down_7_10":204,
  "fall":"2939","ping":"868","rise":"2803","time":"Dec 11 07:09PM EST",
  "up_0_2":1495,"up_10":203,"up_2_5":796,"up_5_7":191,"up_7_10":118},
  "status":{"code":0}}}
```

- 三总数为**字符串**（`"2939"`）→ Builder `_num` 转 int；
- extreme 键名是 `up_10`/`down_10`（非 up_extreme）——映射在解析器；
- 桶字段（down_0_2 等）当前解析器**不读**（仅三总数+extreme+time 进
  卡片）——载荷保留供未来分析。

**Critic 比对**：`rise/ping/fall`（`int(float())`）、`up_extreme`/
`down_extreme`（缺省 0 规则一致）。

### 3.3 `sina_mcp_hk_hot.txt` — 港股热度

**结构**：`{"result":{"data":[ … ],"status":{"code":0,"msg":""}}}`，
元素关键字段：`name/symbol/percent/pv/news{title,url}/amount/change/market`。

样本行：

```json
{"name":"MINIMAX-W","percent":22.103,"pv":"447","symbol":"00100",
 "news":{"title":"净买入近51亿港元 加仓腾讯及MINIMAX流出智谱","url":"https://…"}}
{"name":"腾讯控股","percent":-0.6296,"pv":"271","symbol":"00700"}
```

- `percent` float（Builder round2 → 22.10/-0.63）；`pv` 字符串（本卡
  不展示）；`news` 可选。

**Critic 比对**：行数（`min(len, TOP_N=5)`）、逐行 name、逐行
`pct == round(float(percent),2)`。

### 3.4 `sina_mcp_global_hot.txt` — A股热搜

同 `result.data` 列表；元素：`market/name/pv/symbol/news{title,url}`。
样本：

```json
{"market":"cn","name":"九阳股份","news":{"title":"下周一停牌","url":"https://y"},
 "pv":"4346","symbol":"sz002242"}
{"name":"中际旭创","pv":"4150","symbol":"sz300308"}
```

Builder：`pv` → int（4346）、`title` 从 `news.title` 取（可选）。
**Critic 比对**：行数、name、`pv == int(float())`。
（`title` 属附加字段，比对聚焦主展示键。）

### 3.5 `sina_mcp_major_events.txt` — 重大事项

**结构**：`{"result":{"data":[{date, value:[…]}, …]}}`——按日期分组，
Builder 取 `data[0]`（最新日期）的 `value` 前 3 条。

样本首组（date `2026-12-12`）：

```json
{"content":"撤销退市","name":"*ST南置","symbol":"sz002305","title":"停复牌"}
{"name":"晶华微","title":"停复牌","symbol":"sh688130"}
```

**Critic 比对**：`date` 直等；`names` 列表（最新组前 3 条中 name 非空
者，与 Builder 过滤规则一致）。

### 3.6 `sina_mcp_disclosure.txt` — 信披考评

**结构**（**非** `result` 包装——`data` 在顶层，`_group_rating` 专门
处理此形态）：

```json
{"data":[{"graph_data":[],"level":"C","level_descrip":"合格","year_span":"2025"},
         {"level":"B","level_descrip":"良好","year_span":"2024"},
         {"level":"A","level_descrip":"优秀","year_span":"2023"}],
 "status":{"code":0,"msg":"success"}}
```

- 字段名 `year_span` → 展示键 `year`（映射在解析器）；
- `graph_data` 不读（保留）。

**Critic 比对**：`years` 序列的 year 列表与 level 列表。

### 3.7 `sina_mcp_us_moneyflow.txt` — 美股资金（最大件 60KB）

**结构**：`{"result":{"data":[ … 多行分笔序列 … ]}}`；Builder 取
**末行**（汇总行），字段：`date/amount/r0_in..r3_in/r0_out..r3_out/
symbol/time/transcnt`。

末行样本值：

```
amount = 4696212623.174   transcnt = 423817   date = 2026-12-11   symbol = AAPL
r0_in=342576482.6384  r0_out=258169442.3145
r1_in=187784000.972   r1_out=189035847.695
r2_in=1114293598.8705 r2_out=1096499292.4602
r3_in=749260146.2643  r3_out=758593811.9592
net = Σin − Σout = 91,615,834.6669   （与末行 r0 口径自洽，探针已证）
```

**Critic 比对**（`_critic_us_flow` 独立 json 解析 + 独立求和）：
`date` 直等、`amount` 容差 1e-6、`net` 容差 1e-6、`transcnt` 直等。
——「净流入公式」是本组显示内容的核心数字，双实现互证防公式漂移。

### 3.8 六件日K载荷

**公共结构**（剥头后）：

```json
{"code":0,"data":[{"amount":"3393274158","close":"8.930","day":"2026-12-11",
  "high":"9.030","low":"8.880","open":"8.950","volume":"379006140"}, …]}
```

| 文件 | symbol | 首根（最新） | 末根（最旧） | 根数 |
|---|---|---|---|---|
| kline_cn | sh601398 | 2026-12-11 | 2026-05-21 | 140 |
| kline_hk | 01398 | 2026-12-11 | 2026-05-21 | 140 |
| kline_cn_601939 | sh601939 | 2026-12-11 | 2026-05-21 | 140 |
| kline_hk_00939 | 00939 | 2026-12-11 | 2026-05-21 | 140 |
| kline_cn_601988 | sh601988 | 2026-12-11 | 2026-05-21 | 140 |
| kline_hk_03988 | 03988 | 2026-12-11 | 2026-05-21 | 140 |

（日期区间为 140 个交易日的自然跨度，含国庆后至 12-11 的完整两季度
窗口；逐文件精确末根以载荷为准。）

**Critic 比对**（每文件）：

1. 解析：逐根 `day` 相等、`close`/`volume` 差 ≤1e-9、根数相等；
2. 三周期：`pct/vol_pct/period/prev_period/bars/prev_bars` 六键全比
   （`vol_pct` None 态也比 None）；
3. 分桶独立实现（`date.isocalendar` 直算 vs Builder 的同名函数——
   **代码路径分离**：Critic 不 import Builder 的 `_bucket`）。

## 四、`sina_verify.py` 使用方式

```bash
python3 sina_verify.py                 # 默认：13 件 fixtures 双路径
python3 sina_verify.py --quiet         # 静默（门禁脚本用）
python3 sina_verify.py --no-fixtures   # 只跑报告不变式（需 --report）
python3 sina_verify.py --report r.json # 对 overview 报告跑 critic_report
```

退出码：`0` 全一致；`1` 有 finding（逐条 `[critic] …` 打 stderr）。

测试侧：`test_sina_mcp_feeds.CriticTest` 三例——
`test_fixtures_dual_path_clean`（`critic_fixtures() == []`）、
`test_report_invariants_pass`（真实报告 `critic_report == []`）、
`test_critic_catches_mutations`（故意改坏 up/health/display_config →
必须抓到）——既证「真数据过」，也证「坏数据抓得住」。

## 五、维护约定

- **只增不改**：fixtures 是探针历史存档；新一轮探针产生新载荷 → 新文件
  进目录 + Critic 表加一行（不覆盖旧件——旧件是当时契约的证据）。
- **溯源头保留**：`# tool= args=` 行是参数契约的 evidence（playbook 引用）。
- **体积**：当前 216KB；若未来载荷膨胀，优先保留展示链路相关件
  （13 件均有展示/公式消费点，暂无冗余件）。
