"""知识库代码查询工具：包装本机 codegraph CLI 的只读查询命令。

只暴露查询类命令（files/status/query/explore/context/node/callers/callees/impact/
affected），索引 `.codegraph/` 由代码同步流程自动更新（init -y / sync -q），不是 agent 工具。
所有工具声明 risk=readonly 过 guard 审计；外部仓库内容经 wrap_untrusted 作为数据边界。
"""

from __future__ import annotations

from agents import function_tool

from my_jarvis.knowledge import graph
from my_jarvis.knowledge.registry import KnowledgeError
from my_jarvis.tools.context import CURRENT_CTX, PermissionDenied, guard, mark_tainted
from my_jarvis.tools.offload import offload_if_large, wrap_untrusted


async def _query(
    tool_name: str,
    command: str,
    repo_id: str,
    options: dict | None = None,
    positionals: list[str] | None = None,
) -> str:
    try:
        row_id = await guard(
            {"tool": tool_name, "repo_id": repo_id, "risk": "readonly"},
            f"读取知识库 {repo_id}：codegraph {command}",
        )
    except PermissionDenied as e:
        return f"权限拒绝：{e}"
    try:
        result = await graph.run_query(command, repo_id, options, positionals)
    except (KnowledgeError, ValueError) as e:
        return f"参数错误：{e}"
    ctx = CURRENT_CTX.get()
    if ctx and row_id is not None:
        ctx.store.audit_set_result(
            row_id,
            result["exit_code"]
            if result["exit_code"] is not None
            else (0 if result["ok"] else 1),
            result["duration_ms"],
        )
    text = f"[知识库 {repo_id} · codegraph {command}]\n{result['output']}"
    if result["hint"]:
        text += f"\n提示：{result['hint']}"
    mark_tainted(f"codegraph:{repo_id}")
    wrapped = wrap_untrusted(text, source=f"knowledge:{repo_id}")
    return offload_if_large(wrapped, label=f"codegraph_{command}")


async def _files_impl(
    repo_id: str,
    filter_dir: str = "",
    pattern: str = "",
    format: str = "tree",
    max_depth: int = 4,
    no_metadata: bool = False,
    json_output: bool = False,
) -> str:
    """列出已登记知识库仓库的索引文件树（查代码前先看清目录结构）。

    repo_id: 已登记仓库 id（知识库页面可见）
    filter_dir: 只看该子目录（仓库内相对路径）
    pattern: 文件名 glob 过滤
    format: tree / flat / grouped
    max_depth: 树形最大深度（上限 10）
    no_metadata: 隐藏语言与符号数
    json_output: 输出 JSON
    """
    return await _query(
        "codegraph_files",
        "files",
        repo_id,
        {
            "filter": filter_dir,
            "pattern": pattern,
            "format": format,
            "max_depth": max_depth,
            "no_metadata": no_metadata,
            "json_output": json_output,
        },
    )


async def _status_impl(repo_id: str, json_output: bool = False) -> str:
    """查看已登记仓库的 codegraph 索引状态与统计（只读，不创建索引）。

    repo_id: 已登记仓库 id
    json_output: 输出 JSON
    """
    return await _query(
        "codegraph_status", "status", repo_id, {"json_output": json_output}
    )


async def _query_impl(
    repo_id: str,
    search: str,
    limit: int = 10,
    kind: str = "",
    json_output: bool = False,
) -> str:
    """在知识库仓库中按符号名检索（函数名、类名、方法名）。

    repo_id: 已登记仓库 id
    search: 要搜索的符号名
    limit: 最多返回条数（上限 200）
    kind: 按节点类型过滤（function、class 等）
    json_output: 输出 JSON
    """
    return await _query(
        "codegraph_query",
        "query",
        repo_id,
        {"limit": limit, "kind": kind, "json_output": json_output},
        [search],
    )


async def _explore_impl(repo_id: str, query: str, max_files: int = 0) -> str:
    """一次性探索知识库仓库的某个区域：相关符号源码 + 调用路径。

    repo_id: 已登记仓库 id
    query: 区域/主题描述（自然语言或符号名）
    max_files: 最多附带源码的文件数（上限 50）
    """
    return await _query(
        "codegraph_explore", "explore", repo_id, {"max_files": max_files}, [query]
    )


