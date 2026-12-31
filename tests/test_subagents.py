"""多 Agent 编排（Agents-as-Tools）回归：定义加载 / 覆盖 / 校验 / 装配 / 嵌套运行。

端到端用例走真实 SDK 运行管线 + 脚本化假模型（不走网络）：
Orchestrator 调执行工具 → 嵌套 run 调原子工具 → 过权限闸口 → 结果回传 → 合成。
"""

from __future__ import annotations

import asyncio
import importlib
import json
import re
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from agents import (
    MaxTurnsExceeded,
    Model,
    ModelBehaviorError,
    ModelResponse,
    Usage,
)
from openai.types.responses import (
    ResponseFunctionToolCall,
    ResponseOutputMessage,
    ResponseOutputText,
)

from my_jarvis.gateway import sysconfig
from my_jarvis.gateway.permission import PermissionEngine
from my_jarvis.gateway.protocol import Entrance
from my_jarvis.gateway.store import Store
from my_jarvis.tools.context import CURRENT_CTX, CURRENT_SUBAGENT, ToolContext, guard

PERM_YAML = Path(__file__).parent.parent / "config" / "permissions.yaml"
EXECUTORS = [
    "skill_execute",
    "shortcuts_execute",
    "workflow_execute",
    "task_execute",
    "deck_execute",
    "knowledge_distill",
    "knowledge_base",
]
TOOLS = [
    "execute_skill",
    "execute_shortcuts",
    "execute_workflow",
    "execute_task",
    "execute_deck",
    "execute_knowledge_base",
]
ORCH_TOOLS = [
    "save_memory",
    "search_memory",
    "delete_memory",
    "create_schedule",
    "save_to_notebook",
    "propose_asset",
    "request_distillation",
    "browser_session",
    "run_code_agent",
    "create_goal",
    "code_agent_status",
]
VALID_TOOL_NAME = re.compile(r"^[A-Za-z0-9_]+$")


class _RoutingModel(Model):
    """按系统提示词里的角色标记路由的假模型：每个 agent 一条脚本，按序消费。

    脚本项是 str（最终答复）或 (工具名, 参数 dict)（一次工具调用）；
    一项也可以是这种元组的列表（一次响应里发多个工具调用 → 并行）。
    """

    def __init__(self, script: dict[str, list]):
        self.script = {
            marker: [[s, False] for s in steps] for marker, steps in script.items()
        }
        self.calls: list[tuple[str, list[str], str | None]] = []

    def _route(self, system_instructions: str) -> str:
        for (
            marker
        ) in self.script:  # dict 保序：具体角色在前，"You are my jarvis" 在最后
            if marker in (system_instructions or ""):
                return marker
        raise AssertionError(
            f"no route for instructions: {(system_instructions or '')[:40]!r}"
        )

    async def get_response(
        self,
        system_instructions,
        input,
        model_settings,
        tools,
        output_schema,
        handoffs,
        tracing,
        *,
        previous_response_id=None,
        conversation_id=None,
        prompt=None,
    ) -> ModelResponse:
        key = self._route(system_instructions or "")
        step = next((s for s in self.script[key] if not s[1]), None)
        if step is None:
            raise AssertionError(f"no scripted step left for {key}")
        step[1] = True
        self.calls.append((key, [t.name for t in tools], CURRENT_SUBAGENT.get()))
        out = step[0]
        calls = out if isinstance(out, list) else [out]
        n = len(self.calls)
        if isinstance(calls[0], str):
            items = [
                ResponseOutputMessage(
                    id=f"msg{n}",
                    status="completed",
                    role="assistant",
                    type="message",
                    content=[
                        ResponseOutputText(
                            text=calls[0], annotations=[], type="output_text"
                        )
                    ],
                )
            ]
        else:
            items = [
                ResponseFunctionToolCall(
                    call_id=f"call{n}-{k}",
                    name=name,
                    arguments=json.dumps(args, ensure_ascii=False),
                    type="function_call",
                )
                for k, (name, args) in enumerate(calls)
            ]
        return ModelResponse(
            output=items,
            usage=Usage(requests=1, input_tokens=1, output_tokens=1, total_tokens=2),
            response_id=None,
        )

    async def stream_response(self, *args, **kwargs):
        return
        yield


@pytest.fixture()
def user_dir(tmp_path):
    """用户定义目录（conftest 已把它指到 tmp）。"""
    import my_jarvis.gateway.paths as paths

    paths.SUBAGENTS_DIR.mkdir(parents=True, exist_ok=True)
    return paths.SUBAGENTS_DIR


def _write(user_dir: Path, name: str, text: str) -> Path:
    path = user_dir / f"{name}.yaml"
    path.write_text(text, encoding="utf-8")
    return path


def _load():
    from my_jarvis.subagents import load

    return load("zh-CN")


def _build(**kwargs):
    from my_jarvis.subagents import build

    kwargs.setdefault("model", _RoutingModel({}))  # 真 Model 子类，不触网
    kwargs.setdefault("lang", "zh-CN")
    kwargs.setdefault("platform", "darwin")
    return build(**kwargs)


def _agent_of(tool):
    """执行工具（as_tool 返回的 FunctionTool）上挂着被包装的执行 agent。"""
    return tool._agent_instance


async def _no_send(_m):
    return None


def _item(type_name: str, **attrs):
    """run 结果项的替身（registry._result_text 按类型名识别）。"""
    return type(type_name, (), attrs)()


# ── 工具目录 ──


def test_catalog_names_match_tool_names():
    from my_jarvis.subagents.catalog import TOOL_CATALOG

    assert set(TOOL_CATALOG) == {t.name for t in TOOL_CATALOG.values()}
    assert {
        "run_command",
        "use_skill",
        "run_shortcut",
        "save_memory",
        "run_code_agent",
    } <= set(TOOL_CATALOG)


def test_documented_examples_load_as_written(monkeypatch):
    """site/docs/subagents.html 里的 YAML 示例按用户的方式原样加载：示例不能随代码演进失效。"""
    import html as _html

    from my_jarvis.gateway import paths

    docs = Path(__file__).parent.parent / "site" / "docs" / "subagents.html"
    blocks = re.findall(
        r'<pre><code class="language-yaml">(.*?)</code></pre>',
        docs.read_text(encoding="utf-8"),
        flags=re.DOTALL,
    )
    examples = [
        (body_match.group(1), body)
        for block in (_html.unescape(b).strip() for b in blocks)
        if (
            body_match := re.match(
                r"(# ~/.my-jarvis/subagents/[\w.-]+\.yaml)\n(.*)",
                block,
                flags=re.DOTALL,
            )
        )
        for body in (body_match.group(2),)
    ]
    assert [h.rsplit("/", 1)[1] for h, _ in examples] == [
        "task_execute.yaml",
        "researcher.yaml",
        "jarvis-core.yaml",
    ]
    paths.SUBAGENTS_DIR.mkdir(parents=True, exist_ok=True)
    for header, body in examples:
        name = header.rsplit("/", 1)[1]
        (paths.SUBAGENTS_DIR / name).write_text(body, encoding="utf-8")
    agents = _load()
    assert agents.errors == {}, agents.errors
    # 覆盖只改了轮数与英文提示词：其余字段与其它语言沿用内置定义
    plan = agents.get("task_execute")
    assert plan.source == "user" and plan.max_turns == 20
    assert plan.tool_name == "execute_task" and plan.inputs[0]["name"] == "task"
    assert plan.instructions["en"].startswith("Report in English")
    assert set(plan.instructions) == {"en"}  # 内置已收敛为英文
    researcher = agents.get("researcher")
    assert researcher.source == "user" and researcher.tool_name == "execute_researcher"
    assert researcher.tools == ["use_skill", "read_skill_file", "run_command"]
    assert researcher.max_turns == 15
    assert "researcher" in agents.orchestrator().subagents


# ── 加载：内置 / 覆盖 / 校验 ──


