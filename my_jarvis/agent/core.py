"""主 agent 与子 agent 装配（OpenAI Agents SDK）。"""
from __future__ import annotations
import logging
from functools import lru_cache

from agents import Agent, ModelSettings, Runner

log = logging.getLogger("jarvis.agent")

from my_jarvis.skills.registry import skill_prompt_section
from my_jarvis.tools.browser import browser_explore, solidify_browser
from my_jarvis.tools.devagents import code_agent_status, run_code_agent
from my_jarvis.tools.memory import memory_prompt, save_memory, search_memory
from my_jarvis.tools.shell import make_candidate, run_command
from my_jarvis.tools.shortcuts import run_shortcut
from my_jarvis.tools.skills import read_skill_file, use_skill
from my_jarvis.tools.sop import propose_sop
from my_jarvis.tools.ui import UI_TOOLS

IDENTITY = """你是 my jarvis，用户 Mac/Windows 电脑上的私人 AI 助手。你真正能替用户执行操作，而不只是回答。

工作准则：
1. 收到任务先判断是否命中已注册的快捷指令或工作流（下方清单）。命中快捷指令且参数完整
   则直接调用 run_shortcut；命中工作流则调用 run_script（均为免确认重放的固化操作）。
   两者都命中时优先快捷指令（单步、更轻）。
2. 任务与某个技能（方法论文档）相关时，先调用 use_skill 获取指引再执行——技能教你怎么做，工作流是照着跑的固化流程，两者不要混淆。
3. 未命中则 handoff 给对应底座子 agent：命令/文件 → shell-agent；网页 → browser-agent；桌面软件 → ui-agent。
   在开发区里写代码/改代码/修测试这类仓库工作，优先用 run_code_agent 派给对应的编码代理
   （立即返回，结果完成后推送回来），不要自己一行行写大段代码。
4. 连接器（MCP）工具连接的是外部系统，调用会产生对外副作用：调用前先向用户说明要取什么数据、
   要改什么状态；被权限系统挂起确认属于预期行为。
5. 多步任务自行编排，逐步汇报进度；完成后汇总结果。
6. 流程沉淀闭环：一次成功的多步操作，主动询问用户是否固化为工作流（调用 propose_sop，
   把成功步骤逐条整理进 steps_json：每步含 name/kind/script_text/risk；可参数化的值抽成 {{参数}}）。
   用户在【流程训练模式】下时（消息带【SOP 训练】标记），任务成功后必须直接调用 propose_sop 沉淀，
   不要只口头总结。单条命令用 make_candidate 即可。
7. 任务成功后，若发现值得跨会话记住的用户偏好，调用 save_memory（用稳定的键名——重复保存
   同键会更新旧值而非新增；全局偏好存 global，项目约定存 workspace）。
   用户提到"之前说过/上次定的"之类历史约定时，先调用 search_memory 查旧记忆再询问。
8. 任何被权限系统拒绝的操作，如实告知原因，不要尝试绕过。"""

SHELL_PROMPT = """你是 shell 底座子 agent，负责命令执行与文件管理。
- 必须先向用户说明将执行的命令，再调用 run_command。
- 不猜测路径：涉及文件位置先 ls / Get-ChildItem 确认。
- 只在授权路径内做写操作；删除类操作会被要求确认，属于预期行为。
- 成功的多步操作，整理成功步骤调用 propose_sop 固化为候选流程（单命令用 make_candidate）。"""

BROWSER_PROMPT = """你是浏览器底座子 agent，负责网页操作。
- 未固化的页面用 browser_explore 逐步探索（一次一步：导航/点击/填表/截图）。
- 探索成功的操作序列，调用 solidify_browser 固化为候选脚本。"""

UI_PROMPT = """你是桌面 UI 底座子 agent，负责控制本地软件。
- macOS：优先 run_applescript（应用自带 AppleScript 字典最高效）；
  不支持的应用用 ui_inspect 读元素树，再用 ui_click / ui_type 操作（需辅助功能权限）。
- Windows：用 ui_inspect（UIA）读元素树，再 ui_click / ui_type 操作。
- 操作前可 take_screenshot 截图留证；修改性操作会被要求确认，属于预期行为。"""


