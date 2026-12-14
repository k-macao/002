# 07 `sources.py` 两卡渲染逐行：guards、helpers、逐组拼装、转义、回退

本页逐段讲解推送侧渲染 `_render_sina_ah(level)` 与
`_render_sina_mcp(level)`——它们是显示内容配置的**第一消费方**（页面
`app.js` 是同构的第二消费方，见第 08 页）。两函数位于 `sources.py`
第 6573 行起（PR #98 配置化后），输出是推送 HTML 的卡片片段。

## 〇、导入与依赖

```python
import sina_adapter as _sina_ad      # PR #98 新增：配置层唯一事实源
```

渲染函数是大函数体内的嵌套函数（与其余卡片一致的组装风格），闭包可见
`level`、`sina_mcp`（总报告 dict）、`_esc`（HTML 转义）、`muted`（弱化色）
等。**不 import engine**——渲染只吃报告 dict，数据与展示解耦。

## 一、`_render_sina_ah(level)` 逐段

### 1.1 Guards（任一不过 → 返回 `""` 整卡省略）

```python
if not isinstance(sina_mcp, dict) or not sina_mcp.get("ok"): return ""
ah = sina_mcp.get("ah_vp")
if not isinstance(ah, dict) or not ah.get("pairs"): return ""
```

- 报告级 `ok=False`（全失败/无 token）→ 省略；
- `ah_vp` 缺失（日K组失败）→ 省略；
- `pairs` 空 → 省略（理论上 engine 不产出空 pairs，双保险）。

### 1.2 周期档位（配置驱动，等价旧三层 if）

```python
grans = [(k, lab) for k, lab in _sina_ad.ADAPTER.periods
         if _sina_ad.ADAPTER.period_level[k] <= level]
grans.sort(key=lambda kv: -_sina_ad.ADAPTER.period_level[kv[0]])
```

| level | grans 结果 |
|---|---|
| 0 | `[("quarter","季")]` |
| 1 | `[("month","月"), ("quarter","季")]` |
| 2 | `[("week","周"), ("month","月"), ("quarter","季")]` |

排序按 `period_level` 降序 → 周在最前（重构前 `week, month, quarter`
书写顺序一致）。**负 level / 超 2 level**：过滤结果为空 → 无周期位 →
`bits=[]` → 行变成 `<b>名·A</b> `（尾随空格）——工程上 level 恒 0..2，
测试 `test_level_gates_periods` 覆盖三档。

### 1.3 显示配置读取（带回退）

```python
disp = (sina_mcp.get("display_config")
        if isinstance(sina_mcp.get("display_config"), dict) else {})
pct_dec = int((((disp.get("ah_vp") or {}).get("metrics") or {})
               .get("pct") or {}).get("decimals") or 2)
period_text = "/".join(lab for _, lab in _sina_ad.ADAPTER.periods)
sub_bits = [f'{ah.get("n_pairs") or len(ah["pairs"])} 对 · {period_text}']
```

- `disp` 非 dict（手造 dict 测试）→ `{}` → `pct_dec=2`（回退）；
- `period_text` 恒 `周/月/季`（来自 adapter 声明顺序，非 display_config）；
- `n_pairs` 缺失用 `len(pairs)` 兜底（不编造，用实际数据计数）。

副标题后续两位：`拉取 {pulled_at}`（条件）+ `来源 新浪财经MCP`。

### 1.4 `_bit(metric, glabel)`（周期位拼装）

```python
if not isinstance(metric, dict) or not isinstance(metric.get("pct"), (int, float)):
    return f"{glabel} —"                    # 缺数占位（不补零）
text = f'{glabel} {metric["pct"]:+.{pct_dec}f}%'
if isinstance(metric.get("vol_pct"), (int, float)):
    text += f'（量{metric["vol_pct"]:+.{pct_dec}f}%）'   # 「量」后无空格
return text
```

三态输出（断言基准）：

- metric 正常：`周 +1.20%（量-5.30%）`
- pct 有、vol_pct 缺：`季 +9.85%`（无括号段）
- metric 缺/None：`月 —`

### 1.5 行循环

