"""通道注册器：IM 平台的接入绑定（Channel）。

凭据走系统钥匙串（服务名 my-jarvis），API 只写不读。绑定配置
（enabled/白名单/默认会话）存 channels/<type>.yaml。

概念分工（与连接器对称）：
- 连接器 = 外部系统的数据从哪来（MCP server，机器对机器）
- 通道   = 你从哪儿跟 jarvis 说话（IM 平台，人对机器）
一个通道绑定 = 平台侧的机器人/应用凭据 + 回调配置 + 启用开关。
绑定成功后它成为协议层的一个 Entrance（收发走 entrances/<type>.py 驱动）。

凭据走系统钥匙串（服务名 my-jarvis，与企微既有路径 my-jarvis/wecom/* 兼容，
老用户凭据无缝沿用），API 只写不读。绑定配置（enabled/agent_id/白名单）
存 channels/<type>.yaml —— jarvis.yaml 的旧 wecom 段自此弃用（不删，不破坏）。
"""
from __future__ import annotations
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

KEYRING_SERVICE = "my-jarvis"

# 凭据名 → keyring key（企微智能机器人长连接：只需 BotID + Secret）
WECOM_CREDS = {
    "bot_id": "wecom/bot_id",
    "secret": "wecom/bot_secret",
}

# 通道类型注册表：planned=True 为占位（控制台灰显），扩展路径 =
# 加一条类型 + 一个 entrances/<type>.py 驱动 + Entrance 枚举值
CHANNEL_TYPES: list[dict] = [
    {"type": "wecom", "name": "企业微信", "entrance": "wecom",
     "description": "企微智能机器人（API 模式 · 长连接）。只需 BotID + Secret，"
                    "无需公网回调；微信侧直接与机器人单聊/群聊。",
     "planned": False, "credentials": list(WECOM_CREDS),
     "credential_target": "wecom"},
    {"type": "wechat_mp", "name": "微信公众号", "entrance": "wechat_mp",
     "description": "公众号客服消息（48 小时窗口，适合查询类）。",
     "planned": True, "credentials": [], "credential_target": ""},
    {"type": "whatsapp", "name": "WhatsApp", "entrance": "whatsapp",
     "description": "Baileys 桥接（非官方协议，扫码关联，纯本地零公网）。"
                    "手机号白名单；有封号风险，建议专用小号。",
     "planned": False, "credentials": [], "credential_target": ""},
    {"type": "telegram", "name": "Telegram", "entrance": "telegram",
     "description": "Telegram Bot API。", "planned": True,
     "credentials": [], "credential_target": ""},
]


@dataclass
class ChannelBinding:
    ctype: str
    enabled: bool = False
    allowed_userids: list[str] = field(default_factory=list)
    default_chatid: str = ""       # 无近期会话时主动推送的目标（单聊=用户id，群聊=群id）
    notes: str = ""

    def brief(self) -> dict:
        from my_jarvis.channels.registry import cred_status
        return {"type": self.ctype, "enabled": self.enabled,
                "allowed_userids": self.allowed_userids,
                "default_chatid": self.default_chatid,
                "notes": self.notes,
                "credentials": cred_status(self.ctype)}


def _type_meta(ctype: str) -> dict | None:
    return next((t for t in CHANNEL_TYPES if t["type"] == ctype), None)


def read_credential(ctype: str, name: str) -> str | None:
    try:
        import keyring
        if ctype == "wecom":
            key = WECOM_CREDS.get(name)
            if not key:
                return None
            return keyring.get_password(KEYRING_SERVICE, key) or None
        return keyring.get_password(KEYRING_SERVICE, f"channel/{ctype}/{name}") or None
    except Exception:  # noqa: BLE001  # 无钥匙串后端（CI/容器）
        return None


def write_credential(ctype: str, name: str, value: str) -> None:
    import keyring
    if ctype == "wecom":
        key = WECOM_CREDS.get(name)
        if not key:
            raise ValueError(f"未知凭据名: {name}")
        keyring.set_password(KEYRING_SERVICE, key, value)
        return
    keyring.set_password(KEYRING_SERVICE, f"channel/{ctype}/{name}", value)


def delete_credential(ctype: str, name: str) -> None:
    try:
        import keyring
        if ctype == "wecom":
            key = WECOM_CREDS.get(name)
            if key:
                keyring.delete_password(KEYRING_SERVICE, key)
        else:
            keyring.delete_password(KEYRING_SERVICE, f"channel/{ctype}/{name}")
    except Exception:  # noqa: BLE001  # 本就不存在
        pass


def cred_status(ctype: str) -> list[dict]:
    """凭据清单（只报有无，不出值）。"""
    meta = _type_meta(ctype) or {}
    return [{"name": n, "has_value": read_credential(ctype, n) is not None}
            for n in (meta.get("credentials") or [])]


def load_binding(ctype: str) -> ChannelBinding | None:
    import my_jarvis.gateway.paths as paths
    p = paths.CHANNELS_DIR / f"{ctype}.yaml"
    if not p.exists():
        return None
    try:
        m = yaml.safe_load(p.read_text()) or {}
    except Exception:  # noqa: BLE001
        return None
    if not isinstance(m, dict):
        return None
    return ChannelBinding(
        ctype=ctype, enabled=bool(m.get("enabled")),
        allowed_userids=[str(u) for u in (m.get("allowed_userids") or [])],
        default_chatid=str(m.get("default_chatid") or ""),
        notes=str(m.get("notes") or ""))


def save_binding(ctype: str, binding: ChannelBinding) -> ChannelBinding:
    import my_jarvis.gateway.paths as paths
    if _type_meta(ctype) is None:
        raise ValueError(f"未知通道类型: {ctype}")
    paths.CHANNELS_DIR.mkdir(parents=True, exist_ok=True)
    (paths.CHANNELS_DIR / f"{ctype}.yaml").write_text(yaml.safe_dump(
        {"type": ctype, "enabled": binding.enabled,
         "allowed_userids": binding.allowed_userids,
         "default_chatid": binding.default_chatid,
         "notes": binding.notes}, allow_unicode=True, sort_keys=False))
    return binding


def update_binding(ctype: str, **fields) -> ChannelBinding:
    b = load_binding(ctype) or ChannelBinding(ctype=ctype)
    if "enabled" in fields and fields["enabled"] is not None:
        b.enabled = bool(fields["enabled"])
    if "default_chatid" in fields and fields["default_chatid"] is not None:
        b.default_chatid = str(fields["default_chatid"])
    if "allowed_userids" in fields and fields["allowed_userids"] is not None:
        b.allowed_userids = [str(u) for u in fields["allowed_userids"]]
    if "notes" in fields and fields["notes"] is not None:
        b.notes = str(fields["notes"])
    return save_binding(ctype, b)


def bound(ctype: str) -> bool:
    """绑定生效 = 类型存在且非占位 + 绑定启用 + 凭据齐全。"""
    meta = _type_meta(ctype)
    if meta is None or meta.get("planned"):
        return False
    b = load_binding(ctype)
    if b is None or not b.enabled:
        return False
    return all(c["has_value"] for c in cred_status(ctype))


def channels_overview(callback_base: str) -> list[dict]:
    """控制台清单：类型 + 绑定状态 + 回调地址。"""
    out = []
    for meta in CHANNEL_TYPES:
        d = {**meta, "credentials": cred_status(meta["type"])}
        b = load_binding(meta["type"])
        d["binding"] = b.brief() if b else None
        d["bound"] = bound(meta["type"])
        d["callback_url"] = (f"{callback_base}/{meta['type']}/callback"
                             if not meta.get("planned") else "")
        out.append(d)
    return out
