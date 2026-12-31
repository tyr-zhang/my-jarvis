"""官网静态站(site/)的内容完整性:

- 结构齐备:营销页、设计页与共享样式 + 截图资产
- 每页:UTF-8 声明、lang 正确、标题与描述存在
- 链接完整性:站内 href/src 都解析到真实文件;跨页锚点(#id)在目标页真实存在
- 双语互链:zh ↔ en 对应页互相指向
- 导航一致:每页都有 产品/安装/资源/GitHub 与语言切换
- 自包含:站内资源不外借(不指向 ../docs/)

纯 HTML/文本解析,零网络请求。
"""

from __future__ import annotations

import re
from html.parser import HTMLParser
from pathlib import Path

SITE = Path(__file__).resolve().parent.parent / "site"

ZH_PAGES = (
    "index.html",
    "install.html",
    "features.html",
    "resources.html",
)
EN_PAGES = tuple(f"en/{p}" for p in ZH_PAGES)
ALL_PAGES = (*ZH_PAGES, *EN_PAGES)

DOCS_TOPICS = (
    "getting-started",
    "install",
    "concepts",
    "architecture",
    "skills",
    "shortcuts",
    "connectors",
    "channels",
    "devzones",
    "workflows",
    "notebooks",
    "knowledge-base",
    "subagents",
    "configuration",
    "api",
    "faq",
    "releases",
)
DOCS_ZH = tuple(f"docs/{t}.html" for t in DOCS_TOPICS)
DOCS_EN = tuple(f"en/docs/{t}.html" for t in DOCS_TOPICS)
DOC_PAGES = (*DOCS_ZH, *DOCS_EN, "docs/index.html", "en/docs/index.html")

DESIGN_TOPICS = (
    "index",
    "runtime",
    "agents",
    "workspaces",
    "sessions-memory",
    "workflow-engine",
    "workflow-permissions",
    "shortcuts",
    "schedules",
    "integrations",
    "notebooks",
    "bots",
    "devzones",
    "processes",
    "knowledge",
    "security-operations",
)
DESIGN_ZH = tuple(f"design/{t}.html" for t in DESIGN_TOPICS)
DESIGN_EN = tuple(f"en/design/{t}.html" for t in DESIGN_TOPICS)
DESIGN_PAGES = (*DESIGN_ZH, *DESIGN_EN)
LEGACY_DESIGN_PAGES = ("design.html", "en/design.html")
SITE_PAGES = (*ALL_PAGES, *DOC_PAGES, *DESIGN_PAGES)

IMAGES = (
    "assets/img/workspaces.png",
    "assets/img/notebooks.png",
    "assets/img/bots.png",
    "assets/img/workflow-canvas.png",
    "assets/img/skills.png",
    "assets/img/devzones.png",
    "assets/img/channels.png",
    "assets/img/schedules.png",
    "assets/img/audit.png",
)

GITHUB = "https://github.com/tyr-zhang/my-jarvis"


class _Refs(HTMLParser):
    """收集 href/src 与 charset/lang/title/description 等头部事实。"""

    def __init__(self) -> None:
        super().__init__()
        self.refs: list[str] = []
        self.lang = ""
        self.charset = ""
        self.title = ""
        self._in_title = False
        self.has_description = False
        self.ids: set[str] = set()

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        d = {k: (v or "") for k, v in attrs}
        if tag in ("a", "link", "img") and (d.get("href") or d.get("src")):
            self.refs.append(d.get("href") or d.get("src") or "")
        if tag == "html" and d.get("lang"):
            self.lang = d["lang"]
        if tag == "meta" and d.get("charset"):
            self.charset = d["charset"]
        if tag == "meta" and d.get("name") == "description" and d.get("content"):
            self.has_description = True
        if tag == "title":
            self._in_title = True
        if d.get("id"):
            self.ids.add(d["id"])

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title += data

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self._in_title = False


def _page(rel: str) -> tuple[Path, _Refs]:
    path = SITE / rel
    parser = _Refs()
    parser.feed(path.read_text(encoding="utf-8"))
    return path, parser


def _resolve(page_rel: str, ref: str) -> Path | None:
    """站内引用解析为 site/ 下的绝对路径;外链/纯锚点返回 None。"""
    target = ref.split("#", 1)[0]
    if not target or target.startswith(("http://", "https://", "mailto:", "//")):
        return None
    base = (SITE / page_rel).parent
    return (base / target).resolve()


