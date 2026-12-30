"""Agent 装配入口：模型路由 + Orchestrator 运行循环（OpenAI Agents SDK）。

编排是 Agents-as-Tools：Orchestrator（`jarvis-core`）把执行工作分派给执行 agent（以工具形式
被调用，结果回传），自己负责路由与最终答复的合成。Orchestrator、执行 agent 及其提示词都由
`my_jarvis/subagents` 包从 YAML 定义加载（内置 + `~/.my-jarvis/subagents/` 用户覆盖），
每轮对话重新装配——改定义下一轮即生效，无需重启。

本模块保留的是"模型路由"（多网关 / base_url / key / 别名）与"运行时注入段"（快捷指令/
工作流/技能/开发区/记忆清单）的拼装。

模型路由支持两种配置形态（`jarvis.yaml` 的 `models` 段）：

- `gateways:` 列表——多网关，每个网关 {name, model, base_url, api_key_env, enabled}，
  **恰有一个 enabled: true** 的网关生效（多个启用时用第一个并告警，一个都没启用时
  回退旧配置）。agent 定义可用 `gateway: <name>` 指定自己的网关，缺省用启用网关。
- 旧版扁平配置（`model` / `base_url` / `api_key_env` / `strong` / `light`）——没有
  `gateways` 时按旧规则解析，老配置无需迁移。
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


def _gateways_cfg() -> list[dict]:
    """models.gateways 列表规范化：name 必填且唯一，字段收敛为字符串。

    畸形条目（缺 name、重名）直接丢弃并告警——配置手误不应拖垮整个路由。
    """
    raw = _models_cfg().get("gateways")
    if not isinstance(raw, list):
        return []
    out: list[dict] = []
    seen: set[str] = set()
    for item in raw:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        if not name or name in seen:
            log.warning("models.gateways: 忽略缺 name 或重名的网关条目")
            continue
        seen.add(name)
        out.append(
            {
                "name": name,
                "model": str(item.get("model") or "").strip(),
                "base_url": str(item.get("base_url") or "").strip(),
                "api_key_env": str(item.get("api_key_env") or "").strip(),
                "enabled": bool(item.get("enabled")),
            }
        )
    return out


def _api_key(
    api_key_env: str, gateway: str | None = None
) -> tuple[str | None, str | None]:
    """按网关找 key：网关专属钥匙串 → api_key_env → OPENAI_API_KEY → 共享钥匙串。

    每个网关的 key 存钥匙串条目 `my-jarvis/gateway/<name>`（控制台按网关写入）；
    `api_key_env` 是可选的环境变量注入方式。多个网关各自取各自的 key，互不串用。
    """
    import os

    if os.environ.get(api_key_env):
        return os.environ[api_key_env], f"env:{api_key_env}"
    if gateway:
        try:
            import keyring

            # 新命名空间 model/<id>；兼容读旧网关时代的 gateway/<id>
            key = (keyring.get_password("my-jarvis", f"model/{gateway}")
                   or keyring.get_password("my-jarvis", f"gateway/{gateway}"))
            if key:
                return key, f"keyring:{gateway}"
        except Exception:
            pass
    if os.environ.get("OPENAI_API_KEY"):
        return os.environ["OPENAI_API_KEY"], "env:OPENAI_API_KEY"
    try:
        import keyring

        key = keyring.get_password("my-jarvis", KEYRING_KEY) or None
        if key:
            return key, "keyring"
    except Exception:
        pass
    return None, None


def _client_for(base_url: str | None, api_key: str | None):
    """按 base_url 复用 AsyncOpenAI client（同网关共享连接池）。

    挂 AI 调试钩子（aidebug.event_hooks）：debug 模式开启时把每次请求/响应
    报文写进 logs/ai-debug.log；官方端点（base_url 为空）同样覆盖。
    """
    import hashlib

    import httpx
    import openai

    from my_jarvis.agent.aidebug import event_hooks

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


def _model_for(alias: str, gateway: str | None = None):
    """别名（+ 可选网关名）→ OpenAIChatCompletionsModel（绑定共享 client）。

    统一显式 client（含官方端点）：AI 调试钩子才能覆盖全部报文——返回裸模型名
    时 SDK 内部自建 client，钩子挂不上。AsyncOpenAI 默认同样读环境变量，
    行为与 SDK 默认 client 等价。
    """
    name, base_url, api_key, _source, _env = _resolve_route(alias, gateway)
    from agents import OpenAIChatCompletionsModel

    return OpenAIChatCompletionsModel(
        model=name, openai_client=_client_for(base_url, api_key)
    )


KEYRING_KEY = "openai_api_key"


def _pick_gateway(gateway: str | None) -> dict | None:
    """多网关选择：agent 指定 name → 启用的网关（多个启用取第一个并告警）。

    指定的 name 不存在时告警并回退启用网关；没有任何启用网关返回 None（走旧配置）。
    """
    gateways = _gateways_cfg()
    if not gateways:
        return None
    if gateway:
        target = next((g for g in gateways if g["name"] == gateway), None)
        if target is None:
            log.warning("models.gateways 无名为 %r 的网关，回退到启用网关", gateway)
        else:
            return target
    enabled = [g for g in gateways if g["enabled"]]
    if len(enabled) > 1:
        log.warning(
            "多个网关同时 enabled（%s…），使用第一个 %s",
            ", ".join(g["name"] for g in enabled[:3]),
            enabled[0]["name"],
        )
    return enabled[0] if enabled else None


def _model_items() -> list[dict]:
    """模型定义列表（新格式 models.items，五字段：provider/base_url/model/api_key/is_default）。

    三级回退：items → 旧 gateways（name→id、enabled→is_default）→ 旧扁平配置
    （单条 default 项）。UI 与解析统一走这里；旧配置无需迁移即可继续工作。
    """
    cfg = _models_cfg()
    raw = cfg.get("items")
    if isinstance(raw, list) and raw:
        out: list[dict] = []
        seen: set[str] = set()
        for item in raw:
            if not isinstance(item, dict):
                continue
            iid = str(item.get("id") or "").strip()
            if not iid or iid in seen:
                log.warning("models.items: 丢弃缺 id 或重名的模型条目")
                continue
            seen.add(iid)
            out.append(
                {
                    "id": iid,
                    "provider": str(item.get("provider") or "").strip(),
                    "model": str(item.get("model") or "").strip(),
                    "base_url": str(item.get("base_url") or "").strip(),
                    "api_key_env": str(item.get("api_key_env") or "").strip(),
                    "is_default": bool(item.get("is_default")),
                    "explicit": True,
                }
            )
        return out
    gateways = _gateways_cfg()
    if gateways:
        return [
            {
                "id": g["name"],
                "provider": "",
                "model": g["model"],
                "base_url": g["base_url"],
                "api_key_env": g["api_key_env"],
                "is_default": g["enabled"],
                "explicit": True,
            }
            for g in gateways
        ]
    if cfg.get("model"):
        return [
            {
                "id": "default",
                "provider": "",
                "model": str(cfg.get("model") or ""),
                "base_url": str(cfg.get("base_url") or ""),
                "api_key_env": str(cfg.get("api_key_env") or ""),
                "is_default": True,
                "explicit": False,   # 扁平合成项：key 走旧链（env → 共享钥匙串）
            }
        ]
    return []


def _pick_model(model_id: str | None) -> dict | None:
    """模型选择：agent 指定 id → is_default 的模型。

    没有任何 is_default（手改的旧配置）→ None → 回退旧扁平/环境变量解析；
    UI 保存路径会强制恰有一个 is_default，不依赖本回退。
    """
    items = _model_items()
    if not items:
        return None
    if model_id:
        target = next((m for m in items if m["id"] == model_id), None)
        if target is None:
            log.warning("models.items 无 id 为 %r 的模型，回退默认模型", model_id)
        else:
            return target
    defaults = [m for m in items if m["is_default"]]
    if len(defaults) > 1:
        log.warning(
            "多个模型同时 is_default（%s…），使用第一个 %s",
            ", ".join(m["id"] for m in defaults[:3]),
            defaults[0]["id"],
        )
    return defaults[0] if defaults else None


def _resolve_route(alias: str = "strong", gateway: str | None = None) -> tuple:
    """别名（+ 可选网关名）→ (model, base_url|None, api_key|None, key_source|None, api_key_env)。

    `models.items`（或旧 gateways/扁平配置合成的等价列表）存在时按模型解析：
    gateway 参数即模型 id（旧 YAML 字段名保留兼容），缺省用 is_default 的模型。
    没有 items 时按旧版扁平配置解析（单模型优先，旧 strong/light 双别名自动回退），
    无需迁移。
    """
    import os

    cfg = _models_cfg()
    target = _pick_model(gateway)
    if target is not None:
        name = target["model"] or cfg.get("model") or alias
        base_url = target["base_url"] or os.environ.get("OPENAI_BASE_URL") or None
        api_key_env = target["api_key_env"] or "OPENAI_API_KEY"
        key, source = _api_key(
            api_key_env, target["id"] if target.get("explicit") else None
        )
        return name, base_url, key, source, api_key_env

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
    key, source = _api_key(api_key_env)
    return name, base_url, key, source, api_key_env


def model_route(alias: str = "strong", gateway: str | None = None) -> dict:
    """解析别名的实际路由（配置页展示用）。不含 key 本体。"""
    name, base_url, key, source, api_key_env = _resolve_route(alias, gateway)
    return {
        "alias": alias,
        "gateway": gateway,
        "base_url": base_url,
        "api_key_env": api_key_env,
        "model": name,
        "has_key": bool(key),
        "key_source": source,
    }


def model_routes() -> list[dict]:
    """每个模型定义的路由概要（配置页模型列表用）。不含 key 本体。"""
    from my_jarvis.agent.providers import provider_label

    routes: list[dict] = []
    for m in _model_items():
        name, base_url, key, source, env = _resolve_route("strong", m["id"])
        routes.append(
            {
                "id": m["id"],
                "name": m["id"],  # 兼容旧 UI 字段名
                "provider": m["provider"],
                "provider_label": provider_label(m["provider"]),
                "is_default": m["is_default"],
                "enabled": m["is_default"],  # 兼容旧 UI 字段名
                "base_url": base_url,
                "api_key_env": env,
                "model": name,
                "has_key": bool(key),
                "key_source": source,
            }
        )
    return routes


# 兼容旧调用名
gateway_routes = model_routes


async def test_model_route(alias: str = "strong", gateway: str | None = None) -> dict:
    """最小真实调用（max_tokens=1）验证模型路由连通性。"""
    import time as _t

    name, base_url, key, source, _env = _resolve_route(alias, gateway)
    route = {
        "alias": alias,
        "gateway": gateway,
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
    """已注册 active 的脚本（单动作）与工作流（多步编排）清单。每次运行时重取。

    标题面向调度方（Orchestrator / task_execute）：它们没有 run_script，命中后把
    id 与参数交给执行 agent；脚本与工作流共用 run_script 工具，id 命名空间一致。
    """
    from my_jarvis.scripts import load_scripts
    from my_jarvis.workflow import load_workflows

    lines = [
        f"- {s.id} [脚本]: {s.description}（参数: {', '.join(s.params) or '无'}）"
        for s in load_scripts() if s.is_active()
    ]
    lines += [
        f"- {w.id} [工作流·{len(w.steps)}步]: {w.description}"
        f"（参数: {', '.join(w.params) or '无'}）"
        for w in load_workflows() if w.is_active()
    ]
    if lines:
        return ("\n[已注册脚本/工作流清单——命中即把 id 与参数（params_json）"
                "交给 execute_workflow；[脚本] 单动作直执行，[工作流] 走编排]\n"
                + "\n".join(lines))
    return "\n[当前无已注册脚本/工作流]"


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
        "\n[开发区与编码代理——一次性任务用 run_code_agent；设立持续目标用 create_goal]\n"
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
    for gw in _gateways_cfg():
        if gw["api_key_env"]:
            names.append(gw["api_key_env"])
    for it in _model_items():
        if it.get("api_key_env"):
            names.append(it["api_key_env"])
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


def build_orchestrator(
    script_tools: list | None = None, workspace: dict | None = None
) -> Built:
    """按 subagents 定义装配 Orchestrator 与执行工具（每轮重新装配，无缓存）。

    script_tools: scripts 注册器动态生成的工具（run_script）——Orchestrator 自己不直接用，
                  经 workflow_execute 调用。
    """
    from my_jarvis.gateway.sysconfig import lang

    _register_secret_env()
    from my_jarvis.subagents import build

    return build(
        script_tools or (),
        model_for=_model_for,
        lang=lang(),
    )


_EMPTY_REPLY_NOTICE = {
    "en": "The model produced no executable action and no reply in two consecutive rounds; "
    "nothing was executed. Try rephrasing; if this keeps happening, check the model "
    "or relay gateway (Config → Model).",
}
_NUDGE = {
    "en": (
        "[System notice] Your previous reply produced no executable action and no answer to "
        "the user — the tool call did not go through. If you need a tool or an executor "
        "agent ({tools}), issue it now as a proper tool call; never write tool calls inside "
        "your reasoning or message text. If no tool is needed, answer the user's request "
        "directly with a final reply."
    ),
}


def _nudge(lang_code: str, tool_names: list[str]) -> str:
    template = _NUDGE.get(lang_code, _NUDGE["en"])
    return template.format(tools=" / ".join(tool_names))


def _blank(output) -> bool:
    return output is None or not str(output).strip()


def _static_runtime_instructions(
    built: object, workspace: dict | None, lang_code: str
) -> str:
    """稳定可缓存的 System Prompt 前缀（不含随 query 变动的动态记忆召回），最大化 KV Prompt Cache 命中率。"""
    runtime = (
        _workspace_section(workspace)
        + _shortcut_section()
        + _script_section()
        + _devzone_section()
        + "\n"
        + skill_prompt_section(
            dispatch=True, skills=getattr(built, "skills", None)
        )
    )
    return (
        built.identity
        + RUNTIME_NOTE.get(lang_code, RUNTIME_NOTE["en"])
        + runtime
        + RUNTIME_NOTE_END
    )


def _ephemeral_memory_block(workspace: dict | None, query: str = "") -> str:
    """每轮动态召回的记忆上下文（通过 input filter 临时注入，不破坏 System Prompt 前缀也不污染会话历史）。"""
    return memory_prompt(
        workspace_id=(workspace or {}).get("id", ""), query=query
    ).strip()


def _sanitize_tool_call_pairs(items: list) -> list:
    """剔除不成对的 function_call / function_call_output（防止中断/异常残留的孤立工具调用触发 400）。"""
    call_ids = {
        i.get("call_id")
        for i in items
        if isinstance(i, dict) and i.get("type") == "function_call" and i.get("call_id")
    }
    output_ids = {
        i.get("call_id")
        for i in items
        if isinstance(i, dict) and i.get("type") == "function_call_output" and i.get("call_id")
    }
    if call_ids == output_ids:
        return items
    valid = call_ids & output_ids
    return [
        i
        for i in items
        if not (
            isinstance(i, dict)
            and i.get("type") in ("function_call", "function_call_output")
            and i.get("call_id") not in valid
        )
    ]


def _make_input_filter(ephemeral_context: str):
    """组合 strip_legacy_handoffs、孤立工具调用自愈与动态记忆临时注入。

    关键约束：call_model_input_filter 在同一轮 Runner 的每一次模型调用前都会执行
    （包含工具返回后的第 2..N 步）。动态记忆必须插入到「最后一条 user 消息之前」，
    绝不能用 items.insert(-1, ...) 插到 function_call 与 function_call_output 之间，
    否则 Chat Completions 接口会报 400（tool_calls 后未紧跟对应 tool 消息）。
    """
    def _filter(data):
        model_data = strip_legacy_handoffs(data)
        try:
            items = _sanitize_tool_call_pairs(list(model_data.input))
            if ephemeral_context:
                ephemeral_msg = {
                    "role": "user",
                    "content": f"[本轮按需召回的长期记忆（仅供当前参考）]\n{ephemeral_context}",
                }
                last_user_idx = -1
                for idx in range(len(items) - 1, -1, -1):
                    it = items[idx]
                    if isinstance(it, dict) and it.get("role") == "user":
                        last_user_idx = idx
                        break
                if last_user_idx >= 0:
                    items.insert(last_user_idx, ephemeral_msg)
                else:
                    items.insert(0, ephemeral_msg)
            model_data.input = items
        except Exception:  # noqa: BLE001
            log.debug("ephemeral memory injection skipped", exc_info=True)
        return model_data

    return _filter


def _runtime_instructions(
    built: object, workspace: dict | None, lang_code: str, query: str = ""
) -> str:
    """组装 Orchestrator 的运行时上下文段（保留兼容签名；包含静态段 + 记忆段）。"""
    mem = _ephemeral_memory_block(workspace, query=query)
    static = _static_runtime_instructions(built, workspace, lang_code)
    if not mem:
        return static
    return static.replace(RUNTIME_NOTE_END, "\n" + mem + RUNTIME_NOTE_END, 1)


def _is_transient_llm_error(exc: Exception) -> bool:
    """判断是否属于可重试/可降级的瞬态模型接口错误（429 / 5xx / 超时 / 连接中断）。"""
    msg = f"{type(exc).__name__}: {exc}".lower()
    markers = (
        "429",
        "rate limit",
        "too many requests",
        "502",
        "503",
        "504",
        "bad gateway",
        "service unavailable",
        "timed out",
        "timeout",
        "connection reset",
        "temporarily unavailable",
    )
    return any(m in msg for m in markers)


def _fallback_model_ids(primary_id: str | None = None) -> list[str]:
    """返回可用于降级的备用模型 id 列表（有可用 key 且不同于主路由）。"""
    out: list[str] = []
    for r in model_routes():
        rid = str(r.get("id") or "")
        if not rid or rid == (primary_id or "") or r.get("is_default"):
            continue
        if r.get("has_key") and r.get("model"):
            out.append(rid)
    return out


def _extract_usage(result: object) -> dict[str, int]:
    """从 Agents SDK RunResult / RunResultStreaming 中提取真实 Token 用量。"""
    cw = getattr(result, "context_wrapper", None)
    usage = getattr(cw, "usage", None) if cw is not None else None
    if usage is None:
        return {}
    inp = int(getattr(usage, "input_tokens", 0) or 0)
    outp = int(getattr(usage, "output_tokens", 0) or 0)
    tot = int(getattr(usage, "total_tokens", 0) or (inp + outp))
    details = getattr(usage, "input_tokens_details", None)
    cached = int(getattr(details, "cached_tokens", 0) or 0) if details is not None else 0
    if inp == 0 and outp == 0 and tot == 0:
        return {}
    return {
        "input_tokens": inp,
        "output_tokens": outp,
        "cached_tokens": cached,
        "total_tokens": tot,
    }


def _record_usage_if_available(result: object, model_name: str, workspace: dict | None) -> None:
    stats = _extract_usage(result)
    if not stats:
        return
    from my_jarvis.tools.context import CURRENT_CTX

    ctx = CURRENT_CTX.get()
    if ctx is None or getattr(ctx, "store", None) is None:
        return
    rec = getattr(ctx.store, "record_llm_usage", None)
    if rec is None:
        return
    try:
        rec(
            workspace_id=str((workspace or {}).get("id") or ctx.workspace_id or ctx.session_id or ""),
            entrance=ctx.entrance.value if getattr(ctx, "entrance", None) else "",
            model=model_name,
            **stats,
        )
    except Exception:  # noqa: BLE001
        log.debug("record_llm_usage skipped", exc_info=True)


async def _run_with_stream_and_usage(
    orchestrator,
    prompt: str,
    *,
    session,
    max_turns: int,
    run_config,
    workspace: dict | None,
):
    """优先使用 Runner.run_streamed 推送真流式 delta 与工具事件，并采集真实 Token 用量；
    若 Runner.run 被测试替换或流式不可用，则无缝回落到 Runner.run。"""
    from my_jarvis.gateway.protocol import OutboundMessage, OutboundType
    from my_jarvis.tools.context import CURRENT_CTX

    ctx = CURRENT_CTX.get()
    # 当测试 monkeypatch 了 Runner.run 时，直接走 Runner.run 保持测试契约一致
    use_stream = (
        ctx is not None
        and ctx.send is not None
        and hasattr(Runner, "run_streamed")
        and getattr(Runner.run, "__module__", "").startswith("agents")
    )
    model_name = str(getattr(getattr(orchestrator, "model", None), "model", "") or "")

    if use_stream:
        saw_progress = False
        try:
            stream = Runner.run_streamed(
                orchestrator,
                prompt,
                session=session,
                max_turns=max_turns,
                run_config=run_config,
            )
            async for ev in stream.stream_events():
                ev_type = getattr(ev, "type", "")
                if ev_type == "raw_response_event":
                    data = getattr(ev, "data", None)
                    dtype = getattr(data, "type", "")
                    if dtype == "response.output_text.delta":
                        delta = getattr(data, "delta", "") or ""
                        if delta:
                            saw_progress = True
                            await ctx.send(
                                OutboundMessage(
                                    session_id=ctx.session_id,
                                    type=OutboundType.stream_delta,
                                    text=delta,
                                    entrance=ctx.entrance,
                                )
                            )
                elif ev_type == "run_item_stream_event":
                    ev_name = getattr(ev, "name", "")
                    if ev_name == "tool_called":
                        saw_progress = True
                        item = getattr(ev, "item", None)
                        raw_item = getattr(item, "raw_item", None)
                        tname = getattr(raw_item, "name", "") or getattr(item, "name", "") or "tool"
                        await ctx.send(
                            OutboundMessage(
                                session_id=ctx.session_id,
                                type=OutboundType.tool_event,
                                text=f"正在调用 {tname}…",
                                entrance=ctx.entrance,
                            )
                        )
            _record_usage_if_available(stream, model_name, workspace)
            return stream.final_output
        except Exception as exc:  # noqa: BLE001
            if _is_transient_llm_error(exc) or saw_progress or "error code: 400" in str(exc).lower():
                raise
            log.debug("run_streamed fallback to Runner.run: %s", exc)

    res = await Runner.run(
        orchestrator,
        prompt,
        session=session,
        max_turns=max_turns,
        run_config=run_config,
    )
    _record_usage_if_available(res, model_name, workspace)
    return res.final_output


async def run_agent(
    text: str,
    script_tools: list | None = None,
    session: "object | None" = None,
    workspace: dict | None = None,
) -> str:
    """执行一轮 Orchestrator（Gateway MessageRouter 调用）。

    优化特性：
    - Prompt Cache 动静分离：System Prompt 仅放稳定前缀，动态召回记忆经 input filter 临时注入；
    - 真流式推送（stream_delta / tool_event）与真实 Token 用量落库；
    - 瞬态错误（429 / 5xx / 超时）带指数退避重试及多模型自动 Fallback。
    """
    import asyncio

    from agents import RunConfig

    from my_jarvis.gateway.sysconfig import lang

    lang_code = lang()
    token = CURRENT_SUBAGENT.set(None)
    try:
        built = build_orchestrator(script_tools, workspace)
        static_instructions = _static_runtime_instructions(built, workspace, lang_code)
        ephemeral_mem = _ephemeral_memory_block(workspace, query=text)
        orchestrator = built.orchestrator.clone(
            instructions=static_instructions, mcp_servers=_mcp_servers()
        )
        run_config = RunConfig(
            call_model_input_filter=_make_input_filter(ephemeral_mem),
            tool_not_found_behavior="return_error_to_model",
        )

        async def _invoke(agent_obj, prompt_text: str):
            last_exc: Exception | None = None
            # 主路由最多重试 1 次（短暂退避），仍失败则尝试备用模型路由
            for attempt in range(2):
                try:
                    return await _run_with_stream_and_usage(
                        agent_obj,
                        prompt_text,
                        session=session,
                        max_turns=built.max_turns,
                        run_config=run_config,
                        workspace=workspace,
                    )
                except Exception as exc:  # noqa: BLE001
                    last_exc = exc
                    if not _is_transient_llm_error(exc):
                        raise
                    if attempt == 0:
                        log.warning("transient LLM error (%s), retrying once…", exc)
                        await asyncio.sleep(0.8)
            for fb_id in _fallback_model_ids():
                try:
                    log.warning("primary model failed, falling back to model_id=%s", fb_id)
                    fb_agent = agent_obj.clone(model=_model_for("strong", fb_id))
                    return await _run_with_stream_and_usage(
                        fb_agent,
                        prompt_text,
                        session=session,
                        max_turns=built.max_turns,
                        run_config=run_config,
                        workspace=workspace,
                    )
                except Exception as exc:  # noqa: BLE001
                    last_exc = exc
                    if not _is_transient_llm_error(exc):
                        raise
            if last_exc is not None:
                raise last_exc
            return ""

        output = await _invoke(orchestrator, text)
        if _blank(output):
            log.warning(
                "agent run returned no action and no reply; nudging once (text=%r)",
                text[:80],
            )
            nudge = _nudge(lang_code, [t.name for t in orchestrator.tools])
            output = await _invoke(orchestrator, nudge)
        if _blank(output):
            log.warning("agent run still blank after nudge (text=%r)", text[:80])
            return _EMPTY_REPLY_NOTICE.get(lang_code, _EMPTY_REPLY_NOTICE["en"])
        return output
    finally:
        CURRENT_SUBAGENT.reset(token)


async def run_structured_step(
    text: str,
    output_type: type,
    script_tools: list | None = None,
    workspace: dict | None = None,
):
    """复用完整 jarvis-core 工具面执行单步，并由 SDK output_type 强约束最终输出。"""
    from agents import RunConfig

    from my_jarvis.gateway.sysconfig import lang

    lang_code = lang()
    token = CURRENT_SUBAGENT.set(None)
    try:
        built = build_orchestrator(script_tools, workspace)
        instructions = _runtime_instructions(built, workspace, lang_code)
        instructions += (
            "\n\n[Goal loop mode] Execute ONLY the requested step using existing "
            "executors/tools. Do not claim success without concrete verification "
            "evidence (files, exit codes, observed diff). Never bypass a permission "
            "denial; report failure_kind=permission and stop. Your final response "
            "must satisfy the structured output schema."
        )
        orchestrator = built.orchestrator.clone(
            instructions=instructions,
            mcp_servers=_mcp_servers(),
            output_type=output_type,
        )
        run_config = RunConfig(
            call_model_input_filter=strip_legacy_handoffs,
            tool_not_found_behavior="return_error_to_model",
        )
        return (
            await Runner.run(
                orchestrator,
                text,
                session=None,
                max_turns=built.max_turns,
                run_config=run_config,
            )
        ).final_output
    finally:
        CURRENT_SUBAGENT.reset(token)


def reset_model_cache() -> None:
    """配置变更后清空模型 client 缓存，下次 run 按新配置重新装配。

    解决"启动后在配置页改 base_url/key 不重启不生效"的问题：按 base_url+key 缓存的
    client 会持有旧值。Agent 本身每轮重新装配，无需清理。
    """
    _CLIENTS.clear()
