"""SOP/脚本注册器：manifest → 动态 function tool + 意图匹配 + 管理面 CRUD。

v1.1 起支持两种形态：
- kind=script（legacy）：entry 指向 run.py / run.sh，参数经 JARVIS_PARAMS 环境变量
- kind=sop：steps[] 多步骤流程，每步 {name, kind, script_text, risk}，
  全局参数 {{param}} 模板注入，顺序执行、失败即停
"""
from __future__ import annotations
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml
from agents import function_tool

from my_jarvis.tools.base import ExecSpec, run_spec

STEP_KINDS = ("shell", "applescript", "jxa", "playwright")
RISK_LEVELS = ("readonly", "write", "destructive", "network")


@dataclass
class ScriptDef:
    manifest: dict[str, Any]
    root: Path

    @property
    def id(self) -> str:
        return self.manifest["id"]

    @property
    def description(self) -> str:
        return self.manifest.get("description", "")

    @property
    def params(self) -> dict:
        return self.manifest.get("params", {})

    @property
    def steps(self) -> list[dict]:
        return self.manifest.get("steps") or []

    @property
    def kind(self) -> str:
        if self.manifest.get("kind"):
            return self.manifest["kind"]
        return "sop" if self.steps else "script"

    def is_active(self) -> bool:
        return self.manifest.get("status") == "active"

    def fill_defaults(self, given: dict) -> dict:
        """参数合并：只读/dry_run 参数用默认；实际生效参数缺失交给调用方反问。"""
        merged = {}
        for name, spec in self.params.items():
            if name in given:
                merged[name] = given[name]
            elif "default" in spec:
                merged[name] = spec["default"]
        return merged

    def missing_required(self, given: dict) -> list[str]:
        """实际生效参数（无默认且必填）缺失清单。"""
        miss = []
        for name, spec in self.params.items():
            if spec.get("required") and name not in given and "default" not in spec:
                miss.append(name)
        return miss


def load_scripts() -> list[ScriptDef]:
    """加载用户 SOP/脚本（~/.my-jarvis/scripts，优先）+ 内置（随包分发）。

    同 id 时用户目录覆盖内置（禁用内置 = 用户目录放同 id 禁用副本）。
    """
    import my_jarvis.gateway.paths as paths
    builtin = Path(__file__).parent.parent.parent / "scripts"
    out, seen = [], set()
    for base in (paths.SCRIPTS_DIR, builtin):
        if not base.exists():
            continue
        for mf in sorted(base.glob("*/manifest.yaml")):
            try:
                m = yaml.safe_load(mf.read_text())
                if m.get("id") in seen:
                    continue
                seen.add(m.get("id"))
                out.append(ScriptDef(m, mf.parent))
            except Exception:
                continue
    return out


def get_script(script_id: str) -> ScriptDef | None:
    return next((s for s in load_scripts() if s.id == script_id), None)


# ── SOP manifest 校验与落盘 ──

def validate_sop(data: dict) -> list[str]:
    """结构校验，返回错误清单（空 = 通过）。"""
    errs = []
    if not data.get("description"):
        errs.append("description 必填")
    steps = data.get("steps")
    if steps is not None:
        if not isinstance(steps, list) or not steps:
            errs.append("steps 须为非空数组")
        else:
            for i, st in enumerate(steps):
                if not isinstance(st, dict):
                    errs.append(f"steps[{i}] 须为对象")
                    continue
                if st.get("kind") not in STEP_KINDS:
                    errs.append(f"steps[{i}].kind 须为 {'/'.join(STEP_KINDS)}")
                if not st.get("script_text"):
                    errs.append(f"steps[{i}].script_text 必填")
                if st.get("risk") and st.get("risk") not in RISK_LEVELS:
                    errs.append(f"steps[{i}].risk 须为 {'/'.join(RISK_LEVELS)}")
    for name, spec in (data.get("params") or {}).items():
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
            errs.append(f"参数名 {name!r} 不合法（须为合法标识符，用于 {{param}} 占位）")
        if spec and spec.get("type") not in (None, "string", "integer", "number", "boolean"):
            errs.append(f"参数 {name}.type 须为 string/integer/number/boolean")
    return errs


