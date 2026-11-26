"""Gateway FastAPI 装配。"""
from __future__ import annotations
import asyncio
import json
import logging
import os
import secrets
import sys
import time
from pathlib import Path

# tracing 降级：仅官方 OpenAI 端点启用 tracing，中转网关自动关闭（消除 401 噪音）
_base_url = os.environ.get("OPENAI_BASE_URL", "")
if _base_url and "api.openai.com" not in _base_url:
    os.environ["OPENAI_AGENTS_DISABLE_TRACING"] = "1"

from contextlib import asynccontextmanager

import yaml
from fastapi import Depends, FastAPI, Header, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

from my_jarvis.gateway.logsetup import setup_logging
from my_jarvis.gateway.paths import (CONFIG_DIR, DATA_DIR, LOG_DIR, SCRIPTS_DIR, TOKEN_PATH,
                                     ensure_dirs)
from my_jarvis.gateway.permission import PermissionEngine
from my_jarvis.gateway.protocol import Entrance, InboundMessage, OutboundMessage
from my_jarvis.gateway.router import MessageRouter
from my_jarvis.gateway.scheduler import JarvisScheduler
from my_jarvis.gateway.store import Store
from my_jarvis.tools.confirmbus import notify

_STARTED_AT = time.time()

log = logging.getLogger("jarvis.gateway")


def load_config() -> dict:
    ensure_dirs()
    cfg_path = CONFIG_DIR / "jarvis.yaml"
    if not cfg_path.exists():
        default = Path(__file__).parent.parent.parent / "config" / "jarvis.yaml"
        cfg_path.write_text(default.read_text())
    return yaml.safe_load(cfg_path.read_text()) or {}


CFG = load_config()
if not TOKEN_PATH.exists():
    TOKEN_PATH.write_text(secrets.token_hex(24))
    os.chmod(TOKEN_PATH, 0o600)
TOKEN = TOKEN_PATH.read_text().strip() if TOKEN_PATH.exists() else ""


def auth(x_jarvis_token: str | None = Header(default=None)) -> None:
    if not x_jarvis_token or not secrets.compare_digest(x_jarvis_token, TOKEN):
        raise HTTPException(401, "invalid token")


@asynccontextmanager
async def _lifespan(app: FastAPI):
    # scheduler 在模块后段定义；此处运行期才解析（延迟全局查找）
    try:
        scheduler.start()
    except Exception:  # noqa: BLE001  # 无事件循环环境（测试）下降级
        log.warning("scheduler not started in this environment", exc_info=True)
    # 心跳：jarvis.yaml heartbeat 段开启即自动注册（固定 id，配置覆盖）
    hb = CFG.get("heartbeat") or {}
    if hb.get("enabled") and hb.get("prompt") and hb.get("cron"):
        try:
            scheduler.register_heartbeat(hb["cron"], hb["prompt"], hb.get("entrance", "web"))
            log.info("heartbeat registered: cron=%r", hb["cron"])
        except Exception as e:  # noqa: BLE001
            log.warning("heartbeat cron invalid: %s", e)
    yield
    try:
        scheduler.stop()
    except Exception:  # noqa: BLE001
        pass


app = FastAPI(title="my-jarvis gateway", lifespan=_lifespan)
store = Store(DATA_DIR / "jarvis.db")
perm_path = CONFIG_DIR / "permissions.yaml"
if not perm_path.exists():
    perm_path.write_text((Path(__file__).parent.parent.parent / "config" / "permissions.yaml").read_text())
engine = PermissionEngine(perm_path)

# WS 客户端注册表（出站推送目标）
_ws_clients: list[WebSocket] = []


async def broadcast(out: OutboundMessage) -> None:
    dead = []
    for ws in _ws_clients:
        try:
            await ws.send_text(json.dumps(out.model_dump(), default=str, ensure_ascii=False))
        except Exception:
            dead.append(ws)
    for ws in dead:
        _ws_clients.remove(ws)
    # 企微出口（best effort）
    if out.entrance == Entrance.wecom:
        from my_jarvis.entrances.wecom import send_message
        try:
            await send_message(out.text)
        except Exception as e:  # noqa: BLE001
            log.warning("wecom send failed: %s", e)