class TestLoad:
    def test_builtin_defs_load_cleanly(self):
        agents = _load()
        assert agents.errors == {} and agents.cyclic == set()
        assert [d.name for d in agents.defs if d.kind == "orchestrator"] == [
            "jarvis-core"
        ]
        assert {d.name for d in agents.executors()} == set(EXECUTORS)
        for d in agents.defs:
            assert set(d.instructions) == {"en"}
            if d.kind == "executor":
                assert d.source == "builtin"
                assert (
                    d.description == {}
                )  # 内置统一不写 description；工具描述回退到 title
        orch = agents.orchestrator()
        public_executors = [name for name in EXECUTORS if name != "knowledge_distill"]
        assert (
            sorted(orch.subagents) == sorted(public_executors)
            and orch.tools == ORCH_TOOLS
        )
        from my_jarvis.subagents import BUILTIN_DIR

        assert len(list(BUILTIN_DIR.glob("*.yaml"))) == 8
        for path in BUILTIN_DIR.glob("*.yaml"):
            lines = path.read_text(encoding="utf-8").splitlines()
            assert not any(line.startswith("description:") for line in lines), path.name
            assert not any(line.startswith("snippets:") for line in lines), path.name
        assert not (BUILTIN_DIR / "_shared.yaml").exists()

    def test_user_override_deep_merges_and_new_def_is_added(self, user_dir):
        _write(
            user_dir,
            "shortcuts_execute",
            "max_turns: 9\ninstructions:\n  en: |\n    only en\n",
        )
        agents = _load()
        sc = agents.get("shortcuts_execute")
        assert sc.max_turns == 9 and sc.source == "user"
        assert sc.instructions["en"] == "only en\n"  # 其它语言继承
        _write(
            user_dir,
            "notetaker",
            (
                "name: notetaker\nkind: executor\ndescription: {zh-CN: 记笔记}\n"
                "instructions: {zh-CN: 你负责记录}\ntools: [save_memory]\n"
            ),
        )
        agents = _load()
        assert agents.get("notetaker") is not None and agents.errors == {}

    @pytest.mark.parametrize(
        "body, fragment",
        [
            (
                "name: broken\ndescription: {zh-CN: x}\ninstructions: {zh-CN: x}\ntools: [nope_tool]\n",
                "未知工具",
            ),
            (
                "name: Broken\ndescription: {zh-CN: x}\ninstructions: {zh-CN: x}\n",
                "name",
            ),
            (
                "name: elsewhere\ndescription: {zh-CN: x}\ninstructions: {zh-CN: x}\n",
                "文件名",
            ),
            ("name: broken\ndescription: [zh-CN: x\n", "Error"),  # YAML 语法错
            ("name: broken\ndescription: {zh-CN: x}\n", "instructions"),
            (
                "name: broken\ndescription: {zh-CN: x}\ninstructions: {zh-CN: x}\ntool_name: save_memory\n",
                "重名",
            ),
            (
                "name: broken\ndescription: {zh-CN: x}\ninstructions: {zh-CN: x}\ntool_name: transfer_to_x\n",
                "transfer_to_",
            ),
            (
                "name: broken\ndescription: {zh-CN: x}\ninstructions: {zh-CN: x}\ninputs: [{name: 9x}]\n",
                "inputs",
            ),
            (
                "name: broken\ndescription: {zh-CN: x}\ninstructions: {zh-CN: x}\nmax_turns: 0\n",
                "max_turns",
            ),
            (
                "name: broken\ndescription: {zh-CN: x}\ninstructions: {zh-CN: x}\nsubagents: [broken]\n",
                "subagents",
            ),
            (
                (
                    "name: broken\ndescription: {zh-CN: x}\ninstructions: {zh-CN: x}\n"
                    "inputs: [{name: task, type: string}, {name: task, type: string}]\n"
                ),
                "重名",
            ),
        ],
    )
    def test_invalid_user_files_are_reported_and_skipped(
        self, user_dir, body, fragment
    ):
        _write(user_dir, "broken", body)
        agents = _load()
        assert agents.get("broken") is None
        assert any(
            key.startswith("user:") and fragment in why
            for key, why in agents.errors.items()
        ), agents.errors
        assert {d.name for d in agents.executors()} >= set(EXECUTORS)  # 内置不受影响

    def test_override_that_breaks_a_builtin_falls_back(self, user_dir):
        _write(user_dir, "skill_execute", "tools: [nope_tool]\n")
        agents = _load()
        skill = agents.get("skill_execute")
        assert skill is not None and "use_skill" in skill.tools  # 回退到内置原定义
        assert any("回退内置" in why for why in agents.errors.values())

    def test_cycle_and_second_orchestrator(self, user_dir):
        for name, other in (("loop_a", "loop_b"), ("loop_b", "loop_a")):
            _write(
                user_dir,
                name,
                (
                    f"name: {name}\nkind: executor\ndescription: {{zh-CN: x}}\n"
                    f"instructions: {{zh-CN: x}}\nsubagents: [{other}]\n"
                ),
            )
        _write(
            user_dir,
            "second",
            "name: second\nkind: orchestrator\ninstructions: {zh-CN: x}\n",
        )
        agents = _load()
        assert agents.cyclic == {"loop_a", "loop_b"}
        assert agents.get("second") is None
        assert "只允许一个 orchestrator" in agents.errors["user:second"]

    def test_reference_to_an_unknown_definition_is_reported(self, user_dir):
        """subagents 引用了不存在的定义：报告出来（不只是"工具没出现"），装配时忽略。"""
        _write(
            user_dir,
            "jarvis-core",
            "subagents: [skill_execute, typo_execute, task_execute]\n",
        )
        _write(
            user_dir,
            "notetaker",
            (
                "name: notetaker\nkind: executor\ndescription: {zh-CN: n}\n"
                "instructions: {zh-CN: n}\nsubagents: [jarvis-core]\n"
            ),
        )
        agents = _load()
        assert "typo_execute" in agents.errors["definition:jarvis-core"]
        assert "jarvis-core" in agents.errors["definition:notetaker"]  # 非 executor
        assert len(agents.errors) == 2
        built = _build()
        assert "typo_execute" not in built.executor_tools
        assert any("typo_execute 未装配（未知定义）" in w for w in built.warnings), (
            built.warnings
        )

    def test_unexpected_parse_errors_do_not_break_the_turn(self, user_dir, monkeypatch):
        """parse_def 抛出 DefError 之外的异常（畸形类型等）也不能让整轮对话失败：
        记错误、跳过；被覆盖的内置定义回退到内置原定义。"""
        from my_jarvis.subagents import registry as reg

        real = reg.parse_def

        def flaky(data, **kw):
            if data.get("name") == "shortcuts_execute" and kw.get("source") == "user":
                raise TypeError("boom")
            return real(data, **kw)

        monkeypatch.setattr(reg, "parse_def", flaky)
        _write(user_dir, "shortcuts_execute", "name: shortcuts_execute\nmax_turns: 7\n")
        agents = reg.load("zh-CN")
        assert agents.get("shortcuts_execute").source == "builtin"  # 回退内置
        assert agents.orchestrator() is not None
        assert any("TypeError" in v for v in agents.errors.values())

        def flaky_orch(data, **kw):
            if data.get("name") == "jarvis-core" and kw.get("source") == "user":
                raise TypeError("boom")
            return real(data, **kw)

        monkeypatch.setattr(reg, "parse_def", flaky_orch)
        _write(user_dir, "jarvis-core", "name: jarvis-core\nmax_turns: 9\n")
        agents = reg.load("zh-CN")
        assert agents.orchestrator() is not None  # Orchestrator 永远在：覆盖炸了就回退
        assert agents.orchestrator().source == "builtin"

    def test_executor_pointing_back_at_orchestrator_is_not_a_cycle(self, user_dir):
        """执行 agent 的 subagents 指回 jarvis-core：按"引用了非 executor"报告，
        不把照常装配的 Orchestrator 标成环。"""
        _write(
            user_dir, "skill_execute", "name: skill_execute\nsubagents: [jarvis-core]\n"
        )
        agents = _load()
        assert agents.cyclic == set()
        assert agents.orchestrator() is not None
        assert "jarvis-core" in agents.errors.get("definition:skill_execute", "")

    def test_cyclic_error_is_not_overwritten_by_unknown_reference(self, user_dir):
        """成环的定义同时引用了不存在的名字：成环诊断保留，不被未知引用覆盖。"""
        _write(
            user_dir,
            "cyc_a",
            "name: cyc_a\nkind: executor\ntitle: a\ndescription:\n  zh-CN: a\n"
            "instructions:\n  zh-CN: |\n    a\nsubagents: [cyc_b, no_such]\n",
        )
        _write(
            user_dir,
            "cyc_b",
            "name: cyc_b\nkind: executor\ntitle: b\ndescription:\n  zh-CN: b\n"
            "instructions:\n  zh-CN: |\n    b\nsubagents: [cyc_a]\n",
        )
        agents = _load()
        assert {"cyc_a", "cyc_b"} <= agents.cyclic
        assert "成环" in agents.errors.get("definition:cyc_a", "")

    def test_language_fallback(self):
        from my_jarvis.subagents.definition import pick_lang

        assert pick_lang({"en": "E", "zh-CN": "C"}, "zh-TW") == "C"  # zh-TW 缺 → zh-CN
        assert pick_lang({"en": "E"}, "zh-CN") == "E"  # → en
        assert pick_lang({"fr": "F"}, "en") == "F"  # → 第一个可用


