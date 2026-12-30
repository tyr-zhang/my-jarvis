"""新一轮 UX 顺滑度优化：聊天附件解析、顶栏去拥挤、API_PREFIX、连接状态、审计导出与计时器。"""

from __future__ import annotations

import csv
import importlib
import io
import json
import re
import zipfile
from pathlib import Path

import pytest

WEBUI = Path(__file__).resolve().parent.parent / "my_jarvis" / "webui"


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_HOME", str(tmp_path))
    from my_jarvis.gateway import paths

    importlib.reload(paths)
    from my_jarvis.gateway import app as app_mod

    importlib.reload(app_mod)
    from fastapi.testclient import TestClient

    with TestClient(app_mod.app) as c:
        yield c, app_mod


def _minimal_pdf(text: str) -> bytes:
    stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode("ascii")
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        (
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
            b"/Resources << /Font << /F1 5 0 R >> >> >>"
        ),
        b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offs = [0]
    for i, obj in enumerate(objs, 1):
        offs.append(len(out))
        out += f"{i} 0 obj\n".encode() + obj + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n".encode() + b"0000000000 65535 f \n"
    for off in offs[1:]:
        out += f"{off:010d} 00000 n \n".encode()
    out += (
        f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n"
    ).encode()
    return bytes(out)


def _minimal_docx(text: str) -> bytes:
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body><w:p><w:r><w:t>{text}</w:t></w:r></w:p></w:body></w:document>"
    ).encode()
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("word/document.xml", xml)
    return buf.getvalue()


def test_extract_text_endpoint_supports_office_pdf_csv(client):
    c, app_mod = client
    h = {"X-Jarvis-Token": app_mod.TOKEN}

    cases = [
        ("report.pdf", _minimal_pdf("Hello PDF"), "Hello PDF"),
        ("notes.docx", _minimal_docx("Hello Word"), "Hello Word"),
        ("data.csv", b"a,b\n1,2\n", "a,b"),
    ]
    from openpyxl import Workbook
    from pptx import Presentation

    wb = Workbook()
    wb.active["A1"] = "Hello Excel"
    xlsx = io.BytesIO()
    wb.save(xlsx)
    cases.append(("sheet.xlsx", xlsx.getvalue(), "Hello Excel"))

    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    box = slide.shapes.add_textbox(0, 0, 100000, 100000)
    box.text_frame.text = "Hello Slides"
    pptx = io.BytesIO()
    prs.save(pptx)
    cases.append(("deck.pptx", pptx.getvalue(), "Hello Slides"))

    for name, data, needle in cases:
        r = c.post("/api/extract-text", headers=h, files={"file": (name, data)})
        assert r.status_code == 200, (name, r.text)
        d = r.json()
        assert d["ok"] is True and d["name"] == name
        assert needle in d["text"]
        assert d["chars"] == len(d["text"])


def test_extract_text_endpoint_auth_and_errors(client):
    c, app_mod = client
    h = {"X-Jarvis-Token": app_mod.TOKEN}
    assert (
        c.post("/api/extract-text", files={"file": ("a.txt", b"x")}).status_code == 401
    )
    assert (
        c.post(
            "/api/extract-text", headers=h, files={"file": ("a.txt", b"")}
        ).status_code
        == 400
    )
    r = c.post("/api/extract-text", headers=h, files={"file": ("old.doc", b"binary")})
    assert r.status_code == 400 and ".docx" in r.json()["detail"]


def test_audit_export_respects_filters_and_uses_utf8_bom(client):
    c, app_mod = client
    h = {"X-Jarvis-Token": app_mod.TOKEN}
    app_mod.store.audit(
        "web", "ws-1", "run_command", {"cmd": "echo hi"}, "allow", "r1", 0, 10
    )
    app_mod.store.audit(
        "web", "ws-1", "write_file", {"path": "a.txt"}, "deny", "r2", 1, 5
    )

    r = c.get("/api/audit/export", headers=h, params={"tool_name": "run_command"})
    assert r.status_code == 200
    assert "text/csv" in r.headers["content-type"]
    assert "attachment" in r.headers["content-disposition"]
    assert r.content.startswith(b"\xef\xbb\xbf")
    rows = list(csv.DictReader(io.StringIO(r.content.decode("utf-8-sig"))))
    assert len(rows) == 1
    assert rows[0]["tool_name"] == "run_command"
    assert rows[0]["decision"] == "allow"
    assert json.loads(rows[0]["params_json"]) == {"cmd": "echo hi"}

    r2 = c.get("/api/audit/export", headers=h, params={"only_failed": "true"})
    rows2 = list(csv.DictReader(io.StringIO(r2.content.decode("utf-8-sig"))))
    assert len(rows2) == 1 and rows2[0]["tool_name"] == "write_file"
    assert c.get("/api/audit/export").status_code == 401


