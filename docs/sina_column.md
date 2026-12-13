# 新浪财经独立栏目（重要指标看板）

2026-12-13 新增。页面 `#sinaSection` + 推送卡「新浪财经 · 重要指标」+ `GET /api/sina`；
数据源 `sina_feeds.py`（零第三方依赖），开关 `SINA=1|0`（默认开），关掉不渲染整卡。
契约全部来自当日 **Actions 真实出网探针**（`sina_probe.py`，结果落 `probe/sina` 分支），
未经实测的一律不写、不算。

## 数据范围（重要指标）

| 分组 | 代码 | 数量 | 展示字段 |
|---|---|---|---|
| A 股指数 | `s_sh000001` `s_sz399001` `s_sz399300` `s_sz399006`（上证 / 深成 / 沪深300 / 创业板指） | 4 | 名称、当前价、涨跌额、涨跌幅、成交量、成交额 |
| 全球指数 | `int_hangseng` `int_dji` `int_nasdaq` `int_sp500` `int_nikkei`（恒指 / 道琼斯 / 纳斯达克 / 标普 / 日经） | 5 | 名称、数值、涨跌额、涨跌幅 |
| 汇率 / 美元指数 | `DINIW` `USDCNY` `USDHKD` | 3 | 名称、当前值、行情日期（**只报值，不算涨跌**） |

档位收敛（推送）：`level 0` = A 股四指数，`level 1` = +全球五指数，`level 2` = +汇率三项。
页面 `#sinaIndicators` 三组全量。

## 接口契约（2026-12-13 探针实测）

- **地址**：`GET https://hq.sinajs.cn/list=<逗号分隔代码>`，一次批量 12 项。
- **Referer 必需**：`Referer: https://finance.sina.com.cn`，缺失 → **403 Forbidden**（已实测）。
- **编码**：返回 **GBK**（`var hq_str_<code>="...";` 行）；模块按 Content-Type 与
  字节兑底双保险解码。
- **字段**（括号内为与日 K / 自洽性交叉验证结论）：
  - `s_` 简略：`名称,当前价,涨跌额,涨跌幅,成交量,成交额`
    （上证 3629.0979 − 昨收 3652.708 = −23.61 / −0.65%，与日 K 一致 ✓）
  - `int_`：`名称,数值,涨跌额,涨跌幅`（恒指 22227.41+197.02 自洽 ✓）
  - 汇率 11 字段：`时间(0) … 当前值(8) 名称(9) 日期(10)`
    ——**涨跌字段未验证 → 不算涨跌、不给 pct 字段**（不编造）。
- **`sina_token`（GitHub secret，32 位）**：探针实测**公开端点不校验**
  （`Authorization: Bearer` / `X-Token` / `?access_token=` 三种带法均放行同数据；
  `api.sina.cn` 猜测路径 200 空体、`hq_api` 猜测 404）。仍随请求携带
  `Authorization: Bearer $SINA_TOKEN` 头——**留作新浪接口收紧时的鉴权位，
  不编造其用途**。`daily-push.yml` 已注入 `SINA_TOKEN: ${{ secrets.sina_token }}`。
- **日 K**（探针顺带验证可用，本栏目暂不用）：
  `money.finance.sina.com.cn/quotes_service/api/json_v2.php/CN_MarketData.getKLineData?symbol=sh000001&scale=240&ma=no&datalen=5`
  ——JSON、最多 1023 条。

## 失败与降级

请求失败 / 空载荷 / 无可识别指标 → `{ok: False, error: ...}` 如实返回（先重试 1 次）；
栏目整段省略、推送不带卡，**绝不阻塞、绝不 500**。指标数值缺失显示 `—`（不补零）。
进程内 300s 缓存（成功与失败都缓存）。

## 配置与环境变量

- `SINA=0`：关闭新浪栏目取数与渲染（默认 `1`）。
- `SINA_TOKEN`：可选，新浪鉴权位（实测公开端点不校验）。
- `SINA_HQ_URL` 无；地址与代码目录写死在 `sina_feeds.py`（变更需过探针）。

## API

- `GET /api/sina` → `{ok, source, ashare, global, fx, n, pulled_at, error}`
  （`pulled_at` = 拉取时刻 `HH:MM`，真实取数时间；沙箱离线时 `ok:false` 带 error）。

## 测试与探针

- 测试：`test_sina_feeds.py`（解析 / Referer / token Bearer / 降级 / 缓存 / CLI）、
  `test_sources.py::SinaCardTest`（分组、档位、省略、金十之后热力图之前）、
  `test_server.py::SinaEndpointTest`（端点形状）、`test_push_gate.py`（SINA 隔离 ×2 +
  流程用例关闭态不渲染 / 开启态带卡与指标行）。
- 探针：`sina_probe.py` + `.github/workflows/sina-probe.yml`
  （`.github/workflows-dispatch` 手动触发，结果落 `probe/sina` 分支）。

## 历史

- 2026-12-13：栏目上线（探针实测契约 → `sina_feeds.py` → 页面 / 推送 / API）。
