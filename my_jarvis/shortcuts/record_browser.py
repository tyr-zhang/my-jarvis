"""浏览器录制：playwright codegen 会话。

codegen 会开一个真实浏览器窗口，你照常登录、点击、查询；关掉窗口即结束，
生成的 python 脚本就是这条快捷指令的本体（script.kind=python，参数经
JARVIS_PARAMS 注入）。

不能走 tools/base.run_spec：那是阻塞 + 超时的一次性执行，而录制是交互式、
时长不定的，必须以独立子进程方式拉起，由管理台轮询状态。

安全：codegen 会把录制时手输的内容原样写进脚本（含密码），落盘前一律经
secrets.scrub_script 清洗。
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

_PREAMBLE = '''"""my-jarvis 浏览器录制脚本（playwright codegen 产出，已清洗明文凭据）。

参数：运行时经环境变量 JARVIS_PARAMS 传入 JSON，脚本里以 {{params.x}} 占位
的地方会在执行前被替换——若需改为运行时读取，用下面的 PARAMS 字典。
"""
import json
import os

PARAMS = json.loads(os.environ.get("JARVIS_PARAMS") or "{}")


def _jarvis_dump_failure(playwright, exc):
    """失败现场捕获：截图 + URL + 可交互元素摘要 → JARVIS_FAILURE_DIR（供 AI 修复）。"""
    try:
        out_dir = os.environ.get("JARVIS_FAILURE_DIR")
        if not out_dir:
            return
        os.makedirs(out_dir, exist_ok=True)
        ctxs = getattr(playwright, "contexts", None) or []
        page = ctxs[0].pages[0] if ctxs and ctxs[0].pages else None
        info = {"error": str(exc)[:500], "url": ""}
        if page is not None:
            try:
                info["url"] = page.url
                page.screenshot(path=os.path.join(out_dir, "failure.png"),
                                full_page=False)
            except Exception:
                pass
            try:
                els = page.eval_on_selector_all(
                    "a,button,input,select,textarea,[role=button],[role=textbox]",
                    "els => els.slice(0, 60).map(e => ({tag: e.tagName,"
                    " text: (e.innerText || e.value || e.placeholder || '').slice(0, 60),"
                    " id: e.id, cls: e.className.slice(0, 60)}))")
                info["elements"] = els
            except Exception:
                pass
        with open(os.path.join(out_dir, "failure.json"), "w", encoding="utf-8") as fh:
            json.dump(info, fh, ensure_ascii=False, indent=2)
    except Exception:
        pass  # 现场捕获失败不影响原异常抛出


'''


def available() -> tuple[bool, str]:
    if importlib.util.find_spec("playwright") is None:
        from my_jarvis.platform import ADAPTER
        return False, ('浏览器录制需要 playwright。请安装可选依赖：'
                       f"{ADAPTER.extra_install_hint('record')} "
                       '且执行 playwright install chromium')
    return True, ""


def codegen_argv(out_file: Path, url: str = "") -> list[str]:
    argv = [sys.executable, "-m", "playwright", "codegen",
            "--target", "python", "-o", str(out_file)]
    if url:
        argv.append(url)
    return argv


def ensure_failure_capture(text: str) -> str:
    """保证 playwright 脚本带失败现场捕获（AI 修复的输入）。

    - 已含捕获辅助（_jarvis_dump_failure）→ 原样返回（幂等）；
    - 含 sync_playwright 样板 → 注入捕获辅助 + try/except 包装；
    - 其余脚本（非 playwright 的 python 等）→ 原样返回。

    修复建议写回（fix apply / 一键修复）会把脚本整个替换成 LLM 的产出，
    录制时注入的捕获代码经常被丢掉——写回与验证执行前都调这里恢复。
    """
    if "_jarvis_dump_failure" in text:
        return text
    if "with sync_playwright() as playwright:" in text:
        text = text.replace(
            "with sync_playwright() as playwright:\n    run(playwright)",
            "with sync_playwright() as playwright:\n"
            "    try:\n"
            "        run(playwright)\n"
            "    except Exception as _exc:\n"
            "        _jarvis_dump_failure(playwright, _exc)\n"
            "        raise", 1)
        return _PREAMBLE + text
    return text


def collect(out_file: Path) -> tuple[str, dict, list[str]]:
    """读取 codegen 产物并清洗。返回 (脚本文本, 新增参数, 告警)。"""
    from my_jarvis.shortcuts.secrets import scrub_script, scrub_warning
    if not out_file.exists():
        return "", {}, ["codegen 未生成脚本（录制窗口可能被直接关闭）"]
    raw = out_file.read_text(encoding="utf-8", errors="replace")
    if not raw.strip():
        return "", {}, ["录制脚本为空（没有捕获到任何操作）"]
    res = scrub_script(raw)
    warnings = []
    warn = scrub_warning(res)
    if warn:
        warnings.append(warn)
    text = res.text
    # 注入失败现场捕获：run(playwright) 异常时先落现场再重抛（AI 修复的输入）
    return ensure_failure_capture(text), res.params, warnings
