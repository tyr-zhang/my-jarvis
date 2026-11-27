"""技能注册器：原子能力（单动作 + 参数 + 风险级）。

技能形态：
- v2 标准形态：manifest.exec {type, script_text, risk}
- legacy 形态（v1.1 脚本/SOP 自动迁移）：entry 指向 run.py/run.sh，params 经 JARVIS_PARAMS
两者的统一 duck-type 接口（id/description/params/steps/kind/is_active/fill_defaults）
供 scripts 包的兼容加载器与 agent 工具注册复用。
"""
from __future__ import annotations
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from my_jarvis.tools.base import ExecSpec, run_spec

EXEC_TYPES = ("shell", "applescript", "jxa", "browser", "playwright")
RISK_LEVELS = ("readonly", "write", "destructive", "network")


@dataclass
class SkillDef:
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
    def steps(self) -> list:  # 兼容接口：技能无步骤
        return []

    @property
    def kind(self) -> str:
        return "skill"

    @property
    def exec(self) -> dict:
        return self.manifest.get("exec") or {}

    @property
    def entry(self) -> str:
        return self.manifest.get("entry", "run.sh")

    def is_active(self) -> bool:
        return self.manifest.get("status") == "active"

    def fill_defaults(self, given: dict) -> dict:
        merged = {}
        for name, spec in self.params.items():
            if name in given:
                merged[name] = given[name]
            elif "default" in spec:
                merged[name] = spec["default"]
        return merged

    def missing_required(self, given: dict) -> list[str]:
        return [n for n, s in self.params.items()
                if s.get("required") and n not in given and "default" not in s]


def classify(manifest: dict) -> str:
    """manifest → skill | workflow（v1.1 数据自动分流：有 steps 即工作流）。"""
    if manifest.get("kind") in ("skill", "workflow"):
        return manifest["kind"]
    return "workflow" if manifest.get("steps") else "skill"


def _source_dirs() -> list[Path]:
    """加载源（先用户后内置，同 id 先到先得）。"""
    import my_jarvis.gateway.paths as paths
    builtin = Path(__file__).parent.parent.parent / "scripts"
    return [paths.SKILLS_DIR, paths.WORKFLOWS_DIR, paths.SCRIPTS_DIR, builtin]


def load_skills() -> list[SkillDef]:
    out, seen = [], set()
    for base in _source_dirs():
        if not base.exists():
            continue
        for mf in sorted(base.glob("*/manifest.yaml")):
            try:
                m = yaml.safe_load(mf.read_text())
                if not m or m.get("id") in seen or classify(m) != "skill":
                    continue
                seen.add(m.get("id"))
                out.append(SkillDef(m, mf.parent))
            except Exception:
                continue
    return out


def get_skill(skill_id: str) -> SkillDef | None:
    return next((s for s in load_skills() if s.id == skill_id), None)


# ── 校验与落盘 ──

def validate_skill(data: dict) -> list[str]:
    errs = []
    if not data.get("description"):
        errs.append("description 必填")
    ex = data.get("exec")
    if ex is None:
        if not data.get("entry"):  # legacy 形态由转正路径生成，手动新建必须有 exec
            errs.append("exec 必填（type/script_text/risk）")
    else:
        if ex.get("type") not in EXEC_TYPES:
            errs.append(f"exec.type 须为 {'/'.join(EXEC_TYPES)}")
        if not ex.get("script_text"):
            errs.append("exec.script_text 必填")
        if ex.get("risk") and ex.get("risk") not in RISK_LEVELS:
            errs.append(f"exec.risk 须为 {'/'.join(RISK_LEVELS)}")
    for name, spec in (data.get("params") or {}).items():
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
            errs.append(f"参数名 {name!r} 不合法")
        if spec and spec.get("type") not in (None, "string", "integer", "number", "boolean"):
            errs.append(f"参数 {name}.type 须为 string/integer/number/boolean")
    return errs


