"""快捷指令测试：注册器 / 分类树 / 执行（权限路径）/ 录制清洗 / API / 工作流节点 / 定时。"""

from __future__ import annotations

import ast
import asyncio
import importlib
import importlib.util
import json
import shutil
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path

import pytest

PERM_YAML = Path(__file__).parent.parent / "config" / "permissions.yaml"


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_HOME", str(tmp_path))
    import my_jarvis.gateway.paths as paths

    importlib.reload(paths)
    import my_jarvis.gateway.session as session_mod

    importlib.reload(session_mod)
    import my_jarvis.tools.memory as memory_mod

    importlib.reload(memory_mod)
    import my_jarvis.gateway.router as router_mod

    importlib.reload(router_mod)
    import my_jarvis.gateway.app as app_mod

    importlib.reload(app_mod)
    import my_jarvis.shortcuts.runner as runner_mod

    runner_mod._SESSIONS = None  # 会话管理器单例重绑新 DATA_DIR（不清会串测试）
    # 确认闸口的 API 测试需要挂起语义：模板 cli/web trust:full 会把 write
    # 降级放行。剥掉 contexts（入口信任 + 夜间窗口）恢复纯 category 判定
    app_mod.engine.contexts = {}

    async def fake_run_agent(text, script_tools=None, session=None, workspace=None):
        return f"agent: {text}"

    monkeypatch.setattr(router_mod, "run_agent", fake_run_agent)
    import my_jarvis.agent.core as core_mod

    monkeypatch.setattr(core_mod, "run_agent", fake_run_agent)
    import my_jarvis.tools.confirmbus as confirmbus

    async def fake_wait(action_id, timeout_min):
        return False          # 确认闸门：测试内立即超时，不等真人

    monkeypatch.setattr(confirmbus, "wait_approved", fake_wait)
    from fastapi.testclient import TestClient

    with TestClient(app_mod.app) as c:
        yield c, app_mod


@pytest.fixture()
def sc_dir(tmp_path, monkeypatch):
    """隔离快捷指令目录（注册器层测试用）。"""
    import my_jarvis.gateway.paths as paths

    monkeypatch.setattr(paths, "SHORTCUTS_DIR", tmp_path / "shortcuts")
    return tmp_path / "shortcuts"


def _data(**kw) -> dict:
    base = {
        "id": "disk-usage",
        "name": "磁盘占用",
        "description": "看目录占用",
        "category": "系统",
        "subcategory": "巡检",
            "script": {"kind": "shell", "risk": "readonly", "timeout": 30},
            "script_text": "echo {{params.path}}",
        "params": {"path": {"type": "string", "default": "/tmp"}},
    }
    base.update(kw)
    return base


# ── 注册器 ──


class TestRegistry:
    def test_write_load_roundtrip(self, sc_dir):
        from my_jarvis.shortcuts import create_shortcut, get_shortcut

        create_shortcut(_data())
        s = get_shortcut("disk-usage")
        assert s is not None
        assert s.name == "磁盘占用" and s.category == "系统" and s.subcategory == "巡检"
        assert s.script_kind == "shell" and s.risk == "readonly" and s.timeout == 30
        assert s.script_text() == "echo {{params.path}}"
        assert s.script_path.name == "script.sh" and s.script_path.exists()
        assert s.is_active() and s.recorded_from == "manual"

    def test_validation(self, sc_dir):
        from my_jarvis.shortcuts import validate_shortcut

        assert not validate_shortcut(_data())
        assert any("id" in e for e in validate_shortcut(_data(id="X")))
        assert any("description" in e for e in validate_shortcut(_data(description="")))
        assert any("category" in e for e in validate_shortcut(_data(category="不存在")))
        assert any(
            "script.kind" in e
            for e in validate_shortcut(_data(script={"kind": "perl"}))
        )
        assert any("脚本内容" in e for e in validate_shortcut(_data(script_text="  ")))

    def test_duplicate_id_rejected(self, sc_dir):
        from my_jarvis.shortcuts import create_shortcut

        create_shortcut(_data())
        with pytest.raises(ValueError, match="已存在"):
            create_shortcut(_data())

    def test_update_switch_kind_moves_file(self, sc_dir):
        from my_jarvis.shortcuts import create_shortcut, update_shortcut

        create_shortcut(_data())
        s = update_shortcut(
            "disk-usage", {"script": {"kind": "python"}, "script_text": "print(1)"}
        )
        assert s.script_path.name == "script.py" and s.script_text() == "print(1)"
        assert not (s.root / "script.sh").exists()   # 旧扩展名文件已清理
        assert s.manifest["version"] == 2

    def test_status_and_delete(self, sc_dir):
        from my_jarvis.shortcuts import (
            create_shortcut,
            delete_shortcut,
            get_shortcut,
            set_shortcut_status,
        )

        create_shortcut(_data())
        set_shortcut_status("disk-usage", "disabled")
        assert not get_shortcut("disk-usage").is_active()
        assert delete_shortcut("disk-usage") is True
        assert get_shortcut("disk-usage") is None

    def test_category_tree_and_prompt(self, sc_dir):
        from my_jarvis.shortcuts import (
            CATEGORIES,
            category_tree,
            create_shortcut,
            shortcut_prompt_section,
        )

        create_shortcut(_data())
        create_shortcut(_data(id="disk-clean", name="清理", subcategory="清理"))
        create_shortcut(
            _data(id="note-new", name="便签", category="办公", subcategory="")
        )
        tree = {t["category"]: t for t in category_tree()}
        assert list(tree) == list(CATEGORIES)          # 一级始终给全预置项
        assert tree["系统"]["count"] == 2
        assert {s["name"] for s in tree["系统"]["subcategories"]} == {"巡检", "清理"}
        assert tree["办公"]["subcategories"] == [{"name": "", "count": 1}]
        prompt = shortcut_prompt_section()
        assert "【系统 / 巡检】" in prompt and "disk-usage" in prompt
        # 标题面向调度方：把 id 与参数交给快捷指令执行 agent
        assert "execute_shortcuts" in prompt

    def test_params_defaults_and_required(self, sc_dir):
        from my_jarvis.shortcuts import create_shortcut

        s = create_shortcut(
            _data(
                params={
            "path": {"type": "string", "default": "/tmp"},
                    "token": {"type": "string", "required": True},
                }
            )
        )
        assert s.missing_required({}) == ["token"]
        assert s.missing_required({"token": "x"}) == []
        assert s.fill_defaults({"token": "x"}) == {"path": "/tmp", "token": "x"}

    def test_manifest_file_cannot_escape_dir(self, sc_dir):
        """手工编辑的 manifest 不得用 ../ 把脚本路径指到目录外。"""
        import yaml

        from my_jarvis.shortcuts import create_shortcut, get_shortcut

        s = create_shortcut(_data())
        m = yaml.safe_load((s.root / "manifest.yaml").read_text())
        m["script"]["file"] = "../../../../etc/passwd"
        (s.root / "manifest.yaml").write_text(yaml.safe_dump(m, allow_unicode=True))
        s2 = get_shortcut("disk-usage")
        assert s2.script_path == s2.root / "script.sh"      # 回落到目录内的默认名


# ── 导出 / 导入 ──


class TestExportImport:
    def test_export_all_and_subset(self, sc_dir):
        from my_jarvis.shortcuts import create_shortcut, export_shortcuts

        create_shortcut(_data())
        create_shortcut(_data(id="disk-clean", name="清理", description="另一条"))
        full = export_shortcuts()
        assert full["format"] == "jarvis-shortcuts" and full["version"] == 1
        assert full["exported_at"]                      # ISO 时间戳
        assert {s["id"] for s in full["shortcuts"]} == {"disk-usage", "disk-clean"}
        one = next(s for s in full["shortcuts"] if s["id"] == "disk-usage")
        assert one["script_text"] == "echo {{params.path}}"
        assert one["name"] == "磁盘占用" and one["category"] == "系统"
        # 指定 id：子集 / 未命中为空
        sub = export_shortcuts(["disk-clean"])
        assert [s["id"] for s in sub["shortcuts"]] == ["disk-clean"]
        assert export_shortcuts(["missing-id"])["shortcuts"] == []

    def test_import_roundtrip_to_fresh_dir(self, sc_dir, tmp_path, monkeypatch):
        from my_jarvis.gateway import paths as paths_mod
        from my_jarvis.shortcuts import (
            create_shortcut,
            export_shortcuts,
            get_shortcut,
            import_shortcuts,
        )

        create_shortcut(_data())
        payload = export_shortcuts()
        monkeypatch.setattr(paths_mod, "SHORTCUTS_DIR", tmp_path / "fresh")
        r = import_shortcuts(payload["shortcuts"])
        assert r == {
            "created": ["disk-usage"],
            "updated": [],
            "skipped": [],
            "failed": [],
        }
        s = get_shortcut("disk-usage")
        assert s.script_text() == "echo {{params.path}}"
        assert s.name == "磁盘占用" and s.category == "系统" and s.subcategory == "巡检"
        assert s.params == {"path": {"type": "string", "default": "/tmp"}}
        assert s.risk == "readonly"

    def test_import_skip_and_overwrite(self, sc_dir):
        from my_jarvis.shortcuts import (
            create_shortcut,
            export_shortcuts,
            get_shortcut,
            import_shortcuts,
        )

        create_shortcut(_data())
        payload = export_shortcuts()["shortcuts"]
        payload[0]["name"] = "覆盖版"
        r = import_shortcuts(payload, mode="skip")
        assert (
            r["skipped"] == ["disk-usage"]
            and get_shortcut("disk-usage").name == "磁盘占用"
        )
        r = import_shortcuts(payload, mode="overwrite")
        assert r["updated"] == ["disk-usage"]
        assert get_shortcut("disk-usage").name == "覆盖版"

    def test_import_bad_mode_and_invalid_item(self, sc_dir):
        from my_jarvis.shortcuts import import_shortcuts

        with pytest.raises(ValueError):
            import_shortcuts([], mode="nope")
        # 非对象条目 + 校验不过的条目不阻断其余条目
        r = import_shortcuts(
            [
            "not-a-dict",
                {
                    "id": "no-text",
                    "name": "缺脚本正文",
                    "description": "x",
                    "script": {"kind": "shell"},
                },
                {
                    "id": "Bad_ID",
                    "name": "坏 id",
                    "description": "x",
                    "script_text": "echo 1",
                },
            _data(id="good-one", name="好的", description="导入我"),
            ]
        )
        assert r["created"] == ["good-one"]
        assert len(r["failed"]) == 3
        assert all(f["error"] for f in r["failed"])


# ── 执行（权限路径）──


