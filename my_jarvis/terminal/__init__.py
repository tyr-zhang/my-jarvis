"""网页终端体系：PTY 会话 + WebSocket 双向流。"""
from .manager import MANAGER, TermSession, TerminalManager
__all__ = ["MANAGER", "TermSession", "TerminalManager"]
