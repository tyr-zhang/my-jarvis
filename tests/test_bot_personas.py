"""随包 agency-agents 人设目录：完整性、许可归属、API 投影与前端分组查找。"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PERSONAS = ROOT / "my_jarvis" / "bots" / "personas"


def test_catalog_integrity_and_attribution():
    from my_jarvis.bots import profile

    data = json.loads(profile.PERSONAS_PATH.read_text(encoding="utf-8"))
    assert data["source"]["repo"] == "https://github.com/msitarzewski/agency-agents"
    assert re.fullmatch(r"[0-9a-f]{40}", data["source"]["commit"])
    assert data["source"]["license"] == "MIT"
    assert (PERSONAS / "LICENSE").is_file() and (PERSONAS / "README.md").is_file()
    assert len(data["divisions"]) == 18 and len(data["templates"]) == 284
    ids = [t["id"] for t in data["templates"]]
    assert len(set(ids)) == len(ids)
    groups = {d["id"] for d in data["divisions"]}
    for t in data["templates"]:
        assert t["group"] in groups and t["source"] == "agency-agents"
        assert t["name"] and len(t["name"]) <= 40
        assert len(t["title"]) <= 60 and len(t["description"]) <= 8000
        assert len(t["summary"]) <= 180 and t["summary"]
        assert re.fullmatch(r"#[0-9a-fA-F]{6}", t["avatar_color"])
        assert len(t["avatar_emoji"].encode("utf-16-le")) // 2 <= 4
        assert t["greeting"] and len(t["greeting"]) <= 500


def test_profile_loader_projections_and_cache():
    from my_jarvis.bots import profile

    profile.clear_persona_cache()
    items = profile.list_templates()
    assert len(items) == 290
    assert sum(1 for t in items if t["group"] == "preset") == 6
    assert all(len(t["description"]) <= 180 for t in items)
    assert all("summary" in t for t in items)
    full = profile.get_template(items[0]["id"])
    assert full and len(full["description"]) > 200
    assert profile.get_template("nope") is None
    divisions = profile.template_divisions()
    assert len(divisions) == 19 and divisions[-1]["id"] == "preset"
    assert sum(d["count"] for d in divisions) == 290
    assert profile.persona_source()["license"] == "MIT"


def test_webui_grouped_picker_and_i18n():
    bots = (ROOT / "my_jarvis" / "webui" / "bots.js").read_text(encoding="utf-8")
    catalog = (ROOT / "my_jarvis" / "webui" / "i18n.js").read_text(encoding="utf-8")
    css = (ROOT / "my_jarvis" / "webui" / "style.css").read_text(encoding="utf-8")
    # 回归：容器 id 曾多写一个引号，导致 #bt-groups button 选择器匹配不到、分类点击不过滤
    assert "id=bt-groups style=" in bots and "id=bt-groups'" not in bots
    assert 'd.querySelectorAll("#bt-groups button")' in bots
    assert 'if(group!=="all"&&x.group!==group)return false;' in bots
    assert ".chip-btn.on" in css
    assert "id=bt-q" in bots and "id=bt-count" in bots
    assert (
        "/api/bots/templates/" in bots and "encodeURIComponent(btn.dataset.i)" in bots
    )
    assert "data-g=" in bots and "x.summary" in bots
    assert "var BOT_TEMPLATE_I18N" in catalog
    for key in (
        "内置 agency-agents 人设目录与预置岗位：按分组挑选或搜索，一键复制为机器人，字段可改。",
        "搜索名称 / 描述 / 分组…",
        " 个模板",
        "(无匹配模板——调整搜索或分组)",
    ):
        assert json.dumps(key, ensure_ascii=False) in catalog, key
    assert not re.search(r"""fetch\(\s*["']/api/""", bots)


def test_generator_is_reproducible_with_explicit_encoding():
    """生成器只做数据转换：pathlib + 显式 encoding，无 shell=True。"""
    src = (ROOT / "scripts" / "build_bot_personas.py").read_text(encoding="utf-8")
    assert "from pathlib import Path" in src
    assert 'encoding="utf-8"' in src and "shell=True" not in src
    assert "os.path.join" not in src
    # 不联网：只验证缺参数时的用法提示
    r = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "build_bot_personas.py")],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=15,
        check=False,
    )
    assert r.returncode == 2 and "usage" in r.stderr

    if shutil.which("node"):
        catalog = (ROOT / "my_jarvis" / "webui" / "i18n.js").read_text(encoding="utf-8")
        block = catalog.split("var BOT_TEMPLATE_I18N = {", 1)[1].split("};", 1)[0]
        keys = re.findall(r'^  "((?:[^"\\]|\\.)*)": \[', block, re.MULTILINE)
        assert len(keys) == 4
        assert "I18N_DICT.en[k] = BOT_TEMPLATE_I18N[k][1]" in catalog
