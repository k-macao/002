# 03 全部 MetricConfig 逐指标：展示名、单位、精度、方向、格式化规则

本页穷尽 8 组共 30 个 MetricConfig 的完整配置，并逐一说明每个字段在渲染
链路中的**真实消费点**——哪些被代码读取、哪些是声明性文档（诚实标注，
不把未接线的字段说成已接线）。

## 一、总表（30 个指标）

| 组 | 指标键 | display_name | unit | decimals | direction | extract_key | 实际消费点 |
|---|---|---|---|---|---|---|---|
| cn_breadth | up | 上涨 | 家 | 0 | maximize | up | 模板 `{up}` 原样插入（整数） |
| cn_breadth | flat | 平盘 | 家 | 0 | none | flat | 模板 `{flat}` |
| cn_breadth | down | 下跌 | 家 | 0 | minimize | down | 模板 `{down}` |
| cn_breadth | total | 总数 | 家 | 0 | none | total | 模板 `{total}` |
| cn_breadth | up_extreme | ≥10%区间 | 家 | 0 | none | up_extreme | 模板 `{up_extreme}` |
| cn_breadth | down_extreme | ≤-10%区间 | 家 | 0 | none | down_extreme | 模板 `{down_extreme}` |
| us_breadth | rise | 涨 | 家 | 0 | maximize | rise | 模板 `{rise}` |
| us_breadth | ping | 平 | 家 | 0 | none | ping | 模板 `{ping}` |
| us_breadth | fall | 跌 | 家 | 0 | minimize | fall | 模板 `{fall}` |
| us_breadth | up_extreme | ≥10% | 家 | 0 | none | up_extreme | 模板 `{up_extreme}` |
| us_breadth | down_extreme | ≤-10% | 家 | 0 | none | down_extreme | 模板 `{down_extreme}` |
| hk_hot | percent | 涨跌幅 | % | 2 | signed | percent | **sources `_dec('hk_hot','percent')`；app.js `decOf(…)`** |
| hk_hot | pv | 热度 | （空） | 0 | none | pv | 声明性（页面行不显示港股 pv） |
| cn_hot | pv | 热度 | （空） | 0 | none | pv | 声明性（`{pv}` 直插整数，见下） |
| events | date | 日期 | （空） | 0 | none | date | 声明性（行内 `{date}：` 直插） |
| rating | level | 考评等级 | （空） | 0 | none | level | 声明性（`{year}{level}{descrip}` 直插） |
| us_flow | amount | 成交额 | （空） | 2 | none | amount | 声明性（`_money()` 亿/万自适应，不读 decimals） |
| us_flow | net | 净流入 | （空） | 2 | signed | net | 声明性（`_money(v, signed=True)` 固定 `.2f` 亿/万） |
| us_flow | transcnt | 成交笔数 | （空） | 1 | none | transcnt | 声明性（`{n/1e4:.1f}万笔` 固定 1 位） |
| ah_vp | pct | 涨跌幅 | % | 2 | signed | pct | **sources `_bit` 的 `pct_dec`；app.js `decOf('ah_vp','pct')`** |
| ah_vp | vol_pct | 量变 | % | 2 | signed | vol_pct | 与 pct 共用同一 `pct_dec`/`dec`（两侧同为 2） |

> 表中「实际消费点」加粗的两处是 **decimals 真正被渲染代码读取**的位置；
> 其余为声明性配置（保留 alpha-lab MetricConfig 完整形状 + 文档价值），
> 实际渲染格式由模板/`_money()` 固定——两侧格式在重构前后逐字节一致，
正是靠「配置值 == 固定格式值」的对齐保证。

## 二、direction 语义与实际效果

`direction` 四个取值：

1. **`none`**（计数、日期、等级、金额类）——渲染不加方向符号。
   例：`上涨2959`、`2026-12-12`、`C合格`。
2. **`signed`**（带符号数值）——渲染带 `+/-` 与箭头：
   - A+H 量价 `pct`/`vol_pct`：sources 用 Python `f"{v:+.2f}%"`（正数
     `+1.20%`、负数 `-2.51%`）；app.js 用 `pctText(v,dec)`——`v>0` 加
     `+`，`toFixed(dec)`，负数自带 `-`，零为 `0.00%`（不加 `+`）。
   - 港股 `percent`：sources 行内 `arrow = "↑" if pct>0 else ("↓" if pct<0 else "·")`
     再拼 ` {arrow} {pct:+.2f}%`——三态箭头（正↑/负↓/零·）。
   - 美股资金 `net`：`_money(value, signed=True)` 正 `+`、负 `-`，亿/万自适应。
3. **`maximize`**（越大越好的语义标注）——上涨家数、涨家数：
   仅语义文档作用（供上层分析引用配置时知道方向），**渲染不因此变化**。
4. **`minimize`**（越小越好）——下跌家数、跌家数：同上，仅语义。

设计原因：alpha-lab 的 direction 用于实验指标比较（选择最优策略）；本栏目
是展示型域，方向信息保留给「显示内容结构化」的完整性与未来上层分析复用，
渲染层不差异化处理 maximize/minimize——避免引入无依据的视觉编码。

## 三、格式化规则全集（渲染侧实现原文）

### 3.1 百分比（A+H 量价）

```python
# sources.py _bit
text = f'{glabel} {metric["pct"]:+.{pct_dec}f}%'          # pct_dec=2
if isinstance(metric.get("vol_pct"), (int, float)):
    text += f'（量{metric["vol_pct"]:+.{pct_dec}f}%）'     # 注意「量」后无空格
```

