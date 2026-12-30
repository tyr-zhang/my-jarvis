"""个人助理内置资产直连工具：创建定时任务（create_schedule）与沉淀到笔记本（save_to_notebook）。

让用户在对话中说「每天早上 8 点提醒我…」或「把这段分析存进某某笔记本」时，
AI 可一步安全落库（统一走 PermissionEngine 写权限护栏与审计），无需再口头指导用户手动点页面。
"""

from __future__ import annotations

from datetime import datetime

from agents import function_tool

from my_jarvis.gateway.scheduler import cron_trigger
from my_jarvis.notebooks.registry import (
    NotebookError,
    create_notebook,
    get_notebook,
    load_notebooks,
)
from my_jarvis.tools.context import CURRENT_CTX, PermissionDenied, guard

_ALLOWED_SCHEDULE_KINDS = ("llm", "skill", "shortcut", "workflow")


def _get_scheduler():
    try:
        from my_jarvis.gateway import app

        return getattr(app, "scheduler", None)
    except Exception:  # noqa: BLE001
        return None


async def _create_schedule_impl(
    name: str,
    cron: str,
    prompt: str = "",
    kind: str = "llm",
    target: str = "",
) -> str:
    """创建一条定时任务并立即生效（支持标准 5 段 cron 或含秒的 6 段 cron）。

    name: 简短任务名，如「每日早报」「每周五巡检」
    cron: cron 表达式，如 "0 8 * * *"（每天 08:00）、"30 9 * * 1-5"（工作日 09:30）
    prompt: kind=llm 时的提示词，或 kind=skill 时的任务说明
    kind: 任务类型，支持 llm（默认）/ skill / shortcut / workflow
    target: 当 kind 为 skill/shortcut/workflow 时的目标名称或 id
    """
    ctx = CURRENT_CTX.get()
    if ctx is None:
        return "no gateway context"

    clean_cron = str(cron or "").strip()
    clean_name = str(name or "").strip()[:80]
    clean_prompt = str(prompt or "").strip()
    clean_kind = str(kind or "llm").strip().lower()
    clean_target = str(target or "").strip()

    if not clean_cron:
        return "参数错误：cron 不能为空"
    if clean_kind not in _ALLOWED_SCHEDULE_KINDS:
        return f"参数错误：kind 须为 {' / '.join(_ALLOWED_SCHEDULE_KINDS)}"
    try:
        trig = cron_trigger(clean_cron)
    except ValueError as e:
        return f"cron 表达式不合法：{e}"

    if clean_kind == "llm":
        if not clean_prompt:
            return "参数错误：kind=llm 时 prompt 不能为空"
        payload: dict = {"prompt": clean_prompt}
    elif clean_kind == "skill":
        from my_jarvis.skills.registry import get_skill

        if not clean_target or get_skill(clean_target) is None:
            return f"技能不存在：{clean_target or '(空)'}"
        payload = {"skill": clean_target, "task": clean_prompt}
    elif clean_kind == "shortcut":
        from my_jarvis.shortcuts import get_shortcut

        if not clean_target or get_shortcut(clean_target) is None:
            return f"快捷指令不存在：{clean_target or '(空)'}"
        payload = {"shortcut": clean_target, "params": {}}
    else:
        from my_jarvis.workflow import get_workflow

        if not clean_target or get_workflow(clean_target) is None:
            return f"工作流不存在：{clean_target or '(空)'}"
        payload = {"workflow": clean_target, "params": {}}

    try:
        await guard(
            {
                "tool": "create_schedule",
                "cron": clean_cron,
                "kind": clean_kind,
                "name": clean_name,
                "risk": "write",
            },
            f"创建定时任务「{clean_name or clean_cron}」({clean_cron})",
        )
    except PermissionDenied as e:
        return f"权限拒绝：{e}"

    sched = _get_scheduler()
    push_ent = ctx.entrance.value if getattr(ctx, "entrance", None) else "web"
    if sched is not None and getattr(sched, "router", None) is not None and sched.router.store is ctx.store:
        sid = sched.add(
            clean_cron,
            clean_kind,
            payload,
            push_entrance=push_ent,
            name=clean_name,
        )
    else:
        import json
        import uuid

        sid = f"job-{uuid.uuid4().hex[:8]}"
        ctx.store.conn.execute(
            "INSERT OR REPLACE INTO schedules (id, cron, target, push_entrance, enabled,"
            " created_at, kind, payload_json, name) VALUES (?,?,?,?,?,?,?,?,?)",
            (
                sid,
                clean_cron,
                f"{clean_kind}:{clean_target}",
                push_ent,
                1,
                datetime.now().isoformat(),
                clean_kind,
                json.dumps(payload, ensure_ascii=False),
                clean_name,
            ),
        )
        ctx.store.conn.commit()

    nxt = trig.get_next_fire_time(None, datetime.now().astimezone())
    nxt_str = nxt.strftime("%Y-%m-%d %H:%M:%S") if nxt else "—"
    return (
        f"已创建定时任务：{clean_name or sid}（id={sid}）\n"
        f"- cron：{clean_cron}\n"
        f"- 类型：{clean_kind}\n"
        f"- 下次触发：{nxt_str}"
    )


create_schedule = function_tool(_create_schedule_impl, name_override="create_schedule")


async def _save_to_notebook_impl(
    title: str,
    content: str,
    notebook_name: str = "",
) -> str:
    """将文本内容或总结沉淀为指定笔记本的一条资料来源（笔记本不存在时自动创建）。

    title: 资料标题（如「Q4 复盘结论」「架构评审纪要」）
    content: 要保存的 Markdown/纯文本正文
    notebook_name: 目标笔记本名称或 id（留空则存入已有第一个笔记本，若暂无笔记本则自动创建「默认笔记本」）
    """
    ctx = CURRENT_CTX.get()
    if ctx is None:
        return "no gateway context"

    clean_title = str(title or "").strip()[:120]
    clean_content = str(content or "").strip()
    clean_nb = str(notebook_name or "").strip()

    if not clean_title:
        return "参数错误：title 不能为空"
    if not clean_content:
        return "参数错误：content 不能为空"

    try:
        await guard(
            {
                "tool": "save_to_notebook",
                "notebook": clean_nb or "默认笔记本",
                "title": clean_title,
                "risk": "write",
            },
            f"存入笔记本「{clean_nb or '默认笔记本'}」：{clean_title[:40]}",
        )
    except PermissionDenied as e:
        return f"权限拒绝：{e}"

    nb = None
    created_nb = False
    try:
        if clean_nb:
            nb = get_notebook(clean_nb)
            if nb is None:
                lower = clean_nb.lower()
                for cand in load_notebooks():
                    if str(cand.manifest.get("name") or "").strip().lower() == lower:
                        nb = cand
                        break
            if nb is None:
                nb = create_notebook(clean_nb)
                created_nb = True
        else:
            existing = load_notebooks()
            if existing:
                nb = existing[0]
            else:
                nb = create_notebook("默认笔记本")
                created_nb = True

        entry = nb.add_source(clean_title, clean_content, via="text")
    except NotebookError as e:
        return f"保存失败：{e}"

    nb_title = str(nb.manifest.get("name") or nb.id)
    suffix = "（已自动新建该笔记本）" if created_nb else ""
    return (
        f"已存入笔记本「{nb_title}」{suffix}（notebook_id={nb.id}，"
        f"source_id={entry['id']}，共 {entry['chars']} 字符）"
    )


save_to_notebook = function_tool(_save_to_notebook_impl, name_override="save_to_notebook")
