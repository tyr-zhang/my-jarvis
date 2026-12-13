"""单元测试：权限引擎 / 确认队列 / 脚本注册器 / 执行底座。"""
from __future__ import annotations

from pathlib import Path

import pytest

from my_jarvis.gateway.permission import Decision, PermissionEngine, classify_command
from my_jarvis.gateway.protocol import Entrance, RiskLevel
from my_jarvis.scripts import load_scripts, match_script

PERM_YAML = Path(__file__).parent.parent / "config" / "permissions.yaml"


class TestPermissionEngine:
    def setup_method(self):
        self.eng = PermissionEngine(PERM_YAML, platform="darwin")

    def test_readonly_allow(self):
        v = self.eng.judge({"tool": "run_command", "command": "ls -la ~/Downloads"}, Entrance.cli)
        assert v.decision == Decision.allow

    def test_destructive_confirm(self):
        v = self.eng.judge({"tool": "run_command", "command": "rm -rf /tmp/x"}, Entrance.cli)
        assert v.decision == Decision.confirm

    def test_rule_overrides(self):
        # git status 命中规则 → allow
        v = self.eng.judge({"tool": "run_command", "command": "git status"}, Entrance.cli)
        assert v.decision == Decision.allow

    def test_destructive_never_downgrade(self):
        # rm 在任何情况下不能被规则降级（always:true）
        v = self.eng.judge({"tool": "run_command", "command": "rm ~/x.txt"}, Entrance.wecom)
        assert v.decision == Decision.confirm

    def test_unknown_command_confirm(self):
        # 受信入口（cli, trust:full）：write 类类别级 confirm 降级为 allow
        v = self.eng.judge({"tool": "run_command", "command": "some-unknown-cli --flag"}, Entrance.cli)
        assert v.decision == Decision.allow and v.matched_rule.startswith("trust:")
        # 非受信入口（wecom, partial）：仍需确认
        v = self.eng.judge({"tool": "run_command", "command": "some-unknown-cli --flag"}, Entrance.wecom)
        assert v.decision == Decision.confirm

    def test_script_allow(self):
        v = self.eng.judge({"tool": "run_script", "kind": "script", "script_id": "is_workday"}, Entrance.cli)
        assert v.decision == Decision.allow

    def test_workflow_entry_preserves_existing_rule_semantics(self):
        call = {"tool": "run_workflow", "kind": "workflow", "workflow_id": "wf-x",
                "script_id": "wf-x", "risk": "write", "command": "run_script wf-x"}
        self.eng.rules.insert(0, {"match": {"type": "script", "id": "wf-x"}, "policy": "allow"})
        assert self.eng.judge(call, Entrance.cli).decision == Decision.allow
        self.eng.rules[0]["policy"] = "deny"
        assert self.eng.judge(call, Entrance.cli).decision == Decision.deny
        self.eng.rules[0]["policy"] = "allow"
        call["risk"] = "destructive"
        verdict = self.eng.judge(call, Entrance.cli)
        assert verdict.decision == Decision.confirm

    def test_windows_dialect(self):
        eng = PermissionEngine(PERM_YAML, platform="windows")
        assert classify_command("Remove-Item x", "windows") == RiskLevel.destructive
        assert classify_command("Get-ChildItem", "windows") == RiskLevel.readonly

    def test_sudo(self):
        v = self.eng.judge({"tool": "run_command", "command": "sudo reboot"}, Entrance.cli)
        assert v.decision == Decision.confirm


class TestStore:
    def test_pending_flow(self, tmp_path):
        from my_jarvis.gateway.store import Store
        s = Store(tmp_path / "t.db")
        aid = s.add_pending("sess", Entrance.cli, "run_command", {"command": "rm x"},
                            RiskLevel.destructive, "rm x", 10)
        assert len(s.pending_list()) == 1
        row = s.decide(aid, "approve")
        assert row["status"] == "executing"
        s.finish(aid, True)
        assert len(s.pending_list()) == 0

    def test_expire(self, tmp_path):
        from datetime import datetime

        from my_jarvis.gateway.store import Store
        s = Store(tmp_path / "t.db")
        aid = s.add_pending("sess", Entrance.cli, "t", {}, RiskLevel.write, "s", 10)
        # 手动把过期时间改到过去
        s.conn.execute("UPDATE pending_actions SET expires_at=? WHERE action_id=?",
                       ("2000-01-01", aid))
        s.conn.commit()
        expired = s.expire_sweep()
        assert len(expired) == 1 and expired[0] == aid
        assert len(s.pending_list()) == 0

    def test_candidate_promote(self, tmp_path):
        from my_jarvis.gateway.store import Store
        s = Store(tmp_path / "t.db")
        cid = s.add_candidate("run_command", "echo hi", "测试候选")
        assert s.candidates("candidate")
        row = s.promote_candidate(cid)
        assert row["status"] == "active"


