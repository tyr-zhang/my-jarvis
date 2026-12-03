"""权限引擎：rules > categories > default_policy；always:true 强制 confirm。

规则 match 类型：
  command  {pattern}            命令文本正则
  path     {pattern}            路径 glob
  script   {id}                 工作流 id（精确）
  shortcut {id}                 快捷指令 id（支持 glob）
  mcp      {server, tool}       连接器工具（两侧均支持 glob，缺省为 *）

命令分类模式库按平台提供（PlatformAdapter 注入）。
"""
from __future__ import annotations
from dataclasses import dataclass
from datetime import datetime, time as dtime
from enum import Enum
from fnmatch import fnmatch
from pathlib import Path
from typing import Any, Optional
import re
import yaml

from .protocol import Entrance, RiskLevel


class Decision(str, Enum):
    allow = "allow"
    confirm = "confirm"
    deny = "deny"


@dataclass
class Verdict:
    decision: Decision
    matched_rule: str
    reason: str


# ── 平台命令分类模式库（PlatformAdapter 的内置实现）──
CMD_PATTERNS: dict[str, dict[str, list[str]]] = {
    "darwin": {
        "readonly": [r"^ls\b", r"^cat\b", r"^head\b", r"^tail\b", r"^grep\b", r"^find\b", r"^ps\b",
                     r"^pwd$", r"^which\b", r"^stat\b", r"^file\b", r"^du\b", r"^df\b",
                     r"^git (status|log|diff|show|branch)\b", r"^echo\b", r"^date\b",
                     r"^uptime\b", r"^whoami\b", r"^id\b", r"^uname\b", r"^sw_vers\b", r"^hostname\b",
                     r"^system_profiler\b", r"^vm_stat\b", r"^top -l\b", r"^wc\b", r"^sort\b", r"^uniq\b"],
        "destructive": [r"\brm\b", r"^sudo\b", r"^kill\b", r"^pkill\b", r"^diskutil\b", r"^truncate\b",
                        r"^mkfs", r"^dd\b", r"^chmod 777", r"^mv\s+\S+\s+/dev/null"],
        "write": [r"^mv\b", r"^cp\b", r"^mkdir\b", r"^touch\b", r"^tee\b", r"^defaults write\b",
                  r"^open\b", r"^brew (install|uninstall)\b", r"^pip\w* install\b", r"^git (add|commit|push|checkout)\b"],
    },
    "windows": {
        "readonly": [r"^Get-ChildItem\b", r"^Get-Content\b", r"^Get-Process\b", r"^Get-Item\b",
                     r"^Select-String\b", r"^Get-Location$", r"^Get-Command\b",
                     r"^git (status|log|diff|show|branch)\b", r"^Write-Output\b"],
        "destructive": [r"^Remove-Item\b", r"^Stop-Process\b", r"^Format-Volume\b", r"^Remove-\w+", r"^Clear-\w+"],
        "write": [r"^Move-Item\b", r"^Copy-Item\b", r"^New-Item\b", r"^Set-Content\b",
                  r"^Start-Process\b", r"\bwinget (install|uninstall)\b"],
    },
}


def classify_command(cmd: str, platform: str = "darwin") -> RiskLevel:
    pats = CMD_PATTERNS.get(platform, CMD_PATTERNS["darwin"])
    for level in ("destructive", "write", "readonly"):
        for pat in pats[level]:
            if re.search(pat, cmd.strip()):
                return RiskLevel(level)
    return RiskLevel.write  # 未识别 → 按写操作处理（default_policy=confirm）