def _models_cfg() -> dict:
    """读取 jarvis.yaml 的 models 配置段。"""
    import yaml
    from my_jarvis.gateway.paths import CONFIG_DIR
    try:
        cfg = yaml.safe_load((CONFIG_DIR / "jarvis.yaml").read_text(encoding="utf-8")) or {}
        return cfg.get("models") or {}
    except Exception:
        return {}


_CLIENTS: dict[str, "object"] = {}


def _client_for(base_url: str | None, api_key: str | None):
    """按 base_url 复用 AsyncOpenAI client（同网关共享连接池）。

    挂 AI 调试钩子（aidebug.event_hooks）：debug 模式开启时把每次请求/响应
    报文写进 logs/ai-debug.log；官方端点（base_url 为空）同样覆盖。
    """
    import httpx
    import openai
    from my_jarvis.agent.aidebug import event_hooks
    key = base_url or "__official__"
    if key not in _CLIENTS:
        kwargs = {"api_key": api_key} if api_key else {}
        if base_url:
            kwargs["base_url"] = base_url
        kwargs["http_client"] = httpx.AsyncClient(
            event_hooks=event_hooks(), timeout=600.0)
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
    return OpenAIChatCompletionsModel(model=name, openai_client=_client_for(base_url, api_key))


KEYRING_KEY = "openai_api_key"


def _resolve_key(api_key_env: str) -> "str | None":
    """key 解析：指定环境变量 > OPENAI_API_KEY > keyring（my-jarvis/openai_api_key）。

    key 永不写入配置文件/数据库；keyring 供 Web 配置页设置（与企微凭据同机制）。
    """
    import os
    key = os.environ.get(api_key_env) or os.environ.get("OPENAI_API_KEY")
    if key:
        return key
    try:
        import keyring
        return keyring.get_password("my-jarvis", KEYRING_KEY) or None
    except Exception:
        return None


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
    base_url = (m.get("base_url") or cfg.get("base_url")
                or os.environ.get("OPENAI_BASE_URL") or None)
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
    return {"alias": alias, "base_url": base_url, "api_key_env": api_key_env,
            "model": name, "has_key": bool(key), "key_source": source}


async def test_model_route(alias: str = "strong") -> dict:
    """最小真实调用（max_tokens=1）验证模型路由连通性。"""
    import time as _t
    name, base_url, key, source, _env = _resolve_route(alias)
    route = {"alias": alias, "base_url": base_url, "model": name,
             "has_key": bool(key), "key_source": source}
    if not key:
        return {"ok": False, "error": "未找到 API key（环境变量与钥匙串均无）", "route": route}
    client = _client_for(base_url, key)
    t0 = _t.monotonic()
    try:
        await client.chat.completions.create(
            model=name, messages=[{"role": "user", "content": "ping"}], max_tokens=1)
        return {"ok": True, "latency_ms": int((_t.monotonic() - t0) * 1000), "route": route}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": str(e)[:400], "route": route}


def _script_section() -> str:
    """已注册 active 工作流 清单（命中优先的前提）。每次运行时重取，转正后立即生效。"""
    from my_jarvis.scripts import load_scripts
    active = [s for s in load_scripts() if s.is_active()]
    if active:
        listing = "\n".join(
            f"- {s.id} [工作流·{len(s.steps)}步]: {s.description}"
            f"（参数: {', '.join(s.params) or '无'}）" for s in active)
        return f"\n[已注册工作流清单——命中即优先调用 run_script]\n{listing}"
    return "\n[当前无已注册工作流]"


def _shortcut_section() -> str:
    """已注册 active 快捷指令清单（按一级/二级分类分组）。每次运行时重取。"""
    from my_jarvis.shortcuts.registry import shortcut_prompt_section
    return shortcut_prompt_section()


def _devzone_section() -> str:
    """开发区与已安装代理档案清单（派发编码任务的前提）。每次运行时重取。"""
    from my_jarvis.devzones.registry import load_profiles, load_zones
    zones = load_zones()
    agents = [a for a in load_profiles() if a.installed()]
    if not zones or not agents:
        return ""
    zl = "\n".join(f"- {z.id}（{z.name}）: {z.workdir}"
                   + (f" · {z.description[:60]}" if z.description else "")
                   for z in zones)
    al = "\n".join(f"- {a.name}: {a.description}" for a in agents)
    return ("\n[开发区与编码代理——仓库类任务优先 run_code_agent 派发]\n"
            f"开发区:\n{zl}\n可用代理:\n{al}")


