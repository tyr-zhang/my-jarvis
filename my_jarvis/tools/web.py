"""轻量级原生网页抓取工具（httpx + SSRF 防护 + HTML 清洗 + 不可信数据隔离）。

比 run_command 调 curl 更安全干净，比 browser_explore 快一个数量级：
- 强制仅允许公网 http/https（拦截 localhost / 私网 / 链路本地 / 云元数据地址，含重定向校验）
- 自动清洗 HTML 标签、脚本与样式，保留标题与正文结构
- 标记 L2 污染（mark_tainted）并用 wrap_untrusted 隔离，防止网页提示词注入
- 超长内容自动经 offload_if_large 落盘，保护上下文窗口
"""

from __future__ import annotations

import ipaddress
import re
import socket
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

import httpx
from agents import function_tool

from my_jarvis.netpolicy import is_private_host
from my_jarvis.tools.context import PermissionDenied, guard, mark_tainted
from my_jarvis.tools.offload import offload_if_large, wrap_untrusted

_MAX_BYTES = 1_500_000
_MAX_REDIRECTS = 5
_BLOCK_TAGS = frozenset({
    "p", "div", "section", "article", "main", "header", "footer",
    "h1", "h2", "h3", "h4", "h5", "h6", "li", "tr", "br", "hr", "pre", "blockquote",
})
_SKIP_TAGS = frozenset({"script", "style", "noscript", "svg", "iframe", "template"})


class _HTMLTextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._skip_depth = 0
        self._in_title = False
        self.title_parts: list[str] = []
        self._parts: list[str] = []

    def handle_starttag(self, tag: str, attrs) -> None:
        t = tag.lower()
        if t in _SKIP_TAGS:
            self._skip_depth += 1
            return
        if self._skip_depth > 0:
            return
        if t == "title":
            self._in_title = True
        elif t in ("h1", "h2", "h3", "h4"):
            self._parts.append("\n\n" + "#" * int(t[1]) + " ")
        elif t == "li":
            self._parts.append("\n- ")
        elif t in _BLOCK_TAGS:
            self._parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in _SKIP_TAGS:
            self._skip_depth = max(0, self._skip_depth - 1)
            return
        if t == "title":
            self._in_title = False
        elif t in _BLOCK_TAGS and self._skip_depth == 0:
            self._parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._skip_depth > 0:
            return
        if self._in_title:
            self.title_parts.append(data)
            return
        self._parts.append(data)

    def render(self) -> tuple[str, str]:
        title = re.sub(r"\s+", " ", "".join(self.title_parts)).strip()
        raw = "".join(self._parts)
        lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in raw.splitlines()]
        cleaned = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
        return title, cleaned


def _validate_public_url(url: str) -> str:
    """校验 URL 为可安全出站的公网 http(s) 地址；返回错误说明，空串表示通过。"""
    text = str(url or "").strip()
    if not text:
        return "URL 不能为空"
    try:
        parts = urlsplit(text)
    except ValueError:
        return "URL 格式不合法"
    if parts.scheme.lower() not in ("http", "https"):
        return f"仅支持 http/https 协议（当前为 {parts.scheme or '空'}）"
    host = parts.hostname
    if not host:
        return "URL 缺少主机名"
    if is_private_host(host):
        return f"安全策略拒绝抓取本机或内网地址：{host}"
    try:
        infos = socket.getaddrinfo(host, parts.port or (443 if parts.scheme == "https" else 80), type=socket.SOCK_STREAM)
    except socket.gaierror:
        return ""
    for info in infos:
        addr = info[4][0]
        try:
            ip = ipaddress.ip_address(addr.split("%", 1)[0])
        except ValueError:
            continue
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast or ip.is_unspecified:
            return f"安全策略拒绝抓取解析到内网/保留 IP（{addr}）的地址：{host}"
    return ""


async def _web_fetch_impl(url: str, max_chars: int = 12000) -> str:
    """抓取公网网页或文本接口并提取可读正文（自动清洗 HTML 标签、防 SSRF、隔离不可信内容）。

    读取文档、博客、公告、公开 JSON/Markdown 时优先用本工具（比浏览器快、比 curl 干净）。
    需要登录态或复杂页面交互时请改用 browser_session / browser_explore。

    url: 要抓取的 http(s):// 公网地址
    max_chars: 正文最大字符数（默认 12000，上限 40000）
    """
    err = _validate_public_url(url)
    if err:
        return f"拒绝抓取：{err}"

    try:
        await guard(
            {"tool": "web_fetch", "url": url, "risk": "readonly"},
            f"抓取网页 {url[:120]}",
        )
    except PermissionDenied as e:
        return f"权限拒绝：{e}"

    cap = max(500, min(int(max_chars or 12000), 40000))
    headers = {
        "User-Agent": "my-jarvis/1.1 (+https://github.com/my-jarvis)",
        "Accept": "text/markdown, text/html, application/json, text/plain;q=0.9, */*;q=0.5",
    }

    current_url = str(url).strip()
    try:
        async with httpx.AsyncClient(timeout=20.0, follow_redirects=False, headers=headers) as client:
            resp: httpx.Response | None = None
            for _ in range(_MAX_REDIRECTS + 1):
                resp = await client.get(current_url)
                if resp.status_code in (301, 302, 303, 307, 308) and resp.headers.get("location"):
                    nxt = urljoin(current_url, resp.headers["location"])
                    r_err = _validate_public_url(nxt)
                    if r_err:
                        return f"重定向目标被拒绝：{r_err}"
                    current_url = nxt
                    continue
                break
            assert resp is not None
    except httpx.HTTPError as e:
        return f"网络请求失败：{e}"

    if resp.status_code >= 400:
        return f"请求返回 HTTP {resp.status_code}：{current_url}"

    raw_bytes = resp.content[:_MAX_BYTES]
    ctype = (resp.headers.get("content-type") or "").lower()
    encoding = resp.encoding or "utf-8"
    try:
        text = raw_bytes.decode(encoding, errors="replace")
    except LookupError:
        text = raw_bytes.decode("utf-8", errors="replace")

    title = ""
    if "html" in ctype or text.lstrip()[:32].lower().startswith(("<!doctype html", "<html")):
        parser = _HTMLTextExtractor()
        parser.feed(text)
        title, body = parser.render()
    else:
        body = text.strip()

    if len(body) > cap:
        body = body[:cap] + f"\n\n[已截断，原文共 {len(body)} 字符]"

    header = f"URL: {current_url}\nHTTP: {resp.status_code}"
    if title:
        header += f"\n标题: {title}"
    mark_tainted(f"web_fetch:{current_url}")
    wrapped = wrap_untrusted(f"{header}\n\n{body}", source=f"web_fetch:{current_url}")
    return offload_if_large(wrapped, label="web_fetch")


web_fetch = function_tool(_web_fetch_impl, name_override="web_fetch")
