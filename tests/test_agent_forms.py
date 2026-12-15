"""主/子 Agent 表单配置与 YAML 双模式接口测试。"""

from __future__ import annotations

import importlib
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_HOME", str(tmp_path))
    import my_jarvis.gateway.app as app_mod
    import my_jarvis.gateway.router as router_mod
    import my_jarvis.gateway.session as session_mod
    import my_jarvis.tools.memory as memory_mod
    from my_jarvis.gateway import paths

    importlib.reload(paths)
    importlib.reload(session_mod)
    importlib.reload(memory_mod)
    importlib.reload(router_mod)
    importlib.reload(app_mod)

    async def fake_run_agent(text, script_tools=None, session=None, workspace=None):
        return f"agent: {text}"

    monkeypatch.setattr(router_mod, "run_agent", fake_run_agent)
    from fastapi.testclient import TestClient

    with TestClient(app_mod.app) as c:
        yield c, app_mod


def _auth(app_mod):
    return {"X-Jarvis-Token": app_mod.TOKEN}


def _no_top_description(text):
    return not any(line.startswith("description:") for line in text.splitlines())


def _form(name="form_agent", **overrides):
    data = {
        "name": name,
        "kind": "executor",
        "title": "表单执行 agent",
        "tool_name": "execute_form_agent",
        "instructions_kind": "text",
        "instructions_lang": "en",
        "instructions_text": "Complete the assigned task and report honestly.",
        "tools": ["use_skill", "run_command"],
        "subagents": [],
        "platforms": [],
        "inputs": [
            {
                "name": "task",
                "type": "string",
                "required": True,
                "description": "The task",
            }
        ],
        "max_turns": 12,
        "model": "strong",
        "gateway": "",
        "status": "active",
        "model_settings": {},
    }
    data.update(overrides)
    return data