def _render(text: str, params: dict) -> str:
    """{{param}} 模板注入（未定义参数原样保留，便于提示缺失）。"""
    out = text
    for k, v in params.items():
        out = out.replace("{{" + k + "}}", str(v))
    return out


async def run_sop_steps(s: ScriptDef, params: dict) -> str:
    """顺序执行 steps，失败即停；输出逐步汇总。"""
    parts = []
    for i, st in enumerate(s.steps):
        name = st.get("name") or f"step-{i + 1}"
        script = _render(st.get("script_text", ""), params)
        if re.search(r"\{\{[A-Za-z_][A-Za-z0-9_]*\}\}", script):
            missing = re.findall(r"\{\{([A-Za-z_][A-Za-z0-9_]*)\}\}", script)
            params_def = {k for k in params} | set(s.fill_defaults({}))
            lack = [m for m in missing if m not in params_def]
            if lack:
                parts.append(f"[{i + 1}/{len(s.steps)}] {name}: 缺少参数 {lack}，中止")
                break
        result = await run_spec(ExecSpec(kind=st.get("kind", "shell"), script_text=script,
                                         timeout=int(st.get("timeout", 60))))
        status = "OK" if result.ok else "FAIL"
        parts.append(f"[{i + 1}/{len(s.steps)}] {name} → {status} (exit={result.exit_code})")
        parts.append(result.brief(limit=1500))
        if not result.ok:
            parts.append("流程中止：后续步骤未执行")
            break
    return "\n".join(parts)


async def test_sop(s: ScriptDef, params: dict, mode: str = "dry") -> dict:
    """试跑：dry 只实际执行 readonly 步骤（其余跳过列出）；full 全量执行（仅限 active SOP）。

    返回 {steps: [{name, executed, ok, output}], ok}。
    """
    if mode == "full" and not s.is_active():
        return {"error": "full 试跑仅限已转正的 SOP（candidate 无执行权限）"}
    merged = s.fill_defaults(params)
    out_steps, all_ok = [], True
    for i, st in enumerate(s.steps):
        name = st.get("name") or f"step-{i + 1}"
        risk = st.get("risk", "write")
        script = _render(st.get("script_text", ""), merged)
        if mode == "dry" and risk != "readonly":
            out_steps.append({"name": name, "executed": False, "ok": None,
                              "output": f"[演练跳过 risk={risk}] {script[:200]}"})
            continue
        result = await run_spec(ExecSpec(kind=st.get("kind", "shell"), script_text=script,
                                         timeout=int(st.get("timeout", 60))))
        out_steps.append({"name": name, "executed": True, "ok": result.ok,
                          "output": result.brief(limit=1200)})
        all_ok = all_ok and result.ok
        if not result.ok:
            break
    return {"steps": out_steps, "ok": all_ok, "mode": mode, "params": merged}


def write_sop(script_id: str, data: dict) -> ScriptDef:
    """写入用户目录 SOP（新建/更新均走此），manifest 结构化落盘。"""
    import my_jarvis.gateway.paths as paths
    target = paths.SCRIPTS_DIR / script_id
    target.mkdir(parents=True, exist_ok=True)
    manifest = {
        "id": script_id,
        "version": int(data.get("version", 1)) + (1 if data.get("_bump_version") else 0),
        "kind": data.get("kind", "sop" if data.get("steps") else "script"),
        "description": data.get("description", ""),
        "trigger_examples": data.get("trigger_examples") or [],
        "params": data.get("params") or {},
        "steps": data.get("steps") or [],
        "permissions": data.get("permissions") or {"category": "write", "paths": [], "commands": []},
        "timeout": int(data.get("timeout", 300)),
        "status": data.get("status", "candidate"),
        "created_from": data.get("created_from", "manual"),
    }
    if not manifest["steps"]:  # legacy 单文件脚本
        manifest.pop("steps")
        manifest["entry"] = data.get("entry", "run.sh")
        # script_text 作为 run.sh 内容
        (target / "run.sh").write_text(
            "#!/bin/bash\n# SOP 手动编排（script 形态）\nset -euo pipefail\n"
            + (data.get("script_text", "echo 'empty'")).strip() + "\n")
        (target / "run.sh").chmod(0o755)
    (target / "manifest.yaml").write_text(
        yaml.safe_dump(manifest, allow_unicode=True, sort_keys=False))
    return get_script(script_id) or ScriptDef(manifest, target)


