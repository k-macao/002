# 04 全部标签与行模板逐字节、回退字面量、档位 × 组显示矩阵

本页把两张卡的**每一个字符串**列全：卡片标签、副标题构成、行标签、行模板、
回退字面量、档位矩阵。所有值同时是 `test_sources.py` 的断言基准
（SinaAhCardTest 4 例、SinaMcpCardTest 6 例）。

## 一、卡片级标签（tag）与副标题（sub）

### 1.1 A+H 量价卡

| 元素 | 字符串（逐字节） | 来源 |
|---|---|---|
| tag | `新浪财经 · A+H 量价` | 渲染常量（卡片级文案，非组 label） |
| sub 第 1 位 | `{n} 对 · 周/月/季`（n=`ah.n_pairs`，缺省 `len(pairs)`） | `{n} 对 · ` + `period_text` |
| sub 第 2 位 | `拉取 {pulled_at}`（如 `拉取 10:10`） | 仅当 `sina_mcp.pulled_at` 非空 |
| sub 第 3 位 | `来源 新浪财经MCP` | 常量（`SOURCE` 同值） |
| 连接符 | ` · `（空格-中点-空格） | `" · ".join(sub_bits)` |

`period_text = "/".join(lab for _, lab in ADAPTER.periods)` = `周/月/季`
（声明顺序 week→month→quarter）。完整副标题样本：
`2 对 · 周/月/季 · 拉取 10:10 · 来源 新浪财经MCP`。

> hallmark 约束：index.html 中同卡的页内 pill 文案为
> `A+H 量价（周/月/季）与市场透视`（括号式，单 `·` 不超模板标点预算，
> PR #97 曾因中点串联导致标点 9→10、分数 64<65 而修正）。tag 内的 `·`
> 属卡片标题，不计入该闸门的正文标点统计口径（闸门查的是 index.html
> 正文，推送 HTML 走 `check_push` 另一面分数）。

### 1.2 市场透视卡

| 元素 | 字符串（逐字节） | 来源 |
|---|---|---|
| tag | `新浪财经 · 市场透视` | 渲染常量 |
| sub 第 1 位 | `{n} 项`（n=`sina_mcp.n`，缺省 0） | `f'{…n or 0} 项'` |
| sub 第 2 位 | `拉取 {pulled_at}` | 同上条件 |
| sub 第 3 位 | `来源 新浪财经MCP` | 常量 |

完整副标题样本：`8 项 · 拉取 10:10 · 来源 新浪财经MCP`。
注意两卡量词不同：AH 用「对」，MCP 用「项」（均为既有文案，逐字节保持）。

### 1.3 页内 summary / pill（app.js，页面骨架文案）

| 元素 | 字符串（逐字节） |
|---|---|
| AH summary | `A+H 量价 {n} 对（周 / 月 / 季，拉取 {pulled_at}，前复权日K聚合）：涨跌幅=周期末收盘环比；量变=日均成交量环比；缺数「—」不补零。`（`{n}` 包在 `<mark class="num">` 中） |
| MCP summary | `市场透视 {n} 组（新浪 MCP 七工具，拉取 {pulled_at}）：涨跌分布 / 热搜热度 / 重大事项 / 信披考评 / 美股资金；单组失败整组省略。` |
| pill | `A+H 量价 + 市场透视 {n} 组 · 拉取 {pulled_at}`（`textContent`，无 HTML） |

这些是页面骨架说明文案（index.html 静态区 + app.js 动态更新），不属于
display_config 管道——静态托管（GitHub Pages）下保持骨架原样。

## 二、行标签（label）全集（8 组）

| 组键 | label 逐字节 | 卡 | 卡内序 | 档位下限 |
|---|---|---|---|---|
| cn_breadth | `A股涨跌` | mcp | 10 | 0 |
| us_breadth | `美股涨跌` | mcp | 20 | 0 |
| cn_hot | `A股热搜·热度` | mcp | 30 | 1 |
| hk_hot | `港股热度` | mcp | 40 | 1 |
| events | `重大事项` | mcp | 50 | 2 |
| rating | `信披考评` | mcp | 60 | 2 |
| us_flow | `美股资金` | mcp | 70 | 2 |
| ah_vp | `A+H 量价` | ah | 10 | 0 |

