"""聊天沉淀为技能 / 快捷指令 / 工作流的统一候选测试。"""

from __future__ import annotations

import importlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from my_jarvis.assets.models import build_evidence, normalize_asset
from my_jarvis.assets.service import (
    create_candidate,
    dry_run_candidate,
    publish_candidate,
    update_candidate,
)
from my_jarvis.gateway.permission import PermissionEngine
from my_jarvis.gateway.store import Store

PERM_YAML = Path(__file__).parent.parent / "config" / "permissions.yaml"


def _workflow_payload(wf_id: str = "chat-summary") -> dict:
    return {
        "id": wf_id,
        "description": "汇总会话结果",
        "params": {},
        "nodes": [
            {"id": "start", "type": "start", "next": "summarize"},
            {"id": "summarize", "type": "llm", "prompt": "汇总输入", "next": "end"},
            {"id": "end", "type": "end"},
        ],
        "start": "start",
        "on": {"schedule": "0 9 * * *"},
    }


def _patch_asset_dirs(monkeypatch, tmp_path):
    from my_jarvis.gateway import paths

    monkeypatch.setattr(paths, "SKILLS_DIR", tmp_path / "skills")
    monkeypatch.setattr(paths, "SHORTCUTS_DIR", tmp_path / "shortcuts")
    monkeypatch.setattr(paths, "WORKFLOWS_DIR", tmp_path / "workflows")


def _store(tmp_path):
    store = Store(tmp_path / "t.db")
    store.create_workspace("test", ws_id="w1")
    return store


class TestEvidence:
    def test_evidence_has_sources_and_redacts_secrets(self, tmp_path):
        store = _store(tmp_path)
        store.log_chat("w1", "user", "使用 sk-abcdefghijklmnop 调用")
        store.audit(
            "web",
            "w1",
            "run_command",
            {"command": "echo ok", "api_key": "do-not-copy"},
            "allow",
            "test",
            exit_code=0,
            workspace_id="w1",
        )
        evidence = build_evidence(store, "w1")
        encoded = json.dumps(evidence, ensure_ascii=False)
        assert "sk-abcdefghijklmnop" not in encoded
        assert "do-not-copy" not in encoded
        assert evidence["source"]["message_ids"]
        assert evidence["source"]["audit_ids"]
        assert evidence["source"]["content_hash"]

    def test_candidates_and_evidence_are_scoped_to_workspace(self, tmp_path):
        store = _store(tmp_path)
        store.create_workspace("two", ws_id="w2")
        store.log_chat("w1", "user", "workspace-one-only")
        store.log_chat("w2", "user", "workspace-two-only")
        store.audit(
            "web",
            "w1",
            "run_command",
            {"command": "echo one"},
            "allow",
            "test",
            exit_code=0,
            workspace_id="w1",
        )
        store.audit(
            "web",
            "w2",
            "run_command",
            {"command": "echo two"},
            "allow",
            "test",
            exit_code=0,
            workspace_id="w2",
        )
        first, _ = create_candidate(
            store,
            "skill",
            "第一个",
            {
                "name": "workspace-one-skill",
                "body": "# one",
            },
            "w1",
        )
        second, _ = create_candidate(
            store,
            "skill",
            "第二个",
            {
                "name": "workspace-two-skill",
                "body": "# two",
            },
            "w2",
        )
        assert {c["id"] for c in store.candidates("candidate", session_id="w1")} == {
            first["id"]
        }
        assert {c["id"] for c in store.candidates("candidate", session_id="w2")} == {
            second["id"]
        }
        evidence = build_evidence(store, "w1")
        encoded = json.dumps(evidence, ensure_ascii=False)
        assert "workspace-one-only" in encoded
        assert "workspace-two-only" not in encoded
        assert "echo two" not in encoded
        store.delete_workspace("w2")
        assert store.candidate(first["id"]) is not None
        assert store.candidate(second["id"]) is None

    def test_shell_risk_cannot_be_downgraded_by_model(self):
        payload = normalize_asset(
            "shortcut",
            "写文件",
            {
                "id": "write-output",
                "script": {"kind": "shell", "risk": "readonly"},
                "script_text": "echo hello > output.txt",
            },
        )
        assert payload["script"]["risk"] == "write"
        assert payload["status"] == "disabled"

    def test_secret_param_is_rejected_and_unknown_fields_are_dropped(self, tmp_path):
        store = _store(tmp_path)
        with pytest.raises(ValueError, match="明文凭据"):
            create_candidate(
                store,
                "shortcut",
                "带密钥",
                {
                    "id": "secret-shortcut",
                    "script": {"kind": "prompt", "risk": "readonly"},
                    "params": {
                        "api_key": {"type": "string", "default": "literal-secret"}
                    },
                    "script_text": "使用 {{params.api_key}}",
                },
                "w1",
            )
        candidate, _ = create_candidate(
            store,
            "skill",
            "干净草稿",
            {
                "name": "clean-draft",
                "body": "# 正文",
                "env": {"api_key": "must-not-be-stored"},
            },
            "w1",
        )
        assert "env" not in candidate["payload_json"]