def test_site_structure_is_complete():
    for rel in (*SITE_PAGES, *LEGACY_DESIGN_PAGES):
        assert (SITE / rel).is_file(), rel
    assert (SITE / "assets" / "style.css").is_file()
    for img in IMAGES:
        assert (SITE / img).is_file(), img


def test_every_page_declares_utf8_lang_title_description():
    for rel in (*SITE_PAGES, *LEGACY_DESIGN_PAGES):
        _, p = _page(rel)
        assert p.charset.upper() == "UTF-8", rel
        assert p.lang == ("en" if rel.startswith("en/") else "zh-CN"), rel
        assert p.title.strip(), rel
        assert p.has_description, rel


def test_internal_links_resolve_and_anchors_exist():
    for rel in (*SITE_PAGES, *LEGACY_DESIGN_PAGES):
        _, p = _page(rel)
        for ref in p.refs:
            resolved = _resolve(rel, ref)
            if resolved is None:
                continue
            if rel in (*ALL_PAGES, *DESIGN_PAGES):
                # 站点自包含:营销页的一切站内引用都必须落在 site/ 内,
                # 不得借仓库 docs/ 的资源(文档站已自包含于 site/docs/)
                assert resolved.is_relative_to(SITE), f"{rel}: 引用逃出 site/ — {ref}"
            assert resolved.is_file(), f"{rel}: 引用不存在 — {ref}"
            fragment = ref.split("#", 1)[1] if "#" in ref else ""
            if fragment and resolved.suffix == ".html":
                target = _Refs()
                target.feed(resolved.read_text(encoding="utf-8"))
                assert fragment in target.ids, f"{rel}: 锚点缺失 — {ref}"


def test_zh_en_pages_link_to_each_other():
    for zh, en in zip(ZH_PAGES, EN_PAGES):
        _, zp = _page(zh)
        assert en in zp.refs, f"{zh} 应精确链接 {en}(导航下拉)"
        _, ep = _page(en)
        assert f"../{zh}" in ep.refs, f"{en} 应精确链接 {zh}(导航下拉)"


def test_docs_zh_en_pages_link_to_each_other():
    for t in DOCS_TOPICS:
        _, zp = _page(f"docs/{t}.html")
        assert f"../en/docs/{t}.html" in zp.refs, f"docs/{t}.html 语言下拉应链接 en 版"
        _, ep = _page(f"en/docs/{t}.html")
        assert f"../../docs/{t}.html" in ep.refs, (
            f"en/docs/{t}.html 语言下拉应链接 zh 版"
        )
    _, zi = _page("docs/index.html")
    assert "../en/docs/index.html" in zi.refs
    _, ei = _page("en/docs/index.html")
    assert "../../docs/index.html" in ei.refs


def test_console_page_count_matches_webui_routes():
    """安装/首页宣称的控制台页数与 webui 实际导航路由数一致,防文案滞后。"""
    ui = (SITE.parent / "my_jarvis/webui/index.html").read_text(encoding="utf-8")
    routes = re.findall(r'data-route="[a-z-]+"', ui)
    assert len(routes) == 15, routes  # 变化时同步官网文案
    zh_install = (SITE / "install.html").read_text(encoding="utf-8")
    en_install = (SITE / "en/install.html").read_text(encoding="utf-8")
    zh_index = (SITE / "index.html").read_text(encoding="utf-8")
    assert "十五页" in zh_install and "Fifteen pages" in en_install
    assert "笔记本" in zh_install and "机器人" in zh_install  # 新页在列
    assert "Notebooks" in en_install and "Bots" in en_install
    assert "十五页" in zh_index


def test_nav_and_github_on_every_page():
    for rel in SITE_PAGES:
        _, p = _page(rel)
        for needed in (
            "index.html",
            "install.html",
            "features.html",
            "resources.html",
        ):
            assert any(r.split("#", 1)[0].endswith(needed) for r in p.refs), (
                f"{rel}: 导航缺 {needed}"
            )
        design_index = (
            "en/design/index.html" if rel.startswith("en/") else "design/index.html"
        )
        expected = (SITE / design_index).resolve()
        assert any(_resolve(rel, ref) == expected for ref in p.refs), (
            f"{rel}: 导航缺 {design_index}"
        )
        assert GITHUB in p.refs, rel


