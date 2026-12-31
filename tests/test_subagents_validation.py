"""子 agent 定义的畸形取值：一个写坏的用户文件只能被报告，不能让对话跟着失败。

load() 的约定是"记进 errors、跳过或回退内置"。但 parse_def 对某些畸形取值会抛
DefError 以外的异常，只接 DefError 的调用方就会被带崩——每轮对话都失败、
GET /api/subagents 返回 500；另一些取值通过了校验，却让每次装配都抛错。
"""

from __future__ import annotations

import pytest

from my_jarvis.gateway import paths
from my_jarvis.subagents.definition import DefError, parse_def
from my_jarvis.subagents.registry import build, load

EXECUTORS = [
    "skill_execute",
    "shortcuts_execute",
    "workflow_execute",
    "task_execute",
    "deck_execute",
    "knowledge_distill",
    "knowledge_base",
]
HELPER = "name: helper\ndescription: {zh-CN: x}\ninstructions: {zh-CN: x}\n"
VALID = {
    "name": "helper",
    "description": {"zh-CN": "x"},
    "instructions": {"zh-CN": "x"},
}

# (文件内容, 报错里应出现的片段)。前几项让 load() 直接抛异常，带下划线 / null / true
# 的入参名则通过校验、到装配时才炸——所以每个用例都走一遍真实的装配。
CASES = [
    pytest.param(HELPER + "tool_name: 123\n", "tool_name", id="tool_name-number"),
    pytest.param(HELPER + "tool_name: 2026-12-07\n", "tool_name", id="tool_name-date"),
    pytest.param(
        HELPER + "tool_name: [execute_me]\n", "tool_name", id="tool_name-list"
    ),
    pytest.param(
        HELPER + "inputs: [{name: task, type: [string]}]\n", "type", id="type-list"
    ),
    pytest.param(HELPER + "inputs: [{name: _task}]\n", "下划线", id="name-underscore"),
    pytest.param(HELPER + "inputs: [{name: null}]\n", "inputs", id="name-null"),
    pytest.param(HELPER + "inputs: [{name: true}]\n", "inputs", id="name-bool"),
]


@pytest.fixture()
def user_dir():
    paths.SUBAGENTS_DIR.mkdir(parents=True, exist_ok=True)  # conftest 已指到 tmp
    return paths.SUBAGENTS_DIR


@pytest.mark.parametrize("body, fragment", CASES)
def test_malformed_user_values_are_reported_not_crashing(user_dir, body, fragment):
    # 调度中心引用它：畸形定义因此会走到真实的装配里
    (user_dir / "jarvis-core.yaml").write_text(
        f"subagents: [{', '.join(EXECUTORS)}, helper]\n", encoding="utf-8"
    )
    (user_dir / "helper.yaml").write_text(body, encoding="utf-8")

    agents = load("zh-CN")  # 改之前：tool_name / type 的几种取值在这里抛 TypeError
    assert agents.get("helper") is None
    assert any(
        key == "user:helper.yaml" and fragment in why
        for key, why in agents.errors.items()
    ), agents.errors
    assert {d.name for d in agents.executors()} == set(EXECUTORS)  # 内置不受影响

    built = build(platform="darwin")  # 改之前：下划线 / null / true 的入参名在这里抛错
    assert "helper" not in built.executor_tools
    assert "execute_helper" not in {t.name for t in built.orchestrator.tools}
    # workflow_execute 需要 run_script（此处未传）→ 装配缺位；deck_execute 随内置清单在场
    assert sorted(built.executor_tools) == [
        "deck_execute",
        "knowledge_base",
        "knowledge_distill",
        "shortcuts_execute",
        "skill_execute",
        "task_execute",
    ]


def test_malformed_override_of_a_builtin_falls_back(user_dir):
    (user_dir / "skill_execute.yaml").write_text("tool_name: 123\n", encoding="utf-8")

    agents = load("zh-CN")  # 改之前：回退分支同样只接 DefError，这里抛 TypeError
    skill = agents.get("skill_execute")
    assert skill.tool_name == "execute_skill" and "run_command" in skill.tools
    assert any(
        key == "user:skill_execute.yaml" and "回退内置" in why
        for key, why in agents.errors.items()
    ), agents.errors
    assert (
        build(platform="darwin").executor_tools["skill_execute"].name == "execute_skill"
    )


def test_input_and_tool_names_still_accept_normal_values():
    d = parse_def(
        {
            **VALID,
            "tool_name": "e" * 64,
            "inputs": [{"name": "skill_name2", "type": "string", "required": False}],
        },
        source="user",
    )
    assert d.tool_name == "e" * 64 and [x["name"] for x in d.inputs] == ["skill_name2"]


