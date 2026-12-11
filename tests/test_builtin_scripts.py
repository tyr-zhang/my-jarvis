"""内置脚本库（repo scripts/）与 script 节点 kind=builtin 的测试。

覆盖面：
- file_run_command 的 args 追加（POSIX 与 PowerShell 方言）
- 引擎 builtin 节点：路径限定防逃逸、args 渲染与空参过滤、JARVIS_PYTHON/JARVIS_HOME
  环境注入、无权限上下文时只放行 readonly（fail-closed 与 entry 同口径）
- 校验与转换：graph 节点校验、steps→nodes 的 builtin 映射、entry manifest
  风险取 permissions.category
- is_workday.sh 行为（POSIX 专属：bash 解释执行）
"""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from my_jarvis.platform import ADAPTER

REPO_ROOT = Path(__file__).parent.parent
PERM_YAML = REPO_ROOT / "config" / "permissions.yaml"
IS_WORKDAY = REPO_ROOT / "scripts" / "is_workday" / "is_workday.sh"


ECHO_SCRIPT = """import json, os, sys
print("argv=" + repr(sys.argv[1:]))
print("params=" + (os.environ.get("JARVIS_PARAMS") or ""))
print("py=" + os.environ.get("JARVIS_PYTHON", ""))
print("home_set=" + str(bool(os.environ.get("JARVIS_HOME"))))
"""


class TestBuiltinNodeEngine:
    """引擎 builtin 节点：执行、防逃逸、env 注入、无权限上下文 fail-closed。"""

    @pytest.fixture()
    def builtin_root(self, monkeypatch, tmp_path):
        root = tmp_path / "builtin-scripts"
        (root / "tools").mkdir(parents=True)
        (root / "tools" / "echo_params.py").write_text(ECHO_SCRIPT, encoding="utf-8")
        from my_jarvis.gateway import paths
        from my_jarvis.workflow import registry

        monkeypatch.setattr(registry, "builtin_scripts_root", lambda: root)
        monkeypatch.setattr(paths, "WORKFLOWS_DIR", tmp_path / "workflows")
        return root

    def _run(self, tmp_path, steps, spec=None, given=None, mode="full"):
        """spec：manifest 参数声明；given：运行时传入的参数值。"""
        from my_jarvis.workflow import get_workflow, make_runner, write_workflow

        write_workflow("wf-builtin", {"description": "t", "steps": steps,
                                      "status": "active",
                                      "params": spec or {}})
        w = get_workflow("wf-builtin")
        return asyncio.run(make_runner(store=None).run(w, given or {}, mode))

    def test_happy_path_args_and_env(self, builtin_root, tmp_path):
        r = self._run(tmp_path, [
            {"id": "b", "builtin": "tools/echo_params.py",
             "args": ["{{params.date}}"], "risk": "readonly"}],
            spec={"date": {"type": "string", "default": "2025-06-03"}})
        st = {s["id"]: s for s in r["steps"]}
        assert st["b"]["status"] == "ok", st["b"]["output"]
        assert "argv=['2025-06-03']" in st["b"]["output"]
        params_line = next(l for l in st["b"]["output"].splitlines()
                           if l.startswith("params="))
        assert json.loads(params_line[7:])["date"] == "2025-06-03"
        assert f"py={sys.executable}" in st["b"]["output"]
        assert "home_set=True" in st["b"]["output"]

    def test_escape_and_missing_rejected(self, builtin_root, tmp_path):
        for text in ("../../outside.py", "/etc/passwd", "nope/nope.py", ""):
            r = self._run(tmp_path, [
                {"id": "b", "builtin": text, "risk": "readonly"}])
            st = r["steps"][0]
            assert st["status"] == "failed" and "内置脚本不存在" in st["output"], text

    def test_empty_args_filtered(self, builtin_root, tmp_path):
        r = self._run(tmp_path, [
            {"id": "b", "builtin": "tools/echo_params.py",
             "args": ["{{params.empty}}", "keep"], "risk": "readonly"}],
            spec={"empty": {"type": "string", "default": ""}})
        st = {s["id"]: s for s in r["steps"]}
        assert st["b"]["status"] == "ok"
        assert "argv=['keep']" in st["b"]["output"]

    def test_write_risk_needs_permission_context(self, builtin_root, tmp_path):
        r = self._run(tmp_path, [
            {"id": "b", "builtin": "tools/echo_params.py", "risk": "write"}])
        st = r["steps"][0]
        assert st["status"] == "failed" and "需要权限上下文" in st["output"]

    def test_write_risk_passes_with_permission_engine(self, builtin_root, tmp_path):
        from my_jarvis.gateway.permission import PermissionEngine
        from my_jarvis.gateway.store import Store
        from my_jarvis.workflow import get_workflow, make_runner, write_workflow

        write_workflow("wf-builtin", {"description": "t", "status": "active", "steps": [
            {"id": "b", "builtin": "tools/echo_params.py", "risk": "write"}]})
        store = Store(tmp_path / "t.db")
        r = asyncio.run(make_runner(store=store,
                                    engine=PermissionEngine(PERM_YAML)).run(
            get_workflow("wf-builtin"), {}, "full"))
        st = r["steps"][0]
        assert st["status"] == "ok", st["output"]
        rows = store.conn.execute(
            "SELECT * FROM audit_log WHERE tool_name='workflow_script'").fetchall()
        assert len(rows) == 1 and rows[0]["decision"] == "allow"
        assert json.loads(rows[0]["params_json"])["command"].startswith(
            "builtin tools/")

    def test_dry_runs_readonly_builtin(self, builtin_root, tmp_path):
        r = self._run(tmp_path, [
            {"id": "b", "builtin": "tools/echo_params.py", "risk": "readonly"}],
            mode="dry")
        st = r["steps"][0]
        assert st["status"] == "ok"  # 演练实际执行只读步骤


