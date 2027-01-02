# 新浪财经独立栏目（A+H 量价 + 市场透视）

2026-12-13 新增，同日改版：原 hq.sinajs「重要指标」12 项卡（`sina_feeds.py`）**已替换为
「新浪财经 · A+H 量价」卡**（新浪 MCP 日K聚合，见下节）。页面 `#sinaSection`（`#sinaAhCard`
+ `#sinaMcpCard` 两卡）+ 推送两类卡（A+H 按 5 对分页，附字符汇总；市场透视独立）+ `GET /api/sina`（新浪 MCP 总报告）；开关 `SINA=1|0`
（默认开）。契约全部来自当日 **Actions 真实出网探针**（`sina_probe.py` + `sina_mcp_probe.py`
三轮，结果落 `probe/sina`、`probe/sina-mcp` 分支），未经实测的一律不写、不算。

## ~~重要指标（hq.sinajs，已下线 2026-12-13）~~

> **已替换**：`sina_feeds.py` 与「新浪财经 · 重要指标」卡整体下线（由下方 A+H 量价卡
> 替换）；hq 契约仅存档如下，`sina_probe.py` 仍可作诊断。

## 数据范围（原重要指标，存档）

| 分组 | 代码 | 数量 | 展示字段 |
|---|---|---|---|
| A 股指数 | `s_sh000001` `s_sz399001` `s_sz399300` `s_sz399006`（上证 / 深成 / 沪深300 / 创业板指） | 4 | 名称、当前价、涨跌额、涨跌幅、成交量、成交额 |
| 全球指数 | `int_hangseng` `int_dji` `int_nasdaq` `int_sp500` `int_nikkei`（恒指 / 道琼斯 / 纳斯达克 / 标普 / 日经） | 5 | 名称、数值、涨跌额、涨跌幅 |
| 汇率 / 美元指数 | `DINIW` `USDCNY` `USDHKD` | 3 | 名称、当前值、行情日期（**只报值，不算涨跌**） |

档位收敛（推送）：`level 0` = A 股四指数，`level 1` = +全球五指数，`level 2` = +汇率三项。
页面 `#sinaIndicators` 三组全量。

## 接口契约（2026-12-13 探针实测）

- **地址**：`GET https://hq.sinajs.cn/list=<逗号分隔代码>`，一次批量 12 项。
- **Referer 必需**：`Referer: https://finance.sina.com.cn`，缺失 → **403 Forbidden**（已实测）。
- **编码**：返回 **GBK**（`var hq_str_<code>="...";` 行）；模块按 Content-Type 与
  字节兑底双保险解码。
- **字段**（括号内为与日 K / 自洽性交叉验证结论）：
  - `s_` 简略：`名称,当前价,涨跌额,涨跌幅,成交量,成交额`
    （上证 3629.0979 − 昨收 3652.708 = −23.61 / −0.65%，与日 K 一致 ✓）
  - `int_`：`名称,数值,涨跌额,涨跌幅`（恒指 22227.41+197.02 自洽 ✓）
  - 汇率 11 字段：`时间(0) … 当前值(8) 名称(9) 日期(10)`
    ——**涨跌字段未验证 → 不算涨跌、不给 pct 字段**（不编造）。
- **`sina_token`（GitHub secret，32 位）**：探针实测**公开端点不校验**
  （`Authorization: Bearer` / `X-Token` / `?access_token=` 三种带法均放行同数据；
  `api.sina.cn` 猜测路径 200 空体、`hq_api` 猜测 404）。仍随请求携带
  `Authorization: Bearer $SINA_TOKEN` 头——**留作新浪接口收紧时的鉴权位，
  不编造其用途**。`daily-push.yml` 已注入 `SINA_TOKEN: ${{ secrets.sina_token }}`。
- **日 K**（探针顺带验证可用，本栏目暂不用）：
  `money.finance.sina.com.cn/quotes_service/api/json_v2.php/CN_MarketData.getKLineData?symbol=sh000001&scale=240&ma=no&datalen=5`
  ——JSON、最多 1023 条。