async def _context_impl(
    repo_id: str,
    task: str,
    format: str = "markdown",
    max_nodes: int = 0,
    no_code: bool = False,
) -> str:
    """为任务打包知识库上下文：相关符号、关系与代码块。

    repo_id: 已登记仓库 id
    task: 要完成的任务描述
    format: markdown / json
    max_nodes: 最多附带符号数（上限 50）
    no_code: 只要结构、不要代码块
    """
    return await _query(
        "codegraph_context",
        "context",
        repo_id,
        {"format": format, "max_nodes": max_nodes, "no_code": no_code},
        [task],
    )


async def _node_impl(
    repo_id: str,
    name: str = "",
    file: str = "",
    offset: int = 0,
    limit: int = 0,
    symbols_only: bool = False,
) -> str:
    """读取知识库中某个符号的源码与调用链，或按行读取仓库内文件。

    repo_id: 已登记仓库 id
    name: 符号名（与 file 二选一）
    file: 文件模式，仓库内相对路径
    offset: 文件模式 1 起始行
    limit: 文件模式最多行数
    symbols_only: 只输出符号表与依赖方
    """
    return await _query(
        "codegraph_node",
        "node",
        repo_id,
        {"file": file, "offset": offset, "limit": limit, "symbols_only": symbols_only},
        [name] if name else [],
    )


async def _callers_impl(
    repo_id: str, symbol: str, limit: int = 20, json_output: bool = False
) -> str:
    """查找知识库中调用指定符号的所有函数/方法。

    repo_id: 已登记仓库 id
    symbol: 符号名
    limit: 最多返回条数（上限 200）
    json_output: 输出 JSON
    """
    return await _query(
        "codegraph_callers",
        "callers",
        repo_id,
        {"limit": limit, "json_output": json_output},
        [symbol],
    )


async def _callees_impl(
    repo_id: str, symbol: str, limit: int = 20, json_output: bool = False
) -> str:
    """查找知识库中指定符号调用的所有函数/方法。

    repo_id: 已登记仓库 id
    symbol: 符号名
    limit: 最多返回条数（上限 200）
    json_output: 输出 JSON
    """
    return await _query(
        "codegraph_callees",
        "callees",
        repo_id,
        {"limit": limit, "json_output": json_output},
        [symbol],
    )


async def _impact_impl(
    repo_id: str, symbol: str, depth: int = 2, json_output: bool = False
) -> str:
    """分析知识库中改动某个符号会影响的代码范围。

    repo_id: 已登记仓库 id
    symbol: 符号名
    depth: 依赖遍历深度（上限 10）
    json_output: 输出 JSON
    """
    return await _query(
        "codegraph_impact",
        "impact",
        repo_id,
        {"depth": depth, "json_output": json_output},
        [symbol],
    )


async def _affected_impl(
    repo_id: str,
    files: str = "",
    filter_glob: str = "",
    depth: int = 5,
    quiet: bool = False,
    json_output: bool = False,
) -> str:
    """查找知识库中受给定源文件改动影响的测试文件。

    repo_id: 已登记仓库 id
    files: 逗号分隔的仓库内相对文件路径
    filter_glob: 自定义测试文件 glob
    depth: 依赖遍历深度（上限 10）
    quiet: 只输出文件路径
    json_output: 输出 JSON
    """
    positionals = [x.strip() for x in str(files or "").split(",") if x.strip()]
    return await _query(
        "codegraph_affected",
        "affected",
        repo_id,
        {
            "depth": depth,
            "filter": filter_glob,
            "quiet": quiet,
            "json_output": json_output,
        },
        positionals,
    )


codegraph_files = function_tool(_files_impl, name_override="codegraph_files")
codegraph_status = function_tool(_status_impl, name_override="codegraph_status")
codegraph_query = function_tool(_query_impl, name_override="codegraph_query")
codegraph_explore = function_tool(_explore_impl, name_override="codegraph_explore")
codegraph_context = function_tool(_context_impl, name_override="codegraph_context")
codegraph_node = function_tool(_node_impl, name_override="codegraph_node")
codegraph_callers = function_tool(_callers_impl, name_override="codegraph_callers")
codegraph_callees = function_tool(_callees_impl, name_override="codegraph_callees")
codegraph_impact = function_tool(_impact_impl, name_override="codegraph_impact")
codegraph_affected = function_tool(_affected_impl, name_override="codegraph_affected")
