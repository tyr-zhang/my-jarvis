"""快捷指令执行：guard（权限 + 确认 + 审计）→ run_spec → 结果回填。

参数传递：
- 文本类（shell / applescript / jxa）：脚本文本按 {{params.x}} 插值后执行
- 文件类（python / playwright）：JARVIS_PARAMS 环境变量传 JSON（脚本用
  PARAMS 字典读）；**同时**支持 {{params.x}} 占位——录制清洗（secrets.scrub）
  产出的就是这种占位符。有占位替换时把渲染结果写临时文件执行（含参数值的
  脚本不落指令目录，跑完即删），无替换则直接执行原文件。
  参数值同时通过命令行上的环境变量前缀传入（平台方言见 file_run_command）。

风险等级：manifest 声明的 risk 不得低于脚本内容的实际等级（`_exact`）——
声明 readonly 的脚本如果内容是 `sudo …` / `rm …`，按 destructive 强制确认。

prompt 类型：脚本体是提示词模板（{{params.x}} 插值），执行 = guard 派发
run_agent（编排器按提示词自行调用工具，工具调用各自过权限引擎）；缺省
readonly。演练返回渲染后的提示词预览。

对话模式：prompt 类型带持久会话（agent_sessions.db 键 shortcut-<id>）——
运行结束后用户可在运行抽屉里继续发消息（/chat 端点 → run_agent 同会话），
确认请求渲染在抽屉的确认区（confirmWatch）。每次执行（script/prompt）都
记录进 shortcut_runs 表（执行记录列表）。
"""
from __future__ import annotations

import json
import logging
import os
import re
import sys
import tempfile
import time as _time
import uuid
from pathlib import Path

from my_jarvis.params import coerce_params
from my_jarvis.shortcuts.registry import _EXT, ShortcutDef
from my_jarvis.tools.base import ExecSpec, file_run_command
from my_jarvis.tools.embedded_shell import embedded_shell_text
from my_jarvis.workflow.engine import render

log = logging.getLogger("jarvis.shortcuts")

_FILE_KINDS = ("python", "playwright")
_SESSIONS = None   # 惰性 SessionManager 单例（与网关共用 agent_sessions.db）


def _sessions():
    """快捷指令对话的持久会话管理器（与网关同一 agent_sessions.db）。"""
    global _SESSIONS
    if _SESSIONS is None:
        import my_jarvis.gateway.paths as paths
        from my_jarvis.gateway.session import SessionManager

        _SESSIONS = SessionManager(paths.DATA_DIR / "agent_sessions.db")
    return _SESSIONS


def _mask_secret_params(sc, params: dict) -> dict:
    """执行记录脱敏：manifest 参数标了 secret:true 的值不落 shortcut_runs。

    运行时内存里仍是真值（脚本执行需要），只对落库快照脱敏。"""
    out = {}
    for k, v in (params or {}).items():
        spec = (getattr(sc, "params", None) or {}).get(k)
        out[k] = "****" if isinstance(spec, dict) and spec.get("secret") else v
    return out


def _record_run_start(ctx, run_id: str, sc, kind: str,
                      params: dict) -> None:
    """执行记录落库（无 store 上下文时跳过）。"""
    if ctx is None or ctx.store is None:
        return
    import time as _time

    try:
        ctx.store.create_shortcut_run({
            "run_id": run_id, "shortcut_id": sc.id, "kind": kind,
            "params_json": json.dumps(_mask_secret_params(sc, params),
                                      ensure_ascii=False),
            "session": f"shortcut-{sc.id}",
            "started_at": _time.strftime("%Y-%m-%dT%H:%M:%S"),
        })
    except Exception:
        log.warning("shortcut run record failed", exc_info=True)


def _record_run_end(ctx, run_id: str, status: str, output: str,
                    error: str = "", duration_ms: int = 0) -> None:
    if ctx is None or ctx.store is None:
        return
    try:
        ctx.store.finish_shortcut_run(run_id, status, output, error, duration_ms)
    except Exception:
        log.warning("shortcut run finish failed", exc_info=True)