标签的消费方式：`<b>{label}</b> ` ——标签后跟一个半角空格再接行内容
（sources 模板 `f'<div class="ev"><b>{label}</b> {text}</div>'`）。
`A股热搜·热度` 含中点（不加空格），`港股热度` 等四字标签无中点——
全部为既有文案。

## 三、行模板（templates）逐字节与消费矩阵

### 3.1 被渲染实际消费的模板

| 组 | 模板名 | 模板值 | 消费方 |
|---|---|---|---|
| cn_breadth | row | `上涨{up} · 平盘{flat} · 下跌{down}（共{total} · {date}）` | sources `_tpl("cn_breadth","row",…)`；app.js `fmt(tplOf(…))` |
| cn_breadth | extreme | ` · ≥10%区间{up_extreme}家 / ≤-10%区间{down_extreme}家`（**前导一个空格**，level≥1 追加） | 同上 |
| us_breadth | row | `涨{rise} · 平{ping} · 跌{fall}（{time}）` | 同上 |
| us_breadth | extreme | ` · ≥10% {up_extreme} / ≤-10% {down_extreme}`（前导空格；**无「家」字**，与 A股模板不同——既有差异逐字节保持） | 同上 |

`fmt`/`.format` 的占位替换规则一致：`{key}` → 变量值，未知占位保持原样
（app.js `fmt` 用 `Object.prototype.hasOwnProperty` 守卫，避免注入）。

### 3.2 声明性模板（结构文档，渲染走既有拼装）

| 组 | 模板名 | 模板值 | 说明 |
|---|---|---|---|
| us_flow | row | `成交额{amount} · 净流入{net} · {transcnt}（{date}）` | 实际渲染用 `_money()` 与 `万笔` 组合拼装（金额格式无法用纯模板表达）；模板声明行结构与分隔符 |
| ah_vp | side_row | `{name}·{side}` | 实际：`f'<b>{name}·{side_label}</b>'`（转义后 name） |
| ah_vp | bit | `{gran} {pct}` | 实际：`_bit()` 组合（含量变括号与「—」占位） |

**为什么留声明性模板**：显示内容结构化的完整性（行结构在配置层可见、
可被上层分析引用）；回退字面量机制保证即使未来渲染改读模板，输出仍
逐字节一致（模板值就是现行拼装的字符串化）。

### 3.3 回退字面量对照表（display_config 缺失时）

消费方在 `disp` 为空 dict 时使用的默认值——与配置值**逐字节相同**：

| 读取点 | 回退值 |
|---|---|
| sources `_lbl("cn_breadth", …)` | `A股涨跌` |
| sources `_lbl("us_breadth", …)` | `美股涨跌` |
| sources `_lbl("cn_hot", …)` | `A股热搜·热度` |
| sources `_lbl("hk_hot", …)` | `港股热度` |
| sources `_lbl("events", …)` | `重大事项` |
| sources `_lbl("rating", …)` | `信披考评` |
| sources `_lbl("us_flow", …)` | `美股资金` |
| sources `_tpl("cn_breadth","row",…)` | 见 3.1 行模板值 |
| sources `_tpl("cn_breadth","extreme",…)` | 见 3.1 |
| sources `_tpl("us_breadth","row",…)` / `extreme` | 见 3.1 |
| sources `_dec(...)` 默认 | `2` |
| sources AH `pct_dec` 缺省 | `2` |
| app.js `labelOf/tplOf/decOf` 各默认 | 同上一一对应 |
| app.js `d.periods` 缺省 | `[['week','周'],['month','月'],['quarter','季']]` |
| app.js `d.sides` 缺省 | `[['a','A'],['h','H']]` |

回退机制的两类使用者：① 静态托管页（`isGithubPages` 时不请求 API，
骨架渲染走回退）；② 单元测试手造 `sina_mcp` dict（不含 display_config）。
两类路径的输出与真实 API 路径逐字节一致——由 test_sources 双路断言锁定。

## 四、档位 × 显示矩阵

### 4.1 A+H 量价卡（周期深度收敛，对子与两侧恒全量）