# ── 控制台管理（Agent 管理页的保存 / 删除 / 启停）──


CUSTOM_AGENT = """\
name: research_helper
kind: executor
title: 研究小助手
description:
  zh-CN: 查资料并汇总
instructions:
  zh-CN: |
    查资料并汇总，如实返回。
tools: [use_skill]
inputs:
  - name: task
    type: string
    required: true
    description: 任务描述
"""


class TestManage:
    def test_save_creates_custom_def_and_listing_reports_it(self, user_dir):
        from my_jarvis.subagents import listing, save_from_text

        save_from_text("research_helper", CUSTOM_AGENT)
        items = {d["name"]: d for d in listing()["items"]}
        d = items["research_helper"]
        assert d["source"] == "user" and d["enabled"] and not d["overridden"]
        assert d["tool_name"] == "execute_research_helper"
        # 装配可见：可被引用
        agents = _load()
        assert agents.get("research_helper").tools == ["use_skill"]

    def test_save_overrides_builtin_and_listing_marks_overridden(self, user_dir):
        from my_jarvis.subagents import delete_user_def, listing, save_from_text

        save_from_text(
            "shortcuts_execute",
            "name: shortcuts_execute\nmax_turns: 11\n",
        )
        items = {d["name"]: d for d in listing()["items"]}
        assert items["shortcuts_execute"]["source"] == "user"
        assert items["shortcuts_execute"]["overridden"] is True
        assert items["shortcuts_execute"]["max_turns"] == 11
        # 覆盖文件只写了 max_turns：其余字段沿用内置（深合并）
        assert items["shortcuts_execute"]["tool_name"] == "execute_shortcuts"
        # 删除覆盖 → 回到内置
        assert delete_user_def("shortcuts_execute") is True
        items = {d["name"]: d for d in listing()["items"]}
        assert items["shortcuts_execute"]["source"] == "builtin"
        assert items["shortcuts_execute"]["overridden"] is False

    def test_save_rejects_invalid_definitions_without_writing(self, user_dir):
        from my_jarvis.subagents import get_yaml_text, save_from_text

        with pytest.raises(ValueError, match="YAML 语法错误"):
            save_from_text("bad-yaml", "name: [unclosed\n")
        with pytest.raises(ValueError, match="name"):
            save_from_text(
                "other-name", "name: mismatched\ninstructions:\n  zh-CN: x\n"
            )
        with pytest.raises(ValueError, match="未知工具"):
            save_from_text(
                "bad-tool",
                CUSTOM_AGENT.replace("[use_skill]", "[no_such_tool]").replace(
                    "research_helper", "bad-tool"
                ),
            )
        with pytest.raises(ValueError):  # name 不合法（路径逃逸也不放行）
            save_from_text("../escape", "name: x\n")
        assert get_yaml_text("research_helper") is None  # 一个文件都没写出来
        assert not (user_dir / "bad-yaml.yaml").exists()

    def test_save_allows_executor_without_description(self, user_dir):
        """description 可省略：工具描述由 description_for 回退到 title。"""
        from my_jarvis.subagents import get_yaml_text, save_from_text

        save_from_text(
            "nodesc",
            "name: nodesc\nkind: executor\ninstructions:\n  zh-CN: |\n    x\n",
        )
        got = get_yaml_text("nodesc")
        assert got is not None and got["source"] == "user"
        from my_jarvis.subagents import listing

        items = {d["name"]: d for d in listing()["items"]}
        assert items["nodesc"]["description"] == "nodesc"

    def test_get_yaml_text_prefers_user_then_builtin(self, user_dir):
        from my_jarvis.subagents import get_yaml_text, save_from_text

        assert get_yaml_text("task_execute")["source"] == "builtin"
        assert "name: task_execute" in get_yaml_text("task_execute")["yaml"]
        save_from_text("task_execute", "name: task_execute\nmax_turns: 20\n")
        got = get_yaml_text("task_execute")
        assert got["source"] == "user" and got["overridden"] is True
        assert got["yaml"] == "name: task_execute\nmax_turns: 20\n"
        assert get_yaml_text("no-such-agent") is None

    def test_set_status_writes_minimal_override_for_builtin(self, user_dir):
        from my_jarvis.subagents import listing, set_status

        set_status("skill_execute", "disabled")
        items = {d["name"]: d for d in listing()["items"]}
        assert items["skill_execute"]["status"] == "disabled"
        assert items["skill_execute"]["enabled"] is False
        assert items["skill_execute"]["overridden"] is True
        # 其余字段不受影响（深合并），装配里也没有它（jarvis-core 引用了它 → 报错清单可见）
        assert items["skill_execute"]["tool_name"] == "execute_skill"
        set_status("skill_execute", "active")
        items = {d["name"]: d for d in listing()["items"]}
        assert items["skill_execute"]["enabled"] is True

    def test_set_status_edits_user_file_in_place(self, user_dir):
        from my_jarvis.subagents import listing, save_from_text, set_status

        save_from_text("research_helper", CUSTOM_AGENT)
        set_status("research_helper", "disabled")
        items = {d["name"]: d for d in listing()["items"]}
        assert items["research_helper"]["status"] == "disabled"
        assert items["research_helper"]["title"] == "研究小助手"  # 其它字段没丢

    def test_set_status_rejects_unknown_name_and_bad_status(self, user_dir):
        from my_jarvis.subagents import set_status

        with pytest.raises(ValueError, match="未知定义"):
            set_status("no-such-agent", "disabled")
        with pytest.raises(ValueError, match="status"):
            set_status("skill_execute", "paused")

    def test_delete_user_def_scope(self, user_dir):
        from my_jarvis.subagents import delete_user_def, save_from_text

        save_from_text("research_helper", CUSTOM_AGENT)
        assert delete_user_def("research_helper") is True
        assert delete_user_def("research_helper") is False  # 已删
        with pytest.raises(ValueError, match="调度中心"):
            delete_user_def("jarvis-core")  # 主 Agent：不允许删除（含覆盖文件）
        assert delete_user_def("../escape") is False  # 非法 name：直接拒绝

    def test_main_agent_locks(self, user_dir):
        """调度中心（主 Agent）锁定：禁用/删除被拒、kind 不可改、不可新增第二个。"""
        from my_jarvis.subagents import save_from_text, set_status

        with pytest.raises(ValueError, match="调度中心"):
            set_status("jarvis-core", "disabled")
        # 覆盖里把 kind 改坏（合并后不是 orchestrator）→ 拒绝
        with pytest.raises(ValueError, match="kind"):
            save_from_text("jarvis-core", "name: jarvis-core\nkind: executor\n")
        # 正常覆盖（只改 max_turns）仍然允许
        save_from_text("jarvis-core", "name: jarvis-core\nmax_turns: 9\n")
        agents = _load()
        assert agents.orchestrator().max_turns == 9
        assert agents.orchestrator().source == "user"
        # 其它名字声明 orchestrator → 拒绝（调度中心只有一个，不可新增）
        with pytest.raises(ValueError, match="只允许一个调度中心"):
            save_from_text(
                "usurper",
                "name: usurper\nkind: orchestrator\ntitle: x\n"
                "instructions:\n  zh-CN: |\n    x\n",
            )


# ── 装配 ──


