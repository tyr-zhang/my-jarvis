"""网页控制台顶栏：精简状态展示与官网入口。"""

from __future__ import annotations

from html.parser import HTMLParser
from pathlib import Path

WEBUI = Path(__file__).resolve().parent.parent / "my_jarvis" / "webui"
OFFICIAL_SITE = "https://tyr-zhang.github.io/my-jarvis/index.html"


class _WebsiteLinkParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.attrs: dict[str, str] = {}
        self.text: list[str] = []
        self._inside = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        if tag == "a" and values.get("id") == "website-link":
            self.attrs = {key: value or "" for key, value in values.items()}
            self._inside = True

    def handle_endtag(self, tag: str) -> None:
        if tag == "a" and self._inside:
            self._inside = False

    def handle_data(self, data: str) -> None:
        if self._inside:
            self.text.append(data)


def test_official_website_opens_safely_in_new_tab():
    parser = _WebsiteLinkParser()
    parser.feed((WEBUI / "index.html").read_text(encoding="utf-8"))

    assert parser.attrs.get("href") == OFFICIAL_SITE
    assert parser.attrs.get("class") == "site-link"
    assert parser.attrs.get("target") == "_blank"
    assert set(parser.attrs.get("rel", "").split()) >= {"noopener", "noreferrer"}
    assert "".join(parser.text).strip() == "官网"


def test_website_link_is_included_in_static_translations():
    catalog = (WEBUI / "i18n.js").read_text(encoding="utf-8")

    assert "#website-link" in catalog
    assert 'I18N_DICT["zh-TW"]["官网"] = "官網";' in catalog
    assert 'I18N_DICT.en["官网"] = "Website";' in catalog


def test_summary_status_is_removed_but_brand_version_remains():
    html = (WEBUI / "index.html").read_text(encoding="utf-8")
    css = (WEBUI / "style.css").read_text(encoding="utf-8")
    app = (WEBUI / "app.js").read_text(encoding="utf-8")

    assert 'id="pill"' not in html
    assert ".pill" not in css
    assert 'getElementById("pill")' not in app
    assert 'id="ver"' in html
    assert 'getElementById("ver").textContent="v"+s.version' in app
