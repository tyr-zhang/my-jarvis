"""技能 / 工作流体系测试：注册器 / 执行器 / 运行历史 / API / 候选分流。"""
from __future__ import annotations

import asyncio
import importlib
import json
import shutil
import subprocess
from pathlib import Path

import permutil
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

    async def fake_run_agent(text, script_tools=None, session=None, workspace=None):
        return f"agent: {text}"

    monkeypatch.setattr(router_mod, "run_agent", fake_run_agent)
    import my_jarvis.agent.core as core_mod
    monkeypatch.setattr(core_mod, "run_agent", fake_run_agent)  # 工作流 agent 步骤走 core 引用
    # 工作流确认闸门：测试内立即超时（不等 10 分钟）
    import my_jarvis.tools.confirmbus as confirmbus

    async def fake_wait(action_id, timeout_min):
        return False
    monkeypatch.setattr(confirmbus, "wait_approved", fake_wait)
    from fastapi.testclient import TestClient
    with TestClient(app_mod.app) as c:
        yield c, app_mod


# ── 技能注册器 ──

class TestSkillRegistry:
    def test_parse_render_roundtrip(self):
        from my_jarvis.skills import parse_skill_md, render_skill_md
        text = "---\nname: foo\ndescription: 测试\nstatus: active\n---\n\n# 正文\n步骤一\n"
        fm, body = parse_skill_md(text)
        assert fm["name"] == "foo" and "正文" in body
        out = render_skill_md(fm, body)
        fm2, body2 = parse_skill_md(out)
        assert fm2 == fm and body2.strip() == body.strip()

    def test_builtin_minimize_reader_load_loads(self, tmp_path, monkeypatch):
        from my_jarvis.gateway import paths
        monkeypatch.setattr(paths, "SKILLS_DIR", tmp_path / "empty-user-skills")
        from my_jarvis.skills import (
            get_skill,
            read_skill_file,
            skill_prompt_section,
        )

        s = get_skill("minimize-reader-load")
        assert s is not None and s.is_active()
        assert s.root == Path(__file__).parent.parent / "skills" / "minimize-reader-load"
        assert "回复减负" in s.description
        assert "minimize-reader-load" in skill_prompt_section()
        assert any(
            Path(f).as_posix() == "references/response-patterns.md" for f in s.files
        )
        patterns = read_skill_file(
            "minimize-reader-load", "references/response-patterns.md"
        )
        assert patterns is not None and "简单问答" in patterns
        assert "结果汇报" in patterns

    def test_write_load_update_delete(self, tmp_path, monkeypatch):
        import my_jarvis.gateway.paths as paths
        monkeypatch.setattr(paths, "SKILLS_DIR", tmp_path / "skills")
        from my_jarvis.skills import (
            delete_skill_doc,
            get_skill,
            load_skills,
            update_skill_doc,
            validate_skill_doc,
            write_skill_doc,
        )
        errs = validate_skill_doc({"name": "Bad Name", "description": "", "body": ""})
        assert len(errs) == 3  # name/description/body
        write_skill_doc("daily-report", {
            "name": "daily-report", "description": "日报方法论",
            "body": "# 日报\n先收集再总结"})
        s = get_skill("daily-report")
        assert s is not None and s.kind == "skill" and s.is_active()
        assert "先收集再总结" in s.body
        assert "trigger_examples" not in s.manifest
        update_skill_doc("daily-report", {"body": "# v2\n新正文"})
        assert "新正文" in get_skill("daily-report").body
        assert delete_skill_doc("daily-report") is True
        assert "daily-report" not in [x.name for x in load_skills()]

    def test_legacy_triggers_are_ignored_and_dropped(self, tmp_path, monkeypatch):
        from my_jarvis.gateway import paths
        monkeypatch.setattr(paths, "SKILLS_DIR", tmp_path / "skills")
        from my_jarvis.skills import get_skill, parse_skill_md, update_skill_doc

        root = tmp_path / "skills" / "legacy-skill"
        root.mkdir(parents=True)
        md = root / "SKILL.md"
        md.write_text(
            "---\nname: legacy-skill\ndescription: 旧技能\n"
            "triggers:\n  - 旧触发词\nlicense: MIT\n---\n\n旧正文\n",
            encoding="utf-8",
        )
        s = get_skill("legacy-skill")
        assert s is not None and s.description == "旧技能"
        assert not hasattr(s, "triggers")

        update_skill_doc("legacy-skill", {"description": "新描述"})
        fm, body = parse_skill_md(md.read_text(encoding="utf-8"))
        assert fm["description"] == "新描述" and fm["license"] == "MIT"
        assert "triggers" not in fm and body.strip() == "旧正文"

    def test_skill_prompt_section_and_status(self, tmp_path, monkeypatch):
        import my_jarvis.gateway.paths as paths
        monkeypatch.setattr(paths, "SKILLS_DIR", tmp_path / "skills")
        from my_jarvis.skills import (
            load_skills,
            set_skill_status,
            skill_prompt_section,
            write_skill_doc,
        )
        assert "t-skill" not in skill_prompt_section()  # 初始无用户技能（随包技能已移除）
        write_skill_doc("t-skill", {"name": "t-skill", "description": "做某事", "body": "how"})
        assert "use_skill" in skill_prompt_section() and "t-skill" in skill_prompt_section()
        set_skill_status("t-skill", "disabled")
        assert "t-skill" not in skill_prompt_section()  # 禁用即不再注入
        assert any(x.status == "disabled" for x in load_skills())

    def test_skill_prompt_section_respects_skills_allowlist(self, tmp_path, monkeypatch):
        """skills=None = 全部 active；列表 = 按配置顺序过滤；缺失/停用剔除；空结果不注入。"""
        import my_jarvis.gateway.paths as paths
        monkeypatch.setattr(paths, "SKILLS_DIR", tmp_path / "skills")
        from my_jarvis.skills import (
            set_skill_status,
            skill_prompt_section,
            write_skill_doc,
        )
        write_skill_doc("a-skill", {"name": "a-skill", "description": "甲", "body": "x"})
        write_skill_doc("b-skill", {"name": "b-skill", "description": "乙", "body": "x"})
        write_skill_doc("c-skill", {"name": "c-skill", "description": "丙", "body": "x"})
        set_skill_status("c-skill", "disabled")

        full = skill_prompt_section()
        assert "a-skill" in full and "b-skill" in full and "c-skill" not in full
        # None = 全部（与历史行为一致）
        assert skill_prompt_section(skills=None) == full
        # 白名单按配置顺序；缺失与停用名剔除
        picked = skill_prompt_section(skills=["b-skill", "missing", "c-skill", "a-skill"])
        assert picked.index("b-skill") < picked.index("a-skill")
        assert "missing" not in picked and "c-skill" not in picked
        # 空清单 = 无技能，不注入空节
        assert skill_prompt_section(skills=[]) == ""
        assert skill_prompt_section(skills=["missing"]) == ""

    def test_read_skill_file_guard(self, tmp_path, monkeypatch):
        import my_jarvis.gateway.paths as paths
        monkeypatch.setattr(paths, "SKILLS_DIR", tmp_path / "skills")
        from my_jarvis.skills import read_skill_file, write_skill_doc
        write_skill_doc("t-files", {"name": "t-files", "description": "x", "body": "见附件"})
        (tmp_path / "skills/t-files/ref.md").write_text("参考资料")
        assert read_skill_file("t-files", "ref.md") == "参考资料"
        assert read_skill_file("t-files", "../../etc/passwd") is None  # 越界拒绝


# ── 工作流注册器 ──

