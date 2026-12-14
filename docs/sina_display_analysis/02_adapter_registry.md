# 02 `sina_adapter.py` 逐字段：MetricConfig、ToolSpec、8 组注册表、自校验

## 一、模块定位与文件头

`sina_adapter.py` 是栏目域适配器（对齐 alpha-lab `src/alpha_lab/adapter.py`
的契约：**全部域行为参数化，稳定内核不动**）。模块 docstring 明确四件事：

1. `MetricConfig`：alpha-lab 同名结构，为本栏目扩展 `unit` / `decimals`
   ——页面、推送、API 的显示内容（标签、档位、顺序、单位、精度、方向、模板）
   全部由这里声明，渲染层只读配置（对应 alpha-lab dd3d493）。
2. `ToolSpec`：每个 MCP 工具组的取数与展示声明。
3. `SinaAdapter`：域适配器聚合（域注册表、周期、预算、域知识、playbook 路径）。
4. 加载自校验：注册表缺 parser/label/卡片归属即抛错——坏配置启动即报错。

常量：`PLAYBOOK_PATH = <repo>/docs/sina_playbook.jsonl`（相对文件位置解析，
不依赖 cwd）。

## 二、`MetricConfig`（dataclass，非冻结——`__post_init__` 需回填）

| 字段 | 类型 | 默认 | 语义 |
|---|---|---|---|
| `primary_metric` | str | `""` | 主指标键（与 `extract_key` 同源） |
| `direction` | str | `"none"` | 展示方向：`none`（计数/文本）\| `signed`（带符号，渲染 ↑↓）\| `maximize`/`minimize`（语义方向，仅展示参考） |
| `extract_key` | str | `""` | 取数键；`__post_init__` 为空时回填 `primary_metric` |
| `display_name` | str | `""` | 展示名；为空时回填 `primary_metric.replace("_"," ").title()` |
| `unit` | str | `""` | 单位（`家`/`%`/`笔`/空） |
| `decimals` | int | `2` | 小数位（实际消费见第 03 页） |
| `secondary_metrics` | list[str] | `[]` | 次要指标键列表（本栏目均为空，保留 alpha-lab 契约形状） |

`public()` 输出（进入 `display_config` 的形状）：

```python
{"display_name": …, "unit": …, "decimals": …, "direction": …,
 "extract_key": …}
```

模块内工厂 `_m(primary, display, direction="none", unit="", decimals=2,
secondary=())` ——8 组注册表中所有 MetricConfig 均经它构造，保证字段顺序
与默认值一致。

## 三、`ToolSpec`（dataclass）与 `validate()`

| 字段 | 类型 | 语义 | 约束 |
|---|---|---|---|
| `key` | str | 报告组键（如 `cn_breadth`） | 必填、全表唯一 |
| `tool` | str | MCP 工具名（实测） | 必填 |
| `args` | dict | 实测固定参数 | 可变 dict（非冻结 dataclass） |
| `parser` | str | `sina_mcp_feeds.PARSERS` 键 | 必须存在于 PARSERS |
| `card` | str | `"ah"` \| `"mcp"` | 非法值抛 `ValueError` |
| `label` | str | 卡内行 `<b>` 标签 | 必填 |
| `fetch_order` | int | 取数顺序 | 全表唯一且声明升序 |
| `card_order` | int | 卡内行顺序 | 与 fetch_order 解耦 |
| `level` | int | 推送档位下限 | `0 ≤ level ≤ 2` |
| `multi` | bool | 多调用组 | 仅 `ah_vp=True` |
| `group_ttl` | float\|None | 组级缓存秒 | None → 引擎默认 300 |
| `templates` | dict | 行模板 `{name: tpl}` | `{key}` 占位 |
| `metrics` | dict | `{metric: MetricConfig}` | 值必须是 MetricConfig 实例 |

`ToolSpec.validate()` 逐项检查：key/tool/label 非空、parser 非空、card 合法、
level ∈ [0,2]、metrics 值类型。任一不满足抛 `ValueError`（含组键上下文）。

## 四、`SPECS` 注册表（8 组，全字段值）

以下为代码原文值（顺序即声明顺序）：

### 4.1 `cn_breadth` — A股涨跌分布
- tool=`cnMarketUpdownDistribution`，args=`{}`，parser=`cn_breadth`
- card=`mcp`，label=`A股涨跌`，fetch_order=10，card_order=10，level=0
- templates：
  - `row` = `上涨{up} · 平盘{flat} · 下跌{down}（共{total} · {date}）`
  - `extreme` = ` · ≥10%区间{up_extreme}家 / ≤-10%区间{down_extreme}家`
