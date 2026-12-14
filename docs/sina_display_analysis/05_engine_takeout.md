# 05 engine 取数：plan/PARSERS、会话、预算、按组 TTL、force、错误矩阵

本页覆盖 `sina_mcp_feeds.py`（615 行 → PR #98 后 registry 化）的取数侧
全部行为——它是显示内容的**数据供给侧**：报告里每个组的值、每次拉取的
时机与失败语义，决定卡片上出现什么。

## 一、模块 docstring 摘要（契约原文）

- 端点：`https://mcp.finance.sina.com.cn/mcp-http`（Streamable HTTP）
- 鉴权：header `X-Auth-Token: <TOKEN>`（**不是** Authorization Bearer）
- 会话：initialize 回 `mcp-session-id` 响应头，后续请求必须携带；
  随后发 `notifications/initialized`，再 `tools/call`
- 响应：JSON 或 SSE（`data:` 行）双形态，按最后一条 data 解析
- 七个红圈工具（探针实测参数）+ A+H 量价日K契约（`num:"140"`、`fq_type:
  "qfq"`、倒序满额、对子宇宙复用 `ah_pairs.PAIRS` 前三对）
- 周期口径：涨跌幅=本周期末收盘/上一周期末收盘−1；量变=本周期日均量/
  上一周期日均量−1；上一周期缺失 → None（不补零）
- 失败口径：单工具失败 → 该组省略、其余照常；全部失败 → `ok=False`

## 二、模块常量

| 常量 | 值 | 用途 |
|---|---|---|
| `BASE` | `https://mcp.finance.sina.com.cn/mcp-http` | RPC 端点 |
| `TOKEN_ENV` | `SINA_TOKEN` | 鉴权环境变量（GitHub secret `sina_token`） |
| `RATING_SYMBOL_ENV` | `SINA_RATING_SYMBOL` | 信披考评标的覆盖（默认 `sz000002`） |
| `USFLOW_SYMBOL_ENV` | `SINA_USFLOW_SYMBOL` | 美股资金标的覆盖（默认 `AAPL`） |
| `SOURCE` | `新浪财经MCP` | 来源标签（卡副标题用） |
| `TIMEOUT` | `20.0` 秒 | 单请求超时 |
| `MAX_RETRY` | `2` | 网络层重试次数 |
| `CACHE_TTL` | `_adapter.ADAPTER.report_ttl` = `300.0` | 报告缓存（引用 adapter，配置单点） |
| `TOP_N` | `5` | 热榜展示条数 |
| `AH_TOP_N` | `3` | A+H 展示对数（PAIRS 前 3 对） |
| `KLINE_NUM` | `"140"` | 日K根数（约两季度） |
| `KLINE_TOOL` | `globalStockKlineDaily` | 日K工具名 |
| `UA` | Chrome/126 Safari UA | 请求 UA |
| `_CN_BUCKET_LABELS` | `("≥10%","7-10%","5-7%","2-5%","0-2%","平","0~-2%","-2~-5%","-5~-7%","-7~-10%","≤-10%")` | A股 11 桶标签（与字段序推断一致） |

## 三、网络与会话链路

### 3.1 可注入出口

`_http_post_json(url, headers, data, timeout)` → `(status, response_headers,
body_text)`；`POST_JSON = _http_post_json` 是**测试注入点**（全部单测经
`make_post()` 假实现回放载荷，零真实网络）。

### 3.2 `_rpc(payload, session, token, with_session=True)`

- headers：`Content-Type: application/json`、`Accept: application/json,
  text/event-stream`、`X-Auth-Token`、`User-Agent`；有 session 时加
  `Mcp-Session-Id`。
- 重试：网络异常 → 等 0.5s → 第 2 次；仍失败抛 `_McpError("network: …")`。
- 状态码非 200/202 → `_McpError("http {status}: {body[:160]}")`。
- SSE：`_sse_payload` 取最后一条 `data:` 行解析；纯 JSON 直解析；
  空体（notifications 回执）→ `(None, new_session)`。
- `obj["error"]` → `_McpError(message)`。

### 3.3 `_open_session()`

1. 无 token → `_McpError("no token")`（快速失败，CLI 退出码 1 的来源）。
2. `initialize`（`protocolVersion "2024-11-05"`、`clientInfo{name:
   "sina-column", version:"1.0"}`，`with_session=False`）→ 取
   `mcp-session-id` 响应头；缺失 → `_McpError("no session id from initialize")`。
3. `notifications/initialized`（空体回执）。
4. 返回 `(session, token)`。

### 3.4 `_tool_call(name, args, session, token)`

- `id = int(time.time()*1000) % 100000`（时间派生，避免重复 id）。
- `result.isError` → 取首个 text 块 → `_McpError("tool isError: …")`。
- 无 text 块 → `_McpError("empty content")`；返回工具文本正文。

### 3.5 载荷整形

- `_inner(text)`：JSON 直解析；失败包 `{"_raw": text}`（var 字符串类）。
- `_data_of(obj)`：兼容 `result.data` / `data` 两层；`status.code` 非
  0/None → 抛错（带 msg 前 120 字）；空 list/dict → `empty data` 抛错；
  `_raw` 原样返回。