class TestWorkflowRegistry:
    def test_validate_node_graph(self):
        from my_jarvis.workflow import validate_workflow
        ok = {"description": "x", "nodes": [
            {"id": "start", "type": "start", "next": "a"},
            {"id": "a", "type": "script", "next": "gw",
             "script": {"kind": "shell", "text": "ls", "risk": "readonly"}},
            {"id": "gw", "type": "exclusive", "transitions": [
                {"when": "{{steps.a.output}} == 1", "to": "b"},
                {"default": True, "to": "c"}]},
            {"id": "b", "type": "llm", "prompt": "总结", "next": "p"},
            {"id": "c", "type": "human", "summary": "批准？", "next": "p"},
            {"id": "p", "type": "parallel", "branches": ["d", "e"], "join": "join"},
            {"id": "d", "type": "skill", "skill": "docx", "next": "join"},
            {"id": "e", "type": "script", "next": "join",
             "script": {"kind": "entry", "text": "run.py"}},
            {"id": "join", "type": "end"}, {"id": "end", "type": "end"}]}
        assert validate_workflow(ok) == []
        bad = {"description": "x", "nodes": [
            {"id": "a", "type": "bogus"},
            {"id": "a", "type": "llm", "prompt": "x"},
            {"id": "s", "type": "script", "script": {"kind": "nope", "text": ""}},
            {"id": "x", "type": "exclusive", "transitions": [{"to": "missing"}]}]}
        errs = validate_workflow(bad)
        assert any("type 须为" in e for e in errs)
        assert any("重复" in e for e in errs)
        assert any("script.kind" in e for e in errs)
        assert any("不存在的节点" in e for e in errs)

    def test_validate_allowed_exit_codes(self):
        from my_jarvis.workflow import validate_workflow

        def spec(codes):
            return {"description": "x", "nodes": [
                {"id": "start", "type": "start", "next": "probe"},
                {"id": "probe", "type": "script", "next": "end", "script": {
                    "kind": "shell", "text": "exit 3", "risk": "readonly",
                    **({"allowed_exit_codes": codes} if codes is not None else {}),
                }},
                {"id": "end", "type": "end"},
            ]}

        assert validate_workflow(spec(None)) == []
        assert validate_workflow(spec([])) == []
        assert validate_workflow(spec([0, 3])) == []
        for bad in (True, 3, "3", ["3"], [-1], [256]):
            assert any("allowed_exit_codes" in err for err in validate_workflow(spec(bad)))

    def test_validate_legacy_steps(self):
        from my_jarvis.workflow import validate_workflow
        ok = {"description": "x", "steps": [
            {"id": "a", "inline": {"type": "shell", "script_text": "ls", "risk": "readonly"}},
            {"id": "b", "agent": "总结"}]}
        assert validate_workflow(ok) == []
        bad = {"description": "x", "steps": [{"id": "x", "use": "skill:foo"}]}
        assert any("未知步骤动作" in e for e in validate_workflow(bad))

    def test_validate_on_schedule_cron(self):
        from my_jarvis.workflow import validate_workflow
        assert validate_workflow({"description": "x", "steps": [
            {"id": "a", "agent": "x"}], "on": {"schedule": "bad-cron"}})
        assert validate_workflow({"description": "x", "steps": [
            {"id": "a", "agent": "x"}], "on": {"schedule": "0 8 * * *"},
            "on_failure": "bogus"})

    def test_write_load_update_delete(self, tmp_path, monkeypatch):
        import my_jarvis.gateway.paths as paths
        monkeypatch.setattr(paths, "WORKFLOWS_DIR", tmp_path / "workflows")
        from my_jarvis.workflow import (
            delete_workflow,
            get_workflow,
            load_workflows,
            rename_workflow,
            update_workflow,
            write_workflow,
        )
        write_workflow("wf-a", {"description": "A", "steps": [
            {"id": "s1", "agent": "hi"}], "on": {"schedule": "0 8 * * *"}})
        w = get_workflow("wf-a")
        assert w.kind == "workflow" and w.on["schedule"] == "0 8 * * *"
        assert w.on_failure == "abort"
        update_workflow("wf-a", {"on_failure": "continue"})
        assert get_workflow("wf-a").on_failure == "continue"
        # v2.2 起工作流不再持久化 trigger_examples（触发说法概念移除）
        write_workflow("wf-trig", {"description": "x", "steps": [{"id": "a", "agent": "hi"}],
                                   "trigger_examples": ["旧字段应被丢弃"]})
        assert "trigger_examples" not in get_workflow("wf-trig").manifest
        # 重命名：目录迁移 + manifest id 更新 + 旧 id 消失
        w2 = rename_workflow("wf-a", "wf-b")
        assert w2 is not None and w2.id == "wf-b"
        assert (tmp_path / "workflows" / "wf-b" / "manifest.yaml").is_file()
        assert get_workflow("wf-a") is None
        assert [x.id for x in load_workflows() if x.id == "wf-b"] == ["wf-b"]
        assert delete_workflow("wf-b") is True
        assert "wf-a" not in [w.id for w in load_workflows()]

    def test_rename_validation(self, tmp_path, monkeypatch):
        from my_jarvis.gateway import paths
        monkeypatch.setattr(paths, "WORKFLOWS_DIR", tmp_path / "workflows")
        monkeypatch.setattr(paths, "SKILLS_DIR", tmp_path / "skills")
        from my_jarvis.workflow import rename_workflow, write_workflow

        write_workflow("wf-a", {"description": "A", "steps": [{"id": "s1", "agent": "hi"}]})
        write_workflow("wf-b", {"description": "B", "steps": [{"id": "s1", "agent": "hi"}]})
        # 非法 id / 不存在 / 撞工作流 / 撞技能
        with pytest.raises(ValueError):
            rename_workflow("wf-a", "Bad_ID")
        assert rename_workflow("nope", "wf-x") is None
        with pytest.raises(ValueError):
            rename_workflow("wf-a", "wf-b")
        from my_jarvis.skills.registry import write_skill_doc
        write_skill_doc("t-skill", {"name": "t-skill", "description": "占位", "body": "hi"})
        with pytest.raises(ValueError):
            rename_workflow("wf-a", "t-skill")
        # 同名原样返回
        assert rename_workflow("wf-a", "wf-a").id == "wf-a"

    def test_export_all_and_subset(self, tmp_path, monkeypatch):
        import my_jarvis.workflow.registry as wfreg
        from my_jarvis.gateway import paths
        monkeypatch.setattr(paths, "WORKFLOWS_DIR", tmp_path / "workflows")
        # 扫描只看隔离的用户目录（排除包内置示例与 SCRIPTS_DIR 旧脚本）
        monkeypatch.setattr(wfreg, "_wf_source_dirs",
                            lambda: [paths.WORKFLOWS_DIR])
        from my_jarvis.workflow import export_workflows, write_workflow
        write_workflow("wf-a", {"description": "A",
                                "steps": [{"id": "s1", "agent": "hi"}],
                                "status": "active", "on": {"schedule": "0 8 * * *"}})
        write_workflow("wf-b", {"description": "B", "nodes": [
            {"id": "start", "type": "start", "next": "s"},
            {"id": "s", "type": "script", "next": "end",
             "script": {"kind": "shell", "text": "echo hi", "risk": "readonly"}},
            {"id": "end", "type": "end"}]})
        full = export_workflows()
        assert full["format"] == "jarvis-workflows" and full["version"] == 1
        assert full["exported_at"]
        assert {w["id"] for w in full["workflows"]} == {"wf-a", "wf-b"}
        a = next(w for w in full["workflows"] if w["id"] == "wf-a")
        assert a["on"]["schedule"] == "0 8 * * *" and a["status"] == "active"
        assert a["nodes"]            # 旧 steps 在加载时已规整为 nodes
        b = next(w for w in full["workflows"] if w["id"] == "wf-b")
        assert b["nodes"][1]["script"]["text"] == "echo hi"   # 脚本内联随节点走
        sub = export_workflows(["wf-b"])
        assert [w["id"] for w in sub["workflows"]] == ["wf-b"]
        assert export_workflows(["nope"])["workflows"] == []

    def test_import_roundtrip_and_modes(self, tmp_path, monkeypatch):
        import my_jarvis.workflow.registry as wfreg
        from my_jarvis.gateway import paths
        monkeypatch.setattr(paths, "WORKFLOWS_DIR", tmp_path / "workflows")
        monkeypatch.setattr(wfreg, "_wf_source_dirs",
                            lambda: [paths.WORKFLOWS_DIR])
        from my_jarvis.workflow import (
            export_workflows,
            get_workflow,
            import_workflows,
            write_workflow,
        )
        write_workflow("wf-a", {"description": "A",
                                "steps": [{"id": "s1", "agent": "hi"}],
                                "status": "active"})
        payload = export_workflows()["workflows"]
        # 换目录模拟目标机（write_workflow 与扫描都动态读 WORKFLOWS_DIR）
        monkeypatch.setattr(paths, "WORKFLOWS_DIR", tmp_path / "fresh")
        r = import_workflows(payload)
        assert r == {"created": ["wf-a"], "updated": [], "skipped": [], "failed": []}
        w = get_workflow("wf-a")
        assert w.description == "A" and w.is_active()
        assert [n["type"] for n in w.nodes] == ["start", "llm", "end"]
        payload[0]["description"] = "覆盖版"
        r = import_workflows(payload, mode="skip")
        assert r["skipped"] == ["wf-a"] and get_workflow("wf-a").description == "A"
        r = import_workflows(payload, mode="overwrite")
        assert r["updated"] == ["wf-a"]
        assert get_workflow("wf-a").description == "覆盖版"

    def test_import_bad_mode_and_invalid_items(self, tmp_path, monkeypatch):
        import my_jarvis.workflow.registry as wfreg
        from my_jarvis.gateway import paths
        monkeypatch.setattr(paths, "WORKFLOWS_DIR", tmp_path / "workflows")
        monkeypatch.setattr(wfreg, "_wf_source_dirs",
                            lambda: [paths.WORKFLOWS_DIR])
        from my_jarvis.skills import write_skill_doc
        from my_jarvis.workflow import import_workflows
        with pytest.raises(ValueError):
            import_workflows([], mode="nope")
        write_skill_doc("skill-x", {"name": "skill-x", "description": "占位技能",
                                    "body": "x"})
        r = import_workflows([
            "not-a-dict",
            {"id": "Bad_ID", "description": "坏 id",
             "steps": [{"id": "a", "agent": "x"}]},
            {"id": "no-nodes", "description": "没有节点"},
            {"id": "skill-x", "description": "与技能撞 id",
             "steps": [{"id": "a", "agent": "x"}]},
            {"id": "good-wf", "description": "好的",
             "steps": [{"id": "a", "agent": "x"}]},
            {"id": "bad-cron", "description": "坏 cron",
             "steps": [{"id": "a", "agent": "x"}], "on": {"schedule": "oops"}},
        ])
        assert r["created"] == ["good-wf"]
        assert {f["id"] for f in r["failed"]} == {
            "", "Bad_ID", "no-nodes", "skill-x", "bad-cron"}
        assert all(f["error"] for f in r["failed"])