def update_sop(script_id: str, data: dict) -> ScriptDef | None:
    """更新已存在 SOP：合并现有 manifest，版本 +1。"""
    s = get_script(script_id)
    if s is None:
        return None
    merged = {**s.manifest, **{k: v for k, v in data.items() if v is not None},
              "id": script_id, "_bump_version": True}
    errs = validate_sop(merged)
    if errs:
        raise ValueError("; ".join(errs))
    # 内置 SOP 更新 = 写用户副本（覆盖生效）
    return write_sop(script_id, merged)


def delete_sop(script_id: str) -> bool:
    """删除用户目录 SOP（内置不可删，只能禁用）。"""
    import shutil
    import my_jarvis.gateway.paths as paths
    s = get_script(script_id)
    if s is None or s.root.parent != paths.SCRIPTS_DIR:
        return False
    shutil.rmtree(s.root)
    return True


def set_script_status(script_id: str, status: str) -> ScriptDef | None:
    """启用/禁用：用户目录内改 manifest；内置脚本则拷贝副本到用户目录再改。"""
    if status not in ("active", "disabled"):
        raise ValueError(f"invalid status: {status}")
    import shutil
    import my_jarvis.gateway.paths as paths

    scripts = {s.id: s for s in load_scripts()}
    s = scripts.get(script_id)
    if s is None:
        return None

    if s.root.parent != paths.SCRIPTS_DIR:
        # 内置脚本：整体拷贝到用户目录（用户副本生效，同 id 覆盖内置）
        target = paths.SCRIPTS_DIR / script_id
        target.mkdir(parents=True, exist_ok=True)
        for f in s.root.iterdir():
            if f.is_file():
                shutil.copy2(f, target / f.name)
        s = ScriptDef({**s.manifest, "status": status}, target)
    else:
        s.manifest["status"] = status

    (s.root / "manifest.yaml").write_text(
        yaml.safe_dump(s.manifest, allow_unicode=True, sort_keys=False))
    return s


def match_script(text: str, scripts: list[ScriptDef]) -> ScriptDef | None:
    """SOP 命中优先：description + trigger_examples 关键词粗匹配（语义匹配后续升级）。"""
    best, best_score = None, 0
    for s in scripts:
        if not s.is_active():
            continue
        words = {w.strip("，。！？.,!?") for w in s.manifest.get("trigger_examples", [])}
        words.add(s.description)
        score = sum(1 for w in words if w and w in text)
        if score > best_score:
            best, best_score = s, score
    return best


def candidate_from_session(store, session_id: str) -> dict | None:
    """从审计库提炼候选 SOP：取该会话执行成功的命令类调用 → steps。

    执行结果（exit_code）由 exec_guarded 回填，exit_code=0 即成功步骤。
    """
    rows = store.conn.execute(
        "SELECT * FROM audit_log WHERE session_id=? AND tool_name IN "
        "('run_command','run_applescript') AND exit_code=0 ORDER BY id",
        (session_id,)).fetchall()
    if not rows:
        return None
    steps = []
    for r in rows:
        try:
            params = json.loads(r["params_json"] or "{}")
        except Exception:
            params = {}
        script = params.get("command") or params.get("script_text") or ""
        if not script:
            continue
        steps.append({"name": r["tool_name"], "kind": "applescript" if r["tool_name"] == "run_applescript" else "shell",
                      "script_text": script, "risk": "write"})
    if not steps:
        return None
    cid = store.add_candidate("session_capture", "\n".join(s["script_text"] for s in steps),
                              f"从会话 {session_id} 提炼（{len(steps)} 步）",
                              created_from_session=session_id,
                              steps=steps, params={}, kind="sop")
    return store.candidate(cid)


