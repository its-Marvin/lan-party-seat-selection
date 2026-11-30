"""The audit log on its own admin page (/admin/audit): paging, filters, the security
highlighting decided on the server, the overview card, and strict query parameters."""

import json
from pathlib import Path
import re

import pytest

from lanparty import create_app
from lanparty import security as sec
from tests.helpers import set_event_code

ROOT = Path(__file__).parent.parent
STATIC = ROOT / "lanparty/static"
ADMIN_PW = "correct horse battery"
ADMIN_PAGES = ("admin.html", "admin-events.html", "admin-settings.html", "admin-mail.html",
               "admin-security.html", "admin-audit.html")


@pytest.fixture
def app(tmp_path):
    return set_event_code(create_app({"TESTING": True, "DATABASE": str(tmp_path / "audit.sqlite3"),
                                      "ADMIN_PASSWORD": ADMIN_PW}))


@pytest.fixture
def admin(app):
    c = app.test_client()
    assert c.post("/api/admin/login", json={"name": "Test Admin", "password": ADMIN_PW}).status_code == 200
    return c


def add_entries(app, entries):
    """entries: (actor, action, details) tuples, inserted in this order (oldest first)."""
    with app.app_context():
        for actor, action, details in entries:
            sec.record_audit(actor, action, **details)
        sec.get_db().commit()


def page(admin, **params):
    res = admin.get("/api/admin/audit", query_string=params)
    assert res.status_code == 200, res.get_json()
    return res.get_json()


def all_ids(app):
    with app.app_context():
        return [r["id"] for r in sec.get_db().execute("SELECT id FROM audit_log ORDER BY id DESC").fetchall()]


# --- the page ---------------------------------------------------------------------

def test_the_audit_page_is_served_and_linked_from_every_admin_page(app):
    client = app.test_client()
    html = client.get("/admin/audit").get_data(as_text=True)
    assert "admin-audit.js" in html and 'id="audit"' in html and 'id="audit-filter"' in html
    for name in ADMIN_PAGES:
        nav = (STATIC / name).read_text().split('id="admin-nav"', 1)[1].split("</nav>", 1)[0]
        assert '<a href="/admin/audit" data-i18n="admin.nav.audit">' in nav, name
    assert 'href="/admin/audit"' in (STATIC / "admin.html").read_text().split('class="overview-grid"', 1)[1]


def test_the_security_page_no_longer_shows_the_log():
    assert 'id="audit"' not in (STATIC / "admin-security.html").read_text()
    js = (STATIC / "admin-security.js").read_text()
    assert "/admin/audit" not in js and "SECURITY_ACTIONS" not in js


def test_the_page_takes_the_highlighting_from_the_server():
    js = (STATIC / "admin-audit.js").read_text()
    assert "e.security" in js and "SECURITY_ACTIONS" not in js
    assert "innerHTML" not in js        # entries are attacker-influenced text (names, emails)


def test_the_page_needs_a_session(app):
    assert app.test_client().get("/api/admin/audit").status_code == 401


# --- paging -------------------------------------------------------------------------

def test_pages_follow_each_other_without_gaps_or_repeats(app, admin):
    add_entries(app, [("Bob", "payment.confirmed", {"n": i}) for i in range(450)])
    expected = all_ids(app)
    seen, before = [], None
    while True:
        params = {"limit": 200} | ({"before": before} if before is not None else {})
        data = page(admin, **params)
        assert len(data["entries"]) <= 200
        seen += [e["id"] for e in data["entries"]]
        before = data["next_before"]
        if before is None:
            break
    assert seen == expected            # newest first, every entry exactly once


def test_no_cursor_when_the_last_page_is_exactly_full(app, admin):
    add_entries(app, [("Bob", "payment.confirmed", {"n": i}) for i in range(9)])   # + the admin login
    assert len(all_ids(app)) == 10
    data = page(admin, limit=10)
    assert len(data["entries"]) == 10 and data["next_before"] is None
    first = page(admin, limit=5)
    assert first["next_before"] == first["entries"][-1]["id"]


