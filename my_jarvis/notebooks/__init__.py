"""笔记本（NotebookLM 式）：资料来源 + 基于来源的生成物。

- `registry`：笔记本/来源/生成物的落盘与登记（notebooks/<id>/，manifest.yaml），
  含产物会话的 UI 历史落盘（sessions/<key>.json）
- `generate`：走内置技能生成 PPT / HTML 幻灯片（编排器派发 execute_skill，
  产物即会话）；思维导图生成已停用（渲染代码保留以便恢复）

导入约束：generate 依赖 agent.core（agent 运行），与 subagents 一样只能在
gateway 链路里被导入。
"""

from my_jarvis.notebooks.registry import (
    GENERATE_KINDS,
    Notebook,
    NotebookError,
    create_notebook,
    delete_notebook,
    get_notebook,
    load_notebooks,
    update_notebook,
)

__all__ = [
    "GENERATE_KINDS",
    "Notebook",
    "NotebookError",
    "create_notebook",
    "delete_notebook",
    "get_notebook",
    "load_notebooks",
    "update_notebook",
]