## 失败与降级

请求失败 / 空载荷 / 无可识别指标 → `{ok: False, error: ...}` 如实返回（先重试 1 次）；
栏目整段省略、推送不带卡，**绝不阻塞、绝不 500**。指标数值缺失显示 `—`（不补零）。
进程内 300s 缓存（成功与失败都缓存）。

## 配置与环境变量

- `SINA=0`：关闭新浪栏目取数与渲染（默认 `1`）。
- `SINA_TOKEN`：可选，新浪鉴权位（实测公开端点不校验）。
- `SINA_HQ_URL` 无；地址与代码目录写死在 `sina_feeds.py`（变更需过探针）。

## API

- `GET /api/sina` → `{ok, source, ashare, global, fx, n, pulled_at, error}`
  （`pulled_at` = 拉取时刻 `HH:MM`，真实取数时间；沙箱离线时 `ok:false` 带 error）。

## 测试与探针

- 测试：`test_sina_mcp_feeds.py`（七组解析 / **日K与周月季聚合** / 会话头 / 实测参数 /
  组级降级 / 缓存 / env 覆盖 / CLI）、`test_sources.py::SinaAhCardTest`（周期档位、缺失
  缺数、省略、位置）、`test_sina_ah_view.py` / `test_sina_ah_view.js`（字符图、字符表、分页与静态骨架）、`test_sources.py::SinaMcpCardTest`（市场透视七组）、
  `test_server.py::SinaEndpointTest`（端点形状）、`test_push_gate.py`（SINA 隔离 ×2 +
  流程用例关闭态不渲染 / 开启态带两张新浪卡）。
- 探针：`sina_probe.py` + `.github/workflows/sina-probe.yml`
  （`.github/workflows-dispatch` 手动触发，结果落 `probe/sina` 分支）。

## A+H 量价（替换原「重要指标」卡，2026-12-13）

「新浪财经 · A+H 量价」卡：**周 / 月 / 季** 三周期量价分析，对子宇宙 = `ah_pairs.PAIRS`
全 30 对（以 `ah_pairs.PAIRS` 为唯一目录），有行情的 A/H 两侧各一行，逐对输出一周量价 AI 解读；标的名只显示一次，H 行只显示侧标和有效代码。页面与推送都用深色表头、交替对子底色、A/H 分色边线、独立 AI 行；每侧有效周指标另配零轴字符图。页面另有可复制的纯字符表；推送附紧凑字符表（列头标 `%`，数值不重复单位）。新浪 MCP 为主源；已授权 AlphaPilot 可补缺。页面与推送不显示来源、截至；原始数据来源仍保留在接口数据中。

### 取数契约（三轮探针实测）

- 工具：`globalStockKlineDaily`
  `{market: cn|hk, symbol, num: "140", fq_type: "qfq"}` →
  `{"code":0,"data":[...]}`，字段 `day/open/high/low/close/volume/amount`
  （全字符串），**倒序**（新→旧），`num=140` 满额返回（约两季度，探针样本
  2026-05-21 → 12-11）。
- 代码：A 侧用 `PAIRS[].tx`（如 `sh601398`），H 侧用 `PAIRS[].h` 前缀（`01398.HK` → `01398`）。
- 调用量：30 对 × 2 侧 = **60 次日K / 冷取数**（与七红圈工具合计 **67 次**，默认 6 并发；报告 60s 缓存、完整日K 1h 缓存、部分失败 300s 后重试缺侧）。

### 周/月/季口径（本地聚合，公式公开，不编造）

