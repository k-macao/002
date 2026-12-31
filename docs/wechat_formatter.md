# 公众号排版（WeChat Formatter 集成）

入口：管理页顶部「文」按钮或「公众号排版」卡片，独立工作台为 `/wechat-formatter/`。

## 能力范围

- **72 套主题模板 / 6 大分类**：新粗野、极简、商务、文艺、科技、节庆；渲染结果全部使用微信可接受的内联 `style`。
- **Markdown 编辑**：标题、粗体、斜体、删除线、高亮、列表、引用、链接、图片、代码块、表格、上下标由上游引擎渲染。
- **实时预览**：手机 / 通栏两种宽度，编辑区与预览可同步滚动；预览与复制前都会清理脚本、事件属性和危险 URL。
- **样式微调**：字号、行高、段落间距、字间距、图片圆角、四边留白、主题色、标题对齐、首行缩进。
- **AI 一键排版**：只调整标题层级、空行、列表、加粗、引用和分隔线；不改写原文、不删内容、不增补事实。输出会逐项校验文字序列、图片、链接和代码块是否保留；流式输出触达模型上限（如 `finish_reason=length` / `max_tokens`）时同样恢复原文，异常结果不会覆盖编辑区。
- **复制 / 导出**：富 HTML 写入剪贴板，可直接粘贴到公众号后台；Markdown 可导出且图片内嵌。
- **公众号草稿同步**：服务端换取 access_token、转存正文图片、上传封面、创建草稿；只建草稿，不群发。
- **本地持久化**：正文、模板、排版参数、AI 与公众号配置保存在当前浏览器；图片小于 1.5MB 时一并缓存。

## 文件结构

| 路径 | 作用 |
| --- | --- |
| `wechat-formatter/index.html` | 独立工作台 |
| `wechat-formatter/formatter.js` | 编辑器、模板选择、AI 直连/回退、复制、同步弹窗 |
| `wechat-formatter/formatter.css` | 响应式三栏 / 移动端三 Tab 样式 |
| `wechat-formatter/engine.js` | 上游模板引擎 + marked 的浏览器构建产物 |
| `wechat-formatter/default-cover.png` | 没有正文图时的默认封面 |
| `vendor/wechat-formatter/` | AGPL 上游源码、许可证、构建入口与锁定依赖 |
| `wechat-formatter/LICENSE.txt` | 随浏览器分发包保留的 AGPL-3.0 全文 |
| `wechat-formatter/THIRD_PARTY_NOTICES.md` | Marked / Markdown 的 MIT 与 BSD 许可全文 |
| `wechat_formatter.py` | AI 代理、HTML 清理、图片转存、微信草稿与 IP 诊断 |
| `test_wechat_formatter.py` | 集成回归（含真实执行 engine.js） |

## AI 排版通道

| Provider | 默认地址 | Key 的位置 |
| --- | --- | --- |
| DeepSeek | `https://api.deepseek.com`，模型 `deepseek-chat` | 服务端 `DEEPSEEK_API_KEY` |
| OpenRouter | `https://openrouter.ai/api/v1` | 浏览器 localStorage |
| OpenAI / 兼容接口 | `https://api.openai.com/v1` | 浏览器 localStorage |
| Anthropic | `https://api.anthropic.com/v1` | 浏览器 localStorage |

非 DeepSeek 服务优先由浏览器直连并流式更新编辑区；只有网络 / CORS 失败时才回退到 `POST /api/wechat-format/ai` 临时转发。服务端不保存用户 Key，且服务端转发不跟随上游重定向，避免公网入口跳到内网或把 Authorization 带到另一主机。自定义模型地址必须是公网 HTTPS；`WECHAT_FORMATTER_ALLOW_PRIVATE_AI_URL=1` 仅供受控内网部署显式放行。DeepSeek 的本地假服务测试可另设 `WECHAT_FORMATTER_ALLOW_INSECURE_AI=1`。

相关环境变量：

- `DEEPSEEK_API_KEY`：默认 AI 排版能力，与搜索共用 Key。
- `DEEPSEEK_MODEL`：可选，默认 `deepseek-chat`。
- `DEEPSEEK_API_BASE_URL` / `DEEPSEEK_SEARCH_BASE_URL`：可选模型端点覆盖。

## 微信同步

1. 在公众号后台取得 AppID / AppSecret，并在「同步草稿 → 公众号配置」保存。
2. 先点「诊断出口 IP」。若返回 40164，把检测到的服务器出口 IP 加入公众号后台白名单。
3. 填文章标题、摘要和封面，点击「创建公众号草稿」。成功后可用返回的 `media_id` 在公众号草稿箱确认。

服务端不持久化 AppSecret。请求带浏览器 `Origin` 时必须与当前 Host 同源，跨站 POST 直接 403。正文图片最多 20 张；远程图片只允许公网 http/https，禁止内网地址，单张下载上限 10MB。安装 ImageMagick 时自动压缩正文图并裁切封面到 900×383；没有转换器时，合规 jpg/png 原样上传，超过 1MB 的图片会明确失败，不静默产生坏图。

## API

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/wechat-format/status` | 模板数、AI Provider 与同步能力自检 |
| POST | `/api/wechat-format/ai` | AI 结构排版，透传上游 SSE/JSON 流 |
| POST | `/api/wechat-format/local` | 离线结构整理，只调整标题层级与空行 |
| POST | `/api/wechat/sync` | 图片转存、封面上传、创建草稿 |
| POST | `/api/wechat/ip-diagnostic` | 微信授权与出口 IP 白名单诊断 |

## 重建模板引擎

```bash
cd vendor/wechat-formatter
npm install --registry=https://registry.npmjs.org
npm run build
```

`build.mjs` 使用 esbuild 生成零运行时依赖的浏览器 IIFE，并把上游 AGPL 与 Marked / Markdown 许可声明注入产物头部。

回归测试（无需第三方 Python 依赖）：

```bash
python -m unittest test_wechat_formatter.py test_server.py
```

上游版本为 0.6.6，提交 `ab7d664a73a22864b1ab4d7c9e6fc1dbded925be`。上游采用 **AGPL-3.0**，源码、许可证和构建方式均保留在 `vendor/wechat-formatter/`；修改上游引擎后必须重新构建 `wechat-formatter/engine.js`。