# ── 工作流入口风险级 ──

class TestWorkflowEntryRisk:
    def test_risk_roundtrip_and_legacy_absence(self, tmp_path, monkeypatch):
        from my_jarvis.gateway import paths
        monkeypatch.setattr(paths, "WORKFLOWS_DIR", tmp_path / "workflows")
        from my_jarvis.workflow import get_workflow, update_workflow, write_workflow

        for risk in ("readonly", "write", "destructive", "network"):
            write_workflow(f"wf-{risk}", {
                "description": risk, "steps": [{"id": "a", "agent": "x"}], "risk": risk,
                "on": {"schedule": "0 8 * * *"}, "on_failure": "continue",
            })
            assert get_workflow(f"wf-{risk}").risk == risk
        update_workflow("wf-readonly", {"description": "updated", "risk": "destructive"})
        updated = get_workflow("wf-readonly")
        assert updated.risk == "destructive"
        assert updated.on["schedule"] == "0 8 * * *" and updated.on_failure == "continue"
        update_workflow("wf-readonly", {"description": "updated again"})
        assert get_workflow("wf-readonly").risk == "destructive"

        write_workflow("wf-legacy", {
            "description": "legacy", "steps": [{"id": "a", "agent": "x"}],
            "on": {"schedule": "0 9 * * *"}, "on_failure": "notify",
        })
        legacy = get_workflow("wf-legacy")
        assert legacy.risk == "" and "risk" not in legacy.manifest
        update_workflow("wf-legacy", {"description": "legacy updated"})
        legacy = get_workflow("wf-legacy")
        assert legacy.risk == "" and "risk" not in legacy.manifest
        assert legacy.on["schedule"] == "0 9 * * *" and legacy.on_failure == "notify"

    def test_risk_validation_and_entry_call(self, tmp_path, monkeypatch):
        from my_jarvis.gateway import paths
        monkeypatch.setattr(paths, "WORKFLOWS_DIR", tmp_path / "workflows")
        from my_jarvis.gateway.permission import PermissionEngine
        from my_jarvis.gateway.protocol import Entrance, RiskLevel
        from my_jarvis.workflow import get_workflow, validate_workflow, write_workflow
        from my_jarvis.workflow.runner import workflow_entry_call

        bad = validate_workflow({
            "description": "bad", "steps": [{"id": "a", "agent": "x"}], "risk": "bogus",
        })
        assert any("risk" in err for err in bad)
        write_workflow("wf-entry", {
            "description": "entry", "steps": [{"id": "a", "agent": "x"}], "risk": "network",
        })
        call = workflow_entry_call(get_workflow("wf-entry"))
        assert call["tool"] == "run_workflow" and call["kind"] == "workflow"
        assert call["script_id"] == call["workflow_id"] == "wf-entry"
        assert call["risk"] == "network"
        write_workflow("wf-legacy-entry", {
            "description": "legacy", "steps": [{"id": "a", "agent": "x"}],
        })
        legacy_call = workflow_entry_call(get_workflow("wf-legacy-entry"))
        assert legacy_call["kind"] == "script" and "risk" not in legacy_call
        engine = PermissionEngine(PERM_YAML, platform="darwin")
        assert engine.risk_of(call) == RiskLevel.network
        assert engine.risk_of(legacy_call) == RiskLevel.script
        assert engine.judge(call, Entrance.wecom).decision.value == "confirm"


class TestWorkflowRiskUI:
    def test_editor_replaces_legacy_controls_and_preserves_serialization(self):
        root = Path(__file__).parent.parent
        canvas = (root / "my_jarvis/webui/flowcanvas.js").read_text(encoding="utf-8")
        assert 'id="fv-onfail"' not in canvas
        assert 'id="fv-cron"' not in canvas
        for fragment in (
            'id="fv-risk"', 'id="fe-srisk"', 'risk: st.wf.risk || "write"',
            'on: st.wf.on || {}', 'on_failure: st.wf.on_failure || "abort"',
        ):
            assert fragment in canvas

        source = (root / "my_jarvis/webui/workflows.js").read_text(encoding="utf-8")
        card = source.split("function card(w){", 1)[1].split("function scriptCard", 1)[0]
        assert "on_failure" not in card and ".schedule" not in card
        assert "w.risk" in card
        assert 'risk:r.draft.risk||"write"' in source
        catalog = (root / "my_jarvis/webui/i18n.js").read_text(encoding="utf-8")
        key = "工作流风险级只控制入口；节点命令仍独立判定。"
        assert catalog.count(json.dumps(key, ensure_ascii=False)) == 2


# ── 执行器 ──

class _FakeStore:
    """Runner 测试用的轻量 store 桩（runs 记录 + pending 队列）。"""
    def __init__(self, tmp_path):
        from my_jarvis.gateway.store import Store
        self.store = Store(Path(tmp_path) / "t.db")

    def __getattr__(self, name):
        return getattr(self.store, name)