class TestValidationAndConversion:
    def test_validate_builtin_node(self):
        from my_jarvis.workflow.graph import validate_process

        ok = {"description": "x", "nodes": [
            {"id": "start", "type": "start", "next": "b"},
            {"id": "b", "type": "script", "next": "end",
             "script": {"kind": "builtin", "text": "is_workday/is_workday.sh",
                        "args": ["{{params.d}}"], "risk": "readonly"}},
            {"id": "end", "type": "end"}]}
        assert validate_process(ok) == []
        bad = {"description": "x", "nodes": [
            {"id": "start", "type": "start", "next": "b"},
            {"id": "b", "type": "script", "next": "end",
             "script": {"kind": "builtin", "text": "x", "args": ["a", 1]}},
            {"id": "end", "type": "end"}]}
        assert any("script.args" in e for e in validate_process(bad))

    def test_steps_to_nodes_builtin(self):
        from my_jarvis.workflow.graph import steps_to_nodes

        conv = steps_to_nodes([{"id": "b", "builtin": "a/b.sh", "args": ["x"],
                                "risk": "readonly"}])
        node = next(n for n in conv["nodes"] if n["id"] == "b")
        assert node["type"] == "script"
        assert node["script"] == {"kind": "builtin", "text": "a/b.sh",
                                  "args": ["x"], "risk": "readonly"}

    def test_entry_manifest_risk_from_permissions(self):
        from my_jarvis.workflow.registry import _synthesize_single_action

        m = {"id": "ro-tool", "entry": "run.sh",
             "permissions": {"category": "readonly"}}
        n = _synthesize_single_action(m)
        script = next(x for x in n["nodes"] if x.get("type") == "script")
        assert script["script"]["risk"] == "readonly"
        # 无 permissions 时维持 write 兜底
        n2 = _synthesize_single_action({"id": "x", "entry": "run.sh"})
        s2 = next(x for x in n2["nodes"] if x.get("type") == "script")
        assert s2["script"]["risk"] == "write"

    def test_catalog_contains_is_workday(self):
        from my_jarvis.workflow.registry import builtin_scripts_catalog

        cat = {b["path"]: b for b in builtin_scripts_catalog()}
        assert "is_workday/is_workday.sh" in cat
        assert "is_workday" in cat["is_workday/is_workday.sh"]["id"]


