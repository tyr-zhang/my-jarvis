"""开发区目标（goal）：后台多轮循环跑一个目标，直到输出结束标志或轮数用尽。

语义对齐 Claude Code 的 ralph-loop：用户只填目标、结束标志（promise）、最大轮数
（默认 5）。每轮把目标（+ 上一轮输出尾部）交给开发区代理 one-shot 执行，轮结束后
读运行日志尾部检查结束标志——出现即完成，否则带着上一轮进展继续，直到轮数用尽。

确认：每轮 launch 走 guard（confirm surface = goal-<gid>），开发区页的目标卡片
用 confirmWatch 就地渲染批准按钮（「始终允许」学到的规则会让后续轮次免确认）。
取消 = 不再开启下一轮；进行中的一轮经 RUNNER.stop 收尾（状态标 cancelled）。
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from pathlib import Path

log = logging.getLogger("jarvis.devzones.goals")

_GOALS: dict[str, dict] = {}  # gid → goal dict（内存态 = 运行期唯一事实源）
_TASKS: dict[str, asyncio.Task] = {}
POLL_SEC = 3.0
MAX_TAIL = 4000  # 带入下一轮 / 展示的日志尾部上限
ROUND_MAX_WAIT_MIN = 45  # 单轮等待的外部兜底时限（RUNNER 自身也有超时）


def _goals_path(zone) -> Path:
    return zone.runs_dir / "goals.json"


def _persist(zone) -> None:
    zone.runs_dir.mkdir(parents=True, exist_ok=True)
    items = [dict(g) for g in _GOALS.values() if g["zone_id"] == zone.id]
    _goals_path(zone).write_text(
        json.dumps(items, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def _default_agent() -> str | None:
    """缺省代理档案：第一个已安装的档案（用户只填目标/结束标志/轮数）。"""
    from my_jarvis.devzones import load_profiles

    for p in load_profiles():
        if p.installed():
            return p.name
    return None


def create_goal(
    zone, prompt: str, promise: str, max_rounds: int = 5, agent: str | None = None
) -> dict:
    from my_jarvis.devzones import get_profile

    agent = agent or _default_agent()
    profile = get_profile(agent) if agent else None
    if profile is None or not profile.installed():
        raise ValueError("没有已安装的代理档案（先到「代理档案」安装一个）")
    if not prompt.strip():
        raise ValueError("目标不能为空")
    if not promise.strip():
        raise ValueError("结束标志不能为空")
    try:
        max_rounds = int(max_rounds or 5)
    except (TypeError, ValueError):
        max_rounds = 5
    max_rounds = max(1, min(max_rounds, 50))
    gid = uuid.uuid4().hex[:10]
    goal = {
        "gid": gid,
        "zone_id": zone.id,
        "agent": agent,
        "prompt": prompt.strip(),
        "promise": promise.strip(),
        "max_rounds": max_rounds,
        "status": "running",
        "rounds": 0,
        "last_output": "",
        "error": "",
        "run_ids": [],
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
    }
    _GOALS[gid] = goal
    _persist(zone)
    return dict(goal)


def attach_task(gid: str, task: asyncio.Task) -> None:
    _TASKS[gid] = task


def get_goal(gid: str) -> dict | None:
    g = _GOALS.get(gid)
    return dict(g) if g else None


def list_goals(zone) -> list[dict]:
    """某区的 goal 列表：内存态覆盖文件态；重启后文件里仍标 running 的 → interrupted。"""
    live = {g["gid"]: g for g in _GOALS.values() if g["zone_id"] == zone.id}
    items: dict[str, dict] = {}
    path = _goals_path(zone)
    if path.exists():
        try:
            for g in json.loads(path.read_text(encoding="utf-8")):
                if isinstance(g, dict) and g.get("gid"):
                    items[g["gid"]] = g
        except Exception:
            log.warning("goals.json unreadable for %s", zone.id, exc_info=True)
    items.update(live)
    for g in items.values():
        if g["gid"] not in _TASKS and g.get("status") == "running":
            g["status"] = "interrupted"  # 网关重启：后台任务随进程消失
    return sorted(
        (dict(g) for g in items.values()),
        key=lambda g: g.get("created_at", ""),
        reverse=True,
    )


def _round_prompt(goal: dict, round_no: int) -> str:
    parts = [f"【目标】{goal['prompt']}"]
    if goal["last_output"]:
        parts.append("【上一轮进展（输出尾部）】\n" + goal["last_output"])
        parts.append(
            "继续推进该目标：不要重复已完成的步骤；若目标已全部达成，直接输出结束标志。"
        )
    else:
        parts.append("完成后输出结束标志；未完成时如实说明进展与下一步。")
    parts.append(
        f"结束标志：{goal['promise']}（你的最终输出里包含该标志即视为目标达成）"
    )
    if round_no > 1:
        parts.append(f"（第 {round_no}/{goal['max_rounds']} 轮）")
    return "\n\n".join(parts)


async def _wait_run(store, run_id: str, goal: dict) -> str | None:
    """等待一轮代理运行结束，返回日志尾部；goal 被取消 → None。"""
    from my_jarvis.devzones.runner import tail_file

    loop = asyncio.get_event_loop()
    deadline = loop.time() + ROUND_MAX_WAIT_MIN * 60
    while loop.time() < deadline:
        if goal["status"] != "running":
            return None
        run = store.get_agent_run(run_id)
        if run and run.get("status") != "running":
            try:
                return tail_file(Path(run["log_path"]), max_bytes=MAX_TAIL)
            except Exception:
                return ""
        await asyncio.sleep(POLL_SEC)
    return None


async def run_goal(gid: str, zone, store, ctx_factory) -> None:
    """目标循环（后台任务）：每轮 one-shot 代理执行 → 读日志尾部 → 查结束标志。"""
    goal = _GOALS.get(gid)
    if goal is None:
        return
    from my_jarvis.devzones import get_profile
    from my_jarvis.devzones.runner import RUNNER
    from my_jarvis.tools.context import CURRENT_CTX, PermissionDenied

    profile = get_profile(goal["agent"])
    try:
        for round_no in range(1, goal["max_rounds"] + 1):
            if goal["status"] != "running":
                return
            ctx = ctx_factory()
            token = CURRENT_CTX.set(ctx)
            try:
                info = await RUNNER.launch(
                    zone, profile, _round_prompt(goal, round_no), ctx
                )
            except PermissionDenied as e:
                if goal["status"] == "running":
                    goal["status"] = "failed"
                    goal["error"] = f"第 {round_no} 轮启动被拒绝：{str(e)[:200]}"
                return
            finally:
                CURRENT_CTX.reset(token)
            run_id = info["run_id"]
            goal["run_ids"].append(run_id)
            _persist(zone)
            if goal["status"] != "running":  # 等守卫期间被取消 → 立即停掉刚拉的进程
                await RUNNER.stop(store, run_id)
                return
            output = await _wait_run(store, run_id, goal)
            if goal["status"] != "running":  # 已取消（本轮已被 stop 收尾）
                return
            if output is None:
                goal["status"] = "failed"
                goal["error"] = f"第 {round_no} 轮代理运行未正常结束"
                return
            goal["rounds"] = round_no
            goal["last_output"] = output
            _persist(zone)
            if goal["promise"] in output:
                goal["status"] = "done"
                return
        goal["status"] = "exhausted"  # 轮数用尽仍未出现结束标志
    except Exception as e:
        goal["status"] = "failed"
        goal["error"] = f"{type(e).__name__}: {str(e)[:300]}"
        log.warning("goal %s failed", gid, exc_info=True)
    finally:
        _TASKS.pop(gid, None)
        _persist(zone)


async def cancel_goal(store, zone, gid: str) -> dict | None:
    """取消目标：不再开启下一轮；进行中的一轮 stop 收尾（run 状态 → stopped）。"""
    goal = _GOALS.get(gid)
    if goal is None:
        return None
    already_done = goal["status"] != "running"
    goal["status"] = "cancelled"
    if goal["run_ids"] and not already_done:
        from my_jarvis.devzones.runner import RUNNER

        run_id = goal["run_ids"][-1]
        try:
            await RUNNER.stop(store, run_id)
        except Exception:
            log.warning(
                "goal %s cancel: stop run %s failed", gid, run_id, exc_info=True
            )
    task = _TASKS.pop(gid, None)
    if task is not None:
        task.cancel()  # 循环若还挂在等待/守卫上直接收掉
    _persist(zone)
    return dict(goal)


def delete_goal(zone, gid: str) -> bool:
    """删除一条已结束的目标记录（running 的先取消再删）。"""
    goal = _GOALS.get(gid)
    if goal is not None and goal["status"] == "running":
        raise ValueError("目标仍在运行，先取消再删除")
    _GOALS.pop(gid, None)
    _persist(zone)
    return True