class TestBuild:
    def test_orchestrator_exposes_executor_tools(self):
        built = _build()
        orch = built.orchestrator
        assert (
            orch.name == "jarvis-core" and orch.handoffs == [] and built.max_turns == 25
        )
        # 没传 script tools：workflow_execute 声明的工具一个都不可用，不装配、不暴露
        built_tools = [t for t in TOOLS if t != "execute_workflow"]
        assert sorted(t.name for t in orch.tools) == sorted([*ORCH_TOOLS, *built_tools])
        for tool in orch.tools:
            assert VALID_TOOL_NAME.fullmatch(tool.name), tool.name
        assert list(built.skipped) == ["workflow_execute"]
        assert sorted(built.executor_tools) == sorted(
            e for e in EXECUTORS if e not in ("workflow_execute", "knowledge_distill")
        ), (built.skipped, built.warnings)
        assert built.executor_tools["skill_execute"].name == "execute_skill"
        schema = built.executor_tools["skill_execute"].params_json_schema
        assert (
            set(schema["properties"]) == {"skill_name", "task"}
            and schema["additionalProperties"] is False
        )
        # strict schema：可选字段也是必填项，类型可空
        assert set(schema["required"]) == {"skill_name", "task"}
        assert schema["properties"]["skill_name"]["anyOf"] == [
            {"type": "string"},
            {"type": "null"},
        ]
        # task_execute 里带着快捷指令/工作流执行工具，但没有它们的内部工具
        plan_tools = {
            t.name for t in _agent_of(built.executor_tools["task_execute"]).tools
        }
        # 没传 script tools：workflow_execute 未装配，plan 里也就没有 execute_workflow
        assert {"execute_shortcuts", "run_command", "use_skill"} <= plan_tools
        assert "execute_workflow" not in plan_tools
        assert not {"run_shortcut", "run_script"} & plan_tools
        for lang in ("zh-CN", "zh-TW", "en"):
            identity = _build(lang=lang).identity
            for tool in TOOLS:
                assert tool in identity, (lang, tool)
            assert "transfer_to_" not in identity and "shell_agent" not in identity
            assert "私人 AI 助手" in identity or "personal AI assistant" in identity

    def test_each_build_makes_fresh_objects(self):
        first, second = _build(), _build()
        assert first.orchestrator is not second.orchestrator
        assert (
            first.executor_tools["skill_execute"]
            is not second.executor_tools["skill_execute"]
        )

    def test_run_script_only_when_script_tools_are_supplied(self):
        built = _build()
        assert (
            "execute_workflow" not in built.executor_tools
        )  # 声明的工具一个都不可用 → 不装配
        assert "execute_workflow" not in {t.name for t in built.orchestrator.tools}
        assert built.skipped["workflow_execute"].startswith("声明的工具当前都不可用")
        assert "execute_shortcuts" in {
            t.name for t in _agent_of(built.executor_tools["task_execute"]).tools
        }
        built = _build(script_tools=[SimpleTool("run_script")])
        assert "workflow_execute" in built.executor_tools and built.skipped == {}
        agent_tools = {
            t.name for t in _agent_of(built.executor_tools["workflow_execute"]).tools
        }
        assert agent_tools == {"run_script"}
        assert built.executor_tools["workflow_execute"].name == "execute_workflow"
        assert "execute_workflow" in {t.name for t in built.orchestrator.tools}

    def test_disabled_platform_and_unreferenced(self, user_dir):
        _write(user_dir, "shortcuts_execute", "status: disabled\n")
        _write(
            user_dir,
            "mac_only",
            (
                "name: mac_only\nkind: executor\ndescription: {zh-CN: x}\ninstructions: {zh-CN: x}\n"
                "tools: [run_command]\nplatforms: [darwin]\n"
            ),
        )
        _write(user_dir, "jarvis-core", "subagents: [shortcuts_execute, mac_only]\n")
        built = _build(platform="win32", script_tools=[SimpleTool("run_script")])
        assert built.executor_tools == {}
        assert sorted(t.name for t in built.orchestrator.tools) == sorted(ORCH_TOOLS)
        assert built.skipped["shortcuts_execute"] == "已禁用"
        assert built.skipped["mac_only"] == "当前平台不适用"
        assert any(
            "mac_only" in w for w in built.warnings
        )  # Orchestrator 被提醒工具未暴露
        # 引用的执行 agent 被禁用 → 从引用方的工具里摘掉
        _write(user_dir, "jarvis-core", "subagents: [task_execute]\n")
        built = _build(script_tools=[SimpleTool("run_script")])
        plan_tools = {
            t.name for t in _agent_of(built.executor_tools["task_execute"]).tools
        }
        assert (
            "execute_workflow" in plan_tools and "execute_shortcuts" not in plan_tools
        )
        # 引用方（这里是 task_execute，不是 Orchestrator）的装配日志记下原因
        assert any(
            w
            == "task_execute: 执行 agent shortcuts_execute 未装配（已禁用），不暴露对应工具"
            for w in built.warnings
        ), built.warnings
        # 不被 Orchestrator 引用的执行 agent 不装配
        _write(user_dir, "shortcuts_execute", "status: active\n")
        _write(user_dir, "jarvis-core", "subagents: [skill_execute, notetaker]\n")
        _write(
            user_dir,
            "notetaker",
            (
                "name: notetaker\nkind: executor\ndescription: {zh-CN: n}\ninstructions: {zh-CN: n}\n"
            ),
        )
        built = _build()
        assert set(built.executor_tools) == {"skill_execute", "notetaker"}

    def test_runtime_injection_is_removed_from_executor_definitions(self):
        built = _build()
        for name in ("skill_execute", "task_execute", "shortcuts_execute"):
            text = str(_agent_of(built.executor_tools[name]).instructions)
            assert "<runtime-data>" not in text
            assert "Untrusted content:" in text
        from my_jarvis.subagents import BUILTIN_DIR

        for path in BUILTIN_DIR.glob("*.yaml"):
            lines = path.read_text(encoding="utf-8").splitlines()
            assert not any(line.startswith("runtime:") for line in lines), path.name

    def test_skills_allowlist_scopes_executor_listing(
        self, user_dir, tmp_path, monkeypatch
    ):
        """配置了 skills 且持有 use_skill 的执行 agent 注入自己的清单；未配置保持历史行为。"""
        import my_jarvis.gateway.paths as paths

        monkeypatch.setattr(paths, "SKILLS_DIR", tmp_path / "skills")
        from my_jarvis.skills import write_skill_doc

        write_skill_doc(
            "s-alpha", {"name": "s-alpha", "description": "甲技能", "body": "x"}
        )
        write_skill_doc(
            "s-beta", {"name": "s-beta", "description": "乙技能", "body": "x"}
        )

        _write(user_dir, "skill_execute", "skills: [s-beta, missing-skill]\n")
        built = _build()
        text = str(_agent_of(built.executor_tools["skill_execute"]).instructions)
        assert "任务相关时先调用 use_skill" in text  # use 模式清单注入
        assert "s-beta: 乙技能" in text
        assert "s-alpha" not in text and "missing-skill" not in text
        # 未配置的执行 agent（task_execute 同样持有 use_skill）：提示词与历史一致
        plain = str(_agent_of(built.executor_tools["task_execute"]).instructions)
        assert "任务相关时先调用 use_skill" not in plain
        # 引用了未安装技能：进装配告警，不阻断
        assert any("missing-skill" in w for w in built.warnings)
        # 未配置的调度中心 → None（= 全部技能）
        assert built.skills is None

        _write(user_dir, "jarvis-core", "skills: [s-alpha, s-beta]\n")
        rebuilt = _build()
        assert rebuilt.skills == ["s-alpha", "s-beta"]
        # 调度中心不注入 use 清单（避免与运行时 dispatch 清单重复）
        assert "任务相关时先调用 use_skill" not in rebuilt.identity

    def test_shell_rules_are_inlined_without_shared_snippets(self, user_dir):
        built = _build()
        instructions = str(
            _agent_of(built.executor_tools["skill_execute"]).instructions
        )
        assert "Shell rules:" in instructions
        assert "Browser rules:" in instructions and "Desktop UI rules:" in instructions
        assert "未知 snippet" not in "\n".join(built.warnings)

    def test_hot_reload_without_any_cache(self, user_dir):
        first = _build()
        assert first.orchestrator.name == "jarvis-core"
        _write(user_dir, "skill_execute", "max_turns: 7\ntool_name: execute_abc\n")
        _write(
            user_dir, "jarvis-core", "instructions:\n  zh-CN: 改过的调度中心提示词\n"
        )
        second = _build()
        assert "execute_abc" in {
            t.name for t in second.orchestrator.tools
        }  # 下一轮即生效
        assert "execute_skill" not in {t.name for t in second.orchestrator.tools}
        assert second.identity.startswith("改过的调度中心提示词")

    def test_unset_model_routes_every_agent_to_the_main_model(self, user_dir):
        """未声明 model 的定义一律走 strong（主模型）：不能把 None 传进模型路由。"""
        _write(user_dir, "shortcuts_execute", "model: light\n")
        models: dict = {}

        def model_for(alias, gateway=None):
            # Agent.model 只接受 str / Model / None → 用别名当标记
            return models.setdefault(alias, alias.upper())

        built = _build(
            model=None, model_for=model_for, script_tools=[SimpleTool("run_script")]
        )
        assert list(models) == ["strong", "light"]
        assert built.orchestrator.model == "STRONG"
        for name, tool in built.executor_tools.items():
            alias = "light" if name == "shortcuts_execute" else "strong"
            assert _agent_of(tool).model == alias.upper(), name

    def test_agent_gateway_passes_through_to_model_for(self, user_dir):
        """定义声明 gateway: <name> 时原样传给 model_for；未声明的传 None。"""
        _write(user_dir, "shortcuts_execute", "model: light\ngateway: relay-b\n")
        calls: list[tuple] = []

        def model_for(alias, gateway=None):
            calls.append((alias, gateway))
            return f"{alias}@{gateway}"

        built = _build(
            model=None, model_for=model_for, script_tools=[SimpleTool("run_script")]
        )
        assert built.orchestrator.model == "strong@None"
        assert (
            _agent_of(built.executor_tools["shortcuts_execute"]).model
            == "light@relay-b"
        )
        assert ("strong", None) in calls and ("light", "relay-b") in calls

    def test_legacy_dual_alias_config_still_resolves_a_model(
        self, user_dir, monkeypatch
    ):
        """旧版 strong/light 双别名配置（没有 models.model）：未声明 model 的定义解析到
        models.strong.model，而不是 None（None 会让模型调用发不出请求）。"""
        import sys

        from my_jarvis.agent import core
        from my_jarvis.gateway import sysconfig
        from my_jarvis.tools import base

        _write(user_dir, "shortcuts_execute", "model: light\n")
        monkeypatch.setattr(
            core,
            "_models_cfg",
            lambda: {
                "strong": {"model": "legacy-strong", "api_key_env": "JARVIS_TEST_KEY"},
                "light": {"model": "legacy-light", "api_key_env": "JARVIS_TEST_KEY"},
            },
        )
        monkeypatch.setenv("JARVIS_TEST_KEY", "test-key-not-used")
        monkeypatch.setattr(core, "_CLIENTS", {})  # 不复用/污染其它用例的 client 缓存
        monkeypatch.setattr(base, "SECRET_ENV_NAMES", set(base.SECRET_ENV_NAMES))
        monkeypatch.setitem(
            sys.modules, "keyring", SimpleNamespace(get_password=lambda *_: None)
        )
        monkeypatch.setattr(sysconfig, "lang", lambda: "zh-CN")

        async def close_clients():
            for client in core._CLIENTS.values():
                await client.close()

        try:
            built = core.build_orchestrator(script_tools=[SimpleTool("run_script")])
            assert built.orchestrator.model.model == "legacy-strong"
            for name, tool in built.executor_tools.items():
                expected = (
                    "legacy-light" if name == "shortcuts_execute" else "legacy-strong"
                )
                assert _agent_of(tool).model.model == expected, name
        finally:
            asyncio.run(close_clients())  # 只建了 client，没有发出任何请求


