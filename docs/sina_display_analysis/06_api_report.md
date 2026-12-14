# 06 `/api/sina` 报告形状逐键、display_config 全貌、health 状态机、消费方

## 一、端点行为（`server.py`）

```
GET  /api/sina   新浪财经 MCP 总报告（A+H 量价 ah_vp + 市场透视七组）
```

处理逻辑（原文语义）：

1. `report = sina_mcp_feeds.overview_report()` —— 带 300s 报告缓存；
2. 捕获意外异常 → `{"ok": False, "error": str(error)}`（防御兜底，
   正常路径 engine 内部已永不抛）；
3. `send_json(200, report)` —— **HTTP 恒 200**，失败语义在 JSON 内
   （`ok=False` + `error`），前端按 `ok` 决定整卡省略。

docstring 注释块声明的要点（PR #98 更新后）：报告 300s + 按组 TTL 缓存；
直返含 `display_config`（前端标签/模板/精度）与 `health`（探针建议）；
无 token / 全组失败 → `ok=False` 如实返回，页面整段省略。

## 二、报告顶层键全表

| 键 | 类型 | 何时存在 | 含义 / 样本 |
|---|---|---|---|
| `ok` | bool | 恒在 | 至少一组成功 → true |
| `via` | str | 恒在（base） | 恒 `"mcp"`（历史键，降级链标识） |
| `n` | int | 恒在 | 成功组数（0..8）；样本 `8` |
| `pulled_at` | str | 恒在 | `"%H:%M"` 拉取时刻；样本 `"10:10"`；早退时 `""` |
| `errors` | dict | 恒在 | `{组键: 错误串}`；成功时空 `{}` |
| `error` | str | 恒在 | 全失败时 `"; ".join(errors)` 或 `"no groups"`；早退时具体错误；成功时 `""` |
| `cn_breadth` … `us_flow` | dict/list | 该组成功时 | 见第三节 |
| `ah_vp` | dict | 日K组成功时 | 见第三节 |
| `display_config` | dict | **恒在**（含早退 base） | 显示配置管道，见第四节 |
| `health` | dict | 恒在 | `{degraded, probe_needed, consecutive}`，见第五节 |

「缺失组不带键」是既有契约（test 断言 `assertNotIn`）；`display_config`
与 `health` 是 PR #98 新增的恒在键（`_base()` 装配，异常兜底也经 `_base()`）。

## 三、各组值形状（显示内容的数据形态）

### 3.1 `cn_breadth`（A股涨跌）

```json
{"date": "2026-12-11", "time": "15:01:05",
 "up": 2959, "flat": 186, "down": 2511, "total": 5656,
 "up_extreme": 42, "down_extreme": 15,
 "buckets": [{"label": "≥10%", "n": 42}, … 共 11 桶 …]}
```

- `buckets` 供上层分析与不变式校验；卡片只用标量字段。
- 不变式（`critic_report` 检查）：`up+flat+down == total`；
  `sum(buckets[:5]) == up`；首尾桶 == extreme；`len(buckets) == 11`。

### 3.2 `us_breadth`（美股涨跌）

```json
{"rise": 2803, "ping": 868, "fall": 2939,
 "up_extreme": 203, "down_extreme": 251,
 "time": "Dec 11 07:09PM EST"}
```

- 不变式：各计数 ≥ 0。

### 3.3 `hk_hot` / `cn_hot`（热榜列表，≤5 行）

```json
// hk_hot（key_pct=True）
[{"name": "MINIMAX-W", "symbol": "00100", "percent": 22.103}, …]
// cn_hot（key_pct=False）
[{"name": "九阳股份", "symbol": "sz002242", "pv": 4346,
  "title": "下周一停牌"}, …]
```

- `percent` 已 `round(…, 2)`；`pv` 为 int；`title` 来自 `news.title`
  可选（缺失无键）。
- 空行（name 空）在解析期剔除；全空 → 解析抛错 → 组失败省略。

### 3.4 `events`（重大事项）

```json
{"date": "2026-12-12",
 "items": [{"name": "*ST南置", "title": "停复牌", "symbol": "sz002305"},
           {"name": "晶华微", "title": "停复牌", "symbol": "sh688130"}]}
```

- 仅最新日期组 ≤3 条；`title` 可为空串（渲染时省略标题段）。

### 3.5 `rating`（信披考评，含回填 symbol）

```json
{"years": [{"year": "2025", "level": "C", "descrip": "合格"},
           {"year": "2024", "level": "B", "descrip": "良好"},
           {"year": "2023", "level": "A", "descrip": "优秀"}],
 "symbol": "sz000002"}
```

- `symbol` 是 `plan()` 阶段的 env/默认值，解析后回填——卡片行尾展示
  实际查询标的（env 覆盖测试 `test_symbol_env_override` 锁定）。

### 3.6 `us_flow`（美股资金，含回填 symbol）

```json
{"date": "2026-12-11", "amount": 4696212623.174,
 "net": 91615834.6669, "transcnt": 423817, "symbol": "AAPL"}
```

