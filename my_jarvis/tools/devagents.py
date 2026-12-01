"""编码代理工具（主 agent）：把编码任务派给开发区的 CLI 代理。

run_code_agent 立即返回（不阻塞对话）：运行在后台跑，完成时网关把
状态 + 末 20 行输出推回发起对话。code_agent_status 供按需查状态。
"""
from __future__ import annotations

from agents import function_tool


async def _run_code_agent_impl(zone: str, agent: str, task: str,
                               timeout_min: int = 0) -> str:
    """在开发区启动一个编码代理（codebuddy / claude / codex 等 CLI）执行任务。
    立即返回运行编号，**不等它跑完**——完成后结果会推送到本对话。

    zone: 开发区 id 或名字（对应一个代码目录）
    agent: 代理档案名（见系统提示词中的可用代理清单）
    task: 要代理完成的任务描述（越具体越好：目标、验收标准、约束）
    timeout_min: 可选超时（分钟）；0 = 用档案默认
    """
    from my_jarvis.devzones.registry import (get_profile, get_zone, load_zones)
    from my_jarvis.devzones.runner import RUNNER
    from my_jarvis.tools.context import CURRENT_CTX, PermissionDenied

    ctx = CURRENT_CTX.get()
    if ctx is None:
        return "no gateway context"
    z = get_zone(zone)
    if z is None:
        avail = "、".join(x.id for x in load_zones()) or "（无）"
        return f"开发区 {zone} 不存在。可用: {avail}"
    p = get_profile(agent)
    if p is None:
        return f"代理档案 {agent} 不存在"
    if not p.installed():
        return f"代理 {agent} 未安装（{p.detect} 不在 PATH）"
    try:
        info = await RUNNER.launch(z, p, task, ctx,
                                   timeout_min=timeout_min or None)
    except PermissionDenied as e:
        return f"权限系统拒绝启动 {agent}：{e}"
    except ValueError as e:
        return f"启动失败: {e}"
    return (f"已在开发区《{z.name}》启动 {agent}（运行 {info['run_id']}），"
            f"超时 {info['timeout_min']} 分钟。完成后我会把结果推送过来；"
            f"中途可用 code_agent_status 查询。")


# function_tool 包装（agent 调用面）；实现体供测试直调
run_code_agent = function_tool(_run_code_agent_impl, name_override="run_code_agent")


async def _code_agent_status_impl(run_id: str) -> str:
    """查询一个编码代理运行的状态与输出尾部（只读）。

    run_id: 运行编号（run_code_agent 返回的）
    """
    from my_jarvis.devzones.runner import RUNNER
    from my_jarvis.tools.context import CURRENT_CTX

    ctx = CURRENT_CTX.get()
    if ctx is None:
        return "no gateway context"
    run = RUNNER.status(ctx.store, run_id)
    if run is None:
        return f"运行 {run_id} 不存在"
    tail = "\n".join((run.get("tail") or "").splitlines()[-15:])
    head = (f"运行 {run_id} · {run['agent']} @ {run['zone_id']} · "
            f"{run['status']}" + ("（进行中）" if run.get("live") else "")
            + (f" · exit {run['exit_code']}" if run.get("exit_code") is not None else ""))
    return head + "\n—— 输出尾部 ——\n" + (tail or "(暂无输出)")


# function_tool 包装（agent 调用面）；实现体供测试直调
code_agent_status = function_tool(_code_agent_status_impl, name_override="code_agent_status")
