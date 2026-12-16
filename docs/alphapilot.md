# AlphaPilot 数据源接入（官方 MCP / OAuth）

用户指定的数据目录：[AlphaPilot 数据](https://www.alphapilot.tech/zh-CN/data)。本仓库使用官方远程 MCP `https://api.alphapilot.tech/mcp`，不是把公开目录页面的样例当成实时行情，也不猜测匿名 HTTP API。

## 官方事实与授权

- [官方 Agent 接入](https://www.alphapilot.tech/zh-CN/agent-setup)：用户在浏览器登录并授权；官方插件没有静态 API Key。
- [官方插件](https://github.com/AlphaPilotHQ/alphapilot-plugin)：MCP 配置与 OAuth 方式。
- OAuth 元数据：`https://api.alphapilot.tech/.well-known/oauth-authorization-server`；issuer `https://api.alphapilot.tech`，authorization `/authorize`、token `/token`、registration `/register`，支持 authorization code、refresh token、S256。
- 受保护资源：`https://api.alphapilot.tech/.well-known/oauth-protected-resource/mcp`；Bearer header。仓库不会在日志、API 或聊天中输出 token。
- 官方 [apilot](https://github.com/AlphaPilotHQ/apilot) 明确市场数据不是公开数据。未授权时 `configured=false`，接口只报告状态，不发行情请求；不能宣称已连接或已取得行情。

## 仓库接入方式

- `alphapilot_feeds.py` 使用标准库 JSON-RPC / Streamable HTTP，支持 JSON 或 SSE；`initialize → notifications/initialized → tools/list → tools/call`。工具名由 `tools/list` 动态发现，不写死未经验证的工具名。
- 优先识别行情数据工具（如 `get_kline`、`market_data`），支持 `symbol(s)`、`market`、`dataset/path`、日期、`query` 等常见 schema。若没有可用数据工具或部分标的缺失，可尝试官方 Python / sandbox 代码工具，通过 `apilot` 官方 SDK 读取 `kline/1d/cn` / `kline/1d/hk`；只有授权环境实际提供工具和 SDK 时才可用。
- 新浪主源失败的 A/H 侧才尝试 AlphaPilot；两者都失败明确标缺数。来源分别标 `新浪财经MCP` / `AlphaPilot`，不跨源相加成交量或把新浪数据标为 AlphaPilot。
- A 股代码 `601398.SH`；H 代码目录是港交所五位 `01398.HK`，AlphaPilot 目录样例口径为四位（如 `0001.HK`），本模块规范化为 `1398.HK`，并识别返回的五位形式。仅在真实授权数据中验证可用性；合成测试不代表实测。
- 新浪使用 qfq 前复权。官方 SDK 的股票行情说明为未复权价，加载时按拆股调整且不含分红；AlphaPilot 侧标为 `split`（代码工具）或 `unknown`（直接工具未声明），不与新浪 qfq 混算。

## 配置与自检

在运行环境或 GitHub Actions Secrets 配置：

| 环境变量 | 用途 |
| --- | --- |
| `ALPHAPILOT_ACCESS_TOKEN` | 官方 OAuth access token，可用于临时联调；过期后需刷新或重新授权 |
| `ALPHAPILOT_REFRESH_TOKEN` | 可选，配合 client ID 自动刷新过期 access token |
| `ALPHAPILOT_CLIENT_ID` | 官方 OAuth 动态注册得到的客户端 ID；与 refresh token 配套 |
| `ALPHAPILOT_CLIENT_SECRET` | 仅当 OAuth 客户端需要时配置；不要写入仓库或聊天 |
| `ALPHAPILOT_DATA_TOOL` / `ALPHAPILOT_CODE_TOOL` | 可选，显式指定已发现的工具名；默认动态发现 |
| `ALPHAPILOT_DATA_ARGS` / `ALPHAPILOT_CODE_ARGS` | 可选 JSON，补充工具 schema 要求的非凭据字段 |
| `ALPHAPILOT=0` | 显式关闭 AlphaPilot；不影响新浪 |

本仓库不提供匿名行情 API，也不会代替用户完成浏览器授权。请在官方入口授权；若使用 GitHub Actions，请在仓库 Secrets 中配置上述值，不要把凭据发到聊天或提交到 Git。

```bash
python3 alphapilot_feeds.py --check --json       # 只发现工具，不下载行情
python3 alphapilot_feeds.py --symbols 601398.SH 01398.HK --json
# 或启动 server.py 后：GET /api/alphapilot、GET /api/alphapilot?check=1
```

`ok=false` 且 `configured=false` 表示未授权；`configured=true` 但 `ok=false` 表示尚未验证或授权/工具/数据不可用，查看 `error`。`GET /api/sina` 的 `ah_vp.alphapilot` 仅在实际需要兜底时尝试数据；未配置时不发请求。
