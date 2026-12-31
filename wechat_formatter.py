#!/usr/bin/env python3
"""WeChat Formatter 集成后端：AI Markdown 排版 + 微信公众号草稿同步。

前端模板引擎来自 mspringjade/wechat-formatter（AGPL-3.0，源码与构建方式
见 ``vendor/wechat-formatter/``）。本模块用 Python 标准库实现两件服务端工作：

1. ``/api/wechat-format/ai`` 的模型代理。默认复用本仓库 ``DEEPSEEK_API_KEY``；
   也兼容调用方浏览器保存的 OpenRouter / OpenAI / Anthropic 配置。
2. ``/api/wechat/sync`` 与 ``/api/wechat/ip-diagnostic``。AppSecret 只在
   请求内存中使用，不落盘、不写日志、不回显。

安全边界：用户自定义模型地址只允许公网 HTTPS；远程图片转存限制协议、
重定向、大小与内网地址。微信接口错误会尽量提取 40164 的出口 IP。
"""
from __future__ import annotations

import base64
import binascii
import html
import ipaddress
import json
import os
import re
import shutil
import socket
import subprocess
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent
MAX_AI_INPUT_LENGTH = 15000
WECHAT_API_BASE = "https://api.weixin.qq.com/cgi-bin"
MAX_SYNC_IMAGES = 20
MAX_IMAGE_BYTES = 10 * 1024 * 1024
MAX_WECHAT_IMAGE_BYTES = 1024 * 1024
DEFAULT_COVER_PATH = ROOT / "wechat-formatter" / "default-cover.png"

AI_FORMAT_SYSTEM_PROMPT = """你是一个微信公众号 Markdown 排版专家。你的任务是优化用户提供的 Markdown 文本的**排版结构**，使其更适合微信公众号阅读体验。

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
5. **只输出最终的 Markdown 文本**，不要输出解释、注释或任何多余内容。不要用代码块包裹整个输出。"""

AI_PROVIDERS = ("deepseek", "openrouter", "openai", "anthropic")
OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"


class WeChatFormatterError(RuntimeError):
    """可安全回给前端的业务错误。"""

    def __init__(self, message: str, status: int = 400, code: str = "bad_request"):
        super().__init__(message)
        self.message = message
        self.status = status
        self.code = code


class WeChatApiError(RuntimeError):
    def __init__(
        self,
        message: str,
        errcode: int = 0,
        detected_ip: str = "",
        raw_message: str = "",
    ):
        super().__init__(message)
        self.errcode = int(errcode or 0)
        self.detected_ip = detected_ip
        self.raw_message = raw_message or message


# ---------------------------------------------------------------- AI 排版
def _env(name: str) -> str:
    return (os.environ.get(name) or "").strip()


def _join_endpoint(base_url: str, suffix: str) -> str:
    base = base_url.strip().rstrip("/")
    if base.endswith(suffix):
        return base
    return f"{base}/{suffix.lstrip('/')}"


def build_ai_endpoint(provider: str, base_url: str) -> str:
    provider = provider if provider in AI_PROVIDERS else "deepseek"
    clean_base = base_url.strip().rstrip("/")
    parsed = urllib.parse.urlparse(clean_base)
    official_root = parsed.path in ("", "/")
    if provider == "anthropic":
        if clean_base.endswith("/messages"):
            return clean_base
        if parsed.hostname == "api.anthropic.com" and official_root:
            return _join_endpoint(clean_base, "v1/messages")
        return _join_endpoint(clean_base, "messages")
    if clean_base.endswith("/chat/completions"):
        return clean_base
    if provider == "deepseek" and official_root:
        return _join_endpoint(clean_base, "v1/chat/completions")
    if provider == "openai" and parsed.hostname == "api.openai.com" and official_root:
        return _join_endpoint(clean_base, "v1/chat/completions")
    return _join_endpoint(clean_base, "chat/completions")


def _validate_public_https_url(url: str, *, allow_private: bool = False) -> str:
    """校验远程 URL，避免把服务端代理变成 SSRF 跳板。"""
    try:
        parsed = urllib.parse.urlparse(url)
    except ValueError as error:
        raise WeChatFormatterError("API 地址格式无效", 400, "invalid_url") from error
    if parsed.scheme != "https":
        raise WeChatFormatterError("API 地址必须使用 HTTPS", 400, "invalid_url")
    if not parsed.hostname or parsed.username or parsed.password:
        raise WeChatFormatterError("API 地址无效", 400, "invalid_url")
    if parsed.port not in (None, 443):
        raise WeChatFormatterError("API 地址端口无效", 400, "invalid_url")
    if parsed.fragment:
        raise WeChatFormatterError("API 地址不能包含片段", 400, "invalid_url")
    host = parsed.hostname.rstrip(".").lower()
    if host in {"localhost", "localhost.localdomain"} or host.endswith(".local"):
        if not allow_private:
            raise WeChatFormatterError("API 地址不能指向本机或内网", 400, "unsafe_url")
    if not allow_private:
        try:
            infos = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
            addresses = {item[4][0] for item in infos}
            if not addresses:
                raise OSError("no address")
            for address in addresses:
                ip = ipaddress.ip_address(address)
                if not ip.is_global:
                    raise WeChatFormatterError("API 地址不能指向本机或内网", 400, "unsafe_url")
        except WeChatFormatterError:
            raise
        except OSError as error:
            raise WeChatFormatterError("API 地址无法解析", 400, "invalid_url") from error
    return url.strip()


