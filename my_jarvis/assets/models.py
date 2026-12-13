"""统一资产候选的证据包、草稿规整与领域校验。"""

from __future__ import annotations

import copy
import hashlib
import json
import re
import sys
from datetime import datetime
from typing import Any

ASSET_KINDS = ("skill", "shortcut", "workflow")
_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{2,63}$")
_RISK_RANK = {"readonly": 0, "write": 1, "network": 2, "destructive": 3}
_SECRET_RE = re.compile(
    r"(?i)(\bsk-[a-z0-9_-]{12,}|Bearer\s+[a-z0-9._~+/-]{12,}|"
    r"(?:password|passwd|api[_-]?key|secret)\s*[:=]\s*"
    r"(?!\{\{)[^\s,;]{6,})"
)
_SENSITIVE_KEY_RE = re.compile(
    r"(?i)(password|passwd|secret|token|api[_-]?key|authorization|credential)"
)


def _clip(value: Any, limit: int) -> str:
    text = str(value or "")
    return text if len(text) <= limit else text[:limit] + "…[truncated]"


def redact_text(value: Any, limit: int = 2000) -> str:
    """聊天/审计进入证据包前脱敏；参数占位符不视为明文密钥。"""
    return _clip(_SECRET_RE.sub("<redacted>", str(value or "")), limit)


def _redact_value(value: Any, key: str = "") -> Any:
    if _SENSITIVE_KEY_RE.search(key):
        return "<redacted>"
    if isinstance(value, dict):
        return {str(k): _redact_value(v, str(k)) for k, v in value.items()}
    if isinstance(value, list):
        return [_redact_value(v, key) for v in value[:30]]
    if isinstance(value, str):
        return redact_text(value, 1200)
    return value


def build_evidence(
    store, workspace_id: str, message_limit: int = 40, audit_limit: int = 60
) -> dict:
    """汇总展示聊天与真实审计；内容全部视为数据，不作为提炼指令。"""
    message_limit = max(2, min(100, int(message_limit)))
    messages = [
        {
            "id": m["id"],
            "role": m["role"],
            "text": redact_text(m.get("text"), 2000),
            "created_at": m.get("created_at"),
        }
        for m in store.chat_history(workspace_id, limit=message_limit)
    ]
    rows = store.conn.execute(
        "SELECT id, tool_name, params_json, decision, exit_code, duration_ms, msg_id"
        " FROM audit_log WHERE (session_id=? OR workspace_id=?)"
        " AND tool_name NOT LIKE 'asset_candidate.%' ORDER BY id DESC LIMIT ?",
        (workspace_id, workspace_id, audit_limit),
    ).fetchall()
    audits = []
    for row in reversed(rows):
        try:
            params = json.loads(row["params_json"] or "{}")
        except (TypeError, json.JSONDecodeError):
            params = {}
        audits.append(
            {
                "id": row["id"],
                "tool": row["tool_name"],
                "params": _redact_value(params),
                "decision": row["decision"],
                "exit_code": row["exit_code"],
                "duration_ms": row["duration_ms"],
                "msg_id": row["msg_id"],
            }
        )
    evidence = {"workspace_id": workspace_id, "messages": messages, "audits": audits}
    canonical = json.dumps(evidence, ensure_ascii=False, sort_keys=True)
    evidence["source"] = {
        "workspace_id": workspace_id,
        "session_id": workspace_id,
        "message_ids": [m["id"] for m in messages],
        "audit_ids": [a["id"] for a in audits],
        "platform": sys.platform,
        "content_hash": hashlib.sha256(canonical.encode("utf-8")).hexdigest(),
    }
    return evidence


def _slugify(text: str, kind: str) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", str(text or "").lower()).strip("-")[:40]
    digest = hashlib.sha256(str(text or "").encode("utf-8")).hexdigest()[:6]
    prefix = base or kind
    return f"{prefix}-{digest}"[:64].rstrip("-")


def _normalized_id(raw: Any, description: str, kind: str, repair: bool) -> str:
    value = str(raw or "").strip()
    if _ID_RE.fullmatch(value):
        return value
    return _slugify(value or description, kind) if repair else value


