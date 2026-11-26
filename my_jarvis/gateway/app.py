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


@app.delete("/api/candidates/{cid}")
async def delete_candidate(cid: str, _: None = Depends(auth)) -> dict:
    if not store.delete_candidate(cid):
        raise HTTPException(404, "candidate not found (或已转正不可删)")
    return {"ok": True}


class SessionIn2(BaseModel):
    session_id: str


@app.post("/api/sops/from-session")
async def sop_from_session(body: SessionIn2, _: None = Depends(auth)) -> dict:
    """从历史会话提炼候选 SOP：审计库中执行成功的命令 → steps。"""
    from my_jarvis.scripts.registry import candidate_from_session
    cand = candidate_from_session(store, body.session_id)
    if not cand:
        raise HTTPException(404, "该会话无可提炼的成功步骤（命令执行成功才有记录）")
    return {"ok": True, "candidate": cand}


# ── SOP 流程管理（多步骤编排 + 试跑 + 训练）──

def _sop_brief(s) -> dict:
    return {"id": s.id, "kind": s.kind, "description": s.description,
            "status": s.manifest.get("status"),
            "steps": [{"name": st.get("name", ""), "kind": st.get("kind", "shell"),
                       "risk": st.get("risk", "write"),
                       "script_text": st.get("script_text", "")} for st in s.steps],
            "params": s.params,
            "trigger_examples": s.manifest.get("trigger_examples") or [],
            "timeout": s.manifest.get("timeout", 300),
            "source": "user" if str(s.root).startswith(str(DATA_DIR)) else "builtin"}


@app.get("/api/sops")
async def sops_list(_: None = Depends(auth)) -> list:
    from my_jarvis.scripts import load_scripts
    return [_sop_brief(s) for s in load_scripts()]


@app.get("/api/sops/{script_id}")
async def sop_get(script_id: str, _: None = Depends(auth)) -> dict:
    from my_jarvis.scripts.registry import get_script
    s = get_script(script_id)
    if s is None:
        raise HTTPException(404, "sop not found")
    return _sop_brief(s)


class SopIn(BaseModel):
    id: str | None = None              # 更新时指定；新建时可指定（须合法目录名）
    description: str
    trigger_examples: list[str] = []
    params: dict = {}
    steps: list[dict] = []
    timeout: int = 300


@app.post("/api/sops")
async def sop_create(body: SopIn, _: None = Depends(auth)) -> dict:
    """手动编排新建 SOP（默认 candidate 状态，试跑审核后转正）。"""
    from my_jarvis.scripts.registry import get_script, validate_sop, write_sop
    errs = validate_sop(body.model_dump())
    if errs:
        raise HTTPException(400, "; ".join(errs))
    sid = body.id or _new_sop_id(body.description)
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{2,63}", sid or ""):
        raise HTTPException(400, "id 须为 3-64 位小写字母/数字/连字符/下划线")
    if get_script(sid):
        raise HTTPException(409, f"SOP {sid} 已存在")
    s = write_sop(sid, {**body.model_dump(), "status": "candidate", "created_from": "manual"})
    router.reload_scripts()
    return {"ok": True, "id": sid, "status": "candidate"}


@app.put("/api/sops/{script_id}")
async def sop_update(script_id: str, body: SopIn, _: None = Depends(auth)) -> dict:
    from my_jarvis.scripts.registry import update_sop
    try:
        s = update_sop(script_id, body.model_dump())
    except ValueError as e:
        raise HTTPException(400, str(e))
    if s is None:
        raise HTTPException(404, "sop not found")
    router.reload_scripts()
    return {"ok": True, "id": script_id, "version": s.manifest.get("version")}


@app.delete("/api/sops/{script_id}")
async def sop_delete(script_id: str, _: None = Depends(auth)) -> dict:
    from my_jarvis.scripts.registry import delete_sop
    if not delete_sop(script_id):
        raise HTTPException(400, "仅用户目录 SOP 可删除（内置请用禁用）")
    router.reload_scripts()
    return {"ok": True}


