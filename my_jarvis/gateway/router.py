"""MessageRouter：入站消息 → 工作区解析 → agent 执行 → 出站。

工作区语义（v3）：
- 消息带 workspace_id → 用该工作区（不存在则回落默认）
- 未带 → 按入口取默认临时会话（<entrance> 临时会话，自动创建）
- 对话记忆按工作区隔离（SQLiteSession 以工作区 id 为键）
"""
from __future__ import annotations

import logging
import re
from typing import Awaitable, Callable, ClassVar

from my_jarvis.agent.core import run_agent
from my_jarvis.agent.core_loop import CoreLoop
from my_jarvis.agent.cognitive import should_enter_loop
from my_jarvis.gateway.permission import PermissionEngine
from my_jarvis.gateway.protocol import InboundMessage, OutboundMessage
from my_jarvis.gateway.session import SessionManager
from my_jarvis.gateway.store import Store
from my_jarvis.scripts import build_script_tools, load_scripts
from my_jarvis.tools.context import CURRENT_CTX, ToolContext
from my_jarvis.workflow import load_workflows

log = logging.getLogger("jarvis.router")

Sender = Callable[[OutboundMessage], Awaitable[None]]


class MessageRouter:
    def __init__(self, store: Store, engine: PermissionEngine, send: Sender,
                 confirm_timeout_min: int = 10,
                 sessions: SessionManager | None = None):
        self.store = store
        self.engine = engine
        self.send = send
        self.confirm_timeout_min = confirm_timeout_min
        self.sessions = sessions or SessionManager()
        self._script_tools = build_script_tools(load_scripts(), load_workflows())
        self.core_loop = CoreLoop(store)

    def reload_scripts(self) -> None:
        """转正/禁用后热加载：重建 run_script 工具（agent 每轮重新装配，无需清缓存）。"""
        self._script_tools = build_script_tools(load_scripts(), load_workflows())

    _MEMORY_INTENT_RE: ClassVar[re.Pattern[str]] = re.compile(
        r"^(?:帮我|请|麻烦你?|帮忙)?\s*记住(?!了|过|吗)"
        r"|^(?:帮我|请|麻烦你?)?\s*记一下"
        r"|^remember (?:that|this|it)\b|^note that\b",
        re.IGNORECASE,
    )
    _APPROVE_WORDS = {"确认", "批准", "同意", "是", "yes", "y", "approve", "ok"}
    _SESSION_WORDS = {"本次允许", "会话允许", "本会话允许"}
    _ALWAYS_WORDS = {"始终允许", "总是允许", "永久允许"}
    _REJECT_WORDS = {"拒绝", "取消", "否", "no", "n", "reject", "cancel"}
    _BOT_MEMORY_DIRECTIVE = (
        "【用户要求把这条信息写入长期记忆】{text}\n"
        "——请调用 save_memory 保存（会自动存为本机器人专属记忆，无需指定范围），"
        "key 用简短稳定表述（如 pref/主题、fact/主题）；保存后一句话向用户确认即可。"
    )

    def _try_inline_confirm(self, msg: InboundMessage, workspace_id: str) -> str | None:
        """入站文本是确认/拒绝关键词、且该工作区有挂起待确认项 → 直接决定。

        返回回复文本（已决定）；None = 不是确认场景，走正常 agent 路由。
        只匹配 pending 且 session_id 等于本工作区的项——控制台发起的
        确认（session=shortcut-*/devzone-*）不会被聊天回复误触。
        """
        text = msg.text.strip().lower()
        if text in self._SESSION_WORDS:
            decision = "approve_session"
        elif text in self._ALWAYS_WORDS:
            decision = "approve_always"
        elif text in self._APPROVE_WORDS:
            decision = "approve"
        elif text in self._REJECT_WORDS:
            decision = "reject"
        else:
            return None
        pendings = [a for a in self.store.pending_list()
                    if a["session_id"] == workspace_id]
        if not pendings:
            return None
        action = pendings[0]
        row = self.store.decide(action["action_id"],
                                "approve" if decision != "reject" else "reject")
        if row is None or not row.get("applied", True):
            return None
        from my_jarvis.tools.confirmbus import notify
        notify(action["action_id"], decision != "reject")
        from my_jarvis.gateway.app import apply_extended_decision
        apply_extended_decision(decision, row)
        if decision != "reject":
            self.resume_core_task_async(workspace_id)
        summary = (action.get("summary") or action.get("tool_name") or "")[:80]
        icon = "✔" if decision != "reject" else "✘"
        head = {"approve": "已批准，正在执行…",
                "approve_session": "已批准，仅本次（危险操作每次都需要确认）。",
                "approve_run": "已批准，仅本次（危险操作每次都需要确认）。",
                "approve_always": "已批准，仅本次（已取消长期放行规则）。",
                "reject": "已拒绝。"}[decision]
        return f"{icon} {head}\n{summary}"

    def resolve_workspace(self, msg: InboundMessage) -> dict:
        ws = self.store.workspace(msg.workspace_id) if msg.workspace_id else None
        if ws is None and msg.session_id:
            ws = self.store.workspace(msg.session_id)
        return ws or self.store.default_workspace(msg.entrance.value)

    async def _run_bot_reply(self, text: str, ws: dict, session) -> str:
        """Bot 会话分支：按 workspace 找 Bot 档案，交给 bots.runner 执行。"""
        bot = self.store.bot(ws.get("bot_id") or ws["id"])
        if bot is None:
            return "该机器人已被删除，此会话不再响应。"
        if bot.get("status") != "active":
            return f"机器人「{bot['name']}」已停用，请先在机器人页启用。"
        from my_jarvis.bots.runner import run_bot

        return await run_bot(text, bot=bot, session=session)

    async def _handle_group(self, msg: InboundMessage, ws: dict) -> OutboundMessage:
        """群聊分支：用户消息先落库，host 调度若干 Bot 依次发言——每条回复
        边产出边落库（role='bot:<id>'）并带 sender 广播；与单聊不同，这里
        没有统一的"单条最终回复"落库/推送。"""
        workspace_id = ws["id"]
        ctx = ToolContext(
            entrance=msg.entrance, session_id=workspace_id, engine=self.engine,
            store=self.store, send=self.send,
            confirm_timeout_min=self.confirm_timeout_min, msg_id=msg.msg_id,
            workspace_id=workspace_id,
            workspace_workdir=str(ws.get("workdir") or ""))
        token = CURRENT_CTX.set(ctx)
        log.info("group msg in: workspace=%s text=%r", workspace_id, msg.text[:80])
        self.store.log_chat(workspace_id, "user", msg.text)
        out: OutboundMessage | None = None
        try:
            from my_jarvis.bots.host import dispatch_group
            from my_jarvis.gateway.sysconfig import lang

            out = await dispatch_group(
                msg.text, ws, store=self.store, send=self.send,
                entrance=msg.entrance, lang_code=lang())
        except Exception as e:  # noqa: BLE001
            log.exception("group dispatch failed")
            text = f"群聊执行失败：{e}。已中止，未完成的确认可在管理台处理。"
            self.store.log_chat(workspace_id, "jarvis", text)
            out = OutboundMessage(session_id=workspace_id, text=text,
                                   entrance=msg.entrance)
            await self.send(out)
        finally:
            CURRENT_CTX.reset(token)
            from my_jarvis.gateway import allowlist
            allowlist.finish_run(workspace_id, msg.msg_id)
        self.store.touch_workspace(workspace_id)
        return out or OutboundMessage(session_id=workspace_id, text="",
                                       entrance=msg.entrance)

    def resume_core_task_async(self, workspace_id: str) -> None:
        """人工批准后，从原 task_id 检查点续跑挂起的目标闭环。"""
        import asyncio

        if not workspace_id:
            return
        open_task = self.store.core_task_open(workspace_id)
        if not open_task or open_task["status"] != "WAITING_APPROVAL":
            return
        asyncio.create_task(self._resume_core_task(workspace_id))

    async def _resume_core_task(self, workspace_id: str) -> None:
        from my_jarvis.gateway import allowlist
        from my_jarvis.gateway.protocol import Entrance, OutboundMessage

        ws = self.store.workspace(workspace_id) or {"id": workspace_id}
        ctx = ToolContext(
            entrance=Entrance.web, session_id=workspace_id, engine=self.engine,
            store=self.store, send=self.send,
            confirm_timeout_min=self.confirm_timeout_min,
            workspace_id=workspace_id,
            workspace_workdir=str(ws.get("workdir") or ""),
        )
        token = CURRENT_CTX.set(ctx)
        try:
            reply = await self.core_loop.run(
                "", session=self.sessions.get(workspace_id), workspace=ws,
                script_tools=self._script_tools, resume=True,
            )
            if reply:
                await self.send(
                    OutboundMessage(session_id=workspace_id, text=reply, entrance=Entrance.web)
                )
        except Exception:
            log.exception("core task resume failed")
        finally:
            CURRENT_CTX.reset(token)
            allowlist.finish_run(workspace_id, "")

    async def _run_with_goal_loop(
        self, text: str, ws: dict, session: object, workspace_id: str
    ) -> str:
        """复杂/多步任务进入目标闭环；规划不可用时无缝回退原 run_agent。"""
        from my_jarvis.shortcuts.registry import load_shortcuts

        stripped = text.strip()
        resume = bool(re.fullmatch(r"(?:继续(?:执行|任务|上次)?|接着做|resume)", stripped, re.IGNORECASE))
        use_loop = resume or should_enter_loop(
            stripped,
            shortcut_ids=[s.id for s in load_shortcuts()],
            workflow_ids=[getattr(w, "id", "") for w in load_workflows()],
        )
        if not use_loop:
            return await run_agent(
                text, script_tools=self._script_tools, session=session, workspace=ws
            )
        reply = await self.core_loop.run(
            text, session=session, workspace=ws,
            script_tools=self._script_tools, resume=resume,
        )
        if reply is None:
            return await run_agent(
                text, script_tools=self._script_tools, session=session, workspace=ws
            )
        return reply

    async def handle(self, msg: InboundMessage) -> OutboundMessage:
        """处理一条入站消息；返回最终出站消息（供 /api/chat 同步返回）。"""
        ws = self.resolve_workspace(msg)
        workspace_id = ws["id"]

        inline = self._try_inline_confirm(msg, workspace_id)
        if inline is not None:
            self.store.log_chat(workspace_id, "user", msg.text)
            self.store.log_chat(workspace_id, "jarvis", inline)
            out = OutboundMessage(session_id=workspace_id, text=inline,
                                   entrance=msg.entrance)
            await self.send(out)
            return out
        # 记忆意图直通车：用户开口要"记住/记一下"时给编排器一个确定性指令，
        # 不依赖模型在任务态里自发想起 save_memory（与确认关键词通道对称）
        ws_type = ws.get("type")
        is_bot = ws_type == "bot"
        if ws_type == "bot_group":
            return await self._handle_group(msg, ws)
        agent_text = msg.text
        if self._MEMORY_INTENT_RE.match(agent_text.strip()):
            if is_bot:
                agent_text = self._BOT_MEMORY_DIRECTIVE.format(text=agent_text)
            else:
                agent_text = (
                    "【用户要求把这条信息写入长期记忆】" + agent_text + "\n"
                    "——请调用 save_memory 保存（用户级偏好用 global；当前项目的约定用 "
                    "workspace），key 用简短稳定表述（如 pref/主题、path/用途、<项目>-<约定>）；"
                    "保存后一句话向用户确认即可。")
        ctx = ToolContext(
            entrance=msg.entrance, session_id=workspace_id, engine=self.engine,
            store=self.store, send=self.send,
            confirm_timeout_min=self.confirm_timeout_min, msg_id=msg.msg_id,
            workspace_id=workspace_id,
            workspace_workdir=str(ws.get("workdir") or ""))
        token = CURRENT_CTX.set(ctx)
        log.info("msg in: entrance=%s workspace=%s text=%r",
                 msg.entrance.value, workspace_id, agent_text[:80])
        session = self.sessions.get(workspace_id)
        try:
            from my_jarvis.agent.context import maybe_auto_compact
            await maybe_auto_compact(ws, session, store=self.store)
        except Exception:
            log.warning("auto-compact pre-check failed", exc_info=True)
        try:
            if is_bot:
                reply = await self._run_bot_reply(agent_text, ws, session)
            else:
                reply = await self._run_with_goal_loop(
                    agent_text, ws, session, workspace_id
                )
        except Exception as e:  # noqa: BLE001
            log.exception("agent run failed")
            reply = f"任务执行失败：{e}。已中止，未完成的确认可在管理台处理。"
            _msg = str(e)
            if "Country, region, or territory not supported" in _msg or ("403" in _msg and "region" in _msg):
                try:
                    from my_jarvis.agent.core import model_route
                    _r = model_route("strong")
                except Exception:
                    _r = {}
                if not _r.get("base_url"):
                    reply += "\n\n提示：models.base_url 为空，请求打到了官方 OpenAI 端点，该端点对当前地区不可用。请在【配置→模型】填写中转网关 base_url（如 https://your-relay/v1）后保存并重启。"
                else:
                    reply += f"\n\n提示：配置的 base_url（{_r.get('base_url')}）返回了地域屏蔽错误，可能中转回源到 OpenAI 被拦，请更换可用中转或检查网络。"
        finally:
            CURRENT_CTX.reset(token)
            from my_jarvis.gateway import allowlist
            allowlist.finish_run(workspace_id, msg.msg_id)
        self.store.touch_workspace(workspace_id)
        if is_bot:
            try:
                self.store.touch_bot(workspace_id)
            except Exception:
                log.warning("touch bot failed: %s", workspace_id, exc_info=True)
        self.store.log_chat(workspace_id, "user", msg.text)
        self.store.log_chat(workspace_id, "jarvis", reply)
        out = OutboundMessage(session_id=workspace_id, text=reply, entrance=msg.entrance)
        await self.send(out)
        return out