## 四、解析器注册表 `PARSERS`（Builder 侧）

```python
PARSERS = {
  "cn_breadth": _group_cn_breadth,
  "us_breadth": _group_us_breadth,
  "hk_hot":     lambda t: _group_hot(t, key_pct=True),
  "cn_hot":     lambda t: _group_hot(t, key_pct=False),
  "events":     _group_events,
  "rating":     _group_rating,
  "us_flow":    _group_us_flow,
  "ah_vp":      None,   # 多调用组：_fetch_ah_vp 直接产出
}
```

各解析器行为（显示值的直接来源）：

| 解析器 | 输入特征 | 输出 | 关键规则 |
|---|---|---|---|
| `_group_cn_breadth` | `var hq_str_zdp_updown="id,date,11桶,time"` | `{date,time,up,flat,down,total,up_extreme,down_extreme,buckets[11]}` | 字段 <14 抛错；桶值非数抛错；`up=sum(桶0..4)`、`flat=桶5`、`down=sum(桶6..10)`；extreme=首尾桶 |
| `_group_us_breadth` | `result.data` dict | `{rise,ping,fall,up_extreme,down_extreme,time}` | 三值缺失抛错；extreme 缺省 0 |
| `_group_hot(key_pct)` | `result.data` list | `[{name,symbol,pct?|pv?,title?}] × ≤5` | 非 list 抛错；name 空跳过；`key_pct`→`percent` round2；否则 `pv` int + `news.title` 可选；空行抛错 |
| `_group_events` | `result.data` 按日期分组 | `{date, items[≤3]}` | 取首组（最新日期）；name 空跳过；空抛错 |
| `_group_rating` | `{data:[…],status}` | `{years:[{year,level,descrip}] × ≤3}` | `status.code` 非 0 抛错；字段 `year_span/level/level_descrip`；空抛错 |
| `_group_us_flow` | `result.data` list | `{date,amount,net,transcnt}` | 取末行（汇总行）；`net=Σr*_in−Σr*_out`（8 字段任一缺失抛错）；amount 缺失抛错；transcnt 非数 → None |

## 五、日K与量价（ah_vp 供给侧）

### 5.1 `_bucket(day, gran)` 桶键

- `week`：`datetime.date(y,m,d).isocalendar()` → `"{iso年}-W{周号:02d}"`，
  如 `2026-W49`；
- `month`：`"{年:04d}-{月:02d}"`，如 `2026-12`；
- `quarter`：`"{年}-Q{(月-1)//3+1}"`，如 `2026-Q4`。

### 5.2 `_parse_kline(text)`

- `code` 非 0/None 抛错；`data` 非非空 list 抛错。
- 逐条：`day` 空或 `close` 无效 → 跳过；`volume` 缺失 → `0.0`。
- 按 `day` **升序**排序返回 `[{day, close, volume}]`（载荷本身倒序，
  解析后统一升序——周期切分依赖升序）。

### 5.3 `_period_metric(bars, gran)`

```
切桶（升序连续）→ 桶数 < 2 → None
prev_close = 上一桶末根收盘；prev_close 为 0/None → None
pct     = (本桶末根收盘 / prev_close − 1) × 100   → round 2
cur_avg = 本桶 volume 均值；prev_avg = 上一桶均值
vol_pct = (cur_avg / prev_avg − 1) × 100（prev_avg 为 0 → None）→ round 2
返回 {pct, vol_pct, period, prev_period, bars(本桶根数), prev_bars}
```

### 5.4 `_fetch_ah_side` / `_fetch_ah_vp`

- 单侧：`_tool_call(KLINE_TOOL, {market, symbol, num:"140", fq_type:"qfq"})`
  → 解析 → `{symbol, as_of(=末根日期), week, month, quarter}`。
- 整组：`ah_pairs.PAIRS[:3]` × `(a→cn, h→hk)`；`h` 侧 symbol 取
  `pair["h"].split(".")[0]`（`01398.HK`→`01398`）；单侧失败记入
  `side_errors` 并省略该侧；对子两侧全失败 → 该对不进结果；全部对失败 →
  `_McpError("; ".join(side_errors) or "no ah pairs")`。
- 输出：`{pairs, n_pairs, periods:["week","month","quarter"], errors}`。

## 六、`plan()` 与 `overview(force)` 主循环

### 6.1 `plan()`

```python
[(spec.key, spec.tool, args, PARSERS[spec.parser])
 for spec in ADAPTER.single_specs()]      # fetch_order 升序
```

- `rating.args["symbol"]` ← `SINA_RATING_SYMBOL` 或 `sz000002`；
- `us_flow.args["symbol"]` ← `SINA_USFLOW_SYMBOL` 或 `AAPL`。
- 环境覆盖是**取数参数**（工具要求 symbol），显示层只消费解析后的
  `parsed["symbol"]`（行尾展示 `sz000002`/`AAPL` 等）。

### 6.2 `overview(force=False)` 步骤