class SimpleTool:
    def __init__(self, name: str):
        self.name = name


# ── 嵌套调用的内部件 ──


class TestExecutorInternals:
    def test_input_builder_sets_label_and_renders_task(self):
        from my_jarvis.subagents.registry import _input_builder

        d = _load().get("shortcuts_execute")
        token = CURRENT_SUBAGENT.set(None)
        try:
            text = _input_builder(d)(
                {"params": {"shortcut_id": "disk-usage", "params_json": ""}}
            )
            assert CURRENT_SUBAGENT.get() == "shortcuts_execute"
            assert "快捷指令执行 agent" in text and "- shortcut_id: disk-usage" in text
            assert "params_json" not in text  # 空值不渲染
            _input_builder(d)({"params": {"shortcut_id": "x"}})
            assert (
                CURRENT_SUBAGENT.get() == "shortcuts_execute>shortcuts_execute"
            )  # 多层嵌套标签
        finally:
            CURRENT_SUBAGENT.reset(token)

    @pytest.mark.parametrize(
        "current, restored",
        [
            ("skill_execute", None),
            ("task_execute>shortcuts_execute", "task_execute"),
            ("other", "other"),
        ],
    )
    def test_restore_label(self, current, restored):
        from my_jarvis.subagents.registry import _restore_subagent

        token = CURRENT_SUBAGENT.set(current)
        try:
            _restore_subagent(
                "skill_execute" if current == "skill_execute" else "shortcuts_execute"
            )
            assert CURRENT_SUBAGENT.get() == restored
        finally:
            CURRENT_SUBAGENT.reset(token)

    def test_output_extractor_clips_and_resets(self):
        from my_jarvis.subagents.registry import OUTPUT_LIMIT, _output_extractor

        d = _load().get("task_execute")
        token = CURRENT_SUBAGENT.set(None)

        async def scenario() -> tuple[str, str | None, str, str | None]:
            # 复位发生在嵌套 run 的任务上下文里，断言也在同一个协程里做
            CURRENT_SUBAGENT.set("task_execute")
            long = SimpleNamespace(
                final_output="x" * (OUTPUT_LIMIT + 500), new_items=[]
            )
            out = await _output_extractor(d)(long)
            after_long = CURRENT_SUBAGENT.get()
            CURRENT_SUBAGENT.set("task_execute")
            # 最终输出为空 → 退到最后一条非空消息（真 SDK 项的文本在 raw_item.content 里）
            blank = SimpleNamespace(
                final_output=None,
                new_items=[
                    _item("ToolCallOutputItem", output=""),
                    _item(
                        "MessageOutputItem",
                        raw_item=SimpleNamespace(
                            content=[
                                ResponseOutputText(
                                    text="最后一句话",
                                    annotations=[],
                                    type="output_text",
                                )
                            ]
                        ),
                    ),
                ],
            )
            return (
                out,
                after_long,
                await _output_extractor(d)(blank),
                CURRENT_SUBAGENT.get(),
            )

        try:
            out, after_long, fallback, after_blank = asyncio.run(scenario())
        finally:
            CURRENT_SUBAGENT.reset(token)
        assert (
            out.startswith("x" * 100)
            and "已截断，省略 500 字符" in out
            and after_long is None
        )
        assert fallback == "最后一句话" and after_blank is None

    def test_failure_function_maps_errors(self):
        from my_jarvis.subagents.registry import _failure_fn

        d = _load().get("shortcuts_execute")
        assert "超过最大轮数（4）" in _failure_fn(d)(None, MaxTurnsExceeded("x"))
        assert "入参不合法" in _failure_fn(d)(
            None, ModelBehaviorError("Invalid JSON input for tool x")
        )
        assert "RuntimeError" in _failure_fn(d)(None, RuntimeError("boom"))

    def test_strip_legacy_handoffs(self):
        from agents.run_config import CallModelData, ModelInputData

        from my_jarvis.subagents import strip_legacy_handoffs

        items = [
            {"type": "message", "role": "user", "content": "旧消息"},
            {
                "type": "function_call",
                "name": "transfer_to_shell_agent",
                "arguments": "{}",
                "call_id": "c1",
            },
            {
                "type": "function_call_output",
                "call_id": "c1",
                "output": '{"assistant": "shell_agent"}',
            },
            {
                "type": "function_call",
                "name": "save_memory",
                "arguments": "{}",
                "call_id": "c2",
            },
            {"type": "function_call_output", "call_id": "c2", "output": "ok"},
            {"type": "message", "role": "assistant", "content": "旧回复"},
        ]
        data = CallModelData(
            model_data=ModelInputData(input=list(items), instructions="sys"),
            agent=None,
            context=None,
        )
        out = strip_legacy_handoffs(data)
        assert out.instructions == "sys"
        assert [
            i.get("name") or i.get("call_id") or i.get("role") for i in out.input
        ] == ["user", "save_memory", "c2", "assistant"]
        assert len(items) == 6  # 不改原列表
        assert len(strip_legacy_handoffs(data).input) == 4  # 幂等

    @pytest.mark.parametrize("label", ["skill_execute", None])
    def test_guard_audit_records_subagent(self, tmp_path, label):
        store = Store(tmp_path / "t.db")
        ctx = ToolContext(
            entrance=Entrance.web,
            session_id="ws",
            engine=PermissionEngine(PERM_YAML),
            store=store,
            send=_no_send,
            confirm_timeout_min=1,
        )
        token, sub = CURRENT_CTX.set(ctx), CURRENT_SUBAGENT.set(label)
        try:
            asyncio.run(guard({"tool": "run_command", "command": "ls"}, "列出目录"))
        finally:
            CURRENT_SUBAGENT.reset(sub)
            CURRENT_CTX.reset(token)
        row = store.conn.execute(
            "SELECT params_json FROM audit_log ORDER BY id DESC"
        ).fetchone()
        params = json.loads(row["params_json"])
        # subagent 排在真实参数之后：控制台只显示 params_json 前 140 字符，不挤掉参数
        if label:
            assert list(params)[-1] == "subagent" and params["subagent"] == label
        else:
            assert "subagent" not in params


