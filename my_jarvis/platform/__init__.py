"""PlatformAdapter：平台差异收敛点（UI 自动化 / shell 方言 / 常驻 / 凭据）。"""
from __future__ import annotations
import platform as _plat
import shutil
import sys


class PlatformAdapter:
    def __init__(self, name: str | None = None):
        self.name = name or ("darwin" if _plat.system() == "Darwin" else "windows")

    @property
    def is_mac(self) -> bool:
        return self.name == "darwin"

    @property
    def shell_args(self) -> list[str]:
        # ExecSpec(kind="shell") 的执行载体
        if self.is_mac:
            return ["/bin/zsh", "-c"]
        return ["powershell.exe", "-NoProfile", "-Command"]

    def applescript_args(self, script: str) -> list[str]:
        return ["osascript", "-e", script]

    def jxa_args(self, script: str) -> list[str]:
        # JavaScript for Automation（System Events UI 脚本化用）
        return ["osascript", "-l", "JavaScript", "-e", script]

    def expand(self, p: str) -> str:
        from pathlib import Path
        return str(Path(p).expanduser())

    def extra_install_hint(self, extra: str = "record") -> str:
        """可选依赖安装命令（venv 解释器路径按平台：POSIX bin/ vs Windows Scripts/）。"""
        if self.is_mac:
            return (f'uv pip install -p .venv/bin/python -e ".[{extra}]"'
                    f'（无 uv 时：.venv/bin/python -m pip install -e ".[{extra}]"）')
        return (f'uv pip install -p .venv\\Scripts\\python.exe -e ".[{extra}]"'
                f'（无 uv 时：.venv\\Scripts\\python.exe -m pip install -e ".[{extra}]"）')


ADAPTER = PlatformAdapter()