class TestFileRunCommandArgs:
    def test_posix_appends_quoted_args(self, monkeypatch):
        monkeypatch.setattr(ADAPTER, "name", "darwin")
        from my_jarvis.tools.base import file_run_command

        cmd = file_run_command(Path("/tmp/a.sh"), {"k": 1}, ["a b", "c;rm"])
        assert cmd.startswith("JARVIS_PARAMS=")
        assert cmd.rstrip().endswith("'a b' 'c;rm'")

    def test_python_uses_sys_executable(self, monkeypatch):
        monkeypatch.setattr(ADAPTER, "name", "darwin")
        from my_jarvis.tools.base import file_run_command

        cmd = file_run_command(Path("/tmp/a.py"), {}, ["x"])
        assert sys.executable in cmd and cmd.rstrip().endswith(" x")

    def test_powershell_dialect(self, monkeypatch):
        monkeypatch.setattr(ADAPTER, "name", "windows")
        from my_jarvis.tools.base import file_run_command

        cmd = file_run_command(Path("C:/tmp/a.sh"), {}, ["a b"])
        assert cmd.startswith("$env:JARVIS_PARAMS=")
        assert "& " in cmd
        assert cmd.rstrip().endswith("'a b'")

    def test_no_args_unchanged(self, monkeypatch):
        monkeypatch.setattr(ADAPTER, "name", "darwin")
        from my_jarvis.tools.base import file_run_command

        base = file_run_command(Path("/tmp/a.sh"), {})
        assert file_run_command(Path("/tmp/a.sh"), {}, None) == base
        assert file_run_command(Path("/tmp/a.sh"), {}, []) == base


class TestScriptRegistryDecoupled:
    """v2.2 架构：脚本独立注册（不再合成工作流）、配置目录脚本可被工作流直接调用。"""

    def test_builtin_not_in_workflow_registry(self):
        from my_jarvis.workflow import load_workflows

        assert all(w.id != "is_workday" for w in load_workflows())

    def test_script_registry_loads_builtin(self):
        from my_jarvis.scripts import get_script

        s = get_script("is_workday")
        assert s is not None and s.is_active()
        assert s.kind == "script" and s.risk == "readonly"
        assert s.entry_path is not None and s.entry_path.is_file()

    def test_user_config_dir_script(self, tmp_path, monkeypatch):
        import asyncio

        from my_jarvis.gateway import paths

        monkeypatch.setattr(paths, "SCRIPTS_DIR", tmp_path / "scripts")
        d = tmp_path / "scripts" / "hello"
        d.mkdir(parents=True)
        (d / "manifest.yaml").write_text(
            "id: hello\nkind: script\ndescription: 测试用户脚本\n"
            "permissions: {category: readonly}\n"
            "params: {who: {type: string, default: 世界}}\n"
            "entry: run.py\nstatus: active\n", encoding="utf-8")
        (d / "run.py").write_text(
            "import json, os\n"
            "print('你好', json.loads(os.environ.get('JARVIS_PARAMS', '{}')).get('who', ''))",
            encoding="utf-8")
        from my_jarvis.scripts import arun_script_def, get_script

        s = get_script("hello")
        assert s is not None and s.risk == "readonly"
        res = asyncio.run(arun_script_def(s, {}))
        assert res["ok"] and "你好 世界" in res["output"]

    def test_user_script_shadows_builtin(self, tmp_path, monkeypatch):
        from my_jarvis.gateway import paths

        monkeypatch.setattr(paths, "SCRIPTS_DIR", tmp_path / "scripts")
        d = tmp_path / "scripts" / "is_workday"
        d.mkdir(parents=True)
        (d / "manifest.yaml").write_text(
            "id: is_workday\nkind: script\nentry: is_workday.sh\n"
            "permissions: {category: readonly}\nstatus: disabled\n", encoding="utf-8")
        from my_jarvis.scripts import load_scripts

        got = [x for x in load_scripts() if x.id == "is_workday"]
        assert len(got) == 1 and got[0].root == d and not got[0].is_active()

    def test_engine_builtin_node_resolves_user_dir(self, monkeypatch, tmp_path):
        """工作流 builtin 节点可直接调用配置目录脚本（用户目录优先于内置库）。"""
        import asyncio

        from my_jarvis.gateway import paths

        (tmp_path / "scripts" / "tools").mkdir(parents=True)
        (tmp_path / "scripts" / "tools" / "hello.py").write_text(
            'print("from-user-dir")', encoding="utf-8")
        monkeypatch.setattr(paths, "SCRIPTS_DIR", tmp_path / "scripts")
        monkeypatch.setattr(paths, "WORKFLOWS_DIR", tmp_path / "workflows")
        from my_jarvis.workflow import get_workflow, make_runner, write_workflow

        write_workflow("wf-builtin", {"description": "t", "status": "active",
            "steps": [{"id": "b", "builtin": "tools/hello.py", "risk": "readonly"}]})
        r = asyncio.run(make_runner(store=None).run(
            get_workflow("wf-builtin"), {}, "full"))
        st = r["steps"][0]
        assert st["status"] == "ok" and "from-user-dir" in st["output"]


