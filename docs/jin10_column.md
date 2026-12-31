# 金十快讯独立栏目（2026-12-13）

> 金十数据实时快讯流，作为**独立栏目**接入页面（`#jin10Section`）与推送（「金十快讯」卡）。
> token = GitHub Actions secret **`j10_token`**（金十 MCP 开放平台 Bearer Token，46 位），
> 只经 workflow `env` 注入 `J10_TOKEN`，不落仓库、不回显。

## 一、数据链（三级降级，永不阻塞）

| 级 | 端点 | 鉴权 | 说明 |
|---|---|---|---|
| 1 | `POST https://mcp.jin10.com/mcp`（JSON-RPC `tools/call list_flash`） | `Authorization: Bearer $J10_TOKEN` | 金十 MCP 开放平台；**入参仅 `cursor`（可选），每页固定 20 条**；SSE 返回（`data:` 行）；内层 `{status,message,data:{items,next_cursor,has_more}}` |
| 2 | `GET https://www.jin10.com/flash_newest.js` | 无 | 公开最新快讯 50 条，`var newest = [...]`；字段更全（`data.source` 一级来源、`important` 重要度） |
| 3 | 都失败 | — | `{ok: False, error: "mcp: …; newest: …"}` 如实返回，**页面整段省略、推送整卡省略** |

- **条目口径**：`{time, content, url, title?, source?, important?}`，时间倒序原样透传不改写；
  **空内容条目（VIP 锁定等）直接跳过，不编造标题**；`title` 仅在与 `content` 并存时携带。
- **渲染口径（2026-12-31 改版）**：
  - **页面**：默认**全量全文**（`/api/jin10` 默认 50 条，MCP 按 `next_cursor` 续拉、最多 3 页），
    按时间倒序逐条展示标题、完整正文、时间与来源，小字号时间轴排版；可切换「主题速览」。
    条目不截断、不挂原文链接；空内容（VIP 锁定）跳过不编造。
  - **推送**：仍**只渲染分主题概括**（`sources.jin10_theme_summaries`）：把条目标题转成文字内容
    （优先 title，否则正文前两句，清洗【】标签/讯头），不贴全文、不挂链接、不标星、不显示来源尾巴；
    重要性并入概括句（「里面有重要消息」）。数字只出现在标题句内，绝不推算补值。
- 缓存：`flash_report()` 进程内 **300s**（快讯有时效性），按 `limit` 分档（页面 50 / 推送 20），失败同样入缓存；`clear_cache()` 供测试。
- CLI：`python3 jin10_feeds.py --check [--json]`（0=成功，1=失败）。

## 二、接入点

| 位置 | 行为 |
|---|---|
| 页面 | `index.html #jin10Section`（信息验证层：挖掘机选股之后、独立雷达之前）+ `app.js` 拉 `api/jin10?limit=50`：默认全量全文时间轴（最多 50 条，小字号、不截断、不挂链接），可切换 `summaries` 主题速览（最多 6 个主题）；`meta_text.js` 对 `#jin10Section` 整段保护，全文不被说明类过滤；静态托管保留骨架与口径说明 |
| 接口 | `GET /api/jin10` → `jin10_feeds.flash_report(limit=50)`（默认全量档，`?limit=` 可收窄到 1–50；按 limit 分档 300s 缓存）+ 附带 `summaries` 分主题概括（`sources.jin10_theme_summaries`） |
| 推送卡 | `push_brief.main()` 预先 `flash_report()`（**`JIN10=0` 关闭**）→ `build_html(jin10=...)`，位于信息验证层（**框架/机会/选股之后、全网快讯之前**）；分主题概括渲染，主题数随容量档 **6/4/2** 收敛；表头 sub 带 `N 条 · K 个主题 · 截至 HH:MM`；概括段 `section#jin10Summary` 受 meta_text 保护不被切残 |
| workflow | `.github/workflows/daily-push.yml` 注入 `J10_TOKEN: ${{ secrets.j10_token }}` |

## 三、分页（与全站同一机制）

栏目内容进推送全文后，**超单页上限（会员 98,000 / 免费 19,500）由既有
`push_brief.paginate_content` 按顶层卡片边界自动切 N 页**（页眉「第 i/N 页」、
标题带页码后缀）；单页装得下时行为逐字节不变。
页面侧全量全文最多 50 条（同屏滚动阅读，不做分页）；推送侧仍为分主题概括。
详见 `docs/ah_pairs.md` 第三节（分页机制）。

## 四、探针与契约实测

- `jin10_probe.py` + `.github/workflows/jin10-probe.yml`（workflow_dispatch 手动触发）：
  依次探测 MCP initialize / tools/list / list_flash、flash-api（x-app-id）、flash_newest.js，
  结果落 `probe/jin10` 分支（`jin10_probe_out.txt` 等）。
- **2026-12-13 实测结论**：`j10_token` = MCP Bearer（initialize/tools/list/list_flash 全 200）；
  `list_flash` 入参仅 `cursor`（`additionalProperties:false`，传 limit 会报参数错）、每页 20 条、
  item 必填 `content/time/url`；`flash-api` 公开 x-app-id 可用（带 important/source），
  `flash_newest.js` 无鉴权可用（50 条）。正式接入采用 MCP 主链 + flash_newest 兜底。

## 五、测试

| 文件 | 用例 |
|---|---|
| `test_jin10_feeds.py`（新，第 16 个门禁文件） | 13：兜底解析（detail 映射/source/important/VIP 用 title）、坏载荷、双失败错误链、MCP 成功（两跳 + Bearer）、RPC 错降级、HTTP/工具错、业务 status 降级、缓存复用/force/失败缓存、limit 夹取、全量档 cursor 续拉、按 limit 分档缓存、CLI 退出码 |
| `test_sources.py` `Jin10SummaryTest` + `Jin10CardTest` | 标题转文字分主题概括（组内计数/情绪/最新时间、标题前两句进概括、第三句长尾不贴、开头套话清洗、数字只出条目）；卡不挂链接/不标星/无来源尾巴、位置在热力图前、主题行数随容量档 6/4/2 收敛 |
| `test_server.py` | 1：`GET /api/jin10` 形状契约（200 + ok/items/via/error；ok 时 via ∈ mcp/newest） |
| `test_push_gate.py` | 1：`JIN10` 开 + 夹具 → 推送正文带金十快讯卡；两处 setUp 隔离 `JIN10=0` |

运行：`python3 -m unittest test_jin10_feeds`；全量门禁 16 个 `test_*.py`。