router = MessageRouter(store, engine, broadcast,
                       confirm_timeout_min=int(CFG.get("confirm", {}).get("default_timeout_min", 10)))
scheduler = JarvisScheduler(router)


# ── 消息入口 ──
@app.websocket("/api/ws")
async def ws_endpoint(ws: WebSocket) -> None:
    # WS 鉴权：query 参数携带 token（与 REST 同源同强度）
    supplied = ws.query_params.get("token", "")
    if not TOKEN or not secrets.compare_digest(supplied, TOKEN):
        await ws.close(code=4401)  # 握手期拒绝（HTTP 403）
        return
    await ws.accept()
    _ws_clients.append(ws)
    try:
        while True:
            raw = await ws.receive_text()
            try:
                data = json.loads(raw)
                msg = InboundMessage(**data)
            except Exception as e:  # noqa: BLE001
                await ws.send_text(json.dumps({"type": "error", "text": f"bad message: {e}"}))
                continue
            asyncio.create_task(router.handle(msg))
    except WebSocketDisconnect:
        pass
    finally:
        if ws in _ws_clients:
            _ws_clients.remove(ws)


class ChatIn(BaseModel):
    text: str
    session_id: str | None = None
    entrance: str = "web"


@app.post("/api/chat")
async def chat(body: ChatIn, _: None = Depends(auth)) -> dict:
    """同步单发：等 agent 跑完（含确认等待）并返回回复，便于脚本化集成。"""
    msg = InboundMessage(entrance=Entrance(body.entrance), session_id=body.session_id, text=body.text)
    out = await router.handle(msg)
    return {"ok": True, "reply": out.text, "session_id": out.session_id}


# ── 确认 ──
class ConfirmIn(BaseModel):
    action_id: str
    decision: str  # approve | reject


@app.post("/api/confirm")
async def confirm(body: ConfirmIn, _: None = Depends(auth)) -> dict:
    if body.decision not in ("approve", "reject"):
        raise HTTPException(400, "decision must be approve|reject")
    row = store.decide(body.action_id, body.decision)
    if not row:
        raise HTTPException(404, "action not found")
    notify(body.action_id, body.decision == "approve")
    log.info("confirm %s → %s", body.action_id[:8], body.decision)
    return {"ok": True, "status": row["status"]}


@app.get("/api/confirm")
async def confirm_list(_: None = Depends(auth)) -> list:
    return store.pending_list()


# ── 脚本管理 ──
@app.get("/api/scripts")
async def scripts_list(_: None = Depends(auth)) -> list:
    from my_jarvis.scripts import load_scripts
    return [{"id": s.id, "description": s.description, "status": s.manifest.get("status"),
             "params": s.params, "source": "user" if str(s.root).startswith(str(DATA_DIR)) else "builtin"}
            for s in load_scripts()]


class ScriptStatusIn(BaseModel):
    status: str  # active | disabled


@app.post("/api/scripts/{script_id}/status")
async def script_status(script_id: str, body: ScriptStatusIn, _: None = Depends(auth)) -> dict:
    from my_jarvis.scripts.registry import set_script_status
    try:
        s = set_script_status(script_id, body.status)
    except ValueError as e:
        raise HTTPException(400, str(e))
    if s is None:
        raise HTTPException(404, "script not found")
    router.reload_scripts()
    return {"ok": True, "id": script_id, "status": body.status}


# 兼容旧路径：/api/scripts/{id}/promote 等价 status=active
@app.post("/api/scripts/{script_id}/promote")
async def promote_script(script_id: str, _: None = Depends(auth)) -> dict:
    return await script_status(script_id, ScriptStatusIn(status="active"), _)


# ── 候选模板（飞轮：沉淀 → 审核 → 转正）──
@app.get("/api/candidates")
async def candidates(status: str | None = None, _: None = Depends(auth)) -> list:
    return store.candidates(status)


