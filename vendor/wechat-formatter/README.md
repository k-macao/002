# WeChat Formatter 模板引擎（集成副本）

本目录保存从 [mspringjade/wechat-formatter](https://github.com/mspringjade/wechat-formatter) 引入的模板引擎源码与构建入口。

- 上游版本：`0.6.6`
- 上游提交：`ab7d664a73a22864b1ab4d7c9e6fc1dbded925be`
- 上游许可证：**GNU AGPL v3.0**，全文见 `LICENSE`；上游 README 保留为 `UPSTREAM_README.md`
- 集成方式：仅把 `app/template-engine.ts` 与 `app/_types/formatter.ts` 打包为浏览器 IIFE，输出到 `wechat-formatter/engine.js`。页面、交互、AI 排版接口与微信草稿同步由本仓库其余文件实现。

## 构建

```bash
cd vendor/wechat-formatter
npm install --registry=https://registry.npmjs.org
npm run build
```

构建结果是 `wechat-formatter/engine.js`（全局 `WeChatFormatterEngine`），其中包含上游 72 套模板、6 大分类和 `renderArticle()`；Markdown 解析器 `marked` 按其 MIT 许可证随包分发。

## 合规说明

这是 AGPL 代码的网络使用集成：对应源码、许可证与构建方式均随本仓库提供。若修改 `app/template-engine.ts` 或构建入口，请保持许可证声明，并重新执行 `npm run build` 更新浏览器产物。