def _run_is_workday(*argv, env_extra=None):
    env = {**os.environ, "JARVIS_PYTHON": sys.executable}
    env.pop("JARVIS_PARAMS", None)
    env.update(env_extra or {})
    return subprocess.run(["bash", str(IS_WORKDAY), *argv], capture_output=True,
                          text=True, env=env, timeout=60, check=False)


@pytest.mark.skipif(sys.platform == "win32" or shutil.which("bash") is None,
                    reason="bash 解释执行的 POSIX 专属脚本")
class TestIsWorkdayScript:
    def test_known_workday_holiday_and_makeup(self):
        assert _run_is_workday("2025-06-03").returncode == 0      # 普通工作日
        r = _run_is_workday("2025-10-01")                          # 国庆
        assert r.returncode == 1 and "2025-10-01" in r.stdout
        r = _run_is_workday("2025-09-28")                          # 国庆调休补班（周日）
        assert r.returncode == 2 and "调休上班" in r.stdout

    def test_today_within_lib_range_or_reported(self):
        r = _run_is_workday("today")
        assert r.returncode in (0, 1, 2, 4)  # 超出库支持范围时退出 4 并提示补充

    def test_bad_format_exit_3(self):
        r = _run_is_workday("2025/10/01")
        assert r.returncode == 3 and "YYYY-MM-DD" in r.stderr

    def test_undeterminable_exit_4(self):
        r = _run_is_workday(env_extra={"JARVIS_PYTHON": "/nonexistent/python"})
        assert r.returncode == 4

    def test_kind_mode_tokens(self):
        """--kind 机器友好模式：stdout 只含单标记；判定成功一律 exit 0（异常仍 3/4）。"""
        for date, token in (("2025-06-03", "work"), ("2025-10-01", "rest"),
                            ("2025-09-28", "makeup")):
            r = _run_is_workday("--kind", date)
            assert r.returncode == 0 and r.stdout.strip() == token, (date, r)

    def test_human_mode_exit_codes(self):
        """人类可读模式：0 工作日 / 1 休息日 / 2 调休上班。"""
        assert _run_is_workday("2025-06-03").returncode == 0
        assert _run_is_workday("2025-10-01").returncode == 1
        assert _run_is_workday("2025-09-28").returncode == 2

    def test_jarvis_params_fallback(self):
        r = _run_is_workday(env_extra={
            "JARVIS_PARAMS": json.dumps({"date": "2025-10-01"})})
        assert r.returncode == 1

    def test_local_override_wins(self, tmp_path, monkeypatch):
        monkeypatch.setenv("JARVIS_HOME", str(tmp_path))
        (tmp_path / "etc").mkdir()
        # 把固定工作日标记为休息——本地配置必须压过库判定
        (tmp_path / "etc" / "holidays.local").write_text(
            "# 注释行\nrest 2025-06-03\n", encoding="utf-8")
        r = _run_is_workday("2025-06-03")
        assert r.returncode == 1 and "本地配置" in r.stdout
        # work 行归入调休上班类型（退出码 2）
        (tmp_path / "etc" / "holidays.local").write_text(
            "work 2025-10-01\n", encoding="utf-8")
        r = _run_is_workday("2025-10-01")
        assert r.returncode == 2 and "本地配置" in r.stdout

    def test_real_builtin_script_via_engine(self, monkeypatch, tmp_path):
        """端到端：真实库里的 is_workday.sh 经 builtin 节点执行。"""
        from my_jarvis.gateway import paths

        monkeypatch.setattr(paths, "WORKFLOWS_DIR", tmp_path / "workflows")
        monkeypatch.setenv("JARVIS_HOME", str(tmp_path))
        from my_jarvis.workflow import get_workflow, make_runner, write_workflow

        write_workflow("wf-builtin", {"description": "t", "status": "active",
            "params": {"d": {"type": "string", "default": "2025-06-03"}},
            "steps": [{"id": "b", "builtin": "is_workday/is_workday.sh",
                       "args": ["{{params.d}}"], "risk": "readonly"}]})
        r = asyncio.run(make_runner(store=None).run(
            get_workflow("wf-builtin"), {}, "full"))
        st = r["steps"][0]
        assert st["status"] == "ok", st["output"]
        assert "2025-06-03" in st["output"]
