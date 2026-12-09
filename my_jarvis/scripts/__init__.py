"""scripts 兼容门面：工作流统一加载（v2.1 起可执行单元=工作流；技能为 SKILL.md 文档）。"""
from .registry import (
                       build_script_tools,
                       candidate_from_session,
                       delete_sop,
                       load_scripts,
                       match_script,
                       promote_candidate,
                       set_script_status,
)

__all__ = ["build_script_tools", "load_scripts", "match_script",
           "candidate_from_session", "promote_candidate", "set_script_status",
           "delete_sop"]