class TestRegistry:
    def test_load_builtin_script(self):
        import my_jarvis.scripts.registry as reg
        reg_scripts = [s for s in reg.load_scripts() if s.id == "is_workday"]
        assert reg_scripts, "builtin is_workday script should load"
        s = reg_scripts[0]
        assert s.is_active()
        assert s.fill_defaults({})["date"] == "today"

    def test_match(self):
        import my_jarvis.scripts.registry as reg
        scripts = reg.load_scripts()
        hit = reg.match_script("明天上班吗", scripts)
        assert hit is not None and hit.id == "is_workday"




class TestPromoteLoop:
    def test_promote_candidate_creates_workflow(self, tmp_path, monkeypatch):
        """沉淀闭环：DB 单命令候选 → 单步 inline 工作流 → 统一加载可见且 active。"""
        import my_jarvis.gateway.paths as paths
        import my_jarvis.scripts.registry as reg
        from my_jarvis.gateway.store import Store
        monkeypatch.setattr(paths, "SKILLS_DIR", tmp_path / "skills")
        monkeypatch.setattr(paths, "WORKFLOWS_DIR", tmp_path / "workflows")
        monkeypatch.setattr(paths, "SCRIPTS_DIR", tmp_path / "scripts")

        s = Store(tmp_path / "t.db")
        cid = s.add_candidate("run_command", "echo hello-promoted",
                              "create a test dir named promoted")
        sd = reg.promote_candidate(s, cid)
        assert sd.is_active() and sd.kind == "workflow"
        # 文件落盘（单步 inline 工作流形态）
        d = tmp_path / "workflows" / sd.id
        assert (d / "manifest.yaml").exists()
        assert "hello-promoted" in (d / "manifest.yaml").read_text()
        scripts = [n for n in sd.nodes if n.get("type") == "script"]
        assert len(scripts) == 1 and scripts[0]["script"]["text"] == "echo hello-promoted"
        # 统一加载可见（v2.2 起 promote 产物是工作流，走工作流注册表）
        from my_jarvis.workflow import load_workflows
        found = [x for x in load_workflows() if x.id == sd.id]
        assert found and found[0].is_active() and found[0].kind == "workflow"
        # DB 状态翻转
        assert s.candidates("active") and not s.candidates("candidate")

    def test_slugify_unique_and_safe(self):
        from my_jarvis.scripts.registry import _slugify
        a = _slugify("列出最新文件")
        b = _slugify("list newest files")
        assert a != b and a.startswith("flow-")
        assert b.startswith("list-newest-files")




