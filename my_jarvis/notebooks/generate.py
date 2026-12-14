"""笔记本生成：资料来源 → PPT / HTML 幻灯片（走内置技能，agent 派发执行）。

流程（后台任务模式——点生成/发修改立刻返回，产物会话随即可见）：
1. 解析目标技能（ppt→pptx-writer、html_ppt→html-pptx-writer），未安装/禁用直接报错
2. start_generation / start_artifact_chat：立刻登记产物（带 job 状态）并创建
   持久会话（SessionManager/SQLiteSession，键 nbart-*），后台任务随即执行
3. 任务提示词：完整技能方法论全文内联（规避 use_skill 的 8000 字符截断）
   + 输出契约（产物绝对路径 + meta.json）+ 用户指令 + 来源全文（单篇截断），
   编排器显式派发 execute_skill → skill_execute agent 用 run_command 落地产物
4. 进度 = 权限引擎审计行增量（session_id=notebook-<id>，job.audit_base 之后），
   端点 /artifacts/{aid}/status 返回 job 状态 + 工具调用流水，前端会话视图轮询
5. 任务结束（成功/失败/超时）回写登记项 job 与 title/pages，会话历史落盘
   sessions/<key>.json（失败原因也可见）；产物文件按产物唯一命名，互不覆盖

思维导图生成已停用；其渲染/校验代码保留以便恢复。
校验失败抛 NotebookError（API 转 400）。
"""

from __future__ import annotations

import asyncio
import html
import json
import logging
import re
import uuid

from my_jarvis.notebooks.registry import Notebook, NotebookError

log = logging.getLogger("jarvis.notebooks")

_SOURCE_TOTAL_MAX = 60_000

_MINDMAP_SYSTEM = """你是资料整理助手。基于给出的资料生成思维导图。只输出 JSON，不要任何解释、不要 markdown 代码块。

JSON 结构（树）：
{"title": "中心主题", "children": [{"title": "分支", "children": [{"title": "子节点", "children": []}]}]}

规则：
- 深度不超过 4 层；每个节点 children 不超过 8 个；节点文字不超过 20 字
- 叶子节点的 children 为空数组
- 结构必须反映资料的真实组织，不编造；语言与资料语言一致
"""


def _strip_fence(text: str) -> str:
    t = text.strip()
    m = re.search(r"```(?:json)?\s*(\{.*\})\s*```", t, re.DOTALL)
    if m:
        return m.group(1)
    start, end = t.find("{"), t.rfind("}")
    if start >= 0 and end > start:
        return t[start : end + 1]
    return t


def _clip(s, n: int) -> str:
    s = str(s or "")
    return s if len(s) <= n else s[:n]