- 桶键：ISO 周（`YYYY-Www`）/ 月（`YYYY-MM`）/ 季（`YYYY-Qn`），按 `day` 升序连续切分。
- **涨跌幅** = 本周期末收盘 / 上一周期末收盘 − 1（进行中周期含最新收盘）。
- **量变** = 本周期**日均**成交量 / 上一周期日均成交量 − 1（日均口径，进行中周期与完整周期公平比较）。
- 上一周期缺失（上市不足两周期）→ 该位 `None`；不显示空月/季占位，不补零。若该侧仍有其他周期数据但缺周，显示一次「周缺数」。
- 单侧日K失败 → 尝试已授权 AlphaPilot 兜底 → 再尝试东方财富公开日K兜底（2026-12-30 增，`push2his`，`fqt=1` 前复权、`lmt=140`，与 MCP 同为 qfq 口径；侧级 `source` 标「东方财富」，组级计 `public_sides`）→ 再尝试腾讯公开日K兜底（2026-12-31 增，`web.ifzq.gtimg.cn`，qfq 复权、lmt=140，侧级 `source` 标「腾讯财经」，组级同样计 `public_sides`；东财 `push2his` 在部分出口不可达时靠此档保住量价 30 对；`SINA_PUBLIC_FALLBACK=0` 关闭公开源两档）；仍缺失时该侧仅显示「暂无行情」，不显示空图或逐周期 `—`；另一侧照常。双侧全缺合并为一行「A/H 暂无行情」。部分成功保留目录全 30 对；全部失败（MCP/AlphaPilot/公开源皆无）→ `ah_vp` 组省略。推送卡片标题随数据来源走：含新浪 MCP 侧沿用「新浪财经 · A+H 量价」，全为公开源侧时如实标「A+H 量价（公开源日K）」；页面栏目标题与接口侧级 `source` 字段口径不变。

### 入门白话层（2027-01-02，参考 MIT 开源项目后适配）

参考项目与取舍见 `docs/ah_beginner_volume.md`。页面在量价卡顶部增加「30 秒看懂量价」：四象限、公式、真实行情例子、5 日量比，以及 `ai.beginner` 白话统计；每个周单元格直接显示白话标签，逐对 AI 行附 `A/H 量比`，不需要先理解技术指标。推送在首张量价卡只显示一次「小白先看」指南、实例、白话统计和字符图例，续表不重复。

- **成交额增长** = 本周期日均（成交量 × 收盘价）/ 上一周期日均成交额 − 1，字段 `turnover_pct`；只在本期与上期每天都有价、量且上期成交额大于 0 时计算。A/H 按各自币种，不跨市场相加。参考项目的 50% / 100% / 200% 增长分档只转成「增加五成以上 / 翻倍以上 / 增至三倍以上」的白话提示，不设买卖信号。
- **5 日量比** = 最新一日成交量 / 前 5 个交易日平均成交量，字段 `volume_ratio`（仅周指标展示）；需要连续 6 根有量日K，前 5 日均量为 0 或缺量时为 `None`。大于 1 表示更活跃，小于 1 表示更清淡。
- **白话标签**：放量上涨、缩量上涨、放量下跌、缩量下跌、横盘放量、横盘缩量、价量持平；价格或量能缺失时分别显示「周数据不足」「量能待确认」。所有解释均带边界：缩量下跌不等于即将反弹，放量上涨不等于下一周继续涨；成交量不等于资金净流入，不单独构成买卖依据。

### 档位收敛（推送）

`level 0` = **周 + 逐对 AI**；`level 1` = +**月**；`level 2` = +**季**（对子目录保留；无行情侧只显示一次状态）。页面全量三周期；小屏按标的分行显示，不隐藏有效月/季。对数固定 `AH_TOP_N = 30`；`SINA_AH_WORKERS` 可调并发（默认 6、上限 12），不改变对数。

字符图以 `│` 为零轴、`▰` 表示有数据：右侧为上涨/放量，左侧为下跌/缩量；每格 1%，满格 5%，非零不足一格仍显示一格，持平用 `┼`；缺失指标不画空图，字符表缺侧用一个 `—`。图形与数字使用同一份周指标，不编造历史走势；A/H 成交量不相加。推送每 5 对一张卡片，后续卡片只显示组号；概览、图例只显示一次。超出单页时按完整对子拆分，重复表头，不拦腰截断表格。

### 一周 AI 解读