- metrics：`up`(上涨, maximize, 家, 0)、`flat`(平盘, none, 家, 0)、
  `down`(下跌, minimize, 家, 0)、`total`(总数, none, 家, 0)、
  `up_extreme`(≥10%区间, none, 家, 0)、`down_extreme`(≤-10%区间, none, 家, 0)

### 4.2 `us_breadth` — 美股涨跌分布
- tool=`usMarketStatisticsUpdown`，args=`{}`，parser=`us_breadth`
- card=`mcp`，label=`美股涨跌`，fetch_order=20，card_order=20，level=0
- templates：
  - `row` = `涨{rise} · 平{ping} · 跌{fall}（{time}）`
  - `extreme` = ` · ≥10% {up_extreme} / ≤-10% {down_extreme}`
- metrics：`rise`(涨, maximize, 家, 0)、`ping`(平, none, 家, 0)、
  `fall`(跌, minimize, 家, 0)、`up_extreme`(≥10%, none, 家, 0)、
  `down_extreme`(≤-10%, none, 家, 0)

### 4.3 `hk_hot` — 港股热度榜
- tool=`hkStockHotBoard`，args=`{}`，parser=`hk_hot`
- card=`mcp`，label=`港股热度`，fetch_order=30，card_order=40，level=1
- templates：无（行由渲染循环拼装）
- metrics：`percent`(涨跌幅, signed, %, 2)、`pv`(热度, none, "", 0)

### 4.4 `cn_hot` — 股票热搜榜（天级）
- tool=`globalStockHotBoard`，args=`{"type": "d", "num": "10"}`，parser=`cn_hot`
- card=`mcp`，label=`A股热搜·热度`，fetch_order=40，card_order=30，level=1
- templates：无
- metrics：`pv`(热度, none, "", 0)

### 4.5 `events` — 重大事项
- tool=`globalStockMajorEvents`，args=`{"market": "0", "symbols": "", "pageSize": "10"}`
- parser=`events`，card=`mcp`，label=`重大事项`，fetch_order=50，card_order=50，level=2
- templates：无
- metrics：`date`(日期, none, "", 0)

### 4.6 `rating` — 信披考评
- tool=`cnStockRatingHistory`，args=`{"symbol": "sz000002", "page": "1", "num": "5"}`
- parser=`rating`，card=`mcp`，label=`信披考评`，fetch_order=60，card_order=60，level=2
- templates：无
- metrics：`level`(考评等级, none, "", 0)

> 注意：`args["symbol"]` 只是默认值——`plan()` 运行时用环境变量
> `SINA_RATING_SYMBOL`（默认 `sz000002`）覆盖，见第 05 页。

### 4.7 `us_flow` — 美股个股今日资金
- tool=`usTradingFundFlow1Day`，args=`{"symbol": "AAPL"}`，parser=`us_flow`
- card=`mcp`，label=`美股资金`，fetch_order=70，card_order=70，level=2
- templates：`row` = `成交额{amount} · 净流入{net} · {transcnt}（{date}）`
- metrics：`amount`(成交额, none, "", 2)、`net`(净流入, signed, "", 2)、
  `transcnt`(成交笔数, none, "", 1)

> 模板 `row` 声明了行结构；实际渲染中金额走 `_money()`（亿/万自适应）、
> 笔数走 `万笔` 固定格式——模板值与渲染组合的一致性由回退字面量保证
> （详见第 07 页「模板与实际拼装的分工」）。

### 4.8 `ah_vp` — A+H 量价（多调用组）
- tool=`globalStockKlineDaily`，args=`{"num": "140", "fq_type": "qfq"}`
  （`market`/`symbol` 每次调用由对子宇宙注入，不进固定 args）
- parser=`ah_vp`，card=`ah`，label=`A+H 量价`，fetch_order=80，card_order=10
- level=0，**multi=True**，**group_ttl=43200.0**（12h：日K约按 as_of 收敛）
- templates：`side_row` = `{name}·{side}`、`bit` = `{gran} {pct}`
- metrics：`pct`(涨跌幅, signed, %, 2)、`vol_pct`(量变, signed, %, 2)

> AH 卡的档位收敛不走 `level` 字段（该卡对子与两侧始终全展示），而走
> 周期深度（`PERIOD_LEVEL`）；`level=0` 表示该组在推送 L0 即出现。

## 五、周期与侧标签常量

```python
PERIODS  = (("week","周"), ("month","月"), ("quarter","季"))   # 声明顺序
PERIOD_LEVEL = {"quarter": 0, "month": 1, "week": 2}           # 档位深度
SIDES    = (("a","A"), ("h","H"))                              # 侧标签
```

