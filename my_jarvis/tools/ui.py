"""桌面 UI 工具（ui-agent）：平台自适应。

macOS：run_applescript（应用字典）+ System Events（JXA）实现 ui_inspect/ui_click/ui_type
+ screencapture 截图。System Events UI 脚本化要求宿主进程具备辅助功能权限，
无权限时返回明确指引而非崩溃。
Windows：UIA 适配待接入，工具返回说明。
"""
from __future__ import annotations
import json
import time
from pathlib import Path

from agents import function_tool

from my_jarvis.platform import ADAPTER
from my_jarvis.tools.base import ExecSpec, run_spec
from my_jarvis.tools.context import guard

_NEED_AX_HINT = ("未获得辅助功能权限。请在 系统设置 → 隐私与安全性 → 辅助功能 中，"
                 "为运行 Gateway 的终端/应用授权后重试。")


def _win_unsupported(name: str) -> str:
    return f"{name}：Windows UIA 适配待接入，当前仅支持 macOS。"


# ── JXA 脚本（System Events）──

_INSPECT_JXA = """
const SE = Application('System Events');
const procs = SE.processes.whose({frontmost: true});
if (procs.length === 0) { JSON.stringify({error: 'no frontmost process'}); }
else {
  const proc = procs[0];
  function get(el, prop) {
    try {
      const v = el[prop];
      return (typeof v === 'function') ? v() : v;
    } catch (e) { return undefined; }
  }
  function str(v) {
    try { return (v === undefined || v === null) ? null : String(v); }
    catch (e) { return null; }
  }
  function dump(el, depth, maxDepth) {
    const o = {role: str(get(el, 'role')), name: str(get(el, 'name')),
               desc: str(get(el, 'description'))};
    const v = get(el, 'value');
    if (v !== undefined) o.value = str(v);
    if (depth < maxDepth) {
      let kids = [];
      try { kids = el.uiElements() || []; } catch (e) {}
      const ch = [];
      for (let i = 0; i < Math.min(kids.length, 40); i++) ch.push(dump(kids[i], depth + 1, maxDepth));
      if (ch.length) o.children = ch;
    }
    return o;
  }
  const wins = proc.windows();
  const out = {app: str(proc.name()), windows: []};
  for (let i = 0; i < Math.min(wins.length, 3); i++) out.windows.push(dump(wins[i], 0, MAXDEPTH));
  JSON.stringify(out);
}
"""


def _click_jxa() -> str:
    return """
const SE = Application('System Events');
const procs = SE.processes.whose({frontmost: true});
if (procs.length === 0) { JSON.stringify({error: 'no frontmost process'}); }
else {
  const proc = procs[0];
  const QUERY = QUERY_JSON;
  function get(el, prop) {
    try { const v = el[prop]; return (typeof v === 'function') ? v() : v; }
    catch (e) { return undefined; }
  }
  function str(v) { try { return (v === undefined || v === null) ? null : String(v); } catch (e) { return null; } }
  function match(el) {
    const role = (str(get(el, 'role')) || '').toLowerCase();
    const name = (str(get(el, 'name')) || '').toLowerCase();
    const desc = (str(get(el, 'description')) || '').toLowerCase();
    const q = QUERY.toLowerCase();
    if (q.includes(':')) {
      // "role:name" 形式：两侧都需命中（空侧忽略），避免只按 role 误击第一个元素
      const parts = q.split(':');
      const wantRole = parts[0].trim(), wantName = parts.slice(1).join(':').trim();
      const roleHit = !wantRole || role.includes(wantRole);
      const nameHit = !wantName || name.includes(wantName) || desc.includes(wantName);
      return roleHit && nameHit;
    }
    return name.includes(q) || desc.includes(q) || role.includes(q);
  }
  function find(el, depth) {
    if (depth > 5) return null;
    if (match(el)) return el;
    let kids = [];
    try { kids = el.uiElements() || []; } catch (e) {}
    for (let i = 0; i < kids.length; i++) {
      const hit = find(kids[i], depth + 1);
      if (hit) return hit;
    }
    return null;
  }
  const wins = proc.windows();
  for (let i = 0; i < wins.length; i++) {
    const hit = find(wins[i], 0);
    if (hit) {
      try {
        hit.click();
        JSON.stringify({clicked: str(get(hit, 'role')) + ' ' + (str(get(hit, 'name')) || str(get(hit, 'description')) || '')});
      } catch (e) {
        JSON.stringify({error: '元素不支持 click: ' + e.message, role: str(get(hit, 'role'))});
      }
      break;
    } else if (i === wins.length - 1) {
      JSON.stringify({error: 'not found: ' + QUERY});
    }
  }
}
"""


