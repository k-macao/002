/* 八爪 AI · 公众号排版
 * 模板渲染引擎来自 mspringjade/wechat-formatter（AGPL-3.0）。
 * 本文件负责原生前端集成，不依赖 React/Next.js。
 */
(function () {
  "use strict";

  const engine = window.WeChatFormatterEngine;
  const $ = (id) => document.getElementById(id);
  const isStaticHosted = location.hostname.endsWith(".github.io");
  const STORAGE = {
    markdown: "bazhua-wf-markdown",
    images: "bazhua-wf-images",
    template: "bazhua-wf-template",
    tweaks: "bazhua-wf-tweaks",
    ai: "bazhua-wf-ai",
    wechat: "bazhua-wf-wechat",
    theme: "bazhua-wf-theme",
  };
  const DEFAULT_TWEAKS = {
    fontSize: 16,
    lineHeight: 1.8,
    paragraphSpacing: 16,
    firstLineIndent: false,
    pagePaddingTop: 16,
    pagePaddingRight: 16,
    pagePaddingBottom: 16,
    pagePaddingLeft: 16,
    letterSpacing: 0,
    imageRadius: 8,
    themeColor: "#ff6f9f",
    h1Layout: "center",
    h2Layout: "left",
  };
  const SAMPLE = `# 八爪 AI 公众号排版\n\n把研究、日报或任何 Markdown 内容整理成适合微信阅读的文章。排版只改变呈现，不改写事实。\n\n## 为什么需要公众号排版？\n\n在移动端，清晰的标题层级、合适的留白和稳定的重点标记，比堆砌装饰更重要。你可以先写内容，再选择模板。\n\n> 排版是一种无声的语言，传递着作者的情感与态度。\n\n## 三步开始\n\n1. **整理结构**：使用 Markdown 标题、列表、引用与表格\n2. **选择风格**：6 大类、72 套模板，支持主题色与字号微调\n3. **复制发布**：一键复制内联样式 HTML，粘贴到微信公众号后台\n\n### 内容保真\n\nAI 一键排版只调整标题层级、空行、列表、加粗、引用与分隔线；原文图片、链接、代码块和表格都会保留。\n\n---\n\n\`\`\`javascript\nfunction publish(markdown) {\n  return renderArticle(markdown, template, tweaks);\n}\n\`\`\`\n\n| 能力 | 说明 |\n| --- | --- |\n| 实时预览 | 修改后立即看到微信效果 |\n| 样式微调 | 字号、行高、间距、留白、主题色 |\n| 草稿同步 | 上传图片并创建公众号草稿 |\n\n==开始写作吧。==`;
  const AI_DEFAULTS = {
    deepseek: { baseUrl: "", model: "deepseek-chat", note: "DeepSeek 复用服务端 DEEPSEEK_API_KEY，无需在浏览器填写 Key。" },
    openrouter: { baseUrl: "https://openrouter.ai/api/v1", model: "openai/gpt-4o-mini", note: "OpenRouter 默认地址为 https://openrouter.ai/api/v1；模型列表可到 openrouter.ai/models 查询。" },
    openai: { baseUrl: "https://api.openai.com/v1", model: "gpt-4o-mini", note: "支持 OpenAI 官方接口及兼容 /chat/completions 的 HTTPS 服务。" },
    anthropic: { baseUrl: "https://api.anthropic.com/v1", model: "claude-3-5-haiku-latest", note: "Anthropic 使用 /v1/messages 接口；浏览器直连需要服务方允许跨域访问。" },
  };
  const AI_SYSTEM_PROMPT = `你是一个微信公众号 Markdown 排版专家。你的任务是优化用户提供的 Markdown 文本的**排版结构**，使其更适合微信公众号阅读体验。

## 你必须遵守的规则

1. **绝不改写原文内容**：不修改任何句子的语义、不增减事实、不润色措辞。
2. **绝不删除任何内容**：所有原文段落、图片、链接、代码块、表格都必须完整保留。
3. **只调整排版结构**，具体包括：
   - 修正标题层级（确保 h1 → h2 → h3 逐级递进，不跳级）
   - 在段落之间补充合理的空行
   - 将松散的列举内容整理为有序/无序列表
   - 为关键词或核心观点添加 **加粗** 标记
   - 适当使用 > 引用来突出金句或重要提示
   - 在内容分界处添加 --- 分隔线
4. **保持原有的 Markdown 语法**：图片 ![alt](url)、链接 [text](url)、代码块、表格等原样保留。
5. **只输出最终的 Markdown 文本**，不要输出解释、注释或任何多余内容。不要用代码块包裹整个输出。`;

  if (!engine || !Array.isArray(engine.allTemplates)) {
    const toast = $("toast");
    if (toast) toast.textContent = "模板引擎加载失败，请刷新页面重试";
    return;
  }

  function loadJSON(key, fallback) {
    try {
      const raw = localStorage.getItem(key);
      return raw ? JSON.parse(raw) : fallback;
    } catch (_) {
      return fallback;
    }
  }

  function saveJSON(key, value) {
    localStorage.setItem(key, JSON.stringify(value));
  }

  function clamp(value, min, max, fallback) {
    const number = Number(value);
    if (!Number.isFinite(number)) return fallback;
    return Math.min(max, Math.max(min, number));
  }

  function normalizeTweaks(value) {
    const source = value && typeof value === "object" ? value : {};
    const result = { ...DEFAULT_TWEAKS };
    result.fontSize = clamp(source.fontSize, 14, 20, 16);
    result.lineHeight = clamp(source.lineHeight, 1.4, 2.4, 1.8);
    result.paragraphSpacing = clamp(source.paragraphSpacing, 8, 32, 16);
    result.letterSpacing = clamp(source.letterSpacing, -0.5, 2, 0);
    result.imageRadius = clamp(source.imageRadius, 0, 24, 8);
    ["Top", "Right", "Bottom", "Left"].forEach((side) => {
      result["pagePadding" + side] = clamp(source["pagePadding" + side], 0, 48, 16);
    });
    result.firstLineIndent = Boolean(source.firstLineIndent);
    result.themeColor = /^#[0-9a-f]{6}$/i.test(source.themeColor || "")
      ? source.themeColor : DEFAULT_TWEAKS.themeColor;
    result.h1Layout = ["left", "center", "right"].includes(source.h1Layout) ? source.h1Layout : "center";
    result.h2Layout = ["left", "center", "right"].includes(source.h2Layout) ? source.h2Layout : "left";
    return result;
  }

  const savedTemplate = localStorage.getItem(STORAGE.template) || "neo-brutalism-0";
  const initialTemplate = engine.allTemplates.find((item) => item.id === savedTemplate) || engine.allTemplates[0];
  const state = {
    inputText: localStorage.getItem(STORAGE.markdown) || SAMPLE,
    currentTemplateId: initialTemplate.id,
    currentCategory: initialTemplate.category,
    tweaks: normalizeTweaks(loadJSON(STORAGE.tweaks, DEFAULT_TWEAKS)),
    imageMap: new Map(),
    imageCounter: 0,
    outputHtml: "",
    ai: Object.assign({ provider: "deepseek", baseUrl: "", apiKey: "", model: "deepseek-chat" },
      loadJSON(STORAGE.ai, {})),
    wechat: Object.assign({ appId: "", appSecret: "", author: "" }, loadJSON(STORAGE.wechat, {})),
    coverDataUrl: "",
    previewWidth: "375",
    aiRunning: false,
    aiAbort: null,
    toastTimer: null,
  };

  try {
    const images = loadJSON(STORAGE.images, {});
    Object.entries(images).forEach(([key, value]) => {
      if (/^img-\d+$/.test(key) && typeof value === "string") state.imageMap.set(key, value);
    });
    state.imageCounter = Array.from(state.imageMap.keys()).reduce((max, key) => {
      return Math.max(max, Number(key.replace("img-", "")) || 0);
    }, 0);
  } catch (_) { /* 图片缓存损坏时忽略，不影响正文 */ }

  const elements = {
    input: $("markdownInput"),
    preview: $("previewContent"),
    previewEmpty: $("previewEmpty"),
    previewScroll: $("previewScroll"),
    previewStage: $("previewStage"),
    phone: $("phoneFrame"),
    wordCount: $("wordCount"),
    saveState: $("saveState"),
    templateLabel: $("currentTemplateLabel"),
    templateGrid: $("templateGrid"),
    categoryTabs: $("categoryTabs"),
    templateSearch: $("templateSearch"),
    toast: $("toast"),
    syncScroll: $("syncScroll"),
  };
  elements.input.value = state.inputText;

  function toast(message, duration) {
    const node = elements.toast;
    if (!node) return;
    node.textContent = message;
    node.classList.add("show");
    clearTimeout(state.toastTimer);
    state.toastTimer = setTimeout(() => node.classList.remove("show"), duration || 2800);
  }

  function currentTemplate() {
    return engine.allTemplates.find((item) => item.id === state.currentTemplateId) || engine.allTemplates[0];
  }

  function escapeHtml(value) {
    return String(value == null ? "" : value)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  // 预览与复制共用同一份安全 HTML：保留微信需要的内联 style，剥离脚本与事件属性。
  const ALLOWED_TAGS = new Set([
    "a", "b", "blockquote", "br", "code", "col", "colgroup", "del", "div", "em",
    "figcaption", "figure", "h1", "h2", "h3", "h4", "h5", "h6", "hr", "i",
    "img", "li", "mark", "ol", "p", "pre", "s", "section", "span", "strong",
    "sub", "sup", "table", "tbody", "td", "tfoot", "th", "thead", "tr", "u", "ul",
  ]);
  const DROP_TAGS = new Set(["script", "style", "iframe", "object", "embed", "form", "svg", "math"]);
  const ALLOWED_ATTRS = new Set([
    "align", "alt", "class", "colspan", "data-src", "height", "href", "rowspan",
    "src", "style", "title", "width",
  ]);

  function safeStyle(value) {
    return String(value || "")
      .replace(/expression\s*\(/gi, "")
      .replace(/javascript\s*:/gi, "")
      .replace(/@import/gi, "")
      .replace(/url\(\s*(['"]?)\s*data:text\/html/gi, "url($1");
  }

  function sanitizeHtml(html) {
    const template = document.createElement("template");
    template.innerHTML = String(html || "");
    template.content.querySelectorAll(Array.from(DROP_TAGS).join(",")).forEach((node) => node.remove());
    Array.from(template.content.querySelectorAll("*")).forEach((node) => {
      const tag = node.tagName.toLowerCase();
      if (!ALLOWED_TAGS.has(tag)) {
        node.replaceWith(...Array.from(node.childNodes));
        return;
      }
      Array.from(node.attributes).forEach((attr) => {
        const name = attr.name.toLowerCase();
        const value = attr.value;
        if (!ALLOWED_ATTRS.has(name) || name.startsWith("on")) {
          node.removeAttribute(attr.name);
          return;
        }
        if (name === "style") {
          const cleaned = safeStyle(value);
          if (cleaned.trim()) node.setAttribute("style", cleaned);
          else node.removeAttribute("style");
          return;
        }
        if (["href", "src", "data-src"].includes(name)) {
          if (/^\s*javascript:/i.test(value) || /^\s*vbscript:/i.test(value)) {
            node.removeAttribute(attr.name);
            return;
          }
          if (name !== "href" && !(
            /^data:image\/(?:png|jpe?g|gif|webp);base64,/i.test(value)
            || /^https?:\/\//i.test(value)
            || value.startsWith("//")
          )) {
            node.removeAttribute(attr.name);
          }
          if (name === "href" && !/^(?:https?:\/\/|mailto:|tel:|#|\/)/i.test(value)) {
            node.removeAttribute(attr.name);
          }
        }
      });
    });
    return template.innerHTML;
  }

  function processImages(markdown) {
    return markdown.replace(/!\[(.*?)\]\(#(img-\d+)\)/g, (match, alt, id) => {
      const data = state.imageMap.get(id);
      return data ? `![${alt}](${data})` : match;
    });
  }

  let renderQueued = false;
  function queueRender() {
    if (renderQueued) return;
    renderQueued = true;
    requestAnimationFrame(() => {
      renderQueued = false;
      render();
    });
  }

  function render() {
    const template = currentTemplate();
    try {
      const raw = state.inputText.trim()
        ? engine.renderArticle(processImages(state.inputText), template, state.tweaks)
        : "";
      state.outputHtml = sanitizeHtml(raw);
      elements.preview.innerHTML = state.outputHtml;
      elements.previewEmpty.textContent = "输入 Markdown 后在这里预览";
      elements.previewEmpty.hidden = Boolean(state.inputText.trim());
      elements.templateLabel.textContent = `${template.category ? categoryName(template.category) : "模板"} · ${template.name}`;
    } catch (error) {
      state.outputHtml = "";
      elements.preview.innerHTML = "";
      elements.previewEmpty.hidden = false;
      elements.previewEmpty.textContent = "排版渲染失败：" + (error.message || "请检查 Markdown");
    }
    updateWordCount();
  }

  function categoryName(id) {
    const group = engine.groupedTemplates.find((item) => item.id === id);
    return group ? group.name : id;
  }

  function updateWordCount() {
    const text = state.inputText;
    const chars = Array.from(text.replace(/\s/g, "")).length;
    const lines = text ? text.split("\n").length : 0;
    const minutes = Math.max(1, Math.ceil(chars / 500));
    elements.wordCount.textContent = `${chars} 字 · ${lines} 行 · 约 ${minutes} 分钟`;
  }

  function persist() {
    try {
      localStorage.setItem(STORAGE.markdown, state.inputText);
      localStorage.setItem(STORAGE.template, state.currentTemplateId);
      saveJSON(STORAGE.tweaks, state.tweaks);
      const images = {};
      let total = 0;
      state.imageMap.forEach((value, key) => { total += value.length; images[key] = value; });
      const imagesCached = total <= 1500000;
      if (imagesCached) saveJSON(STORAGE.images, images);
      else localStorage.removeItem(STORAGE.images);
      elements.saveState.textContent = imagesCached ? "已自动保存" : "正文已保存，大图片未缓存";
    } catch (_) {
      elements.saveState.textContent = "本地空间不足";
    }
  }

  let persistTimer = null;
  function schedulePersist() {
    elements.saveState.textContent = "正在保存…";
    clearTimeout(persistTimer);
    persistTimer = setTimeout(persist, 350);
  }

  function setInput(text, options) {
    state.inputText = String(text == null ? "" : text);
    elements.input.value = state.inputText;
    queueRender();
    schedulePersist();
    if (!options || !options.silent) updateAiButton();
  }

  // ---------------------------------------------------------------- 模板与微调
  function renderCategories() {
    elements.categoryTabs.innerHTML = engine.groupedTemplates.map((group) => {
      const active = group.id === state.currentCategory;
      return `<button type="button" role="tab" aria-selected="${active}" class="${active ? "is-active" : ""}" data-category="${escapeHtml(group.id)}">${escapeHtml(group.name)} <span>${group.templates.length}</span></button>`;
    }).join("");
  }

  function templatePreviewStyle(template) {
    const color = /^#[0-9a-f]{6}$/i.test(template.themeColor) ? template.themeColor : "#ff6f9f";
    const background = /^#[0-9a-f]{6}$/i.test(template.backgroundColor) ? template.backgroundColor : "#ffffff";
    const rgb = color.match(/[\da-f]{2}/gi).map((part) => parseInt(part, 16));
    return `--swatch:${color};--swatch-soft:rgba(${rgb.join(",")},.22);background-color:${background}`;
  }

  function renderTemplates() {
    const query = elements.templateSearch.value.trim().toLowerCase();
    const group = engine.groupedTemplates.find((item) => item.id === state.currentCategory);
    let templates = group ? group.templates : engine.allTemplates;
    if (query) {
      templates = engine.allTemplates.filter((item) => {
        return `${item.name} ${item.desc} ${item.category}`.toLowerCase().includes(query);
      });
    }
    if (!templates.length) {
      elements.templateGrid.innerHTML = '<div class="wf-template-empty">没有匹配的模板</div>';
      return;
    }
    elements.templateGrid.innerHTML = templates.map((template) => {
      const active = template.id === state.currentTemplateId;
      return `<button type="button" class="wf-template-card ${active ? "is-active" : ""}" data-template="${escapeHtml(template.id)}" aria-pressed="${active}" title="${escapeHtml(template.desc)}">
        <span class="wf-template-swatch" style="${templatePreviewStyle(template)}"><span class="wf-template-sample">Aa</span></span>
        <span class="wf-template-info"><b>${escapeHtml(template.name)}</b><small>${escapeHtml(template.desc)}</small></span>
      </button>`;
    }).join("");
  }

  function selectTemplate(id) {
    const template = engine.allTemplates.find((item) => item.id === id);
    if (!template) return;
    state.currentTemplateId = id;
    state.currentCategory = template.category;
    state.tweaks.themeColor = template.themeColor;
    syncTweakControls();
    renderCategories();
    renderTemplates();
    queueRender();
    schedulePersist();
  }

  function syncTweakControls() {
    const tweaks = state.tweaks;
    ["fontSize", "lineHeight", "paragraphSpacing", "letterSpacing", "imageRadius"].forEach((key) => {
      $(key).value = String(tweaks[key]);
      const output = $(key + "Out");
      if (output) output.textContent = key === "lineHeight" ? String(tweaks[key]) : `${tweaks[key]}px`;
    });
    ["Top", "Right", "Bottom", "Left"].forEach((side) => {
      $("pagePadding" + side).value = String(tweaks["pagePadding" + side]);
    });
    $("themeColor").value = tweaks.themeColor;
    $("themeColorValue").textContent = tweaks.themeColor;
    $("h1Layout").value = tweaks.h1Layout;
    $("h2Layout").value = tweaks.h2Layout;
    $("firstLineIndent").checked = tweaks.firstLineIndent;
  }

  function bindTweakControls() {
    ["fontSize", "lineHeight", "paragraphSpacing", "letterSpacing", "imageRadius"].forEach((key) => {
      $(key).addEventListener("input", (event) => {
        state.tweaks[key] = Number(event.target.value);
        const output = $(key + "Out");
        if (output) output.textContent = key === "lineHeight" ? event.target.value : `${event.target.value}px`;
        queueRender();
        schedulePersist();
      });
    });
    ["Top", "Right", "Bottom", "Left"].forEach((side) => {
      $("pagePadding" + side).addEventListener("input", (event) => {
        state.tweaks["pagePadding" + side] = clamp(event.target.value, 0, 48, 16);
        queueRender();
        schedulePersist();
      });
    });
    $("themeColor").addEventListener("input", (event) => {
      state.tweaks.themeColor = event.target.value;
      $("themeColorValue").textContent = event.target.value;
      renderTemplates();
      queueRender();
      schedulePersist();
    });
    ["h1Layout", "h2Layout"].forEach((key) => {
      $(key).addEventListener("change", (event) => {
        state.tweaks[key] = event.target.value;
        queueRender();
        schedulePersist();
      });
    });
    $("firstLineIndent").addEventListener("change", (event) => {
      state.tweaks.firstLineIndent = event.target.checked;
      queueRender();
      schedulePersist();
    });
    $("resetTweaks").addEventListener("click", () => {
      state.tweaks = { ...DEFAULT_TWEAKS, themeColor: currentTemplate().themeColor };
      syncTweakControls();
      renderTemplates();
      queueRender();
      schedulePersist();
      toast("已恢复当前模板的排版参数");
    });
  }

  elements.categoryTabs.addEventListener("click", (event) => {
    const button = event.target.closest("[data-category]");
    if (!button) return;
    state.currentCategory = button.dataset.category;
    renderCategories();
    renderTemplates();
  });
  elements.templateGrid.addEventListener("click", (event) => {
    const button = event.target.closest("[data-template]");
    if (button) selectTemplate(button.dataset.template);
  });
  elements.templateSearch.addEventListener("input", renderTemplates);

  // ---------------------------------------------------------------- Markdown 工具
  function replaceSelection(before, after, placeholder) {
    const input = elements.input;
    const start = input.selectionStart;
    const end = input.selectionEnd;
    const selected = input.value.slice(start, end) || placeholder || "";
    const value = input.value.slice(0, start) + before + selected + after + input.value.slice(end);
    setInput(value);
    const cursorStart = start + before.length;
    const cursorEnd = cursorStart + selected.length;
    input.focus();
    input.setSelectionRange(cursorStart, cursorEnd);
  }

  function prefixLines(prefix, numbered) {
    const input = elements.input;
    const start = input.selectionStart;
    const end = input.selectionEnd;
    const lineStart = input.value.lastIndexOf("\n", Math.max(0, start - 1)) + 1;
    let lineEnd = input.value.indexOf("\n", end);
    if (lineEnd < 0) lineEnd = input.value.length;
    const block = input.value.slice(lineStart, lineEnd) || "列表项";
    const lines = block.split("\n").map((line, index) => {
      const clean = line.replace(/^(?:#{1,6}\s+|[-*+]\s+|\d+\.\s+|>\s?)/, "");
      return numbered ? `${index + 1}. ${clean}` : `${prefix}${clean}`;
    });
    const replacement = lines.join("\n");
    setInput(input.value.slice(0, lineStart) + replacement + input.value.slice(lineEnd));
    input.focus();
    input.setSelectionRange(lineStart, lineStart + replacement.length);
  }

  function insertBlock(block) {
    const input = elements.input;
    const start = input.selectionStart;
    const before = input.value.slice(0, start);
    const after = input.value.slice(input.selectionEnd);
    const leading = before && !before.endsWith("\n") ? "\n\n" : "";
    const trailing = after && !after.startsWith("\n") ? "\n\n" : "";
    setInput(before + leading + block + trailing + after);
    input.focus();
    const cursor = before.length + leading.length + block.length;
    input.setSelectionRange(cursor, cursor);
  }

  function applyMarkdown(action) {
    switch (action) {
      case "h1": prefixLines("# ", false); break;
      case "h2": prefixLines("## ", false); break;
      case "h3": prefixLines("### ", false); break;
      case "bold": replaceSelection("**", "**", "重点内容"); break;
      case "italic": replaceSelection("*", "*", "强调内容"); break;
      case "strike": replaceSelection("~~", "~~", "删除内容"); break;
      case "highlight": replaceSelection("==", "==", "高亮内容"); break;
      case "sup": replaceSelection("^", "^", "上标"); break;
      case "sub": replaceSelection("~", "~", "下标"); break;
      case "ul": prefixLines("- ", false); break;
      case "ol": prefixLines("", true); break;
      case "quote": prefixLines("> ", false); break;
      case "link": replaceSelection("[", "](https://example.com)", "链接文字"); break;
      case "code": replaceSelection("`", "`", "code"); break;
      case "codeblock": replaceSelection("```javascript\n", "\n```", "console.log('hello');"); break;
      case "hr": insertBlock("---"); break;
      case "table": insertBlock("| 列一 | 列二 |\n| --- | --- |\n| 内容 | 内容 |"); break;
      case "image": $("imageFile").click(); break;
      default: break;
    }
  }

  document.querySelector(".wf-toolbar").addEventListener("click", (event) => {
    const button = event.target.closest("[data-md]");
    if (button) applyMarkdown(button.dataset.md);
  });

  function readFileAsDataUrl(file) {
    return new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(String(reader.result || ""));
      reader.onerror = () => reject(new Error("图片读取失败"));
      reader.readAsDataURL(file);
    });
  }

  function compressImage(file) {
    return new Promise((resolve, reject) => {
      if (!file.type.startsWith("image/")) {
        reject(new Error("请选择图片文件"));
        return;
      }
      const url = URL.createObjectURL(file);
      const image = new Image();
      image.onload = () => {
        URL.revokeObjectURL(url);
        const maxSide = 1600;
        const scale = Math.min(1, maxSide / Math.max(image.naturalWidth, image.naturalHeight));
        const width = Math.max(1, Math.round(image.naturalWidth * scale));
        const height = Math.max(1, Math.round(image.naturalHeight * scale));
        const canvas = document.createElement("canvas");
        canvas.width = width;
        canvas.height = height;
        const context = canvas.getContext("2d");
        context.fillStyle = "#ffffff";
        context.fillRect(0, 0, width, height);
        context.drawImage(image, 0, 0, width, height);
        const jpeg = canvas.toDataURL("image/jpeg", 0.84);
        if (file.type === "image/png" && file.size <= 900 * 1024 && scale === 1) {
          readFileAsDataUrl(file).then(resolve, reject);
        } else {
          resolve(jpeg);
        }
      };
      image.onerror = () => {
        URL.revokeObjectURL(url);
        reject(new Error("图片解码失败"));
      };
      image.src = url;
    });
  }

  async function insertImageFile(file) {
    try {
      if (file.size > 12 * 1024 * 1024) {
        toast("图片不能超过 12MB");
        return;
      }
      const data = await compressImage(file);
      state.imageCounter += 1;
      const id = `img-${state.imageCounter}`;
      state.imageMap.set(id, data);
      const alt = (file.name || "图片").replace(/\.[^.]+$/, "").replace(/[\[\]]/g, "");
      replaceSelection("", "", `![${alt}](#${id})`);
      toast("图片已插入，预览与复制会自动嵌入");
    } catch (error) {
      toast(error.message || "图片插入失败");
    }
  }

  $("imageFile").addEventListener("change", (event) => {
    const file = event.target.files && event.target.files[0];
    if (file) insertImageFile(file);
    event.target.value = "";
  });
  elements.input.addEventListener("paste", (event) => {
    const files = Array.from((event.clipboardData && event.clipboardData.files) || []);
    const image = files.find((file) => file.type.startsWith("image/"));
    if (image) {
      event.preventDefault();
      insertImageFile(image);
    }
  });
  ["dragenter", "dragover"].forEach((name) => elements.input.addEventListener(name, (event) => {
    if (Array.from(event.dataTransfer && event.dataTransfer.types || []).includes("Files")) {
      event.preventDefault();
      elements.input.classList.add("is-dragging");
    }
  }));
  ["dragleave", "drop"].forEach((name) => elements.input.addEventListener(name, (event) => {
    elements.input.classList.remove("is-dragging");
  }));
  elements.input.addEventListener("drop", (event) => {
    const file = event.dataTransfer && event.dataTransfer.files && event.dataTransfer.files[0];
    if (file && file.type.startsWith("image/")) {
      event.preventDefault();
      insertImageFile(file);
    }
  });

  elements.input.addEventListener("input", () => {
    state.inputText = elements.input.value;
    queueRender();
    schedulePersist();
  });

  // ---------------------------------------------------------------- 导入 / 导出
  $("importMdBtn").addEventListener("click", () => $("markdownFile").click());
  $("markdownFile").addEventListener("change", async (event) => {
    const file = event.target.files && event.target.files[0];
    if (!file) return;
    try {
      const text = await file.text();
      setInput(text);
      toast(`已导入 ${file.name}`);
    } catch (_) {
      toast("Markdown 文件读取失败");
    }
    event.target.value = "";
  });

  function exportMarkdown() {
    const content = processImages(state.inputText);
    const blob = new Blob([content], { type: "text/markdown;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = (articleTitle() || "公众号文章") + ".md";
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
    toast("已导出 Markdown（图片已内嵌）");
  }
  $("exportMdBtn").addEventListener("click", exportMarkdown);

  $("importQuantBtn").addEventListener("click", async () => {
    const button = $("importQuantBtn");
    button.disabled = true;
    const original = button.textContent;
    button.textContent = "正在导入…";
    try {
      const response = await fetch("../api/quant?format=markdown", { headers: { Accept: "text/markdown" } });
      const text = await response.text();
      if (!response.ok || !text.trim() || text.trimStart().startsWith("<")) throw new Error("unavailable");
      setInput(text);
      toast("已导入今日量化日报 Markdown");
    } catch (_) {
      toast("当前环境没有可用的量化日报接口，请使用 server.py 启动");
    } finally {
      button.disabled = false;
      button.textContent = original;
    }
  });

  function articleTitle() {
    const match = state.inputText.match(/^#\s+(.+)$/m);
    return match ? match[1].trim() : "";
  }

  // ---------------------------------------------------------------- 复制与下载
  function fallbackCopy(html) {
    const container = document.createElement("div");
    container.contentEditable = "true";
    container.style.position = "fixed";
    container.style.left = "-9999px";
    container.style.top = "0";
    container.innerHTML = html;
    document.body.appendChild(container);
    const range = document.createRange();
    range.selectNodeContents(container);
    const selection = window.getSelection();
    selection.removeAllRanges();
    selection.addRange(range);
    let ok = false;
    try { ok = document.execCommand("copy"); } catch (_) { ok = false; }
    selection.removeAllRanges();
    container.remove();
    return ok;
  }

  async function copyHtml() {
    if (!state.outputHtml) {
      toast("请先输入内容");
      return;
    }
    const plain = elements.preview.innerText || state.inputText;
    try {
      if (navigator.clipboard && window.ClipboardItem && window.isSecureContext) {
        const item = new ClipboardItem({
          "text/html": new Blob([state.outputHtml], { type: "text/html" }),
          "text/plain": new Blob([plain], { type: "text/plain" }),
        });
        await navigator.clipboard.write([item]);
      } else if (!fallbackCopy(state.outputHtml)) {
        throw new Error("copy failed");
      }
      toast("已复制排版 HTML，可直接粘贴到公众号后台", 3600);
    } catch (_) {
      if (fallbackCopy(state.outputHtml)) toast("已复制排版 HTML");
      else toast("复制失败，请检查浏览器剪贴板权限");
    }
  }
  $("copyHtmlBtn").addEventListener("click", copyHtml);
  $("copyHtmlTop").addEventListener("click", copyHtml);

  // ---------------------------------------------------------------- AI 排版
  function updateAiButton() {
    const button = $("aiFormatBtn");
    if (!button || state.aiRunning) return;
    button.textContent = "✦ AI 一键排版";
  }

  function updateAiProviderFields() {
    const provider = $("aiProvider").value;
    const defaults = AI_DEFAULTS[provider];
    const isDeepseek = provider === "deepseek";
    $("aiBaseUrlField").hidden = isDeepseek;
    $("aiApiKeyField").hidden = isDeepseek;
    $("aiConfigNote").textContent = defaults.note;
    if (!isDeepseek) {
      if (!$("aiBaseUrl").value.trim() || Object.values(AI_DEFAULTS).some((item) => item.baseUrl === $("aiBaseUrl").value.trim())) {
        $("aiBaseUrl").value = defaults.baseUrl;
      }
      if (!$("aiModel").value.trim() || Object.values(AI_DEFAULTS).some((item) => item.model === $("aiModel").value.trim())) {
        $("aiModel").value = defaults.model;
      }
      $("aiModel").placeholder = defaults.model;
    } else {
      $("aiModel").value = state.ai.model || defaults.model;
      $("aiModel").placeholder = defaults.model;
    }
  }

  function openAiModal() {
    $("aiProvider").value = state.ai.provider || "deepseek";
    $("aiBaseUrl").value = state.ai.baseUrl || "";
    $("aiApiKey").value = state.ai.apiKey || "";
    $("aiModel").value = state.ai.model || AI_DEFAULTS[$("aiProvider").value].model;
    updateAiProviderFields();
    $("aiModal").hidden = false;
    setTimeout(() => $("aiProvider").focus(), 0);
  }

  function saveAiConfig() {
    const provider = $("aiProvider").value;
    state.ai = {
      provider,
      baseUrl: provider === "deepseek" ? "" : $("aiBaseUrl").value.trim(),
      apiKey: provider === "deepseek" ? "" : $("aiApiKey").value.trim(),
      model: $("aiModel").value.trim() || AI_DEFAULTS[provider].model,
    };
    try { saveJSON(STORAGE.ai, state.ai); } catch (_) { /* ignore */ }
    $("aiModal").hidden = true;
    toast("AI 排版配置已保存到本机");
  }

  $("aiConfigBtn").addEventListener("click", openAiModal);
  $("saveAiConfig").addEventListener("click", saveAiConfig);
  $("aiProvider").addEventListener("change", () => {
    const provider = $("aiProvider").value;
    $("aiBaseUrl").value = AI_DEFAULTS[provider].baseUrl;
    $("aiModel").value = AI_DEFAULTS[provider].model;
    $("aiApiKey").value = "";
    updateAiProviderFields();
  });
  $("clearAiConfig").addEventListener("click", () => {
    state.ai = { provider: "deepseek", baseUrl: "", apiKey: "", model: "deepseek-chat" };
    localStorage.removeItem(STORAGE.ai);
    $("aiProvider").value = "deepseek";
    $("aiBaseUrl").value = "";
    $("aiApiKey").value = "";
    $("aiModel").value = "deepseek-chat";
    updateAiProviderFields();
    toast("已清除本机 AI 配置");
  });

  function buildAiEndpoint(provider, baseUrl) {
    const clean = (baseUrl || "").trim().replace(/\/+$/, "");
    let parsed;
    try { parsed = new URL(clean); } catch (_) { parsed = null; }
    const officialRoot = parsed && (parsed.pathname === "" || parsed.pathname === "/");
    if (provider === "anthropic") {
      if (clean.endsWith("/messages")) return clean;
      if (parsed && parsed.hostname === "api.anthropic.com" && officialRoot) {
        return `${clean}/v1/messages`;
      }
      return `${clean}/messages`;
    }
    if (clean.endsWith("/chat/completions")) return clean;
    if (provider === "deepseek") return `${clean}/v1/chat/completions`;
    if (provider === "openai" && parsed && parsed.hostname === "api.openai.com" && officialRoot) {
      return `${clean}/v1/chat/completions`;
    }
    return `${clean}/chat/completions`;
  }

  function normalizedModelName(model) {
    return String(model || "").trim().toLowerCase().split("/").pop();
  }

  function isOpenAiReasoningModel(model) {
    const normalized = normalizedModelName(model);
    return normalized.startsWith("o1") || normalized.startsWith("o3")
      || normalized.startsWith("o4-mini")
      || (normalized.startsWith("gpt-5") && !normalized.startsWith("gpt-5-chat"));
  }

  function anthropicMaxTokens(model) {
    const normalized = normalizedModelName(model).replace(/\./g, "-");
    if ([
      "claude-opus-4-7", "claude-4-7-opus", "claude-sonnet-4-6",
      "claude-opus-4-6", "claude-sonnet-4-5", "claude-opus-4-5",
      "claude-haiku-4-5", "claude-sonnet-4-",
    ].some((name) => normalized.includes(name))) return 64000;
    if (normalized.includes("claude-opus-4-")) return 32000;
    if (normalized.includes("claude-3-5") || normalized.includes("claude-3-7")) return 8192;
    if (normalized.includes("claude-3-") || normalized.includes("claude-2")) return 4096;
    return 8192;
  }

  const TRUNCATION_ERROR = "内容超出模型单次输出上限，已保留原文，请分段排版或更换更大输出上限的模型";

  function throwIfAiStreamError(payload, provider) {
    if (!payload || typeof payload !== "object") return;
    if (provider === "anthropic") {
      if (payload.type === "error") {
        const message = payload.error && payload.error.message;
        throw new Error(message || "模型服务返回错误");
      }
      if (payload.type === "message_delta" && payload.delta
          && payload.delta.stop_reason === "max_tokens") {
        throw new Error(TRUNCATION_ERROR);
      }
      if (payload.stop_reason === "max_tokens") throw new Error(TRUNCATION_ERROR);
      return;
    }
    const choice = payload.choices && payload.choices[0];
    if (choice && choice.finish_reason === "length") throw new Error(TRUNCATION_ERROR);
    if (choice && choice.finish_reason === "error") {
      throw new Error("模型生成过程中断，已保留原文，请重试");
    }
  }

  function extractDelta(payload, provider) {
    if (!payload || typeof payload !== "object") return "";
    throwIfAiStreamError(payload, provider);
    if (provider === "anthropic") {
      if (payload.type === "content_block_delta" && payload.delta) return payload.delta.text || "";
      if (payload.type === "message_stop") return "";
      if (Array.isArray(payload.content)) {
        return payload.content
          .filter((block) => block && block.type === "text" && typeof block.text === "string")
          .map((block) => block.text).join("");
      }
      return "";
    }
    const choice = payload.choices && payload.choices[0];
    if (!choice) return "";
    if (choice.delta) {
      const content = choice.delta.content;
      if (typeof content === "string") return content;
      if (Array.isArray(content)) return content.map((part) => part.text || "").join("");
    }
    if (typeof choice.text === "string") return choice.text;
    return "";
  }

  async function readAiStream(response, provider, onText) {
    const contentType = response.headers.get("content-type") || "";
    if (contentType.includes("application/json")) {
      const payload = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(payload.error || payload.message || `AI 服务返回 ${response.status}`);
      if (typeof payload.markdown === "string") {
        onText(payload.markdown);
        return payload.markdown;
      }
      const text = extractDelta(payload, provider) || (payload.choices && payload.choices[0]
        && payload.choices[0].message && payload.choices[0].message.content) || "";
      onText(text);
      return text;
    }
    if (!response.ok) {
      const text = await response.text().catch(() => "");
      throw new Error(text.slice(0, 180) || `AI 服务返回 ${response.status}`);
    }
    if (!response.body) {
      const text = await response.text();
      onText(text);
      return text;
    }
    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    let collected = "";
    let sawSse = false;
    let done = false;
    const processLine = (line) => {
      const trimmed = line.trim();
      if (!trimmed.startsWith("data:")) return;
      sawSse = true;
      const data = trimmed.slice(5).trim();
      if (!data || data === "[DONE]") return;
      let payload;
      try { payload = JSON.parse(data); } catch (_) { return; }
      if (payload.error) {
        const message = typeof payload.error === "string" ? payload.error : payload.error.message;
        throw new Error(message || "AI 流式响应出错");
      }
      const delta = extractDelta(payload, provider);
      if (delta) {
        collected += delta;
        onText(collected);
      }
    };
    while (!done) {
      const chunk = await reader.read();
      done = chunk.done;
      buffer += decoder.decode(chunk.value || new Uint8Array(), { stream: !done });
      const lines = buffer.split(/\r?\n/);
      buffer = lines.pop() || "";
      for (const line of lines) processLine(line);
    }
    buffer += decoder.decode();
    if (buffer.trim()) {
      for (const line of buffer.split(/\r?\n/)) processLine(line);
    }
    if (!collected && !sawSse && buffer.trim()) {
      // 兼容个别不返回 SSE、直接输出纯文本的本地兼容服务。
      let payload;
      try { payload = JSON.parse(buffer); } catch (_) {
        collected = buffer;
        onText(collected);
        return collected;
      }
      const text = extractDelta(payload, provider);
      if (text) { collected += text; onText(collected); }
    }
    return collected;
  }

  function directAiRequest(config, markdown, signal) {
    const provider = config.provider;
    const endpoint = buildAiEndpoint(provider, config.baseUrl || AI_DEFAULTS[provider].baseUrl);
    const headers = { "Content-Type": "application/json" };
    let payload;
    if (provider === "anthropic") {
      headers["x-api-key"] = config.apiKey;
      headers["anthropic-version"] = "2023-06-01";
      headers["anthropic-dangerous-direct-browser-access"] = "true";
      payload = {
        model: config.model,
        max_tokens: anthropicMaxTokens(config.model),
        system: AI_SYSTEM_PROMPT,
        messages: [{ role: "user", content: markdown }],
        stream: true,
      };
      const normalizedModel = normalizedModelName(config.model).replace(/\./g, "-");
      if (!normalizedModel.includes("claude-opus-4-7")
          && !normalizedModel.includes("claude-4-7-opus")) {
        payload.temperature = 0.3;
      }
    } else {
      headers.Authorization = `Bearer ${config.apiKey}`;
      if (provider === "openrouter") {
        headers["HTTP-Referer"] = location.origin;
        headers["X-Title"] = "Bazhua AI WeChat Formatter";
      }
      const systemRole = provider === "openai" && isOpenAiReasoningModel(config.model)
        ? "developer" : "system";
      payload = {
        model: config.model,
        messages: [
          { role: systemRole, content: AI_SYSTEM_PROMPT },
          { role: "user", content: markdown },
        ],
        stream: true,
      };
      const samplingModel = normalizedModelName(config.model).replace(/\./g, "-");
      const samplingDisabled = samplingModel.includes("claude-opus-4-7")
        || samplingModel.includes("claude-4-7-opus");
      if (!isOpenAiReasoningModel(config.model) && !samplingDisabled) {
        payload.temperature = 0.3;
      }
    }
    return fetch(endpoint, { method: "POST", headers, body: JSON.stringify(payload), signal });
  }

  function unwrapMarkdown(text) {
    const value = String(text || "").trim();
    const match = value.match(/^```(?:markdown|md)?\s*\n([\s\S]*?)\n```$/i);
    return match ? match[1].trim() : value;
  }

  function codeBlocks(text) {
    const pattern = /(`{3,}|~{3,})([^\n]*)\n([\s\S]*?)\n\1/g;
    return Array.from(String(text || "").matchAll(pattern), (match) => [
      match[2].trim(), match[3],
    ]);
  }

  function decodeEntities(text) {
    const textarea = document.createElement("textarea");
    textarea.innerHTML = text;
    return textarea.value;
  }

  function canonicalText(text) {
    // 保留文字序列；AI 添加的标题、列表、强调、引用、表格等标记会被归一化。
    let value = decodeEntities(String(text || "").replace(/\r\n?/g, "\n"));
    value = value.replace(/(`{3,}|~{3,})[^\n]*\n[\s\S]*?\n\1/g, "\n");
    value = value.replace(/!\[([^\]]*)\]\([^)]*\)/g, "$1");
    value = value.replace(/(?<!!)\[([^\]]*)\([^)]*\)/g, "$1");
    value = value.replace(/<[^>]+>/g, "");
    value = value.replace(/^[ \t]*(?:#{1,6}\s+|>\s?|(?:[-+*]|\d+[.)])\s+)/gm, "");
    value = value.replace(/^[ \t]*(?:---+|___+|\*\*\*+)[ \t]*$/gm, "");
    value = value.replace(
      /^[ \t]*\|?[ \t]*:?-{3,}:?[ \t]*(?:\|[ \t]*:?-{3,}:?[ \t]*)+\|?[ \t]*$/gm,
      "",
    );
    value = value.replace(/(\*\*|__|~~|==|`)([\s\S]*?)\1/g, "$2");
    value = value.replace(/(^|[^\w*])([*_])([\s\S]*?)\2(?![\w*])/g, "$1$3");
    value = value.replace(/\^([^^\n]+)\^/g, "$1");
    value = value.replace(/~([^~\s][^~]*[^~\s])~/g, "$1");
    return value.replace(/\|/g, " ").replace(/\s+/g, "");
  }

  function validatePreserved(source, result) {
    const output = unwrapMarkdown(result);
    if (!output) throw new Error("AI 返回了空内容，已保留原文");
    if (output.length > Math.max(source.length * 3, source.length + 4000)) {
      throw new Error("AI 输出异常膨胀，已保留原文");
    }
    const imagePattern = /!\[[^\]]*\]\(([^)]+)\)/g;
    const linkPattern = /(?<!!)\[[^\]]*\]\(([^)]+)\)/g;
    const collect = (pattern) => Array.from(source.matchAll(pattern), (match) => match[1]);
    const outputImages = collect(imagePattern);
    const outputLinks = collect(linkPattern);
    const check = (label, items, outputItems) => {
      if (items.length && items.some((item) => !outputItems.includes(item))) {
        throw new Error(`AI 输出缺少原文${label}，已保留原文`);
      }
    };
    check("图片", collect(imagePattern), outputImages);
    check("链接", collect(linkPattern), outputLinks);
    const sourceBlocks = codeBlocks(source);
    const outputBlocks = codeBlocks(output);
    if (JSON.stringify(sourceBlocks) !== JSON.stringify(outputBlocks)) {
      throw new Error("AI 输出改变了代码块，已保留原文");
    }
    if (canonicalText(source) !== canonicalText(output)) {
      throw new Error("AI 输出改写了原文文字，已保留原文");
    }
    return output;
  }

  async function requestServerAi(markdown, signal) {
    const body = {
      markdown,
      provider_type: state.ai.provider,
      model: state.ai.model,
    };
    if (state.ai.provider !== "deepseek") {
      body.api_key = state.ai.apiKey;
      body.base_url = state.ai.baseUrl;
    }
    const response = await fetch("../api/wechat-format/ai", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
      signal,
    });
    return readAiStream(response, state.ai.provider, (text) => {
      elements.input.value = text;
    });
  }

  async function runAiFormat() {
    if (state.aiRunning) {
      if (state.aiAbort) state.aiAbort.abort();
      return;
    }
    const source = state.inputText;
    if (!source.trim()) {
      toast("请先输入 Markdown 内容");
      return;
    }
    if (isStaticHosted && state.ai.provider === "deepseek") {
      toast("静态托管没有 AI 后端，请配置 OpenRouter / OpenAI / Anthropic，或改用 server.py", 4800);
      openAiModal();
      return;
    }
    if (source.length > 15000) {
      toast("AI 排版最多支持 15000 字符，请拆分文章后重试", 4000);
      return;
    }
    if (state.ai.provider !== "deepseek" && !state.ai.apiKey) {
      openAiModal();
      toast("请先填写 API Key");
      return;
    }
    state.aiRunning = true;
    state.aiAbort = new AbortController();
    const button = $("aiFormatBtn");
    button.textContent = "停止排版";
    button.classList.add("is-running");
    elements.saveState.textContent = "AI 正在整理结构…";
    let collected = "";
    const onText = (text) => {
      collected = text;
      elements.input.value = text;
    };
    try {
      if (state.ai.provider !== "deepseek") {
        try {
          const response = await directAiRequest(state.ai, source, state.aiAbort.signal);
          collected = await readAiStream(response, state.ai.provider, onText);
        } catch (error) {
          if (error.name === "AbortError") throw error;
          const isNetwork = error instanceof TypeError;
          if (!isNetwork) throw error;
          elements.saveState.textContent = "浏览器直连受限，正在经本站转发…";
          collected = await requestServerAi(source, state.aiAbort.signal);
        }
      } else {
        const response = await fetch("../api/wechat-format/ai", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ markdown: source, provider_type: "deepseek", model: state.ai.model || "deepseek-chat" }),
          signal: state.aiAbort.signal,
        });
        collected = await readAiStream(response, "deepseek", onText);
      }
      const validated = validatePreserved(source, collected);
      setInput(validated);
      toast("AI 排版完成，原文内容已保留");
    } catch (error) {
      elements.input.value = source;
      if (error.name === "AbortError") {
        toast("已停止 AI 排版，原文已恢复");
      } else {
        let message = error.message || "AI 排版失败";
        if (isStaticHosted) {
          message = "浏览器直连失败，且静态托管没有服务端兜底。请检查服务商 CORS，或改用 server.py 启动。" +
            (message ? `（${message.slice(0, 100)}）` : "");
        }
        toast(message, 5200);
        if (/DEEPSEEK_API_KEY|未配置/.test(message)) openAiModal();
      }
    } finally {
      state.aiRunning = false;
      state.aiAbort = null;
      button.classList.remove("is-running");
      updateAiButton();
      elements.saveState.textContent = "已自动保存";
      queueRender();
      schedulePersist();
    }
  }
  $("aiFormatBtn").addEventListener("click", runAiFormat);

  function localFormatFallback(markdown) {
    const lines = String(markdown || "").replace(/\r\n?/g, "\n").split("\n");
    const out = [];
    let fence = false;
    let previous = 0;
    lines.forEach((raw) => {
      const line = raw.replace(/\s+$/, "");
      if (/^\s*```/.test(line)) {
        fence = !fence;
        if (out.length && out[out.length - 1] !== "") out.push("");
        out.push(line);
        return;
      }
      if (fence) { out.push(raw); return; }
      const heading = line.match(/^(#{1,6})\s+(.+)$/);
      if (heading) {
        let level = heading[1].length;
        if (previous && level > previous + 1) level = previous + 1;
        previous = level;
        if (out.length && out[out.length - 1] !== "") out.push("");
        out.push(`${"#".repeat(level)} ${heading[2]}`, "");
        return;
      }
      if (!line.trim()) {
        if (out.length && out[out.length - 1] !== "") out.push("");
        return;
      }
      if (/^(?:---+|___+|\*\*\*+)\s*$/.test(line) || /^(?:[-*+]\s+|\d+\.\s+|>\s?)/.test(line)) {
        if (out.length && out[out.length - 1] !== "") out.push("");
      }
      out.push(line);
    });
    return out.join("\n").replace(/\n{3,}/g, "\n\n").trim() + "\n";
  }

  $("localFormatBtn").addEventListener("click", async () => {
    const source = state.inputText;
    if (!source.trim()) return toast("请先输入 Markdown 内容");
    try {
      const response = await fetch("../api/wechat-format/local", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ markdown: source }),
      });
      const data = await response.json();
      if (!response.ok || typeof data.markdown !== "string") throw new Error("fallback");
      setInput(data.markdown);
    } catch (_) {
      setInput(localFormatFallback(source));
    }
    toast("已完成本地结构整理（未改写文字）");
  });

  // ---------------------------------------------------------------- 预览与滚动同步
  document.querySelectorAll("[data-preview-width]").forEach((button) => {
    button.addEventListener("click", () => {
      document.querySelectorAll("[data-preview-width]").forEach((item) => {
        item.classList.toggle("is-active", item === button);
      });
      const full = button.dataset.previewWidth === "full";
      state.previewWidth = full ? "full" : "375";
      elements.phone.classList.toggle("is-full", full);
    });
  });

  let editorScrolling = false;
  let previewScrolling = false;
  elements.input.addEventListener("scroll", () => {
    if (!elements.syncScroll.checked || previewScrolling) return;
    editorScrolling = true;
    const max = elements.input.scrollHeight - elements.input.clientHeight;
    const ratio = max > 0 ? elements.input.scrollTop / max : 0;
    const target = elements.previewScroll.scrollHeight - elements.previewScroll.clientHeight;
    elements.previewScroll.scrollTop = ratio * Math.max(0, target);
    requestAnimationFrame(() => { editorScrolling = false; });
  });
  elements.previewScroll.addEventListener("scroll", () => {
    if (!elements.syncScroll.checked || editorScrolling) return;
    previewScrolling = true;
    const max = elements.previewScroll.scrollHeight - elements.previewScroll.clientHeight;
    const ratio = max > 0 ? elements.previewScroll.scrollTop / max : 0;
    const target = elements.input.scrollHeight - elements.input.clientHeight;
    elements.input.scrollTop = ratio * Math.max(0, target);
    requestAnimationFrame(() => { previewScrolling = false; });
  });

  // ---------------------------------------------------------------- 草稿同步
  function openSyncModal() {
    if (!state.outputHtml) return toast("请先输入并生成排版内容");
    if (isStaticHosted) {
      return toast("静态托管没有微信同步后端，请使用 python3 server.py 启动", 4200);
    }
    $("wechatTitle").value = articleTitle() || "未命名文章";
    $("wechatAppId").value = state.wechat.appId || "";
    $("wechatAppSecret").value = state.wechat.appSecret || "";
    $("wechatAuthor").value = state.wechat.author || "";
    $("wechatDigest").value = "";
    $("wechatCover").value = "";
    state.coverDataUrl = "";
    updateCoverPreview("");
    setSyncStatus("同步前会先上传正文图片并替换为微信图床地址。");
    $("ipResult").hidden = true;
    $("syncModal").hidden = false;
  }

  function currentWechatConfig() {
    return {
      appId: $("wechatAppId").value.trim(),
      appSecret: $("wechatAppSecret").value.trim(),
      author: $("wechatAuthor").value.trim(),
    };
  }

  function saveWechatConfig(showMessage) {
    state.wechat = currentWechatConfig();
    try { saveJSON(STORAGE.wechat, state.wechat); } catch (_) { /* ignore */ }
    if (showMessage) toast("公众号配置已保存到本机");
  }

  function setSyncStatus(message, type) {
    const node = $("syncStatus");
    node.textContent = message;
    node.classList.toggle("is-error", type === "error");
    node.classList.toggle("is-success", type === "success");
  }

  function updateCoverPreview(src) {
    const preview = $("coverPreview");
    preview.textContent = src ? "" : "默认封面";
    preview.style.backgroundImage = src ? `url("${String(src).replace(/"/g, "")}")` : "";
  }

  $("syncWechatBtn").addEventListener("click", openSyncModal);
  $("saveWechatConfig").addEventListener("click", () => saveWechatConfig(true));
  $("wechatCover").addEventListener("input", (event) => {
    state.coverDataUrl = "";
    updateCoverPreview(event.target.value.trim());
  });
  $("uploadCoverBtn").addEventListener("click", () => $("coverFile").click());
  $("coverFile").addEventListener("change", async (event) => {
    const file = event.target.files && event.target.files[0];
    if (!file) return;
    try {
      state.coverDataUrl = await compressImage(file);
      $("wechatCover").value = "";
      updateCoverPreview(state.coverDataUrl);
    } catch (error) {
      toast(error.message || "封面读取失败");
    }
    event.target.value = "";
  });

  document.querySelectorAll("[data-sync-tab]").forEach((button) => {
    button.addEventListener("click", () => {
      const tab = button.dataset.syncTab;
      document.querySelectorAll("[data-sync-tab]").forEach((item) => {
        item.classList.toggle("is-active", item === button);
      });
      document.querySelectorAll("[data-sync-panel]").forEach((panel) => {
        panel.hidden = panel.dataset.syncPanel !== tab;
      });
    });
  });

  async function postWechat(path, body) {
    const response = await fetch(path, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    const text = await response.text();
    let data;
    try { data = JSON.parse(text); } catch (_) {
      throw new Error(response.ok ? "服务器响应格式错误" : `服务器错误 (${response.status})`);
    }
    if (!response.ok && !data.error && !data.message) {
      throw new Error(`服务器错误 (${response.status})`);
    }
    return data;
  }

  async function diagnoseIp() {
    const config = currentWechatConfig();
    if (!config.appId || !config.appSecret) {
      toast("请先填写 AppID 与 AppSecret");
      return;
    }
    saveWechatConfig(false);
    const button = $("diagnoseIpBtn");
    button.disabled = true;
    button.textContent = "诊断中…";
    $("ipResult").hidden = false;
    $("ipResult").textContent = "正在请求微信授权接口…";
    try {
      const data = await postWechat("../api/wechat/ip-diagnostic", { config });
      let message = data.message || "诊断完成";
      if (data.detectedIp) message += `\n出口 IP：${data.detectedIp}`;
      if (data.details) message += `\n${data.details}`;
      $("ipResult").textContent = message;
    } catch (error) {
      $("ipResult").textContent = error.message || "诊断请求失败";
    } finally {
      button.disabled = false;
      button.textContent = "诊断出口 IP";
    }
  }
  $("diagnoseIpBtn").addEventListener("click", diagnoseIp);

  async function syncDraft() {
    const config = currentWechatConfig();
    if (!config.appId || !config.appSecret) {
      document.querySelector('[data-sync-tab="config"]').click();
      toast("请先完成公众号配置");
      return;
    }
    saveWechatConfig(false);
    const button = $("confirmSyncBtn");
    button.disabled = true;
    button.textContent = "正在同步…";
    setSyncStatus("① 正在获取微信 access_token…");
    const timers = [
      setTimeout(() => setSyncStatus("② 正在转存正文图片到微信图床…"), 1300),
      setTimeout(() => setSyncStatus("③ 正在上传封面并创建草稿…"), 3600),
    ];
    try {
      const cover = state.coverDataUrl || $("wechatCover").value.trim();
      const data = await postWechat("../api/wechat/sync", {
        html: state.outputHtml,
        markdown: state.inputText,
        title: $("wechatTitle").value.trim() || articleTitle() || "未命名文章",
        digest: $("wechatDigest").value.trim(),
        config,
        coverImage: cover,
      });
      if (data.success) {
        let message = `草稿创建成功\nmedia_id：${data.mediaId || "已返回"}`;
        if (data.warnings && data.warnings.length) message += `\n${data.warnings.join("\n")}`;
        setSyncStatus(message, "success");
        toast("已同步到公众号草稿箱");
      } else {
        let message = `${data.error || "同步失败"}${data.details ? `：${data.details}` : ""}`;
        if (data.detectedIp) {
          message += `\n请将出口 IP ${data.detectedIp} 加入微信后台白名单`;
          $("ipResult").hidden = false;
          $("ipResult").textContent = `出口 IP：${data.detectedIp}`;
        }
        setSyncStatus(message, "error");
      }
    } catch (error) {
      setSyncStatus(error.message || "同步请求失败", "error");
    } finally {
      timers.forEach(clearTimeout);
      button.disabled = false;
      button.textContent = "创建公众号草稿";
    }
  }
  $("confirmSyncBtn").addEventListener("click", syncDraft);

  // ---------------------------------------------------------------- 通用交互
  document.querySelectorAll("[data-close-modal]").forEach((button) => {
    button.addEventListener("click", () => {
      const id = button.dataset.closeModal;
      if (id) $(id).hidden = true;
      else button.closest(".wf-modal-backdrop").hidden = true;
    });
  });
  document.querySelectorAll(".wf-modal-backdrop").forEach((backdrop) => {
    backdrop.addEventListener("mousedown", (event) => {
      if (event.target === backdrop) backdrop.hidden = true;
    });
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") {
      document.querySelectorAll(".wf-modal-backdrop").forEach((node) => { node.hidden = true; });
    }
    if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "s") {
      event.preventDefault();
      persist();
      toast("已保存到本机浏览器");
    }
  });
  elements.input.addEventListener("keydown", (event) => {
    if (!(event.ctrlKey || event.metaKey)) return;
    const key = event.key.toLowerCase();
    if (key === "b") { event.preventDefault(); applyMarkdown("bold"); }
    if (key === "i") { event.preventDefault(); applyMarkdown("italic"); }
    if (key === "k") { event.preventDefault(); applyMarkdown("link"); }
  });

  document.querySelectorAll("[data-mobile-pane]").forEach((button) => {
    button.addEventListener("click", () => {
      const pane = button.dataset.mobilePane;
      document.querySelectorAll("[data-mobile-pane]").forEach((item) => {
        const active = item === button;
        item.classList.toggle("is-active", active);
        item.setAttribute("aria-selected", active ? "true" : "false");
      });
      document.querySelectorAll("[data-pane]").forEach((panel) => {
        panel.classList.toggle("is-mobile-active", panel.dataset.pane === pane);
      });
      if (pane === "preview") queueRender();
    });
  });

  function initTheme() {
    const saved = localStorage.getItem(STORAGE.theme);
    const dark = saved ? saved === "dark" : window.matchMedia("(prefers-color-scheme: dark)").matches;
    document.documentElement.classList.toggle("dark", dark);
  }
  $("themeToggle").addEventListener("click", () => {
    const dark = !document.documentElement.classList.contains("dark");
    document.documentElement.classList.toggle("dark", dark);
    localStorage.setItem(STORAGE.theme, dark ? "dark" : "light");
  });

  initTheme();
  bindTweakControls();
  syncTweakControls();
  renderCategories();
  renderTemplates();
  render();
  updateAiButton();
})();