| 位 | L0 | L1 | L2 |
|---|---|---|---|
| 行数（3 对 × 2 侧） | 6 行恒在 | 6 行恒在 | 6 行恒在 |
| 每行周期位 | 仅 `季` | `月`、`季` | `周`、`月`、`季` |
| 周期顺序 | 季 | 月→季 | 周→月→季 |
| 缺数位 | `季 —` | `月 —`/`季 —` | 任一位可 `—` |

实现：`grans = [p for p in periods if period_level[p] <= level]` 后按
level 降序——与重构前三层 if 硬编码逐字节等价（test_level_gates_periods）。

### 4.2 市场透视卡（组级收敛）

| 组 | L0 | L1 | L2 |
|---|---|---|---|
| cn_breadth 行 | ✅ 无 extreme 段 | ✅ 带 extreme 段 | ✅ 带 extreme 段 |
| us_breadth 行 | ✅ 无 extreme 段 | ✅ 带 extreme 段 | ✅ 带 extreme 段 |
| cn_hot 行 | ❌ 省略 | ✅ | ✅ |
| hk_hot 行 | ❌ 省略 | ✅ | ✅ |
| events 行 | ❌ 省略 | ❌ 省略 | ✅ |
| rating 行 | ❌ 省略 | ❌ 省略 | ✅ |
| us_flow 行 | ❌ 省略 | ❌ 省略 | ✅ |

- 省略 = 该组行不渲染（组数据仍在报告中，推送档位收敛在渲染层做）。
- extreme 段的开关是 `level >= 1`（同组数据，两段式）——配置层用
  `templates.row` + `templates.extreme` 两模板表达，渲染层按档拼接。
- 页面（app.js）无 level 参数：恒按 L2 全量渲染 + extreme 段恒在
  （等价把 level 视为 2）。

### 4.3 卡片位置（页面组装顺序，测试锁定）

```
…金十快讯卡 → 新浪财经·A+H 量价卡 → 新浪财经·市场透视卡 → AI 情绪热力图卡 …
```

- `test_position_before_heatmap_and_no_hq_card`：AH 卡在热力图前、
  「重要指标」hq 卡不存在。
- `test_position_after_ah_before_heatmap`：MCP 卡在 AH 后、热力图前。
- 推送侧同序（sources 组装顺序一致）。

## 五、行内 HTML 结构（两消费方）

### 5.1 sources.py（推送）

```html
<div class="card">
  <div class="hdr">
    <span class="tag">新浪财经 · 市场透视</span>
    <span class="sub">8 项 · 拉取 10:10 · 来源 新浪财经MCP</span>
  </div>
  <div class="ev"><b>A股涨跌</b> 上涨2959 · 平盘186 · 下跌2511（共5656 · 2026-12-11） · ≥10%区间42家 / ≤-10%区间15家</div>
  <div class="ev"><b>美股涨跌</b> 涨2803 · 平868 · 跌2939（Dec 11 07:09PM EST） · ≥10% 203 / ≤-10% 251</div>
  …
</div>
```

### 5.2 app.js（页面）

```html
<li class="radar-item"><b>A股涨跌</b> 上涨2959 · 平盘186 · 下跌2511（共5656 · 2026-12-11） · ≥10%区间42家 / ≤-10%区间15家</li>
```

差异仅容器（`div.ev` vs `li.radar-item`）与 extreme 是否按档开关；
行文本生成逻辑共享同一配置与同一回退值。

## 六、转义规则（显示内容的安全边界）

| 数据 | 规则 |
|---|---|
| 名称/标题/考评描述/日期/time/symbol | `_esc()`（HTML 实体转义 `&<>"`）；app.js `esc()` 同构 |
| 模板插入的数值（up/rise/pct…） | 数值类型，不转义 |
| 模板中的 `{date}`（A股） | 渲染前已 `_esc`（app.js `date:esc(cb.date||'')`） |
| 热榜行 pv | int 直插 |
| 事件 `title` 缺失 | 省略标题段（`name` 后无尾缀） |

「转义发生在值层、模板保持字面」是两套渲染共同的规则——模板里的中文
标点（`·`、`（）`、`：`）是结构的一部分，不参与转义。