def resolve_ai_config(body: dict[str, Any]) -> dict[str, str]:
    """从请求体与环境变量解析模型配置，永不返回或记录密钥以外的多余字段。"""
    provider = str(body.get("provider_type") or body.get("provider") or "deepseek").strip().lower()
    if provider not in AI_PROVIDERS:
        provider = "deepseek"

    requested_model = str(body.get("model") or "").strip()
    requested_base = str(body.get("base_url") or "").strip()
    requested_key = str(body.get("api_key") or "").strip()

    if provider == "deepseek":
        api_key = _env("DEEPSEEK_API_KEY")
        base_url = _env("DEEPSEEK_API_BASE_URL") or _env("DEEPSEEK_SEARCH_BASE_URL") \
            or "https://api.deepseek.com"
        model = requested_model or _env("DEEPSEEK_MODEL") or "deepseek-chat"
        if not api_key:
            raise WeChatFormatterError(
                "服务端未配置 DEEPSEEK_API_KEY，可在 AI 设置中改用 OpenRouter / OpenAI / Anthropic。",
                503,
                "not_configured",
            )
        # 环境变量可指向本地假服务；用户不能借请求覆盖这个信任边界。
        if requested_base or requested_key:
            raise WeChatFormatterError(
                "DeepSeek 使用服务端配置，请勿在请求中提交 API Key 或自定义地址",
                400,
                "invalid_config",
            )
        if not base_url.startswith("https://") and not (
            _env("WECHAT_FORMATTER_ALLOW_INSECURE_AI") == "1"
            and base_url.startswith("http://")
        ):
            raise WeChatFormatterError("DeepSeek API 地址必须使用 HTTPS", 400, "invalid_url")
    else:
        if not requested_key:
            raise WeChatFormatterError("请先填写 API Key", 400, "missing_api_key")
        if not requested_model:
            raise WeChatFormatterError("请先填写 AI 模型名称", 400, "missing_model")
        api_key = requested_key
        model = requested_model
        if provider == "openrouter":
            base_url = requested_base or OPENROUTER_BASE_URL
        elif provider == "openai":
            base_url = requested_base or "https://api.openai.com/v1"
        else:
            base_url = requested_base or "https://api.anthropic.com/v1"
        if not requested_base and provider in ("openai", "anthropic"):
            pass  # 官方默认地址明确，允许留空。
        allow_private = _env("WECHAT_FORMATTER_ALLOW_PRIVATE_AI_URL") == "1"
        base_url = _validate_public_https_url(base_url, allow_private=allow_private)

    return {
        "provider": provider,
        "base_url": base_url,
        "api_key": api_key,
        "model": model,
        "endpoint": build_ai_endpoint(provider, base_url),
    }


def _normalized_model_name(model: str) -> str:
    return model.strip().lower().rsplit("/", 1)[-1]


def _is_openai_reasoning_model(model: str) -> bool:
    normalized = _normalized_model_name(model)
    return (
        normalized.startswith(("o1", "o3", "o4-mini"))
        or (normalized.startswith("gpt-5") and not normalized.startswith("gpt-5-chat"))
    )


def _anthropic_max_tokens(model: str) -> int:
    normalized = _normalized_model_name(model).replace(".", "-")
    if any(name in normalized for name in (
        "claude-opus-4-7", "claude-4-7-opus", "claude-sonnet-4-6",
        "claude-opus-4-6", "claude-sonnet-4-5", "claude-opus-4-5",
        "claude-haiku-4-5", "claude-sonnet-4-",
    )):
        return 64000
    if "claude-opus-4-" in normalized:
        return 32000
    if "claude-3-" in normalized or "claude-2" in normalized:
        return 4096 if not ("claude-3-5" in normalized or "claude-3-7" in normalized) else 8192
    return 8192


def _anthropic_sampling_disabled(model: str) -> bool:
    normalized = _normalized_model_name(model).replace(".", "-")
    return "claude-opus-4-7" in normalized or "claude-4-7-opus" in normalized