```python
for pair in ah.get("pairs") or []:
    name = _esc(str(pair.get("name") or ""))     # 名称先转义
    if not name: continue                        # 空名跳过
    for side_key, side_label in _sina_ad.ADAPTER.sides:   # a→A, h→H
        data = pair.get(side_key)
        if not isinstance(data, dict): continue   # 单侧失败该侧省略
        bits = [_bit(data.get(g), glabel) for g, glabel in grans]
        lines.append(f'<div class="ev"><b>{name}·{side_label}</b> '
                     f'{" · ".join(bits)}</div>')
```

- 行模板：`<b>{name}·{side}</b> ` + 位间 ` · ` 连接；
- `·` 两侧**无空格**（`工商银行·A`）——与 `A股涨跌` 标签风格一致；
- 顺序恒 pairs 声明序 × sides 声明序（工行A、工行H、中行A、中行H、
  建行A、建行H）。

### 1.6 卡组装

```python
body = "".join(lines)
if not body: return ""                     # 全侧缺失 → 整卡省略
return (f'<div class="card"><div class="hdr">'
        f'<span class="tag">新浪财经 · A+H 量价</span>'
        f'<span class="sub">{" · ".join(sub_bits)}</span></div>'
        f'{body}</div>')
```

## 二、`_render_sina_mcp(level)` 逐段

### 2.1 Guards

```python
if not isinstance(sina_mcp, dict) or not sina_mcp.get("ok"): return ""
cn, us = sina_mcp.get("cn_breadth"), sina_mcp.get("us_breadth")
cn_hot = sina_mcp.get("cn_hot") or []
hk_hot = sina_mcp.get("hk_hot") or []
events, rating, us_flow = …, …, …
if not any((cn, us, cn_hot, hk_hot, events, rating, us_flow)): return ""
```

- `any()` 对空 list/dict 均为假——**七组全缺**（理论态：ok=True 但全空）
  → 整卡省略；
- 各组**部分存在** → 按现存组渲染（组级降级在卡片层的体现）。

### 2.2 副标题与配置 helpers

```python
sub_bits = [f'{sina_mcp.get("n") or 0} 项']
if sina_mcp.get("pulled_at"): sub_bits.append(f'拉取 {sina_mcp["pulled_at"]}')
sub_bits.append("来源 新浪财经MCP")

disp = (sina_mcp.get("display_config")
        if isinstance(sina_mcp.get("display_config"), dict) else {})
def _lbl(key, default):  return str((disp.get(key) or {}).get("label") or default)
def _tpl(key, name, default):
    return str(((disp.get(key) or {}).get("templates") or {}).get(name) or default)
def _dec(key, metric, default=2):
    return int(((disp.get(key) or {}).get("metrics") or {})
               .get(metric, {}).get("decimals") or default)
```

三个 helper 的回退参数**就是**注册表值（逐字节相同）——手造 dict 测试
与真实 API 输出一致的机制核心。注意 `_dec` 里 `.get(metric, {})` 先给
空 dict 再 `.get("decimals")`——metric 键缺失也不抛错。

### 2.3 `_money(value, signed=True)`（金额格式化）

```python
amount = abs(value); sign = ("+" if value >= 0 else "-") if signed else ""
if amount >= 1e8: return f"{sign}{amount / 1e8:.2f}亿"
if amount >= 1e4: return f"{sign}{amount / 1e4:.2f}万"
return f"{sign}{amount:.0f}"
```

三档自适应（亿/万/元），`.2f` 固定（不读 decimals——第 03 页已标注
amount/net 的 decimals 为声明性）。

### 2.4 A股涨跌行（模板 + 档位追加）

```python
if cn:
    text = _tpl("cn_breadth", "row",
                "上涨{up} · 平盘{flat} · 下跌{down}（共{total} · {date}）").format(
        up=cn["up"], flat=cn["flat"], down=cn["down"],
        total=cn["total"], date=cn.get("date") or "")
    if level >= 1:
        text += _tpl("cn_breadth", "extreme",
                     " · ≥10%区间{up_extreme}家 / ≤-10%区间{down_extreme}家").format(
            up_extreme=cn["up_extreme"], down_extreme=cn["down_extreme"])
    lines.append(f'<div class="ev"><b>{_lbl("cn_breadth", "A股涨跌")}</b> {text}</div>')
```