def test_install_pages_surface_one_line_installer():
    for rel in ("install.html", "en/install.html"):
        text = (SITE / rel).read_text(encoding="utf-8")
        assert "scripts/install.sh" in text and "scripts/install.ps1" in text
        # 源码安装走 uv,python 版本口径统一 3.12+
        assert "uv venv --python 3.12" in text and "Python 3.12+" in text


def test_model_config_is_ui_first():
    """配置模型章节以控制台 UI 为准(key 只存钥匙串);CLI keyring 写法已移除。"""
    zh = (SITE / "install.html").read_text(encoding="utf-8")
    en = (SITE / "en/install.html").read_text(encoding="utf-8")
    assert "配置 → 模型" in zh and "钥匙串" in zh
    assert "Configuration → Model" in en and "keychain" in en
    assert "keyring.set_password" not in zh + en


def test_features_page_covers_console_modules():
    """功能详解页逐个介绍控制台主要模块,新增模块时这里应同步。"""
    zh = (SITE / "features.html").read_text(encoding="utf-8")
    en = (SITE / "en/features.html").read_text(encoding="utf-8")
    for name in (
        "工作区",
        "笔记本",
        "机器人",
        "技能",
        "快捷指令",
        "连接器",
        "开发区",
        "通道",
        "工作流",
        "定时任务",
    ):
        assert name in zh, name
    for name in (
        "Workspaces",
        "Notebooks",
        "Bots",
        "Skills",
        "Shortcuts",
        "Connectors",
        "Dev zones",
        "Channels",
        "Workflows",
        "Scheduled",
    ):
        assert name in en, name


def test_core_concepts_cover_current_domains():
    """核心概念总览与正文必须覆盖当前主要产品对象，而非停留在早期六对象模型。"""
    zh = (SITE / "docs/concepts.html").read_text(encoding="utf-8")
    en = (SITE / "en/docs/concepts.html").read_text(encoding="utf-8")
    zh_sections = set(re.findall(r'<h2 id="([^"]+)"', zh))
    en_sections = set(re.findall(r'<h2 id="([^"]+)"', en))
    assert {
        "工作区",
        "技能",
        "快捷指令",
        "连接器",
        "通道",
        "工作流",
        "笔记本",
        "机器人",
        "子-agent",
        "记忆",
        "开发区",
        "定时任务",
        "候选",
        "确认与审计",
    } <= zh_sections
    assert {
        "workspaces",
        "skills",
        "shortcuts",
        "connectors",
        "channels",
        "workflows",
        "notebooks",
        "bots",
        "sub-agents",
        "memory",
        "dev-zones",
        "schedules",
        "candidates",
        "confirmations-and-audit",
    } <= en_sections
    for text in (zh, en):
        overview = text.split("<tbody>", 1)[1].split("</tbody>", 1)[0]
        assert overview.count("<tr>") == 12
        assert "triggers:" not in text
    assert "六个对象" not in zh and "Six objects" not in en


def test_resources_page_lists_curated_sources_matching_market_py():
    """资源页的精选源数量与市场常量一致(7 源 16 技能),防止文案滞后。"""
    from my_jarvis.skills.market import CURATED_SKILLS

    sources = len(CURATED_SKILLS)
    skills = sum(len(v) for v in CURATED_SKILLS.values())
    for rel in ("resources.html", "en/resources.html"):
        text = (SITE / rel).read_text(encoding="utf-8")
        assert f"{sources} " in text and f"{skills} " in text, rel
        for source_name in CURATED_SKILLS:
            assert source_name in text, (rel, source_name)
        for skill_name in CURATED_SKILLS.get("design", ()):
            assert skill_name in text, (rel, skill_name)


def test_pages_do_not_drift_from_repo_facts():
    """首页宣称的执行 agent 名单与 jarvis-core 的实际 subagents 清单一致。"""
    core = (SITE.parent / "my_jarvis/subagents/builtin/jarvis-core.yaml").read_text(
        encoding="utf-8"
    )
    m = re.search(r"^subagents:\n((?:- [a-z_]+\n)+)", core, re.MULTILINE)
    assert m, "jarvis-core.yaml 应有 subagents 块"
    names = re.findall(r"- ([a-z_]+)", m.group(1))
    text = (SITE / "index.html").read_text(encoding="utf-8")
    for name in names:
        tool = "execute_" + name.removesuffix("_execute")
        assert tool in text, (tool, "应出现在首页架构图")


