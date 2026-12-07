"""Agent 装配入口：模型路由 + Orchestrator 运行循环（OpenAI Agents SDK）。

编排是 Agents-as-Tools：Orchestrator（`jarvis-core`）把执行工作分派给执行 agent（以工具形式
被调用，结果回传），自己负责路由与最终答复的合成。Orchestrator、执行 agent 及其提示词都由
`my_jarvis/subagents` 包从 YAML 定义加载（内置 + `~/.my-jarvis/subagents/` 用户覆盖），
每轮对话重新装配——改定义下一轮即生效，无需重启。

本模块保留的是"模型路由"（base_url / key / 别名）与"运行时注入段"（快捷指令/工作流/技能/
开发区/记忆清单）的拼装。
"""

from __future__ import annotations

import logging

from agents import Runner

log = logging.getLogger("jarvis.agent")

from my_jarvis.skills.registry import skill_prompt_section
from my_jarvis.subagents import Built
from my_jarvis.subagents.definition import RUNTIME_NOTE, RUNTIME_NOTE_END
from my_jarvis.subagents.registry import strip_legacy_handoffs
from my_jarvis.tools.context import CURRENT_SUBAGENT
from my_jarvis.tools.memory import memory_prompt


def _models_cfg() -> dict:
    """读取 jarvis.yaml 的 models 配置段。"""
    import yaml

    from my_jarvis.gateway.paths import CONFIG_DIR

    try:
        cfg = (
            yaml.safe_load((CONFIG_DIR / "jarvis.yaml").read_text(encoding="utf-8"))
            or {}
        )
        return cfg.get("models") or {}
    except Exception:
        return {}


_CLIENTS: dict[str, "object"] = {}


def _client_for(base_url: str | None, api_key: str | None):
    """按 base_url 复用 AsyncOpenAI client（同网关共享连接池）。

    挂 AI 调试钩子（aidebug.event_hooks）：debug 模式开启时把每次请求/响应
    报文写进 logs/ai-debug.log；官方端点（base_url 为空）同样覆盖。
    """
    import hashlib

    import httpx
    import openai

    from my_jarvis.agent.aidebug import event_hooks

    # 缓存键含 key 的指纹：只按 base_url 缓存的话，换 key 不换地址时会一直用旧 client
    key_fp = hashlib.sha256((api_key or "").encode("utf-8")).hexdigest()[:16]
    key = f"{base_url or '__official__'}|{key_fp}"
    if key not in _CLIENTS:
        kwargs = {"api_key": api_key} if api_key else {}
        if base_url:
            kwargs["base_url"] = base_url
        kwargs["http_client"] = httpx.AsyncClient(
            event_hooks=event_hooks(), timeout=600.0
        )
        _CLIENTS[key] = openai.AsyncOpenAI(**kwargs)
    return _CLIENTS[key]


def _model_for(alias: str):
    """别名 → OpenAIChatCompletionsModel（绑定共享 client）。

    统一显式 client（含官方端点）：AI 调试钩子才能覆盖全部报文——返回裸模型名
    时 SDK 内部自建 client，钩子挂不上。AsyncOpenAI 默认同样读环境变量，
    行为与 SDK 默认 client 等价。
    """
    name, base_url, api_key, _source, _env = _resolve_route(alias)
    from agents import OpenAIChatCompletionsModel

    return OpenAIChatCompletionsModel(
        model=name, openai_client=_client_for(base_url, api_key)
    )


KEYRING_KEY = "openai_api_key"


def _resolve_route(alias: str = "strong") -> tuple:
    """别名 → (model, base_url|None, api_key|None, key_source|None, api_key_env)。

    单模型配置：models.model 优先；旧版 strong/light 双别名配置自动回退
    （models.<alias>.model），无需手工迁移。
    """
    import os

    cfg = _models_cfg()
    m = cfg.get(alias) or {}
    if isinstance(m, str):
        m = {"model": m}
    name = cfg.get("model") or m.get("model") or alias
    base_url = (
        m.get("base_url")
        or cfg.get("base_url")
        or os.environ.get("OPENAI_BASE_URL")
        or None
    )
    api_key_env = m.get("api_key_env") or cfg.get("api_key_env") or "OPENAI_API_KEY"
    if os.environ.get(api_key_env):
        key, source = os.environ[api_key_env], f"env:{api_key_env}"
    elif os.environ.get("OPENAI_API_KEY"):
        key, source = os.environ["OPENAI_API_KEY"], "env:OPENAI_API_KEY"
    else:
        key, source = None, None
        try:
            import keyring

            key = keyring.get_password("my-jarvis", KEYRING_KEY) or None
            if key:
                source = "keyring"
        except Exception:
            pass
    return name, base_url, key, source, api_key_env


