"""工作区图片：markdown 内联图片的安全渲染与聊天附件直接展示。"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
WEBUI = ROOT / "my_jarvis" / "webui"

HARNESS = r"""
const vm=require("vm");
function esc(s){return (s==null?"":String(s)).replace(/&/g,"&amp;").replace(/</g,"&lt;")
  .replace(/>/g,"&gt;").replace(/"/g,"&quot;").replace(/'/g,"&#39;");}
const ctx={esc, t:s=>s, console, API_PREFIX:"/jarvis", TOKEN:"tok"};
vm.createContext(ctx);
vm.runInContext(process.argv[1], ctx);
const cases=[
 ["![a](data:image/png;base64,AAAA)", true, "data:image/png;base64,AAAA"],
 ["![alt](https://example.com/a.png)", true, "https://example.com/a.png"],
 ["![x](/jarvis/assets/img/a.png)", true, "/jarvis/assets/img/a.png"],
 ["![x](javascript:alert(1))", false, ""],
 ["![x](data:text/html;base64,PHNjcmlwdD4=)", false, ""],
 ["![x](https://x.com/a.png&amp;quot;onerror=alert(1))", false, ""],
 ["[link](https://example.com)", false, ""],
 ["图在 /Users/x/Documents/a.png", true, "/api/media?path="],
 ["![x](javascript:alert(1)) 和 /etc/hosts", false, ""]
];
const out=cases.map(([src,want,needle])=>{
  const h=ctx.renderMarkdown(src);
  const has=/<img class="md-img"/.test(h);
  return {src, has, want, ok:has===want && (!needle||h.indexOf(needle)>=0)};
});
console.log(JSON.stringify(out));
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_markdown_renders_safe_images_inline():
    app = (WEBUI / "app.js").read_text(encoding="utf-8")
    fn = app.split("function renderMarkdown(", 1)[1].split(
        "function bindCopyButtons", 1
    )[0]
    fn = "function renderMarkdown(" + fn.rsplit("}", 1)[0] + "}"
    r = subprocess.run(
        ["node", "-e", HARNESS, fn],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=15,
        check=False,
    )
    assert r.returncode == 0, r.stdout + r.stderr
    out = json.loads(r.stdout)
    for case in out:
        assert case["ok"], case


def test_workspace_attachments_display_images_without_sending_base64():
    ws = (WEBUI / "workspaces.js").read_text(encoding="utf-8")
    css = (WEBUI / "style.css").read_text(encoding="utf-8")
    assert "IMAGE_EXTS" in ws and "readAsDataURL" in ws
    assert 'src.slice(0,11)!=="data:image/"' in ws
    assert "attach-img" in ws and "chat-img" in ws
    assert "shownImages" in ws and "本机路径: " in ws and "read_image" in ws
    assert 't("图片")' in ws
    assert ".md-img{" in css and ".attach-img{" in css and ".chat-img{" in css
    # 图像 base64 不作为文本附件发给模型
    assert "[图片附件: " in ws and "reader.readAsText(f)" in ws
    assert "/api/workspaces/" in ws and "uploading" in ws


@pytest.fixture()
def client(tmp_path, monkeypatch):
    import importlib

    monkeypatch.setenv("JARVIS_HOME", str(tmp_path))
    from my_jarvis.gateway import paths

    importlib.reload(paths)
    import my_jarvis.gateway.session as session_mod

    importlib.reload(session_mod)
    import my_jarvis.tools.memory as memory_mod

    importlib.reload(memory_mod)
    import my_jarvis.gateway.router as router_mod

    importlib.reload(router_mod)
    import my_jarvis.gateway.app as app_mod

    importlib.reload(app_mod)
    from fastapi.testclient import TestClient

    with TestClient(app_mod.app) as c:
        yield c, app_mod, paths


_PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\x0bIDATx\x9cc\xfc\xff"
    b"\x1f\x00\x03\x03\x02\x00\xe5\xd4\xb3\x1a\x00\x00\x00\x00IEND\xaeB`\x82"
)


def test_image_upload_and_media_endpoints(client):
    c, app_mod, paths = client
    h = {"X-Jarvis-Token": app_mod.TOKEN}
    ws = c.get("/api/workspaces", headers=h).json()[0]["id"]
    r = c.post(
        f"/api/workspaces/{ws}/images",
        headers=h,
        files={"file": ("a.png", _PNG, "image/png")},
    )
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["ok"] and d["path"].endswith(".png") and Path(d["path"]).is_file()
    assert (paths.DATA_DIR / "workspace" / "images" / ws).is_dir()

    img = c.get(d["url"] + "?token=" + app_mod.TOKEN)
    assert img.status_code == 200 and img.headers["content-type"] == "image/png"
    assert c.get(d["url"]).status_code == 401
    media = c.get("/api/media", params={"path": d["path"], "token": app_mod.TOKEN})
    assert media.status_code == 200 and media.content == _PNG
    assert (
        c.get(
            "/api/media", params={"path": "/etc/hosts", "token": app_mod.TOKEN}
        ).status_code
        == 404
    )
    assert (
        c.get(
            "/api/media",
            params={"path": "~/.my-jarvis/../../etc/passwd", "token": app_mod.TOKEN},
        ).status_code
        == 404
    )
    assert c.get("/api/media", params={"path": d["path"]}).status_code == 401
    assert (
        c.post(
            f"/api/workspaces/{ws}/images",
            headers=h,
            files={"file": ("x.txt", b"hi", "text/plain")},
        ).status_code
        == 400
    )