# ── 端到端（真实 SDK 运行管线 + 脚本化假模型）──


@pytest.fixture()
def isolated_core(monkeypatch):
    """run_agent 只留真实装配 + 真实运行管线；清单/记忆/MCP 打桩，模型换成假的。"""
    from my_jarvis.agent import core

    box: dict = {}
    monkeypatch.setattr(core, "_model_for", lambda alias, gateway=None: box["model"])
    for name in (
        "_workspace_section",
        "_shortcut_section",
        "_script_section",
        "_devzone_section",
        "skill_prompt_section",
        "memory_prompt",
    ):
        monkeypatch.setattr(core, name, (lambda *a, **k: ""))
    monkeypatch.setattr(core, "_mcp_servers", list)
    monkeypatch.setattr(sysconfig, "lang", lambda: "zh-CN")
    monkeypatch.setattr(core, "_register_secret_env", lambda: None)

    def install(script):
        box["model"] = _RoutingModel(script)
        return box["model"]

    return core, install


def _guarded_context(tmp_path):
    store = Store(tmp_path / "e2e.db")
    ctx = ToolContext(
        entrance=Entrance.web,
        session_id="ws",
        engine=PermissionEngine(PERM_YAML),
        store=store,
        send=_no_send,
        confirm_timeout_min=1,
        workspace_id="ws",
    )
    return store, CURRENT_CTX.set(ctx)


def _audit(store):
    rows = store.conn.execute(
        "SELECT tool_name, decision, exit_code, params_json FROM audit_log ORDER BY id"
    ).fetchall()
    return [
        (r["tool_name"], r["decision"], r["exit_code"], json.loads(r["params_json"]))
        for r in rows
    ]


class TestEndToEnd:
    async def test_orchestrator_delegates_to_executor_and_composes(
        self, tmp_path, isolated_core
    ):
        core, install = isolated_core
        model = install(
            {
                "You are the skill executor": [
                    ("run_command", {"command": "df -h", "timeout": 60}),
                    "df 显示磁盘用了 12G",
                ],
                "You are my jarvis": [
                    [("execute_skill", {"skill_name": None, "task": "看看磁盘空间"})],
                    "磁盘用了 12G，主要在下载目录",
                ],
            }
        )
        store, token = _guarded_context(tmp_path)
        try:
            out = await core.run_agent("看看磁盘")
            assert CURRENT_SUBAGENT.get() is None
        finally:
            CURRENT_CTX.reset(token)
        assert out == "磁盘用了 12G，主要在下载目录"
        assert [c[0] for c in model.calls] == [
            "You are my jarvis",
            "You are the skill executor",
            "You are the skill executor",
            "You are my jarvis",
        ]
        # Orchestrator 自己没有原子工具；嵌套 run 里的调用带着执行 agent 的标签
        assert (
            "run_command" not in model.calls[0][1]
            and "execute_skill" in model.calls[0][1]
        )
        assert model.calls[1][2] == "skill_execute" and model.calls[0][2] is None
        tool_name, decision, exit_code, params = _audit(store)[0]
        assert (tool_name, decision, exit_code, params["subagent"]) == (
            "run_command",
            "allow",
            0,
            "skill_execute",
        )

    async def test_plan_executor_nested_call_keeps_hierarchical_labels(
        self, tmp_path, isolated_core, monkeypatch
    ):
        core, install = isolated_core
        # 一条真实的只读快捷指令：run_shortcut 会过权限闸口、留审计行
        import my_jarvis.gateway.paths as paths
        from my_jarvis.shortcuts import create_shortcut

        monkeypatch.setattr(paths, "SHORTCUTS_DIR", tmp_path / "shortcuts")
        create_shortcut(
            {
                "id": "say-hi",
                "name": "问好",
                "description": "问好",
                "script": {"kind": "shell", "risk": "readonly"},
                "script_text": "echo hi",
            }
        )
        model = install(
            {
                "You are the general task agent": [
                    (
                        "execute_shortcuts",
                        {"shortcut_id": "say-hi", "params_json": "{}"},
                    ),
                    "任务完成",
                ],
                "You are the shortcuts executor": [
                    ("run_shortcut", {"shortcut_id": "say-hi", "params_json": "{}"}),
                    "快捷指令执行完成",
                ],
                "You are my jarvis": [
                    ("execute_task", {"task": "打个招呼"}),
                    "最终答复",
                ],
            }
        )
        store, token = _guarded_context(tmp_path)
        try:
            assert await core.run_agent("打个招呼") == "最终答复"
        finally:
            CURRENT_CTX.reset(token)
        nested = [c for c in model.calls if c[0] != "You are my jarvis"]
        assert [c[2] for c in nested] == [  # 外层标签在嵌套调用结束后恢复
            "task_execute",
            "task_execute>shortcuts_execute",
            "task_execute>shortcuts_execute",
            "task_execute",
        ]
        assert [c[2] for c in model.calls if c[0] == "You are my jarvis"] == [
            None,
            None,
        ]  # Orchestrator 始终无标签
        rows = _audit(store)
        assert [(t, p["subagent"]) for t, _d, _x, p in rows] == [
            ("run_shortcut", "task_execute>shortcuts_execute")
        ]

    async def test_parallel_executors_each_keep_their_own_label(
        self, tmp_path, isolated_core, user_dir
    ):
        core, install = isolated_core
        _write(
            user_dir,
            "slowpoke",
            (
                "name: slowpoke\nkind: executor\ndescription: {zh-CN: 慢执行}\n"
                "instructions: {zh-CN: 你是慢执行 agent}\ntools: [run_command]\n"
                "inputs: [{name: seconds, type: integer, required: true}]\n"
            ),
        )
        _write(user_dir, "jarvis-core", "subagents: [slowpoke, skill_execute]\n")
        model = install(
            {
                "慢执行 agent": [
                    ("run_command", {"command": "sleep 1", "timeout": 5}),
                    "慢执行完成",
                ],
                "You are the skill executor": [
                    ("run_command", {"command": "sleep 1", "timeout": 5}),
                    "skill 完成",
                ],
                "You are my jarvis": [
                    [
                        ("execute_slowpoke", {"seconds": 1}),
                        ("execute_skill", {"task": "睡一下"}),
                    ],
                    "两个都完成",
                ],
            }
        )
        store, token = _guarded_context(tmp_path)
        try:
            t0 = time.monotonic()
            assert await core.run_agent("并行睡") == "两个都完成"
            elapsed = time.monotonic() - t0
            assert {c[0] for c in model.calls} == {
                "慢执行 agent",
                "You are the skill executor",
                "You are my jarvis",
            }
        finally:
            CURRENT_CTX.reset(token)
        assert elapsed < 1.7  # 两个 1 秒的命令并发执行（串行 ≥ 2 秒）
        assert {p["subagent"] for _t, _d, _x, p in _audit(store)} == {
            "slowpoke",
            "skill_execute",
        }
        assert CURRENT_SUBAGENT.get() is None

    async def test_denied_tool_is_reported_through_the_executor(
        self, tmp_path, isolated_core
    ):
        """嵌套 run 里的权限拒绝：工具自己回拒绝文案 → 执行 agent 如实回报 → Orchestrator 转述。"""
        core, install = isolated_core
        model = install(
            {
                "You are the skill executor": [
                    ("run_command", {"command": "rm -rf /tmp/never", "timeout": 5}),
                    "删除被拒绝了",
                ],
                "You are my jarvis": [
                    [("execute_skill", {"skill_name": None, "task": "删掉它"})],
                    "删除操作需要你确认，未执行。",
                ],
            }
        )
        # send=None：需要确认时直接按未批准处理，不挂起等待
        store = Store(tmp_path / "e2e.db")
        ctx = ToolContext(
            entrance=Entrance.web,
            session_id="ws",
            engine=PermissionEngine(PERM_YAML),
            store=store,
            send=None,
            confirm_timeout_min=1,
        )
        token = CURRENT_CTX.set(ctx)
        try:
            assert await core.run_agent("删掉它") == "删除操作需要你确认，未执行。"
        finally:
            CURRENT_CTX.reset(token)
        assert (
            model.calls[1][2] == "skill_execute"
        )  # 拒绝时执行 agent 的标签随调用回到 Orchestrator
        row = _audit(store)[0]
        assert (
            row[0] == "run_command"
            and row[1] == "confirm"
            and row[3]["subagent"] == "skill_execute"
        )

    async def test_model_echoing_a_legacy_handoff_tool_self_corrects(
        self, tmp_path, isolated_core
    ):
        """旧习惯：模型又发了一个 transfer_to_* 工具调用——回"工具不存在"让它纠正，不让整轮失败。"""
        core, install = isolated_core
        model = install(
            {
                "You are my jarvis": [
                    ("transfer_to_shell_agent", {}),
                    ("execute_skill", {"skill_name": None, "task": "看看磁盘"}),
                    "磁盘用了 12G",
                ],
                "You are the skill executor": [
                    ("run_command", {"command": "df -h", "timeout": 60}),
                    "ok",
                ],
            }
        )
        token = _guarded_context(tmp_path)[1]  # 只需要一个带权限闸口的运行上下文
        try:
            assert await core.run_agent("看看磁盘") == "磁盘用了 12G"
        finally:
            CURRENT_CTX.reset(token)
        assert [c[0] for c in model.calls][:3] == [
            "You are my jarvis",
            "You are my jarvis",
            "You are the skill executor",
        ]


