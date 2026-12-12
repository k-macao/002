# A+H 溢价看板（新栏目 · 2026-12-12）

> 30 对 A+H 双重上市公司的现价与折溢价实时看板。
> 数据拼法来自同花顺数据覆盖审查（docs/hithink_coverage.md）：
> 同花顺**没有港股个股行情**（`meta/tickers-list` 资产枚举无 HK、`hk-share` 域只有
> 新股三件套），所以 A 侧走同花顺、H 侧走东方财富、汇率走东财候选序列。

## 一、口径

| 要素 | 来源 | 说明 |
|---|---|---|
| A 价 | 同花顺 `GET /api/a-share/prices/snapshot?thscodes=...`（10 个/块） | 无 key / 失败 → 腾讯证券批量 `qt.gtimg.cn/q=sh...,sz...` 兜底（单次请求），来源如实标注 |
| H 价 | 东方财富 `push2.eastmoney.com/api/qt/ulist.np/get`（secid 市场位 116） | 单次批量；`f13.f12` 重建 secid |
| 汇率 HKD→CNY | 东财 `stock/get` 候选序列 `120.HKDCNYC → 120.HKDCNY → 119.HKDCNY → 133.HKDCNH` | 数值须落在 0.5–2.0；全部失败 → `fx=None`，**溢价列写「—」，不折算、不编汇率** |
| 溢价率 | `(A − H×fx) / (H×fx) × 100%` | 昨日溢价用前收盘 + 昨日汇率可算时给 `premium_prev` / `premium_delta` |
| 缺数 | 单边取不到 → 该对不进溢价排名 | `stats.missing_a / missing_h / missing_both` 分侧计数，卡内「缺数」行如实标注 |

- 目录 `ah_pairs.PAIRS`：30 对主流标的（工农中建交招 + 保险/两桶油/航空/基建/运营商/
  券商/白酒旅游/比亚迪潍柴紫金万科上药华能等），A 代码 6 位 + `.SH/.SZ`、H 代码 5 位 +
  `.HK`，各 30 个唯一。
- 缓存：`analyze()` 进程内 900s（`AH_PAIRS_TTL` 可覆盖）；`clear_cache()` 供测试隔离。
- 永不抛异常：三路全失败 → `{ok: False}`，推送整卡省略、`/api/ah` 如实返回错误。

## 二、接入点

| 位置 | 行为 |
|---|---|
| 推送卡 | `push_brief.main()` 预先 `ah_pairs.analyze()`（`AH_PAIRS=0` 关闭）→ `build_html(ah=...)`，插在「AI 看盘」卡之后；行数随容量档 3/6/10 收敛；表头带 `A同花顺·H东方财富` 与汇率，缺数行进表格（页脚口径文字会被 meta_text 剥掉，行数据不会） |
| 页面 | `index.html #ahSection`（AI 看盘与情绪热力图之间）+ `app.js` 拉 `api/ah` 渲染 15 行表；静态托管保留骨架与口径说明 |
| 接口 | `GET /api/ah` → `ah_pairs.analyze()`（模块内 900s 缓存）；`?demo=1` 用内置示例包（`demo=True` 自我标注，离线预览模板） |

## 三、推送分页（同一 PR 的公共机制）

用户口径：**推送页 10 万字（会员 98,000），不够就分页**。

- `push_brief.paginate_content(content, cap)`：按**顶层块**（深度计数，不猜类名）在
  `<div class="bg">` 内切分，块间空隙并入前块、拼接 == 原文（测试断言逐字相等）；
  每页 = 页壳（`<style>` + bg 开闭）+ 「第 i/N 页」页眉 + 块集合，**每页 ≤ cap**。
- 单页装得下 → `[content]` 原样（既有单页行为逐字节不变）；结构识别不了 → 保守不切；
  单个顶层块超限 → 按字符硬切（病态兜底）。
- `main()` 改为：完整版按 `PUSH_BUILD_CAP=600,000` 全量渲染（不再向容量收敛要空间），
  敏感词对全文检一次（分页是其子集 + 固定页眉），然后逐页发送，标题带
  `（第 i/N 页）`；`PUSH_TIER=summary` 仍按 12,000 收敛成单页。
- 单页上限 = `pushplus_quota()` 的 `max_chars`（会员 98,000 / 普通 19,500 /
  `PUSHPLUS_MAX_CHARS` 覆盖）。免费口径同样分页，不再砍内容。

## 四、测试

| 文件 | 用例 |
|---|---|
| `test_ah_pairs.py`（新） | 8：溢价口径 30.43% 复算 / 汇率缺失不编数 / H 侧缺数分类 / 腾讯 A 侧兜底解析 / 全失败 ok=False / 缓存复用与 force / 30 对目录结构 / CLI 退出码 |
| `test_hithink_feeds.py` | +3：`stock_quotes` 无 key、30 码分 3 块×≤10、空码与业务错降级（verify 总数 8） |
| `test_sources.py` `AhCardTest` | 4：无报告省略、行数据/缺数行/日变、卡在看盘之后、汇率暂缺占位 |
| `test_push_gate.py` `PaginationTest` | 6：单页透传 / 卡边界切分不丢字符 / 超大块硬切 / 默认单发标题不变 / 超限逐页 ≤cap 且标题带页码 / AH 卡进推送 |
| `test_server.py` | 1：`GET /api/ah` 夹具透传 |

运行：`python3 -m unittest test_ah_pairs` 等；全量门禁 15 个 `test_*.py`。