- `net = Σ(r*_in) − Σ(r*_out)`（浮点，样本与末行 r0 自洽）；
  不变式：`critic` 用独立重算比对（容差 1e-6）。

### 3.7 `ah_vp`（A+H 量价）

```json
{"pairs": [
   {"name": "工商银行", "a": {
       "symbol": "sh601398", "as_of": "2026-12-11",
       "week":    {"pct": -2.51, "vol_pct": -12.40,
                   "period": "2026-W49", "prev_period": "2026-W48",
                   "bars": 5, "prev_bars": 5},
       "month":   {"pct": -0.78, "vol_pct": -8.33, …},
       "quarter": {"pct": 9.85,  "vol_pct": 11.66, …}},
     "h": {"symbol": "01398", "as_of": "2026-12-11", …}},
   … 共 3 对 …],
 "n_pairs": 3,
 "periods": ["week", "month", "quarter"],
 "errors": []}
```

- `pct`/`vol_pct` 为 None（缺上一周期）→ 卡片该位「—」；
- `errors` 收集单侧失败（如 `中国银行.a: …`），该侧不进 `pairs` 条目
  （对子保留另一侧）；
- 不变式：`|pct|`、`|vol_pct|` ≤ 10000（数值域）、`bars ≥ 1`。

## 四、`display_config` JSON 全貌（管道内容）

结构见第 02 页第八节；此处给出**经 HTTP 实际返回的完整逻辑形状**
（键序 = 注册表声明序 + 追加两键）：

```json
{
 "cn_breadth": {"label": "A股涨跌", "card": "mcp", "level": 0, "card_order": 10,
   "templates": {"row": "上涨{up} · 平盘{flat} · 下跌{down}（共{total} · {date}）",
                 "extreme": " · ≥10%区间{up_extreme}家 / ≤-10%区间{down_extreme}家"},
   "metrics": {"up": {"display_name": "上涨", "unit": "家", "decimals": 0,
                      "direction": "maximize", "extract_key": "up"},
               "flat": {"display_name": "平盘", "unit": "家", "decimals": 0,
                        "direction": "none", "extract_key": "flat"},
               "down": {"display_name": "下跌", "unit": "家", "decimals": 0,
                        "direction": "minimize", "extract_key": "down"},
               "total": {"display_name": "总数", "unit": "家", "decimals": 0,
                         "direction": "none", "extract_key": "total"},
               "up_extreme": {"display_name": "≥10%区间", "unit": "家", "decimals": 0,
                              "direction": "none", "extract_key": "up_extreme"},
               "down_extreme": {"display_name": "≤-10%区间", "unit": "家", "decimals": 0,
                                "direction": "none", "extract_key": "down_extreme"}}},
 "us_breadth": {"label": "美股涨跌", "card": "mcp", "level": 0, "card_order": 20,
   "templates": {"row": "涨{rise} · 平{ping} · 跌{fall}（{time}）",
                 "extreme": " · ≥10% {up_extreme} / ≤-10% {down_extreme}"},
   "metrics": {"rise": {…, "display_name": "涨", "direction": "maximize"},
               "ping": {…}, "fall": {…, "direction": "minimize"},
               "up_extreme": {…}, "down_extreme": {…}}},
 "hk_hot": {"label": "港股热度", "card": "mcp", "level": 1, "card_order": 40,
   "templates": {},
   "metrics": {"percent": {"display_name": "涨跌幅", "unit": "%", "decimals": 2,
                           "direction": "signed", "extract_key": "percent"},
               "pv": {"display_name": "热度", "unit": "", "decimals": 0,
                      "direction": "none", "extract_key": "pv"}}},
 "cn_hot": {"label": "A股热搜·热度", "card": "mcp", "level": 1, "card_order": 30,
   "templates": {},
   "metrics": {"pv": {"display_name": "热度", "unit": "", "decimals": 0,
                      "direction": "none", "extract_key": "pv"}}},
 "events": {"label": "重大事项", "card": "mcp", "level": 2, "card_order": 50,
   "templates": {},
   "metrics": {"date": {"display_name": "日期", "unit": "", "decimals": 0,
                        "direction": "none", "extract_key": "date"}}},
 "rating": {"label": "信披考评", "card": "mcp", "level": 2, "card_order": 60,
   "templates": {},
   "metrics": {"level": {"display_name": "考评等级", "unit": "", "decimals": 0,
                         "direction": "none", "extract_key": "level"}}},
 "us_flow": {"label": "美股资金", "card": "mcp", "level": 2, "card_order": 70,
   "templates": {"row": "成交额{amount} · 净流入{net} · {transcnt}（{date}）"},
   "metrics": {"amount": {"display_name": "成交额", "unit": "", "decimals": 2,
                          "direction": "none", "extract_key": "amount"},
               "net": {"display_name": "净流入", "unit": "", "decimals": 2,
                       "direction": "signed", "extract_key": "net"},
               "transcnt": {"display_name": "成交笔数", "unit": "", "decimals": 1,
                            "direction": "none", "extract_key": "transcnt"}}},
 "ah_vp": {"label": "A+H 量价", "card": "ah", "level": 0, "card_order": 10,
   "templates": {"side_row": "{name}·{side}", "bit": "{gran} {pct}"},
   "metrics": {"pct": {"display_name": "涨跌幅", "unit": "%", "decimals": 2,
                       "direction": "signed", "extract_key": "pct"},
               "vol_pct": {"display_name": "量变", "unit": "%", "decimals": 2,
                           "direction": "signed", "extract_key": "vol_pct"}}},
 "periods": [{"key": "week", "label": "周", "level": 2},
             {"key": "month", "label": "月", "level": 1},
             {"key": "quarter", "label": "季", "level": 0}],
 "sides": [{"key": "a", "label": "A"}, {"key": "h", "label": "H"}]
}
```

