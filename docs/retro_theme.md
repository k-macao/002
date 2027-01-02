# 每次推送随机套用 Retro Design System

## 需求口径

「套入风格：每次推送随机套用。」目标是把 [Retro Design System](https://novusgfx.github.io/retro-design-system/) 的视觉语言接入**实际推送的正文 HTML**，每次推送随机选一套；不是改管理页，也不是只改 Git 提交信息或每日固定一套主题。

上游仓库：[NovusGFX/retro-design-system](https://github.com/NovusGFX/retro-design-system)（MIT）。其 `manifest.json` 共 53 个 style slug，从 `01-mac-system-7` 到 `53-maximalist-banners`。本次保留上游编号、slug 与主题名；颜色按手机 / 微信阅读场景映射为语义色，不运行时抓取上游，也不加载第三方字体、图片、脚本或样式表。

## 实际接入点

- `push_ui.py`：五步设计系统的唯一组件源，统一间距、语义色、16×16 线性图标、字体层级与真实数据图表；容量档只按当前正文裁剪未使用的样式。
- `retro_themes.py`：53 套主题目录、随机选择、可读性派生色、静态 CSS 生成。
- `push_brief.py`：GitHub Actions / `python3 push_brief.py` 每次 `main()` 运行只抽一套；多页推送共用同一套。
- `server.py`：`POST /api/run` 每次手动推送只抽一套；成功响应的 `theme` 字段返回 `{id, slug, name, source}`，日志同步打印。
- `sources.py`：`build_html(..., retro_theme=...)` 把主题 `<style id="retro-theme">` 注入基底 CSS 之后、`<div class="bg">` 之前。未传 `retro_theme` 时输出保持原样，供既有调用与回归使用。

主题只覆盖五步设计系统的纸色、墨色、强调色、涨跌色、字体、边框与圆角 token，不改变新闻标题、分析文字、链接、数字、卡片顺序或推送分页逻辑。整屏彩色背景、纹理、彩色标签墙和无数据装饰已移除；分页页眉使用主题变量，且每页都带同一个 `data-retro-theme`，避免一轮多页时只有第一页有皮肤。

## 随机与控制

默认无需配置，每次推送均匀随机选一套：

```bash
RETRO_THEME=random          # 默认：每次推送随机一套
RETRO_THEME=off             # 关闭主题，沿用原现代金融 App 样式
RETRO_THEME=02-windows-95   # 指定 slug（调试 / 回归）
RETRO_THEME=2               # 指定上游编号
```

非法值安全回退为随机。`theme_for_push(env=..., rng=random.Random(seed))` 可在测试中注入确定性随机序列；同一轮只调用一次，不随分页或重试重新抽。

## 可读性与兼容约束

- 正文、次级文字、强调色上的文字均派生到至少 WCAG 4.5:1 对比度。
- 字体只用本地系统栈；中文优先 PingFang SC / Microsoft YaHei / Noto 系列。
- CSS 不含 `url(...)`、脚本或外链；各业务卡片共享 `push_ui` 的语义 token，不再各写一套字面色。
- 深色主题的涨跌色单独提亮；关键强调文字使用经过对比度校验的 `accent_text`，不直接拿高饱和底色当小字。
- 主题 CSS 位于 Hallmark 去 AI 味闸门之前生成，53 套主题自身均不新增推送面的 Floor 命中；内容与非风格行为不变。

## 授权

上游为 MIT。许可全文见 `licenses/retro-design-system-MIT.txt`；本仓库只内置主题目录和面向推送的适配映射，不包含上游画廊页面与第三方资源。

## 回归

```bash
python3 test_retro_themes.py
```

覆盖 53 个 slug / 编号、随机与指定 / 关闭开关、对比度、无外链 CSS、53 套 Hallmark 闸门、换肤前后可见文本一致，以及定时推送和手动推送「每次一套、分页不换肤」。