async def _call_model(system: str, user: str) -> str:
    """直连模型（不走 Orchestrator）：nl.py 同款做法。失败抛 ValueError。"""
    from my_jarvis.agent.core import _client_for, _resolve_route

    name, base_url, key, _src, _env = _resolve_route("strong")
    if not key:
        raise NotebookError("未配置模型 API key，无法生成")
    client = _client_for(base_url, key)
    try:
        resp = await client.chat.completions.create(
            model=name,
            temperature=0.3,
            messages=[
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
        )
        return (resp.choices[0].message.content or "").strip()
    except Exception as e:
        raise NotebookError(f"模型调用失败: {str(e)[:200]}") from e


def _clean_node(node: dict, depth: int, counter: list[int]) -> dict | None:
    if not isinstance(node, dict) or depth > 4:
        return None
    title = _clip(node.get("title") or "", 40).strip()
    if not title:
        return None
    counter[0] += 1
    if counter[0] > 60:
        return None
    children = []
    for child in node.get("children") or []:
        if len(children) >= 8:
            break
        cleaned = _clean_node(child, depth + 1, counter)
        if cleaned:
            children.append(cleaned)
    return {"title": title, "children": children}


def validate_mindmap(data: dict) -> dict:
    if not isinstance(data, dict):
        raise NotebookError("模型未返回 JSON 对象")
    root = _clean_node(data, 0, [0])
    if not root or not root["children"]:
        raise NotebookError("生成的思维导图为空，请重试")
    return root


def build_mindmap_html(tree: dict, path) -> None:
    """树 → 单文件 HTML 思维导图（内嵌 JSON，缩进树 + 连接线，节点可折叠）。"""
    import json as _json

    doc = """<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>__TITLE__ · 思维导图</title>
<style>
body{margin:0;padding:4vh 6vw;background:#101418;color:#e8eaed;font-family:-apple-system,'Segoe UI','PingFang SC','Microsoft YaHei',sans-serif}
h1{font-size:1.8rem;color:#8ab4f8}
.tree,.tree ul{list-style:none;padding-left:1.6em;margin:0.2em 0}
.tree li{position:relative;padding:0.25em 0 0.25em 1.2em;border-left:2px solid #3c4043}
.tree li::before{content:"";position:absolute;left:0;top:1.05em;width:1.2em;height:2px;background:#3c4043}
.tree>li{border-left:none;padding-left:0}
.tree>li::before{display:none}
.node{cursor:pointer;user-select:none}
.node:hover{color:#8ab4f8}
.branch{cursor:default;font-weight:600}
.leaf{color:#bdc1c6;font-weight:400}
.collapsed>ul{display:none}
.tog{display:inline-block;width:1em;color:#9aa0a6}
.meta{color:#9aa0a6;font-size:0.85rem;margin-top:3vh}
</style></head><body>
<h1>__TITLE__</h1>
<ul class="tree" id="tree"></ul>
<div class="meta">点击分支折叠/展开 · 数据内嵌本文件，可离线查看</div>
<script>
const tree=__DATA__;
function build(node,depth){const li=document.createElement("li");
const div=document.createElement("div");div.className="node "+(node.children&&node.children.length?"branch":"leaf");
const has=node.children&&node.children.length>0;
div.innerHTML=(has?'<span class="tog">▾</span> ':'<span class="tog"></span> ')+esc(node.title);
li.appendChild(div);
if(has){const ul=document.createElement("ul");node.children.forEach(c=>ul.appendChild(build(c,depth+1)));li.appendChild(ul);
div.onclick=()=>{li.classList.toggle("collapsed");div.querySelector(".tog").textContent=li.classList.contains("collapsed")?"▸":"▾"};}
return li;}
function esc(s){return String(s).replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;");}
const rootUl=document.getElementById("tree");rootUl.appendChild(build(tree,0));
</script></body></html>"""
    doc = doc.replace("__TITLE__", html.escape(tree["title"]))
    doc = doc.replace("__DATA__", _json.dumps(tree, ensure_ascii=False))
    path.write_text(doc, encoding="utf-8")


_FETCH_MAX_BYTES = 2_000_000


def _url_problem(url: str) -> str:
    """用户链接的抓取护栏：仅 http/https，解析出的 IP 不得指向本机/内网/链路本地
    （防 SSRF 打元数据接口或内网面板）。返回原因；空串表示可抓。"""
    import ipaddress
    import socket
    from urllib.parse import urlsplit

    try:
        parts = urlsplit(str(url).strip())
    except ValueError:
        return "URL 无法解析"
    if parts.scheme not in ("http", "https"):
        return "仅支持 http/https 链接"
    host = parts.hostname
    if not host:
        return "URL 缺少主机名"
    # 字面量先行：IP 地址直接分类、localhost 环回名不依赖解析——护栏判定
    # 不得受 DNS/hosts 文件状态影响（hosts 丢 localhost 条目时解析会失败，
    # 但该主机仍必须归为本机/内网）
    literal = host.strip("[]").lower().rstrip(".")
    ip = None
    try:
        ip = ipaddress.ip_address(literal)
    except ValueError:
        pass
    if literal in ("localhost", "localhost.localdomain") or (
            ip is not None and not ip.is_global):
        return "该链接解析到本机/内网地址，不允许抓取"
    if ip is not None:
        return ""  # 公网 IP 字面量放行，免解析
    try:
        infos = socket.getaddrinfo(host, None)
    except OSError:
        return "无法解析该主机名"
    for info in infos:
        try:
            ip = ipaddress.ip_address(info[4][0])
        except ValueError:
            continue
        if (
            ip.is_private
            or ip.is_loopback
            or ip.is_link_local
            or ip.is_unspecified
            or ip.is_reserved
        ):
            return "该链接解析到本机/内网地址，不允许抓取"
    return ""


def _html_to_text(html_text: str) -> tuple[str, str]:
    """极简正文抽取：<title> 与去标签文本（不追求排版，够喂模型即可）。"""
    title_m = re.search(
        r"<title[^>]*>(.*?)</title>", html_text, re.DOTALL | re.IGNORECASE
    )
    title = re.sub(r"\s+", " ", title_m.group(1)).strip() if title_m else ""
    t = re.sub(
        r"<(script|style|noscript|svg|template)[^>]*>.*?</\1>",
        " ",
        html_text,
        flags=re.DOTALL | re.IGNORECASE,
    )
    t = re.sub(
        r"<br\s*/?>|</p>|</div>|</li>|</h[1-6]>|</tr>|</blockquote>",
        "\n",
        t,
        flags=re.IGNORECASE,
    )
    t = re.sub(r"<[^>]+>", " ", t)
    t = html.unescape(t)
    t = re.sub(r"[ \t]+", " ", t)
    t = re.sub(r"\n\s*\n+", "\n\n", t)
    return title[:120], t.strip()


async def fetch_url_text(url: str) -> tuple[str, str]:
    """抓取网页 → (标题, 正文文本)。护栏不过 / 抓取失败 / 空正文抛 NotebookError。"""
    problem = _url_problem(url)
    if problem:
        raise NotebookError(problem)
    import httpx

    try:
        async with httpx.AsyncClient(
            timeout=20,
            follow_redirects=True,
            headers={"User-Agent": "Mozilla/5.0 (compatible; my-jarvis-notebook)"},
        ) as client:
            resp = await client.get(str(url).strip())
            resp.raise_for_status()
    except NotebookError:
        raise
    except Exception as e:
        raise NotebookError(f"抓取失败: {str(e)[:200]}") from e
    if len(resp.content) > _FETCH_MAX_BYTES:
        raise NotebookError("页面过大（上限 2MB）")
    content_type = resp.headers.get("content-type", "")
    if "html" in content_type or "xml" in content_type or not content_type:
        title, text = _html_to_text(resp.text)
    else:
        title, text = "", resp.text
    if not text.strip():
        raise NotebookError("页面没有可提取的正文")
    return title or url, text


_CHAT_CONTEXT_MAX = 12

_CHAT_SYSTEM = """你是笔记本助手：只基于下方「资料」回答用户的问题。
- 资料里有的内容如实引用作答（可注明来自哪个来源）；资料没有的如实说"资料中没有"，不要编造。
- 回答简明，按需分点；与资料语言一致。
"""


async def chat_with_sources(nb: Notebook, message: str) -> str:
    """来源对话：资料 + 最近对话历史 + 问题 → 回复（不落盘，落盘由调用方做）。"""
    sources = nb.all_source_text()
    if not sources.strip():
        raise NotebookError("笔记本还没有资料来源，先添加来源再对话")
    history = nb.chat_history()[-_CHAT_CONTEXT_MAX:]
    msgs = [
        {
            "role": "system",
            "content": _CHAT_SYSTEM + f"\n\n【资料】\n{sources[:_SOURCE_TOTAL_MAX]}",
        }
    ]
    for m in history:
        role = "user" if m.get("role") == "user" else "assistant"
        if str(m.get("text") or "").strip():
            msgs.append({"role": role, "content": _clip(m.get("text"), 6000)})
    msgs.append({"role": "user", "content": _clip(message, 8000)})
    from my_jarvis.agent.core import _client_for, _resolve_route

    name, base_url, key, _src, _env = _resolve_route("strong")
    if not key:
        raise NotebookError("未配置模型 API key，无法对话")
    client = _client_for(base_url, key)
    try:
        resp = await client.chat.completions.create(
            model=name, temperature=0.3, messages=msgs
        )
        reply = (resp.choices[0].message.content or "").strip()
    except Exception as e:
        raise NotebookError(f"模型调用失败: {str(e)[:200]}") from e
    if not reply:
        raise NotebookError("模型没有返回内容，请重试")
    return reply


def _read_meta(path) -> tuple[str, int | None]:
    """读 agent 写的 meta.json（缺失/损坏容忍），返回 (title, pages|None)。"""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception as e:
        log.debug("meta.json unreadable: %s", e)
        return "", None
    if not isinstance(data, dict):
        return "", None
    title = _clip(data.get("title") or "", 120).strip()
    pages = data.get("pages")
    if isinstance(pages, (int, float)) and pages > 0:
        return title, int(pages)
    return title, None


_GEN_SKILLS = {"ppt": "pptx-writer", "html_ppt": "html-pptx-writer"}
# 执行配方：这两个技能都是"选模板 → 内容 JSON → 渲染脚本 --out"的流水线。
# 一次真实失败里执行代理烧光全部轮数通读引擎实现（html_engine.js ~1200 行）而从未渲染——
# 提示词必须显式禁读实现源码、并给出产物落点的硬约束。
_EXECUTION_HINT = (
    "- 执行提示：直接按技能正文的 Workflow 执行流水线（模板选择脚本 → 写内容 JSON → "
    "渲染脚本 --out 产物路径）。**禁止通读引擎/框架实现源码**（scripts/lib/、*engine*.js 等"
    "内部实现不是文档，读它们只会耗尽轮数）；references/ 只在写内容 JSON 时查阅 schema/"
    "authoring 章节。中间文件（content.json 等）一律放系统临时目录；渲染脚本的 --out 直接写"
    "产物绝对路径（脚本不支持输出参数时，渲染到临时目录再复制到产物路径）；"
    "渲染完成后用 ls 确认产物文件存在再汇报。"
)
# 图示与数据走引擎原生能力（版式结构/原生图表）；画图技能只在封面/章节艺术这一条
# 通道接入（HTML 路线经模板 brand_assets）。content.json 没有图片字段，标准渲染通道
# 不支持向内容页插入图片文件——任务文本必须如实说明，否则执行代理会为嵌图空耗轮数。
_DIAGRAM_SKILLS_GUIDANCE = (
    "- 图示与数据（尽量配图/配数据）：内容页优先改造成图示页或数据页——"
    "每 3-4 个内容页至少一页是图示或图表；能画成图的列表不要堆文字。"
    "内容页的「图」用引擎原生能力表达：版式结构（blocks 卡片/双栏/时间轴/对比页）或"
    "原生图表（柱/折/饼/环）。注意：content.json 没有图片字段，标准渲染通道不支持向内容页"
    "插入图片文件——不要为嵌图尝试引擎外的手段，用最接近的原生等价物表达即可。"
    "封面/章节艺术（唯一的图片通道）：需要定制时 use_skill 取用 canvas-design"
    "（艺术级封面主视觉/章节页情绪图/抽象概念插画）或 fireworks-tech-graph（科技风成品）"
    "产出 .png；HTML 路线把图片放进模板副本的 brand_assets（cover_bg/end_bg）后按模板"
    "路径渲染（--template 支持路径）；每个 deck 最多 2-3 张，只用于封面与章节页，不用于流程图。"
    "数据表达：关键数字大字号强调并在页脚标来源；对比用双栏/表格，趋势用折线，构成用占比，排名用条形；"
    "严禁编造精确数据——没有数据就用定性示意图形并明确标注「示意」。"
)
_KIND_LABELS = {"ppt": "PPT（.pptx）", "html_ppt": "HTML 幻灯片（单文件 .html）"}


def _artifact_fname(kind: str) -> str:
    ext = "pptx" if kind == "ppt" else "html"
    return f"deck-{uuid.uuid4().hex[:8]}.{ext}"


def _gen_task(
    nb: Notebook, kind: str, skill, instruction: str, sources: str, fname: str
) -> str:
    """execute_deck 的 task 文本：完整技能方法论（全文内联）+ 输出契约 + 用户指令 + 资料。"""
    target = nb.artifacts_dir / fname
    meta = target.with_suffix(".meta.json")
    spec = [
        (
            f"【技能：{skill.name}】完整方法论正文如下"
            "（已全文给出，无需调用 use_skill 重复读取——那里的正文会被截断）："
        ),
        skill.body,
        "",
        f"【任务】基于下方资料生成{_KIND_LABELS[kind]}。",
        f"- 产物文件（绝对路径，直接写到此路径）：{target}",
        f"- 完成后另写元数据文件（绝对路径）：{meta}",
        '  内容为 JSON：{"title": "演示文稿标题", "pages": <总页数>}',
    ]
    if kind == "html_ppt":
        spec += [
            (
                "- HTML 幻灯片硬性要求：单文件自包含（CSS/JS 全部内联，不引用任何 http(s):// 外部资源，"
                "可离线打开）；UTF-8 编码；结构含封面（标题+副标题）与每个内容页"
                "（一句结论式标题 + 结构化版式或原生图表承载主要内容；要点列表仅作补充，不是页面主体）；"
            ),
            "  ←/→ 方向键与点击左/右半屏翻页；底部进度条与右下角页码；所有动态文本做 HTML 转义。",
        ]
    else:
        spec.append("- 产物必须是合法可打开的 .pptx。")
    spec += [
        _EXECUTION_HINT,
        _DIAGRAM_SKILLS_GUIDANCE,
        (
            "- 约束：产物只写上述两个文件；QA 校验用的渲染中间文件（pdf/图片）放系统临时"
            "目录，不要写进本目录；不改其它文件、不删除已有产物；命令里路径含空格时加引号。"
        ),
        (
            f"- 技能附件目录：{skill.root}（附件可优先用 read_skill_file 读取；"
            ".js 等不在白名单内的附件用 run_command 的 cat/类型命令查看）。"
        ),
        f"【用户指令】{_clip(instruction, 2000) or '（无特别要求）'}",
        "【资料】",
        sources,
    ]
    return "\n".join(spec)


def _gen_prompt(task: str) -> str:
    """编排器提示词：显式要求派发 execute_deck，并防止它改写/自己动手做任务。"""
    return (
        "把下面的任务交给 execute_deck 工具执行：task 参数原样传递任务全文"
        "（不要改写、删减或总结）。\n"
        "不要自己动手做任务本身，也不要跳过 execute_deck；执行完成后汇报结果。\n\n"
        "―― 任务开始 ――\n" + task + "\n―― 任务结束 ――"
    )


async def _skill_agent_run(
    prompt: str, agent_session, *, nid: str, engine, store, send, confirm_timeout_min
) -> str:
    """带权限上下文运行 agent（先例：workflow/engine.py 的 _run_agent）。

    确认/审计面 = notebook-<id>：确认请求经 broadcast 进 pending_actions，
    由前端 confirmWatch(el, "notebook-<id>") 就地渲染五决策按钮。
    """
    from my_jarvis.agent.core import run_agent

    if engine is None or store is None:
        return await run_agent(prompt, session=agent_session)
    from my_jarvis.gateway.protocol import Entrance
    from my_jarvis.tools.context import CURRENT_CTX, ToolContext

    ctx = ToolContext(
        entrance=Entrance.web,
        session_id=f"notebook-{nid}",
        engine=engine,
        store=store,
        send=send,
        confirm_timeout_min=confirm_timeout_min,
    )
    token = CURRENT_CTX.set(ctx)
    try:
        return await run_agent(prompt, session=agent_session)
    finally:
        CURRENT_CTX.reset(token)


def _read_meta(path) -> tuple[str, int | None]:
    """读 agent 写的 meta.json（缺失/损坏容忍），返回 (title, pages|None)。"""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception as e:
        log.debug("meta.json unreadable: %s", e)
        return "", None
    if not isinstance(data, dict):
        return "", None
    title = _clip(data.get("title") or "", 120).strip()
    pages = data.get("pages")
    if isinstance(pages, (int, float)) and pages > 0:
        return title, int(pages)
    return title, None


_JOBS: dict[str, asyncio.Task] = {}
_JOB_TIMEOUT_SEC = 30 * 60
_TURNS_EXCEEDED_MARK = "超过最大轮数"
# 续作：执行代理超轮数被截断时，中间产物（content.json/渲染输出）已在磁盘上——
# job 层自动再派发一轮，从断点继续（磁盘即断点），至多一次，防止无限循环。
_CONTINUATION_SUFFIX = (

    "\n\n【续作】上一次执行超出轮数上限被截断，产物文件尚未产出。"
    "把任务再次交给 execute_deck，并在任务里注明："
    "先用 ls 检查现状（content.json 在哪个临时目录？产物是否已渲染到目标路径？），"
    "从断点继续——content.json 已存在则直接渲染，产物已渲染则只补校验与 meta.json；"
    "不要重做已完成的步骤，不要重读任何引擎源码。完成后确认产物文件存在再汇报。"
)


def _job_now() -> str:
    import time

    return time.strftime("%Y-%m-%dT%H:%M:%S")


def _busy_entry(nb: Notebook, exclude_aid: str | None = None) -> dict | None:
    """笔记本内任一产物 job 在跑 → 返回该产物（同一笔记本的产物文件操作必须串行）。"""
    for a in nb.manifest.get("artifacts") or []:
        if a["id"] == exclude_aid:
            continue
        if (a.get("job") or {}).get("status") == "running":
            return a
    return None


def _stale_job_check(nb: Notebook, entry: dict) -> dict:
    """job 显示 running 但任务不在进程内（网关重启）→ 标记失败。"""
    job = entry.get("job") or {}
    if job.get("status") == "running" and job.get("id") not in _JOBS:
        job = dict(
            job, status="failed", error="网关重启，任务中断", finished_at=_job_now()
        )
        entry = nb.update_artifact(entry["id"], job=job) or entry
    return entry


def _finish_job(
    nb: Notebook,
    entry: dict,
    job: dict,
    *,
    ok: bool,
    error: str | None = None,
    summary: str = "",
) -> None:
    done = dict(job, status="ok" if ok else "failed", finished_at=_job_now())
    if error:
        done["error"] = _clip(error, 500)
    nb.update_artifact(entry["id"], job=done)
    key = str(entry.get("session") or "")
    if key and summary:
        nb.append_artifact_chat(key, "assistant", summary)


async def _execute_job(
    nb: Notebook,
    entry: dict,
    job: dict,
    prompt: str,
    agent_session,
    *,
    engine,
    store,
    send,
    confirm_timeout_min: int,
    expect_file: str,
    history_done: str,
) -> None:
    """任务体：跑一轮 agent（硬超时）→ 校验产物 → 回写登记项与会话历史。

    失败（超时/未产出文件/异常）也落一条 assistant 历史——会话视图是唯一的
    进度与结果界面，失败原因必须可见；meta.json 的 title/pages 变化回写登记项。
    """
    async def _one_round(text: str) -> str:
        return await asyncio.wait_for(
            _skill_agent_run(
                text,
                agent_session,
                nid=nb.manifest["id"],
                engine=engine,
                store=store,
                send=send,
                confirm_timeout_min=confirm_timeout_min,
            ),
            timeout=_JOB_TIMEOUT_SEC,
        )

    try:
        out = await _one_round(prompt)
    except asyncio.TimeoutError:  # noqa: UP041
        _finish_job(
            nb,
            entry,
            job,
            ok=False,
            error=f"执行超时（{_JOB_TIMEOUT_SEC // 60} 分钟）",
            summary=f"任务超时未完成（{expect_file}）。",
        )
        return
    except asyncio.CancelledError:
        _finish_job(
            nb, entry, job, ok=False, error="任务被取消", summary="任务已取消。"
        )
        raise
    except Exception as e:  # noqa: BLE001
        _finish_job(
            nb,
            entry,
            job,
            ok=False,
            error=f"执行失败：{str(e)[:300]}",
            summary=f"任务失败：{str(e)[:200]}",
        )
        return

    path = nb.artifacts_dir / expect_file
    if not path.is_file() or path.stat().st_size == 0:
        if _TURNS_EXCEEDED_MARK in out:
            # 续作一轮：磁盘即断点；至多一次，防止无限循环
            try:
                out = await _one_round(prompt + _CONTINUATION_SUFFIX)
            except asyncio.TimeoutError:  # noqa: UP041
                _finish_job(
                    nb,
                    entry,
                    job,
                    ok=False,
                    error=f"续作执行超时（{_JOB_TIMEOUT_SEC // 60} 分钟）",
                    summary=f"续作超时未完成（{expect_file}）。",
                )
                return
            except asyncio.CancelledError:
                _finish_job(
                    nb, entry, job, ok=False, error="任务被取消", summary="任务已取消。"
                )
                raise
            except Exception as e:  # noqa: BLE001
                _finish_job(
                    nb,
                    entry,
                    job,
                    ok=False,
                    error=f"续作执行失败：{str(e)[:300]}",
                    summary=f"续作失败：{str(e)[:200]}",
                )
                return
        if not path.is_file() or path.stat().st_size == 0:
            _finish_job(
                nb,
                entry,
                job,
                ok=False,
                error=(
                    f"未产出产物文件（{expect_file}）。agent 输出尾部：{_clip(out, 400)}"
                ),
                summary=f"任务结束但没有产出产物文件（{expect_file}）。",
            )
            return

    mtitle, mpages = _read_meta(
        (nb.artifacts_dir / expect_file).with_suffix(".meta.json")
    )
    fields: dict = {"job": dict(job, status="ok", finished_at=_job_now())}
    if mtitle:
        fields["title"] = mtitle
    if mpages:
        fields["pages"] = mpages
    nb.update_artifact(entry["id"], **fields)
    nb.append_artifact_chat(
        str(entry.get("session") or ""), "assistant", _clip(out, 4000) or history_done
    )
    log.info(
        "notebook %s job %s done: %s", nb.manifest["id"], job.get("id"), entry["id"]
    )


def _spawn_job(
    nb: Notebook,
    entry: dict,
    job: dict,
    prompt: str,
    agent_session,
    *,
    engine,
    store,
    send,
    confirm_timeout_min: int,
    expect_file: str,
    history_done: str,
) -> None:
    task = asyncio.create_task(
        _execute_job(
            nb,
            entry,
            job,
            prompt,
            agent_session,
            engine=engine,
            store=store,
            send=send,
            confirm_timeout_min=confirm_timeout_min,
            expect_file=expect_file,
            history_done=history_done,
        )
    )
    _JOBS[job["id"]] = task
    task.add_done_callback(lambda _t: _JOBS.pop(job["id"], None))


async def cancel_artifact_job(entry: dict) -> bool:
    """取消并等待产物任务收尾；重启后的 stale 记录没有可等待的进程内任务。"""
    job = entry.get("job") or {}
    if job.get("status") != "running":
        return False
    task = _JOBS.get(str(job.get("id") or ""))
    if task is None:
        return False
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass
    finally:
        _JOBS.pop(str(job.get("id") or ""), None)
    return True


async def start_generation(
    nb: Notebook,
    kind: str,
    instruction: str,
    *,
    engine=None,
    store=None,
    send=None,
    confirm_timeout_min: int = 10,
    sessions=None,
) -> dict:
    """生成一种产物：立刻登记产物与会话并启动后台任务（本函数不等待执行）。

    返回带 job 的登记项；进度经 /artifacts/{aid}/status 暴露
    （job 状态 + 审计行增量），完成后 title/pages 回写登记项。
    """
    if kind == "mindmap":
        raise NotebookError("思维导图生成已停用")
    skill_name = _GEN_SKILLS.get(kind)
    if skill_name is None:
        raise NotebookError(f"不支持的生成类型: {kind}")
    busy = _busy_entry(nb)
    if busy:
        raise NotebookError(
            f"已有任务在执行（产物「{busy.get('title')}」），请等它完成"
        )
    from my_jarvis.skills.registry import get_skill

    skill = get_skill(skill_name)
    if skill is None or not skill.is_active():
        raise NotebookError(
            f"技能 {skill_name} 未安装或已禁用：请到「技能」页安装/启用后重试"
        )
    sources = nb.all_source_text()
    if not sources.strip():
        raise NotebookError("笔记本还没有资料来源，先添加来源再生成")
    sources = sources[:_SOURCE_TOTAL_MAX]

    session_key = f"nbart-{uuid.uuid4().hex[:10]}"
    nb.artifacts_dir.mkdir(parents=True, exist_ok=True)
    fname = _artifact_fname(kind)
    job = {
        "id": f"job-{uuid.uuid4().hex[:10]}",
        "kind": f"generate-{kind}",
        "status": "running",
        "started_at": _job_now(),
        "audit_base": store.audit_max_id() if store is not None else 0,
    }
    title = _clip(instruction.strip(), 60) or _KIND_LABELS[kind]
    entry = nb.add_artifact(
        kind, title, fname, extra={"session": session_key, "job": job}
    )
    nb.append_artifact_chat(
        session_key,
        "user",
        f"生成{_KIND_LABELS[kind]}"
        + (f"：{instruction.strip()}" if instruction.strip() else ""),
    )

    agent_session = sessions.get(session_key) if sessions is not None else None
    prompt = _gen_prompt(_gen_task(nb, kind, skill, instruction, sources, fname))
    _spawn_job(
        nb,
        entry,
        job,
        prompt,
        agent_session,
        engine=engine,
        store=store,
        send=send,
        confirm_timeout_min=confirm_timeout_min,
        expect_file=fname,
        history_done="生成完成。",
    )
    log.info(
        "notebook %s started %s job %s (artifact %s)",
        nb.manifest["id"],
        kind,
        job["id"],
        entry["id"],
    )
    return entry


async def start_artifact_chat(
    nb: Notebook,
    aid: str,
    message: str,
    *,
    engine=None,
    store=None,
    send=None,
    confirm_timeout_min: int = 10,
    sessions=None,
) -> dict:
    """产物会话续聊：立刻启动后台修改任务（同一持久会话，agent 就地改产物）。"""
    entry = nb.artifact_entry(aid)
    if entry is None:
        raise NotebookError("产物不存在")
    key = str(entry.get("session") or "")
    if nb.artifact_chat_path(key) is None:
        raise NotebookError("该产物没有可续聊的会话（旧版生成物不支持对话修改）")
    message = (message or "").strip()
    if not message:
        raise NotebookError("消息不能为空")
    busy = _busy_entry(nb)
    if busy:
        raise NotebookError(
            f"已有任务在执行（产物「{busy.get('title')}」），请等它完成"
        )

    job = {
        "id": f"job-{uuid.uuid4().hex[:10]}",
        "kind": "modify",
        "status": "running",
        "started_at": _job_now(),
        "audit_base": store.audit_max_id() if store is not None else 0,
    }
    entry = nb.update_artifact(aid, job=job) or entry
    nb.append_artifact_chat(key, "user", message)

    target = nb.artifacts_dir / entry["file"]
    agent_session = sessions.get(key) if sessions is not None else None
    if agent_session is None:
        from my_jarvis.skills.registry import get_skill

        skill = get_skill(_GEN_SKILLS.get(str(entry.get("kind")), ""))
        parts = []
        if skill is not None and skill.is_active():
            parts += [f"【技能：{skill.name}】方法论：", skill.body, ""]
        parts += [
            f"【产物修改】当前产物文件（绝对路径）：{target}",
            (
                "请按用户要求修改这份产物：直接更新该文件（保持路径与格式不变），"
                "若存在配套 .meta.json 一并更新，完成后简述改动。"
            ),
            f"【用户要求】{message}",
        ]
        src = nb.all_source_text()[:_SOURCE_TOTAL_MAX]
        if src.strip():
            parts += ["【资料】", src]
        prompt = "\n".join(parts)
    else:
        prompt = (
            f"【产物修改】当前产物文件（绝对路径）：{target}\n"
            "请沿用此前会话中的技能方法论与资料，按用户要求修改这份产物："
            "直接更新该文件（保持路径与格式不变），若存在配套 .meta.json 一并更新，"
            "完成后简述改动。\n\n"
            f"【用户要求】{message}"
        )
    _spawn_job(
        nb,
        entry,
        job,
        prompt,
        agent_session,
        engine=engine,
        store=store,
        send=send,
        confirm_timeout_min=confirm_timeout_min,
        expect_file=entry["file"],
        history_done="修改完成。",
    )
    log.info(
        "notebook %s started modify job %s (artifact %s)",
        nb.manifest["id"],
        job["id"],
        aid,
    )
    return entry


def artifact_job_status(nb: Notebook, aid: str) -> dict:
    """任务状态读取（含网关重启后的僵尸任务清理）；审计增量由端点层补充。"""
    entry = nb.artifact_entry(aid)
    if entry is None:
        raise NotebookError("产物不存在")
    return _stale_job_check(nb, entry)
