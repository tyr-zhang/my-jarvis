"""知识库控制台页：注册/导航、i18n 双语、转义与 API 约定。"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WEBUI = ROOT / "my_jarvis" / "webui"


def _run_node(harness: str, *paths: Path) -> str:
    node = shutil.which("node")
    if not node:
        return ""
    result = subprocess.run(
        [node, "-e", harness, *(str(p) for p in paths)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=15,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout


def test_knowledge_page_registered_and_nav_script_wired():
    html = (WEBUI / "index.html").read_text(encoding="utf-8")
    js = (WEBUI / "knowledge.js").read_text(encoding="utf-8")
    assert '<a href="#/knowledge" data-route="knowledge">知识库</a>' in html
    assert html.index('<script src="knowledge.js"></script>') < html.index(
        "<script>boot();</script>"
    )
    assert 'register("knowledge"' in js
    assert "onViewUnmount(stopPolling)" in js
    assert "/api/knowledge/repos" in js
    assert "/api/knowledge/query" not in js and "试查" not in js
    assert 'id="kb-tabs"' in js and 'data-t="repos" class="on"' in js
    assert 'data-t="wiki"' in js and 'id="kb-tab-wiki" class="hidden"' in js
    assert 't("代码仓库")' in js and 't("功能建设中")' in js
    assert 'id="kb-name"' not in js and 't("仓库地址 (https / git)")' in js
    assert "git://" in js and "{name:name" not in js
    assert not re.search(r"""fetch\(\s*["']/api/""", js)
    assert "API_PREFIX" not in js or "api(" in js


def test_knowledge_i18n_has_all_locales():
    harness = r"""
const fs = require("fs"), vm = require("vm");
const ctx = {localStorage: {getItem: function(){return "zh-CN";}}, console: console};
vm.createContext(ctx);
vm.runInContext(fs.readFileSync(process.argv[1], "utf8"), ctx);
const block = fs.readFileSync(process.argv[1], "utf8")
  .split("var KNOWLEDGE_I18N = {", 2)[1].split("};", 1)[0];
const keys = [...block.matchAll(/"((?:[^"\\]|\\.)*)":\s*\[/g)].map(m => JSON.parse('"' + m[1] + '"'));
const js = fs.readFileSync(process.argv[2], "utf8");
const used = new Set([...js.matchAll(/\bt\("([^"]+)"\)/g)].map(m => m[1]));
const missing = [];
for (const k of keys) for (const lang of ["en", "zh-TW"]) {
  const v = ctx.I18N_DICT[lang][k];
  if (typeof v !== "string" || !v) missing.push(lang + ":" + k);
}
const noDict = [...used].filter(k => !(k in ctx.I18N_DICT.en) || !(k in ctx.I18N_DICT["zh-TW"]));
console.log(JSON.stringify({count: keys.length, missing, noDict}));
"""
    out = _run_node(harness, WEBUI / "i18n.js", WEBUI / "knowledge.js")
    if not out:  # node 不可用时退回静态检查
        catalog = (WEBUI / "i18n.js").read_text(encoding="utf-8")
        assert "var KNOWLEDGE_I18N" in catalog
        return
    r = json.loads(out)
    assert r["count"] >= 30
    assert r["missing"] == [] and r["noDict"] == []


def test_knowledge_page_escapes_untrusted_output():
    js = (WEBUI / "knowledge.js").read_text(encoding="utf-8")
    # 服务端文本全部 esc()，没有试查结果的 innerHTML 注入面
    for field in ("esc(r.name)", "esc(r.url)", "esc(r.last_error)", "esc(s.cron)"):
        assert field in js, field


def test_knowledge_wiki_tab_is_only_a_placeholder():
    js = (WEBUI / "knowledge.js").read_text(encoding="utf-8")
    wiki = js.split('<div id="kb-tab-wiki" class="hidden">', 1)[1].split(
        "</div></div>", 1
    )[0]
    assert 't("功能建设中")' in wiki
    assert "api(" not in wiki and "fetch(" not in wiki
    assert 'class="panel kb-wiki-soon"' in wiki


def test_site_page_count_baseline_and_cron_label_updated():
    test_site = (ROOT / "tests" / "test_site.py").read_text(encoding="utf-8")
    assert "len(routes) == 15" in test_site
    assert "十五页" in (ROOT / "site" / "index.html").read_text(encoding="utf-8")
    assert "Fifteen pages" in (ROOT / "site" / "en" / "index.html").read_text(
        encoding="utf-8"
    )
    sched = (WEBUI / "schedules.js").read_text(encoding="utf-8")
    assert 'knowledge_sync:t("知识库同步")' in sched