class TestRunner:
    def _wf(self, monkeypatch, tmp_path, steps, **kw):
        import my_jarvis.gateway.paths as paths
        monkeypatch.setattr(paths, "WORKFLOWS_DIR", tmp_path / "workflows")
        monkeypatch.setattr(paths, "SKILLS_DIR", tmp_path / "skills")
        from my_jarvis.workflow import write_workflow
        write_workflow("wf-test", {"description": "t", "steps": steps,
                                   "status": "active", **kw})
        from my_jarvis.workflow import get_workflow
        return get_workflow("wf-test")

    def test_linear_inline_and_template(self, monkeypatch, tmp_path):
        w = self._wf(monkeypatch, tmp_path, [
            {"id": "a", "inline": {"type": "shell", "script_text": "echo {{params.x}}",
                                   "risk": "readonly"}},
            {"id": "b", "inline": {"type": "shell", "script_text": "echo {{steps.a.output}}",
                                   "risk": "readonly"}}],
            params={"x": {"type": "string", "default": "hello"}})
        from my_jarvis.workflow import make_runner
        r = asyncio.run(make_runner(store=None).run(w, {}, "full"))
        assert r["status"] == "succeeded"
        outs = {s["id"]: s for s in r["steps"]}
        assert outs["a"]["status"] == "ok"
        # 步骤 a 输出注入到 b（stdout 逐行可见）

    def test_dry_skips_write_and_agent(self, monkeypatch, tmp_path):
        w = self._wf(monkeypatch, tmp_path, [
            {"id": "ro", "inline": {"type": "shell", "script_text": "echo ok",
                                    "risk": "readonly"}},
            {"id": "wr", "inline": {"type": "shell", "script_text": "touch /tmp/x",
                                    "risk": "write"}},
            {"id": "ag", "agent": "总结"}])
        from my_jarvis.workflow import make_runner
        r = asyncio.run(make_runner(store=None).run(w, {}, "dry"))
        st = {s["id"]: s["status"] for s in r["steps"]}
        assert st["ro"] == "ok" and st["wr"] == "skipped" and st["ag"] == "skipped"

    def test_failure_abort(self, monkeypatch, tmp_path):
        w = self._wf(monkeypatch, tmp_path, [
            {"id": "bad", "inline": {"type": "shell", "script_text": "false",
                                     "risk": "readonly"}},
            {"id": "after", "inline": {"type": "shell", "script_text": "echo never",
                                       "risk": "readonly"}}],
            on_failure="abort")
        from my_jarvis.workflow import make_runner
        r = asyncio.run(make_runner(store=None).run(w, {}, "full"))
        assert r["status"] == "failed"
        ids = [s["id"] for s in r["steps"]]
        assert "after" not in ids  # 中止：后续步骤不执行

    def test_failure_continue(self, monkeypatch, tmp_path):
        w = self._wf(monkeypatch, tmp_path, [
            {"id": "bad", "inline": {"type": "shell", "script_text": "false",
                                     "risk": "readonly"}},
            {"id": "after", "inline": {"type": "shell", "script_text": "echo yes",
                                       "risk": "readonly"}}],
            on_failure="continue")
        from my_jarvis.workflow import make_runner
        r = asyncio.run(make_runner(store=None).run(w, {}, "full"))
        assert r["status"] == "completed_with_errors"
        assert any(s["id"] == "after" and s["status"] == "ok" for s in r["steps"])

    def test_allowed_exit_code_is_data_and_drives_branch(self, monkeypatch, tmp_path):
        from my_jarvis.gateway import paths
        monkeypatch.setattr(paths, "WORKFLOWS_DIR", tmp_path / "workflows")
        from my_jarvis.workflow import get_workflow, make_runner, write_workflow

        nodes = [
            {"id": "start", "type": "start", "next": "probe"},
            {"id": "probe", "type": "script", "next": "gate", "script": {
                "kind": "entry", "text": "probe.sh", "risk": "readonly",
                "allowed_exit_codes": [3],
            }},
            {"id": "gate", "type": "exclusive", "transitions": [
                {"when": "{{steps.probe.exit_code}} == 3", "to": "after"},
                {"default": True, "to": "skipped"},
            ]},
            {"id": "after", "type": "script", "next": "end", "script": {
                "kind": "shell", "text": "echo allowed", "risk": "readonly",
            }},
            {"id": "skipped", "type": "script", "next": "end", "script": {
                "kind": "shell", "text": "echo wrong", "risk": "readonly",
            }},
            {"id": "end", "type": "end"},
        ]
        entry = paths.WORKFLOWS_DIR / "wf-exit" / "probe.sh"
        entry.parent.mkdir(parents=True, exist_ok=True)
        entry.write_text("#!/usr/bin/env bash\necho business\nexit 3\n", encoding="utf-8")
        write_workflow("wf-exit", {"description": "exit", "status": "active", "nodes": nodes})
        r = asyncio.run(make_runner(store=None).run(get_workflow("wf-exit"), {}, "full"))
        assert r["status"] == "succeeded"
        step_ids = [s["id"] for s in r["steps"]]
        assert "after" in step_ids and "skipped" not in step_ids
        probe = next(s for s in r["steps"] if s["id"] == "probe")
        assert probe["status"] == "ok" and "business" in probe["output"]

        nodes[1]["script"].pop("allowed_exit_codes")
        write_workflow("wf-exit", {"description": "exit", "status": "active", "nodes": nodes,
                                   "version": 2})
        r2 = asyncio.run(make_runner(store=None).run(get_workflow("wf-exit"), {}, "full"))
        assert r2["status"] == "failed"
        assert "after" not in [s["id"] for s in r2["steps"]]

    def test_if_branch(self, monkeypatch, tmp_path):
        w = self._wf(monkeypath := monkeypatch, tmp_path, [
            {"id": "gate", "if": "{{params.n}} < 10",
             "then": [{"id": "small", "inline": {"type": "shell", "script_text": "echo small",
                                                 "risk": "readonly"}}],
             "else": [{"id": "big", "inline": {"type": "shell", "script_text": "echo big",
                                               "risk": "readonly"}}]}],
            params={"n": {"type": "integer", "default": 5}})
        from my_jarvis.workflow import make_runner
        r = asyncio.run(make_runner(store=None).run(w, {}, "full"))
        ids = {s["id"] for s in r["steps"]}
        assert "small" in ids and "big" not in ids
        # else 分支
        r2 = asyncio.run(make_runner(store=None).run(w, {"n": 50}, "full"))
        ids2 = {s["id"] for s in r2["steps"]}
        assert "big" in ids2 and "small" not in ids2

    def test_parallel(self, monkeypatch, tmp_path):
        w = self._wf(monkeypatch, tmp_path, [
            {"id": "grp", "parallel": [
                {"id": "p1", "inline": {"type": "shell", "script_text": "echo p1",
                                        "risk": "readonly"}},
                {"id": "p2", "inline": {"type": "shell", "script_text": "echo p2",
                                        "risk": "readonly"}}]}])
        from my_jarvis.workflow import make_runner
        r = asyncio.run(make_runner(store=None).run(w, {}, "full"))
        ids = {s["id"] for s in r["steps"]}
        assert {"grp", "p1", "p2"} <= ids and r["status"] == "succeeded"

    def test_agent_step_full(self, monkeypatch, tmp_path):
        w = self._wf(monkeypatch, tmp_path, [
            {"id": "think", "agent": "说你好", "output": "msg"}])
        import my_jarvis.workflow.runner as runner_mod
        async def fake_run_agent(text, script_tools=None, session=None, workspace=None):
            return "你好，agent"
        monkeypatch.setattr("my_jarvis.agent.core.run_agent", fake_run_agent)
        from my_jarvis.workflow import make_runner
        r = asyncio.run(make_runner(store=None).run(w, {}, "full"))
        st = {s["id"]: s for s in r["steps"]}
        assert st["think"]["status"] == "ok" and "你好" in st["think"]["output"]

    def test_confirm_gate_timeout(self, monkeypatch, tmp_path):
        w = self._wf(monkeypath := monkeypatch, tmp_path, [
            {"id": "gate", "confirm": "批准？"},
            {"id": "after", "inline": {"type": "shell", "script_text": "echo after",
                                       "risk": "readonly"}}])
        from my_jarvis.workflow import make_runner
        # send=None → 无通道 → 闸门立即失败 → abort
        r = asyncio.run(make_runner(store=None).run(w, {}, "full"))
        assert r["status"] == "failed"
        gate = {s["id"]: s for s in r["steps"]}["gate"]
        assert gate["status"] == "failed"

    def test_entry_step_legacy_file(self, monkeypatch, tmp_path):
        import my_jarvis.gateway.paths as paths
        monkeypatch.setattr(paths, "WORKFLOWS_DIR", tmp_path / "wfs")
        from my_jarvis.workflow import get_workflow, make_runner, write_workflow
        write_workflow("wf-entry", {"description": "x", "status": "active",
            "params": {"k": {"type": "string"}}, "steps": [{"id": "main", "entry": "run.py"}]})
        d = tmp_path / "wfs/wf-entry"
        d.mkdir(parents=True, exist_ok=True)
        (d / "run.py").write_text(
            "import os,json\nprint(json.loads(os.environ.get('JARVIS_PARAMS','{}')).get('k','none'))")
        # entry 文件型脚本无法按内容分类，按声明的 write 级过权限引擎——需要权限上下文
        from my_jarvis.gateway.permission import PermissionEngine
        from my_jarvis.gateway.store import Store
        store = Store(tmp_path / "entry.db")
        r = asyncio.run(make_runner(store=store, engine=PermissionEngine(PERM_YAML)).run(
            get_workflow("wf-entry"), {"k": "v"}, "full"))
        st = {s["id"]: s for s in r["steps"]}
        assert st["main"]["status"] == "ok" and "v" in st["main"]["output"]
        # entry 路径不得越出流程目录（text 经 {{params.x}} 渲染，来自调用方）
        write_workflow("wf-escape", {"description": "x", "status": "active",
            "steps": [{"id": "main", "entry": "{{params.k}}"}]})
        r = asyncio.run(make_runner(store=store, engine=PermissionEngine(PERM_YAML)).run(
            get_workflow("wf-escape"), {"k": "../../outside.py"}, "full"))
        assert r["steps"][0]["status"] == "failed" and "不在流程目录" in r["steps"][0]["output"]

    def test_script_nodes_are_guarded_and_audited(self, monkeypatch, tmp_path):
        """script 节点各自过权限引擎并留审计行；声明不得低于内容等级。"""
        from my_jarvis.gateway.permission import PermissionEngine
        from my_jarvis.gateway.store import Store
        from my_jarvis.workflow import make_runner
        store = Store(tmp_path / "guard.db")
        engine = PermissionEngine(permutil.no_trust(tmp_path))
        w = self._wf(monkeypatch, tmp_path, [
            {"id": "a", "inline": {"type": "shell", "script_text": "echo hi",
                                   "risk": "readonly"}},
            {"id": "b", "inline": {"type": "shell", "script_text": "sudo ls",
                                   "risk": "readonly"}}],      # 自报 readonly，内容是 sudo
            params={"x": {"type": "integer", "default": 1}})
        r = asyncio.run(make_runner(store=store, engine=engine).run(w, {}, "full"))
        st = {s["id"]: s for s in r["steps"]}
        assert st["a"]["status"] == "ok"
        assert st["b"]["status"] == "failed" and "权限系统拒绝" in st["b"]["output"]
        rows = store.conn.execute("SELECT * FROM audit_log WHERE tool_name='workflow_script'").fetchall()
        assert [r["decision"] for r in rows] == ["allow", "confirm"]
        # 没有权限上下文时只放行内容可核验为只读的脚本
        r = asyncio.run(make_runner(store=None).run(w, {}, "full"))
        assert r["steps"][0]["status"] == "ok" and r["steps"][1]["status"] == "failed"
        # 参数会被插进脚本文本：类型不合法就不执行
        r = asyncio.run(make_runner(store=store, engine=engine).run(
            w, {"x": "1; rm -rf /"}, "full"))
        assert "参数不合法" in r["error"]
        # 模板渲染不二次展开参数值
        from my_jarvis.workflow.engine import render
        out = render("echo {{params.v}}", {"params.v": "{{steps.x.output}}", "steps.x.output": "PWN"})
        assert out == "echo {{steps.x.output}}"

    def test_runs_recorded(self, monkeypatch, tmp_path):
        import my_jarvis.gateway.paths as paths
        monkeypatch.setattr(paths, "WORKFLOWS_DIR", tmp_path / "wfs")
        from my_jarvis.gateway.store import Store
        from my_jarvis.workflow import get_workflow, make_runner, write_workflow
        write_workflow("wf-rec", {"description": "x", "status": "active", "steps": [
            {"id": "a", "inline": {"type": "shell", "script_text": "echo hi",
                                   "risk": "readonly"}}]})
        store = Store(tmp_path / "s.db")
        r = asyncio.run(make_runner(store=store).run(
            get_workflow("wf-rec"), {}, "full"))
        assert r["run_id"]
        rows = store.list_runs("wf-rec")
        assert len(rows) == 1 and rows[0]["status"] == "succeeded"
        got = store.get_run(r["run_id"])
        assert got["steps_json"][0]["id"] == "a"


# ── WebUI 工作流搜索 ──

