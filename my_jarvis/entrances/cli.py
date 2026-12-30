"""CLI 入口：jarvis 命令（REPL + 管理子命令）。"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path
from urllib.parse import quote

import httpx

from my_jarvis.gateway.paths import CONFIG_DIR, TOKEN_PATH

DEFAULT_PORT = 8080


def _port() -> int:
    if os.environ.get("JARVIS_PORT"):
        return int(os.environ["JARVIS_PORT"])
    try:
        import yaml
        cfg = yaml.safe_load((CONFIG_DIR / "jarvis.yaml").read_text(encoding="utf-8")) or {}
        return int(cfg.get("server", {}).get("port", DEFAULT_PORT))
    except Exception:
        return DEFAULT_PORT


def _base() -> str:
    return f"http://127.0.0.1:{_port()}"


def _ws_url() -> str:
    return f"ws://127.0.0.1:{_port()}/api/ws"


def _token() -> str:
    return TOKEN_PATH.read_text(encoding="utf-8").strip() if TOKEN_PATH.exists() else ""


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


async def _oneoff(text: str, timeout: float = 300.0) -> None:
    async with httpx.AsyncClient() as client:
        r = await client.post(f"{_base()}/api/chat", headers=_headers(),
                              json={"text": text, "entrance": "cli"}, timeout=timeout)
        r.raise_for_status()
        data = r.json()
        print(data.get("reply", ""))


async def _api(method: str, path: str, json_body: dict | None = None) -> object:
    async with httpx.AsyncClient() as client:
        r = await client.request(method, f"{_base()}{path}", headers=_headers(),
                                  json=json_body, timeout=30)
        if r.status_code != 200:
            print(f"错误 {r.status_code}: {r.text}")
            return None
        return r.json()


def _print(data, indent: int = 2) -> None:
    import json
    print(json.dumps(data, ensure_ascii=False, indent=indent, default=str))


async def _zones_run_flow(args, holder: dict) -> None:
    """启动代理并实时跟随输出（增量流；Ctrl+C 的去留在 main 里统一处理）。"""
    r = await _api("POST", f"/api/devzones/{quote(args.zone)}/run",
                   {"agent": args.agent, "prompt": args.task,
                    "timeout_min": args.timeout})
    if not r.get("ok"):
        _print(r)
        return
    holder["rid"] = r["run_id"]
    holder["stop_default"] = True
    print(f"已启动 {r['agent']} @ {args.zone}（运行 {r['run_id']}，"
          f"超时 {r['timeout_min']} 分钟）—— 实时输出：\n")
    await _zones_follow(r["run_id"], holder)


async def _zones_follow(rid: str, holder: dict) -> None:
    """跟随一次运行：按字节偏移增量打印日志，直到结束。"""
    holder["rid"] = rid
    holder.setdefault("stop_default", False)
    offset = 0
    while True:
        await asyncio.sleep(1)
        st = await _api("GET", f"/api/agent-runs/{rid}?since={offset}")
        chunk = st.get("chunk") or ""
        if chunk:
            print(chunk, end="", flush=True)
        offset = st.get("next", offset)
        if st["status"] != "running":
            icon = {"done": "✔", "failed": "✘", "stopped": "⏹",
                    "timeout": "⏱", "interrupted": "✂"}.get(st["status"], "?")
            print(f"\n—— {icon} {st['status']}"
                  + (f" · exit {st.get('exit_code')}" if st.get("exit_code") is not None else "")
                  + (f" · {round((st.get('duration_ms') or 0) / 1000)}s" if st.get("duration_ms") else "")
                  + " ——")
            return


def _show_config() -> None:
    """优先取在线 Gateway 的真实配置/key 状态（网关进程环境才是生效环境），离线则本地解析。"""
    import yaml

    from my_jarvis.agent.core import model_route
    ks, cfg = None, {}
    try:
        r = httpx.get(f"{_base()}/api/config", headers=_headers(), timeout=5)
        if r.status_code == 200:
            online = r.json()
            ks = online.get("key_status")
            cfg = {k: v for k, v in online.items() if k != "key_status"}
    except Exception:
        pass
    if ks is None:
        try:
            cfg = yaml.safe_load((CONFIG_DIR / "jarvis.yaml").read_text(encoding="utf-8")) or {}
        except Exception:
            cfg = {}
        ks = model_route("strong")
        ks["_hint"] = "（Gateway 离线，key 状态按当前终端环境解析）"

    srv = cfg.get("server", {})
    key_state = ("已配置 · " + (ks.get("key_source") or "?")) if ks.get("has_key") else \
        "缺失（Web 配置页可存入钥匙串，或设 OPENAI_API_KEY 环境变量后重启）"
    hb = cfg.get("heartbeat") or {}
    print(f"my-jarvis 配置（{CONFIG_DIR / 'jarvis.yaml'}）{ks.get('_hint', '')}")
    print(
        f"  服务: {srv.get('host', '127.0.0.1')}:{srv.get('port', 8080)}  "
        f"Web 控制台: http://127.0.0.1:{srv.get('port', 8080)}/web"
    )
    _gw = f"（网关 {ks['gateway']}）" if ks.get("gateway") else ""
    print(f"  模型网关: {ks.get('base_url') or '官方端点（未配置 base_url）'}{_gw}")
    print(f"  模型: {ks.get('model')}")
    print(f"  API Key: {key_state}")
    print(f"  心跳: {'启用 ' + str(hb.get('cron')) if hb.get('enabled') else '未启用'}")
    print(f"  权限规则: {CONFIG_DIR / 'permissions.yaml'}")
    print("完整编辑入口：Web 控制台「配置」页（模型/Key/心跳/权限/热重载）")


async def _cmd_status() -> None:
    data = await _api("GET", "/api/status")
    if data and not data.get("authenticated"):
        print("无法取得运行状态：token 无效或网关未启动")
        return
    if data:
        up = data.get("uptime_s", 0)
        print(f"my-jarvis v{data['version']} · {data['status']}")
        print(f"  运行 {up // 3600}h{(up % 3600) // 60}m · 待确认 {data['pending']} · "
              f"WS 客户端 {data['ws_clients']}")
        print(f"  活跃脚本 {data['scripts_active']} · 定时任务 {data['schedules']}")
    from my_jarvis.gateway.paths import TOKEN_PATH
    hint = TOKEN_PATH.read_text(encoding="utf-8").strip()[:4] if TOKEN_PATH.exists() else ""
    print(f"  token: {hint}…（完整值: ~/.my-jarvis/token）")


_FOLLOW: dict = {}


def main() -> None:
    SUBCOMMANDS = {"status", "token", "open", "eval", "config", "install", "uninstall",
                   "scripts", "skills", "workflows", "shortcuts", "connectors",
                   "zones", "agents",
                   "runs", "market", "workspaces",
                   "candidates", "confirm", "schedule"}
    argv = sys.argv[1:]
    first = next((a for a in argv if not a.startswith("-")), None)

    if first not in SUBCOMMANDS:
        sub_list = ", ".join(sorted(SUBCOMMANDS))
        p = argparse.ArgumentParser(
            prog="jarvis",
            description="my jarvis · 私人 AI 助手",
            epilog=f"可用子命令: {sub_list}（运行 `jarvis <子命令> -h` 查看详情）",
        )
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

    p = argparse.ArgumentParser(prog="jarvis", description="my jarvis · 私人 AI 助手")
    sub = p.add_subparsers(dest="cmd")

    sub.add_parser("status", help="Gateway 状态")
    sub.add_parser("token", help="打印本地 API token")
    sub.add_parser("config", help="查看生效配置（模型路由/key 状态/心跳）")
    sub.add_parser("install", help="安装 launchd 常驻（开机自启）")
    sub.add_parser("uninstall", help="卸载 launchd 常驻")

    sp = sub.add_parser("scripts", help="技能/工作流统一列表")
    ssub = sp.add_subparsers(dest="action")
    ssub.add_parser("list", help="统一列表")
    spm = ssub.add_parser("promote", help="转正/启用")
    spm.add_argument("script_id")
    spd = ssub.add_parser("disable", help="禁用")
    spd.add_argument("script_id")

    # skills [list]
    skp = sub.add_parser("skills", help="技能列表")
    sub_sk = skp.add_subparsers(dest="action")
    sub_sk.add_parser("list", help="技能列表")

    # workflows [list]
    wfp = sub.add_parser("workflows", help="工作流列表")
    sub_wf = wfp.add_subparsers(dest="action")
    sub_wf.add_parser("list", help="工作流列表")

    # shortcuts [list|run|record]
    scp = sub.add_parser("shortcuts", help="快捷指令（单脚本可执行单元）")
    sub_sc = scp.add_subparsers(dest="action")
    scl = sub_sc.add_parser("list", help="快捷指令列表")
    scl.add_argument("--category", default="", help="按一级分类过滤")
    scr = sub_sc.add_parser("run", help="执行一条快捷指令")
    scr.add_argument("shortcut_id")
    scr.add_argument("--params", default="{}", help="参数 JSON")
    scr.add_argument("--dry", action="store_true", help="演练（只跑 readonly）")
    scrc = sub_sc.add_parser("record", help="录制人工操作为脚本")
    scrc.add_argument("mode", choices=["browser", "ui"])
    scrc.add_argument("--url", default="", help="browser 模式的起始网址")

    # zones [list|run|log] / agents [list]
    zp = sub.add_parser("zones", help="开发区（代码目录 + 编码代理运行）")
    zsub = zp.add_subparsers(dest="action")
    zsub.add_parser("list", help="开发区列表")
    zrun = zsub.add_parser("run", help="启动代理运行并实时跟随输出（Ctrl+C 可停止）")
    zrun.add_argument("zone", help="开发区 id 或名字")
    zrun.add_argument("agent", help="代理档案名")
    zrun.add_argument("task", help="给代理的任务")
    zrun.add_argument("--timeout", type=int, default=0, help="超时分钟（0=档案默认）")
    zlog = zsub.add_parser("log", help="查看一次运行的输出尾部")
    zlog.add_argument("run_id")
    zatt = zsub.add_parser("attach", help="附加到运行中的代理，实时跟随输出")
    zatt.add_argument("run_id")
    zstop = zsub.add_parser("stop", help="停止一个运行中的代理")
    zstop.add_argument("run_id")
    ap = sub.add_parser("agents", help="编码代理档案")
    asub = ap.add_subparsers(dest="action")
    asub.add_parser("list", help="档案列表（含安装状态）")

    # connectors [list|test]
    cnp = sub.add_parser("connectors", help="连接器（MCP server 接入）")
    sub_cn = cnp.add_subparsers(dest="action")
    sub_cn.add_parser("list", help="连接器列表（含在线状态与工具）")
    cnt = sub_cn.add_parser("test", help="测试连接并列出工具")
    cnt.add_argument("connector_id")

    # runs <workflow_id>
    rp = sub.add_parser("runs", help="工作流运行历史")
    rp.add_argument("workflow_id")

    # market [list|refresh|install]
    mp = sub.add_parser("market", help="技能市场")
    msub = mp.add_subparsers(dest="action")
    msub.add_parser("list", help="市场技能列表")
    mrf = msub.add_parser("refresh", help="刷新 git 市场源")
    mrf.add_argument("source")
    msi = msub.add_parser("install", help="安装市场技能")
    msi.add_argument("name")
    msi.add_argument("source")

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

    # schedule [list|add|rm|toggle|run]
    sa = sub.add_parser("schedule", help="定时任务管理")
    sasub = sa.add_subparsers(dest="action")
    sasub.add_parser("list", help="任务列表")
    saa = sasub.add_parser("add", help="添加任务")
    saa.add_argument("cron", help="cron 表达式，如 \"0 8 * * *\"")
    saa.add_argument("kind", choices=["llm", "skill", "shortcut", "workflow", "script"])
    saa.add_argument("target", help="llm:提示词 / skill:技能名 / shortcut:快捷指令id / workflow:流程id / script:命令")
    saa.add_argument("--name", default="", help="任务名")
    saa.add_argument("--entrance", default="web", help="推送入口（默认 web）")
    sar = sasub.add_parser("rm", help="删除任务")
    sar.add_argument("sid")
    sat = sasub.add_parser("toggle", help="启用/停用切换")
    sat.add_argument("sid")
    sarun = sasub.add_parser("run", help="立即执行一次")
    sarun.add_argument("sid")

    # workspaces [list]
    wsp = sub.add_parser("workspaces", help="工作区列表")
    wssub = wsp.add_subparsers(dest="action")
    wssub.add_parser("list", help="工作区列表")

    # open
    op = sub.add_parser("open", help="在默认浏览器中打开 Web 控制台（自动携带本地 Token）")
    op.add_argument("--no-browser", action="store_true", help="仅打印控制台地址，不拉起浏览器")

    # eval
    evp = sub.add_parser("eval", help="运行离线 Agent 架构评测基准（路由/安全/预算/上下文）")
    evp.add_argument("--json", action="store_true", dest="as_json", help="输出原始 JSON 评测结果")

    args = p.parse_args(argv)

    if args.cmd == "eval":
        from my_jarvis.agent.evals import run_eval_suite

        report = run_eval_suite()
        if args.as_json:
            _print(report)
        else:
            print(f"my-jarvis Agent Eval: {report['passed']}/{report['total']} passed ({report['pass_rate'] * 100:.1f}%)")
            for c in report["cases"]:
                mark = "✔" if c["passed"] else "✘"
                print(f"  {mark} [{c['category']}] {c['id']} — {c['description']} ({c['detail']})")
        return

    if args.cmd == "token":
        print(_token() or "(未生成，启动 Gateway 后自动创建)")
        return

    if args.cmd == "open":
        token = _token()
        if not token:
            print("未找到 ~/.my-jarvis/token，请先启动 Gateway："
                  ".venv/bin/python -m my_jarvis.gateway.app 或 jarvis install")
            return
        url = f"{_base()}/jarvis#/login?token={quote(token)}"
        if args.no_browser:
            print(url)
            return
        import webbrowser

        print(f"正在打开控制台：{_base()}/jarvis")
        webbrowser.open(url)
        return

    if args.cmd == "config":
        _show_config()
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
        elif args.cmd == "skills":
            _print(await _api("GET", "/api/skills"))
        elif args.cmd == "workflows":
            _print(await _api("GET", "/api/workflows"))
        elif args.cmd == "shortcuts":
            if args.action == "run":
                try:
                    params = json.loads(args.params or "{}")
                except json.JSONDecodeError as e:
                    print(f"--params 不是合法 JSON: {e}")
                    return
                _print(await _api("POST", f"/api/shortcuts/{args.shortcut_id}/run",
                                  {"params": params, "dry": args.dry}))
            elif args.action == "record":
                rec = await _api("POST", "/api/shortcuts/record",
                                 {"mode": args.mode, "url": args.url})
                rid = (rec or {}).get("rid")
                if not rid:
                    _print(rec)
                    return
                print(f"录制已开始（rid={rid}）。"
                      + ("关掉浏览器窗口即结束。" if args.mode == "browser"
                         else "操作完成后回到这里按回车停止。"))
                if args.mode == "ui":
                    input("按回车停止录制…")
                    _print(await _api("POST", f"/api/shortcuts/record/{rid}/stop"))
                else:
                    print("结束后用管理台「快捷指令」页保存草稿，"
                          f"或 GET /api/shortcuts/record/{rid} 查看。")
            else:
                q = (f"?category={quote(args.category)}"
                     if getattr(args, "category", "") else "")
                _print(await _api("GET", f"/api/shortcuts{q}"))
        elif args.cmd == "connectors":
            if args.action == "test":
                _print(await _api("POST", f"/api/connectors/{args.connector_id}/test"))
            else:
                _print(await _api("GET", "/api/connectors"))
        elif args.cmd == "agents":
            _print(await _api("GET", "/api/agents"))
        elif args.cmd == "zones":
            if args.action == "run":
                await _zones_run_flow(args, _FOLLOW)
            elif args.action == "attach":
                await _zones_follow(args.run_id, _FOLLOW)
            elif args.action == "log":
                st = await _api("GET", f"/api/agent-runs/{args.run_id}")
                print(st.get("tail") or "(暂无输出)")
            elif args.action == "stop":
                _print(await _api("POST", f"/api/agent-runs/{args.run_id}/stop"))
            else:
                _print(await _api("GET", "/api/devzones"))

    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        rid = _FOLLOW.get("rid")
        if not rid:
            print()
            return
        default_stop = _FOLLOW.get("stop_default", False)
        prompt = "停止该代理运行？[Y/n] " if default_stop else "停止该代理运行？[y/N] "
        ans = input(f"\n中断跟随。{prompt}").strip().lower()
        want = (ans == "" and default_stop) or ans in ("y", "yes")
        try:
            if want:
                asyncio.run(_api("POST", f"/api/agent-runs/{rid}/stop"))
                print("已停止。")
            else:
                print(f"运行仍在后台（{rid}），jarvis zones attach {rid} 可回来看。")
        except Exception:  # noqa: BLE001
            print(f"\n运行仍在后台（{rid}）。")


if __name__ == "__main__":
    main()