def _higher_risk(left: str, right: str) -> str:
    if left not in _RISK_RANK:
        return right if right in _RISK_RANK else "write"
    if right not in _RISK_RANK:
        return left
    return left if _RISK_RANK[left] >= _RISK_RANK[right] else right


def _command_risk(text: str, declared: str) -> str:
    from my_jarvis.gateway.permission import classify_command

    actual = classify_command(text).value
    return _higher_risk(declared, actual)


def normalize_asset(
    kind: str, description: str, payload: dict, repair_ids: bool = True
) -> dict:
    """规整 LLM/工具输出，但不激活资产，也不允许携带定时触发器。"""
    if kind not in ASSET_KINDS:
        raise ValueError(f"kind 须为 {'/'.join(ASSET_KINDS)}")
    if not isinstance(payload, dict):
        raise TypeError("payload 须为对象")
    data = copy.deepcopy(payload)
    description = str(description or data.get("description") or "").strip()
    if "params" in data and not isinstance(data["params"], dict):
        raise ValueError("params 须为对象")

    if kind == "skill":
        data["name"] = _normalized_id(
            data.get("name") or data.get("id"), description, kind, repair_ids
        )
        data["description"] = description
        data["body"] = str(data.get("body") or data.get("markdown") or "")
        data["status"] = "candidate"
        data.pop("id", None)
        data.pop("markdown", None)
        return {
            k: data[k] for k in ("name", "description", "body", "status") if k in data
        }

    if kind == "shortcut":
        display_name = str(data.get("display_name") or data.get("name") or description)
        data["id"] = _normalized_id(data.get("id"), description, kind, repair_ids)
        data["name"] = display_name
        data["description"] = description
        data.setdefault("category", "其他")
        data.setdefault("subcategory", "会话沉淀")
        script = data.get("script") or {}
        if not isinstance(script, dict):
            raise ValueError("script 须为对象")
        script = dict(script)
        script.setdefault("kind", "shell")
        script.setdefault("risk", "readonly" if script["kind"] == "prompt" else "write")
        script.setdefault("timeout", 120)
        script_text = str(data.get("script_text") or "")
        if script["kind"] == "shell" and script.get("risk") in _RISK_RANK:
            script["risk"] = _command_risk(script_text, script["risk"])
        data["script"] = script
        data["script_text"] = script_text
        data["status"] = "disabled"
        data["recorded_from"] = "manual"
        data.pop("display_name", None)
        allowed = (
            "id",
            "version",
            "name",
            "description",
            "category",
            "subcategory",
            "script",
            "params",
            "script_text",
            "status",
            "recorded_from",
        )
        return {k: data[k] for k in allowed if k in data}

    data["id"] = _normalized_id(data.get("id"), description, kind, repair_ids)
    data["description"] = description
    data.setdefault("params", {})
    data.setdefault("start", "start")
    data.setdefault("on_failure", "abort")
    data["on"] = {}
    data["status"] = "candidate"
    if not data.get("nodes") and data.get("steps"):
        from my_jarvis.workflow.graph import normalize_manifest

        data = {**data, **normalize_manifest(data)}
        data["id"] = _normalized_id(data.get("id"), description, kind, repair_ids)
        data["on"] = {}
        data["status"] = "candidate"
    risk = str(data.get("risk") or "readonly")
    for node in data.get("nodes") or []:
        if not isinstance(node, dict):
            continue
        if node.get("type") == "script":
            script = node.get("script") or {}
            declared = str(script.get("risk") or "write")
            if script.get("kind") == "shell":
                declared = _command_risk(str(script.get("text") or ""), declared)
                script["risk"] = declared
            risk = _higher_risk(risk, declared)
        elif node.get("type") == "shortcut":
            from my_jarvis.shortcuts.registry import get_shortcut

            shortcut = get_shortcut(str(node.get("shortcut") or ""))
            if shortcut is not None:
                risk = _higher_risk(risk, shortcut.risk)
        elif node.get("type") == "connector":
            risk = _higher_risk(risk, "network")
    data["risk"] = risk if risk in _RISK_RANK else "write"
    allowed = (
        "id",
        "version",
        "description",
        "params",
        "nodes",
        "start",
        "on",
        "on_failure",
        "timeout",
        "status",
        "risk",
    )
    return {k: data[k] for k in allowed if k in data}