class TestPublish:
    def test_skill_publishes_only_on_explicit_call(self, tmp_path, monkeypatch):
        _patch_asset_dirs(monkeypatch, tmp_path)
        store = _store(tmp_path)
        candidate, created = create_candidate(
            store,
            "skill",
            "复盘方法论",
            {
                "name": "review-method",
                "body": "# 复盘\n\n先列事实，再列改进。",
            },
            "w1",
        )
        assert created and candidate["status"] == "candidate"
        assert not (tmp_path / "skills" / "review-method" / "SKILL.md").exists()

        result = publish_candidate(store, candidate["id"])
        assert result["kind"] == "skill" and result["status"] == "active"
        path = tmp_path / "skills" / "review-method" / "SKILL.md"
        assert path.is_file()
        assert "先列事实" in path.read_text(encoding="utf-8")
        assert (
            store.candidate(candidate["id"])["published_ref"] == "skill:review-method"
        )
        assert store.conn.execute(
            "SELECT 1 FROM audit_log WHERE tool_name='asset_candidate.publish'"
        ).fetchone()

    def test_shortcut_publishes_active_only_after_confirmation(
        self, tmp_path, monkeypatch
    ):
        _patch_asset_dirs(monkeypatch, tmp_path)
        store = _store(tmp_path)
        candidate, _ = create_candidate(
            store,
            "shortcut",
            "生成复盘",
            {
                "id": "write-review",
                "name": "生成复盘",
                "script": {"kind": "prompt", "risk": "readonly"},
                "params": {"topic": {"type": "string", "required": True}},
                "script_text": "请复盘 {{params.topic}}",
            },
            "w1",
        )
        from my_jarvis.shortcuts.registry import get_shortcut

        assert get_shortcut("write-review") is None
        result = publish_candidate(store, candidate["id"])
        assert result["kind"] == "shortcut" and result["status"] == "active"
        assert get_shortcut("write-review").script_text() == "请复盘 {{params.topic}}"

    def test_workflow_dry_run_then_publish_without_schedule(
        self, tmp_path, monkeypatch
    ):
        _patch_asset_dirs(monkeypatch, tmp_path)
        store = _store(tmp_path)
        candidate, _ = create_candidate(
            store, "workflow", "汇总会话结果", _workflow_payload(), "w1"
        )
        # 自动提炼不携带定时器；LLM 节点 dry 时只跳过，不调用模型。
        assert candidate["payload_json"]["on"] == {}

        async def send(_message):
            return None

        engine = PermissionEngine(PERM_YAML)
        import asyncio

        result = asyncio.run(
            dry_run_candidate(store, candidate["id"], {}, engine, send)
        )
        assert result["status"] == "succeeded"
        assert result["steps"][0]["status"] == "skipped"
        assert store.candidate(candidate["id"])["status"] == "candidate"

        published = publish_candidate(store, candidate["id"])
        assert published["kind"] == "workflow" and published["status"] == "active"
        from my_jarvis.workflow.registry import get_workflow

        assert get_workflow("chat-summary").on == {}

    async def test_python_shortcut_dry_never_executes(self, tmp_path):
        store = _store(tmp_path)
        marker = tmp_path / "should-not-exist"
        script = (
            "from pathlib import Path\n"
            f"Path({str(marker)!r}).write_text('ran', encoding='utf-8')\n"
        )
        candidate, _ = create_candidate(
            store,
            "shortcut",
            "未审核 Python",
            {
                "id": "unreviewed-python",
                "script": {"kind": "python", "risk": "readonly"},
                "script_text": script,
            },
            "w1",
        )

        async def send(_message):
            return None

        result = await dry_run_candidate(
            store, candidate["id"], {}, PermissionEngine(PERM_YAML), send
        )
        assert result["skipped"] is True
        assert not marker.exists()

    async def test_non_shell_workflow_node_dry_is_forced_to_skip(self, tmp_path):
        store = _store(tmp_path)
        payload = _workflow_payload("jxa-dry")
        payload["nodes"][0]["next"] = "run-jxa"
        payload["nodes"][1] = {
            "id": "run-jxa",
            "type": "script",
            "next": "end",
            "script": {
                "kind": "jxa",
                "text": "throw new Error('must not run')",
                "risk": "readonly",
            },
        }
        candidate, _ = create_candidate(store, "workflow", "未审核 JXA", payload, "w1")

        async def send(_message):
            return None

        result = await dry_run_candidate(
            store, candidate["id"], {}, PermissionEngine(PERM_YAML), send
        )
        assert result["status"] == "succeeded"
        assert result["steps"][0]["status"] == "skipped"
        assert "risk=write" in result["steps"][0]["output"]

    def test_duplicate_publish_keeps_candidate_for_editing(self, tmp_path, monkeypatch):
        _patch_asset_dirs(monkeypatch, tmp_path)
        store = _store(tmp_path)
        payload = {"name": "duplicate-skill", "body": "# 方法"}
        first, _ = create_candidate(store, "skill", "第一个", payload, "w1")
        second, _ = create_candidate(store, "skill", "第二个", payload, "w1")
        publish_candidate(store, first["id"])
        with pytest.raises(FileExistsError):
            publish_candidate(store, second["id"])
        assert store.candidate(second["id"])["status"] == "candidate"

    def test_update_rejects_bad_id_without_overwriting(self, tmp_path):
        store = _store(tmp_path)
        candidate, _ = create_candidate(
            store,
            "skill",
            "方法论",
            {
                "name": "valid-skill",
                "body": "# 正文",
            },
            "w1",
        )
        with pytest.raises(ValueError):
            update_candidate(
                store,
                candidate["id"],
                "坏草稿",
                {
                    "name": "../escape",
                    "body": "替换",
                    "status": "active",
                },
            )
        assert store.candidate(candidate["id"])["payload_json"]["name"] == "valid-skill"


