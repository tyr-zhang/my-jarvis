"""Bots（机器人）：角色化产品层。

Bot = 人设 + 能力档 + 独立会话 + Bot 专属记忆（scope='bot'）。运行时不经过
jarvis-core 编排——由 `runner.run_bot` 直接按 Bot 档案装配一个 Agents SDK Agent。
会话复用 workspace（type='bot'，id 与 Bot id 相同），消息走既有 WS/`chat_msgs`
管线（`MessageRouter.handle` 按 workspace type 分流）。
"""