class SopTestIn(BaseModel):
    params: dict = {}
    mode: str = "dry"                  # dry | full


@app.post("/api/sops/{script_id}/test")
async def sop_test(script_id: str, body: SopTestIn, _: None = Depends(auth)) -> dict:
    """试跑：dry=只执行 readonly 步骤；full=全量（仅 active SOP）。"""
    from my_jarvis.scripts.registry import get_script, test_sop
    s = get_script(script_id)
    if s is None:
        raise HTTPException(404, "sop not found")
    if not s.steps:
        raise HTTPException(400, "legacy 单文件脚本暂不支持结构化试跑，请转正后直接执行")
    if body.mode not in ("dry", "full"):
        raise HTTPException(400, "mode 须为 dry|full")
    log.info("sop test: %s mode=%s", script_id, body.mode)
    return await test_sop(s, body.params, body.mode)


def _new_sop_id(description: str) -> str:
    import hashlib
    ascii_part = re.sub(r"[^a-zA-Z0-9]+", "-", description).strip("-").lower()[:24]
    digest = hashlib.md5((description + str(time.time())).encode()).hexdigest()[:6]
    return f"{ascii_part or 'sop'}-{digest}"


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


# ── 配置管理（jarvis.yaml / permissions.yaml / 热重载）──

_CONFIG_KEYS = ("server", "confirm", "heartbeat", "models", "wecom", "session")


@app.get("/api/config")
async def config_get(_: None = Depends(auth)) -> dict:
    from my_jarvis.agent.core import model_route
    out = {k: CFG.get(k) for k in _CONFIG_KEYS if CFG.get(k) is not None}
    out["key_status"] = model_route("strong")  # key 来源/是否可用（不含 key 本体）
    return out


class ConfigIn(BaseModel):
    server: dict | None = None
    confirm: dict | None = None
    heartbeat: dict | None = None
    models: dict | None = None
    session: dict | None = None


def _apply_models_update(models: dict) -> dict:
    """models 段落盘前处理：摘出 api_key 存钥匙串；合并保留别名内的附加键。

    返回去掉 api_key 的 models（可安全写 yaml）。
    """
    models = dict(models)
    api_key = models.pop("api_key", None)
    if api_key is not None:
        import keyring
        if api_key:
            keyring.set_password("my-jarvis", "openai_api_key", api_key)
            log.info("api key saved to keyring (my-jarvis/openai_api_key)")
        else:
            try:
                keyring.delete_password("my-jarvis", "openai_api_key")
                log.info("api key cleared from keyring")
            except Exception:  # noqa: BLE001  # 本就没有
                pass
    # 保留别名内既有附加键（provider / base_url / api_key_env 覆盖等）
    existing = (CFG.get("models") or {})
    for alias in ("strong", "light"):
        new = models.get(alias)
        old = existing.get(alias)
        if isinstance(new, dict) and isinstance(old, dict):
            models[alias] = {**old, **new}
    return models


@app.put("/api/config")
async def config_put(body: ConfigIn, _: None = Depends(auth)) -> dict:
    """合并写入 jarvis.yaml（仅白名单段）。models.api_key 存钥匙串不落盘。

    端口/心跳变更需重启进程生效；权限/模型/SOP 可随后热重载。
    """
    updates = {k: v for k, v in body.model_dump().items() if v is not None}
    if not updates:
        raise HTTPException(400, "无可更新段")
    if "models" in updates:
        updates["models"] = _apply_models_update(updates["models"])
    raw = yaml.safe_load((CONFIG_DIR / "jarvis.yaml").read_text()) or {}
    raw.update(updates)
    (CONFIG_DIR / "jarvis.yaml").write_text(
        yaml.safe_dump(raw, allow_unicode=True, sort_keys=False))
    CFG.update(updates)  # 内存配置同步（GET /api/config 与热重载即见新值）
    log.info("config updated: %s", ", ".join(updates))
    return {"ok": True, "restart_hint": "server.port 与 heartbeat 修改需重启 Gateway 生效"}


