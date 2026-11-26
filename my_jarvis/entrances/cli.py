"""CLI 入口：jarvis 命令（REPL + 管理子命令）。"""
from __future__ import annotations
import argparse
import asyncio
import json
import os
import sys
from pathlib import Path

import httpx

from my_jarvis.gateway.paths import CONFIG_DIR, TOKEN_PATH

DEFAULT_PORT = 8787


def _port() -> int:
    if os.environ.get("JARVIS_PORT"):
        return int(os.environ["JARVIS_PORT"])
    try:
        import yaml
        cfg = yaml.safe_load((CONFIG_DIR / "jarvis.yaml").read_text()) or {}
        return int(cfg.get("server", {}).get("port", DEFAULT_PORT))
    except Exception:
        return DEFAULT_PORT


def _base() -> str:
    return f"http://127.0.0.1:{_port()}"


def _ws_url() -> str:
    return f"ws://127.0.0.1:{_port()}/api/ws"


def _token() -> str:
    return TOKEN_PATH.read_text().strip() if TOKEN_PATH.exists() else ""


def _headers() -> dict:
    return {"X-Jarvis-Token": _token()}


# ── REPL ──

async def _chat_repl() -> None:
    import websockets
    token = _token()
    if not token:
        print("未找到 ~/.my-jarvis/token，请先启动 Gateway："
              ".venv/bin/python -m my_jarvis.gateway.app")
        return
    try:
        async with websockets.connect(f"{_ws_url()}?token={token}") as ws:
            print("my jarvis · CLI（exit 退出 · 会话记忆已开启）")
            loop = asyncio.get_event_loop()
            session_id = None

            async def reader():
                nonlocal session_id
                async for raw in ws:
                    out = json.loads(raw)
                    if out.get("session_id"):
                        session_id = out["session_id"]
                    if out.get("type") == "confirm_request":
                        c = out["confirm"]
                        print(f"\n[需要确认 {c['risk_level']}] {c['summary']}")
                        ans = await loop.run_in_executor(None, input, "批准? [y/N] ")
                        async with httpx.AsyncClient() as client:
                            await client.post(f"{_base()}/api/confirm",
                                              headers=_headers(),
                                              json={"action_id": c["action_id"],
                                                    "decision": "approve" if ans.strip().lower() == "y" else "reject"})
                    elif out.get("type") == "error":
                        print(f"\n[错误] {out.get('text')}")
                    else:
                        print(f"\njarvis: {out.get('text', '')}")

            async def writer():
                nonlocal session_id
                while True:
                    line = await loop.run_in_executor(None, input)
                    if line.strip() in {"exit", "quit"}:
                        await ws.close()
                        return
                    await ws.send(json.dumps({"entrance": "cli", "text": line,
                                              "session_id": session_id}))

            await asyncio.gather(reader(), writer())
    except Exception as e:  # noqa: BLE001
        if "4401" in str(e) or "403" in str(e):
            print("鉴权失败：token 与 Gateway 不一致（删除 ~/.my-jarvis/token 后重启 Gateway）")
        else:
            print(f"无法连接 Gateway（{_ws_url()}）：{e}\n"
                  "请先启动：.venv/bin/python -m my_jarvis.gateway.app 或 jarvis install")


# ── 单发 ──

async def _oneoff(text: str, timeout: float = 300.0) -> None:
    async with httpx.AsyncClient() as client:
        r = await client.post(f"{_base()}/api/chat", headers=_headers(),
                              json={"text": text, "entrance": "cli"}, timeout=timeout)
        r.raise_for_status()
        data = r.json()
        print(data.get("reply", ""))


# ── 管理命令（REST 封装）──

async def _api(method: str, path: str, json_body: dict | None = None) -> object:
    async with httpx.AsyncClient() as client:
        r = await client.request(method, f"{_base()}{path}", headers=_headers(),
                                  json=json_body, timeout=30)
        if r.status_code != 200:
            print(f"错误 {r.status_code}: {r.text}")
            return None
        return r.json()


def _print(data, indent: int = 2) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=indent))


async def _cmd_status() -> None:
    data = await _api("GET", "/api/status")
    if data:
        up = data.get("uptime_s", 0)
        print(f"my-jarvis v{data['version']} · {data['status']}")
        print(f"  运行 {up // 3600}h{(up % 3600) // 60}m · 待确认 {data['pending']} · "
              f"WS 客户端 {data['ws_clients']}")
        print(f"  活跃脚本 {data['scripts_active']} · 定时任务 {data['schedules']}")
        print(f"  token: {data.get('token_hint')}（完整值: ~/.my-jarvis/token）")