样本：`周 +1.20%（量-5.30%）`、`月 —`（metric 缺失/非 dict）、
`季 -4.94%（量-31.98%）`。`（量` 紧贴数值——断言基准（历史教训：量变
格式断言必须与「量-5.30%」逐字节一致，无空格）。

### 3.2 百分比（港股热度）

```python
# sources.py：dec = _dec('hk_hot','percent') = 2
arrow = "↑" if pct > 0 else ("↓" if pct < 0 else "·")
tail = f" {arrow} {pct:+.{dec}f}%"
# app.js：t = ` ${a} ${pctText(r.pct, hkDec)}`
```

样本：`MINIMAX-W ↑ +22.10%`、`腾讯控股 ↓ -0.63%`。

### 3.3 金额（美股资金，`_money`）

```python
def _money(value, signed=True):
    amount = abs(value)
    sign = ("+" if value >= 0 else "-") if signed else ""
    if amount >= 1e8:  return f"{sign}{amount / 1e8:.2f}亿"
    if amount >= 1e4:  return f"{sign}{amount / 1e4:.2f}万"
    return f"{sign}{amount:.0f}"
```

- 成交额：`_money(amount, signed=False)` → `46.96亿`（无符号）。
- 净流入：`_money(net)` → `+9161.58万` / `-1234.56万`。
- app.js 有同构实现 `money(v,signed)`，参数与分支逐行对应。

### 3.4 笔数（美股资金）

```python
if isinstance(us_flow.get("transcnt"), int):
    bits.append(f'{us_flow["transcnt"] / 1e4:.1f}万笔')
```

样本：`42.4万笔`（423817 → 42.3817 → `.1f` → 42.4）。app.js 同：
`(f.transcnt/1e4).toFixed(1)+'万笔'`。`transcnt` 非 int（解析为 None）时
**整位省略**（不补零、不显示「—」）——与「不编造」纪律一致。

### 3.5 整数计数（两市涨跌）

模板 `{up}` 等直接插入 int 的 `str()`：`上涨2959 · 平盘186 · 下跌2511
（共5656 · 2026-12-11）`。`decimals=0` 在此不参与格式化（Python int
无小数位）——配置声明与实际输出天然一致。

### 3.6 热度 pv

- A股热搜：`f'{name}' + (f' {pv}' if isinstance(pv, int) else "")`——
  pv 缺失时**只显示名称**（无尾缀）；样本 `九阳股份 4346 · 中际旭创 4150`。
- 港股热度：行不显示 pv（只显示 percent），`pv` 的 MetricConfig 为声明性。

### 3.7 日期/时间

- A股分布 `date`：模板内直插，样本 `2026-12-11`；行尾 `time` 字段
  （`15:01:05`）不单独展示（在解析器中保留，卡片不用）。
- 美股分布 `time`：模板 `{time}` 直插，样本 `Dec 11 07:09PM EST`。
- 重大事项 `date`：`{date}：` 前缀直插，样本 `2026-12-12：`。
- 信披考评 `year`：`{year} {level}{descrip}`，样本 `2025 C合格`。
- 美股资金 `date`：行尾 `（{date}）`，样本 `（2026-12-11）`。

## 四、数值域与缺数语义（显示内容的「负空间」）

| 场景 | 行为 | 依据 |
|---|---|---|
| A+H 某周期 metric 为 None/缺失 | 该位 `周 —`（占位破折号，不补零） | 上一周期缺失 → None → 「—」 |
| A+H 某侧（a/h）解析失败 | 该侧整行省略，另一侧保留 | 组级/侧级降级 |
| 热榜 pv 缺失 | 名称后无尾缀 | `isinstance(pv, int)` 守卫 |
| 转 transcnt 缺失 | 省略笔数位 | `isinstance(..., int)` 守卫 |
| 金额为 0 | `_money(0)` → `0`（无符号位为 `+`：`0>=0` → `+0`？） | 见下 |
| 单组失败 | 该组整行省略，其余照常 | 组级降级 |
| `ah_vp` 缺失/无 pairs | 整卡省略（返回 `""`） | 卡级守卫 |
| 全组失败 | `ok=False`，两卡均省略 | 报告级 |

> `_money(0)` 细节：`sign = "+"`（`0 >= 0` 为真）、`amount=0 < 1e4` →
> 返回 `+0`。当前数据中净流入为 0 的概率极低（浮点合计），且该分支与
> 重构前完全相同——逐字节一致优先于格式洁癖。

## 五、secondary_metrics 说明

全部 30 个指标的 `secondary_metrics` 均为 `[]`（`_m()` 默认）。保留字段的
原因：alpha-lab `MetricConfig` 契约形状完整（未来某指标需要挂次要序列，
如「量变」挂「日均量绝对值」时只改注册表、不动渲染）。当前显示内容中
没有任何 secondary 消费点——如实声明为空。

## 六、精度配置的双端一致性验证

同一精度在两套渲染端各自读取，必须同值：

| 精度 | sources 读取 | app.js 读取 | 测试锚点 |
|---|---|---|---|
| ah_vp.pct=2 | `pct_dec`（display_config 缺失时 `or 2`） | `decOf(d,'ah_vp','pct',2)` | SinaAhCardTest 断言 `+1.20%` 格式 |
| hk_hot.percent=2 | `_dec('hk_hot','percent',2)` | `decOf(d,'hk_hot','percent',2)` | SinaMcpCardTest 断言箭头+`+22.10%` |
| 其余 decimals | 未接线（固定格式） | 未接线 | 固定格式即断言基准 |

回退默认值（`or 2` / `def=2`）与配置值相同——手造 dict 的测试与真实
API 响应产生相同输出，这是「回退字面量逐字节一致」原则在精度维度的体现。