@app.post("/api/config/test-model")
async def config_test_model(alias: str = "strong", _: None = Depends(auth)) -> dict:
    """连通性测试：按当前路由发一次 max_tokens=1 的最小请求。"""
    if alias not in ("strong", "light"):
        raise HTTPException(400, "alias 须为 strong|light")
    from my_jarvis.agent.core import test_model_route
    result = await test_model_route(alias)
    result["route"]["base_url"] = result["route"]["base_url"][:80]
    log.info("model route test (%s): ok=%s", alias, result.get("ok"))
    return result


@app.get("/api/permissions")
async def permissions_get(_: None = Depends(auth)) -> dict:
    return {"yaml": (CONFIG_DIR / "permissions.yaml").read_text()}


class PermissionsIn(BaseModel):
    yaml_text: str


@app.put("/api/permissions")
async def permissions_put(body: PermissionsIn, _: None = Depends(auth)) -> dict:
    """整份替换 permissions.yaml；先验证可解析、引擎可加载再落盘。"""
    try:
        data = yaml.safe_load(body.yaml_text)
        if not isinstance(data, dict):
            raise ValueError("顶层须为映射")
        from my_jarvis.gateway.permission import PermissionEngine
        import tempfile
        with tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False) as f:
            f.write(body.yaml_text)
            tmp = f.name
        PermissionEngine(Path(tmp))  # 试加载（rules/categories/contexts 解析）
        Path(tmp).unlink()
    except Exception as e:  # noqa: BLE001
        raise HTTPException(400, f"权限配置不合法: {e}")
    (CONFIG_DIR / "permissions.yaml").write_text(body.yaml_text)
    _reload_engine()
    return {"ok": True}


def _reload_engine() -> None:
    """热重载权限引擎（router 后续请求即用新规则）。"""
    global engine
    engine = PermissionEngine(CONFIG_DIR / "permissions.yaml")
    router.engine = engine
    log.info("permission engine reloaded")


@app.post("/api/reload")
async def reload_all(_: None = Depends(auth)) -> dict:
    """热重载：权限 + 模型路由 + SOP/脚本注册表。"""
    _reload_engine()
    from my_jarvis.agent.core import build_agents
    import my_jarvis.agent.core as core_mod
    build_agents.cache_clear()
    core_mod._CLIENTS.clear()
    router.reload_scripts()
    # 确认超时可能变了
    router.confirm_timeout_min = int(CFG.get("confirm", {}).get("default_timeout_min", 10))
    return {"ok": True, "reloaded": ["permissions", "models", "scripts", "confirm-timeout"]}


# ── 审计 ──
@app.get("/api/audit")
async def audit(page: int = 1, size: int = 50, decision: str | None = None,
                tool_name: str | None = None, entrance: str | None = None,
                session_id: str | None = None,
                _: None = Depends(auth)) -> dict:
    off = (page - 1) * size
    conds, args = [], []
    if decision:
        conds.append("decision=?"); args.append(decision)
    if tool_name:
        conds.append("tool_name LIKE ?"); args.append(f"%{tool_name}%")
    if entrance:
        conds.append("entrance=?"); args.append(entrance)
    if session_id:
        conds.append("session_id=?"); args.append(session_id)
    where = ("WHERE " + " AND ".join(conds)) if conds else ""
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


# ── Web 控制台（静态，强制协商缓存：更新即时可见）──
from fastapi.staticfiles import StaticFiles  # noqa: E402


class NoCacheStatic(StaticFiles):
    """no-cache = 每次带 ETag 回源校验（未变则 304），浏览器不再滞留旧版控制台。"""

    async def get_response(self, path, scope):
        resp = await super().get_response(path, scope)
        resp.headers["Cache-Control"] = "no-cache"
        return resp


webui_dir = Path(__file__).parent.parent / "webui"
app.mount("/web", NoCacheStatic(directory=str(webui_dir), html=True), name="webui")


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
