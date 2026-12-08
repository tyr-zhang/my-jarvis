"""笔记本生成：资料来源 → PPT / HTML PPT / 思维导图。

流程（NotebookLM 式的「基于来源生成」）：
1. 组装提示词：来源全文（单篇截断）+ 用户指令（受众/页数/重点）
2. 直接调模型（不走 Orchestrator——这是内容生成不是对话；同 workflow/nl 的做法）
3. 严格 JSON 解析 + 结构校验（页数/节点数上限，防失控）
4. 渲染成生成物：
   - ppt      → python-pptx 生成 .pptx（标题页 + 内容页 + 演讲备注）
   - html_ppt → 单文件 HTML 幻灯片（内嵌 CSS/JS，方向键翻页，可直接浏览器放映）
   - mindmap  → 单文件 HTML 思维导图（内嵌树 JSON，可折叠展开）
解析失败 / 校验失败抛 ValueError（API 转 400）。
"""

from __future__ import annotations

import html
import json
import logging
import re

from my_jarvis.notebooks.registry import Notebook, NotebookError

log = logging.getLogger("jarvis.notebooks")

_SOURCE_TOTAL_MAX = 60_000  # 喂给模型的来源总字符上限

_SLIDES_SYSTEM = """你是资料整理与演示设计助手。基于给出的资料生成演示文稿结构。只输出 JSON，不要任何解释、不要 markdown 代码块。

JSON 结构：
{
  "title": "演示文稿标题",
  "subtitle": "副标题（一句话，可基于资料概括）",
  "slides": [
    {"title": "页标题", "bullets": ["要点1", "要点2", …], "notes": "演讲备注（可选）"}
  ]
}

规则：
- 8~12 页；每页 bullets 3~6 条、每条不超过 40 字；第一页是标题页之后的目录或背景页
- 内容必须来自资料，不编造数据与事实；资料没覆盖的角度如实留白
- 用户指令（受众、页数、重点）优先于默认规则
- 语言与资料语言一致
"""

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


# ── 结构校验 ──


def validate_slides(data: dict) -> dict:
    if not isinstance(data, dict):
        raise NotebookError("模型未返回 JSON 对象")
    slides = data.get("slides")
    if not isinstance(slides, list) or not (2 <= len(slides) <= 30):
        raise NotebookError(
            f"生成的页数不合适（{len(slides) if isinstance(slides, list) else 0} 页），请重试"
        )
    cleaned = []
    for s in slides:
        if not isinstance(s, dict):
            continue
        bullets = [_clip(b, 120) for b in (s.get("bullets") or []) if str(b).strip()]
        cleaned.append(
            {
                "title": _clip(s.get("title") or "未命名", 120),
                "bullets": bullets[:8],
                "notes": _clip(s.get("notes") or "", 600),
            }
        )
    if len(cleaned) < 2:
        raise NotebookError("生成的页面内容为空，请重试")
    return {
        "title": _clip(data.get("title") or "演示文稿", 120),
        "subtitle": _clip(data.get("subtitle") or "", 200),
        "slides": cleaned,
    }


def _clean_node(node: dict, depth: int, counter: list[int]) -> dict | None:
    if not isinstance(node, dict) or depth > 4:
        return None
    title = _clip(node.get("title") or "", 40).strip()
    if not title:
        return None
    counter[0] += 1
    if counter[0] > 60:  # 节点总量上限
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


# ── 渲染 ──


def build_pptx(deck: dict, path) -> None:
    """slides 结构 → .pptx（标题页 + 内容页；bullets 进正文占位符，notes 进演讲备注）。"""
    from pptx import Presentation

    prs = Presentation()
    title_slide = prs.slides.add_slide(prs.slide_layouts[0])
    title_slide.shapes.title.text = deck["title"]
    if len(title_slide.placeholders) > 1:
        title_slide.placeholders[1].text = deck.get("subtitle", "")

    for s in deck["slides"]:
        slide = prs.slides.add_slide(prs.slide_layouts[1])
        slide.shapes.title.text = s["title"]
        body = slide.placeholders[1].text_frame
        body.text = s["bullets"][0] if s["bullets"] else "（本页无要点）"
        for b in s["bullets"][1:]:
            p = body.add_paragraph()
            p.text = b
        if s.get("notes"):
            slide.notes_slide.notes_text_frame.text = s["notes"]
    prs.save(str(path))