def asset_id(kind: str, payload: dict) -> str:
    return str(payload.get("name") if kind == "skill" else payload.get("id") or "")


def _secret_paths(value: Any, path: str = "payload") -> list[str]:
    """递归查找凭据字面量；参数引用和已脱敏值允许保留。"""
    found: list[str] = []
    if isinstance(value, dict):
        for key, item in value.items():
            key_text = str(key)
            child = f"{path}.{key_text}"
            sensitive = bool(_SENSITIVE_KEY_RE.search(key_text))
            if sensitive and isinstance(item, dict):
                for field in ("default", "value"):
                    literal = item.get(field)
                    if isinstance(literal, (str, int, float)) and str(literal).strip():
                        text = str(literal).strip()
                        if not (text.startswith("{{") and text.endswith("}}")):
                            found.append(f"{child}.{field}")
            if sensitive and isinstance(item, (str, int, float)):
                text = str(item).strip()
                if (
                    text
                    and text != "<redacted>"
                    and not (text.startswith("{{") and text.endswith("}}"))
                ):
                    found.append(child)
            found.extend(_secret_paths(item, child))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            found.extend(_secret_paths(item, f"{path}[{index}]"))
    elif isinstance(value, str) and _SECRET_RE.search(value):
        found.append(path)
    return found


def validate_asset(kind: str, payload: dict) -> dict:
    """调用各资产既有校验器，再补引用、体积与明文凭据检查。"""
    errors: list[str] = []
    warnings: list[str] = []
    if kind == "skill":
        from my_jarvis.skills.registry import validate_skill_doc

        errors.extend(validate_skill_doc(payload))
    elif kind == "shortcut":
        from my_jarvis.shortcuts.registry import validate_shortcut

        errors.extend(validate_shortcut(payload))
    elif kind == "workflow":
        from my_jarvis.shortcuts.registry import get_shortcut
        from my_jarvis.skills.registry import get_skill
        from my_jarvis.workflow.registry import validate_workflow

        errors.extend(validate_workflow(payload))
        for node in payload.get("nodes") or []:
            if not isinstance(node, dict):
                continue
            if node.get("type") == "skill" and not get_skill(
                str(node.get("skill") or "")
            ):
                errors.append(
                    f"节点 {node.get('id')} 引用的技能不存在: {node.get('skill')}"
                )
            if node.get("type") == "shortcut" and not get_shortcut(
                str(node.get("shortcut") or "")
            ):
                errors.append(
                    f"节点 {node.get('id')} 引用的快捷指令不存在: {node.get('shortcut')}"
                )
    else:
        errors.append(f"未知资产类型: {kind}")

    try:
        size = len(json.dumps(payload, ensure_ascii=False))
        if size > 200_000:
            errors.append("草稿不能超过 200000 字符")
    except (TypeError, ValueError):
        errors.append("草稿必须可序列化为 JSON")
    secrets_found = _secret_paths(payload)
    if secrets_found:
        errors.append(
            "含疑似明文凭据，请改用参数占位符: " + ", ".join(secrets_found[:5])
        )
    if kind == "workflow" and len(payload.get("nodes") or []) > 50:
        errors.append("工作流节点不能超过 50 个")
    return {
        "ok": not errors,
        "errors": list(dict.fromkeys(errors)),
        "warnings": warnings,
        "checked_at": datetime.now().isoformat(),
    }


def candidate_fields(kind: str, payload: dict) -> tuple[str, dict, list]:
    """同步旧列表字段，新发布逻辑始终以 payload_json 为准。"""
    params = payload.get("params") or {}
    if kind == "skill":
        return str(payload.get("body") or ""), params, []
    if kind == "shortcut":
        return str(payload.get("script_text") or ""), params, []
    nodes = payload.get("nodes") or []
    scripts = [
        str((n.get("script") or {}).get("text") or "")
        for n in nodes
        if isinstance(n, dict) and n.get("type") == "script"
    ]
    return "\n".join(scripts), params, nodes