class TestAgentFormAPI:
    def test_builtin_form_contains_effective_fields(self, client):
        c, app_mod = client
        r = c.get("/api/subagents/jarvis-core/form", headers=_auth(app_mod))
        assert r.status_code == 200, r.text
        data = r.json()
        assert data["form"]["kind"] == "orchestrator"
        assert data["form"]["title"]
        assert data["form"]["instructions_text"]
        assert "save_memory" in data["form"]["tools"]
        assert _no_top_description("\n" + data["yaml_text"])

    def test_parse_and_render_without_writing(self, client):
        c, app_mod = client
        h = _auth(app_mod)
        text = (
            "name: form_agent\nkind: executor\ntitle: 表单执行 agent\n"
            "instructions: |\n  Complete the task.\n  Report the result.\n"
            "tools: [use_skill]\nmax_turns: 9\n"
        )
        parsed = c.post(
            "/api/subagents/parse-yaml", headers=h, json={"yaml_text": text}
        )
        assert parsed.status_code == 200, parsed.text
        assert parsed.json()["form"]["max_turns"] == 9
        assert "instructions_text" in parsed.json()["fields"]
        rendered = c.post(
            "/api/subagents/render-yaml",
            headers=h,
            json={"name": "form_agent", "form": parsed.json()["form"]},
        )
        assert rendered.status_code == 200, rendered.text
        assert "title: 表单执行 agent" in rendered.json()["yaml_text"]
        assert "instructions: |" in rendered.json()["yaml_text"]
        assert c.get("/api/subagents/form_agent", headers=h).status_code == 404

    def test_form_save_and_listing(self, client):
        c, app_mod = client
        h = _auth(app_mod)
        r = c.put(
            "/api/subagents/form_agent",
            headers=h,
            json={"form": _form(instructions_text="Do the task.\nReport honestly.")},
        )
        assert r.status_code == 200, r.text
        doc = c.get("/api/subagents/form_agent", headers=h).json()
        assert "name: form_agent" in doc["yaml"]
        assert _no_top_description(doc["yaml"])
        assert "max_turns: 12" in doc["yaml"]
        assert "instructions: |" in doc["yaml"]
        items = {
            x["name"]: x for x in c.get("/api/subagents", headers=h).json()["items"]
        }
        assert items["form_agent"]["title"] == "表单执行 agent"

    def test_form_model_uses_configured_route_id(self, client):
        c, app_mod = client
        h = _auth(app_mod)
        form = _form(model="", gateway="model-a")
        assert (
            c.put(
                "/api/subagents/form_agent", headers=h, json={"form": form}
            ).status_code
            == 200
        )
        doc = c.get("/api/subagents/form_agent", headers=h).json()["yaml"]
        assert "gateway: model-a" in doc
        assert "model: strong" not in doc and "model: light" not in doc
        parsed = c.get("/api/subagents/form_agent/form", headers=h).json()
        assert parsed["form"]["gateway"] == "model-a"

    def test_form_save_preserves_unknown_user_fields(self, client):
        c, app_mod = client
        h = _auth(app_mod)
        initial = (
            "name: form_agent\nkind: executor\ntitle: Old\n"
            "instructions: |\n  Old prompt.\ncustom_note: keep-me\nsnippets: [old_rule]\nruntime: [workspace]\n"
        )
        assert (
            c.put(
                "/api/subagents/form_agent", headers=h, json={"yaml_text": initial}
            ).status_code
            == 200
        )
        assert (
            c.put(
                "/api/subagents/form_agent", headers=h, json={"form": _form()}
            ).status_code
            == 200
        )
        doc = c.get("/api/subagents/form_agent", headers=h).json()
        assert "custom_note: keep-me" in doc["yaml"]
        assert "snippets:" not in doc["yaml"]
        assert "runtime:" not in doc["yaml"]
        assert _no_top_description(doc["yaml"])

    def test_main_agent_kind_stays_locked(self, client):
        c, app_mod = client
        h = _auth(app_mod)
        form = _form(
            name="jarvis-core",
            kind="executor",
            instructions_text="Changed orchestrator prompt",
        )
        # builtin 表单保存不写 kind；save_from_text 仍按合并后的 orchestrator 校验
        r = c.put("/api/subagents/jarvis-core", headers=h, json={"form": form})
        assert r.status_code == 200, r.text
        items = {
            x["name"]: x for x in c.get("/api/subagents", headers=h).json()["items"]
        }
        assert items["jarvis-core"]["kind"] == "orchestrator"
        saved = c.get("/api/subagents/jarvis-core", headers=h).json()["yaml"]
        assert "inputs:" not in saved and _no_top_description(saved)

    def test_tool_choices_include_static_and_dynamic(self, client):
        c, app_mod = client
        r = c.get("/api/subagents/tool-choices", headers=_auth(app_mod))
        assert r.status_code == 200, r.text
        tools = r.json()["tools"]
        assert "use_skill" in tools and "run_command" in tools
        assert "run_script" in tools and "request_distillation" in tools

    def test_invalid_yaml_parse_reports_error(self, client):
        c, app_mod = client
        r = c.post(
            "/api/subagents/parse-yaml",
            headers=_auth(app_mod),
            json={"yaml_text": "name: [broken"},
        )
        assert r.status_code == 400

    def test_skills_form_round_trip_keeps_three_states(self, client):
        """缺省 → 不写键（= 全部技能）；[] → 写键（= 无技能）；列表 → 白名单。"""
        c, app_mod = client
        h = _auth(app_mod)

        # 缺省：表单不含 skills → 不写键；表单读回也是 null
        assert (
            c.put(
                "/api/subagents/form_agent", headers=h, json={"form": _form()}
            ).status_code
            == 200
        )
        doc = c.get("/api/subagents/form_agent", headers=h).json()
        assert "skills:" not in doc["yaml"]
        form = c.get("/api/subagents/form_agent/form", headers=h).json()["form"]
        assert form["skills"] is None
        items = {
            x["name"]: x for x in c.get("/api/subagents", headers=h).json()["items"]
        }
        assert items["form_agent"]["skills"] is None

        # 白名单
        assert (
            c.put(
                "/api/subagents/form_agent",
                headers=h,
                json={"form": _form(skills=["x-skill", "y-skill"])},
            ).status_code
            == 200
        )
        form = c.get("/api/subagents/form_agent/form", headers=h).json()["form"]
        assert form["skills"] == ["x-skill", "y-skill"]
        items = {
            x["name"]: x for x in c.get("/api/subagents", headers=h).json()["items"]
        }
        assert items["form_agent"]["skills"] == ["x-skill", "y-skill"]

        # 显式空列表 = 无技能（键必须写出去，不能塌缩回缺省）
        assert (
            c.put(
                "/api/subagents/form_agent",
                headers=h,
                json={"form": _form(skills=[])},
            ).status_code
            == 200
        )
        doc = c.get("/api/subagents/form_agent", headers=h).json()
        assert "skills: []" in doc["yaml"]
        items = {
            x["name"]: x for x in c.get("/api/subagents", headers=h).json()["items"]
        }
        assert items["form_agent"]["skills"] == []

        # 再存一份不含 skills 的表单 → 键被移除，回到"全部技能"
        assert (
            c.put(
                "/api/subagents/form_agent",
                headers=h,
                json={
                    "form": _form(
                        instructions_text="Changed.\nReport honestly.",
                        skills=None,
                    )
                },
            ).status_code
            == 200
        )
        assert (
            "skills:"
            not in c.get("/api/subagents/form_agent", headers=h).json()["yaml"]
        )

    def test_main_agent_skills_survive_form_save(self, client):
        """主 agent 表单保存只 pop inputs；skills 三态原样保留。"""
        c, app_mod = client
        h = _auth(app_mod)
        form = _form(name="jarvis-core", skills=["pptx-writer"])
        assert (
            c.put(
                "/api/subagents/jarvis-core", headers=h, json={"form": form}
            ).status_code
            == 200
        )
        saved = c.get("/api/subagents/jarvis-core", headers=h).json()["yaml"]
        assert "inputs:" not in saved
        assert "pptx-writer" in saved
        form = c.get("/api/subagents/jarvis-core/form", headers=h).json()["form"]
        assert form["skills"] == ["pptx-writer"]


