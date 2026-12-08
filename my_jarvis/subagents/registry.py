"""子 agent 注册器：加载定义（内置目录 + 用户目录）并装配成 Orchestrator 与执行工具。

编排模式是 Agents-as-Tools（Manager 模式）：Orchestrator 始终掌控流程，执行 agent 以工具
形式被调用，结果回传给 Orchestrator 合成。执行 agent 里的工具调用照常经过权限闸口
（`tools/context.py::guard`），确认 / 拒绝 / 审计与之前完全一致。

装配没有缓存：`run_agent` 每轮调用 `core.build_orchestrator` → 这里的 `build()`，
所以改 YAML 定义下一轮对话即生效，也不存在"共享 Agent 被并发 run 改 tools"的问题。
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from agents import Agent, ItemHelpers, MaxTurnsExceeded, ModelBehaviorError
from agents.run_config import CallModelData

from my_jarvis.platform import current_platform
from my_jarvis.subagents.catalog import resolve_tools
from my_jarvis.subagents.definition import (
    DEFAULT_MODEL,
    KIND_EXECUTOR,
    KIND_ORCHESTRATOR,
    RUNTIME_NOTE,
    RUNTIME_NOTE_END,
    UNTRUSTED,
    DefError,
    SubAgentDef,
    deep_merge,
    parse_def,
    pick_lang,
)
from my_jarvis.tools.context import CURRENT_SUBAGENT

log = logging.getLogger("jarvis.subagents")

BUILTIN_DIR = Path(__file__).parent / "builtin"
SHARED_FILE = "_shared.yaml"
OUTPUT_LIMIT = 6000  # 执行 agent 结果回传给 Orchestrator 的字符上限
LEGACY_HANDOFF_PREFIX = "transfer_to_"  # 旧版 handoff 工具名前缀（历史会话里仍有）

# 执行 agent 看不到对话历史；声明了 `runtime:` 的定义在这里拿到运行时清单，
# 文案与 Orchestrator 的运行时注入段同一份（definition.RUNTIME_NOTE）。

_LAST_ERRORS: dict[str, str] = {}  # 只在错误集合变化时打一次 warning


# ── 加载 ──


@dataclass
class SubAgentSet:
    defs: list[SubAgentDef]
    errors: dict[str, str] = field(default_factory=dict)  # "<source>:<file>" → 原因
    snippets: dict[str, dict[str, str]] = field(default_factory=dict)
    cyclic: set[str] = field(default_factory=set)  # subagents 互相引用成环的定义

    def get(self, name: str) -> SubAgentDef | None:
        return next((d for d in self.defs if d.name == name), None)

    def orchestrator(self) -> SubAgentDef | None:
        return next((d for d in self.defs if d.kind == KIND_ORCHESTRATOR), None)

    def executors(self) -> list[SubAgentDef]:
        return [d for d in self.defs if d.kind == KIND_EXECUTOR]


def _read_yaml(path: Path) -> dict:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise DefError("顶层须为映射")
    return data


def _collect(
    dir_path: Path,
    source: str,
    errors: dict[str, str],
    partial_ok: set[str] | None = None,
) -> dict[str, tuple[dict, Path]]:
    """目录下每个 *.yaml：{name: (原始数据, 路径)}。

    `name` 缺省时：文件名等于某个已知定义名（partial_ok）→ 视为只写要覆盖字段的覆盖文件，
    name 取文件名；否则记入 errors、跳过。
    """
    out: dict[str, tuple[dict, Path]] = {}
    if not dir_path.is_dir():
        return out
    for path in sorted(dir_path.glob("*.yaml")):
        if path.name.startswith("_"):  # _shared.yaml 等辅助文件另行处理
            continue
        try:
            data = _read_yaml(path)
            name = data.get("name")
            if not isinstance(name, str) or not name:
                if path.stem in (partial_ok or set()):
                    data = {"name": path.stem, **data}
                    name = path.stem
                else:
                    raise DefError("缺少 name（新定义必须写 name）")
        except Exception as e:  # noqa: BLE001  # YAML 语法错等：记错误、跳过该文件
            errors[f"{source}:{path.name}"] = f"{type(e).__name__}: {str(e)[:200]}"
            continue
        out[name] = (data, path)
    return out


def _load_snippets(
    dir_path: Path, source: str, errors: dict[str, str]
) -> dict[str, dict[str, str]]:
    path = dir_path / SHARED_FILE
    if not path.is_file():
        return {}
    try:
        raw = _read_yaml(path).get("snippets") or {}
        if not isinstance(raw, dict) or not all(
            isinstance(v, dict) and all(isinstance(s, str) for s in v.values())
            for v in raw.values()
        ):
            raise DefError("snippets 须为 {片段名: {语言: 文案}}")
        return raw
    except Exception as e:  # noqa: BLE001
        errors[f"{source}:{path.name}"] = f"{type(e).__name__}: {str(e)[:200]}"
        return {}


def _find_cycles(defs: list[SubAgentDef]) -> set[str]:
    """subagents 引用成环的定义名（DFS 染色）。

    只有执行 agent 的引用参与成环判定：执行 agent 指回 Orchestrator 的引用不是环
    （它按"引用了非 executor"单独报告），别把照常装配的 Orchestrator 也算成环。
    """
    by_name = {d.name: d for d in defs}
    color: dict[str, int] = {}  # 0 未访问 / 1 栈中 / 2 完成
    cyclic: set[str] = set()

    def visit(name: str, stack: list[str]) -> None:
        color[name] = 1
        stack.append(name)
        if by_name[name].kind == KIND_EXECUTOR:  # Orchestrator 的引用不从它继续走
            for ref in by_name[name].subagents:
                if ref not in by_name:
                    continue  # 引用不存在：装配时丢弃并告警，不算环
                state = color.get(ref, 0)
                if state == 1:
                    cyclic.update(stack[stack.index(ref) :])
                elif state == 0:
                    visit(ref, stack)
        stack.pop()
        color[name] = 2

    for name in by_name:
        if color.get(name, 0) == 0:
            visit(name, [])
    return cyclic


def _dedupe(defs: list[SubAgentDef]) -> tuple[list[SubAgentDef], list[tuple[str, str]]]:
    """Orchestrator 只留第一个；tool_name 重名的后到者剔除。"""
    out: list[SubAgentDef] = []
    dupes: list[tuple[str, str]] = []
    tool_names: set[str] = set()
    seen_orchestrator = False
    for d in defs:
        if d.kind == KIND_ORCHESTRATOR:
            if seen_orchestrator:
                dupes.append((d.name, "只允许一个 orchestrator 定义"))
                continue
            seen_orchestrator = True
        if d.tool_name and d.tool_name in tool_names:
            dupes.append((d.name, f"tool_name 与其它定义重名: {d.tool_name}"))
            continue
        tool_names.add(d.tool_name)
        out.append(d)
    return out, dupes


def load(lang: str | None = None) -> SubAgentSet:
    """读取内置与用户目录，返回定义集合与错误。

    用户目录里与内置同名的文件对内置定义做深合并覆盖；合并后不合法时回退到内置原定义，
    错误照样报告。每轮对话调用一次（几个小 YAML，无需缓存）。
    """
    import my_jarvis.gateway.paths as paths

    errors: dict[str, str] = {}
    snippets = _load_snippets(BUILTIN_DIR, "builtin", errors)
    snippets.update(_load_snippets(paths.SUBAGENTS_DIR, "user", errors))
    builtin = _collect(BUILTIN_DIR, "builtin", errors)
    user = _collect(paths.SUBAGENTS_DIR, "user", errors, partial_ok=set(builtin))

    candidates: list[tuple[dict, Path, str]] = []
    for name, (data, path) in builtin.items():
        override = user.get(name)
        if override:
            try:
                candidates.append((deep_merge(data, override[0]), override[1], "user"))
            except Exception as e:  # noqa: BLE001
                errors[f"user:{override[1].name}"] = (
                    f"{type(e).__name__}: {str(e)[:200]}"
                )
                candidates.append((data, path, "builtin"))
        else:
            candidates.append((data, path, "builtin"))
    candidates.extend(
        (data, path, "user")
        for name, (data, path) in user.items()
        if name not in builtin
    )

    defs: list[SubAgentDef] = []
    for data, path, source in candidates:
        overridden_builtin = source == "user" and data.get("name") in builtin
        try:
            defs.append(parse_def(data, source=source, path=path, lang_hint=lang))
        except Exception as e:  # noqa: BLE001  # parse_def 之外也可能炸（畸形类型等）：记错误、跳过
            reason = (
                str(e)
                if isinstance(e, DefError)
                else f"{type(e).__name__}: {str(e)[:200]}"
            )
            if not overridden_builtin:
                errors[f"{source}:{path.name}"] = reason
                continue
            # 用户覆盖把内置定义改坏了：回退到内置原定义，错误照样报告
            original, original_path = builtin[data["name"]]
            try:
                defs.append(
                    parse_def(
                        original, source="builtin", path=original_path, lang_hint=lang
                    )
                )
            except Exception:  # noqa: BLE001, S112  # 内置定义本身也坏：没有可用回退
                continue
            errors[f"{source}:{path.name}"] = (
                f"用户覆盖不合法，已回退内置定义 — {reason}"
            )

    defs, dupes = _dedupe(defs)
    for name, why in dupes:
        errors[f"user:{name}"] = why
    result = SubAgentSet(defs=defs, errors=errors, snippets=snippets)
    result.cyclic = _find_cycles(defs)
    for name in sorted(result.cyclic):
        errors[f"definition:{name}"] = "subagents 引用成环，装配时跳过"
    # subagents 只能引用存在的 executor 定义：引用不存在的名字（拼错、被剔除、指向
    # orchestrator）在装配时会被忽略，这里报告出来，否则用户只看到"工具没出现"
    executor_names = {d.name for d in defs if d.kind == KIND_EXECUTOR}
    for d in defs:
        unknown = [r for r in d.subagents if r not in executor_names]
        if unknown and f"definition:{d.name}" not in errors:
            # 已有成环等诊断时不覆盖（保留最先、更具体的那条）
            errors[f"definition:{d.name}"] = (
                f"subagents 引用了不存在或非 executor 的定义: {', '.join(unknown)}"
                "（装配时忽略该引用）"
            )
    if errors != _LAST_ERRORS:  # 同一组错误只告警一次（每轮都会 load）
        for key, why in errors.items():
            log.warning("subagent definition skipped/ignored: %s — %s", key, why)
        if not errors:
            log.info("subagent definitions all valid")
    _LAST_ERRORS.clear()
    _LAST_ERRORS.update(errors)
    return result


# ── 装配 ──


@dataclass
class Built:
    orchestrator: Agent
    executor_tools: dict[str, Any]  # 定义名 → 执行工具（FunctionTool）
    max_turns: int
    identity: str  # Orchestrator 的静态提示词（run_agent 每轮重拼时用）
    skipped: dict[str, str] = field(default_factory=dict)  # 定义名 → 未装配的原因
    warnings: list[str] = field(default_factory=list)


def instructions_for(
    defn: SubAgentDef,
    agents: SubAgentSet,
    lang: str | None,
    warnings: list[str] | None = None,
    runtime_for: Callable[[str], str] | None = None,
) -> str:
    """instructions + snippets + 不可信内容声明 +（声明了 `runtime:` 的）运行时清单。

    不可信内容声明每个 agent 都带（含用户自定义的）。
    """
    parts = [defn.instructions_for(lang)]
    for name in defn.snippets:
        snippet = agents.snippets.get(name)
        if snippet is None:
            if warnings is not None:
                warnings.append(f"{defn.name}: 未知 snippet {name}")
            continue
        parts.append(pick_lang(snippet, lang))
    parts.append(pick_lang(UNTRUSTED, lang))
    if defn.runtime and runtime_for:
        sections = "".join(runtime_for(section) for section in defn.runtime)
        if sections.strip():
            parts.append(pick_lang(RUNTIME_NOTE, lang) + sections + RUNTIME_NOTE_END)
    return "\n".join(parts)


def _model_settings_kw(settings: dict[str, Any]) -> dict[str, Any]:
    """定义里的 model_settings（目前只有 parallel_tool_calls）；没写就不覆盖 SDK 默认值。"""
    return {"model_settings": dict(settings)} if settings else {}


def _restore_subagent(name: str) -> None:
    """嵌套 run 结束：把标签恢复成外层（多层嵌套时，如 task_execute › shortcuts_execute）。"""
    current = CURRENT_SUBAGENT.get() or ""
    if current == name:
        CURRENT_SUBAGENT.set(None)
    elif current.endswith(">" + name):
        CURRENT_SUBAGENT.set(current[: -len(name) - 1])


def _input_builder(defn: SubAgentDef):
    """执行工具的入参 → 子 agent 的任务文本。

    这里同时设置 `CURRENT_SUBAGENT`（标签形如 `外层>本 agent`）：input_builder 在嵌套 run
    的任务内执行，之后嵌套 run 里的工具调用与模型调用都读得到它——审计 / 调试日志据此标注
    "这条调用由哪个子 agent 发起"。RunHooks 里设置的 contextvar 对嵌套工具不可见，所以不用钩子。
    """

    def build(options: dict) -> str:
        parent = CURRENT_SUBAGENT.get()
        CURRENT_SUBAGENT.set(f"{parent}>{defn.name}" if parent else defn.name)
        params = options.get("params") or {}
        # 派发方是调度中心，也可能是另一个执行 agent（如 task_execute › shortcuts_execute）
        lines = [
            f"【{defn.title}】任务（由上级 agent 派发；完成后把结果返回给调用方）："
        ]
        for spec in defn.inputs:
            value = params.get(spec["name"])
            if value in (None, ""):
                continue
            lines.append(f"- {spec['name']}: {value}")
        return "\n".join(lines)

    return build


def _result_text(run_result: Any) -> str:
    """子 agent 的最终文本；为空时退到最后一条非空消息 / 工具输出（与 SDK 默认回退一致）。"""
    final = run_result.final_output
    if isinstance(final, str) and final.strip():
        return final
    for item in reversed(getattr(run_result, "new_items", []) or []):
        kind = type(item).__name__
        if kind == "MessageOutputItem":
            # 文本在 raw_item.content 的列表里（item 本身没有 .content 属性）
            text = ItemHelpers.text_message_output(item)
        elif kind == "ToolCallOutputItem":
            text = getattr(item, "output", "")
            if not isinstance(text, str):
                continue
        else:
            continue
        if text.strip():
            return text
    return final if isinstance(final, str) else ""


def _output_extractor(defn: SubAgentDef):
    async def extract(run_result: Any) -> str:
        try:
            text = _result_text(run_result)
        finally:
            _restore_subagent(defn.name)  # 嵌套 run 结束：之后的调用不再归属于它
        if len(text) > OUTPUT_LIMIT:
            return (
                text[:OUTPUT_LIMIT]
                + f"\n…[结果过长，已截断，省略 {len(text) - OUTPUT_LIMIT} 字符]"
            )
        return text

    return extract


def _failure_fn(defn: SubAgentDef):
    """嵌套 run 失败 → 回给 Orchestrator 的明确说明（而不是 SDK 的通用错误文案）。"""

    def fail(_ctx: Any, error: Exception) -> str:
        _restore_subagent(defn.name)
        if isinstance(error, MaxTurnsExceeded):
            return (
                f"执行 agent「{defn.title}」超过最大轮数（{defn.max_turns}）已停止，"
                "未完成的步骤不会继续。"
            )
        if isinstance(error, ModelBehaviorError) and "Invalid JSON input" in str(error):
            expected = "、".join(
                f"{x['name']}{'(必填)' if x['required'] else '(可选)'}"
                for x in defn.inputs
            )
            return f"调用「{defn.title}」的入参不合法（缺少必填参数或类型不对）：需要 {expected}。"
        log.warning(
            "subagent %s failed: %s: %s", defn.name, type(error).__name__, error
        )
        return f"执行 agent「{defn.title}」出错：{type(error).__name__}: {str(error)[:300]}"

    return fail


def build(
    script_tools: Any = (),
    model_for: Any = None,
    lang: str | None = None,
    model: Any = None,
    agents: SubAgentSet | None = None,
    platform: str | None = None,
    runtime_for: Callable[[str], str] | None = None,
) -> Built:
    """把定义装配成 Orchestrator 与执行工具。

    script_tools：scripts 注册器动态生成的工具（run_script），workflow_execute 用；
    model_for(alias)：按别名取模型（core._model_for）；model：直接给模型（测试用假模型）；
    runtime_for(section)：给声明了 `runtime:` 的执行 agent 提供运行时清单（core 注入）。
    只装配 Orchestrator 可达的执行 agent；每轮新建 Agent，不复用、不改共享对象。
    """
    from my_jarvis.gateway.sysconfig import lang as _lang

    lang = lang or _lang()
    platform = platform or current_platform()
    agents = agents or load(lang)

    def pick_model(alias: str | None) -> Any:
        # 未声明 model 的定义走主模型：别名缺省为 strong（传 None 进路由会解析出 model=None）
        if model is not None:
            return model
        return model_for(alias or DEFAULT_MODEL) if model_for else None

    orch_def = agents.orchestrator()
    if orch_def is None:
        raise RuntimeError(
            "缺少 orchestrator 定义（jarvis-core）：内置定义损坏或全部被禁用"
        )

    by_name = {d.name: d for d in agents.executors()}
    reachable: list[str] = []  # 从 Orchestrator 的 subagents 出发（保持声明顺序）
    seen: set[str] = set()

    def reach(names: list[str]) -> None:
        for name in names:
            if name in seen or name not in by_name:
                continue
            seen.add(name)
            reach(by_name[name].subagents)
            reachable.append(name)  # 被引用者已在前 → 后面按序装配即可

    reach(orch_def.subagents)

    skipped: dict[str, str] = {}
    warnings: list[str] = []
    executor_tools: dict[str, Any] = {}

    def unavailable(ref: str) -> str:  # 引用没装配上的原因
        if ref in skipped:
            return skipped[ref]
        if ref in agents.cyclic:
            return "subagents 引用成环"
        return "未知定义" if ref not in by_name else "尚未装配"

    def warn_unavailable(defn: SubAgentDef) -> None:
        """被引用的执行 agent 没装配（进装配日志）：引用方的工具里就没有它。"""
        for ref in defn.subagents:
            if ref not in executor_tools:
                warnings.append(
                    f"{defn.name}: 执行 agent {ref} 未装配"
                    f"（{unavailable(ref)}），不暴露对应工具"
                )

    for name in reachable:
        d = by_name[name]
        if name in agents.cyclic:
            skipped[name] = "subagents 引用成环"
            continue
        if not d.is_enabled(platform):
            skipped[name] = "已禁用" if d.status != "active" else "当前平台不适用"
            continue
        tools, missing = resolve_tools(d.tools, script_tools)
        if missing:
            warnings.append(f"{name}: 工具不可用 {', '.join(missing)}")
        refs = [executor_tools[r] for r in d.subagents if r in executor_tools]
        if not tools and not refs and d.tools:
            skipped[name] = f"声明的工具当前都不可用（{', '.join(missing)}）"
            continue
        agent = Agent(
            name=d.name,
            instructions=instructions_for(d, agents, lang, warnings, runtime_for),
            tools=[*tools, *refs],
            model=pick_model(d.model),
            **_model_settings_kw(d.model_settings),
        )
        executor_tools[name] = agent.as_tool(
            tool_name=d.tool_name,
            tool_description=d.description_for(lang),
            parameters=d.input_model(),
            input_builder=_input_builder(d),
            max_turns=d.max_turns,
            custom_output_extractor=_output_extractor(d),
            failure_error_function=_failure_fn(d),
        )
        warn_unavailable(d)
    warn_unavailable(orch_def)

    orch_tools, orch_missing = resolve_tools(orch_def.tools, script_tools)
    if orch_missing:
        warnings.append(f"{orch_def.name}: 工具不可用 {', '.join(orch_missing)}")
    identity = instructions_for(orch_def, agents, lang, warnings)
    orchestrator = Agent(
        name=orch_def.name,
        instructions=identity,
        tools=[
            *orch_tools,
            *(executor_tools[r] for r in orch_def.subagents if r in executor_tools),
        ],
        model=pick_model(orch_def.model),
        **_model_settings_kw(orch_def.model_settings),
    )
    for warning in warnings:
        log.debug("subagents build: %s", warning)
    return Built(
        orchestrator=orchestrator,
        executor_tools=executor_tools,
        max_turns=orch_def.max_turns,
        identity=identity,
        skipped=skipped,
        warnings=warnings,
    )


# ── 旧会话兼容 ──


def strip_legacy_handoffs(data: CallModelData) -> Any:
    """发给模型前，剔除旧会话历史里的 handoff 调用及其输出。

    改成 Agents-as-Tools 后 `transfer_to_*` 不再是工具；旧工作区的历史里仍有这些记录，
    原样发给模型/中转可能因"工具不存在"被拒。只改模型输入，不改会话库。
    """
    items = data.model_data.input
    legacy = {
        i.get("call_id")
        for i in items
        if isinstance(i, dict)
        and i.get("type") == "function_call"
        and str(i.get("name", "")).startswith(LEGACY_HANDOFF_PREFIX)
    }
    if not legacy:
        return data.model_data
    data.model_data.input = [
        i
        for i in items
        if not (
            isinstance(i, dict)
            and i.get("type") in ("function_call", "function_call_output")
            and i.get("call_id") in legacy
        )
    ]
    return data.model_data


def listing(agents: SubAgentSet | None = None, platform: str | None = None) -> dict:
    """控制台/API 用的清单：定义概要 + 加载错误。"""
    agents = agents or load()
    platform = platform or current_platform()
    from my_jarvis.gateway import paths

    user_dir = paths.SUBAGENTS_DIR
    user_names = (
        {p.stem for p in user_dir.glob("*.yaml")} if user_dir.is_dir() else set()
    )
    builtin = builtin_names()
    from my_jarvis.subagents.definition import pick_lang

    return {
        "items": [
            d.brief()
            | {
                "enabled": d.is_enabled(platform),
                "cyclic": d.name in agents.cyclic,
                # 内置定义被用户同名文件覆盖（deep merge）时标出，便于"恢复内置"
                "overridden": d.name in builtin and d.name in user_names,
                "description": pick_lang(d.description, None),
            }
            for d in agents.defs
        ],
        "errors": dict(agents.errors),
    }


# ── 控制台管理（Agent 管理页的增删改与启停）──


def _user_def_path(name: str) -> Path:
    """用户目录里该定义的文件路径；name 不合法直接拒绝（防路径拼接逃逸）。"""
    from my_jarvis.gateway.paths import SUBAGENTS_DIR
    from my_jarvis.subagents.definition import NAME_RE

    if not NAME_RE.fullmatch(str(name)):
        raise ValueError(
            "name 须为 2-64 位小写字母/数字/下划线/连字符，且以字母或数字开头"
        )
    return SUBAGENTS_DIR / f"{name}.yaml"


def builtin_names() -> set[str]:
    """内置定义名（随包 builtin 目录，与用户覆盖无关）。"""
    errors: dict[str, str] = {}
    return set(_collect(BUILTIN_DIR, "builtin", errors))


def _builtin_raw(name: str) -> dict:
    errors: dict[str, str] = {}
    path = _collect(BUILTIN_DIR, "builtin", errors)[name][1]
    return _read_yaml(path)


def _builtin_orchestrator_name() -> str:
    """内置调度中心的名字（主 Agent 的锁定规则按它判定；没有则空串）。"""
    for name in builtin_names():
        if _builtin_raw(name).get("kind") == KIND_ORCHESTRATOR:
            return name
    return ""


def _validate_data(data: dict, name: str, path: Path) -> dict:
    """校验一份将写入用户目录的定义；覆盖内置时先按装载语义深合并再校验。

    parse_def 之外的异常同样拦成 ValueError（畸形类型等）：管理接口要把原因
    回给用户，而不是 500。返回合并后的数据——主 Agent 的 kind 锁定要按合并
    结果判定（覆盖文件里写 kind: executor 也会被合并成 orchestrator → 拒绝）。
    """
    from my_jarvis.subagents.definition import deep_merge, parse_def

    if name in builtin_names():
        data = deep_merge(_builtin_raw(name), data)
    try:
        parse_def(data, source="user", path=path)
    except (
        Exception
    ) as e:  # DefError 与漏网的畸形输入都归一成 ValueError（re-raise 不吞异常）
        raise ValueError(
            str(e) if isinstance(e, DefError) else f"{type(e).__name__}: {str(e)[:200]}"
        ) from e
    return data


def _write_def(name: str, data: dict) -> None:
    path = _user_def_path(name)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8"
    )


def get_yaml_text(name: str) -> dict | None:
    """编辑器用的单份定义原文：用户文件优先（覆盖/自定义），其次内置原文。"""
    try:
        path = _user_def_path(name)
    except ValueError:
        return None
    if path.is_file():
        return {
            "name": name,
            "source": "user",
            "overridden": name in builtin_names(),
            "yaml": path.read_text(encoding="utf-8"),
        }
    if name in builtin_names():
        return {
            "name": name,
            "source": "builtin",
            "overridden": False,
            "yaml": _collect(BUILTIN_DIR, "builtin", {})[name][1].read_text(
                encoding="utf-8"
            ),
        }
    return None


def save_from_text(name: str, text: str) -> None:
    """校验并写入用户目录（新建自定义定义或覆盖内置定义）。不合法抛 ValueError。

    主 Agent（内置调度中心）锁定：kind 不可改（合并后必须是 orchestrator），
    其它名字也不能声明 kind: orchestrator——调度中心只有一个，不可新增。
    """
    path = _user_def_path(name)  # name 不合法 → ValueError
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as e:
        raise ValueError(f"YAML 语法错误: {e}") from e
    if not isinstance(data, dict) or data is None:
        raise ValueError(
            f"顶层须为映射，且 yaml 里的 name 须与路径一致（应为 {name!r}）"
        )
    if data.get("name") != name:
        raise ValueError(
            f"yaml 里的 name 须与路径一致（{data.get('name')!r} ≠ {name!r}）"
        )
    # 主 Agent 的 kind 锁定要在 parse 校验之前判（用合并结果），否则用户会把
    # "kind 不可修改" 听成一条无关的 description 报错。
    from my_jarvis.subagents.definition import deep_merge

    orch = _builtin_orchestrator_name()
    merged_kind = data.get("kind")
    if name in builtin_names():
        merged_kind = deep_merge(_builtin_raw(name), data).get("kind")
    if orch and merged_kind == KIND_ORCHESTRATOR and name != orch:
        raise ValueError(f"只允许一个调度中心（{orch}）；其它定义不能用 kind: orchestrator")
    if name == orch and merged_kind != KIND_ORCHESTRATOR:
        raise ValueError(f"调度中心（{orch}）的 kind 不可修改")
    _validate_data(data, name, path)
    _write_def(name, data)


def delete_user_def(name: str) -> bool:
    """删除用户目录里的定义文件（自定义定义删除 / 内置覆盖还原）。

    主 Agent 不允许删除（覆盖文件也不行——还原只能逐字段改回，避免误触把
    调度中心的定制全部抹掉）。
    """
    if name == _builtin_orchestrator_name():
        raise ValueError("调度中心（主 Agent）不允许删除")
    try:
        path = _user_def_path(name)
    except ValueError:
        return False
    if not path.is_file():
        return False
    path.unlink()
    return True


def set_status(name: str, status: str) -> None:
    """启停一个定义：有用户文件就地改；没有（内置且未被覆盖）写一份最小覆盖文件。

    主 Agent（调度中心）不允许禁用——整条编排链的入口，禁了就没有 agent 了。
    """
    from my_jarvis.subagents.definition import STATUSES

    if status not in STATUSES:
        raise ValueError(f"status 须为 {'/'.join(STATUSES)}")
    if name == _builtin_orchestrator_name():
        raise ValueError("调度中心（主 Agent）不允许禁用")
    path = _user_def_path(name)
    if path.is_file():
        data = _read_yaml(path)
        data["status"] = status
        _validate_data(data, name, path)
        _write_def(name, data)
    elif name in builtin_names():
        data = {"name": name, "status": status}
        _validate_data(data, name, path)
        _write_def(name, data)
    else:
        raise ValueError(f"未知定义: {name}")
