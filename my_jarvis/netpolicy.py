"""出站地址策略：明文 http 不出凭据。

模型网关的 base_url 与连接器的 url 会带着 API key / 凭据头出站（模型密钥走
Authorization 头，连接器凭据按 credential_target 注入请求头）。https:// 任意主机
可放行；明文 http:// 只允许本机与内网——公网主机上的 `http://` 等于把 key 与
全部对话内容明文发送。非 http(s) 协议一律拒绝。
"""

from __future__ import annotations

import ipaddress
from urllib.parse import urlsplit

_PRIVATE_SUFFIXES = (
    ".local",
    ".lan",
    ".internal",
    ".intranet",
    ".home.arpa",
    ".localhost",
    ".corp",
    ".private",
)


def is_private_host(host: object) -> bool:
    """本机 / 内网 / 链路本地地址，或内网风格主机名（nas、my-pc、*.lan）。"""
    if host is None:
        return False
    text = str(host).strip().strip("[]").rstrip(".").lower()
    if not text:
        return False
    if text == "localhost" or text.endswith(_PRIVATE_SUFFIXES):
        return True
    try:
        ip = ipaddress.ip_address(text.split("%", 1)[0])
    except ValueError:
        return "." not in text  # 单标签主机名视为内网
    return ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_unspecified


def plain_http_problem(url: str) -> str:
    """返回该 URL 不宜出站的原因；空串表示可放行。"""
    try:
        parts = urlsplit(str(url).strip())
    except ValueError:
        return "URL 无法解析"
    scheme = parts.scheme.lower()
    if scheme == "https":
        return ""
    if scheme != "http":
        return f"仅支持 http/https 地址（当前为 {scheme or '空'} 协议）"
    host = parts.hostname
    if not host:
        return "URL 缺少主机名"
    if is_private_host(host):
        return ""
    return (
        f"明文 http 只允许访问本机/内网地址（主机 {host} 会经公网明文传输 "
        "API key 与对话内容）；请改用 https://"
    )