def main() -> None:
    # 自由文本与子命令在 argparse 中互斥冲突：按首个非选项参数分派到对应解析器
    SUBCOMMANDS = {"status", "token", "install", "uninstall",
                   "scripts", "candidates", "confirm", "schedule"}
    argv = sys.argv[1:]
    first = next((a for a in argv if not a.startswith("-")), None)

    if first not in SUBCOMMANDS:
        # 单发对话 / REPL
        p = argparse.ArgumentParser(prog="jarvis")
        p.add_argument("text", nargs="*", help="单发消息（无参数时进入交互 REPL）")
        p.add_argument("--timeout", type=float, default=300, help="单发超时秒数")
        args = p.parse_args(argv)
        if not args.text:
            try:
                asyncio.run(_chat_repl())
            except (KeyboardInterrupt, EOFError):
                print()
        else:
            asyncio.run(_oneoff(" ".join(args.text), timeout=args.timeout))
        return

    # 管理子命令
    p = argparse.ArgumentParser(prog="jarvis", description="my jarvis · 私人 AI 助手")
    sub = p.add_subparsers(dest="cmd")

    sub.add_parser("status", help="Gateway 状态")
    sub.add_parser("token", help="打印本地 API token")
    sub.add_parser("install", help="安装 launchd 常驻（开机自启）")
    sub.add_parser("uninstall", help="卸载 launchd 常驻")

    # scripts [list|promote|disable]
    sp = sub.add_parser("scripts", help="固化脚本管理")
    ssub = sp.add_subparsers(dest="action")
    ssub.add_parser("list", help="脚本列表")
    spm = ssub.add_parser("promote", help="转正/启用脚本")
    spm.add_argument("script_id")
    spd = ssub.add_parser("disable", help="禁用脚本")
    spd.add_argument("script_id")

    # candidates [list|promote]
    cp = sub.add_parser("candidates", help="候选模板管理")
    csub = cp.add_subparsers(dest="action")
    csub.add_parser("list", help="候选列表")
    cpm = csub.add_parser("promote", help="候选转正为脚本")
    cpm.add_argument("cid")

    # confirm [list|decide]
    cf = sub.add_parser("confirm", help="确认队列")
    cfsub = cf.add_subparsers(dest="action")
    cfsub.add_parser("list", help="待确认列表")
    cfd = cfsub.add_parser("decide", help="批准/拒绝")
    cfd.add_argument("action_id")
    cfd.add_argument("decision", choices=["approve", "reject"])

    # schedule [list|add|rm|toggle]
    sa = sub.add_parser("schedule", help="定时任务管理")
    sasub = sa.add_subparsers(dest="action")
    sasub.add_parser("list", help="任务列表")
    saa = sasub.add_parser("add", help="添加任务")
    saa.add_argument("cron", help="cron 表达式，如 \"0 8 * * *\"")
    saa.add_argument("target", help="脚本 id 或 \"agent:<提示词>\"")
    saa.add_argument("--entrance", default="web", help="推送入口（默认 web）")
    sar = sasub.add_parser("rm", help="删除任务")
    sar.add_argument("sid")
    sat = sasub.add_parser("toggle", help="启用/停用切换")
    sat.add_argument("sid")

    args = p.parse_args(argv)

    if args.cmd == "token":
        print(_token() or "(未生成，启动 Gateway 后自动创建)")
        return

    if args.cmd == "install":
        from my_jarvis.gateway.deploy import install
        print(install())
        return
    if args.cmd == "uninstall":
        from my_jarvis.gateway.deploy import uninstall
        print(uninstall())
        return

    async def run() -> None:
        if args.cmd == "status":
            await _cmd_status()
        elif args.cmd == "scripts":
            if args.action == "promote":
                _print(await _api("POST", f"/api/scripts/{args.script_id}/status",
                                  {"status": "active"}))
            elif args.action == "disable":
                _print(await _api("POST", f"/api/scripts/{args.script_id}/status",
                                  {"status": "disabled"}))
            else:
                _print(await _api("GET", "/api/scripts"))
        elif args.cmd == "candidates":
            if args.action == "promote":
                _print(await _api("POST", f"/api/candidates/{args.cid}/promote"))
            else:
                _print(await _api("GET", "/api/candidates"))
        elif args.cmd == "confirm":
            if args.action == "decide":
                _print(await _api("POST", "/api/confirm",
                                  {"action_id": args.action_id, "decision": args.decision}))
            else:
                _print(await _api("GET", "/api/confirm"))
        elif args.cmd == "schedule":
            if args.action == "add":
                _print(await _api("POST", "/api/schedules",
                                  {"cron": args.cron, "target": args.target,
                                   "push_entrance": args.entrance}))
            elif args.action == "rm":
                _print(await _api("DELETE", f"/api/schedules/{args.sid}"))
            elif args.action == "toggle":
                _print(await _api("POST", f"/api/schedules/{args.sid}/toggle"))
            else:
                _print(await _api("GET", "/api/schedules"))

    asyncio.run(run())


if __name__ == "__main__":
    main()