def test_default_is_the_latest_200(app, admin):
    add_entries(app, [("Bob", "payment.confirmed", {"n": i}) for i in range(250)])
    data = page(admin)
    assert len(data["entries"]) == 200 and data["entries"][0]["details"] == {"n": 249}


# --- filters ------------------------------------------------------------------------

def test_search_matches_actor_action_and_details_ignoring_case(app, admin):
    add_entries(app, [
        ("Bob", "payment.confirmed", {"name": "Jürgen Müller", "email": "jm@example.com"}),
        ("Carol", "user.moved", {"name": "Anna", "to": "B7"}),
        ("Dave", "layout.saved", {}),
    ])
    assert [e["actor"] for e in page(admin, q="MÜLLER")["entries"]] == ["Bob"]   # also on PostgreSQL
    assert [e["actor"] for e in page(admin, q="carol")["entries"]] == ["Carol"]
    assert [e["actor"] for e in page(admin, q="LAYOUT.")["entries"]] == ["Dave"]
    assert page(admin, q="  b7 ")["entries"][0]["actor"] == "Carol"               # trimmed
    assert page(admin, q="nobody")["entries"] == []


def test_search_text_is_not_sql(app, admin):
    add_entries(app, [("Bob", "user.moved", {"to": "A1"}), ("Bob", "user.moved", {"to": "A_1"})])
    assert [e["details"]["to"] for e in page(admin, q="A_1")["entries"]] == ["A_1"]
    assert page(admin, q="%")["entries"] == []
    assert page(admin, q="' OR 1=1 --")["entries"] == []


def test_action_filter_and_the_list_of_actions(app, admin):
    add_entries(app, [("Bob", "user.moved", {"to": "A1"}), ("Bob", "payment.confirmed", {}),
                      ("Bob", "user.moved", {"to": "A2"})])
    data = page(admin, action="user.moved")
    assert [e["details"]["to"] for e in data["entries"]] == ["A2", "A1"]
    assert data["actions"] == sorted(["admin.login", "payment.confirmed", "user.moved"])


def test_security_flag_and_filter(app, admin):
    add_entries(app, [
        ("anonymous", "admin.login_failed", {"name": "Mallory"}),
        ("Bob", "settings.changed", {"paypal_address": ["a@example.com", "evil@example.com"]}),
        ("Bob", "settings.changed", {"event_name": ["Old", "New"]}),
        ("Bob", "config.changed", {"section": "mail"}),
        ("Bob", "config.changed", {"section": "general"}),
        ("Bob", "payment.confirmed", {}),
    ])
    flags = {(e["action"], json.dumps(e["details"])): e["security"] for e in page(admin)["entries"]}
    assert [v for k, v in flags.items() if k[0] != "admin.login"] == [False, False, True, False, True, True]
    only = page(admin, security="1")["entries"]
    assert {e["action"] for e in only} == {"admin.login_failed", "settings.changed", "config.changed"}
    assert all(e["security"] for e in only) and len(only) == 3
    assert len(page(admin, security="yes")["entries"]) == 7       # anything but "1" means off


def test_filters_combine_with_paging(app, admin):
    add_entries(app, [("Bob" if i % 3 else "Carol", "user.moved", {"n": i}) for i in range(30)])
    seen, before = [], None
    while True:
        data = page(admin, q="carol", limit=4, **({"before": before} if before is not None else {}))
        seen += [e["details"]["n"] for e in data["entries"]]
        before = data["next_before"]
        if before is None:
            break
    assert seen == [i for i in reversed(range(30)) if i % 3 == 0]


def test_a_filtered_scan_stops_and_hands_back_a_cursor(app, admin, monkeypatch):
    """A search through a long log reads a bounded number of rows per request; the
    cursor continues where it stopped, so nothing is skipped."""
    monkeypatch.setattr(sec, "AUDIT_SCAN_CHUNK", 5)
    monkeypatch.setattr(sec, "AUDIT_SCAN_MAX", 10)
    add_entries(app, [("Carol", "user.moved", {})] + [("Bob", "payment.confirmed", {}) for _ in range(25)])
    data = page(admin, q="carol")
    assert data["entries"] == [] and data["next_before"] is not None
    requests, found, before = 1, [], data["next_before"]
    while before is not None:
        data = page(admin, q="carol", before=before)
        found += data["entries"]
        before = data["next_before"]
        requests += 1
    assert [e["actor"] for e in found] == ["Carol"] and requests == 3