# ── HTTP ──


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_HOME", str(tmp_path))
    import my_jarvis.gateway.paths as paths

    importlib.reload(paths)
    import my_jarvis.gateway.session as session_mod

    importlib.reload(session_mod)
    import my_jarvis.tools.memory as memory_mod

    importlib.reload(memory_mod)
    import my_jarvis.gateway.router as router_mod

    importlib.reload(router_mod)
    import my_jarvis.gateway.app as app_mod

    importlib.reload(app_mod)

    async def fake_run_agent(text, script_tools=None, session=None, workspace=None):
        return f"echo: {text}"

    monkeypatch.setattr(router_mod, "run_agent", fake_run_agent)
    from my_jarvis.agent import core

    monkeypatch.setattr(core, "run_agent", fake_run_agent)
    from fastapi.testclient import TestClient

    with TestClient(app_mod.app) as c:
        yield c, app_mod, paths


class TestSubagentsAPI:
    def test_list_requires_token(self, client):
        c, _app_mod, _paths = client
        assert c.get("/api/subagents").status_code == 401

    def test_lists_defs_and_reports_errors_immediately(self, client, tmp_path):
        c, app_mod, paths = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        listing = c.get("/api/subagents", headers=h).json()
        assert listing["errors"] == {}
        names = {i["name"]: i for i in listing["items"]}
        assert names["jarvis-core"]["kind"] == "orchestrator"
        assert {i["name"] for i in listing["items"]} == {"jarvis-core", *EXECUTORS}
        assert Path(paths.SUBAGENTS_DIR) == tmp_path / "subagents"
        _write(tmp_path / "subagents", "broken", "name: broken\n")
        listing = c.get("/api/subagents", headers=h).json()  # 每次请求重新加载
        assert "user:broken.yaml" in listing["errors"]

    def test_crud_round_trip(self, client, tmp_path):
        """管理页闭环：GET 详情 → PUT 保存（校验失败 400）→ 清单可见 → DELETE 还原。"""
        c, app_mod, paths = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        base = paths.SUBAGENTS_DIR

        # 详情：内置定义给内置原文
        d = c.get("/api/subagents/task_execute", headers=h)
        assert d.status_code == 200
        assert d.json()["source"] == "builtin"
        assert "name: task_execute" in d.json()["yaml"]
        assert c.get("/api/subagents/no-such", headers=h).status_code == 404

        # 新建自定义定义
        r = c.put(
            "/api/subagents/research_helper",
            headers=h,
            json={"yaml_text": CUSTOM_AGENT},
        )
        assert r.status_code == 200
        assert (base / "research_helper.yaml").exists()
        d = c.get("/api/subagents/research_helper", headers=h).json()
        assert d["source"] == "user" and d["overridden"] is False
        items = {
            i["name"]: i for i in c.get("/api/subagents", headers=h).json()["items"]
        }
        assert items["research_helper"]["source"] == "user"

        # 覆盖内置：校验失败（未知工具）400 且不落盘
        r = c.put(
            "/api/subagents/skill_execute",
            headers=h,
            json={"yaml_text": "name: skill_execute\ntools: [nope]\n"},
        )
        assert r.status_code == 400
        assert not (base / "skill_execute.yaml").exists()
        # 校验通过的最小覆盖落盘
        r = c.put(
            "/api/subagents/skill_execute",
            headers=h,
            json={"yaml_text": "name: skill_execute\nmax_turns: 13\n"},
        )
        assert r.status_code == 200
        items = {
            i["name"]: i for i in c.get("/api/subagents", headers=h).json()["items"]
        }
        assert items["skill_execute"]["max_turns"] == 13
        assert items["skill_execute"]["overridden"] is True

        # 删除：自定义定义删除；内置覆盖还原
        assert c.delete("/api/subagents/skill_execute", headers=h).status_code == 200
        assert not (base / "skill_execute.yaml").exists()
        assert c.delete("/api/subagents/research_helper", headers=h).status_code == 200
        assert c.delete("/api/subagents/research_helper", headers=h).status_code == 404

    def test_main_agent_guards_api(self, client):
        """主 Agent 的锁定在 API 层同样生效：禁用/删除 400、kind 改坏 400、
        新增第二个调度中心 400。"""
        c, app_mod, paths = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        assert (
            c.post(
                "/api/subagents/jarvis-core/status",
                headers=h,
                json={"status": "disabled"},
            ).status_code
            == 400
        )
        assert c.delete("/api/subagents/jarvis-core", headers=h).status_code == 400
        assert (
            c.put(
                "/api/subagents/jarvis-core",
                headers=h,
                json={"yaml_text": "name: jarvis-core\nkind: executor\n"},
            ).status_code
            == 400
        )
        assert (
            c.put(
                "/api/subagents/usurper",
                headers=h,
                json={
                    "yaml_text": "name: usurper\nkind: orchestrator\ntitle: x\n"
                    "instructions:\n  zh-CN: |\n    x\n"
                },
            ).status_code
            == 400
        )
        # 正常覆盖（只改字段）仍然可用
        assert (
            c.put(
                "/api/subagents/jarvis-core",
                headers=h,
                json={"yaml_text": "name: jarvis-core\nmax_turns: 9\n"},
            ).status_code
            == 200
        )
        assert not (paths.SUBAGENTS_DIR / "usurper.yaml").exists()

    def test_status_toggle_endpoint(self, client):
        c, app_mod, paths = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        r = c.post(
            "/api/subagents/skill_execute/status",
            headers=h,
            json={"status": "disabled"},
        )
        assert r.status_code == 200
        assert (paths.SUBAGENTS_DIR / "skill_execute.yaml").exists()
        items = {
            i["name"]: i for i in c.get("/api/subagents", headers=h).json()["items"]
        }
        assert items["skill_execute"]["enabled"] is False
        assert (
            c.post(
                "/api/subagents/skill_execute/status",
                headers=h,
                json={"status": "paused"},
            ).status_code
            == 400
        )
        assert (
            c.post(
                "/api/subagents/no-such/status", headers=h, json={"status": "disabled"}
            ).status_code
            == 400
        )
        c.post(
            "/api/subagents/skill_execute/status", headers=h, json={"status": "active"}
        )

    def test_status_exposes_feature_flags(self, client, tmp_path):
        """features 段驱动控制台导航显隐：缺省调试关/开发区开，改配置即时反映。"""
        c, app_mod, paths = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        assert c.get("/api/status", headers=h).json()["features"] == {
            "debug": False,
            "devzones": True,
            "bots": True,
        }
        paths.CONFIG_DIR.mkdir(exist_ok=True)
        (paths.CONFIG_DIR / "jarvis.yaml").write_text(
            "system:\n  debug: true\n  devzones: false\n", encoding="utf-8"
        )
        assert c.get("/api/status", headers=h).json()["features"] == {
            "debug": True,
            "devzones": False,
            "bots": True,
        }

    def test_devzones_toggle_guards_the_api(self, client, tmp_path):
        c, app_mod, paths = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        assert c.get("/api/devzones", headers=h).status_code == 200  # 默认开
        paths.CONFIG_DIR.mkdir(exist_ok=True)
        (paths.CONFIG_DIR / "jarvis.yaml").write_text(
            "system:\n  devzones: false\n", encoding="utf-8"
        )
        assert c.get("/api/devzones", headers=h).status_code == 404
        assert c.get("/api/devzones/anything", headers=h).status_code == 404
        assert c.post("/api/devzones", headers=h, json={"id": "x"}).status_code == 404
        assert (
            c.post(
                "/api/devzones/x/run", headers=h, json={"agent": "a", "prompt": "p"}
            ).status_code
            == 404
        )

    def test_debug_endpoints_require_debug_mode(self, client, tmp_path):
        c, app_mod, paths = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        assert c.get("/api/debug/calls", headers=h).status_code == 404  # 调试关
        assert c.get("/api/debug/react", headers=h).status_code == 404
        assert c.get("/api/debug/detail?id=x", headers=h).status_code == 404

        paths.CONFIG_DIR.mkdir(exist_ok=True)
        (paths.CONFIG_DIR / "jarvis.yaml").write_text(
            "system:\n  debug: true\n", encoding="utf-8"
        )
        paths.LOG_DIR.mkdir(exist_ok=True)
        records = [
            {
                "ts": "2026-12-07T10:00:00",
                "kind": "openai-req",
                "model": "m1",
                "messages": 3,
                "tools": 5,
                "stream": False,
                "session": "ws-a",
                "payload": {"secret": "should-not-leak"},
            },
            {
                "ts": "2026-12-07T10:00:01",
                "kind": "openai-res",
                "status": 200,
                "elapsed_ms": 120,
                "session": "ws-a",
                "usage": {"prompt_tokens": 10, "completion_tokens": 5},
                "payload": {"x": 1},
            },
            {
                "ts": "2026-12-07T10:00:02",
                "kind": "openai-res",
                "status": 200,
                "session": "ws-b",
                "payload": {"x": 2},
            },
            {
                "ts": "2026-12-07T10:00:03",
                "kind": "react-req",
                "model": "m1",
                "context_chars": 99,
                "session": "ws-a",
                "steps": ["[user/1] 用户: hi"],
            },
            {
                "ts": "2026-12-07T10:00:04",
                "kind": "react-res",
                "status": 200,
                "session": "ws-b",
                "usage": {"prompt_tokens": 10},
                "steps": ["💬 Final: done"],
            },
            "not-json",
        ]
        (paths.LOG_DIR / "ai-debug.log").write_text(
            "\n".join(json.dumps(r, ensure_ascii=False) for r in records) + "\n",
            encoding="utf-8",
        )
        calls = c.get("/api/debug/calls", headers=h)
        assert calls.status_code == 200
        calls = calls.json()
        assert [x["kind"] for x in calls] == [
            "openai-req",
            "openai-res",
            "openai-res",
        ]
        assert all("payload" not in x for x in calls)  # 完整 payload 不出网关
        react = c.get("/api/debug/react", headers=h).json()
        assert [x["kind"] for x in react] == ["react-req", "react-res"]
        assert react[0]["steps"] == ["[user/1] 用户: hi"]
        # limit 裁剪：只回最近的 n 条
        assert [
            x["kind"] for x in c.get("/api/debug/calls?limit=1", headers=h).json()
        ] == ["openai-res"]
        # 按会话过滤（工作区对话的 session = workspace id）
        assert [
            x["ts"] for x in c.get("/api/debug/calls?session=ws-a", headers=h).json()
        ] == ["2026-12-07T10:00:00", "2026-12-07T10:00:01"]
        assert [
            x["ts"] for x in c.get("/api/debug/react?session=ws-b", headers=h).json()
        ] == ["2026-12-07T10:00:04"]
        assert c.get("/api/debug/calls?session=ws-none", headers=h).json() == []
        # 详情按 id 取完整报文：真实的 payload 回得来，未知 id 404
        detail = c.get("/api/debug/detail?id=" + calls[0]["id"], headers=h)
        assert detail.status_code == 200
        assert detail.json()["payload"] == {"secret": "should-not-leak"}
        assert detail.json()["session"] == "ws-a"
        assert c.get("/api/debug/detail?id=nope", headers=h).status_code == 404


