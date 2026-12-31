import { build } from "esbuild";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

const notice = readFileSync(
  new URL("../../wechat-formatter/THIRD_PARTY_NOTICES.md", import.meta.url),
  "utf8",
);
const banner = `/*!
 * WeChat Formatter template engine 0.6.6 (AGPL-3.0).
 * Upstream: https://github.com/mspringjade/wechat-formatter
 * Full AGPL text and third-party notices are distributed alongside this file.
 *
${notice}
*/`;

await build({
  entryPoints: [fileURLToPath(new URL("./wechat-formatter-entry.ts", import.meta.url))],
  outfile: fileURLToPath(new URL("../../wechat-formatter/engine.js", import.meta.url)),
  bundle: true,
  format: "iife",
  globalName: "WeChatFormatterEngine",
  target: "es2018",
  minify: true,
  legalComments: "inline",
  banner: { js: banner },
});
