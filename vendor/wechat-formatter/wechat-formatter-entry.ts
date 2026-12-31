/**
 * 浏览器构建入口：把上游模板引擎与 marked 打成零依赖 IIFE。
 * 上游源码：https://github.com/mspringjade/wechat-formatter
 * 许可证：AGPL-3.0（见同目录 LICENSE）。
 */
import { allTemplates, groupedTemplates, renderArticle } from "./app/template-engine";

export {
  allTemplates,
  groupedTemplates,
  renderArticle,
};