def _fake_distiller(payload):
    calls = []

    async def run(
        evidence, target_kind="auto", references="", agent_notes="", **_kwargs
    ):
        calls.append(
            {
                "evidence": evidence,
                "target_kind": target_kind,
                "references": references,
                "agent_notes": agent_notes,
            }
        )
        return json.dumps(payload, ensure_ascii=False), "test-model"

    run.calls = calls
    return run


class TestKnowledgeAgentRunner:
    async def test_runner_is_tool_less_and_sessionless(self, monkeypatch):
        from my_jarvis.assets import agent_runner

        definition, _ = agent_runner._definition("en")
        assert definition.name == "knowledge_distill"
        assert definition.max_turns == 1
        assert definition.tools == []
        assert definition.subagents == []
        captured = {}

        async def fake_run(agent, user, **kwargs):
            captured["agent"] = agent
            captured["user"] = user
            captured["kwargs"] = kwargs
            return SimpleNamespace(
                final_output='{"kind":"none","reason":"test"}', new_items=[]
            )

        monkeypatch.setattr(agent_runner.Runner, "run", fake_run)
        raw, model_name = await agent_runner.run_knowledge_distiller(
            {"messages": [{"id": 1, "text": "workspace-one-only"}], "audits": []},
            model="fake-model",
            model_name="fake-model",
            lang="en",
        )
        assert json.loads(raw)["kind"] == "none"
        assert model_name == "fake-model"
        assert captured["agent"].tools == []
        assert captured["kwargs"]["max_turns"] == 1
        assert "session" not in captured["kwargs"]
        assert "workspace-one-only" in captured["user"]

    async def test_runner_uses_declared_strong_route(self, monkeypatch):
        from openai.types.chat import ChatCompletion, ChatCompletionMessage
        from openai.types.chat.chat_completion import Choice

        from my_jarvis.agent import core
        from my_jarvis.assets import agent_runner

        requests = []

        class Completions:
            async def create(self, **kwargs):
                requests.append(kwargs)
                content = '{"kind":"none","reason":"no reusable content"}'
                return ChatCompletion(
                    id="chatcmpl-test",
                    object="chat.completion",
                    created=0,
                    model="test-model",
                    choices=[
                        Choice(
                            index=0,
                            message=ChatCompletionMessage(
                                role="assistant", content=content
                            ),
                            finish_reason="stop",
                        )
                    ],
                )

        client = SimpleNamespace(
            base_url="http://127.0.0.1/v1",
            chat=SimpleNamespace(completions=Completions()),
        )
        monkeypatch.setattr(
            core,
            "_resolve_route",
            lambda _route: ("test-model", "", "test-key", "test", ""),
        )
        monkeypatch.setattr(core, "_client_for", lambda _url, _key: client)
        raw, model_name = await agent_runner.run_knowledge_distiller(
            {"messages": [], "audits": []}, lang="en"
        )
        assert json.loads(raw)["kind"] == "none"
        assert model_name == "test-model"
        assert requests[0]["model"] == "test-model"
        assert "knowledge_distill" in requests[0]["messages"][0]["content"]