def build_html_deck(deck: dict, path) -> None:
    """slides 结构 → 单文件 HTML 幻灯片（方向键 / 空格 / 点击翻页，可直接放映）。"""
    import json as _json

    sections = []
    for i, s in enumerate(deck["slides"]):
        bullets = "".join(f"<li>{html.escape(b)}</li>" for b in s["bullets"])
        sections.append(
            f"<section><h2>{html.escape(s['title'])}</h2><ul>{bullets}</ul>"
            + (
                f"<div class=notes>{html.escape(s['notes'])}</div>"
                if s.get("notes")
                else ""
            )
            + "</section>"
        )
    doc = """<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>__TITLE__</title>
<style>
body{margin:0;background:#101418;color:#e8eaed;font-family:-apple-system,'Segoe UI','PingFang SC','Microsoft YaHei',sans-serif;overflow:hidden}
#deck{position:relative;height:100vh}
section{position:absolute;inset:0;display:none;flex-direction:column;justify-content:center;padding:8vh 10vw;box-sizing:border-box}
section.on{display:flex}
h2{font-size:2.4rem;margin:0 0 6vh;color:#8ab4f8}
ul{font-size:1.5rem;line-height:2;margin:0;padding-left:1.4em}
li{margin:0.5em 0}
.notes{margin-top:5vh;font-size:1rem;color:#9aa0a6;white-space:pre-wrap}
.sub{color:#9aa0a6;font-size:1.2rem}
#bar{position:fixed;left:0;bottom:0;height:3px;background:#8ab4f8;transition:width .2s}
#page{position:fixed;right:1em;bottom:0.6em;color:#9aa0a6;font-size:0.9rem}
h1{font-size:3rem;margin:0 0 2vh;color:#fff}
#cover h1+div{font-size:1.4rem;color:#8ab4f8}
</style></head><body>
<div id="deck"><section id="cover" class="on"><h1>__TITLE__</h1><div class="sub">__SUBTITLE__</div></section>__SECTIONS__</div>
<div id="bar"></div><div id="page"></div>
<script>
const secs=[...document.querySelectorAll("section")];let cur=0;
function go(n){cur=Math.max(0,Math.min(secs.length-1,n));secs.forEach((s,i)=>s.classList.toggle("on",i===cur));
document.getElementById("bar").style.width=((cur+1)/secs.length*100)+"%";
document.getElementById("page").textContent=(cur+1)+" / "+secs.length;}
function next(){go(cur+1)}function prev(){go(cur-1)}
addEventListener("keydown",e=>{if(["ArrowRight","PageDown"," "].includes(e.key)){e.preventDefault();next()}
if(["ArrowLeft","PageUp"].includes(e.key)){e.preventDefault();prev()}});
addEventListener("click",e=>{e.clientX>innerWidth/2?next():prev()});
go(0);
</script></body></html>"""
    doc = doc.replace("__TITLE__", html.escape(deck["title"]))
    doc = doc.replace("__SUBTITLE__", html.escape(deck.get("subtitle", "")))
    doc = doc.replace("__SECTIONS__", "".join(sections))
    doc = doc.replace("__DATA__", _json.dumps(deck, ensure_ascii=False))
    path.write_text(doc, encoding="utf-8")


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


# ── 链接来源（NotebookLM 式：贴 URL 抓正文）──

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
    else:  # 纯文本类
        title, text = "", resp.text
    if not text.strip():
        raise NotebookError("页面没有可提取的正文")
    return title or url, text


# ── 会话（来源对话）──

_CHAT_CONTEXT_MAX = 12  # 喂给模型的最近对话条数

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


# ── 入口 ──


async def generate_artifact(nb: Notebook, kind: str, instruction: str) -> dict:
    """生成一种生成物并落盘，返回 manifest 里的 artifact 条目。"""
    if kind not in ("ppt", "html_ppt", "mindmap"):
        raise NotebookError(f"不支持的生成类型: {kind}")
    sources = nb.all_source_text()
    if not sources.strip():
        raise NotebookError("笔记本还没有资料来源，先添加来源再生成")
    sources = sources[:_SOURCE_TOTAL_MAX]
    user = f"【用户指令】\n{_clip(instruction, 2000) or '（无特别要求）'}\n\n【资料】\n{sources}"

    if kind == "mindmap":
        raw = await _call_model(_MINDMAP_SYSTEM, user)
        try:
            data = json.loads(_strip_fence(raw))
        except json.JSONDecodeError as e:
            log.warning("mindmap JSON parse failed: %s | %r", e, raw[:200])
            raise NotebookError(f"模型返回的不是合法 JSON: {e}") from e
        tree = validate_mindmap(data)
        nb.artifacts_dir.mkdir(parents=True, exist_ok=True)
        fname = f"mindmap-{nb.manifest['id']}.html"
        build_mindmap_html(tree, nb.artifacts_dir / fname)
        return nb.add_artifact(kind, tree["title"], fname, extra={"nodes": tree})

    raw = await _call_model(_SLIDES_SYSTEM, user)
    try:
        data = json.loads(_strip_fence(raw))
    except json.JSONDecodeError as e:
        log.warning("slides JSON parse failed: %s | %r", e, raw[:200])
        raise NotebookError(f"模型返回的不是合法 JSON: {e}") from e
    deck = validate_slides(data)
    nb.artifacts_dir.mkdir(parents=True, exist_ok=True)
    if kind == "ppt":
        fname = f"deck-{nb.manifest['id']}.pptx"
        build_pptx(deck, nb.artifacts_dir / fname)
    else:  # html_ppt
        fname = f"deck-{nb.manifest['id']}.html"
        build_html_deck(deck, nb.artifacts_dir / fname)
    return nb.add_artifact(
        kind, deck["title"], fname, extra={"pages": len(deck["slides"])}
    )
