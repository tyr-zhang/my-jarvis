"""scripts 兼容门面：技能 + 工作流统一加载（v2 起实现在 skills/workflow 包）。"""
from .registry import (build_script_tools, load_scripts, match_script,
                       candidate_from_session, promote_candidate, set_script_status,
                       delete_sop)
__all__ = ["build_script_tools", "load_scripts", "match_script",
           "candidate_from_session", "promote_candidate", "set_script_status",
           "delete_sop"]