class TestDistill:
    async def test_llm_distill_and_deduplicate(self, tmp_path, monkeypatch):
        store = _store(tmp_path)
        store.log_chat("w1", "user", "以后复盘都先列事实再列改进")
        fake = _fake_distiller(
            {
                "kind": "skill",
                "confidence": 0.9,
                "rationale": "稳定方法论",
                "payload": {
                    "name": "review-facts",
                    "description": "事实优先复盘",
                    "body": "# 复盘\n\n先事实，后改进。",
                },
                "steps": [
                    {"name": "复盘", "evidence": "observed_success", "audit_ids": []}
                ],
            }
        )
        import my_jarvis.assets.distill as distill_module

        monkeypatch.setattr(distill_module, "run_knowledge_distiller", fake)
        first, created1 = await distill_module.distill_session(store, "w1", "auto")
        second, created2 = await distill_module.distill_session(store, "w1", "auto")
        assert created1 is True and created2 is False
        assert first["id"] == second["id"]
        assert first["kind"] == "skill"
        assert first["source_json"]["model"] == "test-model"
        assert first["source_json"]["generator"] == "knowledge-distill-agent-v1"
        assert (
            first["source_json"]["step_evidence"][0]["evidence"] == "observed_success"
        )
        assert first["validation_json"]["ok"] is True


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_HOME", str(tmp_path))
    from my_jarvis.gateway import paths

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
    from fastapi.testclient import TestClient

    with TestClient(app_mod.app) as c:
        yield c, app_mod


class TestAssetAPI:
    def test_session_to_skill_api(self, client, monkeypatch):
        c, app_mod = client
        headers = {"X-Jarvis-Token": app_mod.TOKEN}
        app_mod.store.create_workspace("test", ws_id="w-api")
        app_mod.store.log_chat("w-api", "user", "以后都按事实、原因、行动复盘")
        fake = _fake_distiller(
            {
                "kind": "skill",
                "confidence": 0.95,
                "payload": {
                    "name": "api-review",
                    "description": "结构化复盘",
                    "body": "# 复盘\n\n事实、原因、行动。",
                },
            }
        )
        import my_jarvis.assets.distill as distill_module

        monkeypatch.setattr(distill_module, "run_knowledge_distiller", fake)
        response = c.post(
            "/api/candidates/from-session",
            headers=headers,
            json={"workspace_id": "w-api", "target_kind": "auto"},
        )
        assert response.status_code == 200, response.text
        candidate = response.json()["candidate"]
        assert candidate["kind"] == "skill" and candidate["status"] == "candidate"
        assert c.get("/api/candidates?session_id=w-api", headers=headers).json()
        checked = c.post(f"/api/candidates/{candidate['id']}/validate", headers=headers)
        assert checked.json()["ok"] is True
        published = c.post(
            f"/api/candidates/{candidate['id']}/promote", headers=headers
        )
        assert published.status_code == 200, published.text
        assert published.json()["id"] == "api-review"
        assert not c.get(
            "/api/candidates?status=candidate&session_id=w-api", headers=headers
        ).json()

    def test_workflow_dry_run_api(self, client):
        c, app_mod = client
        headers = {"X-Jarvis-Token": app_mod.TOKEN}
        app_mod.store.create_workspace("dry", ws_id="w-api")
        candidate, _ = create_candidate(
            app_mod.store, "workflow", "dry only", _workflow_payload("dry-api"), "w-api"
        )
        response = c.post(
            f"/api/candidates/{candidate['id']}/dry-run",
            headers=headers,
            json={"params": {}},
        )
        assert response.status_code == 200, response.text
        assert response.json()["status"] == "succeeded"
        assert app_mod.store.candidate(candidate["id"])["status"] == "candidate"