class TestRunner:
    def test_readonly_runs_and_interpolates(self, sc_dir):
        from my_jarvis.shortcuts import create_shortcut, run_shortcut_def

        sc = create_shortcut(_data(script_text="echo hello-{{params.path}}"))
        with tool_ctx():
            res = asyncio.run(run_shortcut_def(sc, {"path": "world"}))
        assert res["ok"] and "hello-world" in res["output"]

    def test_python_file_kind_interpolates_params(self, sc_dir, tmp_path):
        """python 文件类脚本里的 {{params.x}} 占位符必须在执行前渲染
        （录制清洗产出的就是这种脚本——回归 login-ceb-system 参数未填入的 bug）。"""
        import glob as _glob
        import tempfile

        from my_jarvis.shortcuts import create_shortcut, run_shortcut_def

        before = set(_glob.glob(f"{tempfile.gettempdir()}/jarvis-run-*"))
        sc = create_shortcut(
            _data(
            script={"kind": "python", "risk": "readonly", "timeout": 30},
                script_text=(
                    "import json, os\n"
                         "print('interp-{{params.path}}')\n"
                    "print('env-' + json.loads(os.environ['JARVIS_PARAMS'])['path'])\n"
                ),
                params={"path": {"type": "string", "default": "dv"}},
            )
        )
        with tool_ctx():
            res = asyncio.run(run_shortcut_def(sc, {"path": "world"}))
        assert res["ok"], res["output"]
        assert "interp-world" in res["output"]   # 占位符被渲染
        assert "env-world" in res["output"]      # JARVIS_PARAMS 仍然注入
        assert "{{params" not in res["output"]   # 不再有字面占位符
        # 渲染临时文件已清理
        after = set(_glob.glob(f"{tempfile.gettempdir()}/jarvis-run-*"))
        assert after == before
        # 原脚本文件未被改写
        assert "{{params.path}}" in sc.script_text()

    def test_missing_required_blocks(self, sc_dir):
        from my_jarvis.shortcuts import create_shortcut, run_shortcut_def

        sc = create_shortcut(_data(params={"token": {"required": True}}))
        with tool_ctx():
            res = asyncio.run(run_shortcut_def(sc, {}))
        assert not res["ok"] and "缺少必填参数" in res["output"]

    def test_dry_skips_non_readonly(self, sc_dir):
        from my_jarvis.shortcuts import create_shortcut, run_shortcut_def

        sc = create_shortcut(
            _data(
                script={"kind": "shell", "risk": "write"},
                script_text="echo should-not-run",
            )
        )
        with tool_ctx():
            res = asyncio.run(run_shortcut_def(sc, {}, dry=True))
        assert res["ok"] and "演练跳过" in res["output"]
        assert "should-not-run" not in res["output"]

    def test_confirm_required_risk_is_denied_on_timeout(self, sc_dir, monkeypatch):
        """write 级默认 confirm；确认超时 → PermissionDenied（不执行）。"""
        import my_jarvis.tools.confirmbus as confirmbus
        from my_jarvis.shortcuts import create_shortcut, run_shortcut_def
        from my_jarvis.tools.context import PermissionDenied

        async def fake_wait(action_id, timeout_min):
            return False

        monkeypatch.setattr(confirmbus, "wait_approved", fake_wait)
        sc = create_shortcut(
            _data(script={"kind": "shell", "risk": "write"}, script_text="echo nope")
        )
        with tool_ctx():
            with pytest.raises(PermissionDenied):
                asyncio.run(run_shortcut_def(sc, {}))

    def test_rule_can_allow_by_shortcut_id(self, sc_dir, tmp_path):
        """permissions.yaml 的 type: shortcut 规则（含通配）可为单条指令放行。"""
        import yaml

        from my_jarvis.gateway.permission import PermissionEngine
        from my_jarvis.gateway.protocol import Entrance

        cfg = yaml.safe_load(PERM_YAML.read_text())
        cfg["rules"] = [
            {"match": {"type": "shortcut", "id": "disk-*"}, "policy": "allow"}
        ]
        # 本例测规则命中/未命中，剥掉入口信任避免 write 被 trust 降级干扰
        cfg.get("contexts", {}).pop("entrances", None)
        p = tmp_path / "perm.yaml"
        p.write_text(yaml.safe_dump(cfg, allow_unicode=True))
        engine = PermissionEngine(p)
        tc = {
            "tool": "run_shortcut",
            "kind": "shortcut",
            "shortcut_id": "disk-usage",
            "command": "run_shortcut disk-usage",
            "risk": "write",
        }
        v = engine.judge(tc, Entrance.web, now=_noon())
        assert v.decision.value == "allow" and "shortcut:disk-*" in v.matched_rule
        other = {**tc, "shortcut_id": "mail-send"}
        assert (
            engine.judge(other, Entrance.web, now=_noon()).decision.value == "confirm"
        )

    def test_audit_row_written(self, sc_dir):
        from my_jarvis.shortcuts import create_shortcut, run_shortcut_def

        sc = create_shortcut(_data(script_text="echo secret-in-script"))
        with tool_ctx() as store:
            asyncio.run(run_shortcut_def(sc, {}))
            rows = store.conn.execute(
                "SELECT * FROM audit_log WHERE tool_name='run_shortcut'"
            ).fetchall()
        assert len(rows) == 1 and rows[0]["decision"] == "allow"
        assert rows[0]["exit_code"] == 0
        # 脚本正文不进审计表（审计长期保留，脚本里可能有密钥）
        assert "secret-in-script" not in rows[0]["params_json"]
        assert "disk-usage" in rows[0]["params_json"]


def _noon():
    from datetime import datetime

    return datetime(2026, 1, 1, 12, 0, 0)        # 避开夜间 23:00-07:00 强制确认窗口


@contextmanager
def tool_ctx(perm: "Path | None" = None):
    """装一个真实 ToolContext（权限引擎 + 临时库），yield store 供断言。

    默认用无信任配置：模板里 web 的 trust:full 会把 write 降级放行，
    确认闸口的测试需要挂起语义。
    """
    import tempfile

    import permutil

    from my_jarvis.gateway.permission import PermissionEngine
    from my_jarvis.gateway.protocol import Entrance
    from my_jarvis.gateway.store import Store
    from my_jarvis.tools.context import CURRENT_CTX, ToolContext

    store = Store(Path(tempfile.mkdtemp()) / "t.db")
    engine = PermissionEngine(perm or permutil.no_trust(tempfile.mkdtemp()))

    async def send(_msg):
        return None

    ctx = ToolContext(
        entrance=Entrance.web,
        session_id="t",
        engine=engine,
        store=store,
        send=send,
        confirm_timeout_min=1,
    )
    token = CURRENT_CTX.set(ctx)
    try:
        yield store
    finally:
        CURRENT_CTX.reset(token)


# ── 录制：明文凭据清洗 ──


class TestRecordingScrub:
    def test_password_literals_replaced(self):
        from my_jarvis.shortcuts.secrets import scrub_script

        src = (
            'page.get_by_label("用户名").fill("tyr")\n'
               'page.get_by_label("密码").fill("hunter2")\n'
               'page.fill("input[name=password]", "p@ss")\n'
               'page.get_by_role("textbox", name="Password").fill("abc")\n'
            'page.fill("#keyword", "订单")\n'
        )
        res = scrub_script(src)
        assert "hunter2" not in res.text and "p@ss" not in res.text
        assert "abc" not in res.text
        assert '"tyr"' in res.text and '"订单"' in res.text   # 非敏感控件不动
        assert len(res.params) == 3 and len(res.replaced) == 3
        assert all(p["required"] for p in res.params.values())
        for name in res.params:
            assert "{{params." + name + "}}" in res.text

    def test_no_secrets_no_params(self):
        from my_jarvis.shortcuts.secrets import scrub_script, scrub_warning

        res = scrub_script('page.goto("https://x.com")\npage.fill("#q", "hi")\n')
        assert res.params == {} and scrub_warning(res) == ""

    def test_browser_collect_missing_file(self, tmp_path):
        from my_jarvis.shortcuts.record_browser import collect

        text, params, warns = collect(tmp_path / "nope.py")
        assert text == "" and warns

    def test_ui_events_to_jxa(self):
        from my_jarvis.shortcuts.record_ui import events_to_jxa

        events = [
            {"t": "start"},
            {"t": "activate", "app": "Safari"},
            {"t": "click", "role": "AXButton", "name": "登录", "x": 10, "y": 20},
            {"t": "type", "text": "hello"},
            {"t": "key", "key": "return"},
            {"t": "click", "x": 300, "y": 400, "fragile": True},
            {"t": "end"},
        ]
        script, warns = events_to_jxa(events)
        assert 'activate("Safari")' in script
        assert 'clickTarget("button:登录", 10, 20)' in script  # 录制坐标作兜底
        assert 'typeText("hello")' in script and 'pressKey("return")' in script
        assert "clickAt(300, 400)" in script
        assert any("坐标" in w for w in warns)        # 坐标步骤必须给出告警

    def test_ui_empty_events(self):
        from my_jarvis.shortcuts.record_ui import events_to_jxa

        script, warns = events_to_jxa([{"t": "start"}, {"t": "end"}])
        assert script == "" and warns

    def test_jxa_header_clickat_is_process_targeted(self):
        """坐标点击必须发给 process 对象：SE.click({at:...}) 会把 JS 对象当
        直接参数转 UI element，报 -1700 不能转换类型（用户实际撞上）。"""
        import os

        if sys.platform != "darwin" or os.environ.get("CI"):
            pytest.skip("需要本机 macOS GUI 会话（CI 无屏幕/权限）")
        import subprocess

        from my_jarvis.shortcuts.record_ui import events_to_jxa

        script, _warns = events_to_jxa([{"t": "click", "x": 99999, "y": 99999}])
        assert "proc().click({at:" in script and "SE.click({at:" not in script
        # 屏外坐标 = 无操作；能跑通即证明类型转换不再失败
        r = subprocess.run(
            ["osascript", "-l", "JavaScript", "-"],
            input=script,
            capture_output=True,
            text=True,
            timeout=30,
        )
        assert r.returncode == 0, r.stderr

    def test_jxa_header_searches_process_root_and_dock(self):
        """回放搜索范围必须覆盖前台进程根（窗口+菜单栏）与 Dock：
        只搜 proc().windows() 时 dockitem:xxx 永远找不到（用户实际撞上
        「未找到元素: dockitem:终端」——Dock 图标不在前台进程的窗口树里）。"""
        import os

        if sys.platform != "darwin" or os.environ.get("CI"):
            pytest.skip("需要本机 macOS GUI 会话（CI 无屏幕/权限）")
        import json as _json
        import subprocess

        from my_jarvis.shortcuts.record_ui import events_to_jxa

        script, _warns = events_to_jxa(
            [{"t": "click", "role": "AXDockItem", "name": "终端", "x": 1, "y": 1}]
        )
        # 静态：Dock 兜底、预算搜索、坐标兜底都在
        assert "findTimed(proc(), q, 0" in script and "byName('Dock')" in script
        assert "FIND_BUDGET_MS" in script and "DOCK_BUDGET_MS" in script
        assert "fx != null && fy != null" in script
        # 实测（只读，不点击）：用生成的 find/get 逻辑走 Dock 树，
        # dockitem 必须可达——与语言环境无关（任何机器的 Dock 都有图标）
        header = script[:script.index("// 步骤")]
        probe = header + """
let n = 0;
function walk(el, d) {
  if (d > 8) return;
  const r = (str(get(el, 'role')) || '').toLowerCase();
  if (r.indexOf('dockitem') >= 0) n++;
  let kids = []; try { kids = el.uiElements() || []; } catch (e) {}
  for (const k of kids) walk(k, d + 1);
}
walk(SE.processes.byName('Dock'), 0);
String(n);
"""
        r = subprocess.run(
            ["osascript", "-l", "JavaScript", "-"],
            input=probe,
            capture_output=True,
            text=True,
            timeout=60,
        )
        assert r.returncode == 0, r.stderr
        assert int(r.stdout.strip() or "0") > 0, "Dock 图标经 uiElements 递归不可达"

    @pytest.mark.skipif(
        sys.platform != "darwin" or importlib.util.find_spec("Quartz") is None,
        reason="桌面录制需要 macOS + pyobjc（record 可选依赖）",
    )
    def test_ui_recorder_flushes_on_sigterm(self, tmp_path):
        """「停止录制」发 SIGTERM：录制器必须干净退出并写出 end
        （CFRunLoopRun 期间 Python 信号处理器不执行，会丢掉未落盘的键入缓冲）。"""
        import subprocess
        import sys
        import time

        out = tmp_path / "events.jsonl"
        p = subprocess.Popen(
            [sys.executable, "-m", "my_jarvis.shortcuts.ui_recorder", str(out)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
        )
        for _ in range(60):            # 等 start 落盘（首次导入 pyobjc 偏慢）
            time.sleep(0.25)
            if out.exists() and out.read_text().strip():
                break
        p.terminate()
        _, err = p.communicate(timeout=15)
        lines = [l for l in out.read_text().splitlines() if l.strip()]
        assert p.returncode == 0, err
        assert any('"start"' in l for l in lines)
        assert any('"end"' in l for l in lines), "SIGTERM 后没写 end，缓冲会丢"


# ── WebUI 快捷指令搜索 ──


class TestWebUISearch:
    def test_match_behavior_in_real_javascript(self):
        """直接执行真实 JS：三个字段、中文、大小写、空查询及字面值语义。"""
        node = shutil.which("node")
        if node is None:
            pytest.skip("Node.js 不可用，跳过 WebUI JavaScript 行为测试")
        script = Path(__file__).parent.parent / "my_jarvis/webui/shortcuts.js"
        harness = r"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");