class TestModelRouting:
    def test_model_for_custom_base_url(self, monkeypatch, tmp_path):
        """自定义 base_url → 返回绑定 client 的 Model 实例。"""
        import my_jarvis.agent.core as core
        import my_jarvis.gateway.paths as paths
        monkeypatch.setattr(paths, "CONFIG_DIR", tmp_path)
        (tmp_path / "jarvis.yaml").write_text(
            "models:\n  base_url: https://relay.example.com/v1\n"
            "  strong: { model: hy4 }\n  light: { model: hy3 }\n")
        monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
        core._CLIENTS.clear()
        from agents import OpenAIChatCompletionsModel
        m = core._model_for("strong")
        assert isinstance(m, OpenAIChatCompletionsModel)
        m2 = core._model_for("light")
        assert isinstance(m2, OpenAIChatCompletionsModel)
        assert m is not m2

    def test_model_for_per_alias_override(self, monkeypatch, tmp_path):
        import my_jarvis.agent.core as core
        import my_jarvis.gateway.paths as paths
        monkeypatch.setattr(paths, "CONFIG_DIR", tmp_path)
        (tmp_path / "jarvis.yaml").write_text(
            "models:\n  strong: { model: gpt-4.1 }\n"
            "  light: { model: hy3, base_url: https://other.example.com/v1 }\n")
        monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
        monkeypatch.delenv("OPENAI_BASE_URL", raising=False)
        core._CLIENTS.clear()
        from agents import OpenAIChatCompletionsModel
        # 官方端点（无 base_url）与自定义端点都返回显式 Model（调试钩子全覆盖）
        assert isinstance(core._model_for("strong"), OpenAIChatCompletionsModel)
        assert isinstance(core._model_for("light"), OpenAIChatCompletionsModel)
        assert core._resolve_route("strong")[0] == "gpt-4.1"
        assert core._resolve_route("light")[0] == "hy3"

    def test_client_shared_per_base_url(self, monkeypatch, tmp_path):
        import my_jarvis.agent.core as core
        import my_jarvis.gateway.paths as paths
        monkeypatch.setattr(paths, "CONFIG_DIR", tmp_path)
        (tmp_path / "jarvis.yaml").write_text(
            "models:\n  base_url: https://relay.example.com/v1\n"
            "  strong: { model: a }\n  light: { model: b }\n")
        monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
        core._CLIENTS.clear()
        core._model_for("strong"); core._model_for("light")
        assert len(core._CLIENTS) == 1

    def test_single_model_config_resolves_for_all_aliases(self, monkeypatch, tmp_path):
        """单模型配置（models.model）：所有别名都解析到同一模型；旧 strong/light 被忽略。"""
        import my_jarvis.agent.core as core
        import my_jarvis.gateway.paths as paths
        monkeypatch.setattr(paths, "CONFIG_DIR", tmp_path)
        (tmp_path / "jarvis.yaml").write_text(
            "models:\n  model: hy4\n  strong: { model: legacy-a }\n  light: { model: legacy-b }\n")
        monkeypatch.delenv("OPENAI_BASE_URL", raising=False)
        assert core._resolve_route("strong")[0] == "hy4"
        assert core._resolve_route("light")[0] == "hy4"
        # 旧配置（无 models.model）回退到别名模型
        (tmp_path / "jarvis.yaml").write_text(
            "models:\n  strong: { model: legacy-a }\n  light: { model: legacy-b }\n")
        assert core._resolve_route("strong")[0] == "legacy-a"
        assert core._resolve_route("light")[0] == "legacy-b"