def build_ai_request(config: dict[str, str], markdown: str) -> tuple[bytes, dict[str, str]]:
    provider = config["provider"]
    if provider == "anthropic":
        payload = {
            "model": config["model"],
            "max_tokens": _anthropic_max_tokens(config["model"]),
            "system": AI_FORMAT_SYSTEM_PROMPT,
            "messages": [{"role": "user", "content": markdown}],
            "stream": True,
        }
        if not _anthropic_sampling_disabled(config["model"]):
            payload["temperature"] = 0.3
        headers = {
            "Content-Type": "application/json",
            "x-api-key": config["api_key"],
            "anthropic-version": "2023-06-01",
        }
    else:
        system_role = (
            "developer"
            if provider == "openai" and _is_openai_reasoning_model(config["model"])
            else "system"
        )
        payload = {
            "model": config["model"],
            "messages": [
                {"role": system_role, "content": AI_FORMAT_SYSTEM_PROMPT},
                {"role": "user", "content": markdown},
            ],
            "stream": True,
        }
        if not _is_openai_reasoning_model(config["model"]) \
                and not _anthropic_sampling_disabled(config["model"]):
            payload["temperature"] = 0.3
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {config['api_key']}",
        }
        if provider == "openrouter":
            headers["HTTP-Referer"] = "https://github.com/k-macao/002"
            headers["X-Title"] = "Bazhua AI WeChat Formatter"
    return json.dumps(payload, ensure_ascii=False).encode("utf-8"), headers


class _NoAiRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # 转发用户 Key 时不跟随重定向，避免公网入口 302 到内网或凭证跨域泄漏。
        raise WeChatFormatterError(
            "AI 地址发生重定向，请填写最终的直连 HTTPS 接口地址",
            400,
            "redirect_not_allowed",
        )


def open_ai_stream(config: dict[str, str], markdown: str, timeout: float = 60.0):
    """打开上游流式响应；调用方负责关闭。"""
    body, headers = build_ai_request(config, markdown)
    request = urllib.request.Request(
        config["endpoint"],
        data=body,
        headers=headers,
        method="POST",
    )
    opener = urllib.request.build_opener(_NoAiRedirectHandler())
    try:
        return opener.open(request, timeout=timeout)
    except urllib.error.HTTPError as error:
        raw = error.read(4096).decode("utf-8", "replace")
        message = _extract_upstream_error(raw) or f"AI 服务返回 {error.code}"
        status = 502 if error.code >= 500 else error.code
        raise WeChatFormatterError(message, status, "upstream_error") from error
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        raise WeChatFormatterError(
            "无法连接 AI 服务，请检查网络或 API 地址",
            502,
            "network_error",
        ) from error


def _extract_upstream_error(raw: str) -> str:
    try:
        payload = json.loads(raw)
    except ValueError:
        return raw.strip()[:200]
    if isinstance(payload, dict):
        error = payload.get("error")
        if isinstance(error, dict):
            return str(error.get("message") or error.get("code") or "")[:300]
        if isinstance(error, str):
            return error[:300]
        if isinstance(payload.get("message"), str):
            return payload["message"][:300]
    return ""


def unwrap_ai_markdown(text: str) -> str:
    """去掉模型偶尔包住整篇输出的代码围栏。"""
    value = (text or "").strip()
    match = re.fullmatch(r"```(?:markdown|md)?\s*\n(.*?)\n```", value, re.S | re.I)
    return match.group(1).strip() if match else value


_IMAGE_RE = re.compile(r"!\[[^\]]*\]\(([^)]+)\)")
_LINK_RE = re.compile(r"(?<!!)\[[^\]]*\]\(([^)]+)\)")
_FENCE_BLOCK_RE = re.compile(r"(`{3,}|~{3,})([^\n]*)\n(.*?)\n\1", re.S)


def _code_blocks(text: str) -> list[tuple[str, str]]:
    return [(match.group(2).strip(), match.group(3))
            for match in _FENCE_BLOCK_RE.finditer(text or "")]


def _without_code_blocks(text: str) -> str:
    return _FENCE_BLOCK_RE.sub("\n", text or "")


def _canonical_text(text: str) -> str:
    """提取文字序列：允许 AI 添加排版标记，不允许改写文字。"""
    value = html.unescape(_without_code_blocks(text)).replace("\r\n", "\n")
    value = re.sub(r"!\[([^\]]*)\]\([^)]*\)", r"\1", value)
    value = re.sub(r"(?<!!)\[([^\]]*)\]\([^)]*\)", r"\1", value)
    value = re.sub(r"<[^>]+>", "", value)
    value = re.sub(r"^\s*(?:#{1,6}\s+|>\s?|(?:[-+*]|\d+[.)])\s+)", "", value, flags=re.M)
    value = re.sub(r"^\s*(?:---+|___+|\*\*\*+)\s*$", "", value, flags=re.M)
    # 表格分隔行只含对齐符号，不参与文字比较。
    value = re.sub(r"^\s*\|?\s*:?-{3,}:?\s*(?:\|\s*:?-{3,}:?\s*)+\|?\s*$",
                   "", value, flags=re.M)
    value = re.sub(r"(\*\*|__|~~|==|`)(.*?)\1", r"\2", value, flags=re.S)
    value = re.sub(r"(?<![\w*])([*_])(.*?)\1(?![\w*])", r"\2", value, flags=re.S)
    value = re.sub(r"\^([^^\n]+)\^", r"\1", value)
    value = re.sub(r"~([^~\s][^~]*[^~\s])~", r"\1", value)
    value = value.replace("|	", " ").replace("|", " ")
    return re.sub(r"\s+", "", value)