@pytest.mark.parametrize(
    "extra",
    [
        {"tool_name": "e" * 65},  # 超过模型提供方的函数名长度上限
        {"name": "n" * 60},  # 缺省 tool_name 是 execute_<name>，跟着超长
    ],
)
def test_tool_name_longer_than_the_provider_limit_is_rejected(extra):
    with pytest.raises(DefError, match="64"):
        parse_def({**VALID, **extra}, source="user")


# ── description 可省略（执行 agent 的工具描述回退到 title）──


def test_executor_without_description_falls_back_to_title():
    d = parse_def(
        {"name": "helper", "kind": "executor", "instructions": {"zh-CN": "x"}},
        source="user",
    )
    assert d.description == {}
    # title 缺省等于 name；description_for 沿 title 回退，工具描述永不为空
    assert d.description_for("zh-CN") == "helper"
    titled = parse_def(
        {
            "name": "helper",
            "title": "帮手",
            "kind": "executor",
            "instructions": {"zh-CN": "x"},
        },
        source="user",
    )
    assert titled.description_for("en") == "帮手"


# ── instructions 纯字符串（不再必须写 en: |）──


def test_plain_string_instructions_apply_to_every_language():
    d = parse_def({**VALID, "instructions": "You are a helper."}, source="user")
    assert d.instructions == {"en": "You are a helper."}
    assert d.instructions_for("en") == "You are a helper."
    assert d.instructions_for("zh-CN") == "You are a helper."
    assert d.instructions_for("zh-TW") == "You are a helper."


def test_plain_string_instructions_override_replaces_builtin_languages(user_dir):
    """纯字符串覆盖内置定义：整体替换（所有语言换成这一份），合并后仍合法。"""
    (user_dir / "skill_execute.yaml").write_text(
        "instructions: |\n  One prompt for all languages.\n", encoding="utf-8"
    )
    agents = load("zh-CN")
    skill = agents.get("skill_execute")
    assert not agents.errors.get("user:skill_execute.yaml"), agents.errors
    assert skill.instructions == {"en": "One prompt for all languages.\n"}
    assert skill.instructions_for("zh-CN").startswith("One prompt for all languages.")


@pytest.mark.parametrize("bad", ["", "   ", {"en": ""}, {"en": None}, 123, []])
def test_invalid_instructions_still_rejected(bad):
    with pytest.raises(DefError):
        parse_def({**VALID, "instructions": bad}, source="user")


# ── gateway 字段（agent 自定义模型网关，缺省不配置）──


def test_model_id_field_roundtrip_and_default():
    d = parse_def({**VALID, "model_id": "relay-b"}, source="user")
    assert d.gateway == "relay-b"  # 内部槽位沿用；brief 以 model_id 暴露
    assert parse_def(VALID, source="user").gateway is None
    b = parse_def(VALID, source="user").brief()
    assert "model_id" in b and "gateway" not in b
    # 旧字段名 gateway 仍作为别名被接受
    assert (
        parse_def({**VALID, "gateway": "old-name"}, source="user").gateway == "old-name"
    )


@pytest.mark.parametrize(
    "bad", [123, "", "-gw", "_gw", "gw has space", "g" * 65, {"name": "gw"}]
)
def test_invalid_model_id_rejected(bad):
    with pytest.raises(DefError, match="model_id"):
        parse_def({**VALID, "model_id": bad}, source="user")


def test_skills_field_three_states_and_roundtrip():
    # 缺省 → None（= 全部 active 技能）
    d = parse_def(VALID, source="user")
    assert d.skills is None and d.brief()["skills"] is None
    # 显式空列表 = 无技能；非空 = 白名单（去重保序）；brief 序列化保留三态
    d = parse_def({**VALID, "skills": []}, source="user")
    assert d.skills == [] and d.brief()["skills"] == []
    d = parse_def({**VALID, "skills": ["b", "a", "b"]}, source="user")
    assert d.skills == ["b", "a"] and d.brief()["skills"] == ["b", "a"]
    # 不校验是否已安装：技能可事后卸载，定义必须始终可加载
    assert parse_def({**VALID, "skills": ["not-installed"]}, source="user").skills == [
        "not-installed"
    ]


@pytest.mark.parametrize("bad", ["name", 123, [""], [None], [{"name": "s"}], [True]])
def test_invalid_skills_rejected(bad):
    with pytest.raises(DefError, match="skills"):
        parse_def({**VALID, "skills": bad}, source="user")