（`…` 处为同构展开；完整值以 `python3 -c "import sina_adapter as sa;
import json; print(json.dumps(sa.ADAPTER.display_config(),
ensure_ascii=False, indent=1))"` 实跑为准——注册表是唯一事实源。）

**为什么恒在早退 base**：无 token 时前端也拿到配置——静态骨架渲染与
配置渲染的差异只在数据有无，标签/模板始终同源。

## 五、`health` 状态机（supervisor）

### 5.1 结构

```json
{"degraded": ["ah_vp"],
 "probe_needed": ["ah_vp"],
 "consecutive": {"cn_breadth": 0, "us_breadth": 0, …, "ah_vp": 2}}
```

### 5.2 更新规则（`overview()` 每次成功开会话后执行）

对 `single_keys + ["ah_vp"]` 逐组：

- 该键 ∈ `report["errors"]`（本轮失败）→
  `consecutive[key] = consecutive.get(key, 0) + 1`；
  `degraded.append(key)`；
  若 `consecutive[key] >= ADAPTER.probe_needed_after`（2）
  **或** `key ∉ playbook_covered_groups()` → `probe_needed.append(key)`；
- 该键成功 → `consecutive[key] = 0`（不进 degraded/probe_needed）。

### 5.3 关键语义

| 语义 | 说明 |
|---|---|
| `consecutive` 跨轮记忆 | 存模块级 `_HEALTH`，进程生命周期内累计；`clear_cache()` 清零（测试隔离） |
| `degraded` 每轮重算 | 只反映**本次** overview 的失败集，供当轮观测 |
| `probe_needed` 双条件 | 连续两败（趋势性故障）**或** playbook 无该组确认契约（知识缺口，首败即建议） |
| playbook 种子覆盖 | 现有 12 条 confirmed 覆盖全部 8 组 → 当前实际生效条件是「连续 ≥2」 |
| 早退（会话失败） | 返回 base 空 health（不计数）——会话级故障在 `error` 字段体现，不逐组归因 |
| 组缓存复用 | 复用视为成功 → `consecutive` 清零 |

`health` **不上卡片**：它是探针调度与运维观测数据（推送给值班者的信息
在 `errors` 已有）。显示内容不因此变化——结构改造新增的是观测面，不是
展示面。

## 六、消费方矩阵

| 消费方 | 入口 | 用到的键 | 行为 |
|---|---|---|---|
| 页面 `app.js` | `fetch('api/sina')`（`isGithubPages` 时跳过） | `ok, n, pulled_at, 各组, display_config` | `renderAh`+`renderMcp`；`ok=false` 整段不渲染 |
| 推送 `push_brief.py` | `sina_mcp_feeds.overview_report()` 进 `sources.build_html(sina_mcp=…, level=…)` | `ok, n, pulled_at, errors, 各组, display_config` | 按档位渲染两卡；`SINA=0` 跳过取数 |
| `sources.py` 渲染 | `_render_sina_ah/_render_sina_mcp(level)` | 同上 + `display_config` | 缺配置回退字面量 |
| CLI | `sina_mcp_feeds --check` | 全部 | 文本自检 |
| `sina_verify.py` | `critic_report(report)` | `errors, n, health, display_config, 各组` | 不变式（测试内调用） |
| server 错误兜底 | `{"ok": False, "error": …}` | — | 形状极简，前端按 `ok` 省略 |

### 缓存对消费方的一致性

报告缓存命中时**所有消费方拿到同一对象**（`assertIs` 锁定）——页面、
推送、CLI 在 300s 窗口内看到同一 `pulled_at` 与同一批数值，避免
「页面新、推送旧」的撕裂。

## 七、测试锚点（`test_server.SinaEndpointTest`）

```
GET /api/sina → 200
必备键：ok, n, pulled_at, errors, display_config, health
display_config.cn_breadth.label == "A股涨跌"
display_config.ah_vp.metrics.pct.decimals == 2
display_config.periods keys == [week, month, quarter]
ok=True → n>0、errors 为 dict、ah_vp.n_pairs≥1（有 token 环境）
ok=False → error 非空、响应无 "ashare" 键（不编造样例数据）
异常 → 绝不 500
```
