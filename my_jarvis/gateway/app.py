"""Gateway FastAPI 装配。"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import secrets
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit

if __name__ == "__main__":
    sys.modules["my_jarvis.gateway.app"] = sys.modules[__name__]


def _config_base_urls(m: dict) -> list[str]:
    """models 段里所有模型/网关/别名的 base_url（含旧扁平配置）——非官方端点判定用。"""
    urls = [m.get("base_url") or ""]
    for _a in ("strong", "light"):
        _aa = m.get(_a)
        if isinstance(_aa, dict):
            urls.append(_aa.get("base_url") or "")
    for _g in m.get("gateways") or []:
        if isinstance(_g, dict):
            urls.append(_g.get("base_url") or "")
    for _it in m.get("items") or []:
        if isinstance(_it, dict):
            urls.append(_it.get("base_url") or "")
    return urls


def _relay_configured() -> bool:
    env_url = os.environ.get("OPENAI_BASE_URL", "")
    if env_url and "api.openai.com" not in env_url:
        return True
    try:
        import yaml as _yaml

        home_cfg = Path.home() / ".my-jarvis" / "config" / "jarvis.yaml"
        cfg_path = (
            home_cfg
            if home_cfg.exists()
            else (
                Path(__file__).resolve().parent.parent.parent / "config" / "jarvis.yaml"
            )
        )
        m = (_yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}).get(
            "models"
        ) or {}
        return any(u and "api.openai.com" not in u for u in _config_base_urls(m))
    except Exception:
        return False


if _relay_configured():
    os.environ["OPENAI_AGENTS_DISABLE_TRACING"] = "1"

from contextlib import asynccontextmanager

import yaml
from fastapi import (
    Depends,
    FastAPI,
    File,
    Form,
    Header,
    HTTPException,
    Request,
    UploadFile,
    WebSocket,
    WebSocketDisconnect,
)
from fastapi.responses import FileResponse
from pydantic import BaseModel

from my_jarvis.gateway.logsetup import setup_logging
from my_jarvis.gateway.paths import (
    CONFIG_DIR,
    DATA_DIR,
    LOG_DIR,
    TOKEN_PATH,
    ensure_dirs,
)
from my_jarvis.gateway.permission import PermissionEngine
from my_jarvis.gateway.protocol import (
    Entrance,
    InboundMessage,
    OutboundMessage,
    OutboundType,
)
from my_jarvis.gateway.router import MessageRouter
from my_jarvis.gateway.scheduler import JarvisScheduler
from my_jarvis.gateway.store import Store
from my_jarvis.netpolicy import is_private_host, plain_http_problem
from my_jarvis.tools.confirmbus import notify

_STARTED_AT = time.time()


def _webui_version() -> str:
    """webui 静态资源指纹（相对路径 + mtime 的哈希）。

    每次 /api/status 现算（几十次 stat，开销可忽略）——此前在启动时算一次
    并缓存：网关进程不重启时 JS 落盘更新不反映到指纹，已打开的页面永远
    等不到自动刷新，用户在旧页面上验证新修复全部落空。
    """
    import hashlib

    root = Path(__file__).parent.parent / "webui"
    h = hashlib.sha256()
    try:
        for f in sorted(root.rglob("*")):
            if f.is_file():
                h.update(f.relative_to(root).as_posix().encode("utf-8"))
                h.update(str(f.stat().st_mtime_ns).encode("utf-8"))
    except OSError:
        pass
    return h.hexdigest()[:12]


log = logging.getLogger("jarvis.gateway")


def load_config() -> dict:
    ensure_dirs()
    cfg_path = CONFIG_DIR / "jarvis.yaml"
    if not cfg_path.exists():
        default = Path(__file__).parent.parent.parent / "config" / "jarvis.yaml"
        cfg_path.write_text(default.read_text(encoding="utf-8"), encoding="utf-8")
    return yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}


CFG = load_config()


def _harden_dir(path: Path) -> None:
    """数据/日志目录收紧到仅属主可进（POSIX）：里面有 token、对话与工具输出日志。"""
    if sys.platform == "win32":
        return
    try:
        if path.is_dir() and (path.stat().st_mode & 0o077):
            os.chmod(path, 0o700)
    except OSError:
        log.warning("cannot tighten permissions of %s", path)


if not TOKEN_PATH.exists():
    TOKEN_PATH.write_text(secrets.token_hex(24), encoding="utf-8")
if sys.platform != "win32":
    try:
        os.chmod(TOKEN_PATH, 0o600)
    except OSError:
        pass
TOKEN = TOKEN_PATH.read_text(encoding="utf-8").strip() if TOKEN_PATH.exists() else ""
for _d in (DATA_DIR, LOG_DIR):
    _harden_dir(_d)


def auth(x_jarvis_token: str | None = Header(default=None)) -> None:
    if not x_jarvis_token or not secrets.compare_digest(x_jarvis_token, TOKEN):
        raise HTTPException(401, "invalid token")


@asynccontextmanager
async def _lifespan(app: FastAPI):
    try:
        scheduler.start()
    except Exception:
        log.warning("scheduler not started in this environment", exc_info=True)
    for ent in ("web", "cli", "wecom", "whatsapp"):
        try:
            store.default_workspace(ent)
        except Exception:
            log.warning("default workspace init failed for %s", ent, exc_info=True)
    hb = CFG.get("heartbeat") or {}
    if hb.get("enabled") and hb.get("prompt") and hb.get("cron"):
        try:
            scheduler.register_heartbeat(
                hb["cron"], hb["prompt"], hb.get("entrance", "web")
            )
            log.info("heartbeat registered: cron=%r", hb["cron"])
        except Exception as e:  # noqa: BLE001
            log.warning("heartbeat cron invalid: %s", e)
    from my_jarvis.shortcuts import recording as _recording

    try:
        await _recording.recover()
    except Exception:
        log.warning("recording recover failed", exc_info=True)
    from my_jarvis.devzones.runner import RUNNER as _agent_runner

    try:
        await _agent_runner.recover(store)
    except Exception:
        log.warning("agent run recover failed", exc_info=True)
    from my_jarvis.entrances.wecom import WECOM_BOT

    try:
        if WECOM_BOT.maybe_start(router):
            log.info("wecom bot long-connection starting")
    except Exception:
        log.warning("wecom bot start failed", exc_info=True)
    from my_jarvis.entrances.whatsapp import WA_BRIDGE

    try:
        WA_BRIDGE.maybe_start(router)
    except Exception:
        log.warning("whatsapp bridge start failed", exc_info=True)
    from my_jarvis.connectors.manager import MANAGER

    try:
        await MANAGER.start()
    except Exception:
        log.warning("connector startup failed", exc_info=True)
    # 知识库：重启恢复 + 每 6 小时同步（复用现有 cron 定时任务，固定 id 保证幂等）。
    try:
        from my_jarvis.knowledge import DEFAULT_SYNC_CRON
        from my_jarvis.knowledge import sync as kb_sync

        kb_sync.startup_recover()
        kb_cron = str(
            (CFG.get("knowledge") or {}).get("sync_cron") or DEFAULT_SYNC_CRON
        )
        scheduler.add(
            kb_cron, "knowledge_sync", {}, sid="kb-sync-6h", name="知识库同步"
        )
        _kb_task = asyncio.create_task(kb_sync.startup_sync_missing())
        _kb_task.add_done_callback(lambda t: None if t.cancelled() else t.exception())
    except Exception:
        log.warning("knowledge sync not scheduled", exc_info=True)
    try:
        from my_jarvis.skills.market import seed_curated_skills

        _seed_task = asyncio.create_task(seed_curated_skills())
        _seed_task.add_done_callback(lambda t: None if t.cancelled() else t.exception())
    except Exception:
        log.warning("curated skill seed not scheduled", exc_info=True)
    # Memory extraction loop: periodically scan for new conversations, refine preferences/conventions -> save_memory
    # (silent under pytest / JARVIS_NO_SEED / when disabled via config; never blocks startup)
    try:
        from my_jarvis.tools.memory import memory_extraction_loop

        _mem_task = asyncio.create_task(memory_extraction_loop(engine=engine))
        _mem_task.add_done_callback(lambda t: None if t.cancelled() else t.exception())
    except Exception:
        log.warning("memory extraction loop not scheduled", exc_info=True)
    yield
    try:
        from my_jarvis.tools.base import kill_all

        await kill_all()
    except Exception:  # noqa: BLE001
        pass
    try:
        await MANAGER.stop()
    except Exception:  # noqa: BLE001
        pass
    try:
        from my_jarvis.entrances.wecom import WECOM_BOT

        await WECOM_BOT.stop()
    except Exception:  # noqa: BLE001
        pass
    try:
        from my_jarvis.entrances.whatsapp import WA_BRIDGE

        await WA_BRIDGE.stop()
    except Exception:  # noqa: BLE001
        pass
    try:
        scheduler.stop()
    except Exception:  # noqa: BLE001
        pass


app = FastAPI(title="my-jarvis gateway", lifespan=_lifespan)
store = Store(DATA_DIR / "jarvis.db")
perm_path = CONFIG_DIR / "permissions.yaml"
if not perm_path.exists():
    perm_path.write_text(
        (Path(__file__).parent.parent.parent / "config" / "permissions.yaml").read_text(
            encoding="utf-8"
        ),
        encoding="utf-8",
    )
engine = PermissionEngine(perm_path)

_ws_clients: list[WebSocket] = []


async def broadcast(out: OutboundMessage) -> None:
    dead = []
    for ws in _ws_clients:
        try:
            await ws.send_text(
                json.dumps(out.model_dump(), default=str, ensure_ascii=False)
            )
        except Exception:
            dead.append(ws)
    for ws in dead:
        _ws_clients.remove(ws)
    if out.entrance in (Entrance.wecom, Entrance.whatsapp):
        # 外部 IM 不支持逐 token 刷屏：仅投递完整消息，跳过流式增量、状态条与高频工具进度事件
        if out.type in (
            OutboundType.stream_delta,
            OutboundType.tool_event,
            OutboundType.status,
        ):
            return
        try:
            if out.entrance == Entrance.wecom:
                from my_jarvis.channels.registry import bound

                if bound("wecom"):
                    from my_jarvis.entrances.wecom import WECOM_BOT

                    await WECOM_BOT.deliver(out.text, out.session_id or "")
            else:
                from my_jarvis.channels.registry import bound

                if bound("whatsapp"):
                    from my_jarvis.entrances.whatsapp import WA_BRIDGE

                    await WA_BRIDGE.deliver(out.text, out.session_id or "")
        except Exception as e:  # noqa: BLE001
            log.warning("channel send failed: %s", e)


router = MessageRouter(
    store,
    engine,
    broadcast,
    confirm_timeout_min=int(CFG.get("confirm", {}).get("default_timeout_min", 10)),
)
scheduler = JarvisScheduler(router)

_WS_MAX_INFLIGHT = 8


def _ws_origin_ok(ws: WebSocket) -> bool:
    """浏览器发起的 WS 握手带 Origin：只接受与本站同源的，防跨站劫持
    （WebSocket 握手不受 CORS 约束）。非浏览器客户端不带 Origin，照旧只凭 token。"""
    origin = ws.headers.get("origin")
    if not origin:
        return True
    try:
        o = urlsplit(origin)
    except ValueError:
        return False
    if not o.netloc:
        return False
    hosts = {
        h.strip().lower()
        for h in (ws.headers.get("host"), ws.headers.get("x-forwarded-host"))
        if h
    }
    return o.netloc.lower() in hosts


_ACTIVE_CHAT_TASKS: dict[str, set[asyncio.Task]] = {}


def _cancel_workspace_tasks(workspace_id: str) -> int:
    """取消指定工作区正在进行的聊天任务，返回取消数量。"""
    tasks = list(_ACTIVE_CHAT_TASKS.get(workspace_id) or ())
    cancelled = 0
    for t in tasks:
        if not t.done():
            t.cancel()
            cancelled += 1
    return cancelled


@app.post("/api/workspaces/{wid}/cancel")
async def workspace_cancel(wid: str, _: None = Depends(auth)) -> dict:
    n = _cancel_workspace_tasks(wid)
    return {"ok": True, "cancelled": n}


@app.websocket("/api/ws")
async def ws_endpoint(ws: WebSocket) -> None:
    if not _ws_origin_ok(ws):
        await ws.close(code=4403)
        return
    supplied = ws.query_params.get("token", "")
    if not TOKEN or not secrets.compare_digest(supplied, TOKEN):
        await ws.close(code=4401)
        return
    await ws.accept()
    _ws_clients.append(ws)
    pending: set[asyncio.Task] = set()
    try:
        while True:
            raw = await ws.receive_text()
            try:
                data = json.loads(raw)
            except Exception as e:  # noqa: BLE001
                await ws.send_text(
                    json.dumps({"type": "error", "text": f"bad message: {e}"})
                )
                continue
            if isinstance(data, dict) and data.get("type") == "cancel":
                wid = str(data.get("workspace_id") or data.get("session_id") or "")
                n = _cancel_workspace_tasks(wid) if wid else 0
                await ws.send_text(
                    json.dumps(
                        {
                            "type": "cancelled",
                            "session_id": wid,
                            "cancelled": n,
                            "text": "已停止当前执行" if n else "当前没有正在执行的任务",
                        },
                        ensure_ascii=False,
                    )
                )
                continue
            try:
                msg = InboundMessage(**data)
            except Exception as e:  # noqa: BLE001
                await ws.send_text(
                    json.dumps({"type": "error", "text": f"bad message: {e}"})
                )
                continue
            if len(pending) >= _WS_MAX_INFLIGHT:
                await ws.send_text(
                    json.dumps(
                        {"type": "error", "text": "忙碌：并发消息过多，请稍后再发"}
                    )
                )
                continue
            wid = msg.workspace_id or msg.session_id or ""

            async def _run_msg(m: InboundMessage = msg, target_wid: str = wid) -> None:
                try:
                    await router.handle(m)
                except asyncio.CancelledError:
                    try:
                        await ws.send_text(
                            json.dumps(
                                {
                                    "type": "cancelled",
                                    "session_id": target_wid,
                                    "text": "已停止当前执行",
                                },
                                ensure_ascii=False,
                            )
                        )
                    except Exception:  # noqa: BLE001
                        log.debug("ws send cancelled notice failed", exc_info=True)

            task = asyncio.create_task(_run_msg())
            pending.add(task)
            if wid:
                _ACTIVE_CHAT_TASKS.setdefault(wid, set()).add(task)

            def _cleanup(t: asyncio.Task, target_wid: str = wid) -> None:
                pending.discard(t)
                if target_wid and target_wid in _ACTIVE_CHAT_TASKS:
                    _ACTIVE_CHAT_TASKS[target_wid].discard(t)
                    if not _ACTIVE_CHAT_TASKS[target_wid]:
                        _ACTIVE_CHAT_TASKS.pop(target_wid, None)

            task.add_done_callback(_cleanup)
    except WebSocketDisconnect:
        pass
    finally:
        if ws in _ws_clients:
            _ws_clients.remove(ws)


class ChatIn(BaseModel):
    text: str
    workspace_id: str | None = None
    session_id: str | None = None
    entrance: str = "web"


@app.post("/api/chat")
async def chat(body: ChatIn, _: None = Depends(auth)) -> dict:
    """同步单发：等 agent 跑完（含确认等待）并返回回复，便于脚本化集成。"""
    msg = InboundMessage(
        entrance=Entrance(body.entrance),
        workspace_id=body.workspace_id or body.session_id,
        text=body.text,
    )
    out = await router.handle(msg)
    return {
        "ok": True,
        "reply": out.text,
        "workspace_id": out.session_id,
        "session_id": out.session_id,
    }


class WorkspaceIn(BaseModel):
    name: str = ""
    type: str = "ephemeral"
    description: str = ""
    workdir: str = ""
    notes: str = ""
    pinned_skills: list[str] = []
    auto_compact: bool | None = None  # None=不改动；True=上下文超阈值自动压缩


def _ws_brief(ws: dict) -> dict:
    return {
        k: ws.get(k)
        for k in (
            "id",
            "name",
            "type",
            "description",
            "workdir",
            "notes",
            "pinned_skills",
            "status",
            "message_count",
            "auto_compact",
            "created_at",
            "last_active_at",
            "members",
            "muted",
            "auto_relay",
            "max_rounds",
            "discussion_mode",
        )
    }


def _attach_ctx(brief: dict, usage: dict | None = None) -> dict:
    """附上下文规模（agent 会话历史，token 为启发式估算）。

    usage=sessions_usage() 一次全量聚合；列表传共享结果避免逐条重查。
    """
    from my_jarvis.agent.context import context_window_tokens, sessions_usage
    from my_jarvis.gateway.session import sanitize_session_id

    if usage is None:
        usage = sessions_usage()
    ctx = usage.get(sanitize_session_id(str(brief["id"]))) or {
        "items": 0,
        "chars": 0,
        "tokens": 0,
    }
    window = context_window_tokens()
    ctx["window"] = window
    ctx["percent"] = round(ctx["tokens"] / window * 100, 1) if window else 0
    brief["context"] = ctx
    return brief


@app.get("/api/workspaces")
async def workspaces_list(type: str | None = None, _: None = Depends(auth)) -> list:
    from my_jarvis.agent.context import sessions_usage

    usage = sessions_usage()
    if type:
        items = store.list_workspaces(type)
    else:
        # 默认列表不含 Bot 会话——它们在「机器人」页查看
        items = [
            w
            for w in store.list_workspaces()
            if w.get("type") not in ("bot", "bot_group")
        ]
    return [_attach_ctx(_ws_brief(w), usage) for w in items]


@app.post("/api/workspaces")
async def workspace_create(body: WorkspaceIn, _: None = Depends(auth)) -> dict:
    if body.type not in ("ephemeral", "project"):
        raise HTTPException(400, "type 须为 ephemeral|project")
    raw_name = body.name or ""
    if raw_name and not raw_name.strip():
        raise HTTPException(400, "工作区名称不能为空白")
    ws = store.create_workspace(
        raw_name.strip() or ("新项目" if body.type == "project" else "新会话"),
        body.type,
        description=body.description,
        workdir=body.workdir,
        notes=body.notes,
        pinned_skills=body.pinned_skills,
        entrance="web",
        auto_compact=int(bool(body.auto_compact)),
    )
    return {"ok": True, "workspace": _attach_ctx(_ws_brief(ws))}


@app.get("/api/workspaces/{ws_id}")
async def workspace_get(ws_id: str, _: None = Depends(auth)) -> dict:
    ws = store.workspace(ws_id)
    if ws is None:
        raise HTTPException(404, "workspace not found")
    return _attach_ctx(_ws_brief(ws))


@app.put("/api/workspaces/{ws_id}")
async def workspace_update(
    ws_id: str, body: WorkspaceIn, _: None = Depends(auth)
) -> dict:
    clean_name: str | None = None
    if body.name:
        if not body.name.strip():
            raise HTTPException(400, "工作区名称不能为空白")
        clean_name = body.name.strip()
    ws = store.update_workspace(
        ws_id,
        name=clean_name,
        description=body.description or None,
        workdir=body.workdir or None,
        notes=body.notes or None,
        pinned_skills=body.pinned_skills or None,
        auto_compact=(
            int(body.auto_compact) if body.auto_compact is not None else None
        ),
    )
    if ws is None:
        raise HTTPException(404, "workspace not found")
    return {"ok": True, "workspace": _attach_ctx(_ws_brief(ws))}


@app.delete("/api/workspaces/{ws_id}")
async def workspace_delete(ws_id: str, _: None = Depends(auth)) -> dict:
    if not store.delete_workspace(ws_id):
        raise HTTPException(404, "workspace not found")
    return {"ok": True}


@app.get("/api/workspaces/{ws_id}/history")
async def workspace_history(
    ws_id: str, limit: int = 200, _: None = Depends(auth)
) -> list:
    """工作区对话历史（聊天页回放；按时间升序）。"""
    return store.chat_history(ws_id, limit=max(1, min(limit, 500)))


@app.post("/api/workspaces/{ws_id}/context/clear")
async def workspace_context_clear(ws_id: str, _: None = Depends(auth)) -> dict:
    """清除上下文：agent 会话历史清空（聊天记录保留，agent 从零开始记）。"""
    if store.workspace(ws_id) is None:
        raise HTTPException(404, "workspace not found")
    from my_jarvis.agent.context import _maybe_await

    await _maybe_await(router.sessions.get(ws_id).clear_session())
    return {"ok": True}


@app.post("/api/workspaces/{ws_id}/context/compact")
async def workspace_context_compact(ws_id: str, _: None = Depends(auth)) -> dict:
    """压缩上下文：LLM 按规则分流——稳定事实存入长期记忆（upsert），连续状态
    以单条摘要替换全部历史（有损；返回压缩前后规模与已存记忆清单）。"""
    if store.workspace(ws_id) is None:
        raise HTTPException(404, "workspace not found")
    from my_jarvis.agent.context import compact_session

    try:
        return await compact_session(
            router.sessions.get(ws_id), store=store, workspace_id=ws_id
        )
    except RuntimeError as e:
        return {"ok": False, "error": str(e)}


# ── 机器人（Bots）：角色化实体 CRUD + 专属会话对话 ──


class BotIn(BaseModel):
    name: str = ""
    title: str = ""
    description: str = ""
    greeting: str = ""
    avatar_emoji: str = "🤖"
    avatar_color: str = ""
    model_id: str = ""
    status: str = "active"
    is_primary: bool = False


def _enforce_single_primary(bot_id: str) -> None:
    """全局唯一幕僚长：置位时清掉其他 Bot 的标记。"""
    if store.bot(bot_id) and (store.bot(bot_id) or {}).get("is_primary"):
        for other in store.list_bots():
            if other["id"] != bot_id and other.get("is_primary"):
                store.update_bot(other["id"], is_primary=0)


def _validate_bot_body(body: BotIn, exclude_id: str = "") -> dict:
    from my_jarvis.bots.profile import validate_bot

    clean, err = validate_bot(body.model_dump(), store=store, exclude_id=exclude_id)
    if err:
        raise HTTPException(400, err)
    return clean


@app.get("/api/bots/templates")
async def bots_templates(_: None = Depends(auth)) -> dict:
    """人设模板目录（只读）：分组 + 轻量卡片；「以此创建」再取详情。"""
    from my_jarvis.bots.profile import (
        list_templates,
        persona_source,
        template_divisions,
    )

    return {
        "items": list_templates(),
        "divisions": template_divisions(),
        "source": persona_source(),
    }


@app.get("/api/bots/templates/{template_id}")
async def bots_template_detail(template_id: str, _: None = Depends(auth)) -> dict:
    """人设模板详情：完整正文/开场白/头像字段，可直接填入新建机器人表单。"""
    from my_jarvis.bots.profile import get_template

    tpl = get_template(template_id)
    if tpl is None:
        raise HTTPException(404, "模板不存在")
    return tpl


@app.get("/api/bots/export")
async def bots_export(_: None = Depends(auth)) -> dict:
    """导出全部 Bot 档案（不含 id/时间戳/头像文件）。"""
    from my_jarvis.bots.profile import EXPORT_FIELDS

    return {
        "format": "jarvis-bots-export",
        "version": 1,
        "exported_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "bots": [{k: b.get(k) for k in EXPORT_FIELDS} for b in store.list_bots()],
    }


class BotImportIn(BaseModel):
    bots: list[dict] = []
    mode: str = "skip"  # skip | overwrite


@app.post("/api/bots/import")
async def bots_import(body: BotImportIn, _: None = Depends(auth)) -> dict:
    """导入 Bot 档案：同名处理 = 跳过或覆盖（覆盖仅更新档案字段）。"""
    if body.mode not in ("skip", "overwrite"):
        raise HTTPException(400, "mode 须为 skip|overwrite")
    from my_jarvis.bots.profile import validate_bot

    created = updated = skipped = 0
    errors: list[str] = []
    for raw in body.bots[:50]:
        if not isinstance(raw, dict):
            continue
        existing = store.get_bot_by_name(str(raw.get("name") or ""))
        if existing and body.mode == "skip":
            skipped += 1
            continue
        clean, err = validate_bot(raw)  # 唯一性在上方按名处理，不在此校验
        if err:
            errors.append(f"{raw.get('name') or '(未命名)'}: {err}")
            continue
        if existing:
            store.update_bot(existing["id"], **clean)
            updated += 1
        else:
            store.create_bot(**clean)
            created += 1
    store.audit(
        "web",
        "bots",
        "import_bots",
        {"created": created, "updated": updated, "skipped": skipped},
        "allow",
        "bots",
    )
    return {
        "ok": True,
        "created": created,
        "updated": updated,
        "skipped": skipped,
        "errors": errors[:10],
    }


@app.get("/api/bots")
async def bots_list(_: None = Depends(auth)) -> list:
    return store.list_bots()


@app.post("/api/bots")
async def bots_create(body: BotIn, _: None = Depends(auth)) -> dict:
    clean = _validate_bot_body(body)
    bot = store.create_bot(**clean)
    _enforce_single_primary(bot["id"])
    store.audit(
        "web",
        bot["id"],
        "create_bot",
        {"bot_id": bot["id"], "name": bot["name"]},
        "allow",
        "bots",
    )
    return {"ok": True, "bot": bot}


@app.get("/api/bots/{bot_id}")
async def bot_get(bot_id: str, _: None = Depends(auth)) -> dict:
    bot = store.bot(bot_id)
    if bot is None:
        raise HTTPException(404, "bot not found")
    return bot


@app.put("/api/bots/{bot_id}")
async def bot_update(bot_id: str, body: BotIn, _: None = Depends(auth)) -> dict:
    if store.bot(bot_id) is None:
        raise HTTPException(404, "bot not found")
    clean = _validate_bot_body(body, exclude_id=bot_id)
    bot = store.update_bot(bot_id, **clean)
    if bot is None:
        raise HTTPException(404, "bot not found")
    _enforce_single_primary(bot_id)
    store.audit("web", bot_id, "update_bot", {"name": bot["name"]}, "allow", "bots")
    return {"ok": True, "bot": bot}


@app.delete("/api/bots/{bot_id}")
async def bot_delete(bot_id: str, _: None = Depends(auth)) -> dict:
    bot = store.bot(bot_id)
    if bot is None:
        raise HTTPException(404, "bot not found")
    store.delete_bot(bot_id)
    if bot.get("avatar_image"):  # 级联清理头像文件（best-effort）
        try:
            from my_jarvis.gateway.paths import DATA_DIR

            p = DATA_DIR / str(bot["avatar_image"])
            if p.parent.name == "avatars" and p.is_file():
                p.unlink()
        except OSError:
            pass
    store.audit("web", bot_id, "delete_bot", {"name": bot["name"]}, "allow", "bots")
    return {"ok": True}


class BotChatIn(BaseModel):
    text: str


@app.post("/api/bots/{bot_id}/chat")
async def bot_chat(bot_id: str, body: BotChatIn, _: None = Depends(auth)) -> dict:
    """HTTP 单发兜底（WS 不可用时）；复用 router.handle 按 Bot 会话分流。"""
    if store.bot(bot_id) is None:
        raise HTTPException(404, "bot not found")
    msg = InboundMessage(entrance=Entrance.web, workspace_id=bot_id, text=body.text)
    out = await router.handle(msg)
    return {"ok": True, "reply": out.text, "workspace_id": out.session_id}


# ── 机器人群聊（Bot Groups）：2–6 个 Bot 的共享可见对话空间 ──


class BotGroupIn(BaseModel):
    name: str = ""
    bot_ids: list[str] = []
    muted: list[str] = []
    auto_relay: bool | None = None
    max_rounds: int | None = None
    discussion_mode: str | None = None


def _group_view(ws: dict) -> dict:
    """群聊视图：workspace 概要 + 成员 Bot 简档（前端渲染头像/禁言用）。"""
    keys = (
        "id",
        "name",
        "title",
        "avatar_emoji",
        "avatar_color",
        "avatar_image",
        "capabilities",
        "status",
    )
    members = []
    for bid in ws.get("members") or []:
        b = store.bot(bid)
        if b:
            members.append({k: b.get(k) for k in keys})
    return {**_ws_brief(ws), "members": members}


def _validate_group_members(bot_ids: list[str]) -> list[str]:
    ids = list(dict.fromkeys(str(b) for b in bot_ids if str(b).strip()))
    if not 2 <= len(ids) <= 6:
        raise HTTPException(400, "群聊成员须为 2–6 个机器人（去重后）")
    for bid in ids:
        if store.bot(bid) is None:
            raise HTTPException(400, f"机器人不存在: {bid}")
    return ids


@app.get("/api/bot-groups")
async def bot_groups_list(_: None = Depends(auth)) -> list:
    return [_group_view(w) for w in store.list_workspaces("bot_group")]


@app.post("/api/bot-groups")
async def bot_group_create(body: BotGroupIn, _: None = Depends(auth)) -> dict:
    import uuid

    ids = _validate_group_members(body.bot_ids)
    name = (body.name or "").strip() or "新群聊"
    gid = f"bgrp-{uuid.uuid4().hex[:8]}"
    store.create_workspace(name, "bot_group", entrance="web", ws_id=gid)
    mode = (body.discussion_mode or "smart").strip().lower()
    if mode not in ("smart", "roundtable", "mention_only"):
        raise HTTPException(400, "discussion_mode 须为 smart|roundtable|mention_only")
    store.update_workspace(
        gid,
        members=ids,
        auto_relay=int(body.auto_relay)
        if body.auto_relay is not None
        else (0 if mode == "mention_only" else 1),
        max_rounds=body.max_rounds if body.max_rounds else None,
        discussion_mode=mode,
    )
    store.audit(
        "web",
        gid,
        "create_bot_group",
        {"group_id": gid, "name": name, "members": ids},
        "allow",
        "bots",
    )
    return {"ok": True, "group": _group_view(store.workspace(gid) or {})}


@app.get("/api/bot-groups/{gid}")
async def bot_group_get(gid: str, _: None = Depends(auth)) -> dict:
    ws = store.workspace(gid)
    if ws is None or ws.get("type") != "bot_group":
        raise HTTPException(404, "bot group not found")
    return _group_view(ws)


@app.put("/api/bot-groups/{gid}")
async def bot_group_update(gid: str, body: BotGroupIn, _: None = Depends(auth)) -> dict:
    ws = store.workspace(gid)
    if ws is None or ws.get("type") != "bot_group":
        raise HTTPException(404, "bot group not found")
    fields: dict = {}
    if (body.name or "").strip():
        fields["name"] = body.name.strip()
    if body.bot_ids:
        fields["members"] = _validate_group_members(body.bot_ids)
    if body.muted is not None:  # 空列表 = 清空禁言
        fields["muted"] = [str(m) for m in body.muted if str(m).strip()]
    if body.auto_relay is not None:
        fields["auto_relay"] = int(body.auto_relay)
    if body.max_rounds is not None:
        fields["max_rounds"] = max(1, min(int(body.max_rounds), 10))
    if body.discussion_mode is not None:
        mode = body.discussion_mode.strip().lower()
        if mode not in ("smart", "roundtable", "mention_only"):
            raise HTTPException(
                400, "discussion_mode 须为 smart|roundtable|mention_only"
            )
        fields["discussion_mode"] = mode
        if mode == "mention_only" and body.auto_relay is None:
            fields["auto_relay"] = 0
        elif mode in ("smart", "roundtable") and body.auto_relay is None:
            fields["auto_relay"] = 1
    ws = store.update_workspace(gid, **fields) or store.workspace(gid)
    store.audit("web", gid, "update_bot_group", {"group_id": gid}, "allow", "bots")
    return {"ok": True, "group": _group_view(ws or {})}


@app.delete("/api/bot-groups/{gid}")
async def bot_group_delete(gid: str, _: None = Depends(auth)) -> dict:
    ws = store.workspace(gid)
    if ws is None or ws.get("type") != "bot_group":
        raise HTTPException(404, "bot group not found")
    store.delete_workspace(gid)
    store.audit("web", gid, "delete_bot_group", {"group_id": gid}, "allow", "bots")
    return {"ok": True}


@app.post("/api/bot-groups/{gid}/chat")
async def bot_group_chat(gid: str, body: BotChatIn, _: None = Depends(auth)) -> dict:
    """HTTP 单发兜底；返回最后一条 Bot 回复（实时多条经 WS 推送）。"""
    ws = store.workspace(gid)
    if ws is None or ws.get("type") != "bot_group":
        raise HTTPException(404, "bot group not found")
    msg = InboundMessage(entrance=Entrance.web, workspace_id=gid, text=body.text)
    out = await router.handle(msg)
    return {"ok": True, "reply": out.text, "workspace_id": out.session_id}


@app.post("/api/bots/{bot_id}/avatar")
async def bot_avatar_upload(
    bot_id: str, file: UploadFile, _: None = Depends(auth)
) -> dict:
    """上传头像（png/jpg/webp，≤5MB），存 DATA_DIR/bots/avatars/（不进静态挂载）。"""
    if store.bot(bot_id) is None:
        raise HTTPException(404, "bot not found")
    suffix = Path(file.filename or "").suffix.lower().lstrip(".")
    if suffix not in ("png", "jpg", "jpeg", "webp"):
        raise HTTPException(400, "头像仅支持 png/jpg/webp")
    data = await file.read()
    if not data:
        raise HTTPException(400, "头像内容为空")
    if len(data) > 5 * 1024 * 1024:
        raise HTTPException(400, "头像文件需 ≤ 5MB")
    from my_jarvis.gateway.paths import DATA_DIR

    avdir = DATA_DIR / "bots" / "avatars"
    avdir.mkdir(parents=True, exist_ok=True)
    for old in avdir.glob(bot_id + ".*"):  # 换格式时清掉旧文件
        old.unlink()
    rel = f"bots/avatars/{bot_id}.{suffix}"
    (DATA_DIR / rel).write_bytes(data)
    store.update_bot(bot_id, avatar_image=rel)
    store.audit("web", bot_id, "bot_avatar", {"bot_id": bot_id}, "allow", "bots")
    return {"ok": True, "avatar_image": rel}


@app.get("/api/bots/{bot_id}/avatar")
async def bot_avatar_get(
    bot_id: str,
    token: str | None = None,
    x_jarvis_token: str | None = Header(default=None),
):
    """读取头像。<img> 无法带请求头：允许 ?token= 查询参数鉴权（与 WS 同口径）。"""
    supplied = token or x_jarvis_token
    if not supplied or not secrets.compare_digest(supplied, TOKEN):
        raise HTTPException(401, "invalid token")
    bot = store.bot(bot_id)
    if bot is None or not bot.get("avatar_image"):
        raise HTTPException(404, "avatar not found")
    from my_jarvis.gateway.paths import DATA_DIR

    p = (DATA_DIR / str(bot["avatar_image"])).resolve()
    if p.parent != (DATA_DIR / "bots" / "avatars").resolve() or not p.is_file():
        raise HTTPException(404, "avatar not found")
    return FileResponse(p)


class ConfirmIn(BaseModel):
    action_id: str
    decision: str


_APPROVE_DECISIONS = ("approve", "approve_session", "approve_run", "approve_always")


@app.post("/api/confirm")
async def confirm(body: ConfirmIn, _: None = Depends(auth)) -> dict:
    if body.decision not in _APPROVE_DECISIONS + ("reject",):
        raise HTTPException(
            400, f"decision must be one of {_APPROVE_DECISIONS + ('reject',)}"
        )
    approved = body.decision != "reject"
    row = store.decide(body.action_id, "approve" if approved else "reject")
    if not row:
        raise HTTPException(404, "action not found")
    if not row.get("applied", True):
        log.info("confirm %s ignored: already %s", body.action_id[:8], row["status"])
        return {"ok": False, "status": row["status"], "error": "该确认已处理或已过期"}
    notify(body.action_id, approved)
    extra = apply_extended_decision(body.decision, row)
    if approved:
        router.resume_core_task_async(row.get("session_id") or "")
    log.info("confirm %s → %s %s", body.action_id[:8], body.decision, extra or "")
    return {"ok": True, "status": row["status"], **({"grant": extra} if extra else {})}


def apply_extended_decision(decision: str, row: dict) -> str:
    """approve_session/run/always 的附加授予。返回授予描述（无附加授予→空串）。

    row 是 store.decide 返回的 pending 行：tool_call 的 JSON 串在 params_json 列
    （decide 返回 SELECT * 原始行；兼容个别调用方给的 params 键）。
    """
    if decision in ("approve", "reject"):
        return ""
    from my_jarvis.gateway import allowlist

    try:
        tc = json.loads(row.get("params") or row.get("params_json") or "{}")
    except Exception:  # noqa: BLE001
        tc = {}
    if decision == "approve_session":
        fp = allowlist.grant_session(row.get("session_id", ""), tc)
        return f"session:{fp}"
    if decision == "approve_run":
        ok = allowlist.grant_run(row["action_id"])
        return "run" if ok else "run:expired"
    if decision == "approve_always":
        try:
            rule = engine.learn_allow(tc)
        except ValueError as e:
            return f"always:failed:{e}"
        return f"always:{rule['match']}"
    return ""


@app.get("/api/confirm")
async def confirm_list(_: None = Depends(auth)) -> list:
    return store.pending_list()


@app.get("/api/scripts")
async def scripts_list(_: None = Depends(auth)) -> list:
    from my_jarvis.scripts import load_scripts

    return [_flow_brief(s) for s in load_scripts()]


class ScriptStatusIn(BaseModel):
    status: str  # active | disabled


@app.post("/api/scripts/{script_id}/status")
async def script_status(
    script_id: str, body: ScriptStatusIn, _: None = Depends(auth)
) -> dict:
    from my_jarvis.scripts.registry import set_script_status

    try:
        s = set_script_status(script_id, body.status)
    except ValueError as e:
        raise HTTPException(400, str(e))
    if s is None:
        # v2.2 拆分前的调用方（测试/脚本）可能传工作流 id——平滑回落到工作流状态端点
        return await _set_workflow_status(script_id, body.status)
    router.reload_scripts()
    return {"ok": True, "id": script_id, "status": body.status}


@app.post("/api/scripts/{script_id}/promote")
async def promote_script(script_id: str, _: None = Depends(auth)) -> dict:
    return await script_status(script_id, ScriptStatusIn(status="active"), _)


@app.delete("/api/scripts/{script_id}")
async def script_delete(script_id: str, _: None = Depends(auth)) -> dict:
    from my_jarvis.scripts.registry import delete_script

    if not delete_script(script_id):
        raise HTTPException(400, "仅用户配置目录脚本可删除（内置请用禁用）")
    router.reload_scripts()
    return {"ok": True}


async def _set_workflow_status(wf_id: str, status: str) -> dict:
    from my_jarvis.workflow import get_workflow, write_workflow

    if status not in ("active", "candidate", "disabled"):
        raise HTTPException(400, "status 须为 active/candidate/disabled")
    w = get_workflow(wf_id)
    if w is None:
        raise HTTPException(404, "workflow not found")
    from my_jarvis.gateway import paths as gw_paths

    if w.root.parent != gw_paths.WORKFLOWS_DIR:
        raise HTTPException(400, "仅用户目录工作流可改状态")
    write_workflow(wf_id, {**w.manifest, "status": status})
    router.reload_scripts()
    scheduler.sync_workflow_triggers()
    return {"ok": True, "id": wf_id, "status": status}


class WorkflowStatusIn(BaseModel):
    status: str  # active | candidate | disabled


@app.post("/api/workflows/{wf_id}/status")
async def workflow_status(
    wf_id: str, body: WorkflowStatusIn, _: None = Depends(auth)
) -> dict:
    """工作流启用/禁用（用户目录工作流；脚本走 /api/scripts/{id}/status）。"""
    return await _set_workflow_status(wf_id, body.status)


class WorkflowRenameIn(BaseModel):
    new_id: str


@app.post("/api/workflows/{wf_id}/rename")
async def workflow_rename(
    wf_id: str, body: WorkflowRenameIn, _: None = Depends(auth)
) -> dict:
    """重命名工作流（改 id/目录名）；定时任务 wf:<id> 随后自动重同步。"""
    from my_jarvis.workflow import rename_workflow

    try:
        w = rename_workflow(wf_id, body.new_id)
    except ValueError as e:
        raise HTTPException(400, str(e))
    if w is None:
        raise HTTPException(404, "workflow not found")
    router.reload_scripts()
    scheduler.sync_workflow_triggers()
    return {"ok": True, "id": w.id, "old_id": wf_id}


@app.get("/api/candidates")
async def candidates(
    status: str | None = None, session_id: str | None = None, _: None = Depends(auth)
) -> list:
    return store.candidates(status, session_id=session_id)


class SessionIn2(BaseModel):
    session_id: str | None = None
    workspace_id: str | None = None
    target_kind: str | None = None
    message_limit: int = 40


class CandidateUpdateIn(BaseModel):
    description: str
    payload: dict


class CandidateRunIn(BaseModel):
    params: dict = {}


@app.post("/api/candidates/from-session")
async def candidates_from_session(body: SessionIn2, _: None = Depends(auth)) -> dict:
    """从会话提炼候选；未指定 target_kind 时保留旧版审计命令拼接行为。"""
    session_id = body.workspace_id or body.session_id
    if not session_id:
        raise HTTPException(400, "session_id 或 workspace_id 必填")
    if store.workspace(session_id) is None:
        raise HTTPException(404, "workspace not found")
    if body.target_kind is None:
        from my_jarvis.scripts import candidate_from_session

        cand = candidate_from_session(store, session_id)
        if not cand:
            raise HTTPException(404, "该会话无可提炼的成功步骤（命令执行成功才有记录）")
        return {"ok": True, "candidate": cand, "created": True}

    from my_jarvis.assets import distill_session

    try:
        cand, created = await distill_session(
            store,
            session_id,
            target_kind=body.target_kind,
            message_limit=body.message_limit,
        )
    except LookupError as e:
        raise HTTPException(404, str(e))
    except (ValueError, TypeError) as e:
        raise HTTPException(400, str(e))
    await broadcast(
        OutboundMessage(
            session_id=session_id,
            type=OutboundType.asset_candidate,
            candidate=cand,
            entrance=Entrance.web,
        )
    )
    return {"ok": True, "candidate": cand, "created": created}


@app.get("/api/candidates/{cid}")
async def candidate_get(cid: str, _: None = Depends(auth)) -> dict:
    cand = store.candidate(cid)
    if cand is None:
        raise HTTPException(404, "candidate not found")
    return cand


@app.put("/api/candidates/{cid}")
async def candidate_update(
    cid: str, body: CandidateUpdateIn, _: None = Depends(auth)
) -> dict:
    from my_jarvis.assets import update_candidate

    try:
        cand = update_candidate(store, cid, body.description, body.payload)
    except KeyError:
        raise HTTPException(404, "candidate not found")
    except (ValueError, TypeError) as e:
        raise HTTPException(400, str(e))
    return {"ok": True, "candidate": cand}


@app.post("/api/candidates/{cid}/validate")
async def candidate_validate(cid: str, _: None = Depends(auth)) -> dict:
    from my_jarvis.assets import revalidate_candidate

    try:
        validation = revalidate_candidate(store, cid)
    except KeyError:
        raise HTTPException(404, "candidate not found")
    return {"ok": validation["ok"], "validation": validation}


@app.post("/api/candidates/{cid}/dry-run")
async def candidate_dry_run(
    cid: str, body: CandidateRunIn, _: None = Depends(auth)
) -> dict:
    """候选只读演练；写入/破坏性步骤按既有 dry 语义跳过。"""
    from my_jarvis.assets import dry_run_candidate

    try:
        return await dry_run_candidate(store, cid, body.params, engine, broadcast)
    except KeyError:
        raise HTTPException(404, "candidate not found")
    except (ValueError, TypeError) as e:
        raise HTTPException(400, str(e))


@app.post("/api/candidates/{cid}/promote")
async def promote_candidate(cid: str, _: None = Depends(auth)) -> dict:
    """用户确认发布；新候选按 kind 分流，旧候选保持工作流转正行为。"""
    row = store.candidate(cid)
    if row is None:
        raise HTTPException(404, "candidate not found")
    kind = row.get("kind")
    try:
        if row.get("payload_json") and kind in ("skill", "shortcut", "workflow"):
            from my_jarvis.assets import publish_candidate

            result = publish_candidate(store, cid)
        else:
            from my_jarvis.scripts import promote_candidate as do_promote

            asset = do_promote(store, cid)
            result = {
                "ok": True,
                "script_id": asset.id,
                "id": asset.id,
                "kind": asset.kind,
                "description": asset.description,
                "status": asset.manifest.get("status"),
            }
            session_id = row.get("created_from_session") or ""
            store.audit(
                "web",
                session_id,
                "asset_candidate.publish",
                {"candidate_id": cid, "kind": asset.kind, "asset_id": asset.id},
                "allow",
                "user_confirmed_legacy",
                exit_code=0,
                workspace_id=session_id,
            )
    except FileExistsError as e:
        raise HTTPException(409, str(e))
    except (ValueError, TypeError) as e:
        raise HTTPException(400, str(e))
    router.reload_scripts()
    if result["kind"] == "workflow":
        try:
            scheduler.sync_workflow_triggers()
        except Exception:
            log.warning("workflow trigger sync skipped", exc_info=True)
    return result


@app.delete("/api/candidates/{cid}")
async def delete_candidate(cid: str, _: None = Depends(auth)) -> dict:
    row = store.candidate(cid)
    if not store.delete_candidate(cid):
        raise HTTPException(404, "candidate not found (或已转正不可删)")
    session_id = (row or {}).get("created_from_session") or ""
    store.audit(
        "web",
        session_id,
        "asset_candidate.delete",
        {"candidate_id": cid, "kind": (row or {}).get("kind")},
        "allow",
        "user_dismissed",
        exit_code=0,
        workspace_id=session_id,
    )
    return {"ok": True}


def _flow_brief(s) -> dict:
    common = {
        "id": s.id,
        "kind": s.kind,
        "description": s.description,
        "status": s.manifest.get("status"),
        "source": "user" if str(s.root).startswith(str(DATA_DIR)) else "builtin",
    }
    if s.kind == "skill":
        common["params"] = {}
    else:
        common["nodes"] = s.nodes
        common["start"] = s.manifest.get("start") or "start"
        common["steps"] = []
        common["on"] = s.on
        common["on_failure"] = s.on_failure
        common["risk"] = s.manifest.get("risk") or "write"
        common["params"] = s.params
        common["timeout"] = s.manifest.get("timeout", 1800)
    return common


class FlowTestIn(BaseModel):
    params: dict = {}
    mode: str = "dry"


def _valid_flow_id(sid: str | None) -> str:
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{2,63}", sid or ""):
        raise HTTPException(400, "id 须为 3-64 位小写字母/数字/连字符/下划线")
    return sid


@app.get("/api/skills")
async def skills_list(_: None = Depends(auth)) -> list:
    from my_jarvis.skills import load_skills

    return [
        {
            "name": s.name,
            "description": s.description,
            "status": s.status,
            "files": s.files,
            "body_len": len(s.body),
            "source": "user" if str(s.root).startswith(str(DATA_DIR)) else "builtin",
            "market_source": s.market_source,
            "git_url": s.git_url,
            "local_modified": s.local_modified,
        }
        for s in load_skills()
    ]


@app.get("/api/skills/{name}")
async def skill_get(name: str, _: None = Depends(auth)) -> dict:
    from my_jarvis.skills import get_skill

    s = get_skill(name)
    if s is None:
        raise HTTPException(404, "skill not found")
    return {
        "name": s.name,
        "description": s.description,
        "status": s.status,
        "body": s.body,
        "files": s.files,
        "source": "user" if str(s.root).startswith(str(DATA_DIR)) else "builtin",
        "market_source": s.market_source,
        "git_url": s.git_url,
        "local_modified": s.local_modified,
    }


class SkillDocIn(BaseModel):
    name: str | None = None
    description: str
    status: str = "active"
    body: str = ""


def _valid_skill_name(name: str | None) -> str:
    import re as _re

    if not name or not _re.fullmatch(r"[a-z0-9][a-z0-9-]{2,63}", name):
        raise HTTPException(400, "name 须为 3-64 位小写字母/数字/连字符")
    return name


@app.post("/api/skills")
async def skill_create(body: SkillDocIn, _: None = Depends(auth)) -> dict:
    """新建技能（SKILL.md 方法论文档）。"""
    from my_jarvis.skills import get_skill, validate_skill_doc, write_skill_doc

    data = {**body.model_dump(), "name": _valid_skill_name(body.name)}
    errs = validate_skill_doc(data)
    if errs:
        raise HTTPException(400, "; ".join(errs))
    if get_skill(data["name"]):
        raise HTTPException(409, f"技能 {data['name']} 已存在")
    write_skill_doc(data["name"], data)
    router.reload_scripts()
    return {"ok": True, "name": data["name"]}


@app.put("/api/skills/{name}")
async def skill_update(name: str, body: SkillDocIn, _: None = Depends(auth)) -> dict:
    from my_jarvis.skills import update_skill_doc

    try:
        s = update_skill_doc(name, body.model_dump())
    except ValueError as e:
        raise HTTPException(400, str(e))
    if s is None:
        raise HTTPException(404, "skill not found")
    router.reload_scripts()
    return {"ok": True, "name": name}


@app.delete("/api/skills/{name}")
async def skill_delete(name: str, _: None = Depends(auth)) -> dict:
    from my_jarvis.skills import delete_skill_doc

    if not delete_skill_doc(name):
        raise HTTPException(400, "仅用户目录技能可删除（内置请用禁用）")
    router.reload_scripts()
    return {"ok": True}


@app.post("/api/skills/{name}/status")
async def skill_status(
    name: str, body: ScriptStatusIn, _: None = Depends(auth)
) -> dict:
    from my_jarvis.skills import set_skill_status

    try:
        s = set_skill_status(name, body.status)
    except ValueError as e:
        raise HTTPException(400, str(e))
    if s is None:
        raise HTTPException(404, "skill not found")
    router.reload_scripts()
    return {"ok": True, "name": name, "status": body.status}


@app.get("/api/skills/{name}/file")
async def skill_file_get(name: str, path: str, _: None = Depends(auth)) -> dict:
    from my_jarvis.skills.market import read_skill_file_content

    try:
        return await asyncio.to_thread(read_skill_file_content, name, path)
    except ValueError as e:
        raise HTTPException(400, str(e))


class SkillFileIn(BaseModel):
    path: str
    content: str


@app.put("/api/skills/{name}/file")
async def skill_file_put(name: str, body: SkillFileIn, _: None = Depends(auth)) -> dict:
    """新建或修改技能包内文本文件（SKILL.md 要求合法 frontmatter）。"""
    from my_jarvis.skills.market import mark_skill_dirty, write_skill_file_content

    try:
        r = await asyncio.to_thread(
            write_skill_file_content, name, body.path, body.content
        )
        await asyncio.to_thread(mark_skill_dirty, name)
    except ValueError as e:
        raise HTTPException(400, str(e))
    router.reload_scripts()
    return {"ok": True, **r}


class SkillFromGitIn(BaseModel):
    url: str
    ref: str = ""
    path: str = ""
    name: str = ""
    force: bool = False


@app.post("/api/skills/from-git")
async def skill_from_git(body: SkillFromGitIn, _: None = Depends(auth)) -> dict:
    """从 git 仓库创建技能（整包安装，记录 url/ref/commit 供后续更新）。"""
    from my_jarvis.skills.gitops import install_from_git

    try:
        r = await asyncio.to_thread(
            install_from_git,
            body.url,
            body.ref or None,
            body.path or None,
            body.name or None,
            body.force,
        )
    except ValueError as e:
        raise HTTPException(400, str(e))
    except Exception as e:  # noqa: BLE001
        raise HTTPException(500, f"安装失败: {e}")
    router.reload_scripts()
    return {"ok": True, **r}


@app.get("/api/skills/{name}/update-check")
async def skill_update_check(name: str, _: None = Depends(auth)) -> dict:
    from my_jarvis.skills.gitops import check_update

    try:
        return await asyncio.to_thread(check_update, name)
    except ValueError as e:
        raise HTTPException(404, str(e))


@app.post("/api/skills/{name}/update")
async def skill_update_from_git(name: str, _: None = Depends(auth)) -> dict:
    from my_jarvis.skills.gitops import update_from_git

    try:
        r = await asyncio.to_thread(update_from_git, name)
    except ValueError as e:
        raise HTTPException(400, str(e))
    router.reload_scripts()
    return {"ok": True, **r}


@app.get("/api/market")
async def market_list(_: None = Depends(auth)) -> dict:
    """市场：源清单 + 全源技能扫描（git 源只读本地缓存，刷新需显式调用）。"""
    from my_jarvis.skills.market import market_sources, scan_market

    entries = scan_market()
    return {
        "sources": market_sources(),
        "skills": [
            {
                "name": e.skill.name,
                "description": e.skill.description,
                "source": e.source["name"],
                "source_type": e.source["type"],
                "files": e.skill.files,
                "installed": e.installed,
                "updatable": e.updatable,
            }
            for e in entries
        ],
    }


class MarketRefreshIn(BaseModel):
    source: str


@app.post("/api/market/refresh")
async def market_refresh(body: MarketRefreshIn, _: None = Depends(auth)) -> dict:
    from my_jarvis.skills.market import refresh_source

    return await refresh_source(body.source)


class MarketInstallIn(BaseModel):
    name: str
    source: str
    force: bool = False


@app.post("/api/market/install")
async def market_install(body: MarketInstallIn, _: None = Depends(auth)) -> dict:
    from my_jarvis.skills.market import install_from_market

    try:
        s = install_from_market(body.name, body.source, force=body.force)
    except ValueError as e:
        raise HTTPException(400, str(e))
    router.reload_scripts()
    return {"ok": True, "name": s.name}


class MarketUpdateIn(BaseModel):
    name: str


@app.post("/api/market/update")
async def market_update(body: MarketUpdateIn, _: None = Depends(auth)) -> dict:
    """更新市场技能：git 源先刷新缓存，刷新失败拒绝更新（绝不从旧缓存装）。"""
    from my_jarvis.skills import get_skill
    from my_jarvis.skills.market import market_sources, refresh_source, update_installed

    s = get_skill(body.name)
    if s is None:
        raise HTTPException(404, "skill not found")
    origin = s.market_source
    if not origin:
        raise HTTPException(400, f"技能 {body.name} 非市场安装，无来源可更新")
    src = next((x for x in market_sources() if x["name"] == origin), None)
    if src is None:
        raise HTTPException(400, f"来源 {origin} 已不存在，请在配置-技能市场恢复后重试")
    if src["type"] == "git":
        r = await refresh_source(origin)
        if not r.get("ok"):
            raise HTTPException(
                502, f"来源刷新失败，已拒绝从旧缓存更新：{r.get('detail')}"
            )
    try:
        s2 = update_installed(body.name)
    except ValueError as e:
        raise HTTPException(400, str(e))
    router.reload_scripts()
    return {"ok": True, "name": s2.name}


@app.post("/api/skills/upload")
async def skill_upload(file: UploadFile = File(...), _: None = Depends(auth)) -> dict:
    """上传 zip 技能包安装（根或唯一顶层目录须含 SKILL.md；附件随包入库）。"""
    import tempfile
    from pathlib import Path as _P

    from my_jarvis.skills.market import install_from_zip

    data = await file.read()
    if not data:
        raise HTTPException(400, "空文件")
    with tempfile.NamedTemporaryFile(suffix=".zip", delete=False) as f:
        f.write(data)
        tmp = _P(f.name)
    try:
        s = install_from_zip(tmp)
    except ValueError as e:
        tmp.unlink(missing_ok=True)
        raise HTTPException(400, str(e))
    except Exception as e:  # noqa: BLE001
        tmp.unlink(missing_ok=True)
        raise HTTPException(400, f"解包失败: {e}")
    finally:
        tmp.unlink(missing_ok=True)
    router.reload_scripts()
    return {"ok": True, "name": s.name, "files": s.files}


@app.post("/api/skills/{name}/files")
async def skill_add_file(
    name: str,
    file: UploadFile = File(...),
    path: str = Form(""),
    _: None = Depends(auth),
) -> dict:
    """向技能包添加附件（脚本/参考资料）。path 留空用上传文件名。"""
    from my_jarvis.skills.market import add_bundle_file

    rel = path.strip() or file.filename or "attachment.bin"
    content = await file.read()
    try:
        added = add_bundle_file(name, rel, content)
    except ValueError as e:
        raise HTTPException(400, str(e))
    router.reload_scripts()
    return {"ok": True, "path": added}


class BundleFileIn(BaseModel):
    path: str


@app.delete("/api/skills/{name}/files")
async def skill_del_file(
    name: str, body: BundleFileIn, _: None = Depends(auth)
) -> dict:
    from my_jarvis.skills.market import remove_bundle_file

    try:
        ok = remove_bundle_file(name, body.path)
    except ValueError as e:
        raise HTTPException(400, str(e))
    router.reload_scripts()
    return {"ok": ok}


@app.get("/api/workflows")
async def workflows_list(_: None = Depends(auth)) -> list:
    from my_jarvis.workflow import load_workflows

    return [_flow_brief(w) for w in load_workflows()]


@app.get("/api/workflows/{wf_id}")
async def workflow_get(wf_id: str, _: None = Depends(auth)) -> dict:
    from my_jarvis.workflow import get_workflow

    w = get_workflow(wf_id)
    if w is None:
        raise HTTPException(404, "workflow not found")
    return _flow_brief(w)


class WorkflowIn(BaseModel):
    id: str | None = None
    description: str
    params: dict = {}
    nodes: list[dict] = []
    start: str = "start"
    steps: list[dict] = []
    on: dict = {}
    on_failure: str = "abort"
    risk: str | None = None
    timeout: int = 1800


def _validate_wf_body(body: WorkflowIn) -> dict:
    """校验并返回规整后的 manifest 数据（旧 steps 自动转 nodes）。"""
    from my_jarvis.workflow import validate_workflow
    from my_jarvis.workflow.graph import normalize_manifest

    data = body.model_dump()
    errs = validate_workflow(data)
    if errs:
        raise HTTPException(400, "; ".join(errs))
    if not data.get("nodes") and data.get("steps"):
        data = normalize_manifest(data)
    return data


@app.post("/api/workflows")
async def workflow_create(body: WorkflowIn, _: None = Depends(auth)) -> dict:
    from my_jarvis.skills import get_skill
    from my_jarvis.workflow import get_workflow, write_workflow

    data = _validate_wf_body(body)
    data["risk"] = data.get("risk") or "write"
    wid = _valid_flow_id(body.id or _new_flow_id(body.description))
    if get_workflow(wid) or get_skill(wid):
        raise HTTPException(409, f"{wid} 已存在")
    write_workflow(wid, {**data, "status": "candidate", "created_from": "manual"})
    router.reload_scripts()
    return {"ok": True, "id": wid, "status": "candidate"}


@app.put("/api/workflows/{wf_id}")
async def workflow_update(
    wf_id: str, body: WorkflowIn, _: None = Depends(auth)
) -> dict:
    from my_jarvis.workflow import update_workflow

    data = _validate_wf_body(body)
    try:
        w = update_workflow(wf_id, data)
    except ValueError as e:
        raise HTTPException(400, str(e))
    if w is None:
        raise HTTPException(404, "workflow not found")
    router.reload_scripts()
    scheduler.sync_workflow_triggers()
    return {"ok": True, "id": wf_id, "version": w.manifest.get("version")}


@app.delete("/api/workflows/{wf_id}")
async def workflow_delete(wf_id: str, _: None = Depends(auth)) -> dict:
    from my_jarvis.workflow import delete_workflow

    if not delete_workflow(wf_id):
        raise HTTPException(400, "仅用户目录工作流可删除（内置请用禁用）")
    router.reload_scripts()
    scheduler.sync_workflow_triggers()
    return {"ok": True}


class WorkflowExportIn(BaseModel):
    ids: list[str] | None = None  # None=全量；列表=只导指定条目


@app.post("/api/workflows/export")
async def workflows_export(body: WorkflowExportIn, _: None = Depends(auth)) -> dict:
    """导出工作流为 JSON 载荷（全量或指定 ids；脚本内联在节点里）。"""
    from my_jarvis.workflow import export_workflows

    return export_workflows(body.ids)


class WorkflowImportIn(BaseModel):
    workflows: list[dict] = []  # export 载荷里的 workflows 数组
    mode: str = "skip"  # skip=已存在跳过 | overwrite=覆盖


@app.post("/api/workflows/import")
async def workflows_import(body: WorkflowImportIn, _: None = Depends(auth)) -> dict:
    """导入工作流（写入用户目录；逐条校验，单条失败不阻断其余）。

    导入后同步 script 工具注册表与定时触发器——含 on.schedule 的
    active 流程导入即生效。
    """
    from my_jarvis.workflow import import_workflows

    try:
        out = import_workflows(body.workflows, body.mode)
    except ValueError as e:
        raise HTTPException(400, str(e))
    router.reload_scripts()
    scheduler.sync_workflow_triggers()
    return out


class NlWorkflowIn(BaseModel):
    prompt: str
    save: bool = False
    id: str | None = None


@app.post("/api/workflows/draft-from-nl")
async def workflow_draft_from_nl(body: NlWorkflowIn, _: None = Depends(auth)) -> dict:
    """自然语言 → 流程草稿（LLM 生成节点图，校验后返回；save=true 直接建草稿流程）。"""
    from my_jarvis.workflow.nl import draft_from_nl

    try:
        draft = await draft_from_nl(body.prompt)
    except ValueError as e:
        raise HTTPException(400, str(e))
    if not body.save:
        return {"ok": True, "draft": draft}
    from my_jarvis.workflow import validate_workflow, write_workflow

    errs = validate_workflow(
        {**draft, "description": draft.get("description") or body.prompt}
    )
    if errs:
        raise HTTPException(400, "; ".join(errs))
    wid = _valid_flow_id(
        body.id or _new_flow_id(draft.get("description") or body.prompt)
    )
    write_workflow(
        wid,
        {
            **draft,
            "status": "candidate",
            "created_from": "nl",
            "risk": draft.get("risk") or "write",
        },
    )
    router.reload_scripts()
    return {"ok": True, "id": wid, "draft": draft}


@app.post("/api/workflows/{wf_id}/run")
async def workflow_run(wf_id: str, body: FlowTestIn, _: None = Depends(auth)) -> dict:
    """运行工作流：dry 演练（只读步骤）；full 全量（仅 active）。结果入 runs 历史。"""
    from my_jarvis.workflow import get_workflow, make_runner

    if body.mode not in ("dry", "full"):
        raise HTTPException(400, "mode 须为 dry|full")
    w = get_workflow(wf_id)
    if w is None:
        raise HTTPException(404, "workflow not found")
    if body.mode == "full" and not w.is_active():
        return {"error": "full 运行仅限已转正的工作流（candidate 无执行权限）"}
    entry_row_id = None
    confirm_timeout = int(CFG.get("confirm", {}).get("default_timeout_min", 10))
    if body.mode == "full" and w.risk:
        from my_jarvis.gateway.protocol import Entrance
        from my_jarvis.tools.context import (
            CURRENT_CTX,
            PermissionDenied,
            ToolContext,
            guard,
        )
        from my_jarvis.workflow.runner import workflow_entry_call

        ctx = ToolContext(
            entrance=Entrance.web,
            session_id=f"workflow-{wf_id}",
            engine=engine,
            store=store,
            send=broadcast,
            confirm_timeout_min=confirm_timeout,
        )
        try:
            token = CURRENT_CTX.set(ctx)
            try:
                entry_row_id = await guard(
                    workflow_entry_call(w), f"执行工作流 {wf_id}({w.description})"
                )
            finally:
                CURRENT_CTX.reset(token)
        except PermissionDenied as e:
            return {"error": f"[权限系统拒绝，未执行] {e}"}
    runner = make_runner(
        store=store,
        send=broadcast,
        entrance="web",
        on_failure=w.on_failure,
        engine=engine,
        confirm_timeout_min=confirm_timeout,
    )
    started = time.monotonic()
    record: dict = {"status": "failed"}
    try:
        record = await runner.run(w, body.params, body.mode)
    finally:
        if entry_row_id is not None:
            store.audit_set_result(
                entry_row_id,
                0
                if record.get("status") in ("succeeded", "completed_with_errors")
                else 1,
                int((time.monotonic() - started) * 1000),
            )
    if entry_row_id is None:
        store.audit(
            "web",
            "workflow-run",
            "run_workflow",
            {"workflow_id": wf_id, "mode": body.mode},
            "allow",
            "workflow",
        )
    return record


@app.get("/api/workflows/{wf_id}/runs")
async def workflow_runs(wf_id: str, limit: int = 20, _: None = Depends(auth)) -> list:
    return store.list_runs(wf_id, limit)


class _WfFixIn(BaseModel):
    run_id: str = ""
    apply: bool = True


@app.post("/api/workflows/{wf_id}/fix")
async def workflow_fix(
    wf_id: str, body: _WfFixIn | None = None, _: None = Depends(auth)
) -> dict:
    """AI 修复工作流里失败的 script 节点。

    失败现场直接取运行记录（steps_json 已捕获节点输出），不需要重新试跑；
    LLM 提案修复后的节点脚本，apply=true 时经 update_workflow 完整校验写回。
    与快捷指令 /fix 同源（refine.fix_script）；只支持 script 类型节点
    （shortcut/llm/human 节点没有可修复的脚本文本）。
    """
    from my_jarvis.shortcuts.refine import fix_script
    from my_jarvis.workflow.registry import get_workflow, update_workflow

    body = body or _WfFixIn()
    wf = get_workflow(wf_id)
    if wf is None:
        raise HTTPException(404, "workflow not found")
    nodes_by_id = {n["id"]: n for n in wf.nodes if isinstance(n, dict)}
    run_id = (body.run_id or "").strip()
    run = store.get_run(run_id) if run_id else None
    if run is None or run.get("workflow_id") != wf_id:
        run = next(
            (
                r
                for r in store.list_runs(wf_id, limit=20)
                if r.get("status") == "failed"
            ),
            None,
        )
        if run is None:
            return {"ok": False, "error": "没有失败的运行记录"}
        run = store.get_run(run["run_id"]) or run
        run_id = run.get("run_id") or run_id
    steps = run.get("steps_json") or []
    failed = [s for s in steps if s.get("status") == "failed"]
    if not failed:
        return {"ok": True, "message": "该运行没有失败节点，无需修复", "run_id": run_id}
    target = None
    for s in failed:
        n = nodes_by_id.get(str(s.get("id"))) or {}
        if n.get("type") == "script":
            target = (s, n)
            break
    if target is None:
        return {
            "ok": False,
            "run_id": run_id,
            "error": "失败节点不含可修复的 script 节点（当前仅支持 script 类型）",
            "failed_nodes": [str(s.get("id")) for s in failed],
        }
    step, node = target
    script_text = str((node.get("script") or {}).get("text", ""))
    error_output = (
        str(step.get("output", ""))[:2000] or str(run.get("error") or "")[:2000]
    )
    if not script_text.strip():
        return {
            "ok": False,
            "run_id": run_id,
            "error": f"节点 {node.get('id')} 的脚本文本为空",
        }
    result = await fix_script(
        script_text,
        "",
        error_output,
        str((node.get("script") or {}).get("kind", "shell")),
    )
    if "error" in result:
        return {"ok": False, "run_id": run_id, "error": result["error"]}
    fixed = result.get("fixed_script") or ""
    applied = False
    if body.apply and fixed:
        new_nodes = []
        for n in wf.nodes:
            if isinstance(n, dict) and n.get("id") == node.get("id"):
                n2 = dict(n)
                n2["script"] = {**n.get("script", {}), "text": fixed}
                new_nodes.append(n2)
            else:
                new_nodes.append(dict(n))
        updated = update_workflow(wf_id, {"nodes": new_nodes})
        applied = updated is not None
        log.info(
            "workflow AI-fix applied for %s node %s: %s", wf_id, node.get("id"), applied
        )
    return {
        "ok": True,
        "run_id": run_id,
        "node_id": node.get("id"),
        "original": script_text,
        "fixed": fixed,
        "explanation": result.get("explanation") or "",
        "applied": applied,
        "failed_nodes": [str(s.get("id")) for s in failed],
    }


@app.get("/api/runs/{run_id}")
async def run_detail(run_id: str, _: None = Depends(auth)) -> dict:
    r = store.get_run(run_id)
    if r is None:
        raise HTTPException(404, "run not found")
    return r


def _new_flow_id(description: str) -> str:
    import hashlib

    ascii_part = re.sub(r"[^a-zA-Z0-9]+", "-", description).strip("-").lower()[:24]
    digest = hashlib.md5((description + str(time.time())).encode()).hexdigest()[:6]
    return f"{ascii_part or 'flow'}-{digest}"


def _sc_brief(s) -> dict:
    return {
        "id": s.id,
        "name": s.name,
        "description": s.description,
        "category": s.category,
        "subcategory": s.subcategory,
        "script_kind": s.script_kind,
        "risk": s.risk,
        "timeout": s.timeout,
        "params": s.params,
        "status": s.status,
        "recorded_from": s.recorded_from,
        "source": "user" if str(s.root).startswith(str(DATA_DIR)) else "builtin",
    }


@app.get("/api/shortcuts")
async def shortcuts_list(
    category: str | None = None, subcategory: str | None = None, _: None = Depends(auth)
) -> list:
    from my_jarvis.shortcuts import load_shortcuts

    items = load_shortcuts()
    if category:
        items = [s for s in items if s.category == category]
    if subcategory is not None:
        items = [s for s in items if s.subcategory == subcategory]
    return [_sc_brief(s) for s in items]


@app.get("/api/shortcut-categories")
async def shortcut_categories(_: None = Depends(auth)) -> dict:
    from my_jarvis.shortcuts import CATEGORIES, SCRIPT_KINDS, category_tree

    return {
        "categories": list(CATEGORIES),
        "script_kinds": list(SCRIPT_KINDS),
        "tree": category_tree(),
    }


class ShortcutIn(BaseModel):
    id: str | None = None
    name: str = ""
    description: str = ""
    category: str = "其他"
    subcategory: str = ""
    script: dict = {}  # {kind, risk, timeout}
    script_text: str = ""
    params: dict = {}
    status: str = "active"
    login: str = ""  # 登录引用：失败且命中 login_when 时自动执行的快捷指令
    login_when: str = ""  # 触发特征正则（不填 = 不触发）
    login_retries: int = 1
    vault_label: str = ""  # 密钥参数的 vault 凭据 label（缺省用站点域名）
    vault_created: bool = False  # 凭据已通过安全输入会话创建成功


class RecordVaultIn(BaseModel):
    label: str
    username: str = ""
    overwrite: bool = False


@app.get("/api/shortcuts/record")
async def record_list(_: None = Depends(auth)) -> list:
    """列出录制会话（含重挂的）：页面刷新或网关重启后从这里接续。"""
    from my_jarvis.shortcuts import recording

    recording.sweep()
    return [r.brief(include_text=False) for r in recording.list_sessions()]


class RecordStartIn(BaseModel):
    mode: str = "browser"  # browser | ui
    url: str = ""
    profile: str = ""  # 浏览器 profile 名（预载登录态 + 产物复用）
    login_ref: str = ""  # 录制前先执行的登录快捷指令（未登录才真正登录）


@app.post("/api/shortcuts/record")
async def record_start(body: RecordStartIn, _: None = Depends(auth)) -> dict:
    """开始录制。browser 开 playwright codegen 窗口；ui 挂 macOS 事件监听。"""
    from my_jarvis.shortcuts import recording

    if body.login_ref and body.mode == "browser":
        # 先执行登录指令（未登录才真正登录；persistent profile 落盘会话），
        # 随后 recording.start 从该 profile 导出新鲜登录态预载 codegen。
        from my_jarvis.shortcuts import get_shortcut
        from my_jarvis.shortcuts.runner import run_shortcut_def

        sc = get_shortcut(body.login_ref)
        if sc is None or not sc.is_active():
            raise HTTPException(400, f"登录引用 {body.login_ref} 不存在或已禁用")
        if not body.profile:
            # 从登录快捷指令脚本里提取它使用的 browser profile 名
            m = re.search(r"browser-profiles/([A-Za-z0-9._-]+)", sc.script_text())
            if m:
                body.profile = m.group(1)
        import uuid as _uuid

        from my_jarvis.tools.context import (
            CURRENT_CTX,
            PermissionDenied,
            ToolContext,
        )

        ctx = ToolContext(
            entrance=Entrance.web,
            session_id=f"record-login-{_uuid.uuid4().hex[:8]}",
            engine=engine,
            store=store,
            send=broadcast,
            workspace_id="",
        )
        token = CURRENT_CTX.set(ctx)
        try:
            await run_shortcut_def(sc, {}, login_depth=1)
        except PermissionDenied as e:
            raise HTTPException(400, f"登录指令被权限拒绝：{e}")
        except Exception as e:  # noqa: BLE001
            raise HTTPException(400, f"登录指令执行失败：{str(e)[:200]}")
        finally:
            CURRENT_CTX.reset(token)
    try:
        rec = await recording.start(body.mode, body.url, body.profile)
    except ValueError as e:
        raise HTTPException(400, str(e))
    except RuntimeError as e:
        raise HTTPException(400, str(e))
    except Exception as e:  # noqa: BLE001
        raise HTTPException(500, f"启动录制失败: {e}")
    return rec.brief()


@app.get("/api/shortcuts/record/{rid}")
async def record_poll(rid: str, _: None = Depends(auth)) -> dict:
    from my_jarvis.shortcuts import recording

    rec = await recording.poll(rid)
    if rec is None:
        raise HTTPException(404, "recording not found")
    return rec.brief()


@app.post("/api/shortcuts/record/{rid}/stop")
async def record_stop(rid: str, _: None = Depends(auth)) -> dict:
    from my_jarvis.shortcuts import recording

    rec = await recording.stop(rid)
    if rec is None:
        raise HTTPException(404, "recording not found")
    return rec.brief()


@app.post("/api/shortcuts/record/{rid}/vault")
async def record_vault(rid: str, body: RecordVaultIn, _: None = Depends(auth)) -> dict:
    """用录制内存中的账号密码启动 agent-pwd cred add；不返回任何明文。"""
    from my_jarvis.shortcuts import recording

    try:
        return {
            "ok": True,
            "session": await recording.start_vault_creation(
                rid, body.label, body.username, body.overwrite
            ),
        }
    except KeyError:
        raise HTTPException(404, "recording not found")
    except (TypeError, ValueError) as e:
        raise HTTPException(400, str(e))


@app.post("/api/shortcuts/record/{rid}/save")
async def record_save(rid: str, body: ShortcutIn, _: None = Depends(auth)) -> dict:
    from my_jarvis.shortcuts import recording

    try:
        sc = recording.save_as_shortcut(rid, body.model_dump())
    except KeyError:
        raise HTTPException(404, "recording not found")
    except (TypeError, ValueError) as e:
        raise HTTPException(400, str(e))
    return {"ok": True, "id": sc.id}


@app.delete("/api/shortcuts/record/{rid}")
async def record_discard(rid: str, _: None = Depends(auth)) -> dict:
    from my_jarvis.shortcuts import recording

    if not recording.discard(rid):
        raise HTTPException(404, "recording not found")
    return {"ok": True}


class NlShortcutIn(BaseModel):
    prompt: str


@app.post("/api/shortcuts/draft-from-nl")
async def shortcut_draft_from_nl(body: NlShortcutIn, _: None = Depends(auth)) -> dict:
    """自然语言 → 快捷指令草稿；只校验并返回，不保存、不执行。"""
    from my_jarvis.shortcuts.nl import draft_from_nl

    try:
        draft = await draft_from_nl(body.prompt)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"ok": True, "draft": draft}


@app.get("/api/shortcuts/{sc_id}")
async def shortcut_get(sc_id: str, _: None = Depends(auth)) -> dict:
    from my_jarvis.shortcuts import get_shortcut

    s = get_shortcut(sc_id)
    if s is None:
        raise HTTPException(404, "shortcut not found")
    return {**_sc_brief(s), "script_text": s.script_text()}


@app.post("/api/shortcuts")
async def shortcut_create(body: ShortcutIn, _: None = Depends(auth)) -> dict:
    from my_jarvis.shortcuts import create_shortcut

    try:
        s = create_shortcut(body.model_dump())
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"ok": True, "id": s.id}


@app.put("/api/shortcuts/{sc_id}")
async def shortcut_update(
    sc_id: str, body: ShortcutIn, _: None = Depends(auth)
) -> dict:
    from my_jarvis.shortcuts import update_shortcut

    data = body.model_dump()
    data.pop("id", None)
    try:
        s = update_shortcut(sc_id, data)
    except ValueError as e:
        raise HTTPException(400, str(e))
    if s is None:
        raise HTTPException(404, "shortcut not found")
    return {"ok": True, "id": sc_id}


@app.delete("/api/shortcuts/{sc_id}")
async def shortcut_delete(sc_id: str, _: None = Depends(auth)) -> dict:
    from my_jarvis.shortcuts import delete_shortcut

    if not delete_shortcut(sc_id):
        raise HTTPException(400, "仅用户目录快捷指令可删除（内置请用禁用）")
    return {"ok": True}


class ShortcutExportIn(BaseModel):
    ids: list[str] | None = None  # None=全量；列表=只导指定条目


@app.post("/api/shortcuts/export")
async def shortcuts_export(body: ShortcutExportIn, _: None = Depends(auth)) -> dict:
    """导出快捷指令为 JSON 载荷（全量或指定 ids；含脚本正文）。"""
    from my_jarvis.shortcuts import export_shortcuts

    return export_shortcuts(body.ids)


class ShortcutImportIn(BaseModel):
    shortcuts: list[dict] = []  # export 载荷里的 shortcuts 数组
    mode: str = "skip"  # skip=已存在跳过 | overwrite=覆盖


@app.post("/api/shortcuts/import")
async def shortcuts_import(body: ShortcutImportIn, _: None = Depends(auth)) -> dict:
    """导入快捷指令（写入用户目录；逐条校验，单条失败不阻断其余）。"""
    from my_jarvis.shortcuts import import_shortcuts

    try:
        return import_shortcuts(body.shortcuts, body.mode)
    except ValueError as e:
        raise HTTPException(400, str(e))


class _ChatIn(BaseModel):
    message: str


@app.get("/api/shortcuts/{sc_id}/chat")
async def shortcut_chat_get(sc_id: str, _: None = Depends(auth)) -> dict:
    """提示词快捷指令的对话记录（对话模式展示用）。"""
    return {"session": f"shortcut-{sc_id}", "messages": store.list_shortcut_chat(sc_id)}


@app.post("/api/shortcuts/{sc_id}/chat")
async def shortcut_chat_post(
    sc_id: str, body: _ChatIn, _: None = Depends(auth)
) -> dict:
    """对话模式续聊：用户消息 → 同会话 run_agent（跨轮记忆），回复落库。"""
    import time as _time
    import uuid as _uuid

    from my_jarvis.agent.core import run_agent
    from my_jarvis.shortcuts import get_shortcut
    from my_jarvis.shortcuts.runner import (
        _record_run_end,
        _record_run_start,
        _sessions,
        append_chat,
    )
    from my_jarvis.tools.context import (
        CURRENT_CTX,
        PermissionDenied,
        ToolContext,
        guard,
    )

    s = get_shortcut(sc_id)
    if s is None:
        raise HTTPException(404, "shortcut not found")
    if not body.message.strip():
        raise HTTPException(400, "消息不能为空")
    ctx = ToolContext(
        entrance=Entrance.web,
        session_id=f"shortcut-{sc_id}",
        engine=engine,
        store=store,
        send=broadcast,
        confirm_timeout_min=int(CFG.get("confirm", {}).get("default_timeout_min", 10)),
        workspace_id="",
    )
    token = CURRENT_CTX.set(ctx)
    run_id = _uuid.uuid4().hex[:12]
    t0 = _time.monotonic()
    try:
        await guard(
            {
                "tool": "run_shortcut",
                "kind": "shortcut",
                "shortcut_id": sc_id,
                "command": f"run_shortcut {sc_id}",
                "risk": s.risk,
                "_exact": True,
            },
            f"续聊提示词快捷指令《{s.name}》：{body.message[:120]}",
        )
        append_chat(ctx, sc_id, "user", body.message.strip())
        chat_text = body.message.strip()
        if s.script_kind != "prompt":
            # script 类：把最近一次运行输出作为上下文带入对话。
            # 先读后记——chat 自己的 run 行（output 为 NULL）还没建，
            # 否则会把刚插的自己查出来，None 下标直接 500。
            runs = store.list_shortcut_runs(sc_id, limit=1)
            last_out = (runs[0].get("output") or "")[:2000] if runs else ""
            chat_text = (
                f"快捷指令《{s.name}》（{s.script_kind} 类型）最近一次执行输出：\n"
                f"{last_out or '(无输出)'}\n\n用户说：{chat_text}"
            )
        _record_run_start(ctx, run_id, s, "prompt", {"message": body.message.strip()})
        session = _sessions().get(f"shortcut-{sc_id}")
        out = await run_agent(chat_text, session=session)
        append_chat(ctx, sc_id, "assistant", out)
        _record_run_end(
            ctx, run_id, "ok", out, "", int((_time.monotonic() - t0) * 1000)
        )
        return {"ok": True, "output": out}
    except PermissionDenied as e:
        return {
            "ok": False,
            "output": f"权限系统拒绝：{e}",
            "exit_code": -1,
            "duration_ms": 0,
        }
    finally:
        CURRENT_CTX.reset(token)


@app.delete("/api/shortcuts/{sc_id}/chat")
async def shortcut_chat_clear(sc_id: str, _: None = Depends(auth)) -> dict:
    """清空对话：聊天记录删除，agent 持久会话一并重置（下次对话从零开始）。"""
    from my_jarvis.agent.context import _maybe_await
    from my_jarvis.shortcuts import get_shortcut
    from my_jarvis.shortcuts.runner import _sessions

    if get_shortcut(sc_id) is None:
        raise HTTPException(404, "shortcut not found")
    cleared = store.clear_shortcut_chat(sc_id)
    await _maybe_await(_sessions().get(f"shortcut-{sc_id}").clear_session())
    return {"ok": True, "cleared": cleared}


class _FixChatIn(BaseModel):
    message: str = ""
    script: str = ""
    params: dict = {}
    auto_validate: bool = True
    max_rounds: int = 2


def _fix_chat_doc(sc_id: str, run_id: str) -> dict:
    from my_jarvis.shortcuts.refine import _failure_scene, _load_fix_doc

    scene = _failure_scene(run_id)
    doc = _load_fix_doc(run_id)
    proposal = doc.get("proposal") or {}
    validation = doc.get("validation") or {}
    msgs = [
        {"role": m["role"], "text": _content_text(m["content"])}
        for m in doc.get("messages", [])
    ]
    return {
        "run_id": run_id,
        "shortcut_id": sc_id,
        "has_screenshot": "screenshot_b64" in scene,
        "screenshot_b64": scene.get("screenshot_b64"),
        "scene_info": scene.get("info") or {},
        "messages": msgs,
        "proposal": proposal,
        "validation": validation,
    }


def _content_text(content) -> str:
    """vision content parts → 纯文本（对话展示用）。"""
    if isinstance(content, str):
        return content
    parts = []
    for b in content or []:
        if isinstance(b, dict) and b.get("type") == "text":
            parts.append(b.get("text", ""))
    return "\n".join(parts)


@app.get("/api/shortcuts/{sc_id}/fix-chat/{run_id}")
async def fix_chat_get(sc_id: str, run_id: str, _: None = Depends(auth)) -> dict:
    """交互式修复会话：失败现场 + 提案 + 对话历史。"""
    from my_jarvis.shortcuts import get_shortcut

    if get_shortcut(sc_id) is None:
        raise HTTPException(404, "shortcut not found")
    return _fix_chat_doc(sc_id, run_id)


@app.post("/api/shortcuts/{sc_id}/fix-chat/{run_id}")
async def fix_chat_post(
    sc_id: str, run_id: str, body: _FixChatIn, _: None = Depends(auth)
) -> dict:
    """修复会话：开启（失败现场 → 提案）或人工纠正 → LLM 重新出提案。

    提案产出后默认自动验证（auto_validate）：提案脚本走权限引擎真跑一遍，
    失败则把新现场（截图/错误）回灌会话让 LLM 再提案，最多 max_rounds 轮。
    人工提示（message）与自动验证共用同一条会话历史。
    """
    from my_jarvis.shortcuts import get_shortcut
    from my_jarvis.shortcuts.refine import _load_fix_doc, fix_chat_start, fix_chat_turn
    from my_jarvis.tools.context import CURRENT_CTX, ToolContext

    s = get_shortcut(sc_id)
    if s is None:
        raise HTTPException(404, "shortcut not found")
    started = bool(_load_fix_doc(run_id).get("messages"))
    ctx = ToolContext(
        entrance=Entrance.web,
        session_id=f"shortcut-{sc_id}",
        engine=engine,
        store=store,
        send=broadcast,
        confirm_timeout_min=int(CFG.get("confirm", {}).get("default_timeout_min", 10)),
        workspace_id="",
    )
    token = CURRENT_CTX.set(ctx)
    try:
        if started:
            if not body.message.strip():
                # 已开始 + 空消息：返回现有状态（不重置会话、不再调 LLM）
                return _fix_chat_doc(sc_id, run_id)
            # 人工纠正：消息进会话 → LLM 重新出提案
            r = await fix_chat_turn(s, run_id, body.message.strip())
        else:
            # 会话未开启 → 开启：失败现场（含截图）→ LLM 提案
            r = await fix_chat_start(s, run_id)
            if body.message.strip():
                # 开启后用户已带了纠正：立刻作为人工提示处理
                r = await fix_chat_turn(s, run_id, body.message.strip())
        proposal = (r or {}).get("proposal") or {}
        validation = None
        if (
            body.auto_validate
            and s.script_kind != "prompt"
            and (proposal.get("fixed_script") or "").strip()
        ):
            validation = await _fix_chat_auto_validate(
                s, run_id, body.params, max_rounds=max(1, body.max_rounds)
            )
            # 验证循环可能已让 LLM 重新提案——返回最新一份
            proposal = _load_fix_doc(run_id).get("proposal") or proposal
        return {"ok": True, "proposal": proposal, "validation": validation}
    except ValueError as e:
        raise HTTPException(400, str(e))
    except RuntimeError as e:
        return {"ok": False, "error": str(e)}
    finally:
        CURRENT_CTX.reset(token)


async def _fix_chat_auto_validate(
    s, run_id: str, params: dict | None = None, max_rounds: int = 2
) -> dict:
    """修复提案的自动验证循环：提案脚本真跑 → 失败现场回灌 → LLM 再提案。

    - 执行走 exec_guarded（权限引擎 + 审计），与「运行」是同一判定路径；
    - 每轮失败现场落 shortcut_failures/<run_id>-v<N>/（截图 + JSON），
      并作为一条执行记录入库（执行记录抽屉可对验证失败单独再开修复）；
    - 参数复用失败那次运行的 params_json（同现场复现），body.params 可覆盖；
    - 通过（verified）或轮数用尽即返回，人工提示可随时进会话继续纠正。
    """
    from my_jarvis.gateway.paths import DATA_DIR
    from my_jarvis.params import coerce_params
    from my_jarvis.shortcuts.refine import (
        _failure_scene,
        _load_fix_doc,
        _save_validation,
        fix_chat_round,
    )
    from my_jarvis.shortcuts.runner import (
        cleanup_prepared,
        prepared_spec_from_text,
        tool_call_for,
    )
    from my_jarvis.tools.context import (
        CURRENT_CTX,
        PermissionDenied,
        exec_guarded,
    )

    ctx = CURRENT_CTX.get()
    if ctx is None:
        return {"verified": False, "error": "无权限上下文，无法自动验证"}
    base: dict = {}
    if store is not None:
        rec = store.get_shortcut_run(run_id)
        if rec and rec.get("params_json"):
            try:
                base = json.loads(rec["params_json"]) or {}
            except Exception:
                base = {}
    merged = {**base, **(params or {})}
    given, errs = coerce_params(s.params, s.fill_defaults(merged))
    if errs:
        return {"verified": False, "error": f"参数不合法: {'; '.join(errs)}"}

    rounds: list[dict] = []
    verified = False
    verified_run = ""
    last_scene: dict = {}
    # 跨会话续编号：人工提示后再验证时，新轮次接在上次之后（run_id 不冲突）
    prev = _load_fix_doc(run_id).get("validation") or {}
    offset = len(prev.get("rounds") or [])
    for r in range(1, max_rounds + 1):
        doc = _load_fix_doc(run_id)
        script = ((doc.get("proposal") or {}).get("fixed_script") or "").strip()
        if not script:
            break
        seq = offset + r
        vrun = f"{run_id}-v{seq}"
        failure_dir = DATA_DIR / "shortcut_failures" / vrun
        spec, tmp, classify = prepared_spec_from_text(
            s,
            script,
            given,
            run_env={"JARVIS_RUN_ID": vrun, "JARVIS_FAILURE_DIR": str(failure_dir)},
        )
        if store is not None:
            try:
                store.create_shortcut_run(
                    {
                        "run_id": vrun,
                        "shortcut_id": s.id,
                        "kind": s.script_kind,
                        "params_json": json.dumps(given, ensure_ascii=False),
                        "session": f"shortcut-{s.id}",
                        "started_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                    }
                )
            except Exception:
                log.warning("fix-chat validation run record failed", exc_info=True)
        t0 = time.monotonic()
        denied_text = ""
        try:
            result = await exec_guarded(
                tool_call_for(s, given, classify),
                f"[AI修复验证 第{seq}轮] 重跑《{s.name}》的修复脚本",
                spec,
            )
        except PermissionDenied as e:
            denied_text = str(e)
            result = None
        finally:
            cleanup_prepared(tmp)
        duration_ms = int((time.monotonic() - t0) * 1000)
        if result is None:
            rounds.append(
                {"round": seq, "ok": False, "denied": True, "error": denied_text[:300]}
            )
            if store is not None:
                try:
                    store.finish_shortcut_run(
                        vrun,
                        "failed",
                        "",
                        f"权限拒绝：{denied_text[:200]}",
                        duration_ms,
                    )
                except Exception:
                    pass
            break
        status = "ok" if result.ok else "failed"
        has_scene = (failure_dir / "failure.json").is_file()
        if store is not None:
            try:
                store.finish_shortcut_run(
                    vrun,
                    status,
                    result.brief(limit=4000),
                    "" if not has_scene else "failure-scene captured",
                    result.duration_ms,
                )
            except Exception:
                log.warning("fix-chat validation finish failed", exc_info=True)
        rounds.append(
            {
                "round": seq,
                "ok": result.ok,
                "exit_code": result.exit_code,
                "duration_ms": result.duration_ms,
            }
        )
        if result.ok:
            verified = True
            verified_run = vrun
            break
        scene = _failure_scene(vrun)
        last_scene = scene
        try:
            await fix_chat_round(
                s, run_id, scene, result.brief(limit=2500), round_no=seq
            )
        except RuntimeError as e:
            # 再提案的 LLM 调用失败：保留已完成的轮次，验证到此为止
            validation = {"verified": False, "rounds": rounds, "error": str(e)[:300]}
            _save_validation(run_id, validation)
            return validation
    validation = {"verified": verified, "rounds": rounds}
    if verified:
        validation["verified_run"] = verified_run
    elif last_scene.get("screenshot_b64"):
        validation["screenshot_b64"] = last_scene["screenshot_b64"]
    _save_validation(run_id, validation)
    return validation


@app.post("/api/shortcuts/{sc_id}/fix-chat/{run_id}/apply")
async def fix_chat_apply(
    sc_id: str, run_id: str, body: _FixChatIn, _: None = Depends(auth)
) -> dict:
    """应用（可人工纠正过的）修复脚本：update_shortcut 校验写回。"""
    from my_jarvis.shortcuts import get_shortcut, update_shortcut

    s = get_shortcut(sc_id)
    if s is None:
        raise HTTPException(404, "shortcut not found")
    if not body.script.strip():
        raise HTTPException(400, "脚本内容为空")
    script_text = body.script
    if s.script_kind == "python":
        # 修复写回常把录制注入的失败捕获辅助丢掉——恢复它，否则下一次失败
        # 没有现场（截图/元素）可看，AI 修复退化成盲修
        from my_jarvis.shortcuts.record_browser import ensure_failure_capture

        script_text = ensure_failure_capture(script_text)
    data = {
        "name": s.name,
        "description": s.description,
        "category": s.category,
        "subcategory": s.subcategory,
        "script": {"kind": s.script_kind, "risk": s.risk, "timeout": s.timeout},
        "script_text": script_text,
        "params": s.params,
        "status": s.status,
    }
    updated = update_shortcut(sc_id, data)
    if updated is None:
        raise HTTPException(404, "shortcut not found")
    log.info("fix-chat apply for %s (run %s)", sc_id, run_id)
    return {"ok": True, "applied": True}


@app.get("/api/shortcuts/{sc_id}/runs")
async def shortcut_runs_list(
    sc_id: str, limit: int = 30, _: None = Depends(auth)
) -> list:
    """执行记录列表（管理历史执行）。"""
    return store.list_shortcut_runs(sc_id, limit=limit)


@app.delete("/api/shortcuts/{sc_id}/runs")
async def shortcut_runs_clear(sc_id: str, _: None = Depends(auth)) -> dict:
    """清空该快捷指令的执行记录（列表数据；失败现场文件保留在盘上）。"""
    from my_jarvis.shortcuts import get_shortcut

    if get_shortcut(sc_id) is None:
        raise HTTPException(404, "shortcut not found")
    cleared = store.clear_shortcut_runs(sc_id)
    log.info("shortcut runs cleared for %s: %s rows", sc_id, cleared)
    return {"ok": True, "cleared": cleared}


@app.post("/api/shortcuts/{sc_id}/status")
async def shortcut_status(
    sc_id: str, body: ScriptStatusIn, _: None = Depends(auth)
) -> dict:
    from my_jarvis.shortcuts import set_shortcut_status

    try:
        s = set_shortcut_status(sc_id, body.status)
    except ValueError as e:
        raise HTTPException(400, str(e))
    if s is None:
        raise HTTPException(404, "shortcut not found")
    return {"ok": True, "id": sc_id, "status": body.status}


class ShortcutRunIn(BaseModel):
    params: dict = {}
    dry: bool = False


@app.post("/api/shortcuts/{sc_id}/run")
async def shortcut_run(
    sc_id: str, body: ShortcutRunIn, _: None = Depends(auth)
) -> dict:
    """试跑一条快捷指令。走完整权限路径：拒绝/确认与对话内调用一致。

    运行即会话：script 类的执行结果落 shortcut_chats（user=执行请求、
    assistant=输出），运行弹窗里执行、确认与追问同一条对话流；prompt 类
    已在 runner 里落库，不重复记。dry 演练不落对话。
    """
    from my_jarvis.shortcuts import get_shortcut, run_shortcut_def
    from my_jarvis.tools.context import CURRENT_CTX, PermissionDenied, ToolContext

    s = get_shortcut(sc_id)
    if s is None:
        raise HTTPException(404, "shortcut not found")
    ctx = ToolContext(
        entrance=Entrance.web,
        session_id=f"shortcut-{sc_id}",
        engine=engine,
        store=store,
        send=broadcast,
        confirm_timeout_min=int(CFG.get("confirm", {}).get("default_timeout_min", 10)),
        workspace_id="",
    )
    token = CURRENT_CTX.set(ctx)
    try:
        result = await run_shortcut_def(s, body.params, dry=body.dry)
        if not body.dry and s.script_kind != "prompt":
            try:
                store.append_shortcut_chat(sc_id, "user", f"执行《{s.name}》")
                store.append_shortcut_chat(
                    sc_id, "assistant", (result.get("output") or "(无输出)")[:4000]
                )
            except Exception:
                log.warning("shortcut run chat append failed", exc_info=True)
        return result
    except PermissionDenied as e:
        return {
            "ok": False,
            "output": f"权限系统拒绝：{e}",
            "exit_code": -1,
            "duration_ms": 0,
        }
    finally:
        CURRENT_CTX.reset(token)


def _require_devzones() -> None:
    """开发区开关（system.devzones）：关闭时整组接口停用——菜单藏了，API 也不给绕过。"""
    from my_jarvis.gateway.sysconfig import devzones_enabled

    if not devzones_enabled():
        raise HTTPException(404, "开发区已关闭（配置 → 系统）")


@app.get("/api/devzones")
async def devzones_list(_: None = Depends(auth)) -> list:
    _require_devzones()
    from my_jarvis.devzones import load_zones

    out = []
    for z in load_zones():
        runs = store.list_agent_runs(zone_id=z.id, limit=1000)
        d = z.brief()
        d["running"] = sum(1 for r in runs if r["status"] == "running")
        d["total_runs"] = len(runs)
        out.append(d)
    return out


@app.get("/api/devzones/{zid}")
async def devzone_get(zid: str, _: None = Depends(auth)) -> dict:
    _require_devzones()
    from my_jarvis.devzones import get_zone

    z = get_zone(zid)
    if z is None:
        raise HTTPException(404, "devzone not found")
    d = z.brief()
    d["runs"] = store.list_agent_runs(zone_id=z.id, limit=50)
    return d


class DevZoneIn(BaseModel):
    id: str | None = None
    name: str = ""
    workdir: str = ""
    description: str = ""


@app.post("/api/devzones")
async def devzone_create(body: DevZoneIn, _: None = Depends(auth)) -> dict:
    _require_devzones()
    from my_jarvis.devzones import create_zone

    try:
        z = create_zone(body.model_dump())
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"ok": True, "id": z.id}


@app.put("/api/devzones/{zid}")
async def devzone_update(zid: str, body: DevZoneIn, _: None = Depends(auth)) -> dict:
    _require_devzones()
    from my_jarvis.devzones import update_zone

    data = body.model_dump()
    data.pop("id", None)
    try:
        z = update_zone(zid, data)
    except ValueError as e:
        raise HTTPException(400, str(e))
    if z is None:
        raise HTTPException(404, "devzone not found")
    return {"ok": True, "id": zid}


@app.delete("/api/devzones/{zid}")
async def devzone_delete(zid: str, _: None = Depends(auth)) -> dict:
    _require_devzones()
    from my_jarvis.devzones import delete_zone

    running = [
        r
        for r in store.list_agent_runs(zone_id=zid, limit=1000)
        if r["status"] == "running"
    ]
    if running:
        raise HTTPException(400, "该开发区有进行中的代理运行，请先停止再删除")
    if not delete_zone(zid):
        raise HTTPException(404, "devzone not found")
    return {"ok": True}


@app.get("/api/agents")
async def agents_list(_: None = Depends(auth)) -> list:
    from my_jarvis.devzones import load_profiles

    return [a.brief() for a in load_profiles()]


class AgentProfileIn(BaseModel):
    name: str
    description: str = ""
    command: list[str] = []
    interactive: list[str] = []
    detect: str = ""
    timeout_min: int = 30
    risk: str = "write"


@app.put("/api/agents/{name}")
async def agent_profile_save(
    name: str, body: AgentProfileIn, _: None = Depends(auth)
) -> dict:
    """新建或覆盖代理档案（写入用户目录，不影响随包内置文件）。"""
    from my_jarvis.devzones import save_profile

    data = body.model_dump()
    if name != data.get("name"):
        raise HTTPException(400, "路径名与 body.name 不一致")
    try:
        save_profile(data)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"ok": True, "name": name}


class AgentRunIn(BaseModel):
    agent: str
    prompt: str
    timeout_min: int = 0
    launch_id: str = ""


@app.post("/api/devzones/{zid}/run")
async def devzone_run(zid: str, body: AgentRunIn, _: None = Depends(auth)) -> dict:
    """启动代理运行：走完整权限路径（写级默认确认），完成后推送摘要。"""
    _require_devzones()
    from my_jarvis.devzones import get_profile, get_zone
    from my_jarvis.devzones.runner import RUNNER
    from my_jarvis.tools.context import CURRENT_CTX, PermissionDenied, ToolContext

    z = get_zone(zid)
    if z is None:
        raise HTTPException(404, "devzone not found")
    p = get_profile(body.agent)
    if p is None:
        raise HTTPException(400, f"代理档案 {body.agent} 不存在")
    if not p.installed():
        raise HTTPException(400, f"代理 {body.agent} 未安装（{p.detect} 不在 PATH）")
    ctx = ToolContext(
        entrance=Entrance.web,
        session_id=f"devzone-{zid}-{body.launch_id}"
        if body.launch_id
        else f"devzone-{zid}",
        engine=engine,
        store=store,
        send=broadcast,
        confirm_timeout_min=int(CFG.get("confirm", {}).get("default_timeout_min", 10)),
        workspace_id="",
    )
    token = CURRENT_CTX.set(ctx)
    try:
        info = await RUNNER.launch(
            z, p, body.prompt, ctx, timeout_min=body.timeout_min or None
        )
        return {"ok": True, **info}
    except PermissionDenied as e:
        return {"ok": False, "error": f"权限系统拒绝：{e}"}
    except ValueError as e:
        raise HTTPException(400, str(e))
    finally:
        CURRENT_CTX.reset(token)


@app.get("/api/devzones/{zid}/runs")
async def devzone_runs(zid: str, limit: int = 50, _: None = Depends(auth)) -> list:
    _require_devzones()
    return store.list_agent_runs(zone_id=zid, limit=limit)


@app.get("/api/agent-runs/{run_id}")
async def agent_run_get(run_id: str, since: int = -1, _: None = Depends(auth)) -> dict:
    """缺省返回状态 + 输出尾部（控制台用）；带 since=<offset> 返回日志增量
    （chunk + next=当前总字节）——CLI 的实时跟随靠它。"""
    from my_jarvis.devzones.runner import RUNNER, read_log_chunk

    r = RUNNER.status(store, run_id)
    if r is None:
        raise HTTPException(404, "run not found")
    if since >= 0:
        r.pop("tail", None)
        chunk, total = read_log_chunk(Path(r["log_path"]), since)
        r["chunk"] = chunk
        r["next"] = total
    return r


@app.post("/api/agent-runs/{run_id}/stop")
async def agent_run_stop(run_id: str, _: None = Depends(auth)) -> dict:
    from my_jarvis.devzones.runner import RUNNER

    r = await RUNNER.stop(store, run_id)
    if r is None:
        raise HTTPException(404, "run not found")
    return {"ok": True, "status": r["status"]}


class GoalIn(BaseModel):
    prompt: str
    max_rounds: int = 5
    agent: str | None = None
    promise: str = "DONE"  # 结束标志内置 DONE；字段保留仅为 API 兼容，不再使用输入值


@app.post("/api/devzones/{zid}/goals")
async def devzone_goal_create(zid: str, body: GoalIn, _: None = Depends(auth)) -> dict:
    """创建并后台启动一个目标循环：每轮 one-shot 编码代理执行，
    输出含结束标志即完成；用户只填目标 / 结束标志 / 轮数（默认 5）。"""
    _require_devzones()
    from my_jarvis.devzones import get_zone, goals

    z = get_zone(zid)
    if z is None:
        raise HTTPException(404, "devzone not found")
    try:
        goal = goals.create_goal(
            z, body.prompt, max_rounds=body.max_rounds, agent=body.agent
        )
    except ValueError as e:
        raise HTTPException(400, str(e))
    gid = goal["gid"]

    def _ctx_factory():
        from my_jarvis.gateway.protocol import Entrance
        from my_jarvis.tools.context import ToolContext

        return ToolContext(
            entrance=Entrance.web,
            session_id=f"goal-{gid}",
            engine=engine,
            store=store,
            send=broadcast,
            confirm_timeout_min=int(
                CFG.get("confirm", {}).get("default_timeout_min", 10)
            ),
            workspace_id="",
        )

    task = asyncio.create_task(goals.run_goal(gid, z, store, _ctx_factory))
    goals.attach_task(gid, task)
    log.info("goal %s started @ %s (%d rounds max)", gid, zid, goal["max_rounds"])
    return {"ok": True, "goal": goal}


@app.get("/api/devzones/{zid}/goals")
async def devzone_goals_list(zid: str, _: None = Depends(auth)) -> list:
    _require_devzones()
    from my_jarvis.devzones import get_zone, goals

    z = get_zone(zid)
    if z is None:
        raise HTTPException(404, "devzone not found")
    return goals.list_goals(z)


@app.post("/api/devzones/{zid}/goals/{gid}/cancel")
async def devzone_goal_cancel(zid: str, gid: str, _: None = Depends(auth)) -> dict:
    _require_devzones()
    from my_jarvis.devzones import get_zone, goals

    z = get_zone(zid)
    if z is None:
        raise HTTPException(404, "devzone not found")
    g = await goals.cancel_goal(store, z, gid)
    if g is None:
        raise HTTPException(404, "goal not found")
    log.info("goal %s cancelled", gid)
    return {"ok": True, "goal": g}


@app.delete("/api/devzones/{zid}/goals/{gid}")
async def devzone_goal_delete(zid: str, gid: str, _: None = Depends(auth)) -> dict:
    _require_devzones()
    from my_jarvis.devzones import get_zone, goals

    z = get_zone(zid)
    if z is None:
        raise HTTPException(404, "devzone not found")
    try:
        ok = goals.delete_goal(z, gid)
    except ValueError as e:
        raise HTTPException(400, str(e))
    if not ok:
        raise HTTPException(404, "goal not found")
    return {"ok": True}


@app.get("/api/channels")
async def channels_list(request: Request, _: None = Depends(auth)) -> list:
    """通道类型清单 + 绑定状态 + 回调地址（回调地址按请求 host 生成，
    供粘贴到企微管理后台——本地部署需内网穿透）。"""
    from my_jarvis.channels import channels_overview
    from my_jarvis.entrances.wecom import WECOM_BOT

    host = request.headers.get("x-forwarded-host") or request.url.hostname
    proto = request.headers.get("x-forwarded-proto") or request.url.scheme
    port = request.headers.get("x-forwarded-port") or request.url.port
    base = f"{proto}://{host}" + (f":{port}" if port else "")
    from my_jarvis.entrances.whatsapp import WA_BRIDGE

    out = channels_overview(base)
    for c in out:
        if c["type"] == "wecom":
            c["wecom"] = WECOM_BOT.status()
        elif c["type"] == "whatsapp":
            c["whatsapp"] = WA_BRIDGE.status()
    return out


class ChannelBindingIn(BaseModel):
    enabled: bool | None = None
    allowed_userids: list[str] | None = None
    default_chatid: str | None = None
    notes: str | None = None


@app.put("/api/channels/{ctype}")
async def channel_binding_put(
    ctype: str, body: ChannelBindingIn, _: None = Depends(auth)
) -> dict:
    from my_jarvis.channels import update_binding

    try:
        b = update_binding(ctype, **body.model_dump())
    except ValueError as e:
        raise HTTPException(400, str(e))
    await _restart_wecom_bot()
    from my_jarvis.entrances.whatsapp import WA_BRIDGE

    return {
        "ok": True,
        "binding": b.brief(),
        "wecom": _wecom_status(),
        "whatsapp": WA_BRIDGE.status(),
    }


class ChannelCredIn(BaseModel):
    name: str
    value: str = ""


@app.get("/api/channels/{ctype}/messages")
async def channel_messages(
    ctype: str, limit: int = 100, _: None = Depends(auth)
) -> dict:
    """通道入站消息（含被白名单拒绝的）+ 当前白名单，供会话查看与一键加白。"""
    from my_jarvis.channels.registry import _type_meta, load_binding

    if _type_meta(ctype) is None:
        raise HTTPException(404, "channel type not found")
    b = load_binding(ctype)
    return {
        "messages": store.channel_msgs(ctype, limit=max(1, min(limit, 500))),
        "whitelist": (b.allowed_userids if b else []),
    }


class ChannelWhitelistIn(BaseModel):
    userid: str


@app.post("/api/channels/{ctype}/whitelist")
async def channel_whitelist_add(
    ctype: str, body: ChannelWhitelistIn, _: None = Depends(auth)
) -> dict:
    """会话查看里的一键加白：把 userid 并入 allowed_userids（去重）。"""
    from my_jarvis.channels import update_binding
    from my_jarvis.channels.registry import _type_meta, load_binding

    if _type_meta(ctype) is None:
        raise HTTPException(404, "channel type not found")
    uid = body.userid.strip()
    if not uid:
        raise HTTPException(400, "userid 不能为空")
    cur = load_binding(ctype).allowed_userids if load_binding(ctype) else []
    if uid not in cur:
        cur.append(uid)
    b = update_binding(ctype, allowed_userids=cur)
    await _restart_wecom_bot()
    log.info("channel %s whitelist + %s", ctype, uid)
    return {"ok": True, "whitelist": b.allowed_userids}


@app.put("/api/channels/{ctype}/credentials")
async def channel_cred_put(
    ctype: str, body: ChannelCredIn, _: None = Depends(auth)
) -> dict:
    """写入钥匙串（只写；值不落配置、不入库、不回读）。"""
    from my_jarvis.channels.registry import _type_meta, cred_status, write_credential

    if _type_meta(ctype) is None:
        raise HTTPException(404, "channel type not found")
    if not any(c["name"] == body.name for c in cred_status(ctype)):
        raise HTTPException(400, f"凭据名 {body.name} 未在该通道声明")
    if not body.value:
        raise HTTPException(400, "凭据值不能为空")
    try:
        write_credential(ctype, body.name, body.value)
    except ValueError as e:
        raise HTTPException(400, str(e))
    except Exception as e:  # noqa: BLE001
        raise HTTPException(500, f"写入钥匙串失败: {e}")
    await _restart_wecom_bot()
    return {"ok": True, "name": body.name}


@app.delete("/api/channels/{ctype}/credentials")
async def channel_cred_delete(
    ctype: str, body: ChannelCredIn, _: None = Depends(auth)
) -> dict:
    from my_jarvis.channels import delete_credential

    delete_credential(ctype, body.name)
    await _restart_wecom_bot()
    return {"ok": True}


async def _restart_wecom_bot() -> None:
    """绑定/凭据变更后按最新配置重连（未绑定则停）。"""
    from my_jarvis.entrances.wecom import WECOM_BOT
    from my_jarvis.entrances.whatsapp import WA_BRIDGE

    try:
        await WECOM_BOT.restart(router)
    except Exception:
        log.warning("wecom bot restart failed", exc_info=True)
    try:
        await WA_BRIDGE.restart(router)
    except Exception:
        log.warning("whatsapp bridge restart failed", exc_info=True)


def _wecom_status() -> dict:
    from my_jarvis.entrances.wecom import WECOM_BOT

    return WECOM_BOT.status()


@app.post("/api/channels/whatsapp/reset")
async def channel_whatsapp_reset(_: None = Depends(auth)) -> dict:
    """删除 WhatsApp 会话并重启桥接（重新扫码）。"""
    from my_jarvis.entrances.whatsapp import WA_BRIDGE

    await WA_BRIDGE.reset_session()
    WA_BRIDGE.maybe_start(router)
    return {"ok": True, "state": WA_BRIDGE.status()["state"]}


@app.post("/api/channels/wecom/test")
async def channel_wecom_test(_: None = Depends(auth)) -> dict:
    """连通性测试。⚠ 主连接在线时不再另开测试连接——新订阅会踢掉在线连接
    （企微规则），而测试连接随即关闭 = 通道静默死亡。在线即凭据有效。"""
    from my_jarvis.entrances.wecom import WECOM_BOT

    if WECOM_BOT.connected:
        return {"ok": True, "hint": "长连接在线（订阅有效），无需重复测试"}
    from my_jarvis.entrances.wecom import test_connection

    r = await test_connection()
    if r.get("ok"):
        WECOM_BOT.maybe_start(router)
    return r


class TermSessionIn(BaseModel):
    command: list[str] = []
    shell: bool = False
    cwd: str = ""
    zone: str = ""
    agent: str = ""
    launch_id: str = ""
    cols: int = 0
    rows: int = 0


@app.post("/api/term/sessions")
async def term_open(body: TermSessionIn, _: None = Depends(auth)) -> dict:
    """开一个交互终端会话。走完整权限路径（写级默认确认）。

    - 通用命令：command 数组 + cwd；无日志（pty 回显会把输入也记进日志）
    - 开发区代理：zone + agent → 用代理档案命令，记 agent_runs、输出落日志
    """
    from my_jarvis.terminal import MANAGER
    from my_jarvis.tools.context import CURRENT_CTX, PermissionDenied, ToolContext

    cwd = body.cwd or str(Path.home())
    log_path = None
    zone_id, agent = "", ""
    if body.zone and not body.agent:
        # Shell 会话也归属开发区（会话页签与自动重连按 zone 过滤）
        from my_jarvis.devzones import get_zone

        z = get_zone(body.zone)
        if z is None:
            raise HTTPException(400, f"开发区 {body.zone} 不存在")
        zone_id = z.id
    if body.zone and body.agent:
        from my_jarvis.devzones import get_profile, get_zone

        z = get_zone(body.zone)
        if z is None:
            raise HTTPException(400, f"开发区 {body.zone} 不存在")
        p = get_profile(body.agent)
        if p is None:
            raise HTTPException(400, f"代理档案 {body.agent} 不存在")
        if not p.installed():
            raise HTTPException(
                400, f"代理 {body.agent} 未安装（{p.detect} 不在 PATH）"
            )
        argv = p.interactive_command
        cwd = z.workdir
        zone_id, agent = z.id, p.name
        import uuid as _uuid

        rid = _uuid.uuid4().hex[:12]
        log_path = z.runs_dir / f"{rid}.log"
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with open(log_path, "w", encoding="utf-8") as fh:
            fh.write(
                f"# my-jarvis 交互会话 {rid}\n# agent: {' '.join(argv)}\n"
                f"# workdir: {cwd}\n\n"
            )
    else:
        argv = [str(a) for a in (body.command or [])]
        if body.shell or not argv:
            argv = (
                [os.environ.get("COMSPEC") or "cmd.exe"]
                if sys.platform == "win32"
                else [os.environ.get("SHELL") or "/bin/zsh"]
            )
    ctx = ToolContext(
        entrance=Entrance.web,
        session_id=f"term-launch-{body.launch_id}" if body.launch_id else "term-launch",
        engine=engine,
        store=store,
        send=broadcast,
        confirm_timeout_min=int(CFG.get("confirm", {}).get("default_timeout_min", 10)),
    )
    token = CURRENT_CTX.set(ctx)
    try:
        s = await MANAGER.open(
            argv,
            cwd,
            ctx,
            zone_id=zone_id,
            agent=agent,
            log_path=log_path,
            cols=body.cols,
            rows=body.rows,
        )
    except PermissionDenied as e:
        return {"ok": False, "error": f"权限系统拒绝：{e}"}
    except ValueError as e:
        raise HTTPException(400, str(e))
    finally:
        CURRENT_CTX.reset(token)
    if zone_id:
        store.create_agent_run(
            {
                "run_id": s.sid,
                "zone_id": zone_id,
                "agent": agent,
                "prompt": "（交互会话）",
                "workdir": cwd,
                "command": argv,
                "log_path": str(log_path),
                "pid": s.proc.pid,
                "entrance": "web",
                "workspace_id": "",
                "started_at": s.started_at,
            }
        )

        async def _finish(sess) -> None:
            from datetime import datetime as _dt

            dur = 0
            try:
                dur = int(
                    (_dt.now() - _dt.fromisoformat(sess.started_at)).total_seconds()
                    * 1000
                )
            except Exception:  # noqa: BLE001
                pass
            store.finish_agent_run(
                sess.sid,
                "done" if sess.exit_code == 0 else "failed",
                sess.exit_code,
                dur,
            )

        s.on_exit = _finish
    return {
        "ok": True,
        "sid": s.sid,
        "command": argv,
        "cwd": cwd,
        "zone_id": zone_id,
        "agent": agent,
    }


@app.get("/api/term/sessions")
async def term_list(_: None = Depends(auth)) -> list:
    from my_jarvis.terminal import MANAGER

    return MANAGER.list()


@app.post("/api/term/sessions/{sid}/kill")
async def term_kill(sid: str, _: None = Depends(auth)) -> dict:
    from my_jarvis.terminal import MANAGER

    r = await MANAGER.kill(sid)
    if r is None:
        raise HTTPException(404, "session not found")
    return {"ok": True, "sid": sid}


@app.websocket("/api/term/{sid}/ws")
async def term_ws(ws: WebSocket, sid: str) -> None:
    import base64 as _b64

    from my_jarvis.terminal import MANAGER

    if not _ws_origin_ok(ws):
        await ws.close(code=4403)
        return
    supplied = ws.query_params.get("token", "")
    if not TOKEN or not secrets.compare_digest(supplied, TOKEN):
        await ws.close(code=4401)
        return
    s = MANAGER.get(sid)
    if s is None:
        await ws.accept()
        await ws.send_json({"t": "e", "code": None, "error": "session not found"})
        await ws.close()
        return
    await ws.accept()
    s.clients.add(ws)
    log.info("term ws attach: %s (%d client(s))", sid, len(s.clients))
    try:
        while True:
            raw = await ws.receive_text()
            try:
                msg = json.loads(raw)
            except Exception:  # noqa: BLE001
                continue
            if msg.get("t") == "i" and msg.get("d"):
                s.write_input(_b64.b64decode(msg["d"]))
            elif msg.get("t") == "r":
                try:
                    s.resize(int(msg.get("c", 80)), int(msg.get("w", 24)))
                except (TypeError, ValueError):
                    pass
    except WebSocketDisconnect:
        pass
    finally:
        s.clients.discard(ws)
        log.info("term ws detach: %s (%d client(s))", sid, len(s.clients))


class CredentialPtyIn(BaseModel):
    action: str
    type: str = ""
    label: str = ""
    tags: list[str] = []


class CredentialVerifyIn(BaseModel):
    type: str
    confirmed: bool = False


def _credential_error(e: Exception) -> HTTPException:
    code = getattr(e, "code", None)
    status_code = 400
    if code == 20:
        status_code = 423
    elif code in ("not_found", 40):
        status_code = 404
    elif code in ("exists", "type_locked"):
        status_code = 409
    return HTTPException(status_code, getattr(e, "message", str(e)))


@app.get("/api/credentials/agent-pwd/status")
async def credentials_status(_: None = Depends(auth)) -> dict:
    from my_jarvis.credentials.agentpwd import AgentPwdError, status

    try:
        return {"ok": True, "status": await status()}
    except AgentPwdError as e:
        raise _credential_error(e)


@app.get("/api/credentials/agent-pwd/credentials")
async def credentials_list(_: None = Depends(auth)) -> dict:
    from my_jarvis.credentials.agentpwd import (
        AgentPwdError,
        ensure_unlocked,
        list_credentials,
    )

    try:
        await ensure_unlocked()
        return {"ok": True, "credentials": await list_credentials()}
    except AgentPwdError as e:
        raise _credential_error(e)


@app.post("/api/credentials/agent-pwd/pty")
async def credentials_pty(body: CredentialPtyIn, _: None = Depends(auth)) -> dict:
    from my_jarvis.credentials.agentpwd import (
        AgentPwdError,
        prepare_add,
        prepare_update,
        start_pty,
    )

    try:
        if body.action == "add":
            await prepare_add(body.type, body.label, body.tags)
        elif body.action == "update":
            await prepare_update(body.type, body.label, body.tags)
        elif body.action != "update":
            raise HTTPException(400, "action 须为 add|update")
        return {
            "ok": True,
            "session": await start_pty(body.action, body.type, body.label, body.tags),
        }
    except AgentPwdError as e:
        raise _credential_error(e)


@app.post("/api/credentials/agent-pwd/{label:path}/verify")
async def credentials_verify(
    label: str, body: CredentialVerifyIn, _: None = Depends(auth)
) -> dict:
    from my_jarvis.credentials.agentpwd import AgentPwdError, verify

    if not body.confirmed:
        raise HTTPException(400, "请确认执行凭据验证")
    try:
        return {"ok": True, "result": await verify(label, body.type)}
    except AgentPwdError as e:
        raise _credential_error(e)


class CredentialVerifyPtyIn(BaseModel):
    type: str
    fields: list[str] = []
    confirmed: bool = False


@app.post("/api/credentials/agent-pwd/{label:path}/verify/pty")
async def credentials_verify_pty(
    label: str, body: CredentialVerifyPtyIn, _: None = Depends(auth)
) -> dict:
    from my_jarvis.credentials import agentpwd

    if not body.confirmed:
        raise HTTPException(400, "请确认执行凭据验证")
    try:
        if not await agentpwd.cred_verify_supported():
            result = await agentpwd.verify(label, body.type)
            return {"ok": True, "result": result, "fallback": True}
        fields = agentpwd.validate_verify_fields(body.type, body.fields)
        session = await agentpwd.start_verify_pty(label, body.type, fields)
        return {"ok": True, "session": session}
    except agentpwd.AgentPwdError as e:
        raise _credential_error(e)


class CredentialRenameIn(BaseModel):
    new_label: str


@app.post("/api/credentials/agent-pwd/{label:path}/rename")
async def credentials_rename(
    label: str, body: CredentialRenameIn, _: None = Depends(auth)
) -> dict:
    from my_jarvis.credentials.agentpwd import AgentPwdError, rename_credential

    try:
        return {"ok": True, "result": await rename_credential(label, body.new_label)}
    except AgentPwdError as e:
        raise _credential_error(e)


@app.websocket("/api/credentials/agent-pwd/pty/{sid}/ws")
async def credentials_pty_ws(ws: WebSocket, sid: str) -> None:
    import base64 as _b64

    from my_jarvis.credentials.agentpwd import get_pty, write_pty

    if not _ws_origin_ok(ws):
        await ws.close(code=4403)
        return
    supplied = ws.query_params.get("token", "")
    if not TOKEN or not secrets.compare_digest(supplied, TOKEN):
        await ws.close(code=4401)
        return
    session = get_pty(sid)
    if session is None:
        await ws.accept()
        await ws.send_json({"t": "e", "code": None, "error": "session not found"})
        await ws.close()
        return
    await ws.accept()
    session.clients.add(ws)
    try:
        while True:
            raw = await ws.receive_text()
            try:
                msg = json.loads(raw)
            except Exception:  # noqa: BLE001
                log.debug("invalid credential PTY message from %s", sid)
                continue
            if msg.get("t") == "i" and msg.get("d"):
                write_pty(sid, _b64.b64decode(msg["d"]))
    except WebSocketDisconnect:
        pass
    finally:
        session.clients.discard(ws)
        if not session.exited:
            await session.kill()


@app.get("/api/memories")
async def memories_list(
    workspace_id: str | None = None,
    scope: str | None = None,
    status: str = "active",
    q: str | None = None,
    category: str | None = None,
    _: None = Depends(auth),
) -> list:
    return store.list_memories(
        workspace_id=workspace_id, scope=scope, status=status, q=q, category=category
    )


@app.get("/api/workspaces/{ws_id}/export")
async def workspace_export(ws_id: str, inline: int = 0, _: None = Depends(auth)):
    """导出工作区/机器人/群聊的完整聊天记录为 Markdown（支持直接下载或 inline JSON 供存入笔记本）。"""
    from fastapi.responses import Response

    ws = store.workspace(ws_id)
    if ws is None:
        raise HTTPException(404, "workspace not found")
    msgs = store.chat_history(ws_id, limit=2000)
    bots_cache: dict[str, str] = {}
    lines = [
        f"# {ws.get('name') or ws_id}",
        "",
        f"- 导出时间：{time.strftime('%Y-%m-%d %H:%M:%S')}",
        f"- 类型：{ws.get('type') or 'ephemeral'}",
        f"- 消息数：{len(msgs)}",
        "",
        "---",
        "",
    ]
    for m in msgs:
        role = str(m.get("role") or "")
        if role == "user":
            who = "用户"
        elif role.startswith("bot:"):
            bid = role[4:]
            if bid not in bots_cache:
                b = store.bot(bid)
                bots_cache[bid] = (b.get("name") if b else None) or bid
            who = f"机器人 · {bots_cache[bid]}"
        else:
            who = "Jarvis"
        ts = str(m.get("created_at") or "")[:19].replace("T", " ")
        lines.append(f"### {who}" + (f" ({ts})" if ts else ""))
        lines.append("")
        lines.append(str(m.get("text") or "").strip())
        lines.append("")
    md = "\n".join(lines).strip() + "\n"
    if inline:
        return {
            "ok": True,
            "title": ws.get("name") or ws_id,
            "markdown": md,
            "count": len(msgs),
        }
    from urllib.parse import quote as _url_quote

    raw_name = str(ws.get("name") or ws_id)[:40]
    ascii_name = (
        "".join(
            c if (c.isascii() and (c.isalnum() or c in "-_")) else "_" for c in raw_name
        ).strip("_")
        or "chat"
    )
    utf8_name = _url_quote(f"{raw_name}.md")
    return Response(
        content=md.encode("utf-8"),
        media_type="text/markdown; charset=utf-8",
        headers={
            "Content-Disposition": f"attachment; filename=\"{ascii_name}.md\"; filename*=UTF-8''{utf8_name}"
        },
    )


@app.get("/api/memories/preview")
async def memories_preview(
    workspace_id: str = "", query: str = "", _: None = Depends(auth)
) -> dict:
    """注入预览：当前对话轮实际会注入哪些记忆、多少字符；传 query 时同时返回模拟召回结果。"""
    from my_jarvis.tools.memory import PROMPT_BUDGET, memory_prompt

    text = memory_prompt(workspace_id=workspace_id, store=store)
    rows = store.memories_for_prompt(workspace_id=workspace_id, limit=PROMPT_BUDGET)
    active = store.count_memories()
    out: dict = {
        "text": text,
        "injected": len(rows),
        "active_total": active,
        "chars": len(text),
    }
    q = (query or "").strip()
    if q:
        hits = store.recall_memories(q, workspace_id=workspace_id, limit=8)
        out["query"] = q
        out["recalled"] = [
            {
                "id": h.get("id"),
                "key": h.get("key"),
                "value": str(h.get("value") or "")[:200],
                "scope": h.get("scope"),
                "category": h.get("category") or "",
                "pinned": bool(h.get("pinned")),
                "hits": int(h.get("hits") or 0),
            }
            for h in hits
        ]
    return out


class MemoryIn(BaseModel):
    key: str
    value: str
    scope: str = "global"  # global | workspace
    workspace_id: str = ""
    category: str = ""
    pinned: bool = False
    expires_at: str | None = None


@app.post("/api/memories")
async def memory_create(body: MemoryIn, _: None = Depends(auth)) -> dict:
    key = (body.key or "").strip()
    val = (body.value or "").strip()
    if not key:
        raise HTTPException(400, "记忆键不能为空")
    if not val:
        raise HTTPException(400, "记忆内容不能为空")
    if body.scope not in ("global", "workspace"):
        raise HTTPException(400, "scope 须为 global|workspace")
    if body.scope == "workspace":
        if not body.workspace_id:
            raise HTTPException(400, "scope=workspace 时 workspace_id 必填")
        if store.workspace(body.workspace_id) is None:
            raise HTTPException(400, "工作区不存在")
    ws = "" if body.scope == "global" else body.workspace_id
    existing = store.conn.execute(
        "SELECT id FROM memories WHERE scope=? AND workspace_id=? AND key=?"
        " AND status='active'",
        (body.scope, ws, key),
    ).fetchone()
    if existing:
        raise HTTPException(409, f"同键记忆已存在 (id={existing['id']})，请编辑或删除")
    now = time.strftime("%Y-%m-%dT%H:%M:%S")
    cur = store.conn.execute(
        "INSERT INTO memories (key, value, scope, workspace_id, category,"
        " pinned, status, expires_at, created_at, updated_at, created_from)"
        " VALUES (?,?,?,?,?,?,'active',?,?,?,'manual')",
        (
            key,
            val,
            body.scope,
            ws,
            (body.category or "").strip(),
            1 if body.pinned else 0,
            body.expires_at,
            now,
            now,
        ),
    )
    mid = int(cur.lastrowid)
    store._sync_memory_fts(mid, key, val, (body.category or "").strip(), "active")
    store.conn.commit()
    return {"ok": True, "id": mid}


class MemoryPatchIn(BaseModel):
    key: str | None = None
    value: str | None = None
    category: str | None = None
    pinned: bool | None = None
    status: str | None = None  # active | archived
    expires_at: str | None = None


@app.put("/api/memories/{mid}")
async def memory_update(mid: int, body: MemoryPatchIn, _: None = Depends(auth)) -> dict:
    fields = body.model_dump()
    if fields.get("key") is not None:
        fields["key"] = fields["key"].strip()
        if not fields["key"]:
            raise HTTPException(400, "记忆键不能为空")
    if fields.get("value") is not None:
        fields["value"] = fields["value"].strip()
        if not fields["value"]:
            raise HTTPException(400, "记忆内容不能为空")
    try:
        row = store.update_memory(mid, **fields)
    except ValueError as e:
        raise HTTPException(409, str(e))
    if row is None:
        raise HTTPException(404, "memory not found")
    return {"ok": True, "memory": row}


@app.delete("/api/memories/{mid}")
async def memory_delete(mid: int, _: None = Depends(auth)) -> dict:
    if not store.delete_memory(mid):
        raise HTTPException(404, "memory not found")
    return {"ok": True}


@app.post("/api/shortcuts/record/{rid}/refine")
async def record_refine(rid: str, _: None = Depends(auth)) -> dict:
    """录制草稿 → LLM 整理（生成说明/清理脚本/提炼参数/自动 ID）。"""
    from my_jarvis.shortcuts.recording import poll, prepare_draft

    rec = await poll(rid)
    if rec is None or rec.state != "finished":
        raise HTTPException(400, "录制草稿不可用（需先完成录制）")
    from my_jarvis.shortcuts.refine import refine_draft

    result = await refine_draft(rec.script_text, rec.mode)
    if "error" in result:
        return {"ok": False, "error": result["error"]}
    try:
        result["script_text"], result["params"] = prepare_draft(rec, result)
    except (TypeError, ValueError) as e:
        return {"ok": False, "error": str(e)}
    from my_jarvis.shortcuts.registry import CATEGORIES

    if result.get("category") not in CATEGORIES:
        result["category"] = "其他"
    if result.get("id") and not re.fullmatch(r"[a-z0-9][a-z0-9-]{2,63}", result["id"]):
        result.pop("id", None)
    return {"ok": True, "refined": result}


class _FixIn(BaseModel):
    failing: str = ""
    error: str = ""
    apply: bool = False  # 一键修复：拿到修复建议后直接写回快捷指令


class _FixTurnIn(BaseModel):
    messages: list[
        dict
    ] = []  # 完整对话历史（前端持有）[{role, content:[{type,text/image_url...}]}]
    script_text: str = ""  # 当前脚本
    kind: str = "shell"


@app.post("/api/shortcuts/{sc_id}/fix-turn")
async def shortcut_fix_turn(
    sc_id: str, body: _FixTurnIn, _: None = Depends(auth)
) -> dict:
    """编辑抽屉的多轮对话修复：前端传完整消息历史（含人工纠正），LLM 出新提案。

    无状态：会话历史由前端持有，服务端只做 LLM 调用。消息支持 vision parts。
    """
    from my_jarvis.agent.core import _client_for, _resolve_route
    from my_jarvis.shortcuts import get_shortcut

    s = get_shortcut(sc_id)
    if s is None:
        raise HTTPException(404, "shortcut not found")
    try:
        name, base_url, api_key, _, _env = _resolve_route("light")
        if not api_key:
            return {"ok": False, "error": "未找到 API key（环境变量与钥匙串均无）"}
        client = _client_for(base_url, api_key)
        resp = await client.chat.completions.create(
            model=name, temperature=0.1, messages=body.messages
        )
    except Exception as e:
        return {"ok": False, "error": f"LLM 调用失败：{str(e)[:200]}"}
    content = (resp.choices[0].message.content or "").strip()
    import re as _re

    content = _re.sub(r"^```[\w]*\n?|\n?```$", "", content)
    try:
        proposal = json.loads(content)
        if "fixed_script" not in proposal:
            raise ValueError("missing fixed_script")
        return {"ok": True, "proposal": proposal, "reply": content}
    except Exception:
        # LLM 没按 JSON 格式回——把原文当 explanation 返回，前端展示
        return {
            "ok": True,
            "proposal": {"explanation": content[:500], "fixed_script": ""},
            "reply": content,
        }


@app.post("/api/shortcuts/{sc_id}/fix")
async def shortcut_fix(
    sc_id: str, body: _FixIn | None = None, _: None = Depends(auth)
) -> dict:
    """调试失败的脚本 → LLM 修复建议。

    自动试跑与手工「运行」是同一种执行：逐行经权限引擎判定、确认、审计
    （此前这里直接起子进程，判定/确认/审计全部绕过）。请求体可选传
    {failing, error}（前端有调试结果就传，省掉自动试跑）。
    """
    from my_jarvis.params import coerce_params
    from my_jarvis.shortcuts import get_shortcut
    from my_jarvis.shortcuts.refine import fix_script
    from my_jarvis.shortcuts.runner import prepared_spec, tool_call_for
    from my_jarvis.tools.base import ExecSpec
    from my_jarvis.tools.context import (
        CURRENT_CTX,
        PermissionDenied,
        ToolContext,
        exec_guarded,
    )
    from my_jarvis.tools.shell import denial_text

    s = get_shortcut(sc_id)
    if s is None:
        raise HTTPException(404, "shortcut not found")
    failing, error = (body.failing if body else ""), (body.error if body else "")
    denied = ""
    if not failing or not error:
        given, errs = coerce_params(s.params, s.fill_defaults({}))
        if errs:
            return {"ok": False, "error": "; ".join(errs)}
        if s.script_kind == "prompt":
            return {
                "ok": False,
                "error": "提示词类型快捷指令无脚本可调试——在对话或「运行」里直接执行",
            }
        spec, tmp, classify_text = prepared_spec(s, given)
        ctx = ToolContext(
            entrance=Entrance.web,
            session_id=f"shortcut-{sc_id}",
            engine=engine,
            store=store,
            send=broadcast,
            confirm_timeout_min=int(
                CFG.get("confirm", {}).get("default_timeout_min", 10)
            ),
            workspace_id="",
        )
        token = CURRENT_CTX.set(ctx)
        try:
            if s.script_kind == "shell":
                from my_jarvis.workflow.engine import render

                variables = {f"params.{k}": v for k, v in given.items()}
                for line in s.script_text().split("\n"):
                    if not line.strip() or line.strip().startswith("#"):
                        continue
                    rendered = render(line, variables)
                    try:
                        r = await exec_guarded(
                            tool_call_for(s, given, classify_text=rendered),
                            f"[调试] 试跑《{s.name}》的一行: {rendered[:120]}",
                            ExecSpec(kind="shell", script_text=rendered, timeout=30),
                        )
                    except PermissionDenied as e:
                        denied = denial_text(e)
                        break
                    if r.exit_code != 0:
                        failing, error = rendered, r.brief(limit=2000)
                        break
            else:
                try:
                    r = await exec_guarded(
                        tool_call_for(s, given, classify_text),
                        f"[调试] 试跑《{s.name}》",
                        spec,
                    )
                except PermissionDenied as e:
                    denied = denial_text(e)
                else:
                    if r.exit_code != 0:
                        failing, error = "(整体执行)", r.brief(limit=2000)
        finally:
            from my_jarvis.shortcuts.runner import cleanup_prepared

            cleanup_prepared(tmp)
            CURRENT_CTX.reset(token)
    if denied:
        return {"ok": False, "error": denied}
    if not failing:
        return {"ok": True, "message": "脚本执行正常，无需修复"}
    result = await fix_script(s.script_text(), failing, error, s.script_kind)
    if "error" in result:
        return {"ok": False, "error": result["error"]}
    fixed = result.get("fixed_script") or ""
    applied = False
    if (body or _FixIn()).apply and fixed:
        if s.script_kind == "python":
            # 写回前恢复失败现场捕获（见 ensure_failure_capture docstring）
            from my_jarvis.shortcuts.record_browser import ensure_failure_capture

            fixed = ensure_failure_capture(fixed)
        # 一键修复：修复建议直接写回（走 update_shortcut 的完整校验）
        from my_jarvis.shortcuts import update_shortcut as _update

        data = {
            "name": s.name,
            "description": s.description,
            "category": s.category,
            "subcategory": s.subcategory,
            "script": {"kind": s.script_kind, "risk": s.risk, "timeout": s.timeout},
            "script_text": fixed,
            "params": s.params,
            "status": s.status,
        }
        updated = _update(sc_id, data)
        applied = updated is not None
        log.info("quick-fix applied for shortcut %s: %s", sc_id, applied)
    return {
        "ok": True,
        "original": s.script_text(),
        "fixed": fixed,
        "explanation": result.get("explanation") or "",
        "applied": applied,
    }


@app.get("/api/connectors")
async def connectors_list(_: None = Depends(auth)) -> list:
    from my_jarvis.connectors.manager import MANAGER

    return MANAGER.status()


@app.get("/api/connectors/{cid}")
async def connector_get(cid: str, _: None = Depends(auth)) -> dict:
    from my_jarvis.connectors import get_connector
    from my_jarvis.connectors.manager import MANAGER

    c = get_connector(cid)
    if c is None:
        raise HTTPException(404, "connector not found")
    return {
        **c.brief(),
        "online": MANAGER.is_online(cid),
        "tools": MANAGER.tools_of(cid),
        "error": MANAGER.error_of(cid),
    }


class ConnectorIn(BaseModel):
    id: str | None = None
    name: str = ""
    description: str = ""
    transport: str = "stdio"
    stdio: dict = {}  # {command, args, cwd, env}
    url: str = ""
    headers: dict = {}
    credentials: list[str] = []
    credential_target: str = "env"
    tool_filter: dict = {}
    timeout: float = 10
    status: str = "active"


@app.post("/api/connectors")
async def connector_create(body: ConnectorIn, _: None = Depends(auth)) -> dict:
    from my_jarvis.connectors import create_connector
    from my_jarvis.connectors.manager import MANAGER

    try:
        c = create_connector(body.model_dump())
    except ValueError as e:
        raise HTTPException(400, str(e))
    await MANAGER.reload()
    return {
        "ok": True,
        "id": c.id,
        "online": MANAGER.is_online(c.id),
        "error": MANAGER.error_of(c.id),
    }


@app.put("/api/connectors/{cid}")
async def connector_update(
    cid: str, body: ConnectorIn, _: None = Depends(auth)
) -> dict:
    from my_jarvis.connectors import update_connector
    from my_jarvis.connectors.manager import MANAGER

    data = body.model_dump()
    data.pop("id", None)
    try:
        c = update_connector(cid, data)
    except ValueError as e:
        raise HTTPException(400, str(e))
    if c is None:
        raise HTTPException(404, "connector not found")
    await MANAGER.reload()
    return {
        "ok": True,
        "id": cid,
        "online": MANAGER.is_online(cid),
        "error": MANAGER.error_of(cid),
    }


@app.delete("/api/connectors/{cid}")
async def connector_delete(cid: str, _: None = Depends(auth)) -> dict:
    from my_jarvis.connectors import delete_connector
    from my_jarvis.connectors.manager import MANAGER

    if not delete_connector(cid):
        raise HTTPException(404, "connector not found")
    await MANAGER.reload()
    return {"ok": True}


@app.post("/api/connectors/{cid}/status")
async def connector_status(
    cid: str, body: ScriptStatusIn, _: None = Depends(auth)
) -> dict:
    from my_jarvis.connectors import set_connector_status
    from my_jarvis.connectors.manager import MANAGER

    try:
        c = set_connector_status(cid, body.status)
    except ValueError as e:
        raise HTTPException(400, str(e))
    if c is None:
        raise HTTPException(404, "connector not found")
    await MANAGER.reload()
    return {
        "ok": True,
        "id": cid,
        "status": body.status,
        "online": MANAGER.is_online(cid),
        "error": MANAGER.error_of(cid),
    }


@app.post("/api/connectors/{cid}/test")
async def connector_test(cid: str, _: None = Depends(auth)) -> dict:
    """一次性连上并列出对方暴露的工具（不影响在线实例）。"""
    from my_jarvis.connectors.manager import test_connector

    return await test_connector(cid)


class CredentialIn(BaseModel):
    name: str
    value: str = ""


@app.put("/api/connectors/{cid}/credentials")
async def connector_set_credential(
    cid: str, body: CredentialIn, _: None = Depends(auth)
) -> dict:
    """写入凭据到系统钥匙串（值不落配置文件、不入数据库、不回读）。"""
    from my_jarvis.connectors import get_connector, write_credential
    from my_jarvis.connectors.manager import MANAGER

    c = get_connector(cid)
    if c is None:
        raise HTTPException(404, "connector not found")
    if body.name not in c.credentials:
        raise HTTPException(400, f"凭据名 {body.name} 未在该连接器中声明")
    if not body.value:
        raise HTTPException(400, "凭据值不能为空")
    try:
        write_credential(cid, body.name, body.value)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(500, f"写入钥匙串失败: {e}")
    await MANAGER.reload()
    return {"ok": True, "name": body.name}


@app.delete("/api/connectors/{cid}/credentials")
async def connector_del_credential(
    cid: str, body: CredentialIn, _: None = Depends(auth)
) -> dict:
    from my_jarvis.connectors import delete_credential, get_connector
    from my_jarvis.connectors.manager import MANAGER

    if get_connector(cid) is None:
        raise HTTPException(404, "connector not found")
    delete_credential(cid, body.name)
    await MANAGER.reload()
    return {"ok": True}


@app.get("/api/schedules/preview")
async def schedule_cron_preview(cron: str = "", _: None = Depends(auth)) -> dict:
    """校验 cron 表达式并返回未来 3 次真实触发时间，供定时任务表单实时预览。"""
    from datetime import datetime as _dt

    from my_jarvis.gateway.scheduler import cron_trigger

    expr = (cron or "").strip()
    if not expr:
        return {"ok": False, "error": "cron 不能为空", "next_runs": []}
    try:
        trig = cron_trigger(expr)
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": str(e), "next_runs": []}
    runs: list[str] = []
    cur = _dt.now().astimezone()
    prev = None
    for _ in range(3):
        nxt = trig.get_next_fire_time(prev, cur)
        if nxt is None:
            break
        runs.append(nxt.strftime("%Y-%m-%d %H:%M:%S"))
        prev = nxt
        cur = nxt
    return {"ok": True, "cron": expr, "next_runs": runs}


@app.get("/api/schedules")
async def schedules_list(_: None = Depends(auth)) -> dict:
    return {"items": scheduler.list_schedules()}


class ScheduleIn(BaseModel):
    cron: str
    kind: str  # skill | script | shortcut | workflow | llm
    payload: dict = {}
    push_entrance: str = "web"
    name: str = ""


@app.post("/api/schedules")
async def schedules_add(body: ScheduleIn, _: None = Depends(auth)) -> dict:
    try:
        Entrance(body.push_entrance)
    except ValueError:
        raise HTTPException(400, f"invalid entrance: {body.push_entrance}")
    if body.kind == "skill":
        from my_jarvis.skills.registry import get_skill

        if get_skill(str(body.payload.get("skill") or "")) is None:
            raise HTTPException(400, "技能不存在")
    elif body.kind == "workflow":
        from my_jarvis.workflow import get_workflow

        if get_workflow(str(body.payload.get("workflow") or "")) is None:
            raise HTTPException(400, "工作流不存在")
    elif body.kind == "shortcut":
        from my_jarvis.shortcuts import get_shortcut

        if get_shortcut(str(body.payload.get("shortcut") or "")) is None:
            raise HTTPException(400, "快捷指令不存在")
    elif body.kind == "script":
        if not body.payload.get("text"):
            raise HTTPException(400, "脚本内容不能为空")
    elif body.kind == "llm":
        if not body.payload.get("prompt"):
            raise HTTPException(400, "提示词不能为空")
    try:
        sid = scheduler.add(
            body.cron, body.kind, body.payload, body.push_entrance, name=body.name
        )
    except ValueError as e:
        raise HTTPException(400, f"{e}")
    return {"ok": True, "id": sid}


class NlScheduleIn(BaseModel):
    text: str


@app.post("/api/schedules/draft-from-nl")
async def schedule_draft_from_nl(body: NlScheduleIn, _: None = Depends(auth)) -> dict:
    """自然语言 → 定时任务草稿（LLM 解析 + 目标校验；只返回草稿，不落库）。"""
    from my_jarvis.gateway.scheduler import draft_from_nl

    groups = [
        {"id": w["id"], "name": w["name"]} for w in store.list_workspaces("bot_group")
    ]
    return await draft_from_nl(body.text.strip(), groups)


@app.put("/api/schedules/{sid}")
async def schedules_update(sid: str, body: ScheduleIn, _: None = Depends(auth)) -> dict:
    """编辑定时任务：更新 cron/kind/payload/name，重新注册 job。"""
    if sid.startswith("wf:"):
        raise HTTPException(
            400, "wf: 任务由工作流 on.schedule 声明，请在工作流编辑器中修改"
        )
    row = store.conn.execute("SELECT * FROM schedules WHERE id=?", (sid,)).fetchone()
    if not row:
        raise HTTPException(404, "schedule not found")
    if body.kind == "skill":
        from my_jarvis.skills.registry import get_skill

        if get_skill(str(body.payload.get("skill") or "")) is None:
            raise HTTPException(400, "技能不存在")
    elif body.kind == "workflow":
        from my_jarvis.workflow import get_workflow

        if get_workflow(str(body.payload.get("workflow") or "")) is None:
            raise HTTPException(400, "工作流不存在")
    elif body.kind == "shortcut":
        from my_jarvis.shortcuts import get_shortcut

        if get_shortcut(str(body.payload.get("shortcut") or "")) is None:
            raise HTTPException(400, "快捷指令不存在")
    from my_jarvis.gateway.scheduler import cron_trigger

    try:
        trig = cron_trigger(body.cron)
    except ValueError as e:
        raise HTTPException(400, f"cron 表达式不合法：{e}") from e
    store.conn.execute(
        "UPDATE schedules SET cron=?, kind=?, payload_json=?, name=? WHERE id=?",
        (
            body.cron,
            body.kind,
            json.dumps(body.payload, ensure_ascii=False),
            body.name or "",
            sid,
        ),
    )
    store.conn.commit()
    try:
        scheduler.sched.remove_job(sid)
    except Exception:  # noqa: BLE001
        pass
    if int(row["enabled"] or 0):
        scheduler.sched.add_job(
            scheduler._fire, trig, args=[sid], id=sid, replace_existing=True
        )
    return {"ok": True, "id": sid}


@app.post("/api/schedules/{sid}/toggle")
async def schedules_toggle(sid: str, _: None = Depends(auth)) -> dict:
    try:
        state = scheduler.toggle(sid)
    except ValueError as e:
        raise HTTPException(400, str(e))
    if state is None:
        raise HTTPException(404, "schedule not found")
    return {"ok": True, "state": state}


@app.post("/api/schedules/{sid}/run")
async def schedules_run_now(sid: str, _: None = Depends(auth)) -> dict:
    try:
        return {"ok": True, "state": scheduler.run_now(sid)}
    except KeyError:
        raise HTTPException(404, "schedule not found")


@app.delete("/api/schedules/{sid}")
async def schedules_rm(sid: str, _: None = Depends(auth)) -> dict:
    try:
        if not scheduler.remove(sid):
            raise HTTPException(404, "schedule not found")
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"ok": True}


_CONFIG_KEYS = (
    "server",
    "confirm",
    "heartbeat",
    "models",
    "wecom",
    "session",
    "skill_market",
    "system",
)


@app.get("/api/config")
async def config_get(_: None = Depends(auth)) -> dict:
    from my_jarvis.agent.core import model_route, model_routes

    out = {k: CFG.get(k) for k in _CONFIG_KEYS if CFG.get(k) is not None}
    out["key_status"] = model_route("strong")
    out["model_routes"] = model_routes()
    return out


class ConfigIn(BaseModel):
    server: dict | None = None
    confirm: dict | None = None
    heartbeat: dict | None = None
    models: dict | None = None
    session: dict | None = None
    skill_market: dict | None = None
    system: dict | None = None


def _normalize_gateways(new_gws: list, existing_gws: list) -> list[dict]:
    """models.gateways 落盘前规范化：按 name 合并旧字段；强制恰有一个 enabled。

    条目缺 name 直接丢弃；多个 enabled 保留第一个；一个都没有时启用第一个网关
    （列表非空的前提下）。与旧扁平配置兼容：gateways 缺失或为空 → 原样返回 []。
    """
    old_by_name = {
        str(g.get("name") or ""): g
        for g in (existing_gws or [])
        if isinstance(g, dict) and g.get("name")
    }
    out: list[dict] = []
    seen: set[str] = set()
    for g in new_gws or []:
        if not isinstance(g, dict):
            continue
        name = str(g.get("name") or "").strip()
        if not name or name in seen:
            log.warning("models.gateways: 丢弃缺 name 或重名的网关条目 %r", name)
            continue
        seen.add(name)
        merged = {**old_by_name.get(name, {}), **g}
        merged["name"] = name
        merged["enabled"] = bool(merged.get("enabled"))
        # key 只进钥匙串：落盘前剥掉任何手写进 yaml 的 key 字段
        merged.pop("api_key", None)
        merged.pop("clear_key", None)
        out.append(merged)
    enabled = [g for g in out if g["enabled"]]
    if out and len(enabled) > 1:
        log.warning(
            "models.gateways: 多个网关同时启用，保留第一个 %s", enabled[0]["name"]
        )
        for g in out:
            g["enabled"] = g is enabled[0]
    elif out and not enabled:
        log.info("models.gateways: 无启用网关，自动启用第一个 %s", out[0]["name"])
        out[0]["enabled"] = True
    return out


def _normalize_model_items(new_items: list, existing_items: list) -> list[dict]:
    """models.items 落盘前规范化：按 id 合并旧字段；强制恰有一个 is_default。

    key 字段（api_key/clear_key）在调用方写入钥匙串（model/<id>）后剥掉；
    这里再防御性剥一次，key 永不落 jarvis.yaml。缺 id 的条目自动生成
    （provider-model 去重）；model 缺失的条目丢弃。
    """
    import re

    def _slug(prov: str, model: str) -> str:
        base = re.sub(r"[^A-Za-z0-9_-]+", "-", f"{prov}-{model}".strip("-")).strip("-")
        return (base or "model").lower()[:60]

    old_by_id = {
        str(it.get("id") or ""): it
        for it in (existing_items or [])
        if isinstance(it, dict) and it.get("id")
    }
    out: list[dict] = []
    key_ops: list[tuple[str, str | None, bool]] = []  # (id, api_key|None, clear)
    seen: set[str] = set()
    for it in new_items or []:
        if not isinstance(it, dict):
            continue
        iid = str(it.get("id") or "").strip()
        model = str(it.get("model") or "").strip()
        if not model:
            log.warning("models.items: 丢弃缺 model 的条目")
            continue
        if not iid or iid in seen:
            base = _slug(str(it.get("provider") or ""), model)
            iid, n = base, 2
            while iid in seen:
                iid = f"{base}-{n}"
                n += 1
        seen.add(iid)
        it_key = it.pop("api_key", None)
        clear = bool(it.pop("clear_key", None))
        if it_key or clear:
            key_ops.append((iid, str(it_key) if it_key else None, clear))
        merged = {**old_by_id.get(iid, {}), **it}
        merged["id"] = iid
        merged["model"] = model
        merged["provider"] = str(merged.get("provider") or "").strip()
        merged["base_url"] = str(merged.get("base_url") or "").strip()
        merged["is_default"] = bool(merged.get("is_default"))
        merged.pop("api_key", None)
        merged.pop("clear_key", None)
        out.append(merged)
    defaults = [it for it in out if it["is_default"]]
    if out and len(defaults) > 1:
        log.warning("models.items: 多个 is_default，保留第一个 %s", defaults[0]["id"])
        for it in out:
            it["is_default"] = it is defaults[0]
    elif out and not defaults:
        out[0]["is_default"] = True
    return out, key_ops


def _apply_models_update(models: dict) -> dict:
    """models 段落盘前处理：api_key 存钥匙串；保留别名/网关内附加键。

    每个网关的 `api_key` 写入钥匙串专属条目 `my-jarvis/gateway/<name>`
    （`clear_key: true` 删除该条目）——key 永不落 jarvis.yaml。
    """
    models = dict(models)
    api_key = models.pop("api_key", None)
    if api_key is not None:
        import keyring

        if api_key:
            keyring.set_password("my-jarvis", "openai_api_key", api_key)
            log.info("api key saved to keyring")
        else:
            try:
                keyring.delete_password("my-jarvis", "openai_api_key")
            except Exception:  # noqa: BLE001
                pass
    existing = CFG.get("models") or {}
    if "items" in models:
        import keyring

        # 先规范化（缺 id 的条目在此分配 id），再按 id 写/删钥匙串里的模型专属 key
        models["items"], key_ops = _normalize_model_items(
            models.get("items"), existing.get("items")
        )
        for iid, it_key, clear in key_ops:
            if it_key:  # 模型专属 key → 钥匙串条目 model/<id>
                keyring.set_password("my-jarvis", f"model/{iid}", it_key)
                log.info("api key saved to keyring (model/%s)", iid)
            elif clear:
                try:
                    keyring.delete_password("my-jarvis", f"model/{iid}")
                    log.info("api key removed (model/%s)", iid)
                except Exception:  # noqa: BLE001
                    pass
    if "gateways" in models:
        import keyring

        for g in models.get("gateways") or []:
            if not isinstance(g, dict):
                continue
            gname = str(g.get("name") or "").strip()
            if not gname:
                continue
            gw_key = g.pop("api_key", None)
            clear = bool(g.pop("clear_key", None))
            if gw_key:  # 非空字符串 → 写入该网关专属条目
                keyring.set_password("my-jarvis", f"gateway/{gname}", str(gw_key))
                log.info("api key saved to keyring (gateway/%s)", gname)
            elif clear:
                try:
                    keyring.delete_password("my-jarvis", f"gateway/{gname}")
                    log.info("api key removed (gateway/%s)", gname)
                except Exception:  # noqa: BLE001
                    pass
        models["gateways"] = _normalize_gateways(
            models.get("gateways"), existing.get("gateways")
        )
    for k, v in existing.items():
        if k not in models and k != "api_key":
            models[k] = v
    for alias in ("strong", "light"):
        new, old = models.get(alias), existing.get(alias)
        if isinstance(new, dict) and isinstance(old, dict):
            models[alias] = {**old, **new}
    return models


@app.put("/api/config")
async def config_put(body: ConfigIn, _: None = Depends(auth)) -> dict:
    updates = {k: v for k, v in body.model_dump().items() if v is not None}
    if not updates:
        raise HTTPException(400, "无可更新段")
    if "models" in updates:
        models = _apply_models_update(updates["models"])
        for _url in _config_base_urls(models):
            _url = str(_url)
            if _url:
                problem = plain_http_problem(_url)
                if problem:
                    raise HTTPException(400, f"models.base_url 不合法：{problem}")
        updates["models"] = models
    raw = yaml.safe_load((CONFIG_DIR / "jarvis.yaml").read_text(encoding="utf-8")) or {}
    raw.update(updates)
    (CONFIG_DIR / "jarvis.yaml").write_text(
        yaml.safe_dump(raw, allow_unicode=True, sort_keys=False), encoding="utf-8"
    )
    CFG.update(updates)
    if "system" in updates:
        pass
    if "models" in updates:
        from my_jarvis.agent.core import reset_model_cache

        reset_model_cache()
        _m = updates["models"] or {}
        if any(u and "api.openai.com" not in u for u in _config_base_urls(_m)):
            os.environ["OPENAI_AGENTS_DISABLE_TRACING"] = "1"
            try:
                from agents import set_tracing_disabled

                set_tracing_disabled(True)
            except Exception:  # noqa: BLE001
                pass
    log.info("config updated: %s", ", ".join(updates))
    return {
        "ok": True,
        "restart_hint": "server.port 与 heartbeat 修改需重启 Gateway 生效",
    }


@app.post("/api/config/test-model")
async def config_test_model(
    alias: str = "strong",
    id: str | None = None,
    gateway: str | None = None,
    _: None = Depends(auth),
) -> dict:
    """id / gateway（旧参数名）＝模型定义 id；缺省测当前默认模型。"""
    model_id = id or gateway
    if model_id is None and alias not in ("strong", "light"):
        raise HTTPException(400, "alias 须为 strong|light，或用 id 指定模型")
    from my_jarvis.agent.core import test_model_route

    result = await test_model_route(alias, gateway=model_id)
    result["route"]["base_url"] = str(result["route"]["base_url"])[:80]
    log.info("model route test (%s|%s): ok=%s", model_id, alias, result.get("ok"))
    return result


class ListModelsIn(BaseModel):
    base_url: str
    api_key: str | None = None
    id: str | None = None  # 已有模型条目：key 从钥匙串取（不回传前端）


@app.post("/api/config/list-models")
async def config_list_models(body: ListModelsIn, _: None = Depends(auth)) -> dict:
    """拉取 provider 的模型列表（OpenAI 兼容 GET {base_url}/models）——
    填好 base_url + api_key 后，model 字段变成下拉选择。"""
    import httpx as _httpx

    from my_jarvis.agent.core import _api_key

    base = body.base_url.strip().rstrip("/")
    if not base:
        raise HTTPException(400, "base_url 必填")
    key = body.api_key or None
    source = "request"
    if not key and body.id:
        key, source = _api_key("OPENAI_API_KEY", body.id)
    if not key:
        key, source = _api_key("OPENAI_API_KEY")
    if not key:
        return {"ok": False, "error": "未找到 API key（请先填写）"}
    try:
        async with _httpx.AsyncClient(timeout=15) as client:
            resp = await client.get(
                f"{base}/models", headers={"Authorization": f"Bearer {key}"}
            )
        resp.raise_for_status()
        data = resp.json()
        ids = sorted({str(m.get("id")) for m in data.get("data") or [] if m.get("id")})
        return {"ok": True, "models": ids, "key_source": source}
    except Exception as e:
        return {"ok": False, "error": str(e)[:300]}


@app.get("/api/config/providers")
async def config_providers(_: None = Depends(auth)) -> list:
    """内置服务提供商（控制台"添加模型"的下拉选项）。"""
    from my_jarvis.agent.providers import PROVIDERS

    return [dict(p) for p in PROVIDERS]


@app.get("/api/subagents")
async def subagents_list(_: None = Depends(auth)) -> dict:
    """多 Agent 编排的定义清单：Orchestrator 与执行 agent（内置 + 用户覆盖）及加载错误。

    定义每轮对话重新加载：改 ~/.my-jarvis/subagents/<name>.yaml 后下一条消息即生效。
    """
    from my_jarvis.subagents import listing

    return listing()


class SubAgentDocIn(BaseModel):
    yaml_text: str | None = None
    form: dict | None = None


class SubAgentFormIn(BaseModel):
    name: str = ""
    form: dict


class SubAgentParseIn(BaseModel):
    yaml_text: str


class SubAgentStatusIn(BaseModel):
    status: str


@app.get("/api/subagents/tool-choices")
async def subagent_tool_choices(_: None = Depends(auth)) -> dict:
    """Agent 表单可选择的工具目录（静态工具 + run_script 动态工具）。"""
    from my_jarvis.subagents.catalog import DYNAMIC_TOOLS, TOOL_CATALOG

    return {"ok": True, "tools": sorted([*TOOL_CATALOG, *DYNAMIC_TOOLS])}


@app.get("/api/subagents/{name}/form")
async def subagent_form_get(name: str, _: None = Depends(auth)) -> dict:
    """当前生效定义的结构化表单数据与等效 YAML，供表单编辑器初始化。"""
    from my_jarvis.subagents.form import dump_yaml, effective_definition, yaml_to_form

    try:
        data = effective_definition(name)
    except (KeyError, ValueError) as e:
        raise HTTPException(404, str(e))
    return {
        "ok": True,
        "name": name,
        "form": yaml_to_form(data),
        "yaml_text": dump_yaml(data),
    }


@app.post("/api/subagents/render-yaml")
async def subagent_render_yaml(body: SubAgentFormIn, _: None = Depends(auth)) -> dict:
    """表单 → YAML 预览，不落盘。"""
    from my_jarvis.subagents.form import form_to_yaml

    try:
        text = form_to_yaml(
            body.name or str(body.form.get("name") or "preview_agent"), body.form
        )
    except (ValueError, TypeError) as e:
        raise HTTPException(400, str(e))
    return {"ok": True, "yaml_text": text}


@app.post("/api/subagents/parse-yaml")
async def subagent_parse_yaml(body: SubAgentParseIn, _: None = Depends(auth)) -> dict:
    """YAML → 表单预览，不落盘；完整校验仍在保存时进行。"""
    from my_jarvis.subagents.form import FORM_FIELD_MAP, yaml_to_form

    try:
        data = yaml.safe_load(body.yaml_text)
    except yaml.YAMLError as e:
        raise HTTPException(400, f"YAML 语法错误: {e}")
    if not isinstance(data, dict):
        raise HTTPException(400, "YAML 顶层须为映射")
    fields = [key for name in data for key in FORM_FIELD_MAP.get(name, ())]
    return {"ok": True, "form": yaml_to_form(data), "fields": fields}


@app.get("/api/subagents/{name}")
async def subagent_get(name: str, _: None = Depends(auth)) -> dict:
    """单份定义的 YAML 原文（编辑器用）：用户文件优先，其次内置原文。"""
    from my_jarvis.subagents import get_yaml_text

    d = get_yaml_text(name)
    if d is None:
        raise HTTPException(404, "subagent not found")
    return d


@app.put("/api/subagents/{name}")
async def subagent_put(name: str, body: SubAgentDocIn, _: None = Depends(auth)) -> dict:
    """新建/覆盖定义（写入用户目录；同名内置定义按深合并覆盖）。落盘前先校验。"""
    from my_jarvis.subagents import save_from_text
    from my_jarvis.subagents.form import save_from_form

    try:
        if body.form is not None:
            save_from_form(name, body.form)
        elif body.yaml_text is not None:
            save_from_text(name, body.yaml_text)
        else:
            raise ValueError("yaml_text 或 form 必填")
    except (ValueError, TypeError) as e:
        raise HTTPException(400, str(e))
    log.info("subagent saved: %s", name)
    return {"ok": True, "name": name}


@app.delete("/api/subagents/{name}")
async def subagent_delete(name: str, _: None = Depends(auth)) -> dict:
    """删除用户目录里的定义文件：自定义定义删除；内置的覆盖还原为内置。

    主 Agent（调度中心）不允许删除 → 400。
    """
    from my_jarvis.subagents import delete_user_def

    try:
        if not delete_user_def(name):
            raise HTTPException(404, "subagent not found")
    except ValueError as e:
        raise HTTPException(400, str(e))
    log.info("subagent user file deleted: %s", name)
    return {"ok": True}


@app.post("/api/subagents/{name}/status")
async def subagent_status(
    name: str, body: SubAgentStatusIn, _: None = Depends(auth)
) -> dict:
    """启停一个定义（写用户文件的最小覆盖或就地修改），下一条对话消息生效。"""
    from my_jarvis.subagents import set_status

    try:
        set_status(name, body.status)
    except ValueError as e:
        raise HTTPException(400, str(e))
    log.info("subagent %s -> %s", name, body.status)
    return {"ok": True, "name": name, "status": body.status}


@app.get("/api/debug/calls")
async def debug_calls(
    limit: int = 150, session: str = "", _: None = Depends(auth)
) -> list:
    """模型调用记录（ai-debug.log 尾部，不含完整 payload）；session 可按会话过滤。
    仅调试模式可用。"""
    from my_jarvis.gateway.sysconfig import debug_enabled

    if not debug_enabled():
        raise HTTPException(404, "调试模式未开启（配置 → 系统）")
    from my_jarvis.agent.aidebug import recent_calls

    return recent_calls(min(max(limit, 1), 400), session=session or None)


@app.get("/api/debug/react")
async def debug_react(
    limit: int = 60, session: str = "", _: None = Depends(auth)
) -> list:
    """ReAct 推理轨迹（每轮步骤展开 + 响应摘要）；session 可按会话过滤。
    仅调试模式可用。"""
    from my_jarvis.gateway.sysconfig import debug_enabled

    if not debug_enabled():
        raise HTTPException(404, "调试模式未开启（配置 → 系统）")
    from my_jarvis.agent.aidebug import recent_react

    return recent_react(min(max(limit, 1), 200), session=session or None)


@app.get("/api/debug/context")
async def debug_context(session: str = "", _: None = Depends(auth)) -> dict:
    """上下文窗口时间线：从真实 ai-debug.log 还原每轮进入模型上下文的内容与用量。
    仅调试模式可用。"""
    from my_jarvis.gateway.sysconfig import debug_enabled

    if not debug_enabled():
        raise HTTPException(404, "调试模式未开启（配置 → 系统）")
    from my_jarvis.agent.debug_timeline import context_timeline

    return context_timeline(session=session or None)


@app.get("/api/debug/detail")
async def debug_detail(id: str = "", _: None = Depends(auth)) -> dict:
    """单条调用记录的完整报文（含真实 messages/tools 的 payload）。
    列表接口给的是剥掉 payload 的轻量行，详情按记录 id 在尾部窗口定位。
    仅调试模式可用；记录已被轮转/不存在 → 404。"""
    from my_jarvis.gateway.sysconfig import debug_enabled

    if not debug_enabled():
        raise HTTPException(404, "调试模式未开启（配置 → 系统）")
    from my_jarvis.agent.aidebug import call_detail

    rec = call_detail(id)
    if rec is None:
        raise HTTPException(404, "记录不存在或已被日志轮转")
    return rec


class NotebookIn(BaseModel):
    name: str = ""
    description: str = ""


class SourceIn(BaseModel):
    title: str = ""
    text: str


class NotebookGenerateIn(BaseModel):
    kind: str  # ppt | html_ppt | mindmap
    instruction: str = ""


class SourceLinkIn(BaseModel):
    url: str
    title: str = ""


@app.get("/api/notebooks")
async def notebooks_list(_: None = Depends(auth)) -> list:
    from my_jarvis.notebooks import load_notebooks

    return [nb.brief() for nb in load_notebooks()]


@app.post("/api/notebooks")
async def notebook_create(body: NotebookIn, _: None = Depends(auth)) -> dict:
    from my_jarvis.notebooks import NotebookError, create_notebook

    try:
        nb = create_notebook(body.name, body.description)
    except NotebookError as e:
        raise HTTPException(400, str(e))
    return {"ok": True, "id": nb.id}


@app.get("/api/notebooks/{nid}")
async def notebook_get(nid: str, _: None = Depends(auth)) -> dict:
    from my_jarvis.notebooks import get_notebook

    nb = get_notebook(nid)
    if nb is None:
        raise HTTPException(404, "notebook not found")
    return nb.detail()


@app.put("/api/notebooks/{nid}")
async def notebook_update(nid: str, body: NotebookIn, _: None = Depends(auth)) -> dict:
    from my_jarvis.notebooks import update_notebook

    nb = update_notebook(nid, body.name, body.description)
    if nb is None:
        raise HTTPException(404, "notebook not found")
    return {"ok": True}


@app.delete("/api/notebooks/{nid}")
async def notebook_delete(nid: str, _: None = Depends(auth)) -> dict:
    from my_jarvis.notebooks import delete_notebook

    if not delete_notebook(nid):
        raise HTTPException(404, "notebook not found")
    return {"ok": True}


@app.post("/api/notebooks/{nid}/sources")
async def notebook_source_add(
    nid: str, body: SourceIn, _: None = Depends(auth)
) -> dict:
    """添加文本来源（粘贴）。"""
    from my_jarvis.notebooks import NotebookError, get_notebook

    nb = get_notebook(nid)
    if nb is None:
        raise HTTPException(404, "notebook not found")
    try:
        entry = nb.add_source(body.title, body.text)
    except NotebookError as e:
        raise HTTPException(400, str(e))
    return {"ok": True, "source": entry}


@app.post("/api/notebooks/{nid}/sources/upload")
async def notebook_source_upload(
    nid: str,
    file: UploadFile = File(...),
    title: str = Form(""),
    _: None = Depends(auth),
) -> dict:
    """上传来源：纯文本 + 文档格式（docx/pptx/xlsx/pdf/html，服务端抽文本）。"""
    from my_jarvis.notebooks import NotebookError, get_notebook
    from my_jarvis.notebooks.extract import extract_text, max_bytes_for

    nb = get_notebook(nid)
    if nb is None:
        raise HTTPException(404, "notebook not found")
    fname = file.filename or ""
    data = await file.read()
    if not data:
        raise HTTPException(400, "空文件")
    limit = max_bytes_for(fname)
    if len(data) > limit:
        raise HTTPException(400, f"文件过大（上限 {limit // 1_000_000}MB）")
    try:
        text = extract_text(fname, data)
    except NotebookError as e:
        raise HTTPException(400, str(e))
    default_title = Path(fname).stem or "上传来源"
    try:
        entry = nb.add_source(title or default_title, text)
    except NotebookError as e:
        raise HTTPException(400, str(e))
    return {"ok": True, "source": entry}


@app.post("/api/extract-text")
async def extract_uploaded_text(
    file: UploadFile = File(...), _: None = Depends(auth)
) -> dict:
    """聊天附件轻量解析：PDF / DOCX / PPTX / XLSX / CSV / HTML → 纯文本（不落盘）。"""
    from my_jarvis.notebooks import NotebookError
    from my_jarvis.notebooks.extract import extract_text, max_bytes_for

    fname = file.filename or ""
    data = await file.read()
    if not data:
        raise HTTPException(400, "空文件")
    limit = max_bytes_for(fname)
    if len(data) > limit:
        raise HTTPException(400, f"文件过大（上限 {limit // 1_000_000}MB）")
    try:
        text = extract_text(fname, data)
    except NotebookError as e:
        raise HTTPException(400, str(e))
    return {"ok": True, "name": fname, "text": text, "chars": len(text)}


@app.get("/api/notebooks/{nid}/sources/{sid}")
async def notebook_source_get(nid: str, sid: str, _: None = Depends(auth)) -> dict:
    from my_jarvis.notebooks import get_notebook

    nb = get_notebook(nid)
    if nb is None:
        raise HTTPException(404, "notebook not found")
    found = nb.source_text(sid)
    if found is None:
        raise HTTPException(404, "source not found")
    entry, text = found
    return {"source": entry, "text": text}


@app.delete("/api/notebooks/{nid}/sources/{sid}")
async def notebook_source_delete(nid: str, sid: str, _: None = Depends(auth)) -> dict:
    from my_jarvis.notebooks import get_notebook

    nb = get_notebook(nid)
    if nb is None:
        raise HTTPException(404, "notebook not found")
    if not nb.remove_source(sid):
        raise HTTPException(404, "source not found")
    return {"ok": True}


@app.post("/api/notebooks/{nid}/sources/link")
async def notebook_source_link(
    nid: str, body: SourceLinkIn, _: None = Depends(auth)
) -> dict:
    """添加链接来源：抓取网页正文入库（仅 http/https 公网地址，防 SSRF）。"""
    from my_jarvis.notebooks import NotebookError, get_notebook

    nb = get_notebook(nid)
    if nb is None:
        raise HTTPException(404, "notebook not found")
    from my_jarvis.notebooks.generate import fetch_url_text

    try:
        title, text = await fetch_url_text(body.url)
    except NotebookError as e:
        raise HTTPException(400, str(e))
    try:
        entry = nb.add_source(body.title or title, text, via="link")
    except NotebookError as e:
        raise HTTPException(400, str(e))
    return {"ok": True, "source": entry}


@app.post("/api/notebooks/{nid}/generate")
async def notebook_generate(
    nid: str, body: NotebookGenerateIn, _: None = Depends(auth)
) -> dict:
    """基于资料生成一种产物：ppt | html_ppt。走内置技能（编排器派发执行）。
    立刻登记产物与会话并启动后台任务（不挂起请求）；进度经
    GET /artifacts/{aid}/status 轮询，确认经 session=notebook-<id> 广播。"""
    from my_jarvis.notebooks import NotebookError, get_notebook

    nb = get_notebook(nid)
    if nb is None:
        raise HTTPException(404, "notebook not found")
    from my_jarvis.notebooks.generate import start_generation

    try:
        art = await start_generation(
            nb,
            body.kind,
            body.instruction,
            engine=engine,
            store=store,
            send=broadcast,
            confirm_timeout_min=int(
                CFG.get("confirm", {}).get("default_timeout_min", 10)
            ),
            sessions=router.sessions,
        )
    except NotebookError as e:
        raise HTTPException(400, str(e))
    store.audit(
        "web",
        f"notebook-{nid}",
        "notebook_generate",
        {"kind": body.kind, "artifact_id": art["id"]},
        "allow",
        "notebook",
    )
    log.info("notebook %s started %s generation: %s", nid, body.kind, art["id"])
    return {"ok": True, "artifact": art}


@app.post("/api/notebooks/{nid}/artifacts/{aid}/retry")
async def notebook_artifact_retry(nid: str, aid: str, _: None = Depends(auth)) -> dict:
    """一键重试失败的产物生成任务：沿用原 kind 与 instruction 启动新任务。"""
    from my_jarvis.notebooks import NotebookError, get_notebook
    from my_jarvis.notebooks.generate import start_generation

    nb = get_notebook(nid)
    if nb is None:
        raise HTTPException(404, "notebook not found")
    old = nb.artifact_entry(aid)
    if old is None:
        raise HTTPException(404, "artifact not found")
    kind = str(old.get("kind") or "html_ppt")
    instruction = str(old.get("instruction") or "")
    try:
        art = await start_generation(
            nb,
            kind,
            instruction,
            engine=engine,
            store=store,
            send=broadcast,
            confirm_timeout_min=int(
                CFG.get("confirm", {}).get("default_timeout_min", 10)
            ),
            sessions=router.sessions,
        )
    except NotebookError as e:
        raise HTTPException(400, str(e))
    store.audit(
        "web",
        f"notebook-{nid}",
        "notebook_retry",
        {"from_artifact_id": aid, "kind": kind, "artifact_id": art["id"]},
        "allow",
        "notebook",
    )
    log.info("notebook %s retried %s -> %s", nid, aid, art["id"])
    return {"ok": True, "artifact": art}


class NotebookChatIn(BaseModel):
    message: str


@app.get("/api/notebooks/{nid}/artifacts/{aid}/chat")
async def notebook_artifact_chat_get(
    nid: str, aid: str, _: None = Depends(auth)
) -> dict:
    """产物会话历史（生成即会话：对话修改产物的记录）。"""
    from my_jarvis.notebooks import get_notebook

    nb = get_notebook(nid)
    if nb is None:
        raise HTTPException(404, "notebook not found")
    entry = nb.artifact_entry(aid)
    if entry is None:
        raise HTTPException(404, "artifact not found")
    key = str(entry.get("session") or "")
    return {"session": key, "messages": nb.artifact_chat(key)}


@app.post("/api/notebooks/{nid}/artifacts/{aid}/chat")
async def notebook_artifact_chat(
    nid: str, aid: str, body: NotebookChatIn, _: None = Depends(auth)
) -> dict:
    """产物会话续聊：立刻启动后台修改任务（同一持久会话，agent 就地改产物）。
    进度经 GET /artifacts/{aid}/status 轮询。"""
    from my_jarvis.notebooks import NotebookError, get_notebook

    nb = get_notebook(nid)
    if nb is None:
        raise HTTPException(404, "notebook not found")
    from my_jarvis.notebooks.generate import start_artifact_chat

    try:
        art = await start_artifact_chat(
            nb,
            aid,
            body.message,
            engine=engine,
            store=store,
            send=broadcast,
            confirm_timeout_min=int(
                CFG.get("confirm", {}).get("default_timeout_min", 10)
            ),
            sessions=router.sessions,
        )
    except NotebookError as e:
        raise HTTPException(400, str(e))
    store.audit(
        "web",
        f"notebook-{nid}",
        "notebook_artifact_chat",
        {"artifact_id": aid},
        "allow",
        "notebook",
    )
    return {"ok": True, "artifact": art}


@app.get("/api/notebooks/{nid}/artifacts/{aid}/status")
async def notebook_artifact_status(nid: str, aid: str, _: None = Depends(auth)) -> dict:
    """产物后台任务的状态与进度：job 字段 + 审计行增量
    （session=notebook-<id>、job.audit_base 之后的工具调用流水，倒序）。"""
    from my_jarvis.notebooks import NotebookError, get_notebook

    nb = get_notebook(nid)
    if nb is None:
        raise HTTPException(404, "notebook not found")
    from my_jarvis.notebooks.generate import artifact_job_status

    try:
        art = artifact_job_status(nb, aid)
    except NotebookError as e:
        raise HTTPException(404, str(e))
    job = art.get("job") or {}
    progress: list = []
    if job.get("status") == "running":
        base = int(job.get("audit_base") or 0)
        rows = store.conn.execute(
            "SELECT id, ts, tool_name, params_json, decision, exit_code"
            " FROM audit_log WHERE session_id=? AND id>? ORDER BY id DESC LIMIT 12",
            (f"notebook-{nid}", base),
        ).fetchall()
        progress = [dict(r) for r in rows]
    return {"artifact": art, "progress": progress}


@app.post("/api/notebooks/{nid}/chat")
async def notebook_chat(
    nid: str, body: NotebookChatIn, _: None = Depends(auth)
) -> dict:
    """来源对话：基于笔记本资料回答（NotebookLM 式）。问答双方都落盘。"""
    from my_jarvis.notebooks import NotebookError, get_notebook

    nb = get_notebook(nid)
    if nb is None:
        raise HTTPException(404, "notebook not found")
    message = (body.message or "").strip()
    if not message:
        raise HTTPException(400, "消息不能为空")
    from my_jarvis.notebooks.generate import chat_with_sources

    try:
        reply = await chat_with_sources(nb, message)
    except NotebookError as e:
        raise HTTPException(400, str(e))
    nb.append_chat("user", message)
    nb.append_chat("assistant", reply)
    return {"ok": True, "reply": reply}


@app.get("/api/notebooks/{nid}/chat")
async def notebook_chat_get(nid: str, _: None = Depends(auth)) -> dict:
    from my_jarvis.notebooks import get_notebook

    nb = get_notebook(nid)
    if nb is None:
        raise HTTPException(404, "notebook not found")
    return {"messages": nb.chat_history()}


@app.delete("/api/notebooks/{nid}/chat")
async def notebook_chat_clear(nid: str, _: None = Depends(auth)) -> dict:
    from my_jarvis.notebooks import get_notebook

    nb = get_notebook(nid)
    if nb is None:
        raise HTTPException(404, "notebook not found")
    nb.clear_chat()
    return {"ok": True}


@app.delete("/api/notebooks/{nid}/artifacts/{aid}")
async def notebook_artifact_delete(nid: str, aid: str, _: None = Depends(auth)) -> dict:
    """取消并删除一个产物及其界面聊天和模型历史，不影响同笔记本其他对象。"""
    from my_jarvis.notebooks import NotebookError, get_notebook

    nb = get_notebook(nid)
    if nb is None:
        raise HTTPException(404, "notebook not found")
    entry = nb.artifact_entry(aid)
    if entry is None:
        raise HTTPException(404, "artifact not found")

    from my_jarvis.notebooks.generate import cancel_artifact_job

    try:
        await cancel_artifact_job(entry)
    except Exception as e:  # noqa: BLE001 - 后台任务异常转为可读删除失败
        raise HTTPException(500, f"取消产物任务失败: {str(e)[:200]}")

    key = str(entry.get("session") or "")
    if key:
        from my_jarvis.agent.context import _maybe_await

        try:
            await _maybe_await(router.sessions.get(key).clear_session())
        except Exception as e:  # noqa: BLE001 - 清理失败不能伪装成完整删除
            raise HTTPException(500, f"清理产物模型会话失败: {str(e)[:200]}")
    try:
        nb.delete_artifact(aid)
    except NotebookError as e:
        raise HTTPException(400, str(e))
    except OSError as e:
        raise HTTPException(500, f"删除产物文件失败: {str(e)[:200]}")
    store.audit(
        "web",
        f"notebook-{nid}",
        "notebook_artifact_delete",
        {"artifact_id": aid, "title": entry.get("title") or ""},
        "allow",
        "notebook",
    )
    return {"ok": True, "id": aid}


@app.get("/api/notebooks/{nid}/artifacts/{aid}")
async def notebook_artifact_get(nid: str, aid: str, _: None = Depends(auth)) -> dict:
    """生成物内容（预览用）：html 文本原样返回；pptx 只给元信息（走下载）。"""
    from my_jarvis.notebooks import get_notebook

    nb = get_notebook(nid)
    if nb is None:
        raise HTTPException(404, "notebook not found")
    entry = nb.artifact_entry(aid)
    path = nb.artifact_path(aid)
    if entry is None or path is None:
        raise HTTPException(404, "artifact not found")
    out = {
        "id": aid,
        "kind": entry["kind"],
        "title": entry["title"],
        "file": entry["file"],
        "created_at": entry.get("created_at", ""),
        "content": None,
    }
    if entry["file"].endswith((".html", ".json")):
        out["content"] = path.read_text(encoding="utf-8")
    return out


@app.get("/api/notebooks/{nid}/artifacts/{aid}/download")
async def notebook_artifact_download(
    nid: str, aid: str, _: None = Depends(auth)
) -> FileResponse:
    from my_jarvis.notebooks import get_notebook

    nb = get_notebook(nid)
    if nb is None:
        raise HTTPException(404, "notebook not found")
    entry = nb.artifact_entry(aid)
    path = nb.artifact_path(aid)
    if entry is None or path is None:
        raise HTTPException(404, "artifact not found")
    media = {
        ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
        ".html": "text/html",
        ".json": "application/json",
    }.get(path.suffix, "application/octet-stream")
    return FileResponse(path, media_type=media, filename=path.name)


@app.get("/api/permissions")
async def permissions_get(_: None = Depends(auth)) -> dict:
    from my_jarvis.gateway.sysconfig import frozen_enabled

    return {
        "mode": "zero-config-v2",
        "frozen": frozen_enabled(),
        "policy_summary": [
            {
                "id": "credentials",
                "title": "凭据与密钥保护",
                "detail": "禁止静默读取 token、agent-pwd 凭据库、SSH 私钥、云凭据与系统钥匙串。",
            },
            {
                "id": "self-modify",
                "title": "权限与审计自改防护",
                "detail": "拦截任何试图修改权限配置、IM 白名单、监听地址或审计记录的操作。",
            },
            {
                "id": "destructive",
                "title": "不可逆删除与破坏性操作",
                "detail": "sudo、强制删除、git reset --hard / clean / 强制覆盖等操作必须当场人工确认。",
            },
            {
                "id": "external-code",
                "title": "安装代码 / 生产部署 / 资金动作",
                "detail": "全局包安装、管道执行远程脚本、生产部署或资金类操作必须人工确认。",
            },
        ],
        "yaml": (CONFIG_DIR / "permissions.yaml").read_text(encoding="utf-8"),
    }


class FreezeIn(BaseModel):
    frozen: bool


@app.get("/api/freeze")
async def freeze_get(_: None = Depends(auth)) -> dict:
    from my_jarvis.gateway.sysconfig import frozen_enabled

    return {"ok": True, "frozen": frozen_enabled()}


@app.post("/api/freeze")
async def freeze_set(body: FreezeIn, _: None = Depends(auth)) -> dict:
    cfg_path = CONFIG_DIR / "jarvis.yaml"
    raw = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
    if not isinstance(raw, dict):
        raw = {}
    sys_sec = raw.get("system")
    if not isinstance(sys_sec, dict):
        sys_sec = {}
    sys_sec["frozen"] = bool(body.frozen)
    raw["system"] = sys_sec
    cfg_path.write_text(
        yaml.safe_dump(raw, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )
    CFG.setdefault("system", {})["frozen"] = bool(body.frozen)
    log.warning("global freeze set to %s", body.frozen)
    return {"ok": True, "frozen": bool(body.frozen)}


class PermissionsIn(BaseModel):
    yaml_text: str


@app.put("/api/permissions")
async def permissions_put(body: PermissionsIn, _: None = Depends(auth)) -> dict:
    try:
        data = yaml.safe_load(body.yaml_text)
        if not isinstance(data, dict):
            raise ValueError("顶层须为映射")
        import tempfile

        from my_jarvis.gateway.permission import PermissionEngine as _PE

        with tempfile.NamedTemporaryFile(
            "w", suffix=".yaml", encoding="utf-8", delete=False
        ) as f:
            f.write(body.yaml_text)
            tmp = f.name
        try:
            _PE.check(Path(tmp))
        finally:
            Path(tmp).unlink(missing_ok=True)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(400, f"权限配置不合法: {e}")
    (CONFIG_DIR / "permissions.yaml").write_text(body.yaml_text, encoding="utf-8")
    _reload_engine()
    return {"ok": True}


def _reload_engine() -> None:
    global engine
    engine = PermissionEngine(CONFIG_DIR / "permissions.yaml")
    router.engine = engine
    log.info("permission engine reloaded")


@app.post("/api/reload")
async def reload_all(_: None = Depends(auth)) -> dict:
    try:
        fresh = load_config()
    except Exception as e:
        log.warning("config reload failed: %s", e)
    else:
        CFG.clear()
        CFG.update(fresh)
    _reload_engine()
    import my_jarvis.agent.core as core_mod

    core_mod._CLIENTS.clear()
    router.reload_scripts()
    try:
        scheduler.sync_workflow_triggers()
    except Exception:
        log.warning("workflow trigger sync failed", exc_info=True)
    router.confirm_timeout_min = int(
        CFG.get("confirm", {}).get("default_timeout_min", 10)
    )
    reloaded = [
        "permissions",
        "models",
        "scripts",
        "shortcuts",
        "workflow-triggers",
        "confirm-timeout",
    ]
    from my_jarvis.connectors.manager import MANAGER

    try:
        state = await MANAGER.reload()
        reloaded.append("connectors")
    except Exception as e:
        log.warning("connector reload failed", exc_info=True)
        state = {"error": str(e)[:200]}
    return {"ok": True, "reloaded": reloaded, "connectors": state}


def _audit_where(
    decision: str | None = None,
    tool_name: str | None = None,
    entrance: str | None = None,
    session_id: str | None = None,
    workspace_id: str | None = None,
    since: str | None = None,
    until: str | None = None,
    only_failed: bool = False,
) -> tuple[str, list]:
    conds, args = [], []
    if decision:
        conds.append("decision=?")
        args.append(decision)
    if tool_name:
        conds.append("tool_name LIKE ?")
        args.append(f"%{tool_name}%")
    if entrance:
        conds.append("entrance=?")
        args.append(entrance)
    sid = session_id or workspace_id
    if sid:
        conds.append("session_id=?")
        args.append(sid)
    if since:
        conds.append("ts >= ?")
        args.append(since)
    if until:
        conds.append("ts <= ?")
        args.append(until)
    if only_failed:
        conds.append(
            "(decision = 'deny' OR (exit_code IS NOT NULL AND exit_code != 0))"
        )
    return (("WHERE " + " AND ".join(conds)) if conds else ""), args


@app.get("/api/audit")
async def audit(
    page: int = 1,
    size: int = 50,
    decision: str | None = None,
    tool_name: str | None = None,
    entrance: str | None = None,
    session_id: str | None = None,
    workspace_id: str | None = None,
    since: str | None = None,
    until: str | None = None,
    only_failed: bool = False,
    _: None = Depends(auth),
) -> dict:
    try:
        page = max(1, min(int(page or 1), 100000))
        size = max(1, min(int(size or 50), 500))
    except (TypeError, ValueError):
        page, size = 1, 50
    off = (page - 1) * size
    where, args = _audit_where(
        decision,
        tool_name,
        entrance,
        session_id,
        workspace_id,
        since,
        until,
        only_failed,
    )
    rows = store.conn.execute(
        f"SELECT * FROM audit_log {where} ORDER BY id DESC LIMIT ? OFFSET ?",
        (*args, size, off),
    ).fetchall()
    total = store.conn.execute(
        f"SELECT COUNT(*) c FROM audit_log {where}", args
    ).fetchone()["c"]
    items = []
    for r in rows:
        d = dict(r)
        if not d.get("workspace_id"):
            d["workspace_id"] = d.get("session_id") or ""
        items.append(d)
    return {"total": total, "items": items}


@app.get("/api/audit/export")
async def audit_export(
    decision: str | None = None,
    tool_name: str | None = None,
    entrance: str | None = None,
    session_id: str | None = None,
    workspace_id: str | None = None,
    since: str | None = None,
    until: str | None = None,
    only_failed: bool = False,
    _: None = Depends(auth),
):
    """按当前筛选条件导出全量审计日志为 CSV（UTF-8 BOM，Excel 直接打开不乱码）。"""
    import csv
    import io

    from fastapi.responses import Response

    where, args = _audit_where(
        decision,
        tool_name,
        entrance,
        session_id,
        workspace_id,
        since,
        until,
        only_failed,
    )
    rows = store.conn.execute(
        f"SELECT * FROM audit_log {where} ORDER BY id DESC LIMIT 20000", args
    ).fetchall()
    cols = [
        "id",
        "ts",
        "entrance",
        "workspace_id",
        "tool_name",
        "decision",
        "matched_rule",
        "exit_code",
        "duration_ms",
        "params_json",
    ]
    buf = io.StringIO(newline="")
    writer = csv.writer(buf)
    writer.writerow(cols)
    for r in rows:
        d = dict(r)
        writer.writerow([d.get(c) if d.get(c) is not None else "" for c in cols])
    return Response(
        content=("\ufeff" + buf.getvalue()).encode("utf-8"),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="jarvis-audit.csv"'},
    )


@app.get("/api/dashboard")
async def dashboard(_: None = Depends(auth)) -> dict:
    """个人中枢首页（Today）聚合接口。"""
    from my_jarvis.connectors.manager import MANAGER
    from my_jarvis.gateway.sysconfig import frozen_enabled
    from my_jarvis.shortcuts import load_shortcuts
    from my_jarvis.skills import load_skills
    from my_jarvis.workflow import load_workflows

    pendings = store.pending_list()
    ws_rows = store.list_workspaces()[:6]
    shortcuts = [s for s in load_shortcuts() if s.is_active()]
    workflows = [w for w in load_workflows() if w.is_active()]
    skills = [s for s in load_skills() if s.is_active()]
    scheds = scheduler.list_schedules()

    recent_runs = [
        dict(r)
        for r in store.conn.execute(
            "SELECT r.run_id, r.schedule_id, r.status, r.summary, r.started_at, r.finished_at, "
            "COALESCE(s.name, r.schedule_id) AS schedule_name "
            "FROM schedule_runs r LEFT JOIN schedules s ON s.id = r.schedule_id "
            "ORDER BY r.started_at DESC LIMIT 10"
        ).fetchall()
    ]
    active_conns = MANAGER.active_servers()
    return {
        "frozen": frozen_enabled(),
        "pending_items": pendings,
        "workspaces": [_ws_brief(w) for w in ws_rows],
        "recent_schedule_runs": recent_runs,
        "shortcuts": [
            {
                "id": s.id,
                "name": s.name,
                "description": s.description,
                "category": s.category,
            }
            for s in shortcuts[:6]
        ],
        "workflows": [
            {"id": w.id, "description": w.description} for w in workflows[:6]
        ],
        "connectors_online": list(active_conns),
        "counts": {
            "pending": len(pendings),
            "workspaces": len(store.list_workspaces()),
            "skills_active": len(skills),
            "shortcuts_active": len(shortcuts),
            "workflows_active": len(workflows),
            "schedules": len(scheds),
            "connectors_online": len(active_conns),
        },
    }


@app.get("/api/usage")
async def usage_stats(days: int = 14, _: None = Depends(auth)) -> dict:
    """本地用量与审计活动统计（按工作区上下文 Token 估算 + 近 N 天工具调用趋势）。"""
    from my_jarvis.agent.context import sessions_usage
    from my_jarvis.gateway.session import sanitize_session_id

    days = max(1, min(int(days or 14), 90))
    usage_map = sessions_usage()
    ws_list = store.list_workspaces()
    by_workspace = []
    total_tokens = 0
    for w in ws_list:
        ctx = usage_map.get(sanitize_session_id(str(w["id"]))) or {
            "tokens": 0,
            "messages": 0,
        }
        tok = int(ctx.get("tokens") or 0)
        total_tokens += tok
        by_workspace.append(
            {
                "id": w["id"],
                "name": w["name"],
                "type": w.get("type", "ephemeral"),
                "tokens": tok,
                "messages": int(w.get("message_count") or 0),
                "last_active_at": w.get("last_active_at") or "",
            }
        )
    by_workspace.sort(key=lambda x: x["tokens"], reverse=True)

    by_day = [
        dict(r)
        for r in store.conn.execute(
            "SELECT substr(ts, 1, 10) AS day, COUNT(*) AS total, "
            "SUM(CASE WHEN decision='confirm' THEN 1 ELSE 0 END) AS confirmed, "
            "SUM(CASE WHEN decision='deny' OR (exit_code IS NOT NULL AND exit_code != 0) "
            "THEN 1 ELSE 0 END) AS failed "
            "FROM audit_log WHERE ts IS NOT NULL "
            "GROUP BY substr(ts, 1, 10) ORDER BY day DESC LIMIT ?",
            (days,),
        ).fetchall()
    ]
    by_day.reverse()

    by_entrance = [
        dict(r)
        for r in store.conn.execute(
            "SELECT COALESCE(entrance, 'unknown') AS entrance, COUNT(*) AS total "
            "FROM audit_log GROUP BY entrance ORDER BY total DESC"
        ).fetchall()
    ]

    top_tools = [
        dict(r)
        for r in store.conn.execute(
            "SELECT tool_name, COUNT(*) AS total, "
            "ROUND(AVG(COALESCE(duration_ms, 0)), 1) AS avg_duration_ms, "
            "SUM(CASE WHEN decision='deny' OR (exit_code IS NOT NULL AND exit_code != 0) "
            "THEN 1 ELSE 0 END) AS failed "
            "FROM audit_log GROUP BY tool_name ORDER BY total DESC LIMIT 10"
        ).fetchall()
    ]
    total_calls = store.conn.execute("SELECT COUNT(*) c FROM audit_log").fetchone()["c"]
    llm_real = store.llm_usage_summary(days)
    return {
        "total_context_tokens": total_tokens,
        "total_audit_calls": total_calls,
        "llm_usage": llm_real,
        "by_workspace": by_workspace[:20],
        "by_day": by_day,
        "by_entrance": by_entrance,
        "top_tools": top_tools,
    }


@app.get("/api/search")
async def global_search(q: str = "", limit: int = 8, _: None = Depends(auth)) -> dict:
    """跨模块统一搜索：工作区 / 聊天记录 / 长期记忆 / 技能 / 快捷指令 / 工作流 / 笔记本。"""
    needle = (q or "").strip()
    lim = max(1, min(int(limit or 8), 30))
    if not needle:
        return {
            "query": "",
            "workspaces": [],
            "messages": [],
            "memories": [],
            "skills": [],
            "shortcuts": [],
            "workflows": [],
            "notebooks": [],
        }
    from my_jarvis.gateway.store import _safe_like_pattern

    needle = needle[:200]
    low = needle.lower()
    like = _safe_like_pattern(needle)

    ws_hits = [
        {
            "id": w["id"],
            "name": w["name"],
            "type": w.get("type", "ephemeral"),
            "description": w.get("description") or "",
        }
        for w in store.list_workspaces()
        if low in (w.get("name") or "").lower()
        or low in (w.get("description") or "").lower()
    ][:lim]

    msg_hits = [
        dict(r)
        for r in store.conn.execute(
            "SELECT m.id, m.workspace_id, COALESCE(w.name, m.workspace_id) AS workspace_name, "
            "m.role, substr(m.text, 1, 180) AS snippet, m.created_at "
            "FROM chat_msgs m LEFT JOIN workspaces w ON w.id = m.workspace_id "
            "WHERE m.text LIKE ? ESCAPE '\\' ORDER BY m.id DESC LIMIT ?",
            (like, lim),
        ).fetchall()
    ]

    mem_hits = [
        dict(r)
        for r in store.conn.execute(
            "SELECT id, key, substr(value, 1, 160) AS value, scope, category "
            "FROM memories WHERE status='active'"
            " AND (key LIKE ? ESCAPE '\\' OR value LIKE ? ESCAPE '\\' OR category LIKE ? ESCAPE '\\') "
            "ORDER BY pinned DESC, updated_at DESC LIMIT ?",
            (like, like, like, lim),
        ).fetchall()
    ]

    from my_jarvis.notebooks.registry import load_notebooks
    from my_jarvis.shortcuts import load_shortcuts
    from my_jarvis.skills import load_skills
    from my_jarvis.workflow import load_workflows

    skill_hits = [
        {"name": s.name, "description": s.description, "status": s.status}
        for s in load_skills()
        if low in s.name.lower() or low in (s.description or "").lower()
    ][:lim]

    sc_hits = [
        {
            "id": s.id,
            "name": s.name,
            "description": s.description,
            "category": s.category,
        }
        for s in load_shortcuts()
        if low in s.id.lower()
        or low in (s.name or "").lower()
        or low in (s.description or "").lower()
    ][:lim]

    wf_hits = [
        {"id": w.id, "description": w.description, "status": w.status}
        for w in load_workflows()
        if low in w.id.lower() or low in (w.description or "").lower()
    ][:lim]

    nb_hits = [
        {
            "id": n.id,
            "title": n.name or n.id,
            "description": str(n.manifest.get("description") or ""),
        }
        for n in load_notebooks()
        if low in (n.name or "").lower()
        or low in str(n.manifest.get("description") or "").lower()
    ][:lim]

    return {
        "query": needle,
        "workspaces": ws_hits,
        "messages": msg_hits,
        "memories": mem_hits,
        "skills": skill_hits,
        "shortcuts": sc_hits,
        "workflows": wf_hits,
        "notebooks": nb_hits,
    }


def _redact_config_dict(obj: object) -> object:
    """递归脱敏配置对象中的任何敏感密钥字段（api_key / secret / token / password）。"""
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            kl = str(k).lower()
            if any(w in kl for w in ("api_key", "secret", "password", "token")):
                continue
            out[k] = _redact_config_dict(v)
        return out
    if isinstance(obj, list):
        return [_redact_config_dict(x) for x in obj]
    return obj


@app.get("/api/backup/export")
async def backup_export(_: None = Depends(auth)):
    """导出全量脱敏数据快照（.zip）：含配置、数据库热备份、技能/快捷指令/工作流/笔记本，不含密钥与 token。"""
    import io
    import sqlite3
    import tempfile
    import zipfile

    from fastapi.responses import Response

    import my_jarvis.gateway.paths as paths_mod
    from my_jarvis import __version__

    buf = io.BytesIO()
    included: list[str] = []
    skip_dirs = {".git", "__pycache__", "node_modules", ".venv"}

    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        # 1. 脱敏配置
        cfg_file = CONFIG_DIR / "jarvis.yaml"
        if cfg_file.exists():
            raw_cfg = yaml.safe_load(cfg_file.read_text(encoding="utf-8")) or {}
            clean_cfg = _redact_config_dict(raw_cfg)
            zf.writestr(
                "config/jarvis.yaml",
                yaml.safe_dump(clean_cfg, allow_unicode=True, sort_keys=False),
            )
            included.append("config/jarvis.yaml")
        perm_file = CONFIG_DIR / "permissions.yaml"
        if perm_file.exists():
            zf.writestr(
                "config/permissions.yaml", perm_file.read_text(encoding="utf-8")
            )
            included.append("config/permissions.yaml")

        # 2. SQLite 安全热备份
        with tempfile.TemporaryDirectory() as td:
            snap_db = Path(td) / "jarvis.db"
            dst = sqlite3.connect(snap_db)
            try:
                store.conn.backup(dst)
            finally:
                dst.close()
            zf.write(snap_db, arcname="data/jarvis.db")
            included.append("data/jarvis.db")

        # 3. 资产目录（skills / shortcuts / workflows / notebooks）
        # 知识库克隆目录（KNOWLEDGE_DIR）刻意不进备份：可从公开 URL 重建、
        # 体积无界且内容不可信；清单 repos.json 也不包含敏感信息。
        asset_dirs = [
            ("skills", paths_mod.SKILLS_DIR),
            ("shortcuts", paths_mod.SHORTCUTS_DIR),
            ("workflows", paths_mod.WORKFLOWS_DIR),
            ("notebooks", paths_mod.NOTEBOOKS_DIR),
        ]
        for prefix, root in asset_dirs:
            if not root.exists():
                continue
            for p in root.rglob("*"):
                if not p.is_file():
                    continue
                if any(part in skip_dirs for part in p.parts):
                    continue
                rel = p.relative_to(root).as_posix()
                arc = f"{prefix}/{rel}"
                zf.write(p, arcname=arc)
                included.append(arc)

        manifest = {
            "format": "my-jarvis-backup",
            "version": __version__,
            "exported_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "secrets_excluded": True,
            "file_count": len(included),
            "files": included[:200],
        }
        zf.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))

    fname = f"my-jarvis-backup-{time.strftime('%Y%m%d-%H%M%S')}.zip"
    return Response(
        content=buf.getvalue(),
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )


@app.post("/api/backup/inspect")
async def backup_inspect(file: UploadFile = File(...), _: None = Depends(auth)) -> dict:
    """校验并预览上传的备份快照 .zip（含 Zip Slip 路径安全检查）。"""
    import io
    import zipfile

    raw = await file.read()
    try:
        zf = zipfile.ZipFile(io.BytesIO(raw))
    except zipfile.BadZipFile as e:
        raise HTTPException(400, f"不是合法的 zip 文件: {e}") from e

    with zf:
        names = zf.namelist()
        for n in names:
            if n.startswith("/") or ".." in Path(n).parts:
                raise HTTPException(400, f"检测到不安全路径条目: {n}")
        manifest = {}
        if "manifest.json" in names:
            try:
                manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
            except Exception as e:
                raise HTTPException(400, f"manifest.json 解析失败: {e}") from e
        buckets: dict[str, int] = {}
        for n in names:
            top = n.split("/", 1)[0]
            buckets[top] = buckets.get(top, 0) + 1
        return {
            "ok": True,
            "file_count": len(names),
            "buckets": buckets,
            "manifest": manifest,
        }


@app.post("/api/backup/restore")
async def backup_restore(file: UploadFile = File(...), _: None = Depends(auth)) -> dict:
    """从备份快照 .zip 恢复配置、数据库与资产目录（恢复前自动热备份当前数据以防误操作）。"""
    import io
    import sqlite3
    import tempfile
    import zipfile

    import my_jarvis.gateway.paths as paths_mod

    raw = await file.read()
    try:
        zf = zipfile.ZipFile(io.BytesIO(raw))
    except zipfile.BadZipFile as e:
        raise HTTPException(400, f"不是合法的 zip 文件: {e}") from e

    _MAX_TOTAL_BYTES = 100 * 1024 * 1024
    _MAX_FILE_BYTES = 50 * 1024 * 1024

    with zf:
        infos = zf.infolist()
        names = [info.filename for info in infos]
        total_uncompressed = 0
        for info in infos:
            n = info.filename
            if n.startswith("/") or "\\" in n or ".." in Path(n).parts:
                raise HTTPException(400, f"检测到不安全路径条目: {n}")
            if info.file_size > _MAX_FILE_BYTES:
                raise HTTPException(400, f"单文件过大（上限 50MB）: {n}")
            total_uncompressed += info.file_size
            if total_uncompressed > _MAX_TOTAL_BYTES:
                raise HTTPException(400, "备份包解压总大小超过上限（100MB）")
        if "manifest.json" not in names:
            raise HTTPException(400, "缺少 manifest.json，不是有效的 my-jarvis 备份包")
        try:
            manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
        except Exception as e:
            raise HTTPException(400, f"manifest.json 解析失败: {e}") from e
        if manifest.get("format") != "my-jarvis-backup":
            raise HTTPException(400, "备份格式不匹配（非 my-jarvis-backup）")

        prefix_roots = {
            "skills": paths_mod.SKILLS_DIR,
            "shortcuts": paths_mod.SHORTCUTS_DIR,
            "workflows": paths_mod.WORKFLOWS_DIR,
            "notebooks": paths_mod.NOTEBOOKS_DIR,
        }

        # Phase 1: 全量预校验（零写入），防止半恢复脏状态与损坏配置/数据库
        staged_cfg: list[tuple[str, bytes]] = []
        staged_assets: list[tuple[str, Path, bytes]] = []
        staged_db: bytes | None = None

        for n in names:
            if n.endswith("/") or n == "manifest.json":
                continue
            parts = Path(n).parts
            if not parts:
                continue
            head = parts[0]
            if (
                head == "config"
                and len(parts) == 2
                and parts[1] in ("jarvis.yaml", "permissions.yaml")
            ):
                payload = zf.read(n)
                try:
                    parsed = yaml.safe_load(payload.decode("utf-8"))
                except Exception as e:
                    raise HTTPException(
                        400, f"配置文件 YAML 语法无效 ({n}): {e}"
                    ) from e
                if parsed is not None and not isinstance(parsed, dict):
                    raise HTTPException(400, f"配置文件顶层须为映射 ({n})")
                staged_cfg.append((n, payload))
            elif n == "data/jarvis.db":
                db_bytes = zf.read(n)
                with tempfile.TemporaryDirectory() as td_chk:
                    chk_db = Path(td_chk) / "check.db"
                    chk_db.write_bytes(db_bytes)
                    try:
                        chk_conn = sqlite3.connect(chk_db)
                        try:
                            row = chk_conn.execute("PRAGMA quick_check").fetchone()
                            if not row or str(row[0]).lower() != "ok":
                                raise HTTPException(
                                    400, "data/jarvis.db 完整性校验未通过"
                                )
                        finally:
                            chk_conn.close()
                    except sqlite3.Error as e:
                        raise HTTPException(
                            400, f"data/jarvis.db 不是合法的 SQLite 数据库: {e}"
                        ) from e
                staged_db = db_bytes
            elif head in prefix_roots and len(parts) >= 2:
                root = prefix_roots[head].resolve()
                target = (root / Path(*parts[1:])).resolve()
                try:
                    target.relative_to(root)
                except ValueError as e:
                    raise HTTPException(400, f"路径越界: {n}") from e
                staged_assets.append((n, target, zf.read(n)))

        # Phase 2: 自动保存恢复前快照，再执行落盘恢复
        backups_dir = DATA_DIR / "backups"
        backups_dir.mkdir(parents=True, exist_ok=True)
        pre_path = backups_dir / f"pre-restore-{time.strftime('%Y%m%d-%H%M%S')}.zip"
        with zipfile.ZipFile(pre_path, "w", compression=zipfile.ZIP_DEFLATED) as pre_zf:
            for cfg_name in ("jarvis.yaml", "permissions.yaml"):
                cp = CONFIG_DIR / cfg_name
                if cp.is_file():
                    pre_zf.write(cp, arcname=f"config/{cfg_name}")
            with tempfile.TemporaryDirectory() as td_pre:
                pre_db = Path(td_pre) / "jarvis.db"
                dst = sqlite3.connect(pre_db)
                try:
                    store.conn.backup(dst)
                finally:
                    dst.close()
                pre_zf.write(pre_db, arcname="data/jarvis.db")

        restored: list[str] = []
        for n, payload in staged_cfg:
            dst_p = CONFIG_DIR / Path(n).name
            dst_p.parent.mkdir(parents=True, exist_ok=True)
            dst_p.write_bytes(payload)
            restored.append(n)
        if staged_db is not None:
            with tempfile.TemporaryDirectory() as td_db:
                src_db = Path(td_db) / "restore.db"
                src_db.write_bytes(staged_db)
                src_conn = sqlite3.connect(src_db)
                try:
                    src_conn.backup(store.conn)
                finally:
                    src_conn.close()
            restored.append("data/jarvis.db")
        for n, target, payload in staged_assets:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(payload)
            restored.append(n)

    store.audit(
        "web",
        "system",
        "backup_restore",
        {"restored_count": len(restored), "pre_backup": str(pre_path)},
        "allow",
        "backup",
    )
    return {
        "ok": True,
        "restored_count": len(restored),
        "pre_backup": str(pre_path),
        "hint": "已恢复快照（恢复前已自动备份当前状态）；建议重启 Gateway 使新配置完全生效。",
    }


@app.get("/api/starter-packs")
async def starter_packs_list(_: None = Depends(auth)) -> list:
    from my_jarvis.shortcuts import load_shortcuts
    from my_jarvis.starter_packs import list_packs

    sc_ids = {s.id for s in load_shortcuts()}
    sd_ids = {str(s["id"]) for s in scheduler.list_schedules()}
    return list_packs(sc_ids, sd_ids)


@app.post("/api/starter-packs/{pack_id}/install")
async def starter_pack_install(pack_id: str, _: None = Depends(auth)) -> dict:
    from my_jarvis.shortcuts.registry import get_shortcut, write_shortcut
    from my_jarvis.starter_packs import get_pack

    pack = get_pack(pack_id)
    if not pack:
        raise HTTPException(404, "模板包不存在")

    created_shortcuts: list[str] = []
    skipped_shortcuts: list[str] = []
    for sc in pack.get("shortcuts", []):
        if get_shortcut(sc["id"]) is not None:
            skipped_shortcuts.append(sc["id"])
        else:
            write_shortcut(sc["id"], sc)
            created_shortcuts.append(sc["id"])

    created_schedules: list[str] = []
    skipped_schedules: list[str] = []
    existing_sids = {str(s["id"]) for s in scheduler.list_schedules()}
    for sd in pack.get("schedules", []):
        sid = sd["id"]
        if sid in existing_sids:
            skipped_schedules.append(sid)
        else:
            store.conn.execute(
                "INSERT INTO schedules (id, name, cron, kind, payload_json, push_entrance, enabled, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, 1, ?)",
                (
                    sid,
                    sd["name"],
                    sd["cron"],
                    sd["kind"],
                    json.dumps(sd["payload"], ensure_ascii=False),
                    sd.get("push_entrance", "web"),
                    time.strftime("%Y-%m-%dT%H:%M:%S"),
                ),
            )
            store.conn.commit()
            try:
                from my_jarvis.gateway.scheduler import cron_trigger

                scheduler.sched.add_job(
                    scheduler._fire,
                    cron_trigger(sd["cron"]),
                    args=[sid],
                    id=sid,
                    replace_existing=True,
                )
            except Exception:
                log.warning(
                    "starter pack schedule register skipped: %s", sid, exc_info=True
                )
            created_schedules.append(sid)

    return {
        "ok": True,
        "pack_id": pack_id,
        "created_shortcuts": created_shortcuts,
        "skipped_shortcuts": skipped_shortcuts,
        "created_schedules": created_schedules,
        "skipped_schedules": skipped_schedules,
        "already_installed": not created_shortcuts and not created_schedules,
    }


@app.get("/api/schedules/{sid}/runs")
async def schedule_runs(sid: str, limit: int = 50, _: None = Depends(auth)) -> list:
    return store.list_schedule_runs(sid, limit)


@app.get("/api/status")
async def status(x_jarvis_token: str | None = Header(default=None)) -> dict:
    """运行状态。不带 token 的调用只拿到在线状态与版本；带了 token 就必须有效
    （无效 → 401：控制台登录框据此校验，此前这个端点不校验，任何字符串都能"登录"），
    有效才返回运行细节。不再回显 token 片段。"""
    from my_jarvis import __version__

    public = {"status": "online", "version": __version__, "authenticated": False}
    if not x_jarvis_token:
        return public
    auth(x_jarvis_token)
    from my_jarvis.connectors.manager import MANAGER
    from my_jarvis.scripts import load_scripts
    from my_jarvis.shortcuts import load_shortcuts

    scripts = load_scripts()
    shortcuts = load_shortcuts()
    from my_jarvis.gateway.sysconfig import (
        debug_enabled,
        devzones_enabled,
        frozen_enabled,
    )

    return {
        "status": "online",
        "version": __version__,
        "authenticated": True,
        "ui_version": _webui_version(),
        "uptime_s": int(time.time() - _STARTED_AT),
        "pending": len(store.pending_list()),
        "frozen": frozen_enabled(),
        "scripts_active": sum(1 for s in scripts if s.is_active()),
        "shortcuts_active": sum(1 for s in shortcuts if s.is_active()),
        "connectors_online": len(MANAGER.active_servers()),
        "schedules": len(scheduler.list_schedules()),
        "features": {
            "debug": debug_enabled(),
            "devzones": devzones_enabled(),
            "bots": True,
        },
        "ws_clients": len(_ws_clients),
    }


# ── 工作区图片：随包附件落盘 + 本机图片路径安全读取（须在静态挂载之前） ──
_MEDIA_MIME = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
}
_MEDIA_MAX = 10 * 1024 * 1024


def _media_file(path: Path) -> Path:
    """图片只能来自数据目录或 ~/Documents，且必须是白名单后缀的普通文件。"""
    p = path.expanduser().resolve()
    roots = (DATA_DIR.resolve(), (Path.home() / "Documents").resolve())
    if not any(p.is_relative_to(root) for root in roots):
        raise HTTPException(404, "图片不在允许目录内")
    if p.suffix.lower() not in _MEDIA_MIME or not p.is_file():
        raise HTTPException(404, "图片不存在")
    if p.is_symlink() or p.stat().st_size > _MEDIA_MAX:
        raise HTTPException(404, "图片不可用")
    return p


def _media_token(token: str | None, x_jarvis_token: str | None = None) -> None:
    """<img> 无法带请求头：与头像一样允许 ?token= 鉴权。"""
    supplied = token or x_jarvis_token
    if not supplied or not secrets.compare_digest(supplied, TOKEN):
        raise HTTPException(401, "invalid token")


@app.get("/api/media")
async def media_get(
    path: str = "",
    token: str | None = None,
    x_jarvis_token: str | None = Header(default=None),
):
    _media_token(token, x_jarvis_token)
    if not path:
        raise HTTPException(400, "缺少 path")
    p = _media_file(Path(path))
    return FileResponse(p, media_type=_MEDIA_MIME[p.suffix.lower()])


@app.post("/api/workspaces/{ws_id}/images")
async def workspace_image_upload(
    ws_id: str, file: UploadFile = File(...), _: None = Depends(auth)
) -> dict:
    """聊天图片附件落盘，返回可供 read_image 使用的本机路径与展示 URL。"""
    if store.workspace(ws_id) is None:
        raise HTTPException(404, "workspace not found")
    import uuid

    suffix = Path(file.filename or "").suffix.lower()
    if suffix not in _MEDIA_MIME:
        raise HTTPException(400, "仅支持 png/jpg/jpeg/gif/webp 图片")
    data = await file.read()
    if not data or len(data) > _MEDIA_MAX:
        raise HTTPException(400, "图片为空或超过 10MB")
    root = (DATA_DIR / "workspace" / "images" / ws_id).resolve()
    root.mkdir(parents=True, exist_ok=True)
    fname = f"{uuid.uuid4().hex[:12]}{suffix}"
    target = root / fname
    target.write_bytes(data)
    return {
        "ok": True,
        "filename": fname,
        "path": str(target),
        "url": f"/api/workspaces/{ws_id}/images/{fname}",
    }


@app.get("/api/workspaces/{ws_id}/images/{filename}")
async def workspace_image_get(
    ws_id: str,
    filename: str,
    token: str | None = None,
    x_jarvis_token: str | None = Header(default=None),
):
    _media_token(token, x_jarvis_token)
    root = (DATA_DIR / "workspace" / "images" / ws_id).resolve()
    p = _media_file(root / filename)
    return FileResponse(p, media_type=_MEDIA_MIME[p.suffix.lower()])


# ── 知识库：Git 仓库登记/同步 + codegraph 只读查询（须在下面的静态挂载之前） ──
from my_jarvis.knowledge import graph as kb_graph
from my_jarvis.knowledge import registry as kb
from my_jarvis.knowledge import sync as kb_sync


class KnowledgeRepoIn(BaseModel):
    url: str
    ref: str = ""


class KnowledgeRepoPatchIn(BaseModel):
    ref: str = ""


@app.get("/api/knowledge/repos")
async def knowledge_repos(_: None = Depends(auth)) -> dict:
    return {"items": await asyncio.to_thread(kb.load_repos)}


@app.post("/api/knowledge/repos")
async def knowledge_repo_add(body: KnowledgeRepoIn, _: None = Depends(auth)) -> dict:
    try:
        repo = await asyncio.to_thread(kb.add_repo, body.url, body.ref)
    except ValueError as e:  # KnowledgeError / validate_git_url
        raise HTTPException(400, str(e))
    result = await kb_sync.sync_repo(repo["id"])
    return {"ok": True, "repo": kb.get_repo(repo["id"]), "sync": result}


@app.put("/api/knowledge/repos/{rid}")
async def knowledge_repo_update(
    rid: str, body: KnowledgeRepoPatchIn, _: None = Depends(auth)
) -> dict:
    try:
        return {
            "ok": True,
            "repo": await asyncio.to_thread(kb.update_repo, rid, body.ref),
        }
    except kb.KnowledgeError as e:
        raise HTTPException(404 if "不存在" in str(e) else 400, str(e))


@app.delete("/api/knowledge/repos/{rid}")
async def knowledge_repo_delete(rid: str, _: None = Depends(auth)) -> dict:
    try:
        removed = await asyncio.to_thread(kb.delete_repo, rid)
    except kb.KnowledgeError as e:
        raise HTTPException(400, str(e))
    if not removed:
        raise HTTPException(404, "仓库不存在")
    return {"ok": True}


@app.post("/api/knowledge/repos/{rid}/sync")
async def knowledge_repo_sync(rid: str, _: None = Depends(auth)) -> dict:
    if not kb.get_repo(rid):
        raise HTTPException(404, "仓库不存在")
    return await kb_sync.sync_repo(rid)


@app.post("/api/knowledge/sync")
async def knowledge_sync_all(_: None = Depends(auth)) -> dict:
    return await kb_sync.sync_all()


@app.get("/api/knowledge/status")
async def knowledge_status(_: None = Depends(auth)) -> dict:
    binary = kb_graph.find_codegraph()
    job = next(
        (s for s in scheduler.list_schedules() if s.get("id") == "kb-sync-6h"), None
    )
    repos = kb.load_repos()
    return {
        "codegraph_installed": binary is not None,
        "codegraph_path": str(binary) if binary else "",
        "cron": (job or {}).get("cron") or kb.DEFAULT_SYNC_CRON,
        "next_run_at": (job or {}).get("next_run_at"),
        "count": len(repos),
        "max_repos": kb.MAX_REPOS,
        "sync_running": any(r.get("sync_state") == "running" for r in repos),
    }


from fastapi.staticfiles import StaticFiles


class NoCacheStatic(StaticFiles):
    """no-cache = 每次带 ETag 回源校验（未变则 304），浏览器不再滞留旧版控制台。"""

    async def get_response(self, path, scope):
        resp = await super().get_response(path, scope)
        resp.headers["Cache-Control"] = "no-cache"
        return resp


webui_dir = Path(__file__).parent.parent / "webui"
app.mount("/", NoCacheStatic(directory=str(webui_dir), html=True), name="webui")


PREFIX = os.environ.get("JARVIS_PREFIX", "/jarvis")


class PrefixMiddleware:
    """ASGI 路径重写：/jarvis/xxx → /xxx；/ → 302 到 /jarvis/web/。

    prefix 为空字符串时透传（纯本地裸跑，无前缀）。
    """

    def __init__(self, inner, prefix: str):
        self.inner = inner
        self.prefix = prefix.rstrip("/") if prefix else ""

    async def __call__(self, scope, receive, send):
        if self.prefix:
            path = scope.get("path", "")
            if scope["type"] == "websocket":
                if path.startswith(self.prefix + "/"):
                    scope = dict(scope)
                    scope["path"] = path[len(self.prefix) :] or "/"
            elif scope["type"] == "http":
                if path.startswith(self.prefix + "/") or path == self.prefix:
                    scope = dict(scope)
                    scope["path"] = path[len(self.prefix) :] or "/"
                elif path == "/":
                    from starlette.responses import RedirectResponse

                    resp = RedirectResponse(self.prefix, status_code=302)
                    await resp(scope, receive, send)
                    return
        await self.inner(scope, receive, send)


asgi_app = PrefixMiddleware(app, PREFIX) if PREFIX else app


def main() -> None:  # python -m my_jarvis.gateway.app
    import uvicorn

    setup_logging()
    log.info(
        "my-jarvis gateway starting (python %s, prefix=%s)",
        sys.version.split()[0],
        PREFIX or "(none)",
    )
    server = CFG.get("server", {})
    port = int(os.environ.get("JARVIS_PORT", server.get("port", 8080)))
    host = str(server.get("host") or "127.0.0.1")
    if not is_private_host(host):
        log.warning(
            "server.host=%s：网关将监听非本机地址（明文 HTTP、单一 token）。"
            "除非确实需要局域网访问（且有 TLS/鉴权代理），请改回 127.0.0.1",
            host,
        )
    uvicorn.run(asgi_app, host=host, port=port, log_config=None)


if __name__ == "__main__":
    main()
