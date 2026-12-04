"""网页终端体系：POSIX PTY / Windows 管道会话 + WebSocket 双向流。"""
from .manager import MANAGER, TermSession, TerminalManager
__all__ = ["MANAGER", "TermSession", "TerminalManager"]