def validate_ai_markdown(source: str, result: str) -> str:
    """内容保真校验：只允许改变 Markdown 结构，文字、图片、链接和代码必须一致。"""
    result = unwrap_ai_markdown(result)
    if not result:
        raise WeChatFormatterError("AI 返回了空内容，已保留原文", 502, "empty_result")
    if len(result) > max(len(source) * 3, len(source) + 4000):
        raise WeChatFormatterError("AI 输出异常膨胀，已保留原文", 502, "invalid_result")
    for label, pattern in (("图片", _IMAGE_RE), ("链接", _LINK_RE)):
        source_items = pattern.findall(source)
        result_items = pattern.findall(result)
        if source_items and any(item not in result_items for item in source_items):
            raise WeChatFormatterError(
                f"AI 输出缺少原文{label}，已保留原文",
                502,
                "content_changed",
            )
    if _code_blocks(source) != _code_blocks(result):
        raise WeChatFormatterError("AI 输出改变了代码块，已保留原文", 502, "content_changed")
    if _canonical_text(source) != _canonical_text(result):
        raise WeChatFormatterError("AI 输出改写了原文文字，已保留原文", 502, "content_changed")
    return result


def format_markdown_locally(markdown: str) -> str:
    """离线结构整理：只做空行与标题层级，不改写任何文字。"""
    lines = (markdown or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    out: list[str] = []
    in_fence = False
    previous_heading = 0
    for raw in lines:
        line = raw.rstrip()
        if line.lstrip().startswith("```"):
            in_fence = not in_fence
            if out and out[-1] != "":
                out.append("")
            out.append(line)
            continue
        if in_fence:
            out.append(raw)
            continue
        heading = re.match(r"^(#{1,6})\s+(.+)$", line)
        if heading:
            level = len(heading.group(1))
            if previous_heading and level > previous_heading + 1:
                level = previous_heading + 1
                line = "#" * level + " " + heading.group(2)
            previous_heading = level
            if out and out[-1] != "":
                out.append("")
            out.append(line)
            out.append("")
            continue
        if re.match(r"^(?:---+|___+|\*\*\*+)\s*$", line) or re.match(
            r"^(?:[-*+]\s+|\d+\.\s+|>\s?)", line
        ):
            if out and out[-1] != "":
                out.append("")
            out.append(line)
            continue
        if line.strip() == "":
            if out and out[-1] != "":
                out.append("")
            continue
        out.append(line)
    text = "\n".join(out).strip() + "\n"
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text


# ---------------------------------------------------------------- HTML 安全处理
_ALLOWED_TAGS = {
    "a", "b", "blockquote", "br", "code", "col", "colgroup", "del", "div",
    "em", "figcaption", "figure", "h1", "h2", "h3", "h4", "h5", "h6",
    "hr", "i", "img", "li", "mark", "ol", "p", "pre", "s", "section",
    "span", "strong", "sub", "sup", "table", "tbody", "td", "tfoot", "th",
    "thead", "tr", "u", "ul",
}
_VOID_TAGS = {"br", "hr", "img", "col"}
_ALLOWED_ATTRS = {
    "align", "alt", "class", "colspan", "data-src", "height", "href",
    "rowspan", "src", "style", "title", "width",
}
_DROP_WITH_CONTENT = {"script", "style", "iframe", "object", "embed", "form", "svg"}


class _SafeHtmlParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.drop_depth = 0

    def handle_starttag(self, tag: str, attrs):
        tag = tag.lower()
        if tag in _DROP_WITH_CONTENT:
            self.drop_depth += 1
            return
        if self.drop_depth or tag not in _ALLOWED_TAGS:
            return
        rendered = self._attrs(attrs)
        self.parts.append(f"<{tag}{rendered}>")

    def handle_startendtag(self, tag: str, attrs):
        self.handle_starttag(tag, attrs)
        if tag.lower() in _ALLOWED_TAGS and tag.lower() not in _VOID_TAGS:
            self.parts.append(f"</{tag.lower()}>")

    def handle_endtag(self, tag: str):
        tag = tag.lower()
        if tag in _DROP_WITH_CONTENT:
            if self.drop_depth:
                self.drop_depth -= 1
            return
        if self.drop_depth or tag not in _ALLOWED_TAGS or tag in _VOID_TAGS:
            return
        self.parts.append(f"</{tag}>")

    def handle_data(self, data: str):
        if not self.drop_depth:
            self.parts.append(html.escape(data, quote=False))

    def handle_entityref(self, name):
        if not self.drop_depth:
            self.parts.append(f"&{name};")

    def handle_charref(self, name):
        if not self.drop_depth:
            self.parts.append(f"&#{name};")

    @staticmethod
    def _attrs(attrs) -> str:
        result: list[str] = []
        for key, value in attrs:
            key = key.lower()
            if key not in _ALLOWED_ATTRS or key.startswith("on"):
                continue
            value = "" if value is None else str(value)
            if key == "style":
                value = _sanitize_style(value)
                if not value:
                    continue
            elif key in ("href", "src", "data-src"):
                if key == "href":
                    if not re.match(r"^(?:https?://|mailto:|tel:|#|/)", value, re.I):
                        continue
                elif not (
                    re.match(r"^data:image/(?:png|jpe?g|gif|webp);base64,", value, re.I)
                    or re.match(r"^https?://", value, re.I)
                    or value.startswith("//")
                ):
                    continue
            result.append(f' {key}="{html.escape(value, quote=True)}"')
        return "".join(result)


def _sanitize_style(style: str) -> str:
    style = re.sub(r"expression\s*\(", "", style, flags=re.I)
    style = re.sub(r"javascript\s*:", "", style, flags=re.I)
    style = re.sub(r"url\(\s*['\"]?\s*data:text/html", "url(", style, flags=re.I)
    style = re.sub(r"@import", "", style, flags=re.I)
    return style.strip()


def sanitize_wechat_html(value: str) -> str:
    parser = _SafeHtmlParser()
    try:
        parser.feed(value or "")
        parser.close()
    except Exception:
        # 解析失败时只保留纯文本，不能把原始危险 HTML 放进草稿。
        return f"<p>{html.escape(value or '', quote=False)}</p>"
    return "".join(parser.parts)


# ---------------------------------------------------------------- 图片与微信 API
def decode_data_image(src: str, max_bytes: int = MAX_IMAGE_BYTES) -> tuple[bytes, str]:
    match = re.match(r"^data:image/([a-zA-Z0-9.+-]+);base64,(.+)$", src, re.S)
    if not match:
        raise WeChatFormatterError("图片 data URL 格式无效", 400, "invalid_image")
    ext = match.group(1).lower().replace("jpeg", "jpg")
    try:
        data = base64.b64decode(match.group(2), validate=False)
    except (binascii.Error, ValueError) as error:
        raise WeChatFormatterError("图片 Base64 无效", 400, "invalid_image") from error
    if not data or len(data) > max_bytes:
        raise WeChatFormatterError("图片超过大小限制", 400, "image_too_large")
    if ext not in {"jpg", "png", "gif", "webp"}:
        raise WeChatFormatterError("仅支持 jpg / png / gif / webp 图片", 400, "invalid_image")
    return data, ext


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _validate_remote_image_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _validate_remote_image_url(url: str) -> str:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise WeChatFormatterError("图片仅支持 http / https", 400, "invalid_image_url")
    if not parsed.hostname or parsed.username or parsed.password:
        raise WeChatFormatterError("图片地址无效", 400, "invalid_image_url")
    host = parsed.hostname.rstrip(".").lower()
    if host in {"localhost", "localhost.localdomain"} or host.endswith(".local"):
        raise WeChatFormatterError("不允许抓取内网图片", 400, "unsafe_image_url")
    try:
        infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80),
                                   type=socket.SOCK_STREAM)
        for info in infos:
            if not ipaddress.ip_address(info[4][0]).is_global:
                raise WeChatFormatterError("不允许抓取内网图片", 400, "unsafe_image_url")
    except WeChatFormatterError:
        raise
    except OSError as error:
        raise WeChatFormatterError("图片域名无法解析", 400, "invalid_image_url") from error
    return url