class TestWorkflowWebUISearch:
    def test_match_behavior_in_real_javascript(self):
        """直接执行真实 JS：ID/描述、中文、大小写、空查询与字面值语义。"""
        node = shutil.which("node")
        if node is None:
            pytest.skip("Node.js 不可用，跳过 WebUI JavaScript 行为测试")
        script = Path(__file__).parent.parent / "my_jarvis/webui/workflows.js"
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
  return vm.runInContext("workflowMatches(item, query)", context);
}
const item = {
  id: "Daily-Report",
  description: "每天生成项目[日报]",
  nodes: [{id: "not-searchable"}],
  script_text: "also-not-searchable"
};
assert.strictEqual(matches(item, "daily-report"), true);
assert.strictEqual(matches(item, "项目[日报]"), true);
assert.strictEqual(matches(item, "  日报  "), true);
assert.strictEqual(matches(item, ""), true);
assert.strictEqual(matches(item, "   "), true);
assert.strictEqual(matches(item, "不存在"), false);
assert.strictEqual(matches(item, "not-searchable"), false);
assert.strictEqual(matches(item, "also-not-searchable"), false);
assert.strictEqual(matches({id: null, description: null}, "x"), false);
assert.strictEqual(matches({id: null, description: null}, ""), true);
assert.strictEqual(matches({id: "abc", description: "x"}, "."), false);
"""
        result = subprocess.run(
            [node, "-e", harness, str(script)],
            capture_output=True, text=True, encoding="utf-8", timeout=10, check=False,
        )
        assert result.returncode == 0, result.stdout + result.stderr

    def test_search_is_wired_to_cached_list_and_translated(self):
        """搜索必须接入缓存渲染、IME 与双语文案，而非孤立的匹配函数。"""
        root = Path(__file__).parent.parent
        source = (root / "my_jarvis/webui/workflows.js").read_text(encoding="utf-8")
        for fragment in (
            'id="wf-search"', 'id="wf-count"', "function workflowMatches(",
            "function renderList()", "workflowMatches(w,kw)",
            'items=await api("GET","/api/workflows")',
            'addEventListener("compositionstart"', 'addEventListener("compositionend"',
            "isComposing", 'el.querySelector("#wf-search").oninput',
            't("(无匹配工作流——调整搜索或过滤条件)")',
        ):
            assert fragment in source
        catalog = (root / "my_jarvis/webui/i18n.js").read_text(encoding="utf-8")
        for key in ("搜索（ID/描述）", "(无匹配工作流——调整搜索或过滤条件)"):
            assert catalog.count(json.dumps(key, ensure_ascii=False)) == 2


class TestWorkflowScriptInspector:
    def test_script_inspector_exposes_args_and_exit_codes(self):
        root = Path(__file__).parent.parent
        source = (root / "my_jarvis/webui/flowcanvas.js").read_text(encoding="utf-8")
        for fragment in (
            '"playwright"', '"entry"', '"builtin"', '"network"',
            'id="fe-sargs"', 'id="fe-sexit"',
            "function feParseLines(", "function feParseExitCodes(",
            "n.script.args = feParseLines(this.value)",
            "n.script.allowed_exit_codes = codes",
            "renderInspector()",
        ):
            assert fragment in source, fragment
        catalog = (root / "my_jarvis/webui/i18n.js").read_text(encoding="utf-8")
        for key in (
            "脚本路径（builtin / entry）",
            "脚本参数（每行一个）",
            "允许的业务退出码（逗号分隔，留空表示非零即失败）",
            "退出码须为 0-255 的整数，逗号分隔",
        ):
            assert catalog.count(json.dumps(key, ensure_ascii=False)) == 2, key


# ── API ──

class TestSkillAPI:
    def test_crud_doc_form(self, client):
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        body = {"name": "echo-guide", "description": "回显方法论",
                "body": "# 回显\n1. 确认内容\n2. echo"}
        r = c.post("/api/skills", headers=h, json=body)
        assert r.status_code == 200, r.text
        got = c.get("/api/skills/echo-guide", headers=h).json()
        assert "回显" in got["body"] and got["status"] == "active"
        assert "triggers" not in got
        # 非法结构 / 重名
        assert c.post("/api/skills", headers=h, json={"name": "bad name",
                      "description": "", "body": ""}).status_code == 400
        assert c.post("/api/skills", headers=h, json=body).status_code == 409
        # 更新 + 禁用 + 删除
        body2 = dict(body); body2["body"] = "# v2\n新步骤"
        assert c.put("/api/skills/echo-guide", headers=h, json=body2).status_code == 200
        assert c.post("/api/skills/echo-guide/status", headers=h,
                      json={"status": "disabled"}).status_code == 200
        assert c.delete("/api/skills/echo-guide", headers=h).status_code == 200
        assert c.get("/api/skills/echo-guide", headers=h).status_code == 404

    def test_created_skill_visible(self, client):
        """随包内置技能已移除（精选技能走市场预装）：列表可见性以创建的技能验证。"""
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        body = {"name": "visible-skill", "description": "可见性验证", "body": "# v\n步骤"}
        assert c.post("/api/skills", headers=h, json=body).status_code == 200
        skills = c.get("/api/skills", headers=h).json()
        hit = next(s for s in skills if s["name"] == "visible-skill")
        assert hit["source"] == "user" and hit["market_source"] == ""


class TestWorkflowAPI:
    def test_crud_run_and_history(self, client):
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        body = {"description": "巡检工作流",
                "params": {"n": {"type": "integer", "default": 3}},
                "steps": [
                    {"id": "disk", "inline": {"type": "shell", "script_text": "echo {{params.n}}",
                                              "risk": "readonly"}},
                    {"id": "gate", "confirm": "推送？"},
                    {"id": "ag", "agent": "总结"}]}
        r = c.post("/api/workflows", headers=h, json=body)
        assert r.status_code == 200, r.text
        wid = r.json()["id"]
        # 非法步骤结构
        assert c.post("/api/workflows", headers=h, json={
            "description": "坏", "steps": [{"id": "x", "use": "bogus"}]}).status_code == 400
        got = c.get(f"/api/workflows/{wid}", headers=h).json()
        assert got["kind"] == "workflow"
        task_nodes = [n for n in got["nodes"] if n["type"] in ("script", "human", "llm")]
        assert len(task_nodes) == 3
        # dry：readonly 实跑，confirm/agent 跳过，入 runs 历史
        r = c.post(f"/api/workflows/{wid}/run", headers=h,
                   json={"params": {}, "mode": "dry"})
        assert r.status_code == 200
        rec = r.json()
        st = {s["id"]: s["status"] for s in rec["steps"]}
        assert st["disk"] == "ok" and st["gate"] == "skipped" and st["ag"] == "skipped"
        runs = c.get(f"/api/workflows/{wid}/runs", headers=h).json()
        assert len(runs) == 1 and runs[0]["status"] == "succeeded"
        detail = c.get(f"/api/runs/{rec['run_id']}", headers=h).json()
        assert detail["steps_json"][0]["id"] == "disk"
        # candidate 不允许 full
        rec2 = c.post(f"/api/workflows/{wid}/run", headers=h,
                      json={"mode": "full"}).json()
        assert rec2.get("error")
        # 转正 → full 可跑（agent 步骤走 fake_run_agent；gate 无人批准 → abort）
        c.post(f"/api/workflows/{wid}/status", headers=h, json={"status": "active"})
        rec3 = c.post(f"/api/workflows/{wid}/run", headers=h,
                      json={"mode": "full"}).json()
        st3 = {s["id"]: s["status"] for s in rec3["steps"]}
        assert st3["disk"] == "ok" and st3["gate"] == "failed"
        assert rec3["status"] == "failed" and "ag" not in st3  # abort：后续不执行
        # 更新 on_failure=continue 后 gate 失败但整体完成（ag 会执行）
        body["on_failure"] = "continue"
        c.put(f"/api/workflows/{wid}", headers=h, json=body)
        rec4 = c.post(f"/api/workflows/{wid}/run", headers=h,
                      json={"mode": "full"}).json()
        st4 = {s["id"]: s["status"] for s in rec4["steps"]}
        assert st4["ag"] == "ok" and rec4["status"] == "completed_with_errors"
        assert c.delete(f"/api/workflows/{wid}", headers=h).status_code == 200

    def test_risk_default_update_and_full_entry_guard(self, client):
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        body = {
            "description": "入口风险测试",
            "steps": [{"id": "a", "inline": {
                "type": "shell", "script_text": "echo entry-ok", "risk": "readonly"}}],
            "on": {"schedule": "0 8 * * *"}, "on_failure": "notify",
        }
        response = c.post("/api/workflows", headers=h, json=body)
        assert response.status_code == 200, response.text
        wid = response.json()["id"]
        got = c.get(f"/api/workflows/{wid}", headers=h).json()
        assert got["risk"] == "write"
        assert c.put(f"/api/workflows/{wid}", headers=h, json=body).status_code == 200
        got = c.get(f"/api/workflows/{wid}", headers=h).json()
        assert got["risk"] == "write" and got["on_failure"] == "notify"
        assert got["on"]["schedule"] == "0 8 * * *"
        c.post(f"/api/workflows/{wid}/status", headers=h, json={"status": "active"})
        record = c.post(f"/api/workflows/{wid}/run", headers=h,
                        json={"mode": "full"}).json()
        assert record.get("status") == "succeeded", record
        row = app_mod.store.conn.execute(
            "SELECT tool_name, decision, matched_rule FROM audit_log"
            " WHERE tool_name='run_workflow' ORDER BY id DESC LIMIT 1").fetchone()
        assert row["tool_name"] == "run_workflow" and row["decision"] == "allow"
        assert row["matched_rule"].startswith("trust:")

        destructive = {
            "id": "wf-destructive-entry", "description": "破坏性入口",
            "risk": "destructive",
            "steps": [{"id": "a", "inline": {
                "type": "shell", "script_text": "echo must-not-run", "risk": "readonly"}}],
        }
        assert c.post("/api/workflows", headers=h, json=destructive).status_code == 200
        c.post("/api/workflows/wf-destructive-entry/status", headers=h,
               json={"status": "active"})
        rejected = c.post("/api/workflows/wf-destructive-entry/run", headers=h,
                          json={"mode": "full"}).json()
        assert "权限" in rejected.get("error", "")
        assert c.get("/api/workflows/wf-destructive-entry/runs", headers=h).json() == []
        row = app_mod.store.conn.execute(
            "SELECT decision FROM audit_log WHERE tool_name='run_workflow'"
            " ORDER BY id DESC LIMIT 1").fetchone()
        assert row["decision"] == "confirm"

    def test_legacy_full_run_keeps_unguarded_entry(self, client):
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        from my_jarvis.workflow import write_workflow
        write_workflow("wf-legacy-http", {
            "description": "旧入口", "status": "active",
            "steps": [{"id": "a", "inline": {
                "type": "shell", "script_text": "echo legacy-ok", "risk": "readonly"}}],
        })
        record = c.post("/api/workflows/wf-legacy-http/run", headers=h,
                        json={"mode": "full"}).json()
        assert record["status"] == "succeeded"
        row = app_mod.store.conn.execute(
            "SELECT decision, matched_rule FROM audit_log"
            " WHERE tool_name='run_workflow' ORDER BY id DESC LIMIT 1").fetchone()
        assert row["decision"] == "allow" and row["matched_rule"] == "workflow"

    def test_agent_launch_uses_workflow_entry_risk(self, client):
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        body = {
            "id": "wf-agent-entry", "description": "agent 入口",
            "risk": "destructive",
            "steps": [{"id": "a", "inline": {
                "type": "shell", "script_text": "echo must-not-run", "risk": "readonly"}}],
        }
        assert c.post("/api/workflows", headers=h, json=body).status_code == 200
        c.post("/api/workflows/wf-agent-entry/status", headers=h, json={"status": "active"})
        from agents.tool_context import ToolContext as AgentsToolContext

        from my_jarvis.gateway.protocol import Entrance
        from my_jarvis.scripts.registry import build_script_tools
        from my_jarvis.tools.context import CURRENT_CTX, ToolContext
        from my_jarvis.workflow import get_workflow

        async def send(message):
            return None

        ctx = ToolContext(
            entrance=Entrance.web, session_id="workflow-entry-test",
            engine=app_mod.engine, store=app_mod.store, send=send,
            confirm_timeout_min=1,
        )
        token = CURRENT_CTX.set(ctx)
        try:
            tool = build_script_tools([], [get_workflow("wf-agent-entry")])[0]
            payload = json.dumps({"script_id": "wf-agent-entry", "params_json": "{}"})
            sdk_context = AgentsToolContext(
                context=None, tool_name="run_script", tool_call_id="call-entry",
                tool_arguments=payload,
            )
            output = asyncio.run(tool.on_invoke_tool(sdk_context, payload))
        finally:
            CURRENT_CTX.reset(token)
        assert "权限系统拒绝" in output
        row = app_mod.store.conn.execute(
            "SELECT tool_name, decision FROM audit_log"
            " WHERE session_id='workflow-entry-test' ORDER BY id DESC LIMIT 1").fetchone()
        assert row["tool_name"] == "run_workflow" and row["decision"] == "confirm"

    def test_rename_endpoint(self, client):
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        body = {"description": "重命名测试",
                "steps": [{"id": "a", "inline": {"type": "shell", "script_text": "echo hi",
                                                 "risk": "readonly"}}]}
        r = c.post("/api/workflows", headers=h, json=body)
        wid = r.json()["id"]
        # 成功：旧 id 404、新 id 可取、审计留痕的描述不变
        r = c.post(f"/api/workflows/{wid}/rename", headers=h, json={"new_id": "renamed-wf"})
        assert r.status_code == 200 and r.json()["id"] == "renamed-wf"
        assert c.get(f"/api/workflows/{wid}", headers=h).status_code == 404
        got = c.get("/api/workflows/renamed-wf", headers=h).json()
        assert got["description"] == "重命名测试" and got["status"] == "candidate"
        # 校验失败 / 撞名 / 不存在
        assert c.post("/api/workflows/renamed-wf/rename", headers=h,
                      json={"new_id": "Bad_ID"}).status_code == 400
        r2 = c.post("/api/workflows", headers=h, json=body)
        other = r2.json()["id"]  # _new_flow_id 恒带随机后缀
        assert c.post("/api/workflows/renamed-wf/rename", headers=h,
                      json={"new_id": other}).status_code == 400
        assert c.post("/api/workflows/nope/rename", headers=h,
                      json={"new_id": "wf-x"}).status_code == 404

    def test_trigger_schedule(self, client):
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        r = c.post("/api/workflows", headers=h, json={
            "description": "定时巡检", "steps": [{"id": "a", "agent": "x"}],
            "on": {"schedule": "0 8 * * *"}})
        wid = r.json()["id"]
        c.post(f"/api/workflows/{wid}/status", headers=h, json={"status": "active"})
        app_mod.scheduler.sync_workflow_triggers()
        items = c.get("/api/schedules", headers=h).json()["items"]
        wf_job = next(s for s in items if s["id"] == f"wf:{wid}")
        assert wf_job["target"] == f"workflow:{wid}" and wf_job["next_run_at"]
        # wf: 任务受保护
        assert c.delete(f"/api/schedules/wf:{wid}", headers=h).status_code == 400
        # 禁用工作流 → 触发器移除
        c.post(f"/api/workflows/{wid}/status", headers=h, json={"status": "disabled"})
        app_mod.scheduler.sync_workflow_triggers()
        items = c.get("/api/schedules", headers=h).json()["items"]
        assert not any(s["id"] == f"wf:{wid}" for s in items)

    def test_export_import_endpoints(self, client):
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        assert c.post("/api/workflows", headers=h,
                      json={"id": "exp-wf", "description": "导出我",
                            "steps": [{"id": "a", "agent": "hi"}]}).status_code == 200
        # 指定导出 / 未命中为空
        full = c.post("/api/workflows/export", headers=h,
                      json={"ids": ["exp-wf"]}).json()
        assert full["format"] == "jarvis-workflows"
        assert [w["id"] for w in full["workflows"]] == ["exp-wf"]
        assert full["workflows"][0]["description"] == "导出我"
        assert c.post("/api/workflows/export", headers=h,
                      json={"ids": ["nope"]}).json()["workflows"] == []
        # 导入：skip 跳过已存在 → overwrite 覆盖
        r = c.post("/api/workflows/import", headers=h,
                   json={"workflows": full["workflows"]}).json()
        assert r["skipped"] == ["exp-wf"] and not r["created"]
        full["workflows"][0]["description"] = "接口覆盖"
        r = c.post("/api/workflows/import", headers=h,
                   json={"workflows": full["workflows"], "mode": "overwrite"}).json()
        assert r["updated"] == ["exp-wf"]
        got = c.get("/api/workflows/exp-wf", headers=h).json()
        assert got["description"] == "接口覆盖" and got["source"] == "user"
        # 非法 mode → 400；坏条目逐条报失败不阻断
        assert c.post("/api/workflows/import", headers=h,
                      json={"workflows": [], "mode": "zzz"}).status_code == 400
        r = c.post("/api/workflows/import", headers=h, json={"workflows": [
            {"id": "Bad!", "description": "x", "steps": [{"id": "a", "agent": "x"}]},
            {"id": "ok-wf", "description": "好的",
             "steps": [{"id": "a", "agent": "x"}]}]}).json()
        assert r["created"] == ["ok-wf"] and len(r["failed"]) == 1


class TestCandidates:
    def test_capture_steps(self, client):
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        app_mod.store.create_workspace("capture", ws_id="sess-cap")
        for cmd, code in (("echo a", 0), ("echo b", 0), ("false", 1), ("echo old", None)):
            app_mod.store.audit("web", "sess-cap", "run_command", {"command": cmd}, "allow",
                                "category:readonly", exit_code=code)
        r = c.post("/api/candidates/from-session", headers=h, json={"session_id": "sess-cap"})
        assert r.status_code == 200
        cand = r.json()["candidate"]
        assert len(cand["steps_json"]) == 2

    def test_capture_promote_becomes_workflow(self, client):
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        app_mod.store.create_workspace("capture 2", ws_id="sess-cap2")
        app_mod.store.audit("web", "sess-cap2", "run_command", {"command": "echo x"}, "allow",
                            "category:readonly", exit_code=0)
        app_mod.store.audit("web", "sess-cap2", "run_command", {"command": "echo y"}, "allow",
                            "category:readonly", exit_code=0)
        cand = c.post("/api/candidates/from-session", headers=h,
                      json={"session_id": "sess-cap2"}).json()["candidate"]
        r = c.post(f"/api/candidates/{cand['id']}/promote", headers=h)
        assert r.status_code == 200
        d = r.json()
        assert d["kind"] == "workflow"
        got = c.get(f"/api/workflows/{d['script_id']}", headers=h).json()
        scripts = [n for n in got["nodes"] if n["type"] == "script"]
        assert len(scripts) == 2
        assert scripts[0]["script"]["text"] == "echo x"


class TestExecGuardedBackfill:
    async def test_result_backfilled(self, tmp_path):
        from my_jarvis.gateway.permission import PermissionEngine
        from my_jarvis.gateway.protocol import Entrance
        from my_jarvis.gateway.store import Store
        from my_jarvis.tools.base import ExecSpec
        from my_jarvis.tools.context import CURRENT_CTX, ToolContext, exec_guarded
        store = Store(tmp_path / "t.db")

        async def send(out): pass
        ctx = ToolContext(entrance=Entrance.cli, session_id="s",
                          engine=PermissionEngine(PERM_YAML), store=store, send=send)
        token = CURRENT_CTX.set(ctx)
        try:
            res = await exec_guarded({"tool": "run_command", "kind": "command",
                                      "command": "echo hi"}, "echo hi",
                                     ExecSpec(kind="shell", script_text="echo hi"))
            assert res.ok
        finally:
            CURRENT_CTX.reset(token)
        row = store.conn.execute("SELECT exit_code, duration_ms FROM audit_log").fetchone()
        assert row["exit_code"] == 0 and row["duration_ms"] >= 0


class TestProposeSop:
    async def _invoke(self, **kwargs):
        from my_jarvis.tools.sop import _propose_sop_impl
        return await _propose_sop_impl(**kwargs)

    async def test_creates_workflow_candidate(self, tmp_path):
        from my_jarvis.gateway.permission import PermissionEngine
        from my_jarvis.gateway.protocol import Entrance
        from my_jarvis.gateway.store import Store
        from my_jarvis.tools.context import CURRENT_CTX, ToolContext
        store = Store(tmp_path / "t.db")
        store.create_workspace("train", ws_id="train-1")

        async def send(out): pass
        ctx = ToolContext(entrance=Entrance.web, session_id="train-1",
                          engine=PermissionEngine(PERM_YAML), store=store, send=send)
        token = CURRENT_CTX.set(ctx)
        try:
            out = await self._invoke(
                description="清空临时目录",
                steps_json=json.dumps([{"name": "列出", "kind": "shell",
                                        "script_text": "ls /tmp", "risk": "readonly"}]),
                params_json=json.dumps({"days": {"type": "integer", "default": 7}}))
            assert "已沉淀候选" in out
        finally:
            CURRENT_CTX.reset(token)
        cand = store.candidates("candidate")[0]
        assert cand["kind"] == "workflow"
        assert cand["steps_json"][0]["script_text"] == "ls /tmp"

    async def test_rejects_bad_structure(self, tmp_path):
        from my_jarvis.gateway.permission import PermissionEngine
        from my_jarvis.gateway.protocol import Entrance
        from my_jarvis.gateway.store import Store
        from my_jarvis.tools.context import CURRENT_CTX, ToolContext
        store = Store(tmp_path / "t.db")
        store.create_workspace("train 2", ws_id="train-2")

        async def send(out): pass
        ctx = ToolContext(entrance=Entrance.web, session_id="train-2",
                          engine=PermissionEngine(PERM_YAML), store=store, send=send)
        token = CURRENT_CTX.set(ctx)
        try:
            out = await self._invoke(description="描述",
                                     steps_json=json.dumps([{"kind": "bogus", "script_text": ""}]))
            assert "不合法" in out
        finally:
            CURRENT_CTX.reset(token)
        assert store.candidates("candidate") == []


# ── 配置 / 权限 / 审计（沿用）──

class TestConfigAPI:
    def test_get_put(self, client):
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        cfg = c.get("/api/config", headers=h).json()
        assert "models" in cfg and "confirm" in cfg
        r = c.put("/api/config", headers=h, json={"confirm": {"default_timeout_min": 15}})
        assert r.status_code == 200
        assert c.get("/api/config", headers=h).json()["confirm"]["default_timeout_min"] == 15
        c.post("/api/reload", headers=h)
        assert app_mod.router.confirm_timeout_min == 15

    def test_key_status_and_keyring(self, client, monkeypatch):
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        monkeypatch.delenv("OPENAI_API_KEY", raising=False)
        monkeypatch.setattr("keyring.get_password", lambda *a: "sk-keyring-test", raising=False)
        cfg = c.get("/api/config", headers=h).json()
        assert cfg["key_status"]["has_key"] is True
        assert cfg["key_status"]["key_source"] == "keyring"
        monkeypatch.setattr("keyring.get_password", lambda *a: None, raising=False)
        cfg = c.get("/api/config", headers=h).json()
        assert cfg["key_status"]["has_key"] is False

    def test_put_models_api_key_to_keyring(self, client, monkeypatch):
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        saved = {}
        monkeypatch.setattr("keyring.set_password",
                            lambda svc, k, v: saved.update({k: v}), raising=False)
        monkeypatch.delenv("OPENAI_API_KEY", raising=False)
        r = c.put("/api/config", headers=h, json={"models": {
            "base_url": "https://relay.test/v1", "api_key": "sk-secret-1",
            "strong": {"model": "m-strong"}}})
        assert r.status_code == 200
        assert saved.get("openai_api_key") == "sk-secret-1"
        import yaml as _y
        disk = _y.safe_load((app_mod.CONFIG_DIR / "jarvis.yaml").read_text())
        assert "api_key" not in disk["models"]
        monkeypatch.setattr("keyring.delete_password",
                            lambda svc, k: saved.pop(k, None), raising=False)
        c.put("/api/config", headers=h, json={"models": {"api_key": ""}})
        assert "openai_api_key" not in saved

    def test_alias_extras_preserved(self, client):
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        c.put("/api/config", headers=h, json={"models": {
            "strong": {"model": "m1", "provider": "openai", "base_url": "https://x.test/v1"}}})
        c.put("/api/config", headers=h, json={"models": {"strong": {"model": "m2"}}})
        s = c.get("/api/config", headers=h).json()["models"]["strong"]
        assert s["model"] == "m2" and s["provider"] == "openai"

    def test_model_route_endpoint(self, client, monkeypatch):
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        import my_jarvis.agent.core as core_mod

        async def fake_test(alias="strong", gateway=None):
            return {"ok": True, "latency_ms": 42,
                    "route": {"alias": alias, "gateway": gateway,
                              "base_url": "https://x.test/v1",
                              "model": "m", "has_key": True, "key_source": "keyring"}}
        monkeypatch.setattr(core_mod, "test_model_route", fake_test)
        d = c.post("/api/config/test-model", headers=h).json()
        assert d["ok"] is True and d["latency_ms"] == 42
        assert c.post("/api/config/test-model?alias=bogus", headers=h).status_code == 400
        d = c.post("/api/config/test-model?gateway=relay-b", headers=h).json()
        assert d["route"]["gateway"] == "relay-b"

    def test_put_gateways_enforces_single_enabled(self, client):
        """网关列表落盘：畸形条目丢弃；多启用收敛为一个；无启用自动启用第一个。"""
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        r = c.put("/api/config", headers=h, json={"models": {"gateways": [
            {"model": "no-name", "enabled": True},
            {"name": "a", "model": "ma", "base_url": "https://a.test/v1", "enabled": True},
            {"name": "b", "model": "mb", "enabled": False},
        ]}})
        assert r.status_code == 200
        gws = c.get("/api/config", headers=h).json()["models"]["gateways"]
        assert [g["name"] for g in gws] == ["a", "b"]
        assert [g["enabled"] for g in gws] == [True, False]
        assert c.get("/api/config", headers=h).json()["model_routes"][0]["model"] == "ma"
        # 无启用 → 自动启用第一个
        c.put("/api/config", headers=h, json={"models": {"gateways": [
            {"name": "a", "model": "ma"}, {"name": "b", "model": "mb"}]}})
        gws = c.get("/api/config", headers=h).json()["models"]["gateways"]
        assert [g["enabled"] for g in gws] == [True, False]

    def test_put_gateway_api_key_to_keyring(self, client, monkeypatch):
        """网关 api_key 写钥匙串专属条目 gateway/<name>；clear_key 删除；绝不落盘。"""
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        saved = {}
        monkeypatch.setattr(
            "keyring.set_password",
            lambda svc, k, v: saved.update({k: v}),
            raising=False,
        )
        monkeypatch.setattr(
            "keyring.delete_password", lambda svc, k: saved.pop(k, None), raising=False
        )
        gw = {
            "name": "relay",
            "model": "m",
            "base_url": "https://r.test/v1",
            "enabled": True,
        }
        r = c.put("/api/config", headers=h,
                  json={"models": {"gateways": [dict(gw, api_key="sk-gw-1")]}})
        assert r.status_code == 200
        assert saved.get("gateway/relay") == "sk-gw-1"
        import yaml as _y

        disk = _y.safe_load((app_mod.CONFIG_DIR / "jarvis.yaml").read_text())["models"][
            "gateways"
        ]
        assert all("api_key" not in g and "clear_key" not in g for g in disk)
        # clear_key → 删除该网关条目
        c.put("/api/config", headers=h,
              json={"models": {"gateways": [dict(gw, clear_key=True)]}})
        assert "gateway/relay" not in saved

    def test_permissions_roundtrip(self, client):
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        bad = c.put("/api/permissions", headers=h, json={"yaml_text": "not: [valid"})
        assert bad.status_code == 400
        good = (Path(__file__).parent.parent / "config" / "permissions.yaml").read_text()
        r = c.put("/api/permissions", headers=h, json={"yaml_text": good})
        assert r.status_code == 200
        assert app_mod.router.engine is app_mod.engine


class TestAuditFilters:
    def test_filters(self, client):
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        s = app_mod.store
        s.audit("cli", "f1", "run_command", {"command": "ls"}, "allow", "category:readonly")
        s.audit("web", "f2", "run_script", {"script_id": "x"}, "confirm", "category:script")
        d = c.get("/api/audit?decision=allow", headers=h).json()
        assert all(a["decision"] == "allow" for a in d["items"]) and d["total"] >= 1
        d = c.get("/api/audit?tool_name=run_command", headers=h).json()
        assert all(a["tool_name"] == "run_command" for a in d["items"])
        d = c.get("/api/audit?entrance=web&session_id=f2", headers=h).json()
        assert d["total"] == 1 and d["items"][0]["tool_name"] == "run_script"


    def test_providers_and_list_models_endpoints(self, client, monkeypatch):
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        # 内置服务商清单（deepseek 等主流厂商在内）
        provs = c.get("/api/config/providers", headers=h).json()
        keys = {p["key"] for p in provs}
        assert {"openai", "deepseek", "moonshot", "custom"} <= keys
        assert all("base_url" in p and "label" in p for p in provs)
        # list-models：代理 GET {base_url}/models
        captured = {}

        class FakeResp:
            status_code = 200

            def raise_for_status(self):
                pass

            def json(self):
                return {"data": [{"id": "deepseek-chat"}, {"id": "deepseek-reasoner"},
                                 {"id": "deepseek-chat"}]}

        class FakeClient:
            def __init__(self, *a, **k):
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *a):
                pass

            async def get(self, url, headers=None):
                captured["url"] = url
                captured["auth"] = (headers or {}).get("Authorization")
                return FakeResp()

        monkeypatch.setattr("my_jarvis.notebooks.generate.httpx", None, raising=False)
        import my_jarvis.gateway.app as app_mod
        monkeypatch.setattr(app_mod, "_LIST_MODELS_HTTPX", FakeClient, raising=False)
        # 端点内部 import httpx —— 打桩 httpx.AsyncClient
        import httpx as _httpx
        monkeypatch.setattr(_httpx, "AsyncClient", FakeClient)
        r = c.post("/api/config/list-models", headers=h, json={
            "base_url": "https://api.deepseek.com/v1", "api_key": "sk-live"}).json()
        assert r["ok"] is True and r["models"] == ["deepseek-chat", "deepseek-reasoner"]
        assert captured["url"] == "https://api.deepseek.com/v1/models"
        assert captured["auth"] == "Bearer sk-live"
        # 无 key → 明确报错
        monkeypatch.delenv("OPENAI_API_KEY", raising=False)
        monkeypatch.setattr("keyring.get_password", lambda *a: None, raising=False)
        r2 = c.post("/api/config/list-models", headers=h, json={
            "base_url": "https://api.deepseek.com/v1"}).json()
        assert r2["ok"] is False and "key" in r2["error"]

    def test_put_items_normalizes_and_stores_keys(self, client, monkeypatch):
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        saved = {}
        monkeypatch.setattr("keyring.set_password",
                            lambda svc, k, v: saved.update({k: v}), raising=False)
        monkeypatch.setattr("keyring.delete_password",
                            lambda svc, k: saved.pop(k, None), raising=False)
        r = c.put("/api/config", headers=h, json={"models": {"items": [
            {"provider": "deepseek", "model": "deepseek-chat",
             "base_url": "https://api.deepseek.com/v1", "is_default": True,
             "api_key": "sk-ds"},
            {"provider": "moonshot", "model": "moonshot-v1-8k",
             "base_url": "https://api.moonshot.cn/v1", "is_default": True},
        ]}})
        assert r.status_code == 200
        items = c.get("/api/config", headers=h).json()["models"]["items"]
        # id 自动生成（provider-model），恰有一个 is_default
        assert [it["id"] for it in items] == ["deepseek-deepseek-chat", "moonshot-moonshot-v1-8k"]
        assert [it["is_default"] for it in items] == [True, False]
        assert saved.get("model/deepseek-deepseek-chat") == "sk-ds"
        import yaml as _y
        disk = _y.safe_load((app_mod.CONFIG_DIR / "jarvis.yaml").read_text())
        assert all("api_key" not in it and "clear_key" not in it
                   for it in disk["models"]["items"])
        # clear_key 删除
        c.put("/api/config", headers=h, json={"models": {"items": [
            {"id": "deepseek-deepseek-chat", "provider": "deepseek",
             "model": "deepseek-chat", "base_url": "https://api.deepseek.com/v1",
             "is_default": True, "clear_key": True}]}})
        assert "model/deepseek-deepseek-chat" not in saved

    def test_test_model_endpoint_accepts_id(self, client, monkeypatch):
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        import my_jarvis.agent.core as core_mod

        async def fake_test(alias="strong", gateway=None):
            return {"ok": True, "latency_ms": 5,
                    "route": {"alias": alias, "gateway": gateway,
                              "base_url": "https://x.test/v1", "model": "m",
                              "has_key": True, "key_source": "env:OPENAI_API_KEY"}}
        monkeypatch.setattr(core_mod, "test_model_route", fake_test)
        d = c.post("/api/config/test-model?id=ds", headers=h).json()
        assert d["route"]["gateway"] == "ds"

class TestWorkflowFix:
    def test_fix_applies_fixed_script_to_failed_node(self, client, monkeypatch):
        """AI 修复：失败运行的 script 节点 → LLM 提案 → apply 写回工作流节点。"""
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        wid = c.post("/api/workflows", headers=h, json={
            "description": "巡检",
            "steps": [
                {"id": "probe", "inline": {"type": "shell",
                 "script_text": "echo old-probe\nexit 1", "risk": "readonly"}},
                {"id": "gate", "confirm": "继续？"}]}).json()["id"]
        # 造一条失败的运行记录（probe 节点 failed，错误输出已在 steps_json 捕获）
        app_mod.store.create_run({
            "run_id": "run-fix-1", "workflow_id": wid, "description": "巡检",
            "status": "failed", "mode": "full",
            "params": {"host": "9.134.238.192"},
            "steps": [
                {"id": "probe", "type": "script", "status": "failed",
                 "output": "旧脚本退出码 1：探针版本过旧"},
                {"id": "gate", "type": "human", "status": "skipped", "output": ""}],
            "error": "", "started_at": "2026-12-12T10:00:00",
            "finished_at": "2026-12-12T10:00:05"})
        import my_jarvis.shortcuts.refine as refine_mod

        async def fake_fix(script_text, failing, error, kind):
            assert "old-probe" in script_text
            assert "探针版本过旧" in error
            return {"fixed_script": "echo fixed-probe",
                    "explanation": "探针版本过旧，已换新"}

        monkeypatch.setattr(refine_mod, "fix_script", fake_fix)
        r = c.post(f"/api/workflows/{wid}/fix", headers=h,
                   json={"run_id": "run-fix-1", "apply": True}).json()
        assert r["ok"] is True and r["applied"] is True and r["node_id"] == "probe", r
        assert "fixed-probe" in r["fixed"]
        got = c.get(f"/api/workflows/{wid}", headers=h).json()
        node = next(n for n in got["nodes"] if n["id"] == "probe")
        assert node["script"]["text"] == "echo fixed-probe"
        assert next(n for n in got["nodes"] if n["id"] == "gate")["type"] == "human"

    def test_fix_without_failed_nodes(self, client):
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        wid = c.post("/api/workflows", headers=h, json={
            "description": "ok 流程", "steps": [
                {"id": "s1", "inline": {"type": "shell",
                 "script_text": "echo hi", "risk": "readonly"}}]}).json()["id"]
        app_mod.store.create_run({
            "run_id": "run-ok", "workflow_id": wid, "description": "ok 流程",
            "status": "succeeded", "mode": "full", "params": {},
            "steps": [{"id": "s1", "type": "script", "status": "ok", "output": "hi"}],
            "error": "", "started_at": "2026-12-12T10:00:00",
            "finished_at": "2026-12-12T10:00:01"})
        r = c.post(f"/api/workflows/{wid}/fix", headers=h,
                   json={"run_id": "run-ok", "apply": True}).json()
        assert r["ok"] is True and "无需修复" in r.get("message", "")

    def test_fix_non_script_failed_node(self, client):
        c, app_mod = client
        h = {"X-Jarvis-Token": app_mod.TOKEN}
        wid = c.post("/api/workflows", headers=h, json={
            "description": "gate 失败", "steps": [{"id": "gate", "confirm": "推送？"}]}).json()["id"]
        app_mod.store.create_run({
            "run_id": "run-gate-fail", "workflow_id": wid, "description": "gate 失败",
            "status": "failed", "mode": "full", "params": {},
            "steps": [{"id": "gate", "type": "human", "status": "failed", "output": "拒绝或超时"}],
            "error": "", "started_at": "2026-12-12T10:00:00",
            "finished_at": "2026-12-12T10:00:01"})
        r = c.post(f"/api/workflows/{wid}/fix", headers=h,
                   json={"run_id": "run-gate-fail", "apply": True}).json()
        assert r["ok"] is False and "仅支持 script 类型" in r.get("error", "")
        assert r["failed_nodes"] == ["gate"]