def promote_candidate(store, cid: str) -> ScriptDef:
    """候选模板转正：DB 记录 → 用户脚本目录 → active。

    飞轮最后一环：agent 沉淀候选 → 人工审核调用本函数 → 成为可执行 SOP/脚本。
    """
    row = store.promote_candidate(cid)
    if row is None:
        raise KeyError(f"candidate {cid} not found")

    sid = _slugify(row["description"] or f"candidate-{cid[:8]}")
    data = {
        "id": sid,
        "description": row["description"],
        "trigger_examples": [row["description"]],
        "params": row.get("params_json") or {},
        "steps": row.get("steps_json") or [],
        "permissions": {"category": "write", "paths": [], "commands": []},
        "timeout": 300,
        "status": "active",
        "created_from": f"candidate:{cid}",
    }
    if not data["steps"]:
        data["script_text"] = row["script_text"]  # legacy 单命令形态
    s = write_sop(sid, data)
    if s is None:
        raise RuntimeError(f"promoted script {sid} not found after write")
    return s


def _slugify(text: str) -> str:
    """描述 → 脚本 id（中文转拼音不可靠，取可读 ASCII + 短哈希保底唯一）。"""
    import hashlib
    import re
    ascii_part = re.sub(r"[^a-zA-Z0-9]+", "-", text).strip("-").lower()[:32]
    digest = hashlib.md5(text.encode()).hexdigest()[:6]
    return f"{ascii_part or 'script'}-{digest}"


def build_script_tools(scripts: list[ScriptDef]) -> list:
    """把 active SOP/脚本 包装成 function tools（经 run_script 权限路径）。"""
    by_id = {s.id: s for s in scripts if s.is_active()}

    @function_tool
    async def run_script(script_id: str, params_json: str = "{}") -> str:
        """执行一个已注册的 SOP 流程或固化脚本。

        script_id: SOP/脚本 id
        params_json: 参数 JSON 字符串
        """
        from my_jarvis.tools.context import CURRENT_CTX, guard
        s = by_id.get(script_id)
        if not s:
            return f"SOP/脚本 {script_id} 不存在或未转正"
        params = s.fill_defaults(json.loads(params_json or "{}"))
        miss = s.missing_required(json.loads(params_json or "{}"))
        if miss:
            return f"缺少必填参数: {miss}（请向用户询问后补充）"
        row_id = await guard({"tool": "run_script", "kind": "script", "script_id": script_id,
                              "command": f"run_script {script_id}"},
                             f"执行 SOP {script_id}({s.description})")
        ctx = CURRENT_CTX.get()
        if ctx is not None and row_id:
            ctx.store.audit_set_result(row_id, 0, 0)  # 权限事件行；实际执行单独审计

        if s.steps:  # SOP：逐步执行
            out = await run_sop_steps(s, params)
            if ctx is not None:
                ctx.store.audit("system", ctx.session_id, "run_sop",
                                {"script_id": script_id, "params": params}, "allow",
                                "script:sop")
            return out
        # legacy：entry 文件执行
        entry = s.manifest.get("entry", "run.py")
        script = s.root / entry
        timeout = int(s.manifest.get("timeout", 300))
        runner = f'python3 "{script}"' if script.suffix == ".py" else f'bash "{script}"'
        params_json = json.dumps(params, ensure_ascii=False)
        env_prefix = f"JARVIS_PARAMS='{params_json}' "
        result = await run_spec(ExecSpec(kind="shell", script_text=env_prefix + runner, timeout=timeout))
        return result.brief()

    return [run_script]