class TestGatewayRouting:
    """多网关配置（models.gateways）：恰有一个 enabled 生效；agent 可指定网关。"""

    GW_YAML = (
        "models:\n"
        "  gateways:\n"
        "    - { name: relay-a, model: ma, base_url: 'https://a.example.com/v1', api_key_env: KEY_A, enabled: true }\n"
        "    - { name: relay-b, model: mb, base_url: 'https://b.example.com/v1', api_key_env: KEY_B, enabled: false }\n"
    )

    def _cfg(self, monkeypatch, tmp_path, text):
        from my_jarvis.agent import core
        from my_jarvis.gateway import paths

        monkeypatch.setattr(paths, "CONFIG_DIR", tmp_path)
        (tmp_path / "jarvis.yaml").write_text(text, encoding="utf-8")
        monkeypatch.delenv("OPENAI_BASE_URL", raising=False)
        return core

    def test_enabled_gateway_is_the_active_route(self, monkeypatch, tmp_path):
        core = self._cfg(monkeypatch, tmp_path, self.GW_YAML)
        monkeypatch.setenv("KEY_A", "ka")
        name, base_url, key, source, env = core._resolve_route("strong")
        assert (name, base_url) == ("ma", "https://a.example.com/v1")
        assert (key, source, env) == ("ka", "env:KEY_A", "KEY_A")

    def test_agent_can_pick_a_disabled_gateway_by_name(self, monkeypatch, tmp_path):
        """agent 定义 gateway: <name> 指定自己的网关（哪怕它没启用）。"""
        core = self._cfg(monkeypatch, tmp_path, self.GW_YAML)
        monkeypatch.setenv("KEY_B", "kb")
        name, base_url, _k, _s, env = core._resolve_route("strong", gateway="relay-b")
        assert (name, base_url, env) == ("mb", "https://b.example.com/v1", "KEY_B")

    def test_unknown_gateway_falls_back_to_enabled(self, monkeypatch, tmp_path):
        core = self._cfg(monkeypatch, tmp_path, self.GW_YAML)
        monkeypatch.setenv("KEY_A", "ka")
        assert core._resolve_route("strong", gateway="nope")[0] == "ma"

    def test_gateway_without_model_falls_back_to_legacy_model(
        self, monkeypatch, tmp_path
    ):
        core = self._cfg(
            monkeypatch, tmp_path,
            "models:\n  model: hy4\n"
            "  gateways:\n"
            "    - { name: g1, enabled: true }\n",
        )
        assert core._resolve_route("strong")[0] == "hy4"
        # 连 models.model 都没有 → 回退别名本身
        core2 = self._cfg(
            monkeypatch, tmp_path,
            "models:\n  gateways:\n    - { name: g1, enabled: true }\n",
        )
        assert core2._resolve_route("light")[0] == "light"

    def test_no_enabled_gateway_falls_back_to_legacy_flat(self, monkeypatch, tmp_path):
        core = self._cfg(
            monkeypatch, tmp_path,
            "models:\n  base_url: 'https://flat.example.com/v1'\n  model: mf\n"
            "  gateways:\n"
            "    - { name: g1, enabled: false }\n",
        )
        name, base_url, *_ = core._resolve_route("strong")
        assert (name, base_url) == ("mf", "https://flat.example.com/v1")

    def test_malformed_gateway_entries_are_dropped(self, monkeypatch, tmp_path):
        core = self._cfg(
            monkeypatch, tmp_path,
            "models:\n"
            "  gateways:\n"
            "    - { model: no-name, enabled: true }\n"
            "    - { name: dup, model: d1, enabled: true }\n"
            "    - { name: dup, model: d2, enabled: true }\n",
        )
        assert core._resolve_route("strong")[0] == "d1"
        assert [g["name"] for g in core._gateways_cfg()] == ["dup"]
        assert core._gateways_cfg()[0]["enabled"] is True

    def test_gateway_routes_lists_every_gateway(self, monkeypatch, tmp_path):
        import keyring as _kr

        core = self._cfg(monkeypatch, tmp_path, self.GW_YAML)
        monkeypatch.setenv("KEY_A", "ka")
        monkeypatch.delenv("OPENAI_API_KEY", raising=False)
        monkeypatch.setattr(_kr, "get_password", lambda *a, **k: None)
        routes = core.gateway_routes()
        assert [r["name"] for r in routes] == ["relay-a", "relay-b"]
        assert routes[0]["enabled"] is True and routes[1]["enabled"] is False
        assert routes[0]["has_key"] is True and routes[1]["has_key"] is False
        assert routes[0]["model"] == "ma"

    def test_gateway_env_names_registered_as_secret(self, monkeypatch, tmp_path):
        from my_jarvis.tools.base import SECRET_ENV_NAMES

        core = self._cfg(monkeypatch, tmp_path, self.GW_YAML)
        core._register_secret_env()
        assert {"KEY_A", "KEY_B"} <= SECRET_ENV_NAMES

    def test_per_gateway_keyring_key(self, monkeypatch, tmp_path):
        """网关专属钥匙串条目 gateway/<name>：各网关取各自的 key，互不串用。

        优先级：api_key_env 环境变量 → 网关专属条目 → OPENAI_API_KEY → 旧共享条目。
        """
        import keyring as _kr

        def fake_get(_svc, entry):
            return {"gateway/relay-a": "sk-a", "gateway/relay-b": "sk-b",
                    "openai_api_key": "sk-legacy"}.get(entry)

        monkeypatch.setattr(_kr, "get_password", fake_get)
        core = self._cfg(monkeypatch, tmp_path, self.GW_YAML)
        monkeypatch.delenv("KEY_A", raising=False)
        monkeypatch.delenv("KEY_B", raising=False)
        monkeypatch.delenv("OPENAI_API_KEY", raising=False)
        r = core._resolve_route("strong")
        assert (r[2], r[3]) == ("sk-a", "keyring:relay-a")
        r2 = core._resolve_route("strong", gateway="relay-b")
        assert (r2[2], r2[3]) == ("sk-b", "keyring:relay-b")
        # 两个网关的专属条目都没有 → 回退旧共享条目
        monkeypatch.setattr(_kr, "get_password",
                            lambda _s, e: "sk-legacy" if e == "openai_api_key" else None)
        r3 = core._resolve_route("strong", gateway="relay-b")
        assert (r3[2], r3[3]) == ("sk-legacy", "keyring")
        # api_key_env 命中时优先于网关专属条目
        monkeypatch.setattr(_kr, "get_password", fake_get)
        monkeypatch.setenv("KEY_A", "ka")
        assert core._resolve_route("strong")[3] == "env:KEY_A"