def model_route(alias: str = "strong") -> dict:
    """解析别名的实际路由（配置页展示用）。不含 key 本体。"""
    name, base_url, key, source, api_key_env = _resolve_route(alias)
    return {
        "alias": alias,
        "base_url": base_url,
        "api_key_env": api_key_env,
        "model": name,
        "has_key": bool(key),
        "key_source": source,
    }


async def test_model_route(alias: str = "strong") -> dict:
    """最小真实调用（max_tokens=1）验证模型路由连通性。"""
    import time as _t

    name, base_url, key, source, _env = _resolve_route(alias)
    route = {
        "alias": alias,
        "base_url": base_url,
        "model": name,
        "has_key": bool(key),
        "key_source": source,
    }
    if not key:
        return {
            "ok": False,
            "error": "未找到 API key（环境变量与钥匙串均无）",
            "route": route,
        }
    client = _client_for(base_url, key)
    t0 = _t.monotonic()
    try:
        await client.chat.completions.create(
            model=name, messages=[{"role": "user", "content": "ping"}], max_tokens=1
        )
        return {
            "ok": True,
            "latency_ms": int((_t.monotonic() - t0) * 1000),
            "route": route,
        }
    except Exception as e:
        return {"ok": False, "error": str(e)[:400], "route": route}


def _script_section() -> str:
    """已注册 active 工作流 清单。每次运行时重取，转正后立即生效。

    标题面向调度方（Orchestrator / plan_execute）：它们没有 run_script，命中后把 id 与
    参数交给工作流执行 agent。
    """
    from my_jarvis.scripts import load_scripts

    active = [s for s in load_scripts() if s.is_active()]
    if active:
        listing = "\n".join(
            f"- {s.id} [工作流·{len(s.steps)}步]: {s.description}"
            f"（参数: {', '.join(s.params) or '无'}）"
            for s in active
        )
        return f"\n[已注册工作流清单——命中即把 id 与参数（params_json）交给 execute_workflow]\n{listing}"
    return "\n[当前无已注册工作流]"


def _shortcut_section() -> str:
    """已注册 active 快捷指令清单（按一级/二级分类分组）。每次运行时重取。"""
    from my_jarvis.shortcuts.registry import shortcut_prompt_section

    return shortcut_prompt_section()


def _devzone_section() -> str:
    """开发区与已安装代理档案清单（派发编码任务的前提）。每次运行时重取。

    开发区开关（system.devzones）关闭时整个段不注入——agent 没有开发区可用，
    与控制台菜单隐藏一致。
    """
    from my_jarvis.gateway.sysconfig import devzones_enabled

    if not devzones_enabled():
        return ""
    from my_jarvis.devzones.registry import load_profiles, load_zones

    zones = load_zones()
    agents = [a for a in load_profiles() if a.installed()]
    if not zones or not agents:
        return ""
    zl = "\n".join(
        f"- {z.id}（{z.name}）: {z.workdir}"
        + (f" · {z.description[:60]}" if z.description else "")
        for z in zones
    )
    al = "\n".join(f"- {a.name}: {a.description}" for a in agents)
    return (
        "\n[开发区与编码代理——仓库类任务优先 run_code_agent 派发]\n"
        f"开发区:\n{zl}\n可用代理:\n{al}"
    )


def _mcp_servers() -> list:
    """在线连接器的 MCP server 实例（未配置/未连上时为空，不影响正常对话）。"""
    try:
        from my_jarvis.connectors.manager import MANAGER

        return MANAGER.active_servers()
    except Exception:
        log.warning("connector servers unavailable", exc_info=True)
        return []


def _register_secret_env() -> None:
    """把配置的模型密钥环境变量名登记给执行底座：run_command 起的子进程不继承它。

    否则一句只读的 `env` / `printenv`（readonly → 免确认）就能把 key 回显进模型
    上下文与调试日志——"API key 不进日志/库"的承诺在子进程这一层被绕过。
    """
    from my_jarvis.tools.base import SECRET_ENV_NAMES

    cfg = _models_cfg()
    names = [str(cfg.get("api_key_env") or "OPENAI_API_KEY")]
    for alias in ("strong", "light"):
        sub = cfg.get(alias)
        if isinstance(sub, dict) and sub.get("api_key_env"):
            names.append(str(sub["api_key_env"]))
    SECRET_ENV_NAMES.update(n for n in names if n)