def test_chat_attachment_extracts_documents_via_api():
    ws = (WEBUI / "workspaces.js").read_text(encoding="utf-8")
    assert '"/api/extract-text"' in ws
    assert (
        "DOC_EXTS" in ws
        and ".pdf" in ws
        and ".docx" in ws
        and ".xlsx" in ws
        and ".pptx" in ws
    )
    assert 't(" 字符")' in ws or "a.chars" in ws
    assert 'status:"parsing"' in ws


def test_workspace_header_moves_low_frequency_actions_into_more_menu():
    ws = (WEBUI / "workspaces.js").read_text(encoding="utf-8")
    head = ws.split("function renderHead()", 1)[1].split("function assetKindLabel", 1)[
        0
    ]
    high_freq = head.split("<details class='ws-more'>", 1)[0]
    menu = head.split("<div class='ws-more-menu'>", 1)[1].split("</div></details>", 1)[
        0
    ]
    for btn in ("ws-export", "ws-distill", "ws-edit"):
        assert btn in high_freq
    assert "<details class='ws-more'>" in head
    for btn in ("ws-compact", "ws-auto", "ws-clear", "ws-del"):
        assert btn not in high_freq and btn in menu
    assert "ws-debug" in menu


def test_skills_upload_uses_api_prefix():
    skills = (WEBUI / "skills.js").read_text(encoding="utf-8")
    assert 'API_PREFIX+"/api/skills/upload"' in skills
    assert 'API_PREFIX+"/api/skills/"' in skills
    for js in WEBUI.glob("*.js"):
        assert not re.search(
            r"""fetch\(\s*["']/api/""", js.read_text(encoding="utf-8")
        ), js.name


def test_topbar_connection_status_theme_cycle_and_narrow_sidebar():
    html = (WEBUI / "index.html").read_text(encoding="utf-8")
    css = (WEBUI / "style.css").read_text(encoding="utf-8")
    app = (WEBUI / "app.js").read_text(encoding="utf-8")
    assert 'id="conn-status"' in html and 'id="theme-btn"' in html
    assert (
        ".conn-status.online" in css
        and ".conn-status.reconnecting" in css
        and ".conn-status.offline" in css
    )
    assert "function setConnStatus(" in app
    assert "cur.onopen" in app and "cur.onclose" in app
    assert "THEMES[(i+1)%THEMES.length]" in app
    assert "window.innerWidth<860" in app and "jarvis-sidebar-collapsed" in app


def test_audit_timer_cleanup_quick_filters_and_export():
    audit = (WEBUI / "audit.js").read_text(encoding="utf-8")
    app = (WEBUI / "app.js").read_text(encoding="utf-8")
    assert "onViewUnmount(stopAuditTimer)" in audit
    assert "runViewCleanups()" in app
    assert "/api/audit/export" in audit
    for chip in ("au-today", "au-7d", "au-reset", "au-export"):
        assert chip in audit


def test_execution_elapsed_timer_in_workspaces_and_bots():
    for name in ("workspaces.js", "bots.js"):
        src = (WEBUI / name).read_text(encoding="utf-8")
        assert "thinking-elapsed" in src
        assert "setInterval(tickElapsed,1000)" in src
        assert "clearInterval(runTimer)" in src
        assert "onViewUnmount" in src


def test_command_palette_supports_keyboard_navigation():
    app = (WEBUI / "app.js").read_text(encoding="utf-8")
    assert (
        'e.key==="ArrowDown"' in app
        and 'e.key==="ArrowUp"' in app
        and 'e.key==="Enter"' in app
    )
    assert "setCursor(" in app and "paletteRows()" in app
    assert ".cmdk-row.active" in (WEBUI / "style.css").read_text(encoding="utf-8")