def append_chat(ctx, sc_id: str, role: str, text: str) -> None:
    """对话记录落库（对话模式展示用；无 store 上下文时跳过）。"""
    if ctx is None or ctx.store is None:
        return
    try:
        ctx.store.append_shortcut_chat(sc_id, role, text)
    except Exception:
        log.warning("shortcut chat append failed", exc_info=True)


def prepared_spec(sc: ShortcutDef, params: dict,
                  run_env: dict | None = None) -> tuple[ExecSpec, str | None, str]:
    """构造执行 spec。返回 (spec, 待清理临时文件路径或 None, 供权限复核的命令文本)。

    文件类脚本的 {{params.x}} 渲染与临时文件语义见模块 docstring。
    """
    return prepared_spec_from_text(sc, sc.script_text(), params, run_env=run_env)


def prepared_spec_from_text(sc: ShortcutDef, body: str, params: dict,
                            run_env: dict | None = None
                            ) -> tuple[ExecSpec, str | None, str]:
    """同 prepared_spec，但脚本正文以给定文本为准（AI 修复提案的验证执行）。

    - python 脚本执行前恢复失败现场捕获（录制注入的辅助代码可能在
      修复写回时被丢掉——见 record_browser.ensure_failure_capture）；
    - 文件类正文一律写临时文件执行（提案脚本未落盘，跑完即删）。
    """
    kind = sc.script_kind
    if kind == "prompt":
        raise ValueError(
            "prompt 类型快捷指令不经 ExecSpec 执行（见 run_shortcut_def 分支）"
        )
    variables = {f"params.{k}": v for k, v in params.items()}
    rendered = render(body, variables)
    if kind == "python":
        from my_jarvis.shortcuts.record_browser import ensure_failure_capture
        rendered = ensure_failure_capture(rendered)
    if kind not in _FILE_KINDS:
        return ExecSpec(kind=kind, script_text=rendered,
                        timeout=sc.timeout, env=run_env or None), None, \
            _classify_text(kind, rendered)
    suffix = Path(
        sc.script.get("file") or f"script{_EXT.get(kind, '.py')}"
    ).suffix or ".py"
    fd, tmp = tempfile.mkstemp(suffix=suffix, prefix="jarvis-run-")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(rendered)
    return ExecSpec(kind="shell", script_text=file_run_command(Path(tmp), params),
                    timeout=sc.timeout, env=run_env or None), tmp, None


def _classify_text(kind: str, rendered: str) -> str:
    """shell 脚本按全文复核；AppleScript/JXA 只看内嵌的 shell 命令。"""
    if kind == "shell":
        return rendered
    return embedded_shell_text(kind, rendered)


def cleanup_prepared(tmp: str | None) -> None:
    if tmp:
        try:
            os.unlink(tmp)
        except OSError:
            pass


def tool_call_for(sc: ShortcutDef, params: dict, classify_text: str = "") -> dict:
    """权限引擎入参。

    command 固定为调用式（可被 command 规则稳定命中），shortcut_id 供
    type=shortcut 规则精确匹配。**不带脚本正文**：风险等级由 manifest 显式给出，
    分类用不到正文，而审计表会长期保留——脚本里万一写了密钥不该跟着进库。
    `_classify`（渲染后的命令文本）只参与判定，guard 落库前会剔除；`_exact`
    表示声明等级不得低于内容等级。
    """
    return {
        "tool": "run_shortcut",
        "kind": "shortcut",
        "shortcut_id": sc.id,
        "command": f"run_shortcut {sc.id}",
        "risk": sc.risk,
        "_exact": True,
        "_classify": classify_text,
    }


