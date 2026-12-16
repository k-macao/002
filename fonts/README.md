# 新浪 A+H 页面字体

`sina-ah-sc.woff2` 是 Noto Sans SC 的本地子集（SIL Open Font License 1.1），仅用于 `#sinaAhCard`，避免无中文系统字体的预览环境出现方框。来源：`@fontsource-variable/noto-sans-sc@5.3.2`（Google Noto Sans SC）；保留了 A/H 目录、表格标签与本地规则解读所用字形，以及基本拉丁字符。原始许可见 `OFL-NotoSansSC.txt`。

生成时将所需字符对应的 WOFF2 子集在 weight 400 实例化、合并并改名为 `Sina AH SC`；浏览器对粗体使用合成字重。未收录的动态文字回退到系统字体。

`sina-ah-mono.woff2` 是同一字体的 CJK 子集，改名 `Sina AH Mono`；字符宽度为 1200/1000，恰为等宽拉丁字符约 600/1000 的两倍，用于可复制字符表对齐。`unicode-range` 只覆盖中文，空格、数字与制表符使用系统等宽字体。可用 `python3 -m pip install fonttools brotli` 后运行 `python3 fonts/build_sina_ah_mono.py` 重建。两个字体均沿用原许可；推送 HTML 不依赖本地字体文件。
