"""快捷指令体系：单脚本可执行单元（分类归档 + 录制产出）。"""
from .registry import (
                       CATEGORIES,
                       EXPORT_FORMAT,
                       EXPORT_VERSION,
                       SCRIPT_KINDS,
                       ShortcutDef,
                       category_tree,
                       create_shortcut,
                       delete_shortcut,
                       export_shortcuts,
                       get_shortcut,
                       import_shortcuts,
                       load_shortcuts,
                       set_shortcut_status,
                       shortcut_prompt_section,
                       update_shortcut,
                       validate_shortcut,
                       write_shortcut,
)
from .runner import run_shortcut_def

__all__ = ["CATEGORIES", "EXPORT_FORMAT", "EXPORT_VERSION", "SCRIPT_KINDS",
           "ShortcutDef", "category_tree", "create_shortcut", "delete_shortcut",
           "export_shortcuts", "get_shortcut", "import_shortcuts",
           "load_shortcuts", "set_shortcut_status", "shortcut_prompt_section",
           "update_shortcut", "validate_shortcut", "write_shortcut",
           "run_shortcut_def"]
