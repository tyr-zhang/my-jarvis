"""网页终端体系：POSIX PTY / Windows 管道会话 + WebSocket 双向流。"""
from .manager import MANAGER, TerminalManager, TermSession

__all__ = ["MANAGER", "TermSession", "TerminalManager"]
