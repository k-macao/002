# 12 测试矩阵：688 门禁中新浪相关用例逐类、断言基准、闸门

## 一、门禁总览

```bash
PYTHONHASHSEED=0 INDIE_RADAR=0 python3 -m unittest discover -p "test_*.py"
# → Ran 688 tests … OK      （17 个 test 文件，PR #98 后基线）
python3 -m compileall -q *.py          # 语法
node --check app.js                    # 前端语法
python3 sina_verify.py                 # Critic：13 件双路径
python3 hallmark_deai.py report index.html --css styles.css --surface page
# → score 65 → 65（基线不变）
```

- **全绿是硬门禁**：任何 `test_*.py` 失败即停（用户口径：全部 test
  全绿）。
- 17 文件按 grep `def test` 计数：`test_sources` 257、
  `test_sina_mcp_feeds` 33、`test_server` 24、`test_push_gate` 15，
  其余 13 文件合计 359（big_v/deepseek/hallmark/hithink/humanizer/
  indicator/indie/jin10/meta_text/quant×2/sensitive/ah_pairs）。
- 单测零真实网络：全部经 `POST_JSON` 注入假实现回放。

## 二、`test_sina_mcp_feeds.py`（33 例，六类）

### 2.1 `ParseTest`（7 例）——解析器直测

| 用例 | 断言 |
|---|---|
| `test_cn_breadth` | var 包装 → up/flat/down/total/buckets/extreme/date/time 全对（2959/186/2511/5656） |
| `test_cn_breadth_missing_raises` | 无 `zdp_updown` → `_McpError` |
| `test_us_breadth` | 字符串三总数 → int；extreme 映射；time |
| `test_hot_pct_and_pv` | key_pct 两态：percent round2 / pv int + title |
| `test_events_latest_group` | 取最新日期组 ≤3、name 过滤 |
| `test_rating` | year_span→year、level/descrip、top3 |
| `test_us_flow_net_is_self_consistent` | net==Σin−Σout 且==末行 r0 口径 |

### 2.2 `KlinePeriodTest`（6 例）——量价公式

| 用例 | 断言 |
|---|---|
| `test_parse_kline_sorts_ascending` | 倒序载荷 → 升序；字段 float |
| `test_parse_kline_errors` | code≠0 / 空 data / 无可用根 → 抛错 |
| `test_bucket_keys` | ISO 周 `2026-W49` 形态、月 `2026-12`、季 `2026-Q4` |
| `test_period_metric_pct_and_avg_volume` | 合成两桶：pct 与日均量变精确值 |
| `test_period_metric_insufficient_returns_none` | 单桶 → None |
| `test_full_kline_three_periods` | 140 根贯通：三 gran 各出 period/prev_period/bars |

### 2.3 `OverviewTest`（8 例）——报告行为

| 用例 | 断言 |
|---|---|
| `test_ok_all_groups_and_session` | `ok=True, n=8, via=mcp`；会话头带 `Mcp-Session-Id`；`X-Auth-Token` 正确 |
| `test_no_token_fails_fast` | `error="no token"`、无组键 |
| `test_partial_group_degrade` | 单工具失败 → `errors` 该组、`n=7`、其余组在 |
| `test_kline_fail_degrades_ah_only` | 日K失败 → `errors.ah_vp`、七组在、`n=7` |
| `test_all_groups_fail` | `ok=False, n=0, error` 非空 |
| `test_cache` | `overview_report()` 二次 `assertIs` 同对象、请求数不增；`force=True` 绕过（请求增加） |
| `test_symbol_env_override` | `SINA_RATING_SYMBOL/SINA_USFLOW_SYMBOL` 生效且回填进报告 |
| `test_cli` | `--check` 退出码 0/1/0（有 token、无 token、help） |

### 2.4 `AdapterRegistryTest`（5 例）——配置层（PR #98 新增）

