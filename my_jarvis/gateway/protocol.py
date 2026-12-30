"""统一消息协议。"""
from __future__ import annotations

import uuid
from datetime import datetime
from enum import Enum
from typing import Any, Optional

from pydantic import BaseModel, Field


def _uuid() -> str:
    return str(uuid.uuid4())


class Entrance(str, Enum):
    cli = "cli"
    web = "web"
    wecom = "wecom"
    whatsapp = "whatsapp"


class RiskLevel(str, Enum):
    readonly = "readonly"
    write = "write"
    destructive = "destructive"
    network = "network"
    script = "script"


class InboundMessage(BaseModel):
    msg_id: str = Field(default_factory=_uuid)
    entrance: Entrance
    session_id: Optional[str] = None
    workspace_id: Optional[str] = None
    text: str
    attachments: list[str] = []
    reply_to: Optional[str] = None


class ConfirmRequest(BaseModel):
    action_id: str
    summary: str
    risk_level: RiskLevel
    expires_at: datetime


class OutboundType(str, Enum):
    reply = "reply"
    confirm_request = "confirm_request"
    task_progress = "task_progress"
    status = "status"
    stream_delta = "stream_delta"
    tool_event = "tool_event"
    push = "push"
    debug = "debug"
    asset_candidate = "asset_candidate"


class OutboundMessage(BaseModel):
    msg_id: str = Field(default_factory=_uuid)
    session_id: str
    type: OutboundType = OutboundType.reply
    text: str = ""
    confirm: Optional[ConfirmRequest] = None
    candidate: Optional[dict] = None
    entrance: Optional[Entrance] = None
    # 群聊场景的发送者身份（{"kind":"bot"|"user","id","name"}）；私聊/主链路为 None
    sender: dict | None = None