@app.post("/api/candidates/{cid}/promote")
async def promote_candidate(cid: str, _: None = Depends(auth)) -> dict:
    """候选模板转正：写入用户脚本目录 + 热加载注册。"""
    from my_jarvis.scripts.registry import promote_candidate as do_promote
    try:
        s = do_promote(store, cid)
    except KeyError:
        raise HTTPException(404, "candidate not found")
    router.reload_scripts()
    return {"ok": True, "script_id": s.id, "description": s.description,
            "status": s.manifest.get("status")}


# ── 调度管理 ──
@app.get("/api/schedules")
async def schedules_list(_: None = Depends(auth)) -> dict:
    return {"items": scheduler.list_schedules()}


class ScheduleIn(BaseModel):
    cron: str
    target: str            # 脚本 id 或 "agent:<提示词>"
    push_entrance: str = "web"


@app.post("/api/schedules")
async def schedules_add(body: ScheduleIn, _: None = Depends(auth)) -> dict:
    try:
        Entrance(body.push_entrance)
    except ValueError:
        raise HTTPException(400, f"invalid entrance: {body.push_entrance}")
    try:
        sid = scheduler.add(body.cron, body.target, body.push_entrance)
    except ValueError as e:
        raise HTTPException(400, f"invalid cron: {e}")
    return {"ok": True, "id": sid}


@app.post("/api/schedules/{sid}/toggle")
async def schedules_toggle(sid: str, _: None = Depends(auth)) -> dict:
    state = scheduler.toggle(sid)
    if state is None:
        raise HTTPException(404, "schedule not found")
    return {"ok": True, "state": state}


@app.delete("/api/schedules/{sid}")
async def schedules_rm(sid: str, _: None = Depends(auth)) -> dict:
    if not scheduler.remove(sid):
        raise HTTPException(404, "schedule not found")
    return {"ok": True}


# ── 审计 ──
@app.get("/api/audit")
async def audit(page: int = 1, size: int = 50, decision: str | None = None,
                _: None = Depends(auth)) -> dict:
    off = (page - 1) * size
    where, args = "", []
    if decision:
        where, args = "WHERE decision=?", [decision]
    rows = store.conn.execute(
        f"SELECT * FROM audit_log {where} ORDER BY id DESC LIMIT ? OFFSET ?",
        (*args, size, off)).fetchall()
    total = store.conn.execute(f"SELECT COUNT(*) c FROM audit_log {where}", args).fetchone()["c"]
    return {"total": total, "items": [dict(r) for r in rows]}


# ── 企微回调 ──
@app.get("/wecom/callback")
async def wecom_verify(msg_signature: str, timestamp: str, nonce: str, echostr: str):
    from my_jarvis.entrances.wecom import verify_url
    ok, plain = verify_url(msg_signature, timestamp, nonce, echostr)
    return HTMLResponse(plain if ok else "verify failed")


@app.post("/wecom/callback")
async def wecom_callback(request):
    from my_jarvis.entrances.wecom import handle_callback
    return await handle_callback(request, router)


@app.get("/api/status")
async def status() -> dict:
    from my_jarvis import __version__
    from my_jarvis.scripts import load_scripts
    scripts = load_scripts()
    return {"status": "online", "version": __version__,
            "uptime_s": int(time.time() - _STARTED_AT),
            "pending": len(store.pending_list()),
            "scripts_active": sum(1 for s in scripts if s.is_active()),
            "schedules": len(scheduler.list_schedules()),
            "ws_clients": len(_ws_clients),
            "token_hint": f"{TOKEN[:4]}…" if TOKEN else "(none)"}


# ── Web 控制台（静态）──
from fastapi.staticfiles import StaticFiles  # noqa: E402

webui_dir = Path(__file__).parent.parent / "webui"
app.mount("/web", StaticFiles(directory=str(webui_dir), html=True), name="webui")


# ── 启动入口 ──
def main() -> None:  # python -m my_jarvis.gateway.app
    import uvicorn
    setup_logging()
    log.info("my-jarvis gateway starting (python %s)", sys.version.split()[0])
    server = CFG.get("server", {})
    port = int(os.environ.get("JARVIS_PORT", server.get("port", 8787)))
    uvicorn.run(app, host=server.get("host", "127.0.0.1"), port=port, log_config=None)


if __name__ == "__main__":
    main()
