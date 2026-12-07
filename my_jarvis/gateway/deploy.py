"""常驻部署：macOS launchd 用户级 LaunchAgent（KeepAlive + RunAtLoad）。

Windows 侧给出 NSSM 服务指引（UIA 适配接入后启用）。
"""
from __future__ import annotations
import logging
import subprocess
import sys
from pathlib import Path

log = logging.getLogger("jarvis.deploy")

LABEL = "com.my-jarvis.gateway"
PLIST = Path.home() / "Library" / "LaunchAgents" / f"{LABEL}.plist"

_PLIST_TMPL = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>{label}</string>
  <key>ProgramArguments</key>
  <array>
    <string>{python}</string>
    <string>-m</string>
    <string>my_jarvis.gateway.app</string>
  </array>
  <key>WorkingDirectory</key><string>{workdir}</string>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ProcessType</key><string>Background</string>
  <key>StandardOutPath</key><string>{stdout}</string>
  <key>StandardErrorPath</key><string>{stderr}</string>
</dict>
</plist>
"""


def _repo_root() -> Path:
    return Path(__file__).parent.parent.parent.resolve()


def install() -> str:
    """安装 LaunchAgent 并加载。返回人类可读结果。"""
    if sys.platform != "darwin":
        return ("Windows 部署：建议用 NSSM 注册服务：\n"
                f'  nssm install my-jarvis "{sys.executable}" "-m my_jarvis.gateway.app"\n'
                f'  nssm set my-jarvis AppDirectory {_repo_root()}\n'
                "  nssm start my-jarvis")
    from my_jarvis.gateway.paths import LOG_DIR
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    workdir = _repo_root()
    if workdir.name == "site-packages" or "site-packages" in str(workdir):  # pip 安装场景
        workdir = Path.home()
    PLIST.parent.mkdir(parents=True, exist_ok=True)
    PLIST.write_text(_PLIST_TMPL.format(
        label=LABEL, python=sys.executable, workdir=workdir,
        stdout=LOG_DIR / "launchd.out.log", stderr=LOG_DIR / "launchd.err.log"),
        encoding="utf-8")

    uid = subprocess.run(["id", "-u"], capture_output=True, text=True,
                         encoding="utf-8", errors="replace").stdout.strip()
    for cmd in (["launchctl", "bootstrap", f"gui/{uid}", str(PLIST)],
                ["launchctl", "load", "-w", str(PLIST)]):  # 旧版 macOS 兜底
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                           errors="replace")
        if r.returncode == 0:
            log.info("launchd installed: %s", PLIST)
            return (f"已安装并启动 LaunchAgent（开机自启，崩溃自动拉起）。\n"
                    f"  plist: {PLIST}\n  日志: {LOG_DIR}/launchd.out.log")
        log.debug("launchctl %s failed: %s", cmd[1], r.stderr.strip())
    return (f"plist 已写入 {PLIST}，但 launchctl 加载失败；"
            "请手动执行: launchctl bootstrap " + f"gui/{uid} {PLIST}")


def uninstall() -> str:
    if sys.platform != "darwin":
        return "Windows：nssm remove my-jarvis confirm"
    uid = subprocess.run(["id", "-u"], capture_output=True, text=True).stdout.strip()
    for cmd in (["launchctl", "bootout", f"gui/{uid}/{LABEL}"],
                ["launchctl", "unload", "-w", str(PLIST)]):
        subprocess.run(cmd, capture_output=True, text=True)
    if PLIST.exists():
        PLIST.unlink()
    return "已卸载 LaunchAgent（gateway 若在运行也会停止）"


def service_status() -> str:
    """查询 launchd 服务状态。"""
    if sys.platform != "darwin":
        return "Windows：nssm status my-jarvis"
    r = subprocess.run(["launchctl", "print", f"gui/{subprocess.run(['id','-u'], capture_output=True, text=True).stdout.strip()}/{LABEL}"],
                       capture_output=True, text=True)
    if r.returncode != 0:
        return f"{LABEL}: 未安装/未运行"
    state = "running" if "pid = " in r.stdout else "loaded (not running)"
    return f"{LABEL}: {state}"
