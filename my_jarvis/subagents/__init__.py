"""子 agent 注册器（多 Agent 编排）。

- `load()`：读取内置与用户目录（`~/.my-jarvis/subagents/<name>.yaml`，同名深合并覆盖内置），
  返回 `SubAgentSet`（定义、错误、snippets）。每轮对话加载一次，改文件下一轮即生效。
- `build()`：装配成 `Built`——Orchestrator（Agent）与执行工具（`execute_<x>`）。
- 定义格式见 `builtin/` 下的 YAML 与 `definition.py`。

注意导入顺序：本包会导入 Agents SDK，而 `gateway/app.py` 要先设好 tracing 环境变量再导入
SDK，所以只能经 `agent/core.py` 这条链被导入。
"""

from my_jarvis.subagents.definition import (
    KIND_EXECUTOR,
    KIND_ORCHESTRATOR,
    UNTRUSTED,
    DefError,
    SubAgentDef,
    deep_merge,
    parse_def,
)
from my_jarvis.subagents.registry import (
    BUILTIN_DIR,
    Built,
    SubAgentSet,
    build,
    delete_user_def,
    get_yaml_text,
    instructions_for,
    listing,
    load,
    save_from_text,
    set_status,
    strip_legacy_handoffs,
)

__all__ = [
    "BUILTIN_DIR",
    "KIND_EXECUTOR",
    "KIND_ORCHESTRATOR",
    "UNTRUSTED",
    "Built",
    "DefError",
    "SubAgentDef",
    "SubAgentSet",
    "build",
    "deep_merge",
    "delete_user_def",
    "get_yaml_text",
    "instructions_for",
    "listing",
    "load",
    "parse_def",
    "save_from_text",
    "set_status",
    "strip_legacy_handoffs",
]
