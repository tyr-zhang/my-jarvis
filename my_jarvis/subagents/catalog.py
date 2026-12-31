"""工具目录：子 agent 定义（YAML）里的 `tools:` 名字 → FunctionTool 对象。

子 agent 定义只写工具名，不写代码；装配时按名从这里取。`run_script` 不在静态目录里——
它由 scripts 注册器按当前 active 工作流动态生成（`build_script_tools`），装配时经
`script_tools` 传入、按名并入。
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from my_jarvis.tools.assets import request_distillation
from my_jarvis.tools.assistant import create_schedule, save_to_notebook
from my_jarvis.tools.browser import browser_explore, solidify_browser
from my_jarvis.tools.browser_session import browser_session
from my_jarvis.tools.codegraph import (
    codegraph_affected,
    codegraph_callees,
    codegraph_callers,
    codegraph_context,
    codegraph_explore,
    codegraph_files,
    codegraph_impact,
    codegraph_node,
    codegraph_query,
    codegraph_status,
)
from my_jarvis.tools.devagents import code_agent_status, create_goal, run_code_agent
from my_jarvis.tools.documents import read_document
from my_jarvis.tools.files import (
    edit_file,
    glob_files,
    grep_files,
    read_file,
    write_file,
)
from my_jarvis.tools.images import read_image
from my_jarvis.tools.knowledge import (
    knowledge_add_repo,
    knowledge_list_repos,
    knowledge_sync_all,
    knowledge_sync_repo,
)
from my_jarvis.tools.memory import delete_memory, save_memory, search_memory
from my_jarvis.tools.shell import make_candidate, run_command
from my_jarvis.tools.shortcuts import run_shortcut
from my_jarvis.tools.skills import read_skill_file, use_skill
from my_jarvis.tools.sop import propose_asset, propose_sop
from my_jarvis.tools.ui import UI_TOOLS
from my_jarvis.tools.web import web_fetch

TOOL_CATALOG: dict[str, Any] = {}


def _register(*tools: Any) -> None:
    for tool in tools:
        if tool.name in TOOL_CATALOG:
            raise RuntimeError(f"duplicate tool name in catalog: {tool.name}")
        TOOL_CATALOG[tool.name] = tool


_register(
    run_command,
    read_file,
    write_file,
    edit_file,
    glob_files,
    grep_files,
    read_document,
    web_fetch,
    create_schedule,
    save_to_notebook,
    make_candidate,
    propose_sop,
    propose_asset,
    request_distillation,
    use_skill,
    read_skill_file,
    run_shortcut,
    browser_explore,
    browser_session,
    solidify_browser,
    *UI_TOOLS,
    run_code_agent,
    create_goal,
    code_agent_status,
    save_memory,
    search_memory,
    delete_memory,
    read_image,
    codegraph_files,
    codegraph_status,
    codegraph_query,
    codegraph_explore,
    codegraph_context,
    codegraph_node,
    codegraph_callers,
    codegraph_callees,
    codegraph_impact,
    codegraph_affected,
    knowledge_list_repos,
    knowledge_add_repo,
    knowledge_sync_repo,
    knowledge_sync_all,
)

DYNAMIC_TOOLS = frozenset({"run_script"})


def resolve_tools(
    names: Iterable[str], script_tools: Iterable[Any] = ()
) -> tuple[list[Any], list[str]]:
    """按名解析工具。返回 (工具对象列表, 解析不到的名字)。

    `script_tools` 里的工具按名并入（同名优先于静态目录），所以 `run_script`
    只有在调用方传入了当前工作流生成的工具时才解析得到。
    """
    dynamic = {t.name: t for t in script_tools}
    tools: list[Any] = []
    missing: list[str] = []
    for name in names:
        tool = dynamic.get(name) or TOOL_CATALOG.get(name)
        if tool is None:
            missing.append(name)
        else:
            tools.append(tool)
    return tools, missing