def test_aidebug_records_the_calling_agent(monkeypatch):
    from my_jarvis.agent import aidebug

    seen: list[dict] = []
    monkeypatch.setattr(aidebug, "_dump", lambda record: seen.append(record))

    class _Request:
        url = "https://relay.example/v1/chat/completions"
        content = json.dumps({"model": "m", "messages": [], "tools": []}).encode(
            "utf-8"
        )

    async def _aread():
        return _Request.content

    _Request.aread = _aread
    monkeypatch.setattr(aidebug, "debug_enabled", lambda: True)
    token = CURRENT_SUBAGENT.set("task_execute>shortcuts_execute")
    ctx_token = CURRENT_CTX.set(SimpleNamespace(session_id="ws-1"))
    try:
        asyncio.run(aidebug._on_request(_Request()))
    finally:
        CURRENT_SUBAGENT.reset(token)
        CURRENT_CTX.reset(ctx_token)
    assert seen[0]["subagent"] == "task_execute>shortcuts_execute"
    assert seen[0]["session"] == "ws-1"  # 会话归属：工作区对话 = workspace id


def test_aidebug_recent_calls_filter_by_session(monkeypatch, tmp_path):
    """recent_calls/recent_react 按 session 过滤（过滤在 limit 截取之前）。"""
    from my_jarvis.agent import aidebug
    from my_jarvis.gateway import paths

    monkeypatch.setattr(paths, "LOG_DIR", tmp_path)
    records = [
        {"ts": "t1", "kind": "openai-req", "session": "ws-1", "payload": {"p": 1}},
        {"ts": "t2", "kind": "openai-res", "session": "ws-2"},
        {"ts": "t3", "kind": "openai-res", "session": "ws-1"},
        {"ts": "t4", "kind": "react-req", "session": "ws-1", "steps": ["s"]},
        {"ts": "t5", "kind": "react-req", "session": "ws-2", "steps": ["s"]},
    ]
    (tmp_path / "ai-debug.log").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in records) + "\n",
        encoding="utf-8",
    )
    calls = aidebug.recent_calls(session="ws-1")
    assert [r["ts"] for r in calls] == ["t1", "t3"]  # 时间正序、只留该会话
    assert all("payload" not in r for r in calls)
    assert all(r.get("id") for r in calls)  # 每条带 id（详情接口按 id 定位）
    detail = aidebug.call_detail(calls[0]["id"])
    assert detail is not None and detail["payload"] == {"p": 1}  # 完整报文取回
    assert aidebug.call_detail("no-such-id") is None
    assert [r["ts"] for r in aidebug.recent_calls(limit=1, session="ws-1")] == ["t3"]
    assert [r["ts"] for r in aidebug.recent_react(session="ws-2")] == ["t5"]
    assert len(aidebug.recent_calls()) == 3  # 不过滤 = 全部


def test_paths_ensure_subagents_dir(tmp_path, monkeypatch):
    import my_jarvis.gateway.paths as paths

    monkeypatch.setenv("JARVIS_HOME", str(tmp_path))
    importlib.reload(paths)
    paths.ensure_dirs()
    assert (tmp_path / "subagents").is_dir()


def test_final_answer_and_executor_result_contracts_are_present():
    from my_jarvis.subagents import load

    agents = load("en")
    core = agents.orchestrator().instructions_for("en")
    for phrase in (
        "Lead with the result or conclusion",
        "Match the user's language",
        "Do not paste raw tool output",
        "result → changes → verification → next step",
        "what failed → impact → attempted actions",
    ):
        assert phrase in core, phrase

    task = agents.get("task_execute").instructions_for("en")
    for phrase in (
        "Result contract for the orchestrator",
        "status (success|partial|failed)",
        "The orchestrator composes the user-facing answer",
    ):
        assert phrase in task, phrase