- `date` 缺失 → 空串（`共5656 · ）`——engine 恒产出 date，此处防御）；
- extreme 段**前导空格在模板内**（` · ≥10%…`），level<1 不追加即无残余
  空格——模板设计保证拼接干净；
- L0 输出：`<b>A股涨跌</b> 上涨2959 · 平盘186 · 下跌2511（共5656 · 2026-12-11）`
- L1/L2 追加：` · ≥10%区间42家 / ≤-10%区间15家`

### 2.5 美股涨跌行（同构）

`_tpl("us_breadth","row",…)` → `涨2803 · 平868 · 跌2939（Dec 11 07:09PM EST）`；
`level>=1` 追加 ` · ≥10% 203 / ≤-10% 251`（**无「家」**——与 A股模板的
既有差异，配置层两套模板分别声明）。

### 2.6 A股热搜行（level≥1）

```python
if level >= 1 and cn_hot:
    bits = " · ".join(
        f'{_esc(str(r.get("name") or ""))}'
        + (f' {r["pv"]}' if isinstance(r.get("pv"), int) else "")
        for r in cn_hot)
    lines.append(f'<div class="ev"><b>{_lbl("cn_hot", "A股热搜·热度")}</b> {bits}</div>')
```

- `pv` 非 int → 名称无尾缀（`九阳股份` 单独可辨）；
- 行内容不走模板（列表型行，模板层以 label+声明表达）。

### 2.7 港股热度行（level≥1）

```python
if level >= 1 and hk_hot:
    bits = []
    for r in hk_hot:
        pct = r.get("pct"); tail = ""
        if isinstance(pct, (int, float)):
            arrow = "↑" if pct > 0 else ("↓" if pct < 0 else "·")
            tail = f" {arrow} {pct:+.{_dec('hk_hot','percent')}f}%"
        bits.append(f'{_esc(str(r.get("name") or ""))}{tail}')
    lines.append(f'<div class="ev"><b>{_lbl("hk_hot", "港股热度")}</b> {" · ".join(bits)}</div>')
```

- 三态箭头（正↑/负↓/零·）+ 精度来自配置（回退 2）；
- `pct` 缺失 → 仅名称（与 pv 同规则）。

### 2.8 重大事项行（level≥2）

```python
if level >= 2 and events:
    bits = " · ".join(
        f'{_esc(str(i.get("name") or ""))}'
        + (f' {_esc(str(i["title"]))}' if i.get("title") else "")
        for i in events.get("items") or [])
    if bits:
        lines.append(f'<div class="ev"><b>{_lbl("events", "重大事项")}</b> '
                     f'{events.get("date") or ""}：{bits}</div>')
```

- 结构：`{label} {date}：{name title · …}`——`：` 为全角冒号紧贴 date；
- `bits` 空（items 全空名）→ **整行不渲染**（不输出空 `：`）；
- title 空串 → 仅 name（`if i.get("title")` 守卫）。

### 2.9 信披考评行（level≥2）

```python
if level >= 2 and rating:
    bits = " · ".join(
        f'{_esc(str(y.get("year") or ""))} '
        f'{_esc(str(y.get("level") or ""))}{_esc(str(y.get("descrip") or ""))}'
        for y in rating.get("years") or [])
    if bits:
        symbol = _esc(str(rating.get("symbol") or ""))
        lines.append(f'<div class="ev"><b>{_lbl("rating", "信披考评")}</b> {symbol} {bits}</div>')
```

- 行结构：`{label} {symbol} {year level+descrip · …}`；
- 年与等级间**一个空格**，level 与 descrip **无空格**（`2025 C合格`）；
- years 空 → 整行省略；symbol 空 → `{label}  {bits}`（双空格，理论态，
  engine 恒回填 symbol）。

### 2.10 美股资金行（level≥2）