class PermissionEngine:
    """求值：rules(先命中先赢) → categories → default_policy；always 后置强制。

    规则来源两份：用户手写的 permissions.yaml（不动，保注释）+ 「始终允许」
    自动追加的 permissions.auto.yaml（同目录，缺失视为空）。主文件规则在前。

    入口信任（contexts.entrances.<e>.trust: full）：只放宽 write 类、来自
    categories/default_policy 的 confirm——network（MCP，可能对外发数据）不在
    放宽范围；显式 rule 命中的 confirm 是用户有意为之，不被降级；夜间窗口与
    destructive always 硬约束同样不受影响。
    """

    AUTO_HEADER = "# 由「始终允许」自动追加的规则，可手工删除整行\n"

    def __init__(self, config_path: Path, platform: str = "darwin"):
        self.config_path = Path(config_path)
        self.auto_path = self.config_path.with_name("permissions.auto.yaml")
        raw = yaml.safe_load(self.config_path.read_text(encoding="utf-8")) or {}
        self.cfg = raw
        self.platform = platform
        self.categories: dict[str, dict] = raw.get("categories", {})
        self.rules: list[dict] = list(raw.get("rules", []))
        self.contexts: dict = raw.get("contexts", {})
        self.rules.extend(self._load_auto_rules())

    def _load_auto_rules(self) -> list[dict]:
        if not self.auto_path.exists():
            return []
        try:
            raw = yaml.safe_load(self.auto_path.read_text(encoding="utf-8")) or {}
        except Exception:  # noqa: BLE001
            return []
        return list(raw.get("rules", []))

    def learn_allow(self, tool_call: dict[str, Any]) -> dict:
        """「始终允许」：按 tool_call 生成一条 allow 规则追加到 auto 文件并就地生效。"""
        rule = self._rule_for(tool_call)
        rules = self._load_auto_rules()
        rules.append(rule)
        body = yaml.safe_dump({"rules": rules}, allow_unicode=True, sort_keys=False)
        self.auto_path.write_text(self.AUTO_HEADER + body, encoding="utf-8")
        self.rules.append(rule)
        return rule

    @staticmethod
    def _rule_for(tool_call: dict[str, Any]) -> dict:
        if tool_call.get("shortcut_id"):
            return {"match": {"type": "shortcut", "id": tool_call["shortcut_id"]},
                    "policy": "allow"}
        if tool_call.get("mcp_server"):
            m: dict[str, Any] = {"type": "mcp", "server": tool_call["mcp_server"]}
            if tool_call.get("mcp_tool"):
                m["tool"] = tool_call["mcp_tool"]
            return {"match": m, "policy": "allow"}
        if tool_call.get("script_id"):
            return {"match": {"type": "script", "id": tool_call["script_id"]},
                    "policy": "allow"}
        cmd = (tool_call.get("command") or "").strip()
        if cmd:
            tok = re.escape(cmd.split()[0])
            return {"match": {"type": "command", "pattern": f"^{tok}\\b"},
                    "policy": "allow"}
        raise ValueError("该调用没有可学习的标识（无 command/shortcut/mcp/script）")

    # ── 主入口 ──
    def judge(self, tool_call: dict[str, Any], entrance: Entrance, now: Optional[datetime] = None) -> Verdict:
        now = now or datetime.now()
        risk = self._risk_of(tool_call)

        for rule in self.rules:
            hit, why = self._match_rule(rule.get("match", {}), tool_call, risk)
            if hit:
                v = Decision(rule["policy"])
                if self._in_night_window(now):
                    v = Decision.confirm
                v = self._enforce_always(v, risk)
                return Verdict(v, f"rule:{why}", f"matched rule {why}")

        cat = self.categories.get(risk.value, {})
        v = Decision(cat.get("policy", self.cfg.get("default_policy", "confirm")))
        if self._in_night_window(now):
            v = Decision.confirm
        elif (v == Decision.confirm and risk == RiskLevel.write
              and self._trust_of(entrance) == "full"):
            # 受信入口：类别级 confirm 降级放行（always 硬约束在下方后置强制）
            v = Decision.allow
            v = self._enforce_always(v, risk)
            return Verdict(v, f"trust:{entrance.value}",
                           f"trusted entrance {entrance.value}")
        v = self._enforce_always(v, risk)
        return Verdict(v, f"category:{risk.value}", f"category {risk.value}")

    # ── 内部 ──
    def _risk_of(self, tc: dict[str, Any]) -> RiskLevel:
        if tc.get("kind") == "script":
            return RiskLevel.script
        if tc.get("risk"):
            return RiskLevel(tc["risk"])
        cmd = tc.get("command") or tc.get("script_text") or ""
        return classify_command(cmd, self.platform)

    def _match_rule(self, m: dict, tc: dict, risk: RiskLevel) -> tuple[bool, str]:
        t = m.get("type")
        if t == "command":
            pat = m.get("pattern", "")
            return bool(re.search(pat, tc.get("command", ""))), f"command~/{pat}/"
        if t == "path":
            p = tc.get("path", "")
            if not p:
                return False, ""
            exp = str(Path(m.get("pattern", "")).expanduser())
            return fnmatch(str(Path(p).expanduser()), exp), f"path:{m.get('pattern')}"
        if t == "script":
            return tc.get("script_id") == m.get("id"), f"script:{m.get('id')}"
        if t == "shortcut":
            sid = tc.get("shortcut_id")
            if not sid:
                return False, ""
            return fnmatch(sid, m.get("id", "")), f"shortcut:{m.get('id')}"
        if t == "mcp":
            # 连接器工具：server + tool 皆支持通配；缺省侧视为匹配全部
            srv, tool = tc.get("mcp_server"), tc.get("mcp_tool")
            if not srv:
                return False, ""
            srv_pat, tool_pat = m.get("server", "*"), m.get("tool", "*")
            hit = fnmatch(srv, srv_pat) and fnmatch(tool or "", tool_pat)
            return hit, f"mcp:{srv_pat}/{tool_pat}"
        return False, ""

    def _trust_of(self, entrance: Entrance) -> str:
        return str(self.contexts.get("entrances", {}).get(entrance.value, {}).get("trust", ""))

    def always_confirms(self, risk: RiskLevel) -> bool:
        """destructive + always=true：硬确认，任何豁免（会话/运行/学习前已批准）都不越过。"""
        return risk == RiskLevel.destructive and bool(
            self.categories.get("destructive", {}).get("always"))

    def _enforce_always(self, v: Decision, risk: RiskLevel) -> Decision:
        if risk == RiskLevel.destructive:
            cat = self.categories.get("destructive", {})
            if cat.get("always"):
                return Decision.confirm
        return v

    def _in_night_window(self, now: datetime) -> bool:
        for sch in self.contexts.get("schedules", []):
            try:
                a, b = sch["range"].split("-")
                ha, ma = map(int, a.split(":")); hb, mb = map(int, b.split(":"))
                t = now.time()
                lo, hi = dtime(ha, ma), dtime(hb, mb)
                crossed = lo <= t <= hi if lo <= hi else (t >= lo or t <= hi)
                if crossed and sch.get("override", {}).get("default_policy") == "confirm":
                    return True
            except Exception:
                continue
        return False
