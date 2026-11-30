"""Favicon and the public page's head: the event name in <title> and the tags
link previews read (they don't run app.js)."""

from html.parser import HTMLParser
from pathlib import Path

import pytest

from lanparty import create_app
from tests.helpers import EVENT_CODE, first_event_id, other_connection, set_event_code, set_event_setting

STATIC = Path(__file__).parent.parent / "lanparty" / "static"


@pytest.fixture
def app(tmp_path):
    return set_event_code(create_app({"TESTING": True, "DATABASE": str(tmp_path / "test.sqlite3"),
                                      "ADMIN_PASSWORD": "s3cret"}))


class Head(HTMLParser):
    """Collects what a link preview would read from a page."""

    def __init__(self, html):
        super().__init__()
        self.title, self.h1, self.meta, self.links, self.lang = "", "", {}, [], None
        self._in = None
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "html":
            self.lang = a.get("lang")
        elif tag == "meta" and (a.get("property") or a.get("name")):
            self.meta[a.get("property") or a.get("name")] = a.get("content")
        elif tag == "link":
            self.links.append(a)
        elif tag == "title" or (tag == "h1" and a.get("id") == "event-name"):
            self._in = tag

    def handle_endtag(self, tag):
        self._in = None

    def handle_data(self, data):
        if self._in == "title":
            self.title += data
        elif self._in == "h1":
            self.h1 += data


def head(app, **headers):
    res = app.test_client().get("/", headers=headers)
    assert res.status_code == 200 and res.mimetype == "text/html"
    return res, Head(res.get_data(as_text=True))


def test_title_and_preview_tags_name_the_active_event(app):
    set_event_setting(app, "event_name", "Winter LAN 2027")
    set_event_setting(app, "description", "Bring your own PC.\n\nPizza on Saturday.")
    res, page = head(app)
    assert page.title == "Winter LAN 2027 – Seat Registration"
    assert page.h1 == "Winter LAN 2027"
    assert page.meta["og:title"] == "Winter LAN 2027 – Seat Registration"
    assert page.meta["og:site_name"] == "Winter LAN 2027"
    assert page.meta["og:type"] == "website"
    assert page.meta["og:description"] == page.meta["description"] == "Bring your own PC. Pizza on Saturday."
    # the name can change any time: browsers revalidate instead of showing a stale one
    assert res.headers["Cache-Control"] == "no-cache"
    assert "Content-Security-Policy" in res.headers


def test_title_is_translated_for_the_request_language(app):
    set_event_setting(app, "event_name", "Winter LAN")
    _, page = head(app, **{"Accept-Language": "de-DE,de;q=0.9"})
    assert page.title == page.meta["og:title"] == "Winter LAN – Platzanmeldung"
    assert page.lang == "de-DE"


def test_event_texts_are_escaped(app):
    name = '</title><script>alert(1)</script>" onload="x'
    set_event_setting(app, "event_name", name)
    set_event_setting(app, "description", '"><img src=x onerror=alert(1)>')
    res, page = head(app)
    html = res.get_data(as_text=True)
    assert "<script>alert" not in html and "<img src=x" not in html
    assert page.title == f"{name} – Seat Registration" and page.h1 == name
    assert page.meta["og:site_name"] == name
    assert page.meta["og:description"] == '"><img src=x onerror=alert(1)>'


def test_long_descriptions_are_shortened(app):
    set_event_setting(app, "description", "word " * 100)
    _, page = head(app)
    assert len(page.meta["og:description"]) <= 200 and page.meta["og:description"].endswith("…")


def test_no_description_tags_without_a_description(app):
    _, page = head(app)
    assert "og:description" not in page.meta and "description" not in page.meta


def test_next_upcoming_event_names_the_page_while_none_is_open(app):
    set_event_setting(app, "event_name", "Summer LAN")
    set_event_setting(app, "description", "Not public before registration opens.")
    set_event_setting(app, "registration_opens", "2026-07-01T10:00")
    set_event_setting(app, "event_start", "2026-08-01T10:00")
    set_event_setting(app, "event_end", "2026-08-03T18:00")
    assert app.test_client().get("/api/info").get_json()["active"] is False
    res, page = head(app)
    assert page.title == "Summer LAN – Seat Registration"
    assert page.h1 == "LAN Party"   # the heading shows only the active event, like app.js
    # /api/info doesn't show an upcoming event's description, so the page doesn't either
    assert "Not public" not in res.get_data(as_text=True)


def test_draft_event_is_not_named(app):
    set_event_setting(app, "event_name", "Secret Draft LAN")
    set_event_setting(app, "registration_opens", "")
    res, page = head(app)
    assert page.title == "LAN Party – Seat Registration"
    assert "Secret Draft" not in res.get_data(as_text=True)


def test_event_turned_into_a_draft_meanwhile_is_not_named(app, monkeypatch):
    """Another worker makes the active event a draft and renames it between the
    page's choice of event and its reading of the name (PR #17 review): the page
    must show one consistent state, never the new name of a now unpublished event."""
    import threading

    from lanparty import settings

    set_event_setting(app, "event_name", "Public LAN")
    with app.app_context():
        from lanparty.db import get_db
        event_id = first_event_id(get_db())
    real = settings.load
    state = {"thread": None}

    def concurrent_edit():
        other = other_connection(app)
        for key, value in (("event_name", "Secret Draft LAN"), ("registration_opens", "")):
            other.execute("UPDATE event_settings SET value = ? WHERE event_id = ? AND key = ?",
                          (value, event_id, key))
        other.commit()
        other.close()

    def hooked(eid):
        if state["thread"] is None:
            state["thread"] = threading.Thread(target=concurrent_edit)
            state["thread"].start()
            # SQLite: the edit waits for the snapshot; PostgreSQL: it commits, unseen
            state["thread"].join(timeout=0.5)
        return real(eid)

    monkeypatch.setattr(settings, "load", hooked)
    res, page = head(app)
    state["thread"].join()
    monkeypatch.undo()
    assert "Secret Draft" not in res.get_data(as_text=True)
    assert page.title == "Public LAN – Seat Registration"
    # afterwards the draft is not named at all
    _, page = head(app)
    assert page.title == "LAN Party – Seat Registration"


def test_page_never_contains_the_event_code(app):
    res, _ = head(app)
    assert EVENT_CODE not in res.get_data(as_text=True)


def test_favicon_is_served():
    app = create_app({"TESTING": True, "DATABASE": ":memory:"})
    client = app.test_client()
    ico = client.get("/favicon.ico")
    assert ico.status_code == 200 and ico.mimetype == "image/x-icon"
    assert ico.data[:4] == b"\x00\x00\x01\x00"          # ICO header
    svg = client.get("/static/favicon.svg")
    assert svg.status_code == 200 and svg.mimetype == "image/svg+xml"
    png = client.get("/static/apple-touch-icon.png")
    assert png.status_code == 200 and png.data[:8] == b"\x89PNG\r\n\x1a\n"


def test_favicon_svg_has_no_scripts():
    # served from our origin: an SVG opened directly could run scripts
    svg = (STATIC / "favicon.svg").read_text()
    assert "<script" not in svg and "on" + "load" not in svg and "href" not in svg


@pytest.mark.parametrize("page", sorted(p.name for p in STATIC.glob("*.html")))
def test_every_page_links_the_icons(page):
    links = Head((STATIC / page).read_text()).links
    icons = {(link["rel"], link["href"]) for link in links if "icon" in link["rel"]}
    assert icons == {("icon", "/static/favicon.svg"), ("icon", "/favicon.ico"),
                     ("apple-touch-icon", "/static/apple-touch-icon.png")}
