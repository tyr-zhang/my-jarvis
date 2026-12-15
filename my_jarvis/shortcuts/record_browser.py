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

import ast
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


def codegen_argv(out_file: Path, url: str = "",
                 load_storage: Path | None = None) -> list[str]:
    argv = [sys.executable, "-m", "playwright", "codegen",
            "--target", "python", "-o", str(out_file)]
    if load_storage is not None:
        # 预载登录态（persistent profile 导出的 storage state）——录制时
        # 直接带会话操作，不再跳登录页
        argv.append(f"--load-storage={load_storage}")
    if url:
        argv.append(url)
    return argv


def profile_dir(name: str) -> Path | None:
    """浏览器 profile 目录：~/.my-jarvis/browser-profiles/<name>（JARVIS_HOME 下）。

    与业务快捷指令 persistent context 使用的目录同一约定；name 非法/为空返回 None。"""
    if not name or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}", str(name)):
        return None
    from my_jarvis.gateway.paths import DATA_DIR
    return DATA_DIR / "browser-profiles" / str(name)


def export_storage_state(profile_name: str, out_file: Path) -> Path | None:
    """从 persistent profile 导出 storage state（cookies + localStorage）供
    codegen --load-storage 预载——录制窗口因此带着登录态启动。profile 不存在
    或被占用（其他进程持锁）返回 None（录制退化为无预载）。"""
    pdir = profile_dir(profile_name)
    if pdir is None or not pdir.is_dir() or not any(pdir.iterdir()):
        return None
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            ctx = pw.chromium.launch_persistent_context(str(pdir), headless=True)
            try:
                ctx.storage_state(path=str(out_file))
            finally:
                ctx.close()
        return out_file if out_file.exists() else None
    except Exception:  # noqa: BLE001
        return None


def apply_persistent_launch(text: str, profile_name: str) -> str:
    """把 codegen 生成的 launch/new_context 样板改写为 persistent context
    （脚本运行时与录制时使用同一 profile——登录态跨运行复用）。"""
    pdir = profile_dir(profile_name)
    if pdir is None:
        return text
    rel = f"~/.my-jarvis/browser-profiles/{profile_name}"
    m = re.search(
        r"(?m)^(\s*)browser = playwright\.chromium\.launch\([^)]*\)\n"
        r"\s*context = browser\.new_context\([^)]*\)\n"
        r"\s*page = context\.new_page\(\)", text)
    if m is None:
        return text  # 样板与预期不符（codegen 版本差异）——保持原样
    ind = m.group(1)
    lines = (
        "import os as _os",
        f"_PROFILE = _os.path.expanduser({rel!r})",
        "_os.makedirs(_PROFILE, exist_ok=True)",
        ("context = playwright.chromium.launch_persistent_context("
        "_PROFILE, headless=False)"),
        "page = context.pages[0] if context.pages else context.new_page()",
    )
    out = text[:m.start()] + "\n".join(ind + ln for ln in lines) + text[m.end():]
    out = re.sub(r"(\n\s*)context\.close\(\)\n\s*browser\.close\(\)",
                 r"\1context.close()", out, count=1)
    return out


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


_VAULT_HELPER = '''

def _vault_secret(name: str) -> str:
    """密钥取值：agent-pwd fill 注入的 env（AGENT_PWD_FILL_<NAME>）优先；
    回落一次性运行参数（JARVIS_PARAMS 里同名键，用完即弃不入库）。"""
    v = os.environ.get("AGENT_PWD_FILL_" + name.upper())
    return v if v else str(PARAMS.get(name) or "")
'''