def _workspace_section(workspace: dict | None) -> str:
    """工作区上下文：项目类型注入工作目录/说明/固定技能；临时会话轻量。"""
    if not workspace:
        return ""
    kind = "项目" if workspace.get("type") == "project" else "临时会话"
    lines = [
        f"\n[工作区 · {kind}] {workspace.get('name', '')}（id: {workspace.get('id', '')}）"
    ]
    if workspace.get("description"):
        lines.append(f"说明: {workspace['description']}")
    if workspace.get("type") == "project":
        if workspace.get("workdir"):
            lines.append(
                f"工作目录: {workspace['workdir']}（文件类操作优先在此目录内进行）"
            )
        if workspace.get("notes"):
            lines.append(f"项目笔记:\n{workspace['notes'][:2000]}")
        pinned = workspace.get("pinned_skills") or []
        if pinned:
            lines.append(f"固定技能（相关任务先取该技能的方法论）: {', '.join(pinned)}")
    return "\n".join(lines)


def _runtime_section(section: str, workspace: dict | None) -> str:
    """执行 agent 的 `runtime:` 段 → 对应的运行时清单（与 Orchestrator 同一份生成逻辑）。

    执行 agent 看不到对话历史也没有工作区，记忆段只给全局记忆。
    """
    if section == "workspace":
        return _workspace_section(workspace)
    if section == "shortcuts":
        return _shortcut_section()
    if section == "workflows":
        return _script_section()
    if section == "skills":
        return skill_prompt_section()
    if section == "devzones":
        return _devzone_section()
    if section == "memory":
        return memory_prompt(workspace_id="")
    return ""


def build_orchestrator(
    script_tools: list | None = None, workspace: dict | None = None
) -> Built:
    """按 subagents 定义装配 Orchestrator 与执行工具（每轮重新装配，无缓存）。

    script_tools: scripts 注册器动态生成的工具（run_script）——Orchestrator 自己不直接用，
                  经 workflow_execute 调用。
    """
    # lang 在调用时按名解析：配置页切换语言、测试 monkeypatch sysconfig.lang 都即时生效
    from my_jarvis.gateway.sysconfig import lang

    _register_secret_env()
    from my_jarvis.subagents import build

    return build(
        script_tools or (),
        model_for=_model_for,
        lang=lang(),
        runtime_for=lambda section: _runtime_section(section, workspace),
    )


_EMPTY_REPLY_NOTICE = {
    "zh-CN": "模型连续两轮都没有给出可执行的动作或答复，本次没有执行任何操作。"
    "请换个说法重试；若反复出现，请检查模型或中转网关（配置 → 模型）。",
    "zh-TW": "模型連續兩輪都沒有給出可執行的動作或答覆，本次沒有執行任何操作。"
    "請換個說法重試；若反覆出現，請檢查模型或中轉閘道（設定 → 模型）。",
    "en": "The model produced no executable action and no reply in two consecutive rounds; "
    "nothing was executed. Try rephrasing; if this keeps happening, check the model "
    "or relay gateway (Config → Model).",
}
# 模型偶尔把工具调用写成思考文本里的标记（如 <tool_call:…>…</tool_call:…>），而不是
# 结构化 tool_calls：这一轮既没有动作也没有答复，直接结束的话用户收到的是一条空回复。
# 补一轮提示，让它要么发正式工具调用、要么明确答复。{tools} 是当前可用的执行工具名。
_NUDGE = {
    "zh-CN": (
        "[系统提示] 你上一条回复没有产生任何可执行的动作，也没有给用户答复——工具调用"
        "没有生效。如果你需要调用工具或执行 agent（{tools}），现在就通过正式的工具调用"
        "发起，不要把工具调用写进思考或正文；如果不需要调用工具，请直接给用户最终答复。"
    ),
    "zh-TW": (
        "[系統提示] 你上一條回覆沒有產生任何可執行的動作，也沒有給用戶答覆——工具調用"
        "沒有生效。如果你需要調用工具或執行 agent（{tools}），現在就通過正式的工具調用"
        "發起，不要把工具調用寫進思考或正文；如果不需要調用工具，請直接給用戶最終答覆。"
    ),
    "en": (
        "[System notice] Your previous reply produced no executable action and no answer to "
        "the user — the tool call did not go through. If you need a tool or an executor "
        "agent ({tools}), issue it now as a proper tool call; never write tool calls inside "
        "your reasoning or message text. If no tool is needed, answer the user's request "
        "directly with a final reply."
    ),
}