def fetch_remote_image(url: str, max_bytes: int = MAX_IMAGE_BYTES, timeout: float = 10.0) -> bytes:
    _validate_remote_image_url(url)
    opener = urllib.request.build_opener(_SafeRedirectHandler())
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    try:
        with opener.open(request, timeout=timeout) as response:
            data = response.read(max_bytes + 1)
    except WeChatFormatterError:
        raise
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        raise WeChatFormatterError("图片下载失败", 400, "image_fetch_failed") from error
    if not data or len(data) > max_bytes:
        raise WeChatFormatterError("图片超过大小限制", 400, "image_too_large")
    return data


def _imagemagick_convert(data: bytes, *args: str) -> bytes | None:
    magick = shutil.which("magick")
    executable = magick or shutil.which("convert")
    if not executable:
        return None
    prefix = [executable, "convert"] if magick else [executable]
    command = [*prefix, "-[0]", "-strip", *args, "jpg:-"]
    try:
        result = subprocess.run(
            command,
            input=data,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=20,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0 or not result.stdout:
        return None
    return result.stdout


def _is_jpeg(data: bytes) -> bool:
    return data.startswith(b"\xff\xd8\xff")


def _is_png(data: bytes) -> bool:
    return data.startswith(b"\x89PNG\r\n\x1a\n")


def prepare_wechat_image(data: bytes, *, cover: bool = False) -> bytes:
    """把图片整理为微信接受的 jpg/png，并尽量压到大小限制内。

    优先使用 ImageMagick（参考实现的 sharp 等价能力）；没有转换器时，
    已合规的 jpg/png 原样上传，超限或 webp/gif 明确报错，不静默坏图。
    """
    target = MAX_WECHAT_IMAGE_BYTES
    needs_convert = not (_is_jpeg(data) or _is_png(data))
    if not cover and not needs_convert and len(data) <= target:
        return data
    if cover:
        converted = _imagemagick_convert(
            data,
            "-resize", "900x383^",
            "-gravity", "center",
            "-extent", "900x383",
            "-quality", "85",
        )
        if converted and len(converted) <= target:
            return converted
        if needs_convert:
            raise WeChatFormatterError("封面图需要转换为 jpg/png，请换一张图片", 400, "invalid_image")
        if len(data) > target:
            raise WeChatFormatterError("封面图超过 1MB，请手动压缩后再同步", 400, "image_too_large")
        return data
    converted = _imagemagick_convert(data, "-resize", "1080x>", "-quality", "82")
    if converted and len(converted) <= target:
        return converted
    if needs_convert:
        raise WeChatFormatterError("当前环境无法把图片转换为微信支持的 jpg/png", 400, "invalid_image")
    if len(data) > target:
        raise WeChatFormatterError(
            "正文图片超过 1MB 且当前环境无法压缩，请手动压缩后再同步",
            400,
            "image_too_large",
        )
    return data


def build_multipart(fields: dict[str, str], file_field: str, filename: str,
                    file_data: bytes, content_type: str = "image/jpeg") -> tuple[bytes, str]:
    boundary = "----BazhuaWeChat" + binascii.hexlify(os.urandom(12)).decode("ascii")
    chunks: list[bytes] = []
    for key, value in fields.items():
        chunks.append(
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"{key}\"\r\n\r\n{value}\r\n".encode()
        )
    safe_name = re.sub(r"[^A-Za-z0-9._-]", "_", filename) or "image.jpg"
    chunks.append(
        (
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"{file_field}\"; "
            f"filename=\"{safe_name}\"\r\nContent-Type: {content_type}\r\n\r\n"
        ).encode()
    )
    chunks.append(file_data)
    chunks.append(f"\r\n--{boundary}--\r\n".encode())
    return b"".join(chunks), f"multipart/form-data; boundary={boundary}"


def _wechat_json(url: str, *, data: bytes | None = None, headers: dict[str, str] | None = None,
                 timeout: float = 20.0) -> dict[str, Any]:
    request = urllib.request.Request(url, data=data, headers=headers or {}, method="POST" if data else "GET")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as error:
        raw = error.read(4096).decode("utf-8", "replace")
        message = _extract_upstream_error(raw) or f"微信接口返回 {error.code}"
        raise WeChatApiError(message) from error
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        raise WeChatApiError("无法连接微信接口，请检查服务器网络") from error
    try:
        payload = json.loads(raw)
    except ValueError as error:
        raise WeChatApiError("微信接口响应格式无效") from error
    if not isinstance(payload, dict):
        raise WeChatApiError("微信接口响应格式无效")
    errcode = int(payload.get("errcode") or 0)
    if errcode:
        errmsg = str(payload.get("errmsg") or "未知错误")
        detected_ip = ""
        ip_match = re.search(r"invalid ip\s+([0-9a-fA-F:.]+)", errmsg, re.I)
        if ip_match:
            detected_ip = ip_match.group(1)
        if errcode == 40164:
            message = (
                f"IP 白名单错误：请将 IP [{detected_ip}] 加入微信后台白名单"
                if detected_ip else errmsg
            )
        else:
            message = f"{errmsg} ({errcode})"
        raise WeChatApiError(message, errcode, detected_ip, errmsg)
    return payload


def get_wechat_access_token(app_id: str, app_secret: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9]{6,64}", app_id or ""):
        raise WeChatApiError("AppID 格式无效", 400)
    if not app_secret or len(app_secret) > 128:
        raise WeChatApiError("AppSecret 格式无效", 400)
    query = urllib.parse.urlencode({
        "grant_type": "client_credential",
        "appid": app_id,
        "secret": app_secret,
    })
    payload = _wechat_json(f"{WECHAT_API_BASE}/token?{query}", timeout=12)
    token = str(payload.get("access_token") or "")
    if not token:
        raise WeChatApiError("微信未返回 access_token")
    return token


def _image_content_type(data: bytes) -> str:
    return "image/png" if _is_png(data) else "image/jpeg"


def upload_wechat_image(access_token: str, data: bytes, filename: str) -> str:
    body, content_type = build_multipart(
        {}, "media", filename, data, _image_content_type(data)
    )
    payload = _wechat_json(
        f"{WECHAT_API_BASE}/media/uploadimg?access_token={urllib.parse.quote(access_token)}",
        data=body,
        headers={"Content-Type": content_type},
        timeout=25,
    )
    url = str(payload.get("url") or "")
    if not url:
        raise WeChatApiError("图片上传成功但微信未返回 URL")
    return url


def upload_wechat_cover(access_token: str, data: bytes, filename: str = "cover.jpg") -> str:
    body, content_type = build_multipart(
        {}, "media", filename, data, _image_content_type(data)
    )
    payload = _wechat_json(
        f"{WECHAT_API_BASE}/material/add_material?access_token="
        f"{urllib.parse.quote(access_token)}&type=image",
        data=body,
        headers={"Content-Type": content_type},
        timeout=30,
    )
    media_id = str(payload.get("media_id") or "")
    if not media_id:
        raise WeChatApiError("封面上传成功但微信未返回 media_id")
    return media_id


def create_wechat_draft(access_token: str, title: str, content: str,
                        thumb_media_id: str, author: str = "", digest: str = "") -> str:
    payload = {
        "articles": [{
            "title": title[:64],
            "author": author[:32],
            "digest": digest[:120],
            "content": content,
            "thumb_media_id": thumb_media_id,
            "need_open_comment": 0,
            "only_fans_can_comment": 0,
        }]
    }
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    result = _wechat_json(
        f"{WECHAT_API_BASE}/draft/add?access_token={urllib.parse.quote(access_token)}",
        data=data,
        headers={"Content-Type": "application/json; charset=utf-8"},
        timeout=30,
    )
    media_id = str(result.get("media_id") or "")
    if not media_id:
        raise WeChatApiError("草稿创建成功但微信未返回 media_id")
    return media_id


_IMG_TAG_RE = re.compile(r"<img\b[^>]*?\bsrc\s*=\s*([\"'])(.*?)\1[^>]*>", re.I | re.S)


def _image_filename(src: str, ext: str = "jpg") -> str:
    if src.startswith("data:image/"):
        return f"image.{ext}"
    name = urllib.parse.urlparse(src).path.rsplit("/", 1)[-1]
    name = re.sub(r"[^A-Za-z0-9._-]", "_", name)
    if not re.search(r"\.(?:jpe?g|png|gif|webp)$", name, re.I):
        name = (name[:40] or "image") + f".{ext}"
    return name[:80]


def process_wechat_images(access_token: str, content: str,
                          max_images: int = MAX_SYNC_IMAGES) -> tuple[str, list[str]]:
    matches = list(_IMG_TAG_RE.finditer(content))
    unique: list[str] = []
    seen: set[str] = set()
    for match in matches:
        src = html.unescape(match.group(2)).strip()
        if not src or src in seen:
            continue
        if src.startswith("data:image/") or src.startswith(("http://", "https://")):
            if re.match(r"^https?://mmbiz\.qpic\.cn/", src, re.I):
                continue
            seen.add(src)
            unique.append(src)
    if len(unique) > max_images:
        raise WeChatFormatterError(
            f"正文包含 {len(unique)} 张待转存图片，超过单次同步上限（{max_images} 张）",
            400,
            "too_many_images",
        )

    uploaded: dict[str, str] = {}
    warnings: list[str] = []
    for src in unique:
        try:
            if src.startswith("data:image/"):
                data, ext = decode_data_image(src)
            else:
                data = fetch_remote_image(src)
                ext = (_image_filename(src).rsplit(".", 1)[-1] or "jpg").lower()
            data = prepare_wechat_image(data)
            actual_ext = "png" if _is_png(data) else "jpg"
            filename = _image_filename(src, actual_ext)
            filename = re.sub(r"\.[A-Za-z0-9]+$", "", filename) + f".{actual_ext}"
            uploaded[src] = upload_wechat_image(access_token, data, filename)
        except (WeChatFormatterError, WeChatApiError) as error:
            warnings.append(f"图片转存失败已跳过：{getattr(error, 'message', str(error))}")

    def replace(match: re.Match[str]) -> str:
        original = match.group(0)
        src = html.unescape(match.group(2)).strip()
        url = uploaded.get(src)
        if not url:
            return original
        safe_url = html.escape(url, quote=True)
        replaced = re.sub(r"\bsrc\s*=\s*([\"'])(.*?)\1", f'src="{safe_url}"', original,
                          count=1, flags=re.I | re.S)
        if "data-src=" in replaced.lower():
            return replaced
        return replaced[:-1] + f' data-src="{safe_url}">'

    return _IMG_TAG_RE.sub(replace, content), warnings


def markdown_digest(markdown: str, explicit: str = "") -> str:
    if explicit.strip():
        return explicit.strip()[:120]
    text = re.sub(r"!\[([^]]*)\]\([^)]*\)", r"\1", markdown or "")
    text = re.sub(r"\[([^]]+)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"[#>*_`~|\-]+", "", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:120]


def default_cover_bytes() -> bytes:
    try:
        return DEFAULT_COVER_PATH.read_bytes()
    except OSError:
        # 1x1 透明 PNG 只是最后兜底；正常部署会带上 wechat-formatter/default-cover.png。
        return base64.b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk"
            "+A8AAQUBAScY42YAAAAASUVORK5CYII="
        )


def sync_wechat_draft(payload: dict[str, Any]) -> dict[str, Any]:
    config = payload.get("config") if isinstance(payload.get("config"), dict) else {}
    app_id = str(config.get("appId") or config.get("appid") or "").strip()
    app_secret = str(config.get("appSecret") or config.get("appsecret") or "").strip()
    author = str(config.get("author") or "").strip()
    title = str(payload.get("title") or "").strip() or "未命名文章"
    markdown = str(payload.get("markdown") or "")
    digest = markdown_digest(markdown, str(payload.get("digest") or ""))
    content = sanitize_wechat_html(str(payload.get("html") or ""))

    if not app_id or not app_secret:
        raise WeChatFormatterError("请先配置公众号 AppID 与 AppSecret", 400, "missing_credentials")
    if not content.strip():
        raise WeChatFormatterError("没有可同步的排版内容", 400, "empty_content")

    try:
        token = get_wechat_access_token(app_id, app_secret)
    except WeChatApiError as error:
        return {
            "success": False,
            "error": "微信授权失败",
            "details": str(error),
            "errcode": error.errcode or None,
            "detectedIp": error.detected_ip or None,
        }

    warnings: list[str] = []
    try:
        final_html, warnings = process_wechat_images(token, content)
    except (WeChatFormatterError, WeChatApiError) as error:
        return {"success": False, "error": "内容处理失败",
                "details": getattr(error, "message", str(error))}

    cover_src = str(payload.get("coverImage") or "").strip()
    if not cover_src:
        match = _IMG_TAG_RE.search(content)
        cover_src = html.unescape(match.group(2)).strip() if match else ""
    try:
        if cover_src.startswith("data:image/"):
            cover_data, cover_ext = decode_data_image(cover_src)
        elif cover_src.startswith(("http://", "https://")):
            cover_data = fetch_remote_image(cover_src)
            cover_ext = (_image_filename(cover_src).rsplit(".", 1)[-1] or "jpg").lower()
        else:
            cover_data = default_cover_bytes()
            cover_ext = "png"
        cover_data = prepare_wechat_image(cover_data, cover=True)
        cover_name = "cover.png" if _is_png(cover_data) else "cover.jpg"
        thumb_media_id = upload_wechat_cover(token, cover_data, cover_name)
    except (WeChatFormatterError, WeChatApiError) as error:
        return {"success": False, "error": "封面图上传失败",
                "details": getattr(error, "message", str(error))}

    try:
        media_id = create_wechat_draft(token, title, final_html, thumb_media_id, author, digest)
    except WeChatApiError as error:
        return {"success": False, "error": "新建草稿失败",
                "details": str(error), "errcode": error.errcode or None}

    return {"success": True, "mediaId": media_id, "warnings": warnings}


def diagnose_wechat_ip(payload: dict[str, Any]) -> dict[str, Any]:
    config = payload.get("config") if isinstance(payload.get("config"), dict) else {}
    app_id = str(config.get("appId") or config.get("appid") or "").strip()
    app_secret = str(config.get("appSecret") or config.get("appsecret") or "").strip()
    if not app_id or not app_secret:
        return {"success": False, "status": "error", "message": "缺少 AppID 或 AppSecret"}
    try:
        get_wechat_access_token(app_id, app_secret)
        return {"success": True, "status": "authorized",
                "message": "当前出口已通过微信授权校验。如仅配置白名单，无需新增 IP。"}
    except WeChatApiError as error:
        if error.errcode == 40164:
            return {"success": True, "status": "invalid_ip",
                    "message": "微信识别到的出口 IP 未在白名单中，请将下方 IP 加入微信后台。",
                    "errcode": 40164, "detectedIp": error.detected_ip or None}
        if error.errcode in (40001, 40125, 40013, 40163):
            return {"success": False, "status": "invalid_credentials",
                    "message": "AppID 或 AppSecret 错误，请检查后重试。",
                    "errcode": error.errcode, "details": error.raw_message}
        return {"success": False, "status": "wechat_error",
                "message": f"微信接口返回错误 ({error.errcode or 'unknown'})",
                "errcode": error.errcode or None, "details": error.raw_message}
