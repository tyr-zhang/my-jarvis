"""桌面 UI 录制：事件流 → JXA 脚本。

录制由独立进程 ui_recorder 完成（事件 tap 需要 CFRunLoop）；本模块负责把
它产出的 jsonl 事件翻译成可执行的 JXA（osascript -l JavaScript），回放路径与
tools/ui.py 的 ui_click / ui_type 完全一致，因此行为可预期、可审计。

选择器优先级：AX 元素的 "role:name" > 屏幕坐标。坐标步骤会被标注 fragile——
换分辨率或移动窗口即失效，这是方法本身的上限，不是实现缺陷。
"""
from __future__ import annotations
import json
from pathlib import Path

# 回放用的 JXA 头：与 tools/ui.py 的匹配逻辑同构（role:name，大小写不敏感，含子串）
_HEADER = """// my-jarvis 桌面录制回放脚本（JXA / osascript -l JavaScript）
// 匹配规则与 ui_click 一致："role:name" 两侧都需命中（空侧忽略）
const SE = Application('System Events');
function proc() {
  const ps = SE.processes.whose({frontmost: true});
  if (ps.length === 0) throw new Error('no frontmost process');
  return ps[0];
}
function get(el, prop) {
  try { const v = el[prop]; return (typeof v === 'function') ? v() : v; }
  catch (e) { return undefined; }
}
function str(v) {
  try { return (v === undefined || v === null) ? null : String(v); } catch (e) { return null; }
}
function match(el, q) {
  const role = (str(get(el, 'role')) || '').toLowerCase();
  const name = (str(get(el, 'name')) || '').toLowerCase();
  const desc = (str(get(el, 'description')) || '').toLowerCase();
  q = q.toLowerCase();
  if (q.includes(':')) {
    const parts = q.split(':');
    const wantRole = parts[0].trim(), wantName = parts.slice(1).join(':').trim();
    return (!wantRole || role.includes(wantRole)) &&
           (!wantName || name.includes(wantName) || desc.includes(wantName));
  }
  return name.includes(q) || desc.includes(q) || role.includes(q);
}
function find(el, q, depth) { return findTimed(el, q, depth, Date.now() + FIND_BUDGET_MS); }
// 浏览器把整页 DOM 暴露成 AX 树，全树遍历是分钟级（每次 uiElements() 都是
// 一次 AppleEvent 往返）——搜索必须带时间与节点预算，超时即止
const FIND_BUDGET_MS = 6000, DOCK_BUDGET_MS = 2000, FIND_MAX_NODES = 4000;
var findNodes = 0;
function findTimed(el, q, depth, deadline) {
  if (depth > 8 || Date.now() > deadline || findNodes <= 0) return null;
  findNodes--;
  if (match(el, q)) return el;
  let kids = [];
  try { kids = el.uiElements() || []; } catch (e) {}
  for (let i = 0; i < kids.length; i++) {
    if (Date.now() > deadline) return null;
    const hit = findTimed(kids[i], q, depth + 1, deadline);
    if (hit) return hit;
  }
  return null;
}
// 搜索范围：前台进程（uiElements 覆盖窗口与菜单栏）→ Dock（dockitem 不在
// 窗口树里）。都带预算；超时/找不到时用录制坐标兜底（比抛错好——那正是
// 用户当时点的地方）。
function clickTarget(q, fx, fy) {
  findNodes = FIND_MAX_NODES;
  const hit = findTimed(proc(), q, 0, Date.now() + FIND_BUDGET_MS);
  if (hit) { hit.click(); return; }
  try {
    const dhit = findTimed(SE.processes.byName('Dock'), q, 0,
                           Date.now() + DOCK_BUDGET_MS);
    if (dhit) { dhit.click(); return; }
  } catch (e) {}
  if (fx != null && fy != null) { winClick(fx, fy); return; }
  throw new Error('未找到元素: ' + q);
}
// 坐标兜底（旧版，纯屏幕坐标——窗口一挪就歪）
function clickAt(x, y) { proc().click({at: [x, y]}); }
// 窗口相对坐标：先拿前台窗口当前左上角，加上录制时的偏移 → 窗口挪动也能点对
// 取不到窗口位置时退回纯屏幕坐标
function winClick(wx, wy) {
  try {
    const wins = proc().windows();
    if (wins.length > 0) {
      const pos = wins[0].position();
      proc().click({at: [pos.x + wx, pos.y + wy]});
      return;
    }
  } catch (e) {}
  proc().click({at: [wx, wy]});   // 退化为绝对坐标
}
function typeText(t) { SE.keystroke(t); }
const KEYCODES = {return: 36, tab: 48, delete: 51, escape: 53,
                  left: 123, right: 124, down: 125, up: 126};
function pressKey(k) { SE.keyCode(KEYCODES[k] || 36); }
function activate(app) { Application(app).activate(); delay(0.4); }
"""


def _jxa_str(s: str) -> str:
    return json.dumps(str(s), ensure_ascii=False)