async def run_shortcut_def(sc: ShortcutDef, params: dict | None = None,
                           dry: bool = False, login_depth: int = 0) -> dict:
    """执行一条快捷指令。返回 {ok, output, exit_code, duration_ms}。

    dry=True 时只放行 readonly（与工作流演练语义一致）。
    login_depth>0：自身是登录引用被调起——不再嵌套登录引用（防递归）。
    """
    given, errs = coerce_params(sc.params, sc.fill_defaults(params or {}))
    if errs:
        return {"ok": False, "output": f"参数不合法，未执行: {'; '.join(errs)}",
                "exit_code": -1, "duration_ms": 0}
    missing = sc.missing_required(params or {})
    if missing:
        return {"ok": False, "output": f"缺少必填参数: {', '.join(missing)}",
                "exit_code": -1, "duration_ms": 0}
    if sc.script_kind == "prompt":
        # 提示词类型：插值后派发给 agent 执行（编排器按提示词自行调用工具，
        # 每个工具调用各自过权限引擎）。guard 只判定"派发这一次"。
        # 对话模式：持久会话（shortcut-<id>）——运行结束后用户可继续发消息续聊。
        from my_jarvis.tools.context import CURRENT_CTX, guard

        variables = {f"params.{k}": v for k, v in given.items()}
        prompt_text = render(sc.script_text(), variables)
        if dry:
            return {"ok": True,
                    "output": f"[演练预览提示词]\n{prompt_text}",
                    "exit_code": 0, "duration_ms": 0}
        ctx = CURRENT_CTX.get()
        run_id = uuid.uuid4().hex[:12]
        _record_run_start(ctx, run_id, sc, "prompt", given)
        t0 = _time.monotonic()
        await guard(tool_call_for(sc, given),
                    f"执行提示词快捷指令《{sc.name}》")
        append_chat(ctx, sc.id, "user", prompt_text)
        from my_jarvis.agent.core import run_agent

        try:
            out = await run_agent(prompt_text,
                                  session=_sessions().get(f"shortcut-{sc.id}"))
        except Exception as e:
            _record_run_end(ctx, run_id, "failed", "", str(e)[:300],
                            int((_time.monotonic() - t0) * 1000))
            raise
        _record_run_end(ctx, run_id, "ok", out, "",
                        int((_time.monotonic() - t0) * 1000))
        append_chat(ctx, sc.id, "assistant", out)
        return {"ok": True, "output": out, "exit_code": 0, "duration_ms": 0}

    if dry and sc.risk != "readonly":
        return {"ok": True, "output": f"[演练跳过 risk={sc.risk}] {sc.id}",
                "exit_code": 0, "duration_ms": 0}

    if dry:
        from my_jarvis.gateway.permission import Decision
        from my_jarvis.tools.context import CURRENT_CTX, rehearsal_now
        ctx = CURRENT_CTX.get()
        if ctx is None:
            return {"ok": True, "skipped": True,
                    "output": f"[演练跳过：无权限上下文] {sc.id}"}
        spec, tmp, classify_text = prepared_spec(sc, given)
        try:
            verdict = ctx.engine.judge(tool_call_for(sc, given, classify_text),
                                      ctx.entrance, now=rehearsal_now())
        finally:
            cleanup_prepared(tmp)
        if verdict.decision != Decision.allow:
            return {"ok": True, "skipped": True,
                    "output": (f"[演练跳过：权限判定 {verdict.decision.value}"
                               f"（{verdict.matched_rule}）] {sc.id}")}

    from my_jarvis.gateway.paths import DATA_DIR
    from my_jarvis.tools.context import CURRENT_CTX, exec_guarded

    ctx = CURRENT_CTX.get()
    run_id = uuid.uuid4().hex[:12]
    _record_run_start(ctx, run_id, sc, sc.script_kind, given)
    t0 = _time.monotonic()
    failure_dir = DATA_DIR / "shortcut_failures" / run_id
    run_env = {"JARVIS_RUN_ID": run_id,
               "JARVIS_FAILURE_DIR": str(failure_dir),
               # 脚本自定位（shell 包装型快捷指令引用兄弟文件）与 venv 解释器：
               # darwin runner 用 zsh -c 内联执行，$0/BASH_SOURCE 拿不到脚本路径
               "JARVIS_SC_DIR": str(sc.root),
               "JARVIS_PYTHON": sys.executable}

    # ── 命名浏览器会话：登录脚本与 agent-browser 共享同一 profile ──
    browser_session_name = ""
    browser_config = None
    raw_browser = sc.manifest.get("browser")
    if raw_browser:
        from my_jarvis.browser_sessions import (
            BrowserSessionError,
            acquire_session,
            load_session,
        )
        try:
            browser_config = load_session(str(raw_browser.get("session") or ""))
            acquire_session(browser_config, "shortcut")
        except BrowserSessionError as e:
            return {"ok": False, "output": str(e), "exit_code": -1, "duration_ms": 0}
        browser_session_name = browser_config.name
        run_env.update({
            "JARVIS_BROWSER_SESSION": browser_config.name,
            "JARVIS_BROWSER_PROFILE": str(browser_config.profile),
            "JARVIS_BROWSER_ALLOW_DOMAINS": ",".join(browser_config.allow_domains),
            "AGENT_BROWSER_IDLE_TIMEOUT_MS": str(browser_config.idle_timeout_sec * 1000),
        })

    # ── 登录引用组合（script 分支）：失败且输出命中 login_when → 自动执行
    #    引用的登录快捷指令后重试；login_depth>0 = 自身作为登录引用被调起，
    #    不再嵌套（防递归）。prompt 分支不组合——agent 可经 run_shortcut 自行调用。
    max_attempts = 1
    login_id = str(sc.manifest.get("login") or "").strip()
    login_when = str(sc.manifest.get("login_when") or "")
    if login_id and not dry and not login_depth and login_id != sc.id:
        max_attempts = 1 + max(0, min(5, int(sc.manifest.get("login_retries", 1) or 1)))
    login_ran = 0
    login_hint = ""
    result = None
    try:
        for attempt in range(max_attempts):
            spec, tmp, classify_text = prepared_spec(sc, given, run_env=run_env)
            try:
                result = await exec_guarded(
                    tool_call_for(sc, given, classify_text),
                    f"执行快捷指令《{sc.name}》（{sc.description}）"
                    + ("（登录后重试）" if attempt else ""),
                    spec)
            finally:
                cleanup_prepared(tmp)
            if result.ok or attempt == max_attempts - 1:
                break
            text = (result.stdout or "") + "\n" + (result.stderr or "")
            if not login_when:
                break  # 未配置触发特征 = 显式模式：不自动触发（资金类防误重试）
            if not re.search(login_when, text, re.IGNORECASE):
                break  # 特征不命中 → 不触发登录引用
            login_out = await _run_login_ref(ctx, login_id, login_depth + 1)
            if login_out is None:
                login_hint = (f"\n[登录引用] 《{login_id}》不存在或已禁用，未执行"
                              "（请在快捷指令编辑中修正引用）")
                break  # 登录指令不可用（不存在/禁用），维持原失败
            login_ran += 1
    finally:
        if browser_session_name:
            from my_jarvis.browser_sessions import release_session
            release_session(browser_session_name, "shortcut")

    status = "ok" if result.ok else "failed"
    has_scene = (failure_dir / "failure.json").is_file()
    _record_run_end(ctx, run_id, status, result.brief(limit=4000),
                    "" if not has_scene else "failure-scene captured",
                    result.duration_ms)
    out = result.brief(limit=4000)
    if login_ran:
        out = (f"[登录引用] 已自动执行《{login_id}》{login_ran} 次并重试"
               f"（共 {max_attempts - 1} 次机会）\n\n") + out
    elif login_hint:
        out = out + login_hint
    result = {"ok": result.ok, "output": out,
              "exit_code": result.exit_code, "duration_ms": result.duration_ms}
    if browser_session_name:
        result["browser_session"] = browser_session_name
        result["browser"] = {
            "session": browser_session_name,
            "allow_domains": browser_config.allow_domains,
            "next": "browser_session",
        }
    return result


async def _run_login_ref(ctx, login_id: str, depth: int) -> str | None:
    """执行登录引用的快捷指令（完整权限/审计流程）。

    返回其输出；登录指令不存在/被禁用返回 None（调用方维持原失败）。"""
    from my_jarvis.shortcuts.registry import get_shortcut

    login_sc = get_shortcut(login_id)
    if login_sc is None or not login_sc.is_active():
        log.warning("login ref %s missing or disabled", login_id)
        return None
    res = await run_shortcut_def(login_sc, {}, login_depth=depth)
    return str(res.get("output") or "")