def ensure_vault_script(text: str, params: dict,
                       field_map: dict[str, str] | None = None) -> str:
    """把密钥占位符规范化成真实取密调用，并验证浏览器 Python 草稿。

    scrub_script 保留原密码字面量的引号，因此必须先替换整个带引号的
    占位符；只替换内部文本会把调用变成非法嵌套引号或普通字符串。
    AI 整理与最终保存也复用本函数，不能只依赖提示词维持安全结构。
    field_map 可把录制参数名映射为 agent-pwd 标准字段名（如 password）。
    """
    fields = sorted(
        name for name, spec in params.items()
        if isinstance(spec, dict) and spec.get("secret")
    )
    if not fields:
        return text
    if not isinstance(text, str):
        raise TypeError("凭据脚本必须为 Python 文本")
    field_map = field_map or {}
    expected = {field_map.get(name, name) for name in fields}

    for name in fields:
        placeholder = "{{params." + name + "}}"
        reference = f"_vault_secret({field_map.get(name, name)!r})"
        for quote in ('"', "'"):
            text = text.replace(quote + placeholder + quote, reference)
            text = text.replace(f"_vault_secret({quote}{name}{quote})", reference)
        text = text.replace(placeholder, reference)

    if "def _vault_secret(" not in text:
        helper = _VAULT_HELPER.strip()
        anchor = 'PARAMS = json.loads(os.environ.get("JARVIS_PARAMS") or "{}")'
        if anchor in text:
            text = text.replace(anchor, anchor + "\n\n\n" + helper, 1)
        else:
            text = (
                "import json\nimport os\n\n"
                'PARAMS = json.loads(os.environ.get("JARVIS_PARAMS") or "{}")'
                "\n\n\n" + helper + "\n\n"
            ) + text

    try:
        tree = ast.parse(text)
    except SyntaxError as exc:
        location = f"第 {exc.lineno} 行" if exc.lineno else "未知行"
        raise ValueError(f"凭据脚本不是合法 Python（{location}），请重新整理") from exc

    referenced: set[str] = set()
    for node in ast.walk(tree):
        if not (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "_vault_secret"
        ):
            continue
        args = list(node.args)
        args.extend(kw.value for kw in node.keywords if kw.arg == "name")
        for arg in args:
            if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                referenced.add(arg.value)
    missing = sorted(expected - referenced)
    if missing:
        raise ValueError(
            "密钥参数缺少有效的 _vault_secret 调用："
            + "、".join(missing)
            + "；请恢复原取密结构后重试"
        )

    for node in ast.walk(tree):
        if not (isinstance(node, ast.Constant) and isinstance(node.value, str)):
            continue
        if "_vault_secret(" in node.value or any(
            "{{params." + name + "}}" in node.value for name in fields
        ):
            raise ValueError("密钥引用不能放在字符串字面量中，请恢复原取密结构")
    return text


def collect(out_file: Path, profile: str = "", values_out: dict | None = None,
           username_out: dict | None = None) -> tuple[str, dict, list[str]]:
    """读取 codegen 产物并清洗。返回 (脚本文本, 新增参数, 告警)。

    profile 非空时把 launch 样板改写为 persistent context（与录制预载的
    登录态同一 profile——运行时复用登录态）。检测到清洗密钥（{{params.secretN}}）
    时：脚本改为从 agent-pwd 注入的 env 读值（外层由保存时生成的 wrapper
    fill/apply 包装），参数标记 secret:true——明文不再经运行参数/记录流转。
    values_out/username_out 仅用于内存中的凭据创建，调用方不得持久化。"""
    from my_jarvis.shortcuts.secrets import capture_username, scrub_script, scrub_warning
    if not out_file.exists():
        return "", {}, ["codegen 未生成脚本（录制窗口可能被直接关闭）"]
    raw = out_file.read_text(encoding="utf-8", errors="replace")
    if not raw.strip():
        return "", {}, ["录制脚本为空（没有捕获到任何操作）"]
    if username_out is not None:
        username_out["value"] = capture_username(raw)
    res = scrub_script(raw)
    if values_out is not None:
        values_out.update(res.values)
    warnings = []
    warn = scrub_warning(res)
    if warn:
        warnings.append(warn)
    text = res.text
    # 注入失败现场捕获：run(playwright) 异常时先落现场再重抛（AI 修复的输入）
    text = ensure_failure_capture(text)
    if res.params:
        for name in sorted(res.params):
            res.params[name]["secret"] = True
        warnings.append("检测到密钥参数（"
                        + "、".join(sorted(res.params))
                        + "）：保存后脚本将经 agent-pwd fill 注入 vault 凭据"
                        "（表单填值则作为一次性密码），运行记录已脱敏")
    if profile:
        text = apply_persistent_launch(text, profile)
        if "_PROFILE" not in text:
            warnings.append("脚本启动样板未改写为 persistent context"
                            "（codegen 产物与预期不符）")
    if res.params:
        text = ensure_vault_script(text, res.params)
    return text, res.params, warnings