def _nudge(lang_code: str, tool_names: list[str]) -> str:
    template = _NUDGE.get(lang_code, _NUDGE["zh-CN"])
    return template.format(tools=" / ".join(tool_names))


def _blank(output) -> bool:
    return output is None or not str(output).strip()


async def run_agent(
    text: str,
    script_tools: list | None = None,
    session: "object | None" = None,
    workspace: dict | None = None,
) -> str:
    """执行一轮 Orchestrator（Gateway MessageRouter 调用）。

    script_tools: 注册器动态生成的固化脚本 function tools（经 workflow_execute 调用）。
    session: Agents SDK Session（SQLiteSession），传入即获得跨轮对话记忆。
    workspace: 工作区（临时会话 / 项目），注入上下文（目录/说明/固定技能）。

    返回值恒为非空字符串：模型的最终输出为空（只有思考、没有动作也没有答复）时补一轮
    提示；仍为空则给用户一条明确说明，而不是把空回复落库、推送。
    """
    from agents import RunConfig

    from my_jarvis.gateway.sysconfig import lang

    lang_code = lang()
    # 归属标签清零：工作流的 llm/skill 节点会从执行 agent 的工具里再调一次 run_agent，
    # 那里的内层 Orchestrator 是顶层编排，不应被标成某个执行 agent 发起。
    token = CURRENT_SUBAGENT.set(None)
    try:
        built = build_orchestrator(script_tools, workspace)
        # 指令每次运行时重拼：快捷指令/工作流清单、技能清单与长期记忆在变更后立即生效
        runtime = (
            _workspace_section(workspace)
            + _shortcut_section()
            + _script_section()
            + _devzone_section()
            + "\n"
            + skill_prompt_section(dispatch=True)
            + "\n"
            + memory_prompt(workspace_id=(workspace or {}).get("id", ""))
        )
        instructions = (
            built.identity
            + RUNTIME_NOTE.get(lang_code, RUNTIME_NOTE["zh-CN"])
            + runtime
            + RUNTIME_NOTE_END
        )
        orchestrator = built.orchestrator.clone(
            instructions=instructions, mcp_servers=_mcp_servers()
        )
        # 旧会话历史里的 transfer_to_* 调用在发给模型前剔除；模型若凭旧习惯再点一个不存在的
        # 工具，把"工具不存在"回给模型让它自我纠正，而不是让整轮失败。
        run_config = RunConfig(
            call_model_input_filter=strip_legacy_handoffs,
            tool_not_found_behavior="return_error_to_model",
        )
        output = (
            await Runner.run(
                orchestrator,
                text,
                session=session,
                max_turns=built.max_turns,
                run_config=run_config,
            )
        ).final_output
        if _blank(output):
            log.warning(
                "agent run returned no action and no reply; nudging once (text=%r)",
                text[:80],
            )
            # 只报 Orchestrator 实际挂着的工具名：executor_tools 里可能有装配了
            # 但没挂到任何 agent 上的执行 agent，提示它调一个不存在的工具会再空一轮。
            nudge = _nudge(lang_code, [t.name for t in orchestrator.tools])
            output = (
                await Runner.run(
                    orchestrator,
                    nudge,
                    session=session,
                    max_turns=built.max_turns,
                    run_config=run_config,
                )
            ).final_output
        if _blank(output):
            log.warning("agent run still blank after nudge (text=%r)", text[:80])
            return _EMPTY_REPLY_NOTICE.get(lang_code, _EMPTY_REPLY_NOTICE["zh-CN"])
        return output
    finally:
        CURRENT_SUBAGENT.reset(token)


def reset_model_cache() -> None:
    """配置变更后清空模型 client 缓存，下次 run 按新配置重新装配。

    解决"启动后在配置页改 base_url/key 不重启不生效"的问题：按 base_url+key 缓存的
    client 会持有旧值。Agent 本身每轮重新装配，无需清理。
    """
    _CLIENTS.clear()