def test_design_navigation_is_between_features_and_docs():
    for rel in SITE_PAGES:
        text = (SITE / rel).read_text(encoding="utf-8")
        header = text.split('<nav class="links">', 1)[1].split("</nav>", 1)[0]
        labels = (
            ("Features", "Design", "Docs")
            if rel.startswith("en/")
            else ("功能", "设计", "文档")
        )
        positions = [header.index(f">{label}<") for label in labels]
        assert positions[0] < positions[1] < positions[2], rel


def test_design_zh_en_pages_link_to_each_other():
    for topic in DESIGN_TOPICS:
        _, zh = _page(f"design/{topic}.html")
        assert f"../en/design/{topic}.html" in zh.refs
        _, en = _page(f"en/design/{topic}.html")
        assert f"../../design/{topic}.html" in en.refs


def test_design_pages_explain_agent_execution_and_module_boundaries():
    expected = {
        "design/index.html": ("上下文装配", "Agent Cell"),
        "design/runtime.html": ("组合根", "启动与停机", "WebSocket"),
        "design/agents.html": ("Agents-as-Tools", "可达 DFS", "模型、provider"),
        "design/sessions-memory.html": (
            "agent_sessions.db",
            "压缩：先产出与写记忆，再清历史",
            "长期记忆",
        ),
        "design/workflow-engine.html": (
            "节点图与校验",
            "顺序与并行",
            "成功例与一个失败例",
        ),
        "design/shortcuts.html": (
            "资产与 manifest",
            "六种执行语义",
            "敏感输入与 AI 修复",
        ),
        "design/integrations.html": (
            "MCP manifest",
            "两条必经闸口",
            "企业微信：长连接",
        ),
        "design/schedules.html": ("六类 payload", "wf:", "重叠、误火、时区与重启"),
        "design/notebooks.html": ("来源入口", "后台生成", "所有权、重启与删除"),
        "design/processes.html": (
            "三种终端后端",
            "DONE 目标循环",
            "进程组、恢复与并发",
        ),
        "design/security-operations.html": (
            "确认状态机与失败关闭",
            "备份、迁移",
            "恢复 runbook",
        ),
        "design/workspaces.html": ("工作区", "工作目录", "固定技能"),
        "design/devzones.html": ("开发区", "工作目录不等于安全沙箱", "日志不等于知识"),
        "design/bots.html": ("机器人", "私聊链路", "群聊链路"),
        "design/workflow-permissions.html": (
            "工作流权限",
            "machine-health-check",
            "fterm-run",
            "analyze",
            "summary",
        ),
        "design/knowledge.html": ("日志不等于知识", "当前实现", "后续演进"),
        "en/design/index.html": ("Context assembly", "Agent Cell"),
        "en/design/runtime.html": (
            "Composition root",
            "Startup and shutdown",
            "WebSockets",
        ),
        "en/design/agents.html": (
            "Agents-as-Tools",
            "Reachable DFS",
            "Models, providers",
        ),
        "en/design/sessions-memory.html": (
            "agent_sessions.db",
            "write memory before clearing",
            "Long-term memory",
        ),
        "en/design/workflow-engine.html": (
            "Graph and validation",
            "Run gates",
            "One success and one failure",
        ),
        "en/design/shortcuts.html": (
            "asset and manifest contract",
            "Six execution models",
            "Sensitive input and the AI repair",
        ),
        "en/design/integrations.html": (
            "MCP manifest and transport",
            "Two mandatory guard paths",
            "WeCom: long connection",
        ),
        "en/design/schedules.html": (
            "Six payload kinds",
            "wf:",
            "Overlap, misfires, timezone, and restart",
        ),
        "en/design/notebooks.html": (
            "Source entry",
            "Background generation",
            "Ownership, restart, and deletion",
        ),
        "en/design/processes.html": (
            "Three terminal backends",
            "DONE goal loop",
            "Process groups, recovery, and concurrency",
        ),
        "en/design/security-operations.html": (
            "fail-closed invariants",
            "Backup, migration",
            "recovery runbook",
        ),
        "en/design/workspaces.html": ("Workspaces", "workdir", "Pinned skills"),
        "en/design/devzones.html": (
            "Dev zones",
            "not a security sandbox",
            "Logs are not knowledge",
        ),
        "en/design/bots.html": ("Bots", "Private chat", "Group chat"),
        "en/design/workflow-permissions.html": (
            "Workflow permissions",
            "machine-health-check",
            "fterm-run",
            "analyze",
            "summary",
        ),
        "en/design/knowledge.html": (
            "Logs are not knowledge",
            "Current implementation",
            "Roadmap",
        ),
    }
    for rel, terms in expected.items():
        text = (SITE / rel).read_text(encoding="utf-8")
        for term in terms:
            assert term in text, (rel, term)
        assert 'class="doc-aside"' in text and 'aria-current="page"' in text
        for topic in DESIGN_TOPICS:
            assert f'href="{topic}.html"' in text, (rel, topic)