class TestExecBase:
    async def test_run_spec_shell(self):
        from my_jarvis.tools.base import ExecSpec, run_spec
        r = await run_spec(ExecSpec(kind="shell", script_text="echo hello"))
        assert r.ok and "hello" in r.stdout

    async def test_run_spec_timeout(self):
        from my_jarvis.tools.base import ExecSpec, run_spec
        r = await run_spec(ExecSpec(kind="shell", script_text="sleep 5", timeout=1))
        assert not r.ok and "timeout" in r.stderr


class TestModelItems:
    """models.items（模型定义五字段）+ 三级回退合成 + is_default 解析。"""

    def _cfg(self, monkeypatch, tmp_path, text):
        from my_jarvis.agent import core
        from my_jarvis.gateway import paths

        monkeypatch.setattr(paths, "CONFIG_DIR", tmp_path)
        (tmp_path / "jarvis.yaml").write_text(text, encoding="utf-8")
        monkeypatch.delenv("OPENAI_BASE_URL", raising=False)
        return core

    ITEMS_YAML = (
        "models:\n"
        "  items:\n"
        "    - { id: ds, provider: deepseek, model: deepseek-chat,"
        " base_url: 'https://api.deepseek.com/v1', is_default: true }\n"
        "    - { id: kimi, provider: moonshot, model: moonshot-v1-8k,"
        " base_url: 'https://api.moonshot.cn/v1', is_default: false }\n"
    )

    def test_items_are_the_primary_source(self, monkeypatch, tmp_path):
        core = self._cfg(monkeypatch, tmp_path, self.ITEMS_YAML)
        items = core._model_items()
        assert [it["id"] for it in items] == ["ds", "kimi"]
        assert items[0]["is_default"] is True and items[1]["is_default"] is False
        assert all(it["explicit"] for it in items)
        # 默认模型生效；agent 可用 model_id 指定另一个
        monkeypatch.setenv("OPENAI_API_KEY", "sk-x")
        assert core._resolve_route("strong")[0] == "deepseek-chat"
        r2 = core._resolve_route("strong", gateway="kimi")
        assert r2[0] == "moonshot-v1-8k" and r2[1] == "https://api.moonshot.cn/v1"
        # 未知 id → 回退默认
        assert core._resolve_route("strong", gateway="nope")[0] == "deepseek-chat"

    def test_legacy_gateways_synthesize_items(self, monkeypatch, tmp_path):
        core = self._cfg(monkeypatch, tmp_path, TestGatewayRouting.GW_YAML)
        items = core._model_items()
        assert [it["id"] for it in items] == ["relay-a", "relay-b"]
        assert items[0]["is_default"] and not items[1]["is_default"]
        assert all(it["explicit"] for it in items)

    def test_legacy_flat_synthesizes_single_default(self, monkeypatch, tmp_path):
        core = self._cfg(
            monkeypatch, tmp_path,
            "models:\n  model: hy4\n  base_url: 'https://flat.example.com/v1'\n",
        )
        items = core._model_items()
        assert len(items) == 1 and items[0]["id"] == "default"
        assert items[0]["is_default"] and items[0]["explicit"] is False

    def test_model_routes_expose_provider_labels(self, monkeypatch, tmp_path):
        import keyring as _kr
        core = self._cfg(monkeypatch, tmp_path, self.ITEMS_YAML)
        monkeypatch.setenv("OPENAI_API_KEY", "sk-x")
        monkeypatch.setattr(_kr, "get_password", lambda *a, **k: None)
        routes = core.model_routes()
        assert routes[0]["provider"] == "deepseek"
        assert routes[0]["provider_label"] == "DeepSeek"
        assert routes[0]["is_default"] is True
        assert "name" in routes[0] and "enabled" in routes[0]  # 兼容字段

    def test_no_default_falls_back_to_flat(self, monkeypatch, tmp_path):
        core = self._cfg(
            monkeypatch, tmp_path,
            "models:\n  base_url: 'https://flat.example.com/v1'\n  model: mf\n"
            "  gateways:\n    - { name: g1, enabled: false }\n",
        )
        name, base_url, *_ = core._resolve_route("strong")
        assert (name, base_url) == ("mf", "https://flat.example.com/v1")