class TestProposeAsset:
    async def test_agent_tool_creates_and_pushes_candidate(self, tmp_path):
        from my_jarvis.gateway.protocol import Entrance, OutboundType
        from my_jarvis.tools.context import CURRENT_CTX, ToolContext
        from my_jarvis.tools.sop import _propose_asset_impl

        store = _store(tmp_path)
        sent = []

        async def send(message):
            sent.append(message)

        ctx = ToolContext(
            entrance=Entrance.web,
            session_id="workflow-review",
            engine=PermissionEngine(PERM_YAML),
            store=store,
            send=send,
            workspace_id="w1",
            msg_id="m1",
        )
        token = CURRENT_CTX.set(ctx)
        try:
            raw = await _propose_asset_impl(
                "skill",
                "复盘方法",
                json.dumps(
                    {
                        "kind": "skill",
                        "confidence": 0.88,
                        "payload": {"name": "agent-review", "body": "# 方法"},
                        "steps": [
                            {
                                "name": "复盘",
                                "evidence": "observed_success",
                                "audit_ids": [7],
                            }
                        ],
                        "open_questions": [],
                    }
                ),
            )
        finally:
            CURRENT_CTX.reset(token)
        result = json.loads(raw)
        assert result["ok"] is True and result["status"] == "candidate"
        assert store.candidate(result["candidate_id"])["kind"] == "skill"
        assert store.candidate(result["candidate_id"])["created_from_session"] == "w1"
        source = store.candidate(result["candidate_id"])["source_json"]
        assert source["generator"] == "knowledge-distill-agent-v1"
        assert source["step_evidence"][0]["audit_ids"] == [7]
        assert source["confidence"] == 0.88
        assert sent and sent[0].type == OutboundType.asset_candidate
        assert sent[0].session_id == "w1"

    async def test_non_workspace_execution_cannot_create_orphan_candidate(
        self, tmp_path
    ):
        from my_jarvis.gateway.protocol import Entrance
        from my_jarvis.tools.context import CURRENT_CTX, ToolContext
        from my_jarvis.tools.sop import _propose_asset_impl, _propose_sop_impl

        store = _store(tmp_path)

        async def send(_message):
            return None

        ctx = ToolContext(
            entrance=Entrance.web,
            session_id="shortcut-machine-health-check",
            engine=PermissionEngine(PERM_YAML),
            store=store,
            send=send,
            workspace_id="",
        )
        token = CURRENT_CTX.set(ctx)
        try:
            asset_result = await _propose_asset_impl(
                "skill",
                "孤立候选",
                json.dumps({"name": "orphan-skill", "body": "# no"}),
            )
            sop_result = await _propose_sop_impl(
                "孤立候选",
                '[{"kind":"shell","script_text":"echo ok","risk":"readonly"}]',
            )
        finally:
            CURRENT_CTX.reset(token)
        assert "有效工作区" in asset_result
        assert "有效工作区" in sop_result
        with pytest.raises(ValueError, match="有效工作区"):
            create_candidate(
                store,
                "skill",
                "孤立候选",
                {
                    "name": "orphan-service",
                    "body": "# no",
                },
                "shortcut-machine-health-check",
            )
        assert store.candidates() == []


class TestWorkflowWorkspace:
    async def test_agent_node_receives_source_workspace(self, tmp_path):
        from my_jarvis.agent import core
        from my_jarvis.workflow.engine import ProcessEngine

        store = _store(tmp_path)
        engine = ProcessEngine(
            store=store, engine=PermissionEngine(PERM_YAML), entrance="web"
        )
        engine.workspace_id = "w1"
        assert engine._tool_context().workspace_id == "w1"
        captured = {}

        async def fake_run_agent(prompt, session=None):
            from my_jarvis.tools.context import CURRENT_CTX

            captured["workspace_id"] = CURRENT_CTX.get().workspace_id
            return prompt

        original = core.run_agent
        core.run_agent = fake_run_agent
        try:
            assert await engine._run_agent("test") == "test"
        finally:
            core.run_agent = original
        assert captured["workspace_id"] == "w1"