class TestAgentFormUI:
    def test_editor_has_form_and_yaml_modes(self):
        source = (ROOT / "my_jarvis" / "webui" / "agents.js").read_text(
            encoding="utf-8"
        )
        assert "表单编辑" in source
        assert "data-m=form" in source and "data-m=yaml" in source
        assert "/api/subagents/render-yaml" in source
        assert "/api/subagents/parse-yaml" in source
        assert "id=af-model_id" in source
        assert "id=af-instructions_lang" not in source
        assert "id=af-gateway" not in source
        assert "id=af-platforms" not in source
        assert "id=af-snippets" not in source
        assert "id=af-runtime" not in source
        assert "id=af-tools" not in source and "id=af-subagents" not in source
        assert 'multiSelect("tools"' in source and 'multiSelect("subagents"' in source
        assert 'multiSelect("skills"' in source
        assert '"/api/skills"' in source
        assert "data-field=" in source and "ag-multi-menu" in source
        assert (
            "type=text id=af-title" in source and "type=text id=af-tool_name" in source
        )
        assert 'id=af-model"' not in source
        assert _no_top_description(source)

    def test_skills_editor_hint_is_translated(self):
        source = (ROOT / "my_jarvis" / "webui" / "agents.js").read_text(
            encoding="utf-8"
        )
        hint = "未配置时可见全部技能；全部取消勾选则无技能。"
        assert source.count(hint) == 1  # 提示文案渲染处
        catalog = (ROOT / "my_jarvis" / "webui" / "i18n.js").read_text(encoding="utf-8")
        segment = catalog.split("var AGENT_FORM_I18N = {", 1)[1].split(
            "Object.keys(AGENT_FORM_I18N)", 1
        )[0]
        assert json.dumps(hint, ensure_ascii=False) in segment  # zh-TW + en 双语都在
        assert "全部取消勾選則無技能" in segment
        assert "unchecking all disables skills" in segment
