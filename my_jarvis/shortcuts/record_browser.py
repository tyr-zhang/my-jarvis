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
import re
import sys
from pathlib import Path

_SCENE_HELPER = '''def _jarvis_capture_scene(page, exc, out_dir):
    """把当前页面现场落盘：截图 + URL + 可交互元素摘要。"""
    info = {"error": str(exc)[:500], "url": ""}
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


def _jarvis_install_scene_hook():
    """把失败现场捕获挂到 Page.close：异常在途时先落现场再关页。

    录制/AI 产出的 run() 都在 finally 里先关页再让异常冒泡——等外层
    except 再找页面时页面已关、截图必败。异常传播期间 finally 里的
    sys.exc_info() 有值，在这一步落现场才能拿到真实截图。
    """
    import sys

    from playwright.sync_api import Page

    if getattr(Page.close, "_jarvis_hooked", False):
        return
    _orig_close = Page.close

    def _close(self, *args, **kwargs):
        try:
            exc = sys.exc_info()[1]
            out_dir = os.environ.get("JARVIS_FAILURE_DIR")
            if exc is not None and out_dir \
                    and not os.path.isfile(os.path.join(out_dir, "failure.json")):
                os.makedirs(out_dir, exist_ok=True)
                _jarvis_capture_scene(self, exc, out_dir)
        except Exception:
            pass
        return _orig_close(self, *args, **kwargs)

    _close._jarvis_hooked = True
    Page.close = _close


def _jarvis_find_page():
    """gc 扫描找 Page（Playwright 对象没有 contexts 索引）——兜底用。"""
    import gc

    from playwright.sync_api import Page

    pages = [o for o in gc.get_objects() if isinstance(o, Page)]
    return pages[-1] if pages else None


def _jarvis_dump_failure(exc):
    """失败现场捕获（外层兜底）：close 钩子没落盘时（页面未关就抛）补一次。"""
    try:
        out_dir = os.environ.get("JARVIS_FAILURE_DIR")
        if not out_dir:
            return
        os.makedirs(out_dir, exist_ok=True)
        if os.path.isfile(os.path.join(out_dir, "failure.json")):
            return
        page = _jarvis_find_page()
        if page is not None:
            _jarvis_capture_scene(page, exc, out_dir)
        else:
            with open(os.path.join(out_dir, "failure.json"), "w",
                      encoding="utf-8") as fh:
                json.dump({"error": str(exc)[:500], "url": ""}, fh,
                          ensure_ascii=False, indent=2)
    except Exception:
        pass  # 现场捕获失败不影响原异常抛出


_jarvis_install_scene_hook()


'''

_PREAMBLE = '''"""my-jarvis 浏览器录制脚本（playwright codegen 产出，已清洗明文凭据）。

参数：运行时经环境变量 JARVIS_PARAMS 传入 JSON，脚本里以 {{params.x}} 占位
的地方会在执行前被替换——若需改为运行时读取，用下面的 PARAMS 字典。
"""
import json
import os

PARAMS = json.loads(os.environ.get("JARVIS_PARAMS") or "{}")


''' + _SCENE_HELPER

# 旧版（bug：Playwright 对象没有 .contexts，page 永远是 None，现场只有文本）
_OLD_HELPER_TEXT = 'def _jarvis_dump_failure(playwright, exc):'
_OLD_WRAPPER = '_jarvis_dump_failure(playwright, _exc)'
_NEW_WRAPPER = '_jarvis_dump_failure(_exc)'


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

    - 含旧版捕获辅助（playwright.contexts 索引不存在，page 永远取不到）→
      原地升级为 gc 扫描版；
    - 已含新版捕获辅助（_jarvis_find_page）→ 原样返回（幂等）；
    - 含 sync_playwright 样板 → 注入捕获辅助 + try/except 包装；
    - 其余脚本（非 playwright 的 python 等）→ 原样返回。

    修复建议写回（fix apply / 一键修复）会把脚本整个替换成 LLM 的产出，
    录制时注入的捕获代码经常被丢掉——写回与验证执行前都调这里恢复。
    """
    if "_jarvis_find_page" in text:
        return text
    if "_jarvis_dump_failure" in text:
        # 旧版辅助升级：整体替换 helper 块 + 去掉包装调用的 playwright 实参
        old_block = re.compile(
            r"def _jarvis_dump_failure\(playwright, exc\):.*?"
            r"pass  # 现场捕获失败不影响原异常抛出\n\n\n", re.DOTALL)
        if old_block.search(text):
            text = old_block.sub(_SCENE_HELPER, text, count=1)
        return text.replace(_OLD_WRAPPER, _NEW_WRAPPER, 1)
    if "with sync_playwright() as playwright:" in text:
        text = text.replace(
            "with sync_playwright() as playwright:\n    run(playwright)",
            "with sync_playwright() as playwright:\n"
            "    try:\n"
            "        run(playwright)\n"
            "    except Exception as _exc:\n"
            f"        {_NEW_WRAPPER}\n"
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