`ah_analysis.py` 对每对输出 A/H 同涨、同跌、方向分歧、单侧缺数或双边缺数；量能按各自日均量环比判断放量/缩量，不跨市场相加。`DEEPSEEK_API_KEY` 可选：配置后一次批量请求 `deepseek-chat` 仅增强中文解读，输出不能含数字、目标价或买卖指令；失败/无 Key 保留本地规则解读并标记 `rules`。`SINA_AH_AI=0` 可关闭模型调用，规则仍在。

## 市场透视（新浪财经 MCP，七个红圈工具）

`SINA_TOKEN` 的真实用途——新浪财经 MCP（芝麻开门智研平台，官方
`github.com/sinafinance/mcpserver`）。数据源 `sina_mcp_feeds.py`，与指标卡并列的
第二张卡「新浪财经 · 市场透视」（页面 `#sinaMcpCard` / 推送同名卡 /
`GET /api/sina` 的 `mcp` 字段）。**2026-12-13 探针两轮实测**（75 个工具全量
`sina_mcp_tools.txt` 落 `probe/sina-mcp` 分支）。

### 接入契约

- 端点：`https://mcp.finance.sina.com.cn/mcp-http`（Streamable HTTP）。
- 鉴权：header **`X-Auth-Token: <TOKEN>`**（不是 Authorization Bearer）。
- 会话：`initialize` 回 `mcp-session-id` 响应头 → 后续请求必带 →
  `notifications/initialized` → `tools/call`（无会话态的两次独立 POST 不可行，
  探针实测会话必需）。
- 响应：JSON 或 SSE 双形态，按最后一条 `data:` 行解析。

### 七工具与参数（探针实测 schema，二轮修正后）

| 工具 | 参数 | 卡片组 | 说明 |
|---|---|---|---|
| `cnMarketUpdownDistribution` | `{}` | A股涨跌 | `zdp_updown` 字符串：id,日期,11桶,时间 |
| `usMarketStatisticsUpdown` | `{}` | 美股涨跌 | rise/ping/fall + 明名桶 |
| `globalStockHotBoard` | `{type:"d",num:"10"}` | A股热搜·热度 | **type 必填 d/h**（传 1 → 空数据） |
| `hkStockHotBoard` | `{}` | 港股热度 | name + percent + pv |
| `globalStockMajorEvents` | `{market:"0",symbols:"",pageSize:"10"}` | 重大事项 | schema required 三项；symbols 空 = 全市场，取最新日期组 top3 |
| `cnStockRatingHistory` | `{symbol,page,num}` | 信披考评 | **必填 `symbol` 非 code**（传 code → Go 校验错）；默认 `sz000002`，可用 `SINA_RATING_SYMBOL` 覆盖 |
| `usTradingFundFlow1Day` | `{symbol}` | 美股资金 | **必填 `symbol`**；默认 `AAPL`，可用 `SINA_USFLOW_SYMBOL` 覆盖 |

### 口径（不编造）

- **A股分布字段序**：schema 明示 `up10` 首位 + 围绕平盘对称推断
  （up 降序 10%→0-2%，flat，down 升序 0-2→≤-10%）；涨/平/跌总数自洽
  （探针样本 2959+186+2511=5656 家）。极端区间 = 首尾桶。
- **美股资金只报可自证合计**：成交额 `amount`、净流入 = Σ(r*__in)−Σ(r*__out)
  （= 末行 r0，样本自洽）、笔数 `transcnt`——**不标注小单/大单分档**
  （r0..r3 与档位映射无文档可证，不猜）。
- 热榜为**天级**（type=d）口径；考评/资金为**单标的数据**（默认值如上表）。

### 失败与降级