| 用例 | 断言 |
|---|---|
| `test_validate_and_orders` | `validate()` 通过；8 键序；mcp 卡内序；`multi_specs==[ah_vp]` |
| `test_display_config_byte_anchors` | **8 个 label 逐字节**、cn/us 四条模板逐字节、pct decimals=2、up unit=家、periods 档位映射、sides、三档周期过滤结果 |
| `test_plan_and_parsers_registry` | plan 键序、工具名、args（type=d、events 三参、symbol 默认）、解析器可调用、`PARSERS` 覆盖、`PARSERS["ah_vp"] is None` |
| `test_playbook_covers_all_groups` | 8 组全覆盖 confirmed、条目 ≥12、status/finding 合法 |
| `test_fetch_budget` | `fetch_budget ≥ 单次组数+6` |

### 2.5 `PerGroupCacheAndSupervisorTest`（4 例）——TTL 与 health（新增）

| 用例 | 断言 |
|---|---|
| `test_group_cache_reuses_within_ttl` | 首轮 13 次 tools/call；TTL 内第二轮 0 增；`force` 后 +13 |
| `test_ah_group_ttl_expiry_refetches_only_klines` | 回拨 ah 缓存过期 → 仅 +6（单次组复用） |
| `test_health_degraded_and_probe_needed` | 首败 degraded 但不升级；两败 `probe_needed` 含 ah_vp、`consecutive==2`；成功组计数 0；`display_config` 恒在 |
| `test_report_always_carries_display_config` | label/periods 键序正确 |

### 2.6 `CriticTest`（3 例）——对抗校验（新增）

| 用例 | 断言 |
|---|---|
| `test_fixtures_dual_path_clean` | `critic_fixtures() == []`（13 件双路径一致） |
| `test_report_invariants_pass` | 真实报告 `critic_report == []` |
| `test_critic_catches_mutations` | 三类故意改坏（up 求和 / health 幽灵键 / 删 display_config 组）必须各抓到 |

## 三、`test_sources.py` 渲染类（新浪相关 10 例 + 档位机制）

### 3.1 `SinaAhCardTest`（4 例）

| 用例 | 锁定的显示内容 |
|---|---|
| `test_full_rows_both_sides` | tag `新浪财经 · A+H 量价`；sub `2 对 · 周/月/季 · 拉取 … · 来源 新浪财经MCP`；6 行 `<b>工商银行·A</b> 周 +1.20%（量-5.30%） · 月 … · 季 …`；「量」后无空格 |
| `test_level_gates_periods` | L0 季 / L1 月+季 / L2 周月季；缺位 `—` |
| `test_omitted_when_bad` | `ok=False`/`ah_vp` 缺/`pairs` 空 → `""` |
| `test_position_before_heatmap_and_no_hq_card` | 金十后、热力图前；无 hq「重要指标」卡 |

### 3.2 `SinaMcpCardTest`（6 例）

| 用例 | 锁定的显示内容 |
|---|---|
| `test_full_groups` | tag `新浪财经 · 市场透视`；L2 七行全渲染；标签/极端段逐字节 |
| `test_negative_net_signed` | `净流入-…` 负号正确 |
| `test_level0_only_breadth` | L0 仅两市行、无 extreme/热榜/三组 |
| `test_partial_groups_render` | 组缺省略该行、余行渲染 |
| `test_omitted_when_bad` | `ok=False` → `""` |
| `test_position_after_ah_before_heatmap` | AH 卡后、热力图前 |

### 3.3 档位动态 cap（历史教训的机制化）

新浪相关用例构造 `max_length` 时**动态生成**：L0=`1`、L2=`10**6`、
L1=`len(L2 字符串)-1`——「档位 cap 硬编码必败」教训（L1 需严格小于
L2 且 L0 必须放行）的正确解法，写在测试 helper 里被全部档位用例复用。

## 四、`test_server.py`（24 例中的 `SinaEndpointTest`）