1. `_base()` 组装基础键（含 `display_config` 与空 `health`）；
2. `_open_session()` 失败 → 直接返回 base（`error` 写入，**无组数据**）；
3. 预算 `budget = ADAPTER.fetch_budget`（13），`used` 计数；
4. **单次组循环**（plan 顺序）：
   - 组缓存命中（`now - at < ttl_by_key` 且非 force）→ 直接复用解析结果
     （不计预算、不发请求）；
   - 预算耗尽 → `errors[key] = "fetch budget exceeded"`；
   - 取数 → `PARSERS` 解析 → `rating/us_flow` 回填 `symbol` → 写组缓存
     与报告；
   - `_McpError` → `errors[key] = str(exc)`；其他异常 →
     `errors[key] = f"{type(exc).__name__}: {exc}"`（解析兜底不中断）；
5. **ah_vp 块**：同 TTL/force/预算逻辑；`_fetch_ah_vp` 成功写缓存；
6. **supervisor 计算**（见第 11 页）：`consecutive` 跨轮累计、
   `degraded` 本轮失败集、`probe_needed` 升级判定；写入
   `report["health"]`；
7. 汇总：`groups` = plan 键 ∩ 报告（+ ah_vp）；`ok = bool(groups)`、
   `n = len(groups)`、`pulled_at = "%H:%M"`、空 `error`；
   全失败 → `error = "; ".join(errors)` 或 `"no groups"`。

### 6.3 缓存三层

| 层 | 键 | TTL | 绕过方式 |
|---|---|---|---|
| 报告缓存 `_CACHE` | 单例 dict `{at,done,report}` | `CACHE_TTL`=300s | `overview_report(force=True)` |
| 组缓存 `_GROUP_CACHE` | `{组键: (at, parsed)}` | 单次组 300s / ah_vp 43200s | `overview(force=True)` |
| 单测清缓存 | `clear_cache()` | — | 同时清两层缓存 + `_HEALTH` 计数 |

`overview_report(force)`：报告缓存命中直接返回原对象（`test_cache` 断言
`assertIs` 同一对象且请求数不增）；未命中 → `overview(force=force)`；
`overview()` 意外抛异常 → `_base()` + `error` 兜底（形状不缺键）。

> TTL 设计意图：报告级 300s 是「整报告新鲜度」；组级把 ah_vp 拉到 12h
> ——日K当日收敛（as_of 不变时数据不变），避免每次报告重建都打 6 次日K；
> 单次组 300s 与报告级对齐，保证 force=False 的直呼 `overview()` 在
> 300s 内也复用（防打点）。`test_ah_group_ttl_expiry_refetches_only_klines`
> 验证：回拨 ah 缓存过期后仅 +6 次日K请求，单次组 0 请求。

## 七、CLI（`python3 sina_mcp_feeds.py --check [--json]`）

- `--json`：整报告 JSON indent=1；
- 文本模式逐组打印（与显示内容同源的自检视图）：
  `新浪MCP市场透视：OK/FAIL n=… pulled_at=…` + 各失败组 +
  `A股涨跌: 涨… 平… 跌… 共…（date）` + 热榜名称行 +
  `重大事项(date): name title · …` + `信披考评: year level descrip · …` +
  `name.SYMBOL: week ±x.xx%（量±x.xx%） · month … · quarter …` +
  `美股资金(SYMBOLdate): 成交额… 净流入±…`；
- 退出码：`0` ok / `1` 失败（含 no token）。

## 八、错误矩阵（输入 → 报告表现 → 卡片表现）

| 场景 | 报告 | A+H 卡 | 市场透视卡 |
|---|---|---|---|
| 无 `SINA_TOKEN` | `ok=False, error="no token"`，含 display_config/health | 省略 | 省略 |
| initialize 无 session 头 | `error="no session id…"` | 省略 | 省略 |
| 网络两次失败 | `error="network: …"` | 省略 | 省略 |
| 单组工具失败（如 rating） | `errors.rating=…`，`ok=True, n=7` | 正常 | 信披考评行省略，余行正常 |
| 全部单次组失败、ah 成功 | `n=1` | 正常 | 整卡省略（`any(...)` 为假） |
| 日K全部失败、七组成功 | `errors.ah_vp=…`，`n=7` | 整卡省略 | 正常 |
| 日K单侧失败 | `ah_vp.errors=[…side…]`，该侧省略 | 保留另一侧行 | — |
| 预算耗尽（防御性，正常不可达） | `errors[key]="fetch budget exceeded"` | 视 ah 是否成功 | 视各组 |
| 组解析抛非 `_McpError` | `errors[key]="ExcType: msg"` | 组省略 | 该行省略 |

`health` 在所有含 session 的路径下都会计算（失败进 `degraded`）；
仅 `_open_session` 失败的早退路径返回空 `health`（base 形状）。

## 九、与显示内容的边界

engine **不产生任何展示字符串**（除 CLI 自检文本）：它只产出结构化值
（int/str/float/None）。标签、模板、精度的全部决策在 adapter 配置层，
拼装在渲染层——这条边界是 PR #98 结构改造的核心：改显示 = 改注册表，
不动取数；改取数 = 动 PARSERS/会话，不动渲染。
