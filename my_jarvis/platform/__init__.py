"""PlatformAdapter：平台差异收敛点（UI 自动化 / shell 方言 / 常驻 / 凭据）。

平台名三态：darwin / windows / linux。命令分类（权限引擎）与 shell 载体都以它为准
——此前非 macOS 一律按 Windows 处理，Linux 上会去找 powershell.exe。
"""
from __future__ import annotations

import platform as _plat
import shlex
import sys


def current_platform() -> str:
    """darwin（macOS）/ windows / linux。"""
    system = _plat.system()
    if system == "Darwin":
        return "darwin"
    if system == "Windows":
        return "windows"
    return "linux"


class PlatformAdapter:
    def __init__(self, name: str | None = None):
        self.name = name or current_platform()

    @property
    def is_mac(self) -> bool:
        return self.name == "darwin"

    @property
    def is_posix(self) -> bool:
        """POSIX shell 方言（zsh/bash）：环境变量前缀、shlex 引用都适用。"""
        return self.name != "windows"

    @property
    def shell_args(self) -> list[str]:
        # ExecSpec(kind="shell") 的执行载体
        if self.name == "darwin":
            return ["/bin/zsh", "-c"]
        if self.name == "windows":
            return ["powershell.exe", "-NoProfile", "-Command"]
        return ["/bin/bash", "-c"]

    def quote_arg(self, text: str) -> str:
        """把一段文本引用为当前 shell 方言下的单个字面量（无展开、无注入）。

        zsh/bash 用 shlex 单引号；PowerShell 用单引号字符串（内部单引号成对翻倍）。
        """
        if self.is_posix:
            return shlex.quote(str(text))
        return "'" + str(text).replace("'", "''") + "'"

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
        if self.is_posix:
            return (f'uv pip install -p .venv/bin/python -e ".[{extra}]"'
                    f'（无 uv 时：.venv/bin/python -m pip install -e ".[{extra}]"）')
        return (f'uv pip install -p .venv\\Scripts\\python.exe -e ".[{extra}]"'
                f'（无 uv 时：.venv\\Scripts\\python.exe -m pip install -e ".[{extra}]"）')


ADAPTER = PlatformAdapter()

# 进程组：POSIX 上让子进程自成会话，超时/停机时可整组终止；Windows 无此语义。
GROUP_KW: dict = {"start_new_session": True} if sys.platform != "win32" else {}