def write_skill(skill_id: str, data: dict) -> SkillDef:
    import my_jarvis.gateway.paths as paths
    target = paths.SKILLS_DIR / skill_id
    target.mkdir(parents=True, exist_ok=True)
    manifest = {
        "id": skill_id,
        "kind": "skill",
        "version": int(data.get("version", 1)),
        "description": data.get("description", ""),
        "trigger_examples": data.get("trigger_examples") or [],
        "params": data.get("params") or {},
        "exec": data.get("exec") or {},
        "timeout": int(data.get("timeout", 120)),
        "status": data.get("status", "candidate"),
        "created_from": data.get("created_from", "manual"),
    }
    if not manifest["exec"]:  # legacy 单文件形态
        manifest.pop("exec")
        manifest["entry"] = data.get("entry", "run.sh")
        (target / "run.sh").write_text(
            "#!/bin/bash\n# 技能（script 形态）\nset -euo pipefail\n"
            + (data.get("script_text", "echo 'empty'")).strip() + "\n")
        (target / "run.sh").chmod(0o755)
    (target / "manifest.yaml").write_text(
        yaml.safe_dump(manifest, allow_unicode=True, sort_keys=False))
    return get_skill(skill_id) or SkillDef(manifest, target)


def update_skill(skill_id: str, data: dict) -> SkillDef | None:
    s = get_skill(skill_id)
    if s is None:
        return None
    merged = {**s.manifest, **{k: v for k, v in data.items() if v is not None},
              "id": skill_id, "version": int(s.manifest.get("version", 1)) + 1}
    errs = validate_skill(merged)
    if errs:
        raise ValueError("; ".join(errs))
    return write_skill(skill_id, merged)


def delete_skill(skill_id: str) -> bool:
    import shutil
    import my_jarvis.gateway.paths as paths
    s = get_skill(skill_id)
    if s is None or s.root.parent not in (paths.SKILLS_DIR, paths.WORKFLOWS_DIR,
                                          paths.SCRIPTS_DIR):
        return False
    shutil.rmtree(s.root)
    return True


def render(text: str, variables: dict) -> str:
    """{{params.x}} / {{steps.y.output}} 模板注入（未知变量原样保留）。"""
    out = text
    for k, v in variables.items():
        out = out.replace("{{" + k + "}}", str(v))
    return out


async def execute_skill(s: SkillDef, params: dict, mode: str = "full") -> dict:
    """执行技能单动作。

    mode=dry：仅实际执行 risk=readonly 的动作，其余跳过（演练语义）。
    返回 {ok, executed, output}。
    """
    merged = s.fill_defaults(params)
    if s.exec:
        et = s.exec.get("type", "shell")
        # {{params.x}} 与裸 {{x}} 两种占位都支持
        variables = {**{f"params.{k}": v for k, v in merged.items()}, **merged}
        script = render(s.exec.get("script_text", ""), variables)
        risk = s.exec.get("risk", "write")
        if mode == "dry" and risk != "readonly":
            return {"ok": None, "executed": False,
                    "output": f"[演练跳过 risk={risk}] {script[:200]}"}
        result = await run_spec(ExecSpec(kind=et, script_text=script,
                                          timeout=int(s.manifest.get("timeout", 120))))
        return {"ok": result.ok, "executed": True, "output": result.brief(limit=1500),
                "stdout": result.stdout.strip()[-2000:],  # 模板注入用纯 stdout
                "exit_code": result.exit_code, "duration_ms": result.duration_ms}
    # legacy entry 文件
    script_path = s.root / s.entry
    runner = f'python3 "{script_path}"' if script_path.suffix == ".py" else f'bash "{script_path}"'
    env_prefix = f"JARVIS_PARAMS='{json.dumps(merged, ensure_ascii=False)}' "
    result = await run_spec(ExecSpec(kind="shell", script_text=env_prefix + runner,
                                     timeout=int(s.manifest.get("timeout", 300))))
    return {"ok": result.ok, "executed": True, "output": result.brief(limit=1500),
            "stdout": result.stdout.strip()[-2000:],
            "exit_code": result.exit_code, "duration_ms": result.duration_ms}