```python
if level >= 2 and us_flow:
    symbol = _esc(str(us_flow.get("symbol") or ""))
    bits = [f'成交额{_money(us_flow["amount"], signed=False)}',
            f'净流入{_money(us_flow["net"])}']
    if isinstance(us_flow.get("transcnt"), int):
        bits.append(f'{us_flow["transcnt"] / 1e4:.1f}万笔')
    date = us_flow.get("date") or ""
    lines.append(f'<div class="ev"><b>{_lbl("us_flow", "美股资金")}</b> {symbol} '
                 f'{" · ".join(bits)}（{date}）</div>')
```

- 行结构：`{label} {symbol} 成交额46.96亿 · 净流入+9161.58万 · 42.4万笔（2026-12-11）`；
- 净流入符号：`_money` 默认 signed → 正 `+` 负 `-`（负值样本由
  `test_negative_net_signed` 锁定）；
- `amount`/`net` 的 KeyError 风险：engine 恒产出两键；若缺 → 异常上抛
  到 `build_html` 的组级 try（与既有卡片同策略）。

### 2.11 卡组装

与 AH 卡同构：`body=""` → `""`；否则 tag `新浪财经 · 市场透视` +
sub + body。

## 三、模板与实际拼装的分工（重要澄清）

配置层声明了 6 个模板（cn/us row+extreme、us_flow row、ah side_row/bit），
但**只有 4 个被渲染消费**（cn/us 的 row/extreme）；us_flow 与 ah 的行因
含条件段（量变括号、万笔省略、money 自适应）无法用纯 `{key}` 模板表达，
保持既有拼装——模板值仍逐字节记录行结构，供：

1. 上层分析/文档引用（显示内容结构化的完整性）；
2. 未来渲染升级的迁移目标（把拼装模板化时，模板值即回归基准）。

这与「内容不减」原则一致：结构信息全部进配置，**没有任何显示行为因
重构而改变**。

## 四、转义与输出安全

| 位置 | 规则 |
|---|---|
| pair.name / hot.name / item.name / item.title / year 字段 / symbol / date / time | `_esc()`（`&<>"` 四实体） |
| 模板插入的计数、pct、金额 | 数值格式化输出，无需转义 |
| label（来自配置） | **不转义**——配置是仓内可信数据（测试断言其值）；配置若被恶意改动，影响面是自身仓内部署 |
| 模板文本 | 同上，仓内可信 |

`_esc` 实现基于 `html` 模块/自定义替换（与全站一致）；app.js 的 `esc()`
做同四实体替换（`&<>"`）。

## 五、字节一致性的测试锚点（test_sources）

### 5.1 `SinaAhCardTest`（4 例）

| 用例 | 锁定内容 |
|---|---|
| `test_full_rows_both_sides` | 6 行全渲染；行文本 `工商银行·A 周 …（量…） · 月 … · 季 …`；tag/sub 逐字节 |
| `test_level_gates_periods` | L0 仅季、L1 月+季、L2 周月季；位文本格式 |
| `test_omitted_when_bad` | `ok=False` / `ah_vp` 缺 / `pairs` 空 → `""` |
| `test_position_before_heatmap_and_no_hq_card` | 组装顺序 + hq「重要指标」卡不存在 |

### 5.2 `SinaMcpCardTest`（6 例）

| 用例 | 锁定内容 |
|---|---|
| `test_full_groups` | L2 七行全渲染；A股/美股行含 extreme 段；标签逐字节 |
| `test_negative_net_signed` | 净流入负值 `-…` 符号正确 |
| `test_level0_only_breadth` | L0 仅两行、无 extreme、无热榜/事项/考评/资金 |
| `test_partial_groups_render` | 部分组缺失 → 按现存组渲染，缺行省略 |
| `test_omitted_when_bad` | `ok=False` → `""` |
| `test_position_after_ah_before_heatmap` | AH 后、热力图前 |

两卡共 10 个用例 + 档位动态 cap 机制（`max_length` 按档取值：L0=1、
L2=10**6、L1=len(L2)-1——历史教训：硬编码 cap 必败，动态构造），
共同把「逐字节一致」钉死在测试层。
