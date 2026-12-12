"""deck 设计师 agent（M1）：
- read_image 工具：本地图片 → ToolOutputImage（data URL）；错误路径回文本
- deck_execute / jarvis-core 装配：执行工具解析、路由接线
- notebooks 派发切换：task 文本契约（execute_deck + 技能内联 + QA 中间文件约束)
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from agents.tool import ToolOutputImage, ToolOutputText

from my_jarvis.tools.images import _MAX_BYTES, read_image

# ── read_image ──


async def _invoke_read_image(**args: str):
    """走 SDK 的工具调用入口（on_invoke_tool）。运行管线会在上下文上挂这几个属性，
    直接调用时手工补齐（模式同 tests/test_agent_runtime.py）。"""
    from agents.run_context import RunContextWrapper

    ctx = RunContextWrapper(context=None)
    ctx.tool_name = "read_image"
    ctx._function_tool_arguments = None
    ctx.run_config = None
    return await read_image.on_invoke_tool(ctx, json.dumps(args))


@pytest.mark.asyncio
async def test_read_image_returns_data_uri(tmp_path: Path):
    import base64

    p = tmp_path / "slide-01.png"
    raw = b"\x89PNG\r\n\x1a\n" + b"fake-image-bytes"
    p.write_bytes(raw)
    out = await _invoke_read_image(path=str(p))
    assert isinstance(out, ToolOutputImage)
    assert out.image_url.startswith("data:image/png;base64,")
    # data URI 解回后与原文件逐字节一致
    encoded = out.image_url.split(",", 1)[1]
    assert base64.b64decode(encoded) == raw
    assert out.detail == "auto"  # 缺省透传 auto（SDK 语义等价）


@pytest.mark.asyncio
async def test_read_image_jpeg_suffix_and_detail(tmp_path: Path):
    p = tmp_path / "slide-02.jpg"
    p.write_bytes(b"\xff\xd8\xe0 fake-jpeg")
    out = await _invoke_read_image(path=str(p), detail="low")
    assert isinstance(out, ToolOutputImage)
    assert out.image_url.startswith("data:image/jpeg;base64,")
    assert out.detail == "low"


@pytest.mark.asyncio
async def test_read_image_rejects_non_image_suffix(tmp_path: Path):
    p = tmp_path / "notes.txt"
    p.write_text("secret", encoding="utf-8")
    out = await _invoke_read_image(path=str(p))
    assert isinstance(out, ToolOutputText) and "不支持的图片格式" in out.text


@pytest.mark.asyncio
async def test_read_image_missing_file(tmp_path: Path):
    out = await _invoke_read_image(path=str(tmp_path / "nope.png"))
    assert isinstance(out, ToolOutputText) and "不存在" in out.text


@pytest.mark.asyncio
async def test_read_image_size_cap(tmp_path: Path, monkeypatch):
    monkeypatch.setattr("my_jarvis.tools.images._MAX_BYTES", 8)
    p = tmp_path / "big.png"
    p.write_bytes(b"x" * 16)
    out = await _invoke_read_image(path=str(p))
    assert isinstance(out, ToolOutputText) and "图片过大" in out.text


def test_read_image_size_constant_covers_slide_renders():
    # 150dpi 的整页渲染图远小于上限；上限存在是为了防误传巨型文件
    assert _MAX_BYTES >= 5 * 1024 * 1024


# ── 装配：deck_execute 定义可加载、工具可解析、路由已接线 ──


def _load_bundle():
    from my_jarvis.subagents import load

    return load("zh-CN")


def test_deck_execute_loads_as_executor():
    agents = _load_bundle()
    assert agents.errors == {}
    deck = agents.get("deck_execute")
    assert deck is not None and deck.kind == "executor"
    assert deck.tool_name == "execute_deck"
    assert set(deck.instructions) == {"en"}
    assert "read_image" in deck.tools and "run_command" in deck.tools


def test_deck_tools_resolve_in_catalog():
    from my_jarvis.subagents.catalog import TOOL_CATALOG, resolve_tools

    assert "read_image" in TOOL_CATALOG
    tools, missing = resolve_tools(
        ["use_skill", "read_skill_file", "run_command", "read_image"]
    )
    assert missing == [] and len(tools) == 4


def test_jarvis_core_routes_to_deck():
    agents = _load_bundle()
    orch = agents.orchestrator()
    assert "deck_execute" in orch.subagents
    assert "execute_deck" in orch.instructions["en"]


def test_deck_executor_tools_resolve_in_bundle():
    # 装配层面：deck_execute 的 tools + read_image 都能解析（registry 会对
    # 解析不到的名字告警——errors 必须为空）
    agents = _load_bundle()
    assert agents.errors == {}


# ── notebooks 派发切换：task 文本契约 ──


class _FakeSkill:
    name = "pptx"
    body = "PPTX 方法论标记甲乙丙"
    root = Path("/fake/skills/pptx")


def test_gen_task_contract_mentions_execute_deck_flow(tmp_path: Path):
    from my_jarvis.notebooks.generate import _gen_task

    class _NB:
        artifacts_dir = tmp_path

    task = _gen_task(
        _NB(), "ppt", _FakeSkill(), "面向管理层", "资料正文", "deck-x.pptx"
    )
    assert "【技能：pptx】" in task and "PPTX 方法论标记甲乙丙" in task
    # 产物契约不变：产物 + meta.json
    assert "deck-x.pptx" in task and "meta.json" in task
    # QA 渲染中间文件进临时目录，不进产物目录
    assert "临时" in task and "不要写进本目录" in task
    assert str(_FakeSkill.root) in task
    # 需要图示时引导用引擎原生能力表达，画图技能只走封面/章节艺术通道（canvas-design）
    assert (
        "use_skill" in task
        and "canvas-design" in task
        and "fireworks-tech-graph" in task
    )
    # 诚实契约：标准渲染通道没有内容级图片钩子，任务文本必须明说，防止执行代理空耗轮数
    assert "没有图片字段" in task and "不支持向内容页" in task
    # 执行配方：禁读引擎源码 + 产物路径硬约束（真实失败教训：40 轮全烧在读 html_engine.js）
    assert "禁止通读引擎/框架实现源码" in task and "ls 确认产物文件存在" in task


def test_gen_prompt_dispatches_execute_deck():
    from my_jarvis.notebooks.generate import _gen_prompt

    prompt = _gen_prompt("任务全文")
    assert "execute_deck" in prompt
    assert "不要自己动手做任务本身" in prompt
    assert "―― 任务开始 ――" in prompt and "任务全文" in prompt


def test_gen_task_html_kind_demands_visual_body(tmp_path: Path):
    """html_ppt 分支不得把「标题+要点列表」定为页面主体——与图优先契约一致。"""
    from my_jarvis.notebooks.generate import _gen_task

    class _NB:
        artifacts_dir = tmp_path

    task = _gen_task(
        _NB(), "html_ppt", _FakeSkill(), "面向管理层", "资料正文", "deck-x.html"
    )
    assert "结论式标题" in task and "结构化版式或原生图表" in task
    assert "要点列表仅作补充" in task