_TYPE_JXA = """
const SE = Application('System Events');
SE.keystroke(TEXT_JSON);
'ok';
"""


async def _run_jxa(source: str, timeout: int = 30) -> str:
    """osascript -l JavaScript 执行；返回 stdout（JXA 最后表达式）。"""
    result = await run_spec(ExecSpec(kind="jxa", script_text=source, timeout=timeout))
    if not result.ok and ("assistive" in result.stderr.lower() or "-1719" in result.stderr
                          or "-25211" in result.stderr or "not allowed" in result.stderr.lower()):
        return _NEED_AX_HINT
    return result.brief(limit=6000)


@function_tool
async def run_applescript(script: str) -> str:
    """执行 AppleScript 脚本控制 macOS 应用（仅 macOS 平台）。

    script: AppleScript 脚本文本
    """
    await guard({"tool": "run_applescript", "kind": "applescript", "script_text": script},
                f"AppleScript: {script[:120]}")
    result = await run_spec(ExecSpec(kind="applescript", script_text=script, timeout=60))
    return result.brief()


@function_tool
async def ui_inspect(max_depth: int = 3) -> str:
    """读取前台应用的 UI 元素树（macOS System Events / Accessibility）。

    返回 JSON 树：窗口 → 元素（role/name/desc/value/children）。用于定位控件后再 ui_click。

    max_depth: 元素树深度上限（默认 3，太大输出冗长）
    """
    if not ADAPTER.is_mac:
        return _win_unsupported("ui_inspect")
    await guard({"tool": "ui_inspect", "kind": "command", "command": "ui_inspect",
                 "risk": "readonly"},
                "读取前台应用 UI 元素树（只读）")
    out = await _run_jxa(_INSPECT_JXA.replace("MAXDEPTH", str(max(1, min(max_depth, 6)))))
    try:  # 压缩输出：只保留命中关键词的行
        data = json.loads(out.strip().splitlines()[-1])
        return json.dumps(data, ensure_ascii=False)[:6000]
    except Exception:
        return out


@function_tool
async def ui_click(target: str) -> str:
    """点击前台应用中匹配的 UI 元素（macOS，需辅助功能权限）。

    target: 元素定位描述。可用 "role:name" 精确（如 "button:登录"），或仅名称/描述（如 "登录"）
    """
    if not ADAPTER.is_mac:
        return _win_unsupported("ui_click")
    await guard({"tool": "ui_click", "kind": "command", "command": f"ui_click {target}",
                 "risk": "write"},
                f"点击 UI 元素: {target}")
    src = _click_jxa().replace("QUERY_JSON", json.dumps(target, ensure_ascii=False))
    return await _run_jxa(src)


@function_tool
async def ui_type(text: str) -> str:
    """向当前聚焦的输入框键入文本（macOS，需辅助功能权限）。点击输入框后使用。

    text: 要键入的文本
    """
    if not ADAPTER.is_mac:
        return _win_unsupported("ui_type")
    await guard({"tool": "ui_type", "kind": "command", "command": f"ui_type {text[:40]}",
                 "risk": "write"},
                f"键入文本: {text[:40]}")
    src = _TYPE_JXA.replace("TEXT_JSON", json.dumps(text, ensure_ascii=False))
    return await _run_jxa(src)


@function_tool
async def take_screenshot(path: str = "") -> str:
    """截取全屏保存为 PNG（macOS screencapture），返回文件路径。

    path: 保存路径，留空则存到 ~/.my-jarvis/screenshots/
    """
    if not ADAPTER.is_mac:
        return "take_screenshot：Windows 适配待接入（可用 Snipping Tool）。"
    from my_jarvis.gateway.paths import DATA_DIR
    if path:
        target = Path(path).expanduser()
    else:
        d = DATA_DIR / "screenshots"
        d.mkdir(parents=True, exist_ok=True)
        target = d / f"shot-{time.strftime('%Y%m%d-%H%M%S')}.png"
    await guard({"tool": "take_screenshot", "kind": "command",
                 "command": "screencapture", "risk": "readonly"},
                f"截屏保存到 {target}")
    result = await run_spec(ExecSpec(kind="shell",
                                      script_text=f'screencapture -x "{target}"', timeout=15))
    if result.ok:
        return f"截图已保存: {target}"
    return result.brief()


UI_TOOLS = [run_applescript, ui_inspect, ui_click, ui_type, take_screenshot]