const context = {register: function () {}, t: function (s) { return s; }};
vm.createContext(context);
vm.runInContext(fs.readFileSync(process.argv[1], "utf8"), context);
function matches(item, query) {
  context.item = item;
  context.query = query;
  return vm.runInContext("shortcutMatches(item, query)", context);
}
const item = {
  id: "Power-Login",
  name: "登录平台",
  description: "第一行\n打开项目需求并登录",
  script_text: "not-searchable"
};
assert.strictEqual(matches(item, "登录"), true);
assert.strictEqual(matches(item, "power-login"), true);
assert.strictEqual(matches(item, "项目需求"), true);
assert.strictEqual(matches(item, "  登录  "), true);
assert.strictEqual(matches(item, ""), true);
assert.strictEqual(matches(item, "   "), true);
assert.strictEqual(matches(item, "不存在"), false);
assert.strictEqual(matches(item, "not-searchable"), false);
assert.strictEqual(matches({name: null, description: null}, "x"), false);
assert.strictEqual(matches({name: null, description: null}, ""), true);
assert.strictEqual(matches({id: "abc", name: "x", description: "y"}, "."), false);
assert.strictEqual(matches({id: "x", name: "生成[日报]", description: ""}, "[日报]"), true);
"""
        result = subprocess.run(
            [node, "-e", harness, str(script)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=10,
            check=False,
        )
        assert result.returncode == 0, result.stdout + result.stderr

    def test_search_is_wired_to_cached_list_and_translated(self):
        """搜索必须接入缓存渲染、IME 与双语文案，而非孤立的匹配函数。"""
        root = Path(__file__).parent.parent
        source = (root / "my_jarvis/webui/shortcuts.js").read_text(encoding="utf-8")
        for fragment in (
            'id="sc-search"',
            'id="sc-count"',
            "function shortcutMatches(",
            "function renderList()",
            "shortcutMatches(s, kw)",
            'addEventListener("compositionstart"',
            'addEventListener("compositionend"',
            "isComposing",
            'el.querySelector("#sc-search").oninput',
            't("(无匹配快捷指令——调整搜索或过滤条件)")',
        ):
            assert fragment in source
        catalog = (root / "my_jarvis/webui/i18n.js").read_text(encoding="utf-8")
        for key in ("搜索（名称/ID/描述）", "(无匹配快捷指令——调整搜索或过滤条件)"):
            assert catalog.count(json.dumps(key, ensure_ascii=False)) == 2


# ── API ──


class TestApi:
    def test_crud_and_run(self, client):
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        assert c.post("/api/shortcuts", headers=h, json=_data()).status_code == 200
        items = c.get("/api/shortcuts", headers=h).json()
        assert len(items) == 1 and items[0]["id"] == "disk-usage"
        # 分类过滤
        assert c.get("/api/shortcuts?category=系统", headers=h).json()
        assert c.get("/api/shortcuts?category=办公", headers=h).json() == []
        # 详情含脚本正文
        d = c.get("/api/shortcuts/disk-usage", headers=h).json()
        assert d["script_text"] == "echo {{params.path}}"
        # 分类元数据
        meta = c.get("/api/shortcut-categories", headers=h).json()
        assert "系统" in meta["categories"] and "shell" in meta["script_kinds"]
        # 试跑（readonly → allow）
        r = c.post(
            "/api/shortcuts/disk-usage/run", headers=h, json={"params": {"path": "ok"}}
        ).json()
        assert r["ok"] and "ok" in r["output"]
        # 启停 / 更新 / 删除
        assert (
            c.post(
                "/api/shortcuts/disk-usage/status",
                headers=h,
                json={"status": "disabled"},
            ).status_code
            == 200
        )
        assert c.put(
            "/api/shortcuts/disk-usage", headers=h, json=_data(name="改名")
        ).json()["ok"]
        assert c.get("/api/shortcuts/disk-usage", headers=h).json()["name"] == "改名"
        assert c.delete("/api/shortcuts/disk-usage", headers=h).status_code == 200
        assert c.get("/api/shortcuts/disk-usage", headers=h).status_code == 404

    def test_export_import_endpoints(self, client):
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        c.post("/api/shortcuts", headers=h, json=_data())
        # 全量导出（ids 缺省）与指定导出
        full = c.post("/api/shortcuts/export", headers=h, json={}).json()
        assert full["format"] == "jarvis-shortcuts"
        assert [s["id"] for s in full["shortcuts"]] == ["disk-usage"]
        assert full["shortcuts"][0]["script_text"] == "echo {{params.path}}"
        assert (
            c.post("/api/shortcuts/export", headers=h, json={"ids": ["nope"]}).json()[
                "shortcuts"
            ]
            == []
        )
        # 导入：skip 跳过已存在 → overwrite 覆盖；导入后成为用户目录副本
        r = c.post(
            "/api/shortcuts/import", headers=h, json={"shortcuts": full["shortcuts"]}
        ).json()
        assert r["skipped"] == ["disk-usage"] and not r["created"]
        full["shortcuts"][0]["name"] = "接口覆盖"
        r = c.post(
            "/api/shortcuts/import",
            headers=h,
            json={"shortcuts": full["shortcuts"], "mode": "overwrite"},
        ).json()
        assert r["updated"] == ["disk-usage"]
        d = c.get("/api/shortcuts/disk-usage", headers=h).json()
        assert d["name"] == "接口覆盖" and d["source"] == "user"
        # 非法 mode → 400；坏条目逐条报失败不阻断
        assert (
            c.post(
                "/api/shortcuts/import",
                headers=h,
                json={"shortcuts": [], "mode": "zzz"},
            ).status_code
            == 400
        )
        r = c.post(
            "/api/shortcuts/import",
            headers=h,
            json={
                "shortcuts": [
                    {
                        "id": "Bad!",
                        "name": "x",
                        "description": "x",
                        "script_text": "echo 1",
                    },
                    _data(id="ok-one", name="好的", description="ok"),
                ]
            },
        ).json()
        assert r["created"] == ["ok-one"] and len(r["failed"]) == 1

    def test_create_rejects_bad_payload(self, client):
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        r = c.post("/api/shortcuts", headers=h, json=_data(id="A", description=""))
        assert r.status_code == 400 and "id" in r.text

    def test_run_requires_confirm_for_write(self, client):
        """write 级经确认队列；测试里确认立即超时 → ok=False，且不执行脚本。"""
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        c.post(
            "/api/shortcuts",
            headers=h,
            json=_data(
                script={"kind": "shell", "risk": "write"}, script_text="echo nope"
            ),
        )
        r = c.post("/api/shortcuts/disk-usage/run", headers=h, json={}).json()
        assert not r["ok"] and "拒绝" in r["output"] and "nope" not in r["output"]

    def test_run_confirm_surfaces_in_queue_and_unblocks(self, client, monkeypatch):
        """试跑命中确认时的完整链路（运行抽屉的可见性契约）：
        挂起期间 GET /api/confirm 能看到该待确认项（session= shortcut-<id>，
        抽屉就靠这个就地渲染批准/拒绝）；POST /api/confirm 批准后运行放行。"""
        import httpx

        import my_jarvis.tools.confirmbus as confirmbus

        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}

        # fixture 把 wait_approved 换成了立即超时；这里还原成真语义
        # （同一事件注册表），否则运行不会真的挂起等批准
        async def waiting_wait(action_id, timeout_min):
            ev = confirmbus._get(action_id)
            try:
                await asyncio.wait_for(ev.wait(), timeout=timeout_min * 60)
                return confirmbus._RESULTS.pop(action_id, False)
            except asyncio.TimeoutError:
                return False

        monkeypatch.setattr(confirmbus, "wait_approved", waiting_wait)

        async def scenario():
            transport = httpx.ASGITransport(app=app_mod.app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://t"
            ) as ac:
                await ac.post(
                    "/api/shortcuts",
                    headers=h,
                    json=_data(
                    script={"kind": "shell", "risk": "write"},
                        script_text="echo after-approve",
                    ),
                )
                task = asyncio.ensure_future(
                    ac.post("/api/shortcuts/disk-usage/run", headers=h, json={})
                )
                mine = []
                for _ in range(200):          # 最多等 10s
                    await asyncio.sleep(0.05)
                    items = (await ac.get("/api/confirm", headers=h)).json()
                    mine = [
                        a for a in items if a["session_id"] == "shortcut-disk-usage"
                    ]
                    if mine:
                        break
                assert mine, "确认请求未出现在 /api/confirm 队列"
                a = mine[0]
                assert a["tool_name"] == "run_shortcut"
                assert "磁盘占用" in a["summary"]          # 摘要可读，供按钮旁展示
                r = await ac.post(
                    "/api/confirm",
                    headers=h,
                    json={"action_id": a["action_id"], "decision": "approve"},
                )
                assert r.json()["ok"]
                resp = await task
                return resp.json()

        data = asyncio.run(scenario())
        assert data["ok"] and "after-approve" in data["output"]
        # 收尾后队列清空
        assert not [
            a
            for a in c.get("/api/confirm", headers=h).json()
            if a["session_id"] == "shortcut-disk-usage"
        ]

    def test_status_counts_shortcuts(self, client):
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        c.post("/api/shortcuts", headers=h, json=_data())
        assert c.get("/api/status", headers=h).json()["shortcuts_active"] == 1

    def test_record_unknown_mode(self, client):
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        r = c.post("/api/shortcuts/record", headers=h, json={"mode": "telepathy"})
        assert r.status_code == 400
        assert c.get("/api/shortcuts/record/nope", headers=h).status_code == 404

    def test_agent_tool_reports_missing(self, client):
        from my_jarvis.tools.shortcuts import _run_shortcut_impl

        out = asyncio.run(_run_shortcut_impl("nope"))
        assert "不存在" in out

    def test_agent_tool_runs(self, client):
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        c.post("/api/shortcuts", headers=h, json=_data())
        import my_jarvis.gateway.app as app_live
        from my_jarvis.gateway.protocol import Entrance
        from my_jarvis.tools.context import CURRENT_CTX, ToolContext
        from my_jarvis.tools.shortcuts import _run_shortcut_impl

        async def send(_m):
            return None

        ctx = ToolContext(
            entrance=Entrance.web,
            session_id="t",
            engine=app_live.engine,
            store=app_live.store,
            send=send,
            confirm_timeout_min=1,
        )
        token = CURRENT_CTX.set(ctx)
        try:
            out = asyncio.run(_run_shortcut_impl("disk-usage", '{"path": "zz"}'))
        finally:
            CURRENT_CTX.reset(token)
        assert "zz" in out and "✔" in out

    def test_agent_tool_rejects_bad_json(self, client):
        from my_jarvis.tools.shortcuts import _run_shortcut_impl

        out = asyncio.run(_run_shortcut_impl("whatever", "{not json"))
        assert "不存在" in out or "解析失败" in out


# ── 定时任务 ──


class TestSchedule:
    def test_add_shortcut_schedule(self, client):
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        c.post("/api/shortcuts", headers=h, json=_data())
        r = c.post(
            "/api/schedules",
            headers=h,
            json={
                "cron": "0 8 * * *",
                "kind": "shortcut",
                "payload": {"shortcut": "disk-usage"},
                "name": "每日巡检",
            },
        )
        assert r.status_code == 200, r.text
        item = [
            s
            for s in c.get("/api/schedules", headers=h).json()["items"]
            if s["id"] == r.json()["id"]
        ][0]
        assert (
            item["kind"] == "shortcut" and item["payload"]["shortcut"] == "disk-usage"
        )

    def test_add_rejects_unknown_shortcut(self, client):
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        r = c.post(
            "/api/schedules",
            headers=h,
            json={
                "cron": "0 8 * * *",
                "kind": "shortcut",
                "payload": {"shortcut": "nope"},
            },
        )
        assert r.status_code == 400 and "快捷指令不存在" in r.text

    def test_fire_executes_shortcut(self, client):
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        c.post("/api/shortcuts", headers=h, json=_data(script_text="echo from-cron"))
        sid = c.post(
            "/api/schedules",
            headers=h,
            json={
                "cron": "0 8 * * *",
                "kind": "shortcut",
                "payload": {"shortcut": "disk-usage"},
            },
        ).json()["id"]
        status, summary = asyncio.run(
            app_mod.scheduler._execute(
                "shortcut", {"shortcut": "disk-usage"}, "web", sid
            )
        )
        assert status == "ok" and "from-cron" in summary

    def test_fire_missing_shortcut(self, client):
        c, app_mod = client
        status, summary = asyncio.run(
            app_mod.scheduler._execute("shortcut", {"shortcut": "gone"}, "web", "x")
        )
        assert status == "failed" and "不存在" in summary


# ── 工作流 shortcut 节点 ──


class TestWorkflowNode:
    def _nodes(self, risk="readonly"):
        return [
            {"id": "start", "type": "start", "next": "s1"},
            {
                "id": "s1",
                "type": "shortcut",
                "shortcut": "disk-usage",
                "params": {"path": "node-arg"},
                "output": "res",
                "next": "end",
            },
            {"id": "end", "type": "end"},
        ]

    def test_validation(self):
        from my_jarvis.workflow.graph import validate_process

        errs = validate_process(
            {
                "description": "t",
                "nodes": [
            {"id": "start", "type": "start", "next": "s1"},
            {"id": "s1", "type": "shortcut", "next": "end"},
                    {"id": "end", "type": "end"},
                ],
            }
        )
        assert any("shortcut 必填" in e for e in errs)
        assert not validate_process({"description": "t", "nodes": self._nodes()})

    def test_dry_run_skips_write(self, client, tmp_path, monkeypatch):
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        c.post(
            "/api/shortcuts",
            headers=h,
            json=_data(script={"kind": "shell", "risk": "write"}),
        )
        c.post(
            "/api/workflows",
            headers=h,
            json={
                "id": "wf-sc",
                "description": "带快捷指令的流程",
                "nodes": self._nodes(),
            },
        )
        rec = c.post(
            "/api/workflows/wf-sc/run", headers=h, json={"mode": "dry", "params": {}}
        ).json()
        step = rec["steps"][0]
        assert step["status"] == "skipped" and "演练跳过" in step["output"]

    def test_full_run_executes_and_exports_output(self, client):
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        c.post(
            "/api/shortcuts",
            headers=h,
            json=_data(script_text="echo got-{{params.path}}"),
        )
        c.post(
            "/api/workflows",
            headers=h,
            json={
                "id": "wf-sc",
                "description": "带快捷指令的流程",
                "risk": "readonly",
                "nodes": self._nodes(),
            },
        )
        # 新建的工作流是 candidate，full 运行前需转正
        c.post("/api/scripts/wf-sc/status", headers=h, json={"status": "active"})
        rec = c.post(
            "/api/workflows/wf-sc/run", headers=h, json={"mode": "full", "params": {}}
        ).json()
        assert rec["status"] == "succeeded", rec
        assert "got-node-arg" in rec["steps"][0]["output"]
        # 节点输出进变量域，供后续节点引用
        assert rec["steps"][0]["id"] == "s1"

    def test_missing_shortcut_fails_node(self, client):
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        c.post(
            "/api/workflows",
            headers=h,
            json={
                "id": "wf-sc",
                "description": "引用不存在的快捷指令",
                "risk": "readonly",
                "nodes": self._nodes(),
            },
        )
        c.post("/api/scripts/wf-sc/status", headers=h, json={"status": "active"})
        rec = c.post(
            "/api/workflows/wf-sc/run", headers=h, json={"mode": "full", "params": {}}
        ).json()
        assert rec["status"] == "failed", rec
        assert "不存在或已禁用" in rec["steps"][0]["output"]


# ── 录制会话的崩溃恢复（网关重启不丢录制）──


def _sleeper(dir_arg: Path):
    """伪录制进程：命令行含会话目录（_alive 的命令行校验就认这个）。"""
    return subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(120)", str(dir_arg)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


class TestRecordingRecover:
    def _setup(self, tmp_path, monkeypatch):
        import my_jarvis.gateway.paths as paths
        from my_jarvis.shortcuts import recording

        monkeypatch.setattr(paths, "RECORDINGS_DIR", tmp_path)
        recording._SESSIONS.clear()
        return recording

    def test_recover_reattaches_live_session(self, tmp_path, monkeypatch):
        recording = self._setup(tmp_path, monkeypatch)
        d = tmp_path / "aaaaaaaaaaaa"
        d.mkdir()
        (d / "recorded.py").write_text("page.goto('https://x')\n")
        p = _sleeper(d)
        (d / "session.json").write_text(
            json.dumps(
                {
                    "rid": "aaaaaaaaaaaa",
                    "mode": "browser",
                    "url": "https://x",
                    "started_at": time.time(),
                    "pid": p.pid,
                    "grouped": False,
                }
            )
        )
        try:
            out = asyncio.run(recording.recover())
            assert len(out) == 1
            assert out[0].state == "running" and out[0].pid == p.pid
            # 列表轻量形态：不带脚本草稿正文
            brief = recording.list_sessions()[0].brief(include_text=False)
            assert brief["state"] == "running" and "script_text" not in brief
        finally:
            assert recording.discard("aaaaaaaaaaaa") is True
            p.wait(timeout=10)
            assert not d.exists()

    def test_recover_collects_dead_session_and_scrubs(self, tmp_path, monkeypatch):
        recording = self._setup(tmp_path, monkeypatch)
        d = tmp_path / "bbbbbbbbbbbb"
        d.mkdir()
        (d / "recorded.py").write_text(
            'page.get_by_label("密码").fill("hunter2")\npage.fill("#q", "hi")\n'
        )
        (d / "session.json").write_text(
            json.dumps(
                {
                    "rid": "bbbbbbbbbbbb",
                    "mode": "browser",
                    "url": "",
                    "started_at": time.time(),
                    "pid": 4194304,
                    "grouped": False,
                }
            )
        )
        try:
            out = asyncio.run(recording.recover())
            assert len(out) == 1
            assert out[0].state == "finished"
            # 草稿照常过凭据清洗——重启路径不能绕开它
            assert "hunter2" not in out[0].script_text
            # v2.2 起密钥参数 agent-pwd 化：占位符替换为 vault env 读取
            assert "_vault_secret(" in out[0].script_text
            assert "AGENT_PWD_FILL_" in out[0].script_text
            assert "recording not found" not in json.dumps(out[0].brief())
        finally:
            recording._SESSIONS.clear()

    def test_recover_legacy_orphan_and_stop(self, tmp_path, monkeypatch):
        """用户撞上的场景：无 session.json 的旧录制，靠 ps 扫描重挂并停止。"""
        recording = self._setup(tmp_path, monkeypatch)
        d = tmp_path / "cccccccccccc"
        d.mkdir()
        (d / "recorded.py").write_text(
            "page.goto('https://example.com')\npage.get_by_label('密码').fill('pw123')\n"
        )
        p = _sleeper(d)
        try:
            out = asyncio.run(recording.recover())
            assert len(out) == 1 and out[0].state == "running"
            assert out[0].pid == p.pid           # 扫到的是顶层包装进程
            rec = asyncio.run(recording.stop(out[0].rid))
            assert rec.state == "finished"
            assert p.poll() is not None          # 录制进程被终止
            assert "https://example.com" in rec.script_text
            assert "pw123" not in rec.script_text
        finally:
            recording._SESSIONS.clear()
            if p.poll() is None:
                p.kill()

    def test_recover_removes_stale_empty_dir(self, tmp_path, monkeypatch):
        recording = self._setup(tmp_path, monkeypatch)
        d = tmp_path / "dddddddddddd"
        d.mkdir()
        try:
            assert asyncio.run(recording.recover()) == []
            assert not d.exists()                # 无产物无进程 → 清掉
        finally:
            recording._SESSIONS.clear()

    def test_list_endpoint_hits_list_route_not_detail(self, client, monkeypatch):
        """GET /api/shortcuts/record 必须命中列表路由；否则会被
        /api/shortcuts/{sc_id} 抢先匹配成 404。"""
        from my_jarvis.shortcuts import recording

        rec = recording.Recording(
            rid="probe-rid",
            mode="browser",
                                  root=Path("/nonexistent-probe"),
            state="finished",
            script_text="x",
        )
        recording._SESSIONS["probe-rid"] = rec
        try:
            c, app_mod = client
            r = c.get(
                "/api/shortcuts/record", headers={"X-Jarvis-Token": app_mod.TOKEN}
            )
            assert r.status_code == 200, r.text
            assert any(i["rid"] == "probe-rid" for i in r.json())
        finally:
            recording._SESSIONS.pop("probe-rid", None)

    def test_strip_stop_click_from_recording(self):
        """从网页端停止的录制，末尾必然带上点「停止录制」的那步——回放时
        按钮不存在，脚本必然失败；生成器要剥掉收尾（含没点中的坐标重试）。"""
        from my_jarvis.shortcuts.record_ui import events_to_jxa

        base = [
            {"t": "start"},
            {"t": "activate", "app": "Safari"},
            {"t": "click", "role": "AXButton", "name": "登录", "x": 10, "y": 20},
            {"t": "end"},
        ]
        # 无收尾点击：原样保留
        script, _ = events_to_jxa(list(base))
        assert 'clickTarget("button:登录", 10, 20)' in script
        # 尾部是停止按钮（可能连点两次）→ 剥
        tailed = list(base[:-1]) + [
            {"t": "click", "x": 30, "y": 40},                       # 没点中的第一下
            {"t": "click", "role": "AXButton", "name": "停止录制", "x": 30, "y": 40},
            {"t": "click", "role": "AXButton", "name": "停止录制", "x": 30, "y": 40},
            {"t": "end"},
        ]
        script, _ = events_to_jxa(tailed)
        assert "停止录制" not in script
        assert "clickAt(30, 40)" not in script       # 坐标重试一并剥掉
        assert 'clickTarget("button:登录", 10, 20)' in script  # 正常步骤保留
        # 尾部坐标点击但前面不是停止按钮 → 不剥（宁少勿多）
        no_stop = list(base[:-1]) + [
            {"t": "click", "role": "AXButton", "name": "提交", "x": 9, "y": 9},
            {"t": "click", "x": 50, "y": 60},
            {"t": "end"},
        ]
        script, _ = events_to_jxa(no_stop)
        assert "clickAt(50, 60)" in script

    def test_special_keys_are_key_events_not_control_chars(self):
        """退格/方向键等不得混进文本缓冲：macOS 把它们表示成控制字符/私用区
        码，keystroke 收到会出错（用户录出过 typeText("\b\bhi ")）。"""
        from my_jarvis.shortcuts.ui_recorder import _printable

        assert _printable("\b\bhi ") == "hi "
        assert _printable("a\uf700\uf701b") == "ab"     # 方向键（私用区）
        assert _printable("你好\x7f") == "你好"            # DEL
        # 生成侧：特殊键落成 pressKey，且映射表覆盖
        from my_jarvis.shortcuts.record_ui import events_to_jxa

        script, _ = events_to_jxa(
            [
            {"t": "start"},
            {"t": "key", "key": "delete"},
            {"t": "key", "key": "escape"},
            {"t": "key", "key": "left"},
            {"t": "end"},
            ]
        )
        assert 'pressKey("delete")' in script and 'pressKey("escape")' in script
        assert 'pressKey("left")' in script
        assert "delete: 51" in script and "escape: 53" in script
        assert "left: 123" in script


# ── prompt 类型快捷指令 ──


def _prompt_shortcut(
    tmp_path, monkeypatch, body="清理 {{params.env}} 的参数缓存 {{params.key}}"
):
    """隔离的 prompt 快捷指令环境，返回 (goals 式 registry 模块, sc, run 记录)。"""
    import my_jarvis.gateway.paths as paths

    monkeypatch.setattr(paths, "SHORTCUTS_DIR", tmp_path / "shortcuts")
    import my_jarvis.shortcuts.registry as reg

    importlib.reload(reg)
    data = {
        "id": "clear-cache",
        "name": "清理参数缓存",
        "category": "办公",
        "description": "清理 Redis 参数缓存",
        "params": {
            "env": {"type": "string", "required": True},
            "key": {"type": "string", "required": False},
        },
        "script": {"kind": "prompt", "risk": "readonly", "timeout": 120},
        "script_text": body,
    }
    errs = reg.validate_shortcut(data)
    assert errs == [], errs
    reg.create_shortcut(data)
    return reg, reg.get_shortcut("clear-cache")


class TestPromptShortcut:
    def test_registry_prompt_kind(self, tmp_path, monkeypatch):
        import my_jarvis.shortcuts.registry as reg

        assert "prompt" in reg.SCRIPT_KINDS
        reg, sc = _prompt_shortcut(tmp_path, monkeypatch)
        assert sc.script_kind == "prompt"
        assert sc.risk == "readonly"          # 缺省 readonly
        assert sc.script_path.suffix == ".md"
        assert sc.script_text().startswith("清理")

    def test_prompt_run_dispatches_agent_with_interpolation(
        self, tmp_path, monkeypatch
    ):
        import asyncio
        import yaml
        import my_jarvis.devzones  # noqa: F401

        reg, sc = _prompt_shortcut(tmp_path, monkeypatch)
        captured = {}

        async def fake_run_agent(text, script_tools=None, session=None, workspace=None):
            captured["prompt"] = text
            return "已清理 1 个键"

        from my_jarvis.agent import core as core_mod

        monkeypatch.setattr(core_mod, "run_agent", fake_run_agent)
        # 挂 allow 规则的 ctx：guard 需要权限上下文
        from my_jarvis.gateway.permission import PermissionEngine
        from my_jarvis.gateway.protocol import Entrance
        from my_jarvis.tools.context import CURRENT_CTX, ToolContext
        from tests.test_devzones import PERM_YAML

        cfg = yaml.safe_load(PERM_YAML.read_text(encoding="utf-8"))
        cfg["rules"] = [
            {"match": {"type": "shortcut", "id": "clear-cache"}, "policy": "allow"}
        ]
        cfg["contexts"] = {}
        perm_file = tmp_path / "perm.yaml"
        perm_file.write_text(yaml.safe_dump(cfg, allow_unicode=True), encoding="utf-8")
        from my_jarvis.gateway.store import Store

        ctx = ToolContext(
            entrance=Entrance.web,
            session_id="t",
                          engine=PermissionEngine(str(perm_file), cfg),
            store=Store(tmp_path / "t.db"),
            send=None,
            confirm_timeout_min=1,
            workspace_id="",
        )
        token = CURRENT_CTX.set(ctx)
        from my_jarvis.shortcuts.runner import run_shortcut_def

        try:
            res = asyncio.run(run_shortcut_def(sc, {"env": "sit1", "key": "bp01"}))
        finally:
            CURRENT_CTX.reset(token)
        assert res["ok"] is True and "已清理 1 个键" in res["output"]
        assert captured["prompt"] == "清理 sit1 的参数缓存 bp01"

    def test_prompt_dry_returns_preview(self, tmp_path, monkeypatch):
        import asyncio

        reg, sc = _prompt_shortcut(tmp_path, monkeypatch)
        called = {}

        async def fake_run_agent(text, **k):
            called["ran"] = True
            return "不应执行"

        from my_jarvis.agent import core as core_mod

        monkeypatch.setattr(core_mod, "run_agent", fake_run_agent)
        from my_jarvis.shortcuts.runner import run_shortcut_def

        res = asyncio.run(run_shortcut_def(sc, {"env": "dev", "key": "k1"}, dry=True))
        assert res["ok"] is True and "演练预览提示词" in res["output"]
        assert "dev" in res["output"] and "k1" in res["output"]
        assert "ran" not in called  # 演练不派发

    def test_prompt_guard_blocks_on_deny(self, tmp_path, monkeypatch):
        import asyncio

        reg, sc = _prompt_shortcut(tmp_path, monkeypatch)
        # 挂 ctx：deny 规则命中 → guard 拒绝 → 不派发
        from my_jarvis.gateway.permission import PermissionEngine
        from my_jarvis.gateway.protocol import Entrance
        from my_jarvis.tools.context import CURRENT_CTX, ToolContext
        import yaml
        from tests.test_devzones import PERM_YAML

        cfg = yaml.safe_load(PERM_YAML.read_text(encoding="utf-8"))
        cfg["rules"] = [
            {"match": {"type": "shortcut", "id": "clear-cache"}, "policy": "deny"}
        ]
        cfg["contexts"] = {}
        perm_file = tmp_path / "perm.yaml"
        perm_file.write_text(yaml.safe_dump(cfg, allow_unicode=True), encoding="utf-8")
        engine = PermissionEngine(str(perm_file), cfg)
        from my_jarvis.gateway.store import Store

        ctx = ToolContext(
            entrance=Entrance.web,
            session_id="t",
            engine=engine,
            store=Store(tmp_path / "t.db"),
            send=None,
            confirm_timeout_min=1,
            workspace_id="",
        )
        token = CURRENT_CTX.set(ctx)
        ran = {}

        async def fake_run_agent(text, **k):
            ran["yes"] = True
            return "x"

        from my_jarvis.agent import core as core_mod

        monkeypatch.setattr(core_mod, "run_agent", fake_run_agent)
        from my_jarvis.shortcuts.runner import run_shortcut_def
        from my_jarvis.tools.context import PermissionDenied as _PD

        with pytest.raises(_PD, match="denied"):
            asyncio.run(run_shortcut_def(sc, {"env": "dev", "key": "k1"}))
        CURRENT_CTX.reset(token)
        assert "yes" not in ran  # 被拒绝：不派发


# ── 一键修复（fix apply）──


def test_fix_endpoint_applies_fixed_script(client, monkeypatch):
    """POST /fix?apply=true：修复建议直接写回快捷指令（脚本内容更新）。"""
    c, app_mod = client
    h = {"X-Jarvis-Token": app_mod.TOKEN}
    # 建一条会失败的 shell 快捷指令
    r = c.post(
        "/api/shortcuts",
        headers=h,
        json={
            "id": "fixme",
            "name": "会失败的指令",
            "description": "d",
            "category": "开发",
            "subcategory": "",
        "script": {"kind": "shell", "risk": "write", "timeout": 10},
        "script_text": "echo old-version\nexit 1",
            "params": {},
        },
    )
    assert r.status_code == 200, r.text

    import my_jarvis.shortcuts.refine as refine_mod

    # 放行所有命令：让端点的自动试跑通过（否则 write 级确认超时即拒绝）
    app_mod.engine.rules.insert(
        0, {"match": {"type": "command", "pattern": ".*"}, "policy": "allow"}
    )

    async def fake_fix(script_text, failing, error, kind):
        assert "old-version" in script_text
        return {"fixed_script": "echo fixed-version", "explanation": "改为 fixed"}

    monkeypatch.setattr(refine_mod, "fix_script", fake_fix)
    r = c.post("/api/shortcuts/fixme/fix", headers=h, json={"apply": True}).json()
    assert r["ok"] is True and r["applied"] is True and "fixed-version" in r["fixed"], r
    # 脚本内容已更新
    doc = c.get("/api/shortcuts/fixme", headers=h).json()
    assert doc["script_text"] == "echo fixed-version"
    assert doc["script_kind"] == "shell"  # 其余字段不变

    # 不带 apply：只给建议，不写回——但修复后脚本已正常，自动试跑不再失败
    r2 = c.post("/api/shortcuts/fixme/fix", headers=h, json={"apply": False}).json()
    assert r2["ok"] is True and "无需修复" in r2.get("message", "")
    doc2 = c.get("/api/shortcuts/fixme", headers=h).json()
    assert doc2["script_text"] == "echo fixed-version"


# ── AI 修复：失败现场捕获保持 + 自动验证循环 ──

_PLAYWRIGHT_BODY = (
    "from playwright.sync_api import Playwright, sync_playwright\n"
    "\n"
    "\n"
    "def run(playwright: Playwright) -> None:\n"
    "    page = playwright.chromium.launch().new_page()\n"
    "    page.goto('https://example.com')\n"
    "\n"
    "\n"
    "with sync_playwright() as playwright:\n"
    "    run(playwright)\n"
)


class TestFailureCapture:
    def test_upgrade_legacy_broken_capture(self):
        """旧版捕获辅助（playwright.contexts 不存在，page 永远取不到）原地升级。"""
        from my_jarvis.shortcuts.record_browser import ensure_failure_capture

        old_helper = '''def _jarvis_dump_failure(playwright, exc):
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
        legacy = old_helper + _PLAYWRIGHT_BODY.replace(
            "with sync_playwright() as playwright:\n    run(playwright)",
            "with sync_playwright() as playwright:\n"
            "    try:\n"
            "        run(playwright)\n"
            "    except Exception as _exc:\n"
            "        _jarvis_dump_failure(playwright, _exc)\n"
            "        raise",
            1,
        )
        out = ensure_failure_capture(legacy)
        assert "_jarvis_find_page" in out
        assert "_jarvis_dump_failure(_exc)" in out
        assert "playwright, exc" not in out
        assert 'getattr(playwright, "contexts"' not in out
        assert out.count("def _jarvis_dump_failure") == 1
        compile(out, "legacy", "exec")   # 语法有效
        assert ensure_failure_capture(out) == out   # 幂等

    def test_ensure_failure_capture_injects_and_idempotent(self):
        from my_jarvis.shortcuts.record_browser import ensure_failure_capture

        out = ensure_failure_capture(_PLAYWRIGHT_BODY)
        assert "_jarvis_dump_failure" in out
        assert "except Exception as _exc" in out
        # 幂等：再注入不叠加（模板只出现一次）
        assert ensure_failure_capture(out) == out
        assert out.count("def _jarvis_dump_failure") == 1
        # 非 playwright 脚本原样返回
        assert ensure_failure_capture("print('hi')") == "print('hi')"

    def test_run_recovers_capture_for_existing_script(self, sc_dir):
        """存量脚本（AI 修复写回丢了捕获辅助）构造执行 spec 时自动恢复。"""
        from my_jarvis.shortcuts import create_shortcut, get_shortcut
        from my_jarvis.shortcuts.runner import (
            cleanup_prepared,
            prepared_spec,
            prepared_spec_from_text,
        )

        create_shortcut(
            {
                "id": "pw-legacy",
                "name": "遗留 playwright",
                "description": "d",
                "category": "网页",
                "subcategory": "",
            "script": {"kind": "python", "risk": "readonly", "timeout": 60},
                "script_text": _PLAYWRIGHT_BODY,
                "params": {},
            }
        )
        s = get_shortcut("pw-legacy")
        assert "_jarvis_dump_failure" not in s.script_text()
        _spec, tmp, _ = prepared_spec(s, {})
        s2text = ""
        try:
            assert tmp is not None
            s2text = Path(tmp).read_text(encoding="utf-8")
            assert "_jarvis_dump_failure" in s2text
        finally:
            cleanup_prepared(tmp)
        # 已带捕获辅助的脚本 → 幂等，不重复注入
        _spec2, tmp2, _ = prepared_spec_from_text(s, s2text, {})
        try:
            assert tmp2 is not None
            body = Path(tmp2).read_text(encoding="utf-8")
            assert body.count("def _jarvis_dump_failure") == 1
        finally:
            cleanup_prepared(tmp2)

    def test_prepared_spec_from_text_writes_tempfile(self, sc_dir):
        """验证执行：文件类正文一律写临时文件（提案脚本未落盘）。"""
        from my_jarvis.shortcuts import create_shortcut, get_shortcut
        from my_jarvis.shortcuts.runner import (
            cleanup_prepared,
            prepared_spec_from_text,
        )

        create_shortcut(
            {
                "id": "pw-tmp",
                "name": "t",
                "description": "d",
                "category": "网页",
                "subcategory": "",
            "script": {"kind": "python", "risk": "readonly", "timeout": 60},
                "script_text": "print('stored')\n",
                "params": {},
            }
        )
        s = get_shortcut("pw-tmp")
        spec, tmp, _ = prepared_spec_from_text(s, "print('proposal')", {})
        try:
            assert tmp is not None
            assert "proposal" in Path(tmp).read_text(encoding="utf-8")
            assert "JARVIS_PARAMS" in spec.script_text
        finally:
            cleanup_prepared(tmp)


class TestFixChatAutoValidate:
    def _make_llm(self, monkeypatch, scripts):
        """按序返回修复提案的假 LLM（_fix_llm_call）。"""
        import my_jarvis.shortcuts.refine as refine_mod

        calls = []

        async def fake_llm(messages):
            calls.append(messages)
            script = scripts[min(len(calls) - 1, len(scripts) - 1)]
            return json.dumps(
                {"explanation": f"思路{len(calls)}", "fixed_script": script}
            )

        monkeypatch.setattr(refine_mod, "_fix_llm_call", fake_llm)
        return calls

    def _make_runner(self, monkeypatch, exits):
        """按序返回退出码的假执行器（exec_guarded 最底层的 run_spec）。"""
        import my_jarvis.tools.base as base_mod
        from my_jarvis.tools.base import ExecResult

        seen = []

        async def fake_run_spec(spec):
            seen.append(spec)
            code = exits[min(len(seen) - 1, len(exits) - 1)]
            return ExecResult(
                ok=code == 0, stdout="out", stderr="", exit_code=code, duration_ms=7
            )

        monkeypatch.setattr(base_mod, "run_spec", fake_run_spec)
        return seen

    def test_auto_validate_two_rounds_then_verified(self, client, monkeypatch):
        """第 1 轮失败 → 现场回灌会话 → LLM 再提案 → 第 2 轮通过。"""
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        assert (
            c.post(
                "/api/shortcuts",
                headers=h,
                json=_data(id="fixme", script_text="echo original"),
            ).status_code
            == 200
        )

        self._make_llm(monkeypatch, ["echo bad-fix", "echo good-fix"])
        self._make_runner(monkeypatch, [1, 0])

        run_id = "deadbeef01"
        r = c.post(f"/api/shortcuts/fixme/fix-chat/{run_id}", headers=h, json={}).json()
        assert r["ok"] is True, r
        v = r["validation"]
        assert v["verified"] is True and len(v["rounds"]) == 2, v
        assert [x["ok"] for x in v["rounds"]] == [False, True]
        assert v["rounds"][0]["exit_code"] == 1
        assert "good-fix" in r["proposal"]["fixed_script"]

        # 会话文档：验证轮次反馈进对话 + 汇总落盘
        doc = c.get(f"/api/shortcuts/fixme/fix-chat/{run_id}", headers=h).json()
        assert doc["validation"]["verified"] is True
        texts = [m["text"] for m in doc["messages"] if m["role"] == "user"]
        assert any("第 1 轮自动验证失败" in x for x in texts)

        # 每轮验证都是一条执行记录（执行记录抽屉可见、可单独再修）
        v1 = app_mod.store.get_shortcut_run(f"{run_id}-v1")
        v2 = app_mod.store.get_shortcut_run(f"{run_id}-v2")
        assert v1 and v1["status"] == "failed" and v1["kind"] == "shell"
        assert v2 and v2["status"] == "ok"

    def test_manual_hint_feeds_back_and_revalidates(self, client, monkeypatch):
        """人工提示走同一条会话历史：提示 → 再提案 → 再验证（轮次续编号）。"""
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        assert (
            c.post(
                "/api/shortcuts",
                headers=h,
                json=_data(id="fixme2", script_text="echo original"),
            ).status_code
            == 200
        )

        self._make_llm(monkeypatch, ["echo bad-1", "echo bad-2", "echo better-fix"])
        self._make_runner(monkeypatch, [1, 1, 0])

        run_id = "deadbeef02"
        r = c.post(
            f"/api/shortcuts/fixme2/fix-chat/{run_id}", headers=h, json={}
        ).json()
        assert r["ok"] is True
        # 两轮都失败 → 未通过，等人工提示
        assert r["validation"]["verified"] is False
        assert [x["round"] for x in r["validation"]["rounds"]] == [1, 2]
        # 人工提示：再提案 → 新一轮验证（第 3 轮，run_id 续编号不冲突）
        r2 = c.post(
            f"/api/shortcuts/fixme2/fix-chat/{run_id}",
            headers=h,
            json={"message": "下拉框要先点开再选"},
        ).json()
        assert r2["ok"] is True and r2["validation"]["verified"] is True, r2
        assert r2["validation"]["rounds"][0]["round"] == 3
        assert "better-fix" in r2["proposal"]["fixed_script"]
        doc = c.get(f"/api/shortcuts/fixme2/fix-chat/{run_id}", headers=h).json()
        assert any(
            "下拉框要先点开再选" in m["text"]
            for m in doc["messages"]
            if m["role"] == "user"
        )
        # 三条验证记录各自独立
        assert app_mod.store.get_shortcut_run(f"{run_id}-v3")["status"] == "ok"
        assert app_mod.store.get_shortcut_run(f"{run_id}-v1")["status"] == "failed"

    def test_apply_reinjects_failure_capture(self, client):
        """应用修复写回：playwright 脚本恢复失败捕获辅助（否则下次失败无现场）。"""
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        assert (
            c.post(
                "/api/shortcuts",
                headers=h,
                json=_data(
                    id="pwfix",
                    script_kind="python",
                    script_text=_PLAYWRIGHT_BODY,
            script={"kind": "python", "risk": "write", "timeout": 300},
                ),
            ).status_code
            == 200
        )
        run_id = "deadbeef03"
        r = c.post(
            f"/api/shortcuts/pwfix/fix-chat/{run_id}/apply",
            headers=h,
            json={"script": _PLAYWRIGHT_BODY},
        ).json()
        assert r["ok"] is True, r.text
        doc = c.get("/api/shortcuts/pwfix", headers=h).json()
        assert "_jarvis_dump_failure" in doc["script_text"]
        assert "except Exception as _exc" in doc["script_text"]

    def test_quick_fix_apply_reinjects_failure_capture(self, client, monkeypatch):
        """一键修复（/fix?apply=true）写回同样恢复捕获辅助。"""
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        assert (
            c.post(
                "/api/shortcuts",
                headers=h,
                json=_data(
                    id="pwquick",
                    script_kind="python",
            script_text=_PLAYWRIGHT_BODY,
            script={"kind": "python", "risk": "write", "timeout": 300},
                ),
            ).status_code
            == 200
        )

        import my_jarvis.shortcuts.refine as refine_mod

        async def fake_fix(script_text, failing, error, kind):
            return {"fixed_script": _PLAYWRIGHT_BODY, "explanation": "重写"}

        monkeypatch.setattr(refine_mod, "fix_script", fake_fix)
        r = c.post(
            "/api/shortcuts/pwquick/fix",
            headers=h,
            json={"apply": True, "failing": "line", "error": "boom"},
        ).json()
        assert r["ok"] is True and r["applied"] is True, r
        doc = c.get("/api/shortcuts/pwquick", headers=h).json()
        assert "_jarvis_dump_failure" in doc["script_text"]


class TestRunAsChat:
    def test_run_result_lands_in_conversation(self, client):
        """运行即会话：script 类执行结果落 shortcut_chats（HITL 弹窗同流展示）。"""
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        assert (
            c.post(
                "/api/shortcuts", headers=h, json=_data(script_text="echo run-chat-ok")
            ).status_code
            == 200
        )
        r = c.post("/api/shortcuts/disk-usage/run", headers=h, json={}).json()
        assert r["ok"] is True and "run-chat-ok" in r["output"]
        d = c.get("/api/shortcuts/disk-usage/chat", headers=h).json()
        msgs = d["messages"]
        assert len(msgs) == 2, msgs
        assert msgs[0]["role"] == "user" and "执行《磁盘占用》" in msgs[0]["text"]
        assert msgs[1]["role"] == "assistant" and "run-chat-ok" in msgs[1]["text"]

    def test_dry_run_does_not_touch_conversation(self, client):
        """演练（dry）不落对话——预览不是会话事件。"""
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        assert (
            c.post(
                "/api/shortcuts", headers=h, json=_data(script_text="echo x")
            ).status_code
            == 200
        )
        r = c.post(
            "/api/shortcuts/disk-usage/run", headers=h, json={"dry": True}
        ).json()
        assert r["ok"] is True
        d = c.get("/api/shortcuts/disk-usage/chat", headers=h).json()
        assert d["messages"] == []


class TestRunHistoryClear:
    def test_clear_runs_endpoint(self, client):
        """DELETE /runs 清空该快捷指令的执行记录；其它快捷指令不受影响。"""
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        assert (
            c.post(
                "/api/shortcuts", headers=h, json=_data(script_text="echo hi")
            ).status_code
            == 200
        )
        assert (
            c.post(
                "/api/shortcuts",
                headers=h,
                json=_data(id="other-sc", name="别的", script_text="echo other"),
            ).status_code
            == 200
        )
        for _ in range(3):
            c.post("/api/shortcuts/disk-usage/run", headers=h, json={})
        c.post("/api/shortcuts/other-sc/run", headers=h, json={})
        assert len(c.get("/api/shortcuts/disk-usage/runs", headers=h).json()) == 3

        r = c.delete("/api/shortcuts/disk-usage/runs", headers=h).json()
        assert r["ok"] is True and r["cleared"] == 3
        assert c.get("/api/shortcuts/disk-usage/runs", headers=h).json() == []
        # 其它快捷指令的记录不受影响
        assert len(c.get("/api/shortcuts/other-sc/runs", headers=h).json()) == 1

    def test_clear_unknown_shortcut_404(self, client):
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        assert c.delete("/api/shortcuts/no-such/runs", headers=h).status_code == 404


class TestSecretParamMasking:
    def test_secret_param_masked_in_run_records(self, client):
        """manifest 参数标 secret:true → 执行记录 params_json 落库脱敏。"""
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        data = _data(
            id="sc-secret",
            name="带密钥参数",
                     script_text="echo done",
            params={
                "password": {"type": "string", "default": "", "secret": True},
                "plain": {"type": "string", "default": ""},
            },
        )
        assert c.post("/api/shortcuts", headers=h, json=data).status_code == 200
        r = c.post(
            "/api/shortcuts/sc-secret/run",
            headers=h,
            json={"params": {"password": "s3cret-value!", "plain": "hello"}},
        ).json()
        assert r.get("ok") is True, r
        runs = c.get("/api/shortcuts/sc-secret/runs", headers=h).json()
        pj = json.loads(runs[0]["params_json"])
        assert pj["password"] == "****" and pj["plain"] == "hello"
        assert "s3cret-value!" not in json.dumps(runs)  # 记录全文无明文


class TestChatClear:
    def test_chat_clear_resets_messages_and_session(self, client, monkeypatch):
        """清空对话：聊天记录删除，agent 持久会话一并重置。"""
        import asyncio

        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        assert (
            c.post(
                "/api/shortcuts", headers=h, json=_data(script_text="echo run-clear-ok")
            ).status_code
            == 200
        )
        r = c.post("/api/shortcuts/disk-usage/run", headers=h, json={}).json()
        assert r.get("ok") is True, r
        d = c.get("/api/shortcuts/disk-usage/chat", headers=h).json()
        assert len(d["messages"]) == 2
        # 清空端点必须重置 agent 持久会话（spy 验证）
        from my_jarvis.agent.context import _maybe_await
        from my_jarvis.shortcuts.runner import _sessions

        sess = _sessions().get("shortcut-disk-usage")
        spy_calls = []
        orig_clear = sess.clear_session

        async def spy_clear():
            spy_calls.append(1)
            return await orig_clear()

        monkeypatch.setattr(sess, "clear_session", spy_clear)
        # 未知名 404
        assert c.delete("/api/shortcuts/no-such/chat", headers=h).status_code == 404
        assert spy_calls == []
        # 清空：聊天记录删除 + 会话重置被调用
        r = c.delete("/api/shortcuts/disk-usage/chat", headers=h).json()
        assert r["ok"] is True and r["cleared"] == 2
        d = c.get("/api/shortcuts/disk-usage/chat", headers=h).json()
        assert d["messages"] == []
        assert spy_calls, "清空必须重置 agent 持久会话"
        assert asyncio.run(_maybe_await(sess.get_items())) == []


class TestLoginReference:
    def test_login_retry_composition(self, client, tmp_path):
        """业务失败且输出命中特征 → 自动执行登录引用 → 重试成功。"""
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        marker = str(tmp_path / "login-marker")
        login_body = _data(
            id="login-sc", name="登录", script_text=f"touch {marker}; echo 登录完成"
        )
        assert c.post("/api/shortcuts", headers=h, json=login_body).status_code == 200
        # 放行业务与登录（exit 1 / touch 判 write，无信任入口下需确认——测试直接 allow）
        app_mod.engine.rules.insert(
            0, {"match": {"type": "command", "pattern": ".*"}, "policy": "allow"}
        )
        biz_body = _data(
            id="biz-sc",
            name="业务",
            script_text=(
                f"if [ -f {marker} ]; then echo 已登录; "
                f"else echo 需要先登录; exit 1; fi"
            ),
            login="login-sc",
            login_when="需要先登录",
        )
        assert c.post("/api/shortcuts", headers=h, json=biz_body).status_code == 200
        r = c.post("/api/shortcuts/biz-sc/run", headers=h, json={}).json()
        assert r["ok"] is True, r
        assert "已登录" in r["output"] and "[登录引用]" in r["output"]
        # runs 表：业务 + 登录 两条记录（登录引用走完整流程）
        biz_runs = c.get("/api/shortcuts/biz-sc/runs", headers=h).json()
        login_runs = c.get("/api/shortcuts/login-sc/runs", headers=h).json()
        assert len(biz_runs) == 1 and len(login_runs) == 1

    def test_login_requires_explicit_pattern(self, client):
        """未配置 login_when → 失败不触发登录引用（显式才触发）。"""
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        assert (
            c.post(
                "/api/shortcuts",
                headers=h,
                json=_data(id="login-sc", name="登录", script_text="echo 登录完成"),
            ).status_code
            == 200
        )
        assert (
            c.post(
                "/api/shortcuts",
                headers=h,
                json=_data(
                    id="biz-nop",
                    name="业务",
                    script_text="echo 需要先登录; exit 1",
                    login="login-sc",
                ),
            ).status_code
            == 200
        )
        app_mod.engine.rules.insert(
            0, {"match": {"type": "command", "pattern": ".*"}, "policy": "allow"}
        )
        r = c.post("/api/shortcuts/biz-nop/run", headers=h, json={}).json()
        assert r["ok"] is False and "登录完成" not in r["output"]
        assert c.get("/api/shortcuts/login-sc/runs", headers=h).json() == []

    def test_pattern_mismatch_no_retry(self, client):
        """特征不命中 → 不触发登录。"""
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        assert (
            c.post(
                "/api/shortcuts",
                headers=h,
                json=_data(id="login-sc", name="登录", script_text="echo 登录完成"),
            ).status_code
            == 200
        )
        assert (
            c.post(
                "/api/shortcuts",
                headers=h,
                json=_data(
                    id="biz-mm",
                    name="业务",
                    script_text="echo 完全无关的失败; exit 1",
                    login="login-sc",
                    login_when="需要先登录",
                ),
            ).status_code
            == 200
        )
        app_mod.engine.rules.insert(
            0, {"match": {"type": "command", "pattern": ".*"}, "policy": "allow"}
        )
        r = c.post("/api/shortcuts/biz-mm/run", headers=h, json={}).json()
        assert r["ok"] is False
        assert c.get("/api/shortcuts/login-sc/runs", headers=h).json() == []

    def test_missing_login_ref_hint(self, client):
        """登录引用不存在 → 失败输出附修正提示。"""
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        assert (
            c.post(
                "/api/shortcuts",
                headers=h,
                json=_data(
                    id="biz-hint",
                    name="业务",
                    script_text="echo 需要先登录; exit 1",
                    login="no-such-login",
                    login_when="需要先登录",
                ),
            ).status_code
            == 200
        )
        app_mod.engine.rules.insert(
            0, {"match": {"type": "command", "pattern": ".*"}, "policy": "allow"}
        )
        r = c.post("/api/shortcuts/biz-hint/run", headers=h, json={}).json()
        assert r["ok"] is False
        assert "不存在或已禁用" in r["output"]

    def test_self_reference_rejected(self, client):
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        r = c.post(
            "/api/shortcuts",
            headers=h,
            json=_data(
                id="biz-self", name="自引用", script_text="echo x", login="biz-self"
            ),
        )
        assert r.status_code == 400 and "自身" in r.json().get("detail", "")


class TestRecordingLoginRef:
    def test_save_as_shortcut_passes_login_ref(self, tmp_path, monkeypatch):
        """录制保存：登录引用随 body 透传到 manifest（录制时选择登录指令）。"""
        import my_jarvis.gateway.paths as paths
        import my_jarvis.shortcuts.recording as recording
        from my_jarvis.shortcuts.registry import get_shortcut

        monkeypatch.setattr(paths, "SHORTCUTS_DIR", tmp_path / "shortcuts")

        class _FakeRec:
            mode = "browser"
            script_text = "print('recorded flow')"
            params = {}

            def stop(self):
                return None

        rid = "rec-login-test"
        monkeypatch.setattr(recording, "_SESSIONS", {rid: _FakeRec()})
        monkeypatch.setattr(recording, "discard", lambda x: True)
        data = {
            "id": "recorded-biz",
            "name": "录制的业务流程",
                "description": "看需求列表",
                "script_text": "print('x')",
                "login": "login-ceb-project-platform",
            "login_when": "登录|401",
        }
        recording.save_as_shortcut(rid, data)
        s = get_shortcut("recorded-biz")
        assert s is not None and s.manifest.get("login") == "login-ceb-project-platform"
        assert s.manifest.get("login_when") == "登录|401"


class TestAgentPwdRecording:
    @pytest.mark.parametrize("quote", ['"', "'"])
    def test_collect_rewrites_secrets_to_agent_pwd(self, tmp_path, quote):
        """清洗出的密钥参数必须是真实 env 取密调用，而非调用文本字符串。"""
        from my_jarvis.shortcuts.record_browser import collect

        out = tmp_path / "gen.py"
        password_line = (
            f'    page.get_by_role("textbox", name="* 密码")'
            f".fill({quote}MyPlaintextPass!{quote})\n"
        )
        out.write_text(
            "from playwright.sync_api import sync_playwright\n"
            "\n"
            "def run(playwright: Playwright) -> None:\n"
            "    browser = playwright.chromium.launch(headless=False)\n"
            "    context = browser.new_context()\n"
            "    page = context.new_page()\n"
            '    page.goto("https://ceb.vb.woa.com/login")\n'
            + password_line
            + '    page.get_by_role("button", name="登录").click()\n'
            "\n"
            "with sync_playwright() as playwright:\n"
            "    run(playwright)\n",
            encoding="utf-8",
        )
        text, params, warnings = collect(out, profile="ceb-portal")
        assert "{{params.secret1}}" not in text, "不再使用参数占位符（docstring 除外）"
        assert "_vault_secret(" in text and "AGENT_PWD_FILL_" in text
        assert params["secret1"]["secret"] is True
        assert "MyPlaintextPass!" not in text
        tree = ast.parse(text)
        fill = next(
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "fill"
        )
        reference = fill.args[0]
        assert isinstance(reference, ast.Call)
        assert (
            isinstance(reference.func, ast.Name)
            and reference.func.id == "_vault_secret"
        )
        assert ast.literal_eval(reference.args[0]) == "secret1"
        # persistent profile：launch 样板改写 + browser.close 移除
        assert "launch_persistent_context" in text and "browser.close()" not in text
        assert any("密钥参数" in w for w in warnings)

    @pytest.mark.parametrize("refined_secret", [None, False])
    def test_save_as_shortcut_generates_agent_pwd_wrapper(
        self, tmp_path, monkeypatch, refined_secret
    ):
        """AI 整理丢失/伪造 secret 标记时，保存仍以录制器元数据生成包装。"""
        import my_jarvis.gateway.paths as paths
        import my_jarvis.shortcuts.recording as recording

        monkeypatch.setattr(paths, "SHORTCUTS_DIR", tmp_path / "shortcuts")
        text = (
            "import os\n\n"
                "def run(playwright):\n"
            '    page.fill(_vault_secret("secret1"))\n'
        )
        rec_params = {
            "secret1": {
                "type": "string",
                "required": True,
                                  "description": "录制时填入的密码",
                "secret": True,
            }
        }

        class _FakeRec:
            mode = "browser"
            url = "https://ceb.vb.woa.com/login"
            script_text = text
            params = rec_params

            def stop(self):
                return None

        rid = "rec-wrap"
        refined_params = {
            "secret1": {
                "type": "string",
                "description": "AI 整理的密码",
                "required": False,
                "default": "must-not-persist",
            }
        }
        if refined_secret is not None:
            refined_params["secret1"]["secret"] = refined_secret
        monkeypatch.setattr(recording, "_SESSIONS", {rid: _FakeRec()})
        monkeypatch.setattr(recording, "discard", lambda x: True)
        recording.save_as_shortcut(
            rid,
            {
                "id": "recorded-biz",
                "name": "业务",
                "description": "x",
                "script_text": text,
                "params": refined_params,
                "vault_label": "",
            },
        )
        from my_jarvis.shortcuts.registry import get_shortcut

        s = get_shortcut("recorded-biz")
        assert s.script_kind == "shell" and s.manifest["script"]["file"] == "script.sh"
        wrapper = s.script_text()
        assert (
            "agent-pwd fill --vault jarvis --cred ceb.vb.woa.com --field SECRET1"
            in wrapper
        )
        assert "fill apply" in wrapper and "unlock" in wrapper
        assert "agent-pwd unlock --vault jarvis --password" not in wrapper
        assert "/token" not in wrapper
        py = s.root / "script.py"
        assert py.exists() and "_vault_secret" in py.read_text(encoding="utf-8")
        assert s.params["secret1"]["secret"] is True
        assert s.params["secret1"]["required"] is True
        assert "default" not in s.params["secret1"]

    def test_collect_then_save_preserves_agent_pwd_contract(
        self, tmp_path, monkeypatch
    ):
        """真实收集到保存的组合路径必须产出可解析的取密脚本和包装。"""
        from my_jarvis.gateway import paths
        from my_jarvis.shortcuts import recording
        from my_jarvis.shortcuts.record_browser import collect
        from my_jarvis.shortcuts.registry import get_shortcut

        monkeypatch.setattr(paths, "SHORTCUTS_DIR", tmp_path / "shortcuts")
        out = tmp_path / "recorded.py"
        out.write_text(
            'page.get_by_label("密码").fill("do-not-store")\n', encoding="utf-8"
        )
        text, params, _ = collect(out)
        rec_params = params

        class _FakeRec:
            mode = "browser"
            url = "https://example.test/login"
            script_text = text
            params = rec_params

            def stop(self):
                return None

        rid = "rec-collect-save"
        monkeypatch.setattr(recording, "_SESSIONS", {rid: _FakeRec()})
        monkeypatch.setattr(recording, "discard", lambda x: True)
        recording.save_as_shortcut(
            rid,
            {
                "id": "collected-login",
                "name": "登录",
                "description": "登录",
                "script_text": text,
                "params": params,
            },
        )
        sc = get_shortcut("collected-login")
        assert sc is not None and sc.script_kind == "shell"
        assert "agent-pwd fill" in sc.script_text() and "fill apply" in sc.script_text()
        body = (sc.root / "script.py").read_text(encoding="utf-8")
        assert "do-not-store" not in body and "AGENT_PWD_FILL_" in body
        tree = ast.parse(body)
        assert any(
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "_vault_secret"
            for node in ast.walk(tree)
        )

    def test_recording_values_stay_in_memory_only(self, tmp_path):
        from my_jarvis.shortcuts import recording
        from my_jarvis.shortcuts.record_browser import collect
        from my_jarvis.shortcuts.secrets import scrub_script

        raw = (
            'page.get_by_label("用户名").fill("alice")\n'
            'page.get_by_label("密码").fill("do-not-store")\n'
        )
        res = scrub_script(raw)
        assert res.values == {"secret1": "do-not-store"}
        assert "do-not-store" not in repr(res)
        values, username = {}, {}
        out = tmp_path / "recorded.py"
        out.write_text(raw, encoding="utf-8")
        collect(out, values_out=values, username_out=username)
        assert values == {"secret1": "do-not-store"}
        assert username == {"value": "alice"}
        rec = recording.Recording(
            rid="r1",
            mode="browser",
            root=tmp_path,
            secret_values=values,
            vault_username="alice",
        )
        brief = rec.brief()
        assert "do-not-store" not in json.dumps(brief)
        assert brief["vault_username"] == "alice"
        assert brief["secret_values_available"] is True

    def test_vault_created_shortcut_uses_password_field(self, tmp_path, monkeypatch):
        from my_jarvis.gateway import paths
        from my_jarvis.shortcuts import recording
        from my_jarvis.shortcuts.record_browser import collect
        from my_jarvis.shortcuts.registry import get_shortcut

        monkeypatch.setattr(paths, "SHORTCUTS_DIR", tmp_path / "shortcuts")
        raw = 'page.get_by_label("密码").fill("do-not-store")\n'
        out = tmp_path / "recorded.py"
        out.write_text(raw, encoding="utf-8")
        values = {}
        text, params, _ = collect(out, values_out=values)
        rec = recording.Recording(
            rid="rec-vault",
            mode="browser",
            root=tmp_path,
            url="https://example.test/login",
            script_text=text,
            params=params,
            secret_values=values,
            vault_username="alice",
            vault_created_label="example-login",
        )
        monkeypatch.setattr(recording, "_SESSIONS", {"rec-vault": rec})
        monkeypatch.setattr(recording, "discard", lambda x: True)
        recording.save_as_shortcut(
            "rec-vault",
            {
                "id": "vault-login",
                "name": "登录",
                "description": "登录",
                "script_text": text,
                "params": params,
                "vault_label": "example-login",
                "vault_created": True,
            },
        )
        sc = get_shortcut("vault-login")
        wrapper = sc.script_text()
        assert "--field password" in wrapper
        assert "--field SECRET1" not in wrapper
        body = (sc.root / "script.py").read_text(encoding="utf-8")
        assert "_vault_secret('password')" in body
        assert "do-not-store" not in wrapper + body

    def test_vault_created_shortcut_requires_real_creation(self, tmp_path, monkeypatch):
        from my_jarvis.gateway import paths
        from my_jarvis.shortcuts import recording

        monkeypatch.setattr(paths, "SHORTCUTS_DIR", tmp_path / "shortcuts")
        rec = recording.Recording(
            rid="rec-not-created",
            mode="browser",
            root=tmp_path,
            url="https://example.test/login",
            script_text='page.fill(_vault_secret("secret1"))',
            params={"secret1": {"secret": True}},
            secret_values={"secret1": "do-not-store"},
            vault_username="alice",
        )
        monkeypatch.setattr(recording, "_SESSIONS", {"rec-not-created": rec})
        with pytest.raises(ValueError, match="尚未创建成功"):
            recording.save_as_shortcut(
                "rec-not-created",
                {
                    "id": "broken-login",
                    "name": "登录",
                    "description": "登录",
                    "script_text": rec.script_text,
                    "params": rec.params,
                    "vault_label": "example-login",
                    "vault_created": True,
                },
            )

    async def test_start_vault_creation_checks_duplicates_and_starts_pty(
        self, monkeypatch
    ):
        from my_jarvis.credentials import agentpwd
        from my_jarvis.shortcuts import recording

        rec = recording.Recording(
            rid="rec-start",
            mode="browser",
            root=__import__("pathlib").Path("/tmp"),
            secret_values={"secret1": "pw"},
            vault_username="alice",
        )
        monkeypatch.setattr(recording, "_SESSIONS", {"rec-start": rec})
        calls = []

        async def fake_unlocked():
            return {"unlocked": True}

        async def fake_list():
            return [{"label": "existing"}]

        async def fake_start(action, cred_type="", label="", tags=None):
            calls.append((action, cred_type, label))
            return {"sid": "s1"}

        monkeypatch.setattr(agentpwd, "ensure_unlocked", fake_unlocked)
        monkeypatch.setattr(agentpwd, "list_credentials", fake_list)
        monkeypatch.setattr(agentpwd, "start_pty", fake_start)

        class FakeSession:
            sid = "s1"
            exited = True
            exit_code = 0
            clients = set()

            async def on_exit(self):
                return None

        monkeypatch.setattr(agentpwd, "get_pty", lambda _sid: FakeSession())
        with pytest.raises(ValueError, match="已存在"):
            await recording.start_vault_creation("rec-start", "existing", "alice")
        result = await recording.start_vault_creation(
            "rec-start", "existing", "alice", overwrite=True
        )
        assert result["sid"] == "s1"
        assert calls == [("add", "web", "existing")]

    @pytest.mark.parametrize(
        "text",
        [
            "page.fill('_vault_secret(\"secret1\")')\n",
        'page.fill("_vault_secret("secret1")")\n',
        ],
    )
    def test_save_rejects_invalid_secret_before_persisting(
        self, tmp_path, monkeypatch, text
    ):
        """字符串化/非法取密调用必须失败，且不能留下半成品。"""
        from my_jarvis.gateway import paths
        from my_jarvis.shortcuts import recording

        monkeypatch.setattr(paths, "SHORTCUTS_DIR", tmp_path / "shortcuts")
        rec_params = {"secret1": {"type": "string", "required": True, "secret": True}}

        class _FakeRec:
            mode = "browser"
            url = "https://example.test/login"
            script_text = text
            params = rec_params

            def stop(self):
                return None

        rid = "rec-unsafe-save"
        monkeypatch.setattr(recording, "_SESSIONS", {rid: _FakeRec()})
        monkeypatch.setattr(recording, "discard", lambda x: True)
        with pytest.raises(ValueError, match="密钥|凭据"):
            recording.save_as_shortcut(
                rid,
                {
                    "id": "unsafe-login",
                    "name": "登录",
                    "description": "登录",
                    "script_text": text,
                    "params": rec_params,
                },
            )
        assert not (paths.SHORTCUTS_DIR / "unsafe-login").exists()

    def test_refine_rejects_damaged_secret_script(self, client, monkeypatch):
        """AI 整理损坏取密结构时返回错误，不覆盖原草稿。"""
        from my_jarvis.shortcuts import recording, refine

        rec_params = {"secret1": {"type": "string", "required": True, "secret": True}}

        class _FakeRec:
            state = "finished"
            mode = "browser"
            script_text = 'page.fill(_vault_secret("secret1"))\n'
            params = rec_params

        async def fake_poll(rid):
            return _FakeRec()

        async def fake_refine(script_text, mode):
            return {
                "script_text": "page.fill('_vault_secret(\"secret1\")')\n",
                "params": {"secret1": {"type": "string"}},
            }

        monkeypatch.setattr(recording, "poll", fake_poll)
        monkeypatch.setattr(refine, "refine_draft", fake_refine)
        c, app_mod = client
        response = c.post(
            "/api/shortcuts/record/rec-refine/refine",
            headers={"X-Jarvis-Token": app_mod.TOKEN},
        )
        assert response.status_code == 200
        payload = response.json()
        assert payload["ok"] is False
        assert "密钥" in payload["error"] or "凭据" in payload["error"]

    def test_record_start_runs_login_first(self, client, monkeypatch):
        """录制启动选了登录引用 → 先执行登录快捷指令（profile 从其脚本自动推导）。"""
        import my_jarvis.shortcuts.recording as recording
        from my_jarvis.shortcuts import runner as runner_mod

        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        assert (
            c.post(
                "/api/shortcuts",
                headers=h,
                json=_data(
                    id="login-sc",
                    name="登录",
                    script_text=(
                        "import os\nPROFILE = os.path.expanduser("
                        '"~/.my-jarvis/browser-profiles/ceb-portal")'
                    ),
                ),
            ).status_code
            == 200
        )
        calls = []

        async def fake_run_shortcut_def(sc, params=None, dry=False, login_depth=0):
            calls.append((sc.id, login_depth))
            return {"ok": True, "output": "登录完成"}

        monkeypatch.setattr(runner_mod, "run_shortcut_def", fake_run_shortcut_def)

        class _FakeProc:
            pid = 4242

        async def fake_exec(*a, **k):
            return _FakeProc()

        monkeypatch.setattr(recording.asyncio, "create_subprocess_exec", fake_exec)
        resp = c.post(
            "/api/shortcuts/record",
            headers=h,
            json={
                "mode": "browser",
                "url": "https://ceb.vb.woa.com/project",
                "profile": "",
                "login_ref": "login-sc",
            },
        )
        r = resp.json()
        assert resp.status_code == 200 and r.get("state") == "running", (
            resp.status_code,
            r,
        )
        assert calls and calls[0][0] == "login-sc" and calls[0][1] == 1
        rec = recording._SESSIONS[r["rid"]]
        assert rec.profile == "ceb-portal"  # 从登录脚本自动推导
        recording._SESSIONS.pop(r["rid"], None)


# ── 自然语言创建快捷指令草稿 ──


def _nl_draft(**overrides) -> dict:
    draft = {
        "id": "disk-usage",
        "name": "磁盘占用",
        "description": "查看目录的磁盘占用",
        "category": "系统",
        "subcategory": "巡检",
        "script": {"kind": "shell", "risk": "readonly", "timeout": 30},
        "script_text": "du -sh {{params.path}}",
        "params": {"path": {"type": "string", "default": ".", "required": False}},
        "status": "active",
    }
    draft.update(overrides)
    return draft


class TestShortcutNL:
    def _fake_llm(self, monkeypatch, content="", error=None):
        import types

        import my_jarvis.agent.core as core_mod

        async def create(**kwargs):
            if error is not None:
                raise error
            return types.SimpleNamespace(
                choices=[
                    types.SimpleNamespace(
                        message=types.SimpleNamespace(content=content)
                    )
                ]
            )

        client = types.SimpleNamespace(
            chat=types.SimpleNamespace(completions=types.SimpleNamespace(create=create))
        )
        monkeypatch.setattr(
            core_mod,
            "_resolve_route",
            lambda alias: ("test-model", "http://model.test", "key", None, None),
        )
        monkeypatch.setattr(core_mod, "_client_for", lambda base_url, api_key: client)

    def test_llm_json_fence_becomes_validated_draft(self, monkeypatch):
        from my_jarvis.shortcuts import nl

        payload = "```json\n" + json.dumps(_nl_draft(), ensure_ascii=False) + "\n```"
        self._fake_llm(monkeypatch, payload)
        draft = asyncio.run(nl.draft_from_nl("帮我查看磁盘占用"))

        assert draft["id"] == "disk-usage"
        assert draft["script"]["kind"] == "shell"
        assert draft["script"]["risk"] == "readonly"
        assert draft["params"]["path"]["default"] == "."

    def test_normalizes_id_category_and_prompt_defaults(self):
        from my_jarvis.shortcuts import nl

        draft = nl._normalize_draft(
            {
            "id": "not a valid id",
            "name": "整理文字",
            "description": "整理输入的文字",
            "category": "不存在的分类",
            "script": {"kind": "prompt"},
            "script_text": "总结 {{params.text}}",
            "params": {"text": {"type": "string", "required": True}},
            },
            "整理文字",
        )

        assert nl._ID_RE.fullmatch(draft["id"])
        assert draft["category"] == "其他"
        assert draft["script"]["risk"] == "readonly"
        assert draft["script"]["timeout"] == 120
        assert draft["status"] == "active"

    @pytest.mark.parametrize(
        "draft",
        [
        _nl_draft(script={"kind": "unknown", "risk": "write"}),
        _nl_draft(script={"kind": "shell", "risk": "safe"}),
        _nl_draft(script={"kind": "shell", "timeout": 0}),
        _nl_draft(script_text=""),
        _nl_draft(params=[]),
        ],
    )
    def test_invalid_model_fields_are_rejected(self, draft):
        from my_jarvis.shortcuts import nl

        with pytest.raises(ValueError):
            nl._normalize_draft(draft, "测试")

    def test_prompt_key_model_and_json_errors(self, monkeypatch):
        import my_jarvis.agent.core as core_mod
        from my_jarvis.shortcuts import nl

        with pytest.raises(ValueError, match="请描述"):
            asyncio.run(nl.draft_from_nl(" "))
        monkeypatch.setattr(
            core_mod,
            "_resolve_route",
            lambda alias: ("m", "http://model.test", "", None, None),
        )
        with pytest.raises(ValueError, match="API key"):
            asyncio.run(nl.draft_from_nl("测试"))

        self._fake_llm(monkeypatch, error=RuntimeError("provider unavailable"))
        with pytest.raises(ValueError, match="模型调用失败"):
            asyncio.run(nl.draft_from_nl("测试"))
        self._fake_llm(monkeypatch, content="not-json")
        with pytest.raises(ValueError, match="合法 JSON"):
            asyncio.run(nl.draft_from_nl("测试"))

    def test_api_returns_draft_without_saving_or_executing(self, client, monkeypatch):
        from my_jarvis.gateway import paths
        from my_jarvis.shortcuts import nl, runner

        async def fake_draft(prompt):
            return _nl_draft()

        async def forbidden_execution(*args, **kwargs):
            raise AssertionError("草稿生成不得执行快捷指令")

        monkeypatch.setattr(nl, "draft_from_nl", fake_draft)
        monkeypatch.setattr(runner, "run_shortcut_def", forbidden_execution)
        c, app_mod = client
        headers = {"X-Jarvis-Token": app_mod.TOKEN}
        response = c.post(
            "/api/shortcuts/draft-from-nl",
            headers=headers,
            json={"prompt": "查看磁盘占用"},
        )

        assert response.status_code == 200, response.text
        draft = response.json()["draft"]
        assert draft["id"] == "disk-usage"
        assert not (paths.SHORTCUTS_DIR / draft["id"]).exists()

        # 只有显式调用既有创建接口才落盘；生成接口自身没有保存路径。
        saved = c.post("/api/shortcuts", headers=headers, json=draft)
        assert saved.status_code == 200, saved.text
        assert (paths.SHORTCUTS_DIR / draft["id"] / "manifest.yaml").is_file()

    def test_api_turns_draft_errors_into_400(self, client, monkeypatch):
        from my_jarvis.shortcuts import nl

        async def invalid(prompt):
            raise ValueError("模型返回的不是合法 JSON")

        monkeypatch.setattr(nl, "draft_from_nl", invalid)
        c, app_mod = client
        response = c.post(
            "/api/shortcuts/draft-from-nl",
                          headers={"X-Jarvis-Token": app_mod.TOKEN},
            json={"prompt": "测试"},
        )
        assert response.status_code == 400
        assert "合法 JSON" in response.json()["detail"]

    def test_frontend_uses_new_draft_mode_and_translations(self):
        root = Path(__file__).parent.parent
        source = (root / "my_jarvis/webui/shortcuts.js").read_text(encoding="utf-8")
        for fragment in (
            'id="sc-nl"',
            "function openNL()",
            "function openEditor(s, asNew)",
            "var isNew = !s || !!asNew",
            '"/api/shortcuts/draft-from-nl"',
            "script_kind: s.script_kind || s.script.kind",
            "openEditor(r.draft, true)",
        ):
            assert fragment in source
        nl_block = source.split("function openNL()", 1)[1].split(
            "function openEditor(", 1
        )[0]
        assert 'api("POST", "/api/shortcuts", body)' not in nl_block

        node = shutil.which("node")
        if node is None:
            pytest.skip("Node.js 不可用，跳过真实翻译执行")
        harness = r"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");
const context = {lang: "en", localStorage: {getItem: function () { return context.lang; }}};
vm.createContext(context);
vm.runInContext(fs.readFileSync(process.argv[1], "utf8"), context);
assert.strictEqual(vm.runInContext('t("自然语言创建快捷指令")', context),
  "Create Shortcut from Natural Language");
assert.strictEqual(vm.runInContext('t("请描述想要的快捷指令")', context),
  "Describe the shortcut you want");
context.lang = "zh-TW";
assert.strictEqual(vm.runInContext('t("自然语言创建快捷指令")', context),
  "自然語言建立快捷指令");
"""
        result = subprocess.run(
            [node, "-e", harness, str(root / "my_jarvis/webui/i18n.js")],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=10,
            check=False,
        )
        assert result.returncode == 0, result.stdout + result.stderr
