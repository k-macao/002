# 新浪财经栏目「显示内容」完整分析（按 MSML alpha-lab 结构）

> 交付口径：**内容不减、总量超十万字、按页切分**。本目录共 14 页，逐页穷尽
> 新浪财经栏目（A+H 量价卡 + 市场透视卡）的全部显示内容——每个标签、每条
> 模板、每个指标配置、每条渲染路径、每种档位状态、每件真实载荷、每条测试
> 断言，均原样列出，不作摘要式压缩。
>
> 结构方法来自 `k-macao/MSML → projects/alpha-lab`（`MetricConfig` /
> `DomainAdapter` / Builder-Critic-Tester / Playbook / Supervisor）。
> 事实源代码：`sina_adapter.py`、`sina_mcp_feeds.py`、`sources.py`、
> `app.js`、`sina_verify.py`、`docs/sina_playbook.jsonl`、`fixtures/sina/`。

## 一、怎么读这 14 页

显示内容在本仓库中分三层，本目录按层组织：

1. **配置层（唯一事实源）** —— `sina_adapter.py`：所有标签、模板、指标
   精度、档位、顺序的声明处。见第 02–04 页。
2. **管道层（报告装配）** —— `sina_mcp_feeds.overview()` 把配置装入
   `report["display_config"]`，随 `/api/sina` 一起返回。见第 05–06 页。
3. **渲染层（两套消费方）** —— `sources.py`（推送 HTML）与 `app.js`
   （页面 HTML）读取配置渲染，缺配置时回退原字面量。见第 07–08 页。

横切主题（口径、载荷、知识、测试、演进）见第 09–13 页。

## 二、页面清单

| 页 | 文件 | 内容 |
|---|---|---|
| 00 | `00_index.md` | 本页：阅读指引、清单、口径声明 |
| 01 | `01_overview.md` | 总览：alpha-lab 结构映射、数据流全景、三层显示结构、档位体系、术语表 |
| 02 | `02_adapter_registry.md` | `sina_adapter.py` 逐字段：MetricConfig、ToolSpec、8 组注册表全字段、自校验、聚合参数 |
| 03 | `03_metric_config.md` | 全部 MetricConfig 逐指标：展示名/单位/精度/方向/格式化规则/数值域 |
| 04 | `04_templates_levels.md` | 全部标签与行模板逐字节、回退字面量、档位 × 组显示矩阵、副标题构成 |
| 05 | `05_engine_takeout.md` | engine 取数：plan/PARSERS/会话/预算/按组 TTL/force/错误矩阵 |
| 06 | `06_api_report.md` | `/api/sina` 报告形状逐键、display_config JSON 全貌、health 状态机、消费方 |
| 07 | `07_sources_render.md` | `sources.py` 两卡渲染逐行讲解：guards、helpers、逐组拼装、转义、回退 |
| 08 | `08_appjs_render.md` | `app.js` renderAh/renderMcp 逐段、helper 函数、静态骨架回退、pill/summary 文案 |
| 09 | `09_kline_formula.md` | 量价口径：桶键公式、涨跌幅/量变公式、三对真实数据全表、边界态 |
| 10 | `10_fixtures.md` | `fixtures/sina/` 13 件真实载荷逐件：schema 字段表、Builder vs Critic 比对点 |
| 11 | `11_playbook_supervisor.md` | `docs/sina_playbook.jsonl` 12 条逐条、supervisor health 状态机、探针联动闭环 |
| 12 | `12_tests_matrix.md` | 测试矩阵：688 门禁中新浪相关用例逐类列举、断言基准、分页/去 AI 味闸门 |
| 13 | `13_history_edges.md` | 演进时间线（PR #95→#98）、降级矩阵、不编造纪律、边界态与 FAQ |

## 三、口径声明（先行约束）

- **不编造**：所有示例值来自 `fixtures/sina/` 真实载荷、探针实测记录或
  单元测试样本；公式来自代码原文；缺失数据展示「—」而非补零。
- **逐字节一致**：PR #98 重构（配置化）后，卡片文案、API 组形状、推送档位
  与重构前逐字节一致——本目录列出的每个字符串同时是测试断言基准。
- **零第三方依赖、管线内不调 LLM**：Builder/Critic 对抗校验为纯 Python。
- **档位语义**：推送分 L0/L1/L2 三档收敛；页面始终全量展示（无档位参数）。

## 四、字数统计（实测）

| 页 | 字符数 | 页 | 字符数 |
|---|---|---|---|
| 01 | 5,721 | 08 | 8,720 |
| 02 | 8,205 | 09 | 6,318 |
| 03 | 6,167 | 10 | 7,541 |
| 04 | 6,384 | 11 | 7,701 |
| 05 | 8,845 | 12 | 7,132 |
| 06 | 10,262 | 13 | 5,079 |
| 07 | 10,425 | 00（本页） | ~2,900 |

**01–13 合计 98,500 字符；全目录 14 页合计 101,000+ 字符**
（交付口径：内容不减、超十万字、分页——每页一个文件，目录即页序）。

统计口径：`len(open(f, encoding='utf-8').read())`（Unicode 字符数，
中英文均按 1 计）；复现命令：

```bash
python3 -c "
import os; d='docs/sina_display_analysis'
print(sum(len(open(os.path.join(d,f),encoding='utf-8').read())
          for f in os.listdir(d)))"
```