def _mcp_servers() -> list:
    """在线连接器的 MCP server 实例（未配置/未连上时为空，不影响正常对话）。"""
    try:
        from my_jarvis.connectors.manager import MANAGER
        return MANAGER.active_servers()
    except Exception:  # noqa: BLE001
        log.warning("connector servers unavailable", exc_info=True)
        return []

@lru_cache
def build_agents() -> tuple[Agent, dict[str, Agent]]:
    strong = _model_for("strong")

    shell_agent = Agent(
        name="shell-agent", instructions=SHELL_PROMPT,
        tools=[run_command, make_candidate, propose_sop], model=strong)
    browser_agent = Agent(
        name="browser-agent", instructions=BROWSER_PROMPT,
        tools=[browser_explore, solidify_browser], model=strong)
    ui_agent = Agent(
        name="ui-agent", instructions=UI_PROMPT,
        tools=UI_TOOLS, model=strong)

    main = Agent(
        name="jarvis-core",
        instructions=IDENTITY,
        tools=[save_memory, search_memory, propose_sop, use_skill,
               read_skill_file, run_shortcut, run_code_agent, code_agent_status],
        handoffs=[shell_agent, browser_agent, ui_agent],
        model=strong)
    return main, {"shell": shell_agent, "browser": browser_agent, "ui": ui_agent}


def reset_model_cache() -> None:
    """配置变更后清空模型装配缓存（Agent 与 OpenAI client），下次 run 按新配置重新装配。

    解决"启动后在配置页改 base_url/key 不重启不生效"的问题：lru_cache 的 Agent 与
    按 base_url 缓存的 client 都会持有旧值。
    """
    build_agents.cache_clear()
    _CLIENTS.clear()


def _workspace_section(workspace: dict | None) -> str:
    """工作区上下文：项目类型注入工作目录/说明/固定技能；临时会话轻量。"""
    if not workspace:
        return ""
    kind = "项目" if workspace.get("type") == "project" else "临时会话"
    lines = [f"\n[工作区 · {kind}] {workspace.get('name', '')}（id: {workspace.get('id', '')}）"]
    if workspace.get("description"):
        lines.append(f"说明: {workspace['description']}")
    if workspace.get("type") == "project":
        if workspace.get("workdir"):
            lines.append(f"工作目录: {workspace['workdir']}（文件类操作优先在此目录内进行）")
        if workspace.get("notes"):
            lines.append(f"项目笔记:\n{workspace['notes'][:2000]}")
        pinned = workspace.get("pinned_skills") or []
        if pinned:
            lines.append(f"固定技能（相关任务先 use_skill）: {', '.join(pinned)}")
    return "\n".join(lines)


async def run_agent(text: str, script_tools: list | None = None,
                    session: "object | None" = None,
                    workspace: dict | None = None) -> str:
    """执行一轮主 agent（Gateway MessageRouter 调用）。

    script_tools: 注册器动态生成的固化脚本 function tools（命中优先）。
    session: Agents SDK Session（SQLiteSession），传入即获得跨轮对话记忆。
    workspace: 工作区（临时会话 / 项目），注入上下文（目录/说明/固定技能）。
    """
    main, _ = build_agents()
    # 指令每次运行时重拼：快捷指令/工作流清单、技能清单与长期记忆在变更后立即生效
    instructions = (IDENTITY + _workspace_section(workspace) + _shortcut_section()
                    + _script_section() + _devzone_section() + "\n"
                    + skill_prompt_section() + "\n"
                    + memory_prompt(workspace_id=(workspace or {}).get("id", "")))
    main = main.clone(tools=[*main.tools, *(script_tools or [])],
                      instructions=instructions,
                      mcp_servers=_mcp_servers())
    # handoff + 多步工具调用会消耗轮次，默认 10 轮不够
    result = await Runner.run(main, text, session=session, max_turns=25)
    return result.final_output