- 无 token（2026-12-30 修订）：会话直接快败、不发 MCP 请求；七个市场透视组如实跳过，但整报不再短路——`ah_vp` 继续走 AlphaPilot → 公开源兜底，失败原因记 `errors.session`（如 `no token`）。仅当 AlphaPilot 未配置且 `SINA_PUBLIC_FALLBACK=0` 时保持旧语义：整报 `ok:false error:no token` 立即返回。全部组都失败才 `ok:false`；推送侧（`push_brief.py`/`server.py`）对 `ok=False` 与「无 ah_vp 组」两种情况都打诊断日志（error/errors、token 是否配置、兜底开关），不再静默丢卡——此前微信推送缺量价卡正是死在「ok=False 无任何日志」这条路上。
- initialize/会话失败 → 整体 `ok:false`。
- **组级降级**：单工具失败 → 该组进 `errors` 省略，其余照常（`ok:true` 且
  `n` = 存活组数）；全部失败 → `ok:false`。推送与页面整卡省略规则同指标卡。
- 进程内 300s 缓存（成功与失败都缓存）。

## 按 MSML alpha-lab 结构的显示内容（2026-12-13 重构）

栏目代码按 `k-macao/MSML → projects/alpha-lab` 的结构方法改造——**数据与口径
不变，显示内容结构化**（对应 alpha-lab `MetricConfig` 管道到前端 dd3d493）：

- **`sina_adapter.py`（唯一事实源）**：`MetricConfig`（display_name/unit/
  decimals/direction/extract_key）+ `ToolSpec` 注册表（工具名/实测参数/
  parser 键/卡片/标签/取数顺序/卡内顺序/档位/行模板/组 TTL）+ 加载自校验
  （缺字段、重复键、非法 level 启动即抛）。周期（周/月/季档位 0/1/2）与
  A/H 侧标签同在 adapter。
- **engine（`sina_mcp_feeds.py`）**：`plan()`/`PARSERS` 由注册表驱动；
  **按组 TTL** 组缓存（单次组 300s、`ah_vp` 3600s，日K 按 as_of 收敛）+
  **fetch 预算**（单轮 ≤67 = 7 单次 + 60 日K）+ supervisor
  `health{degraded, probe_needed, consecutive}`（连续失败 ≥2 或 playbook
  未覆盖 → 建议探针）。`overview()` 增加 `force`、报告携带 `display_config`
  与 `health`；对外组形状与失败语义不变。
- **渲染**：`sources.py` 与 `app.js` 的标签/行模板/精度改读
  `/api/sina` 的 `display_config`（缺配置回退原字面量 → 输出逐字节一致）。
- **`sina_verify.py`（Builder/Critic/Tester，零 LLM）**：Critic 独立代码路径
  重算量价周期/分布/资金净流入，与 Builder 解析器逐件比对；`critic_report`
  报告不变式（n 自洽、分布求和、health=errors、配置覆盖、数值域）。
  CLI：`python3 sina_verify.py`（默认跑 `fixtures/sina/` 13 件真实载荷及 30 对合成样本）。
- **`fixtures/sina/`**：2026-12-13 探针（probe/sina-mcp）13 件工具载荷存档
  （`# tool=... args=...` 溯源头保留，解析前剥离）；`ah_30_synthetic.json` 为明确标注的 30 对合成样本，不是实时行情。
- **`docs/sina_playbook.jsonl`（Phase3 知识累积）**：12 条已确认契约
  （传输/参数/字段口径），覆盖全部 8 组；探针 `sina_mcp_probe.py` 启动先读
  playbook 再打点。

## 历史

- 2026-12-13：栏目上线（探针实测契约 → `sina_feeds.py` → 页面 / 推送 / API）。
- 2026-12-13：**A+H 量价上线，替换 hq「重要指标」卡**（`sina_feeds.py` 下线；
  日K三轮探针 → `ah_vp` 组 → 第一张卡 / `/api/sina` 总报告）。
- 2026-12-13：市场透视上线（MCP 探针两轮 → `sina_mcp_feeds.py` 七红圈工具 →
  第二张卡 / `/api/sina` 的 `mcp` 字段；`sina_token` 真实用途确认为 MCP 鉴权）。
- 2026-12-13：按 MSML alpha-lab 结构重构显示内容（`sina_adapter.py` 注册表 +
  `display_config` 管道 + `sina_verify.py` 双路径校验 + playbook；数据/文案不变）。