- 档位过滤规则：`period_level <= level`，再按 `period_level` **降序**——
  L0=`[季]`，L1=`[月,季]`，L2=`[周,月,季]`（与重构前硬编码逐字节一致）。
- 周期文本 `周/月/季` = `"/".join(label for _,label in PERIODS)`（声明顺序）。

## 六、`SinaAdapter` 聚合字段（含默认值）

| 字段 | 默认 | 说明 |
|---|---|---|
| `domain_name` | `"sina_mcp"` | 域名 |
| `domain_description` | `"新浪财经 MCP：A+H 量价（周/月/季）+ 市场透视七组"` | 域描述 |
| `specs` | `SPECS` | 注册表元组 |
| `periods` | `PERIODS` | 周期声明 |
| `period_level` | `field(default_factory=lambda: dict(PERIOD_LEVEL))` | 档位映射（dict 可变默认需 factory） |
| `sides` | `SIDES` | 侧标签 |
| `fetch_budget` | `13` | 单轮取数预算 = 7 单次 + 3 对 × 2 侧 |
| `report_ttl` | `300.0` | 报告级缓存秒（引擎 `CACHE_TTL` 引用它） |
| `probe_needed_after` | `2` | 连续失败 N 次 → 建议探针 |
| `playbook_path` | `PLAYBOOK_PATH` | 知识文件路径 |
| `domain_knowledge` | 长字符串 | 契约摘要（等价 alpha-lab domain_knowledge） |

`domain_knowledge` 原文：

> `mcp.finance.sina.com.cn/mcp-http；X-Auth-Token + mcp-session-id 会话；
> symbol 非 code；type=d|h；日K num=140 倒序；A股分布桶序 up10 首位+对称
> 推断；美股资金只报 Σin−Σout 合计口径`

## 七、方法清单

| 方法 | 返回/行为 |
|---|---|
| `validate()` | 键唯一、注册表非空、逐 spec `validate()`、fetch_order 严格升序唯一、fetch_budget ≥ 组数；违例抛 `ValueError` |
| `by_key`（property） | `{key: ToolSpec}` 字典 |
| `single_specs()` | 7 个单次组，按 fetch_order 升序 |
| `multi_specs()` | `[ah_vp]` |
| `card_specs(card)` | 按 card_order 升序的该卡组列表 |
| `display_config()` | 见下节 |
| `periods_public()` | `[{"key","label","level"}…]` |

## 八、`display_config()` 输出形状（管道给前端的完整结构）

```python
{
  # —— 8 个组键，每组：
  "cn_breadth": {
      "label": "A股涨跌",
      "card": "mcp",
      "level": 0,
      "card_order": 10,
      "templates": {"row": "上涨{up} · 平盘{flat} · 下跌{down}（共{total} · {date}）",
                    "extreme": " · ≥10%区间{up_extreme}家 / ≤-10%区间{down_extreme}家"},
      "metrics": {"up": {"display_name": "上涨", "unit": "家", "decimals": 0,
                         "direction": "maximize", "extract_key": "up"},
                  …}
  },
  …（其余 7 组同构）…,
  # —— 追加的两个非组键（AH 卡渲染用；不与组键冲突）：
  "periods": [{"key": "week", "label": "周", "level": 2},
              {"key": "month", "label": "月", "level": 1},
              {"key": "quarter", "label": "季", "level": 0}],
  "sides":   [{"key": "a", "label": "A"}, {"key": "h", "label": "H"}]
}
```

设计要点：`periods` 顺序 = 声明顺序（week, month, quarter），页面
`renderAh` 直接 `.map` 使用即与旧版 `[['week','周'],…]` 同序；`sides` 同理。

## 九、playbook 读取函数（模块级）

| 函数 | 行为 |
|---|---|
| `load_playbook(path=None)` | 逐行 `json.loads`；坏行跳过；文件缺失 → `[]` |
| `playbook_covered_groups(path=None)` | 只取 `status=="confirmed"` 条目的 `applies_to` 字符串键集合 |

## 十、加载自校验（模块底部）

```python
ADAPTER = SinaAdapter()          # 全局唯一实例
ADAPTER.validate()               # import 即校验
```

任何字段缺失/重复/非法在 **import 时刻**抛错——测试与服务启动第一秒即暴露，
不会拖到运行期渲染。这对应 alpha-lab Phase0「manifest 存在即 resume」的
前置校验思想：配置即契约，契约坏则流水线不启动。