class TestRequestDistillationTool:
    async def test_request_builds_workspace_evidence_without_saving(
        self, tmp_path, monkeypatch
    ):
        from my_jarvis.assets import agent_runner
        from my_jarvis.gateway.protocol import Entrance
        from my_jarvis.tools.assets import _request_distillation_impl
        from my_jarvis.tools.context import CURRENT_CTX, ToolContext

        store = _store(tmp_path)
        store.log_chat("w1", "user", "workspace-one-only")
        captured = {}
        draft = {
            "kind": "skill",
            "confidence": 0.9,
            "payload": {
                "name": "tool-draft",
                "description": "工具草稿",
                "body": "# 方法",
            },
        }

        async def fake_runner(evidence, target_kind="auto", agent_notes="", **_kwargs):
            captured["evidence"] = evidence
            captured["target_kind"] = target_kind
            captured["agent_notes"] = agent_notes
            return json.dumps(draft, ensure_ascii=False), "test-model"

        monkeypatch.setattr(agent_runner, "run_knowledge_distiller", fake_runner)

        async def send(_message):
            return None

        ctx = ToolContext(
            entrance=Entrance.web,
            session_id="workflow-run",
            engine=PermissionEngine(PERM_YAML),
            store=store,
            send=send,
            workspace_id="w1",
        )
        token = CURRENT_CTX.set(ctx)
        try:
            result = json.loads(
                await _request_distillation_impl("auto", "先事实后行动")
            )
        finally:
            CURRENT_CTX.reset(token)
        assert result["workspace_id"] == "w1"
        assert result["model"] == "test-model"
        assert json.loads(result["draft_json"]) == draft
        assert captured["target_kind"] == "auto"
        assert captured["agent_notes"] == "先事实后行动"
        assert "workspace-one-only" in json.dumps(
            captured["evidence"], ensure_ascii=False
        )
        assert store.candidates() == []

    async def test_request_rejects_non_workspace_context(self, tmp_path):
        from my_jarvis.gateway.protocol import Entrance
        from my_jarvis.tools.assets import _request_distillation_impl
        from my_jarvis.tools.context import CURRENT_CTX, ToolContext

        store = _store(tmp_path)

        async def send(_message):
            return None

        ctx = ToolContext(
            entrance=Entrance.web,
            session_id="shortcut-machine-health-check",
            engine=PermissionEngine(PERM_YAML),
            store=store,
            send=send,
        )
        token = CURRENT_CTX.set(ctx)
        try:
            result = await _request_distillation_impl("auto", "summary")
        finally:
            CURRENT_CTX.reset(token)
        assert "有效工作区" in result


class TestDistillLayout:
    def test_candidates_only_render_in_workspace_sidebar(self):
        source = (
            Path(__file__).parent.parent / "my_jarvis" / "webui" / "workspaces.js"
        ).read_text(encoding="utf-8")
        before_sidebar = source.split("function openAssets", 1)[0]
        assert "function openAssets(w)" in source
        assert "id=asset-candidates" not in before_sidebar
        assert "function openDistill" not in source
        assert "renderAssetCandidates" in source

    def test_manual_generation_lives_in_config_and_workspace_drawer(self):
        root = Path(__file__).parent.parent / "my_jarvis" / "webui"
        config = (root / "config.js").read_text(encoding="utf-8")
        workspaces = (root / "workspaces.js").read_text(encoding="utf-8")
        assert 'data-t="distill"' in config
        assert "id=cf-distill-ws" in config
        assert "id=cf-distill-run" in config
        assert "/api/candidates/from-session" in config
        assert "id=ak-distill-now" in workspaces
        assert "/api/candidates/from-session" in workspaces

    def test_distill_ui_explains_memory_separately(self):
        """配置页与沉淀侧栏都要说明偏好进记忆、只有三类资产进候选。"""
        root = Path(__file__).parent.parent / "my_jarvis" / "webui"
        config = (root / "config.js").read_text(encoding="utf-8")
        workspaces = (root / "workspaces.js").read_text(encoding="utf-8")
        catalog = (root / "i18n.js").read_text(encoding="utf-8")
        memory_hint = "稳定偏好、常用路径与项目约定属于长期记忆"
        kind_hint = "这里只生成技能、快捷指令或工作流候选"
        assert memory_hint in workspaces and memory_hint in catalog
        assert kind_hint in config and kind_hint in catalog
        assert "no candidate is created" in catalog
        assert "skill, shortcut, or workflow candidates" in catalog

    def test_candidate_state_is_bound_to_workspace(self):
        source = (
            Path(__file__).parent.parent / "my_jarvis" / "webui" / "workspaces.js"
        ).read_text(encoding="utf-8")
        assert "assetWorkspace" in source
        assert "WS_STATE.assetWorkspace!==wid" in source
        assert "WS_STATE.assetWorkspace!==w.id" in source
        assert "WS_STATE.assetDrawerEl.remove()" in source