# --- parameters ---------------------------------------------------------------------

@pytest.mark.parametrize("params", [
    {"before": "abc"}, {"before": "²"}, {"before": "-1"}, {"before": "1" * 19},
    {"limit": "0"}, {"limit": "501"}, {"limit": "²"}, {"limit": "٣"}, {"limit": "x"}, {"limit": ""},
    {"q": "x" * 101}, {"action": "x" * 101},
])
def test_bad_parameters_are_refused(admin, params):
    res = admin.get("/api/admin/audit", query_string=params)
    assert res.status_code == 400 and res.get_json()["error"]


def test_bad_parameter_messages_are_translated(admin):
    res = admin.get("/api/admin/audit?limit=0", headers={"X-Lang": "de-DE"})
    assert res.get_json()["error"] == "'limit' muss eine Zahl von 1 bis 500 sein."


# --- other numbers that looked like digits (they used to end in a 500) ----------------

@pytest.mark.parametrize("raw", ["²", "٣", "1" * 30])
def test_event_ids_must_be_plain_digits(admin, raw):
    assert admin.get("/api/admin/users", query_string={"event": raw}).status_code == 400


@pytest.mark.parametrize("raw", ["²", "9" * 5000])
def test_whole_number_settings_must_be_plain_digits(admin, raw):
    assert admin.put("/api/admin/settings", json={"reservation_hours": raw}).status_code == 400
    assert admin.put("/api/admin/config/general", json={"login_code_hours": raw}).status_code == 400


# --- overview -----------------------------------------------------------------------

def test_the_overview_counts_the_last_day(app, admin):
    add_entries(app, [("anonymous", "admin.login_failed", {}), ("Bob", "payment.confirmed", {})])
    with app.app_context():
        sec.get_db().execute("UPDATE audit_log SET ts = ? WHERE action = 'payment.confirmed'",
                             (sec.utc_now(-25),))
        sec.get_db().commit()
    # the admin login and the failed one count; the payment is older than a day
    assert admin.get("/api/admin/overview").get_json()["audit"] == {"count": 2, "security": 1}
    js = (STATIC / "admin-overview.js").read_text()
    assert re.search(r'\$\("ov-audit"\)\.textContent = t\("admin\.overview\.audit"', js)


# --- review of PR #20 ---------------------------------------------------------------

@pytest.mark.parametrize("params", [{"action": "user.moved\x00"}, {"q": "a\x00b"}])
def test_filters_with_nul_are_refused(admin, params):
    """PostgreSQL refuses NUL in a parameter: a 400, not a database error."""
    res = admin.get("/api/admin/audit", query_string=params)
    assert res.status_code == 400 and "NUL" in res.get_json()["error"]


def test_older_pages_keep_the_filters_of_their_list():
    """A pending reload must not let "Load older entries" mix an old cursor with new filters,
    or append its answer to the new list (checked in a browser too; this pins the parts)."""
    js = (STATIC / "admin-audit.js").read_text()
    older = js[js.index("async function loadOlder"):js.index("function reload")]
    assert "filterParams()" not in older and "const { before, params } = cursor;" in older
    assert older.index("if (mine !== generation) return;") < older.index("cursor = data.next_before")
    load = js[js.index("async function loadAudit"):js.index("async function loadOlder")]
    assert load.index("invalidate();") < load.index("await api(")
    invalidate = js[js.index("function invalidate"):js.index("function filterParams")]
    assert "generation += 1" in invalidate and "cursor = null" in invalidate and '"audit-more").hidden = true' in invalidate
    typing = re.search(r'form\.q\.addEventListener\("input", \(\) => \{ (.*?) \}\);', js).group(1)
    assert typing.startswith("invalidate();")
