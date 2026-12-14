"""工作流流程定义（JBPM 风格）：节点（nodes）+ 连线（next/transitions）。

节点类型：
- start / end                 流程起止
- script                      执行脚本 {kind: shell|applescript|jxa|browser, text, risk}
- llm                         LLM 推理 {prompt, output?}
- skill                       按技能方法论执行 {skill, task?, output?}
- shortcut                    执行快捷指令 {shortcut, params?, output?}
- connector                   调连接器（MCP）工具 {connector, tool, arguments?, output?}
- human                       人工任务（确认队列）{summary, timeout_min?}
- exclusive                   排他网关 {transitions: [{when?, to, default?}]}
- parallel                    并行网关 {branches: [startNodeId...], join: nodeId}

任务节点通过 `next` 指定后继；exclusive 通过 transitions 条件分支；
parallel 各分支链式执行直至 `join` 节点，全部完成后从 join 继续。
变量：{{params.x}}、{{steps.<nodeId>.output}}、{{env.xxx}}。

注意：script 节点在引擎内直接执行（工作流已在入口整体确认一次）；而 shortcut 与
connector 节点各自过一次权限引擎——前者复用快捷指令自身的风险等级，后者是对外
网络副作用，不能被工作流的一次性确认代偿。

兼容：旧 v2 的 steps[]（inline/agent/confirm/if/parallel/entry）在加载时自动
转换为等价节点图；保存新格式后不再回写 steps。
"""
from __future__ import annotations

import re
from typing import Any

NODE_TYPES = ("start", "end", "script", "llm", "skill", "shortcut", "connector",
              "human", "exclusive", "parallel")
TASK_TYPES = ("script", "llm", "skill", "shortcut", "connector", "human")
SCRIPT_KINDS = ("shell", "applescript", "jxa", "browser", "playwright", "entry",
                "builtin")
RISK_LEVELS = ("readonly", "write", "destructive", "network")
_ID_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_-]{0,63}$")


def validate_process(data: dict) -> list[str]:
    errs: list[str] = []
    if not data.get("description"):
        errs.append("description 必填")
    nodes = data.get("nodes")
    if not isinstance(nodes, list) or not nodes:
        errs.append("nodes 须为非空数组")
        return errs

    ids: set[str] = set()
    by_id: dict[str, dict] = {}
    for i, n in enumerate(nodes):
        if not isinstance(n, dict):
            errs.append(f"nodes[{i}] 须为对象")
            continue
        nid = n.get("id")
        if not nid or not _ID_RE.match(str(nid)):
            errs.append(f"nodes[{i}].id 必填（字母开头，字母数字下划线连字符）")
            continue
        if nid in ids:
            errs.append(f"节点 id 重复: {nid}")
            continue
        ids.add(nid)
        by_id[nid] = n
        t = n.get("type")
        if t not in NODE_TYPES:
            errs.append(f"节点 {nid}.type 须为 {'/'.join(NODE_TYPES)}")
            continue
        if t == "script":
            s = n.get("script") or {}
            if not isinstance(s, dict):
                errs.append(f"节点 {nid}.script 须为对象")
            else:
                if s.get("kind") not in SCRIPT_KINDS:
                    errs.append(f"节点 {nid}.script.kind 须为 {'/'.join(SCRIPT_KINDS)}")
                if not s.get("text"):
                    errs.append(f"节点 {nid}.script.text 必填")
                if s.get("args") is not None and (
                        not isinstance(s["args"], list)
                        or not all(isinstance(a, str) for a in s["args"])):
                    errs.append(f"节点 {nid}.script.args 须为字符串数组")
                if s.get("risk") and s["risk"] not in RISK_LEVELS:
                    errs.append(f"节点 {nid}.script.risk 须为 {'/'.join(RISK_LEVELS)}")
                codes = s.get("allowed_exit_codes")
                if codes is not None and (
                    not isinstance(codes, list)
                    or any(
                        isinstance(code, bool)
                        or not isinstance(code, int)
                        or code < 0
                        or code > 255
                        for code in codes
                    )
                ):
                    errs.append(
                        f"节点 {nid}.script.allowed_exit_codes 须为 0-255 的整数数组")
        elif t == "llm":
            if not n.get("prompt"):
                errs.append(f"节点 {nid}.prompt 必填")
        elif t == "skill":
            if not n.get("skill"):
                errs.append(f"节点 {nid}.skill 必填（技能名）")
        elif t == "shortcut":
            if not n.get("shortcut"):
                errs.append(f"节点 {nid}.shortcut 必填（快捷指令 id）")
            if n.get("params") is not None and not isinstance(n["params"], dict):
                errs.append(f"节点 {nid}.params 须为对象")
        elif t == "connector":
            if not n.get("connector"):
                errs.append(f"节点 {nid}.connector 必填（连接器 id）")
            if not n.get("tool"):
                errs.append(f"节点 {nid}.tool 必填（连接器暴露的工具名）")
            if n.get("arguments") is not None and not isinstance(n["arguments"], dict):
                errs.append(f"节点 {nid}.arguments 须为对象")
        elif t == "human":
            if not n.get("summary"):
                errs.append(f"节点 {nid}.summary 必填（发给用户的确认说明）")
        elif t == "exclusive":
            trs = n.get("transitions")
            if not isinstance(trs, list) or not trs:
                errs.append(f"节点 {nid}.transitions 须为非空数组")
            else:
                for j, tr in enumerate(trs):
                    if not isinstance(tr, dict) or not tr.get("to"):
                        errs.append(f"节点 {nid}.transitions[{j}].to 必填")
                        continue
                    if not tr.get("default") and not tr.get("when"):
                        errs.append(f"节点 {nid}.transitions[{j}] 须有 when 或 default")
        elif t == "parallel":
            br = n.get("branches")
            if not isinstance(br, list) or len(br) < 2:
                errs.append(f"节点 {nid}.branches 须为至少 2 条的起始节点数组")
            if not n.get("join"):
                errs.append(f"节点 {nid}.join 必填（并行汇合节点）")

    starts = [n for n in nodes if isinstance(n, dict) and n.get("type") == "start"]
    if len(starts) != 1:
        errs.append(f"须有且仅有一个 start 节点（当前 {len(starts)} 个）")
    ends = [n for n in nodes if isinstance(n, dict) and n.get("type") == "end"]
    if not ends:
        errs.append("至少需要一个 end 节点")

    def check_ref(nid: str, ref: Any, what: str) -> None:
        if ref and ref not in ids:
            errs.append(f"{nid}.{what} 指向不存在的节点: {ref}")

    for nid, n in by_id.items():
        t = n.get("type")
        if t in TASK_TYPES:
            nxt = n.get("next")
            if not nxt:
                errs.append(f"任务节点 {nid} 须有 next（或显式连到 end）")
            check_ref(nid, nxt, "next")
        elif t == "exclusive":
            for j, tr in enumerate(n.get("transitions") or []):
                if isinstance(tr, dict):
                    check_ref(nid, tr.get("to"), f"transitions[{j}].to")
        elif t == "parallel":
            for j, b in enumerate(n.get("branches") or []):
                check_ref(nid, b, f"branches[{j}]")
            check_ref(nid, n.get("join"), "join")
    return errs