def test_knowledge_page_explains_four_deposition_products_and_entry_points():
    """沉淀逻辑必须讲清四种产物、两条链和入口,中英页面不能只留一种说法。"""
    expectations = {
        "design/knowledge.html": (
            'id="knowledge-two-tracks"',
            'id="four-kinds"',
            'id="entry-points"',
            "记忆",
            "技能",
            "快捷指令",
            "工作流",
            "request_distillation",
            "propose_sop",
        ),
        "en/design/knowledge.html": (
            'id="knowledge-two-tracks"',
            'id="four-kinds"',
            'id="entry-points"',
            "Memory",
            "Skill",
            "Shortcut",
            "Workflow",
            "request_distillation",
            "propose_sop",
        ),
    }
    for rel, terms in expectations.items():
        text = (SITE / rel).read_text(encoding="utf-8")
        for term in terms:
            assert term in text, (rel, term)
    zh = (SITE / "design/knowledge.html").read_text(encoding="utf-8")
    en = (SITE / "en/design/knowledge.html").read_text(encoding="utf-8")
    # 后台记忆提炼已实现,不能再笼统写成自动知识提炼属于后续演进
    assert "自动知识提炼" not in zh
    assert "Automatic knowledge distillation" not in en
    for rel in ("docs/concepts.html", "en/docs/concepts.html"):
        assert "../design/knowledge.html#four-kinds" in (SITE / rel).read_text(
            encoding="utf-8"
        )


def test_design_index_and_permission_diagrams_are_accessible():
    for rel in (
        "design/index.html",
        "en/design/index.html",
        "design/workflow-permissions.html",
        "en/design/workflow-permissions.html",
    ):
        text = (SITE / rel).read_text(encoding="utf-8")
        assert 'role="img"' in text and "aria-labelledby=" in text
        assert "<title" in text and "<desc" in text and "<figcaption" in text


def test_design_sidebar_remains_usable_with_the_full_chapter_list():
    css = (SITE / "assets/style.css").read_text(encoding="utf-8")
    desktop = css.split(".doc-aside{", 1)[1].split("}", 1)[0]
    mobile = css.split(".doc-aside{position:static", 1)[1].split("}", 1)[0]

    assert "max-height:calc(100vh - 100px)" in desktop
    assert "overflow-y:auto" in desktop
    assert "max-height:none" in mobile
    assert "overflow:visible" in mobile


def test_long_inline_code_wraps_on_mobile_document_pages():
    css = (SITE / "assets/style.css").read_text(encoding="utf-8")
    selectors = ".doc-article :not(pre)>code"
    rule = css.split(selectors + "{", 1)[1].split("}", 1)[0]
    assert "overflow-wrap:anywhere" in rule
    assert "word-break:break-word" in rule
    code_path = css.split(".design-code{", 1)[1].split("}", 1)[0]
    assert "overflow-wrap:anywhere" in code_path
    table = css.split(".doc-article table{display:block", 1)[1].split("}", 1)[0]
    assert "max-width:100%" in table
    assert "overflow-x:auto" in table


def test_design_prev_next_navigation_and_legacy_redirects():
    for position, current in enumerate(DESIGN_TOPICS):
        for prefix in ("design/", "en/design/"):
            text = (SITE / prefix / f"{current}.html").read_text(encoding="utf-8")
            nav = text.split('<nav class="pn-row"', 1)[1].split("</nav>", 1)[0]
            if position:
                previous = DESIGN_TOPICS[position - 1]
                assert f'href="{previous}.html"' in nav, (prefix, current, previous)
            if position + 1 < len(DESIGN_TOPICS):
                following = DESIGN_TOPICS[position + 1]
                assert f'href="{following}.html"' in nav, (prefix, current, following)
    for rel in LEGACY_DESIGN_PAGES:
        text = (SITE / rel).read_text(encoding="utf-8")
        assert 'http-equiv="refresh" content="0; url=design/index.html"' in text
        assert 'rel="canonical" href="design/index.html"' in text
        assert 'href="design/index.html"' in text