```
GET /api/sina → HTTP 200（沙箱离线也 200）
必备键：ok, n, pulled_at, errors, display_config, health
display_config.cn_breadth.label == "A股涨跌"
display_config.ah_vp.metrics.pct.decimals == 2
display_config.periods == [week, month, quarter] 键序
ok=True 分支：n>0、errors 为 dict、ah_vp.n_pairs ≥ 1
ok=False 分支：error 非空（如实）、响应无 "ashare" 键（不编造）
异常分支：绝不 500
```

server 其余用例（index/catalog/brief/quant/search/fetch…）保障 `/api/sina`
宿主环境不回归。

## 五、`test_push_gate.py`（15 例，分页相关 2 例显式）

| 用例 | 断言 |
|---|---|
| `test_paginate_single_page_passthrough` | 装得下 → `[doc]` 原样（逐字节）；无 `<div class="bg">` 标记 → 保守不切 |
| `test_paginate_splits_at_card_bounds` | 超 cap → 多页；每页 ≤cap、同页壳头尾、`第 i/N 页` 页眉在页内 |

其余 13 例覆盖敏感词闸门、退出码（0/1/3/4/5/6）、档位/容量口径
（会员 98,000 / 普通 19,500 / `PUSHPLUS_MAX_CHARS` 覆盖）——新浪卡内容
进入推送正文后即受这套机制保护：**内容不减、超限分页**（用户口径，
与本分析文档的交付口径同源）。

## 六、`test_hallmark_deai.py` 与文案闸门

- 检查面：`index.html` + `styles.css`（page 面）与推送 HTML（push 面）；
- **65 分线**：`report index.html --css styles.css --surface page` →
  `score_before=65, score_after=65`（PR #98 未动两文件，分数不变）；
- 相关闸门：标点预算（中点 `·` 计数）、F23 破折号密度（count=16 属
  Finish 级 blocked，不扣至线下）、gate69 事实复读、数字保留
  （`numbers_preserved: true`——1057 个数字零丢失）；
- 新增中文文案（如未来改标签）必须过该闸门——PR #97 教训：pill 中点
  串联曾使分数 64<65。

## 七、断言基准速查（改显示必看）

| 基准 | 值 | 锁定测试 |
|---|---|---|
| AH tag | `新浪财经 · A+H 量价` | SinaAhCardTest |
| MCP tag | `新浪财经 · 市场透视` | SinaMcpCardTest |
| AH sub | `{n} 对 · 周/月/季 · 拉取 {t} · 来源 新浪财经MCP` | SinaAhCardTest |
| MCP sub | `{n} 项 · 拉取 {t} · 来源 新浪财经MCP` | SinaMcpCardTest |
| 行首标签 | `A股涨跌` 等 8 个（见第 04 页表） | AdapterRegistryTest + 两卡测试 |
| 量变括号 | `（量-5.30%）`——「量」后无空格 | SinaAhCardTest |
| 缺位 | `周 —`（破折号，非 0%） | SinaAhCardTest |
| 金额 | `46.96亿` / `+9161.58万` | SinaMcpCardTest |
| 笔数 | `42.4万笔` | （构造 transcnt 用例） |
| 箭头 | `↑ +22.10%` / `↓ -0.63%` / `· 0.00%` | SinaMcpCardTest |
| 卡位置 | 金十 → AH → MCP → 热力图 | 两卡 position 用例 |
| API 键 | 10 顶层键 + display_config/health | SinaEndpointTest |
| 门禁总数 | 688 / 17 文件 | discover |

## 八、如何本地复跑（子集 → 全量）

```bash
# 新浪子集（快）
PYTHONHASHSEED=0 INDIE_RADAR=0 python3 -m unittest \
  test_sina_mcp_feeds test_sources.SinaAhCardTest \
  test_sources.SinaMcpCardTest test_server.SinaEndpointTest

# 全量门禁（约 130s）
PYTHONHASHSEED=0 INDIE_RADAR=0 python3 -m unittest discover -p "test_*.py"

# 对抗校验 + 文案闸门
python3 sina_verify.py
python3 hallmark_deai.py report index.html --css styles.css --surface page
```