def steps_to_nodes(steps: list) -> dict:
    """v2 steps → 等价节点图。build/emit 返回 (首节点 id, 出口尾巴列表)。"""
    nodes: list[dict] = []
    by_id: dict[str, dict] = {}
    counter = {"n": 0}

    def nid(prefix: str) -> str:
        while True:
            counter["n"] += 1
            cand = f"{prefix}-{counter['n']}"
            if cand not in by_id:
                return cand

    def add(n: dict) -> dict:
        nodes.append(n)
        by_id[n["id"]] = n
        return n

    def link(tails: list[dict], target: dict) -> None:
        for t in tails:
            if not t.get("next"):
                t["next"] = target["id"]

    def build(st: dict) -> tuple[str | None, list[dict]]:
        if "inline" in st:
            sc = {**{"kind": "shell", "risk": "write"}, **st["inline"]}
            if "script_text" in sc:
                sc["text"] = sc.pop("script_text")
            n = add({"id": st.get("id") or nid("script"), "type": "script", "script": sc})
            return n["id"], [n]
        if "entry" in st:
            n = add({"id": st.get("id") or nid("script"), "type": "script",
                     "script": {"kind": "entry", "text": st["entry"], "risk": "write"}})
            return n["id"], [n]
        if "builtin" in st:
            n = add({"id": st.get("id") or nid("script"), "type": "script",
                     "script": {"kind": "builtin", "text": st["builtin"],
                                "args": st.get("args") or [],
                                "risk": st.get("risk") or "write"}})
            return n["id"], [n]
        if "agent" in st:
            n = {"id": st.get("id") or nid("llm"), "type": "llm", "prompt": st["agent"]}
            if st.get("output"):
                n["output"] = st["output"]
            add(n)
            return n["id"], [n]
        if "confirm" in st:
            n = add({"id": st.get("id") or nid("human"), "type": "human",
                     "summary": st["confirm"]})
            return n["id"], [n]
        if "if" in st:
            gw = add({"id": st.get("id") or nid("gw"), "type": "exclusive",
                      "transitions": []})
            t_first, t_tails = emit(st.get("then") or [], [gw])
            e_first, e_tails = emit(st.get("else") or [], [gw])
            if t_first:
                gw["transitions"].append({"when": st["if"], "to": t_first})
            if e_first:
                gw["transitions"].append({"default": True, "to": e_first})
            tails = t_tails + e_tails
            return gw["id"], (tails if tails else [gw])
        if "parallel" in st:
            gw = add({"id": st.get("id") or nid("par"), "type": "parallel",
                      "branches": [], "join": nid("join")})
            tails: list[dict] = []
            for sub in st["parallel"]:
                b_first, b_tails = (build(sub) if isinstance(sub, dict)
                                    else emit(list(sub), []))
                if b_first:
                    gw["branches"].append(b_first)
                tails.extend(b_tails)
            join = add({"id": gw["join"], "type": "end", "_join": True})
            for t in tails:
                t["next"] = gw["join"]
            return gw["id"], [join]
        return None, []

    def emit(seq: list, entry_tails: list[dict]) -> tuple[str | None, list[dict]]:
        tails = list(entry_tails)
        first: str | None = None
        for st in seq:
            f, new_tails = build(st)
            if f is None:
                continue
            link(tails, by_id[f])
            first = first or f
            tails = new_tails
        return first, tails

    first, tails = emit(steps, [])
    start_node = {"id": "start", "type": "start"}
    if first:
        start_node["next"] = first
    nodes.insert(0, start_node)
    by_id["start"] = start_node
    for n in nodes:
        if n.get("type") in TASK_TYPES and not n.get("next") and not n.get("_join"):
            n["next"] = "end"
    add({"id": "end", "type": "end"})
    return {"nodes": nodes, "compat_steps": True}


def normalize_manifest(m: dict) -> dict:
    """把工作流 manifest 规整为带 nodes 的流程定义（兼容旧 steps）。"""
    if m.get("nodes"):
        m = dict(m)
        m.setdefault("start", "start")
        return m
    if m.get("steps"):
        conv = steps_to_nodes(m["steps"])
        m = {k: v for k, v in m.items() if k != "steps"}
        m.update(conv)
        m["start"] = "start"
    return m