def read_events(path: Path) -> list[dict]:
    if not path.exists():
        return []
    out = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            out.append(json.loads(line))
        except Exception:  # noqa: BLE001
            continue
    return out


def events_to_jxa(events: list[dict]) -> tuple[str, list[str]]:
    """事件流 → (JXA 脚本, 告警列表)。"""
    events = _strip_stop_click(events)
    body: list[str] = []
    warnings: list[str] = []
    step = 0
    for ev in events:
        t = ev.get("t")
        if t == "activate" and ev.get("app"):
            body.append(f"activate({_jxa_str(ev['app'])});")
        elif t == "click":
            step += 1
            label = ev.get("name") or ev.get("desc") or ""
            role = ev.get("role") or ""
            if label:
                sel = f"{role.replace('AX', '').lower()}:{label}" if role else label
                body.append(f"// 步骤 {step}: 点击 {label}")
                # 带上窗口相对坐标：元素找不到时的兜底（窗口挪了也能点对）
                wx, wy = ev.get("wx"), ev.get("wy")
                fx = int(wx) if wx is not None else int(ev.get("x", 0))
                fy = int(wy) if wy is not None else int(ev.get("y", 0))
                body.append(f"clickTarget({_jxa_str(sel)}, {fx}, {fy});")
            else:
                wx, wy = ev.get("wx"), ev.get("wy")
                if wx is not None and wy is not None:
                    body.append(f"// 步骤 {step}: 窗口相对坐标点击（窗口可移动，布局变了才失效）")
                    body.append(f"winClick({int(wx)}, {int(wy)});")
                else:
                    body.append(f"// 步骤 {step}: 坐标点击（未取到可定位元素，窗口移动会失效）")
                    body.append(f"clickAt({int(ev.get('x', 0))}, {int(ev.get('y', 0))});")
                warnings.append(f"第 {step} 步按坐标回放（窗口相对：({wx}, {wy})，"
                                "建议改成元素定位或重录该步")
            body.append("delay(0.3);")
        elif t == "type" and ev.get("text"):
            step += 1
            body.append(f"// 步骤 {step}: 键入文本")
            body.append(f"typeText({_jxa_str(ev['text'])});")
            body.append("delay(0.2);")
        elif t == "key" and ev.get("key"):
            step += 1
            body.append(f"// 步骤 {step}: 按键 {ev['key']}")
            body.append(f"pressKey({_jxa_str(ev['key'])});")
            body.append("delay(0.3);")
        elif t == "error":
            warnings.append(str(ev.get("message") or "录制失败"))
        elif t == "warn":
            warnings.append(str(ev.get("message") or ""))

    if not body:
        return "", warnings or ["没有捕获到任何操作"]
    script = _HEADER + "\n" + "\n".join(body) + "\n'录制回放完成';\n"
    return script, warnings


# 「停止录制」按钮本身的点击：从网页端停止的桌面录制，末尾必然带上这一步
# （结束录制靠的就是点它）；回放时抽屉没开、按钮不存在，脚本必然失败
_STOP_BUTTON_LABELS = ("停止录制",)


def _label(ev: dict) -> str:
    return str(ev.get("name") or ev.get("desc") or "")


def _strip_stop_click(events: list[dict]) -> list[dict]:
    """剥掉录制收尾时点「停止录制」的收尾动作。

    - 尾部「停止录制」元素点击（可能连点了几次）；
    - 紧邻其前的一次无标签坐标点击——大概率是对准按钮没点中的第一下
      （AX 没解析出标签），回放会在按钮位置乱点；若那里恰好是运行抽屉的
      「执行」按钮，会把流程再触发一遍。
    宁少勿多：坐标点击至多剥紧邻的一次；末尾多余的 activate 不剥（无害）。
    事件流以 end/warn 收尾——它们不是动作，跳过后再从尾部剥。
    """
    out = list(events)
    tail: list[dict] = []
    while out and out[-1].get("t") in ("end", "warn"):
        tail.append(out.pop())
    stripped = False
    while (out and out[-1].get("t") == "click"
           and _label(out[-1]) in _STOP_BUTTON_LABELS):
        out.pop()
        stripped = True
    if (stripped and out and out[-1].get("t") == "click"
            and not _label(out[-1])):
        out.pop()
    out.extend(reversed(tail))
    return out


def recorder_available() -> tuple[bool, str]:
    """检查桌面录制依赖（macOS: pyobjc）。"""
    import importlib.util
    from my_jarvis.platform import ADAPTER
    for mod, hint in (("Quartz", "pyobjc-framework-Quartz"),
                      ("ApplicationServices", "pyobjc-framework-ApplicationServices")):
        if importlib.util.find_spec(mod) is None:
            return False, (f"桌面录制（macOS）需要 {hint}。请安装可选依赖："
                           f"{ADAPTER.extra_install_hint('record')}；"
                           "另需系统「辅助功能」与「输入监控」授权")
    return True, ""
