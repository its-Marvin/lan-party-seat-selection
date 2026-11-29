"""Seat layout templates: the examples (copied once, then ordinary templates), saving an
event's layout, loading one before registration opens, and broken or hostile files."""

import json
import os
from pathlib import Path

import pytest

from lanparty import create_app
from lanparty import layout as lay
from lanparty import layout_templates as tpl
from lanparty.i18n import LANGUAGES
from tests.helpers import EVENT_CODE, set_event_code

ADMIN_PW = "s3cret"
ROOT = Path(__file__).parent.parent
EXAMPLES = ROOT / "lanparty" / "layout_templates"
EXAMPLE_IDS = {"small-lan", "community-hall", "large-hall"}


@pytest.fixture
def folder(tmp_path):
    return tmp_path / "layout-templates"


@pytest.fixture
def app(tmp_path, folder):
    return set_event_code(create_app({
        "TESTING": True, "DATABASE": str(tmp_path / "test.sqlite3"), "ADMIN_PASSWORD": ADMIN_PW,
        "LAYOUT_TEMPLATES_DIR": str(folder),
    }))


@pytest.fixture
def admin(app):
    c = app.test_client()
    assert c.post("/api/admin/login", json={"name": "Test Admin", "password": ADMIN_PW}).status_code == 200
    return c


def templates(admin, **headers):
    return {t["id"]: t for t in admin.get("/api/admin/layout-templates", headers=headers).get_json()["templates"]}


def first_event(admin):
    return admin.get("/api/admin/events").get_json()["events"][0]["id"]


def make_upcoming(admin, event_id):
    res = admin.put(f"/api/admin/settings?event={event_id}", json={"registration_opens": "2026-07-01T00:00"})
    assert res.status_code == 200, res.get_json()


def new_draft(admin):
    res = admin.post("/api/admin/events", json={"copy_from": None})
    assert res.status_code == 201, res.get_json()
    return res.get_json()["event"]["id"]


def load_template(admin, event_id, template_id):
    return admin.post(f"/api/admin/layout/template?event={event_id}", json={"template": template_id})


def audit_actions(admin):
    return [e["action"] for e in admin.get("/api/admin/audit").get_json()["entries"]]


# --- examples ----------------------------------------------------------------------

def test_three_examples_are_valid_and_translated(app):
    files = sorted(EXAMPLES.glob("*.json"))
    assert [f.stem for f in files] == ["community-hall", "large-hall", "small-lan"]
    for path in files:
        data = json.loads(path.read_text(encoding="utf-8"))
        assert lay.validate(data["layout"]) == data["layout"]
        for field in ("name", "description"):
            assert set(data[field]) == set(LANGUAGES), (path.name, field)
            assert all(text.strip() for text in data[field].values())


def test_admins_see_the_examples_in_their_language(admin):
    found = templates(admin)
    assert {k: (v["seats"], v["problem"]) for k, v in found.items()} == {
        "small-lan": (16, None), "community-hall": (48, None), "large-hall": (120, None)}
    assert found["small-lan"]["name"] == "Small LAN (16 seats)"
    assert found["small-lan"]["layout"]["area"] == {"width": 14, "height": 8}
    assert templates(admin, **{"X-Lang": "de-DE"})["small-lan"]["name"] == "Kleine LAN (16 Plätze)"


def test_template_endpoints_need_an_admin(app):
    client = app.test_client()
    assert client.get("/api/admin/layout-templates").status_code == 401
    assert client.post("/api/admin/layout-templates", json={"name": "x"}).status_code == 401
    assert client.delete("/api/admin/layout-templates/small-lan").status_code == 401
    assert client.post("/api/admin/layout/template", json={"template": "small-lan"}).status_code == 401


# --- loading ---------------------------------------------------------------------

def test_a_template_loads_into_a_draft_event(admin):
    draft = new_draft(admin)
    res = load_template(admin, draft, "large-hall")
    assert res.status_code == 200, res.get_json()
    stored = admin.get(f"/api/admin/layout?event={draft}").get_json()
    assert stored == templates(admin)["large-hall"]["layout"]
    assert res.get_json()["layout"] == stored
    assert "layout.template_loaded" in audit_actions(admin)


def test_a_template_loads_into_an_upcoming_event(admin):
    event = first_event(admin)
    make_upcoming(admin, event)
    assert load_template(admin, event, "small-lan").status_code == 200
    assert len(lay.seat_ids(admin.get(f"/api/admin/layout?event={event}").get_json())) == 16


def test_no_template_once_registration_has_opened(admin):
    event = first_event(admin)          # the fresh database's event is open for registration
    before = admin.get(f"/api/admin/layout?event={event}").get_json()
    res = load_template(admin, event, "small-lan")
    assert res.status_code == 409
    assert "before registration opens" in res.get_json()["error"]
    assert admin.get(f"/api/admin/layout?event={event}").get_json() == before


def test_no_template_for_an_archived_event(admin, frozen_event_clock):
    from datetime import datetime
    event = first_event(admin)
    assert admin.put(f"/api/admin/settings?event={event}", json={
        "event_start": "2026-06-10T14:00", "event_end": "2026-06-12T12:00"}).status_code == 200
    frozen_event_clock["now"] = datetime(2026, 6, 20, 12, 0)
    assert load_template(admin, event, "small-lan").status_code == 409


def test_the_status_is_checked_when_the_template_is_applied(app, admin, monkeypatch):
    """Registration opening between the request's start and the write must still refuse."""
    from lanparty import api
    event = first_event(admin)
    make_upcoming(admin, event)
    real_get = tpl.get

    def get_and_open_registration(template_id):
        found = real_get(template_id)
        with app.app_context():
            # as another worker: the admin opens registration right now
            from lanparty.db import get_db
            db = get_db()
            db.execute("UPDATE event_settings SET value = ? WHERE event_id = ? AND key = 'registration_opens'",
                       ("2026-05-01T00:00", event))
            db.commit()
        return found

    monkeypatch.setattr(api.tpl, "get", get_and_open_registration)
    assert load_template(admin, event, "small-lan").status_code == 409


def test_a_template_never_drops_occupied_seats(app, admin):
    client = app.test_client()
    res = client.post("/api/register", json={"name": "Bob", "email": "bob@example.com", "event_code": EVENT_CODE})
    headers = {"X-User-Token": res.get_json()["token"]}
    assert client.post("/api/me/seat", json={"seat": "B1"}, headers=headers).status_code == 200
    event = first_event(admin)
    make_upcoming(admin, event)
    # small-lan has no group "g-b": Bob's seat would disappear
    res = load_template(admin, event, "small-lan")
    assert res.status_code == 409 and "B1 (Bob)" in res.get_json()["error"]
    # community-hall keeps groups g-a and g-b with eight tables each: Bob stays on B1
    assert load_template(admin, event, "community-hall").status_code == 200
    seats = admin.get(f"/api/admin/seats?event={event}").get_json()["seats"]
    assert next(s for s in seats if s["id"] == "B1")["status"] != "free"


@pytest.mark.parametrize("body", [{"template": "nope"}, {"template": "../small-lan"}, {"template": 3}, {}])
def test_unknown_templates_are_not_found(admin, body):
    assert admin.post(f"/api/admin/layout/template?event={new_draft(admin)}", json=body).status_code == 404


# --- saving ----------------------------------------------------------------------

def test_saving_writes_the_stored_layout_as_a_custom_template(admin, folder):
    event = first_event(admin)
    stored = admin.get(f"/api/admin/layout?event={event}").get_json()
    res = admin.post(f"/api/admin/layout-templates?event={event}", json={
        "name": "Halle 2 (Süd)", "description": "Unsere Halle",
        # a layout in the body is ignored: templates come from the saved layout only
        "layout": {"area": {"width": 4, "height": 4}, "groups": [], "items": []}})
    assert res.status_code == 200, res.get_json()
    assert res.get_json() == {"id": "halle-2-sud", "replaced": False}
    data = json.loads((folder / "halle-2-sud.json").read_text(encoding="utf-8"))
    assert data == {"name": "Halle 2 (Süd)", "description": "Unsere Halle", "layout": stored}
    files = {p.name for p in folder.iterdir()}
    assert files == {"halle-2-sud.json", tpl.EXAMPLES_MARKER} | {f"{i}.json" for i in EXAMPLE_IDS}  # no temp files
    assert templates(admin)["halle-2-sud"]["seats"] == 32
    assert "layout.template_saved" in audit_actions(admin)
    # and it loads into another event
    draft = new_draft(admin)
    assert load_template(admin, draft, "halle-2-sud").status_code == 200
    assert admin.get(f"/api/admin/layout?event={draft}").get_json() == stored


def test_saving_an_existing_name_asks_before_replacing(admin, folder):
    event = first_event(admin)
    path = f"/api/admin/layout-templates?event={event}"
    assert admin.post(path, json={"name": "Hall"}).status_code == 200
    layout = admin.get(f"/api/admin/layout?event={event}").get_json()
    layout["groups"] = layout["groups"][:1]
    assert admin.put(f"/api/admin/layout?event={event}", json=layout).status_code == 200
    res = admin.post(path, json={"name": "hall"})          # same file name
    assert res.status_code == 409
    assert len(json.loads((folder / "hall.json").read_text())["layout"]["groups"]) == 2
    res = admin.post(path, json={"name": "hall", "overwrite": True})
    assert res.get_json() == {"id": "hall", "replaced": True}
    assert len(json.loads((folder / "hall.json").read_text())["layout"]["groups"]) == 1


def test_the_examples_are_copied_into_the_folder_once(admin, folder):
    assert not folder.exists()
    assert set(templates(admin)) == EXAMPLE_IDS
    for source in EXAMPLES.glob("*.json"):
        assert (folder / source.name).read_text(encoding="utf-8") == source.read_text(encoding="utf-8")
    assert (folder / tpl.EXAMPLES_MARKER).is_file()


def test_examples_can_be_deleted_and_stay_deleted(app, admin, folder):
    templates(admin)
    assert admin.delete("/api/admin/layout-templates/small-lan").status_code == 200
    assert not (folder / "small-lan.json").exists()
    assert "small-lan" not in templates(admin)
    # also for a freshly started app on the same folder
    again = create_app({**app.config, "TESTING": True})
    client = again.test_client()
    client.post("/api/admin/login", json={"name": "Test Admin", "password": ADMIN_PW})
    assert "small-lan" not in templates(client)
    # deleting the marker brings missing examples back, without touching the others
    (folder / "large-hall.json").write_text(json.dumps({"name": "Mine", "layout": lay.DEFAULT_LAYOUT}))
    (folder / tpl.EXAMPLES_MARKER).unlink()
    found = templates(admin)
    assert "small-lan" in found and found["large-hall"]["name"] == "Mine"


def test_examples_can_be_replaced(admin, folder):
    templates(admin)
    event = first_event(admin)
    path = f"/api/admin/layout-templates?event={event}"
    res = admin.post(path, json={"name": "Our small LAN", "description": "", "replace": "small-lan"})
    assert res.status_code == 200, res.get_json()
    assert res.get_json() == {"id": "small-lan", "replaced": True}
    data = json.loads((folder / "small-lan.json").read_text(encoding="utf-8"))
    assert data["name"] == "Our small LAN"
    assert data["layout"] == admin.get(f"/api/admin/layout?event={event}").get_json()
    assert "our-small-lan.json" not in {p.name for p in folder.iterdir()}
    # saving under the example's file name asks first, like any other template
    assert admin.post(path, json={"name": "Small LAN"}).status_code == 409
    assert admin.post(path, json={"name": "x", "replace": "no-such-template"}).status_code == 404


@pytest.mark.parametrize("body", [
    {}, {"name": ""}, {"name": "   "}, {"name": "x" * 61}, {"name": 5}, {"name": "ok", "description": "x" * 301},
    {"name": "ok", "description": 1}, {"name": "ok", "overwrite": "yes"}, {"name": "a\x1bb"},
    {"name": "ok", "description": "tab\there"}, {"name": "ok", "replace": "../small-lan"}, {"name": "ok", "replace": 5},
])
def test_invalid_save_requests(admin, folder, body):
    assert admin.post(f"/api/admin/layout-templates?event={first_event(admin)}", json=body).status_code == 400
    assert not folder.exists() or not any(folder.iterdir())


def test_descriptions_may_have_line_breaks(admin):
    res = admin.post(f"/api/admin/layout-templates?event={first_event(admin)}",
                     json={"name": "Two lines", "description": "first\nsecond"})
    assert res.status_code == 200


def test_the_number_of_saved_templates_is_capped(admin, folder, monkeypatch):
    monkeypatch.setattr(tpl, "MAX_TEMPLATES", 5)      # three examples + two
    path = f"/api/admin/layout-templates?event={first_event(admin)}"
    assert admin.post(path, json={"name": "one"}).status_code == 200
    assert admin.post(path, json={"name": "two"}).status_code == 200
    assert admin.post(path, json={"name": "three"}).status_code == 400
    assert admin.post(path, json={"name": "two", "overwrite": True}).status_code == 200   # replacing is fine


@pytest.mark.skipif(hasattr(os, "geteuid") and os.geteuid() == 0, reason="root ignores file permissions")
def test_without_a_writable_folder_there_are_just_no_examples(admin, folder):
    folder.mkdir()
    folder.chmod(0o500)
    try:
        res = admin.get("/api/admin/layout-templates")
        assert res.status_code == 200 and res.get_json()["templates"] == []
    finally:
        folder.chmod(0o700)


@pytest.mark.skipif(hasattr(os, "geteuid") and os.geteuid() == 0, reason="root ignores file permissions")
def test_an_unwritable_folder_is_reported(admin, folder):
    folder.mkdir()
    folder.chmod(0o500)
    try:
        res = admin.post(f"/api/admin/layout-templates?event={first_event(admin)}", json={"name": "x"})
        assert res.status_code == 503 and "can't be written" in res.get_json()["error"]
    finally:
        folder.chmod(0o700)


@pytest.mark.parametrize("name, expected", [
    ("Halle 2 (Süd)", "halle-2-sud"), ("  LAN!!  ", "lan"), ("Łódź", "odz"), ("日本", "template"),
    ("../../etc/passwd", "etc-passwd"), ("x" * 50, "x" * 40), ("a" * 39 + " b", "a" * 39),
])
def test_template_file_names(name, expected):
    assert tpl.slug(name) == expected
    assert tpl.TEMPLATE_ID_RE.fullmatch(tpl.slug(name))


# --- deleting --------------------------------------------------------------------

def test_saved_templates_can_be_deleted(admin, folder):
    admin.post(f"/api/admin/layout-templates?event={first_event(admin)}", json={"name": "Gone soon"})
    assert admin.delete("/api/admin/layout-templates/gone-soon").status_code == 200
    assert not (folder / "gone-soon.json").exists()
    assert "gone-soon" not in templates(admin)
    assert admin.delete("/api/admin/layout-templates/gone-soon").status_code == 404
    assert "layout.template_deleted" in audit_actions(admin)


@pytest.mark.parametrize("template_id", ["..", ".hidden", "UPPER", "a" * 41])
def test_deleting_odd_ids_touches_nothing(admin, folder, template_id):
    folder.mkdir()
    (folder / "keep.json").write_text("{}")
    assert admin.delete(f"/api/admin/layout-templates/{template_id}").status_code == 404
    assert (folder / "keep.json").exists()


# --- broken files ------------------------------------------------------------------

def test_broken_files_are_listed_with_their_problem_and_cant_be_loaded(admin, folder):
    folder.mkdir()
    good = {"name": "Fine", "layout": lay.DEFAULT_LAYOUT}
    (folder / "fine.json").write_text(json.dumps(good))
    (folder / "not-json.json").write_text("{nope")
    (folder / "not-an-object.json").write_text("[]")
    (folder / "bad-layout.json").write_text(json.dumps({"name": "Bad", "layout": {"area": {"width": 1, "height": 1}}}))
    (folder / "Bad Name.json").write_text(json.dumps(good))
    (folder / "small-lan.json").write_text(json.dumps(good))               # an example's name: kept as it is
    (folder / "huge.json").write_text(" " * (tpl.MAX_FILE_BYTES + 1))
    (folder / "binary.json").write_bytes(b"\xff\xfe\x00")
    (folder / ".tmp-x.json").write_text("{")                              # a temp file: ignored
    (folder / "readme.txt").write_text("not a template")                 # ignored
    listed = admin.get("/api/admin/layout-templates").get_json()["templates"]
    problems = {t["id"]: t["problem"] for t in listed if t["problem"]}
    assert set(problems) == {"not-json", "not-an-object", "bad-layout", "invalid:Bad Name.json", "huge", "binary"}
    assert len(listed) == len({t["id"] for t in listed})               # ids stay unique (select values)
    assert all(problems.values())
    assert templates(admin)["small-lan"]["name"] == "Fine"            # not overwritten by the example
    draft = new_draft(admin)
    for template_id in ("not-json", "bad-layout", "huge", "binary", "invalid:Bad Name.json"):
        assert load_template(admin, draft, template_id).status_code == 404
    assert load_template(admin, draft, "fine").status_code == 200


def test_template_texts_are_cut_to_length(admin, folder):
    folder.mkdir()
    (folder / "long.json").write_text(json.dumps(
        {"name": "n" * 500, "description": {"en-US": "d" * 900}, "layout": lay.DEFAULT_LAYOUT}))
    found = templates(admin)["long"]
    assert len(found["name"]) == tpl.MAX_NAME and len(found["description"]) == tpl.MAX_DESCRIPTION


# --- deployment ------------------------------------------------------------------

def test_docker_keeps_saved_templates_in_a_volume():
    dockerfile = (ROOT / "docker/Dockerfile").read_text()
    assert "LAYOUT_TEMPLATES_DIR=/data/layout-templates" in dockerfile
    assert "/data/layout-templates" in dockerfile.split("mkdir -p", 1)[1].split("\n", 1)[0]
    compose = (ROOT / "docker/docker-compose.yml").read_text()
    app_service = compose.split("\n  app:\n", 1)[1].split("\n  scheduler:\n", 1)[0]
    assert "- layout-templates:/data/layout-templates\n" in app_service
    assert "read_only: true" in app_service
    assert compose.rstrip().endswith("layout-templates:")    # declared as a named volume


def test_the_default_folder_is_in_instance(tmp_path, monkeypatch):
    monkeypatch.delenv("LAYOUT_TEMPLATES_DIR", raising=False)
    app = create_app({"TESTING": True, "DATABASE": str(tmp_path / "x.sqlite3"), "ADMIN_PASSWORD": ADMIN_PW})
    assert Path(app.config["LAYOUT_TEMPLATES_DIR"]) == Path(app.instance_path).resolve() / "layout-templates"


@pytest.mark.parametrize("text", [
    '{"name": "x", "layout": {"area": {"width": 24, "height": 12}, "groups": [{"id": "g", "label": "A", '
    '"name": "\\ud800", "x": 0, "y": 0, "tables": 1, "per_row": 1}], "items": []}}',   # lone surrogate
    '{"name": "a\\u0000b", "layout": %s}' % json.dumps(lay.DEFAULT_LAYOUT),          # NUL in the name
    '{"name": "x", "extra": {"\\udfff": 1}, "layout": %s}' % json.dumps(lay.DEFAULT_LAYOUT),  # in a key
])
def test_files_with_text_the_databases_cant_store_are_refused(admin, folder, text):
    """Review PR #16: json_body() refuses NUL and lone surrogates in requests, so a file
    must not bring them in (the layout couldn't be saved or written as UTF-8 again)."""
    folder.mkdir()
    (folder / "odd.json").write_text(text, encoding="utf-8")
    assert "invalid Unicode" in templates(admin)["odd"]["problem"]
    assert load_template(admin, new_draft(admin), "odd").status_code == 404


def test_a_deeply_nested_file_is_a_problem_not_a_crash(admin, folder):
    folder.mkdir()
    (folder / "deep.json").write_text("[" * 100_000 + "]" * 100_000)
    res = admin.get("/api/admin/layout-templates")
    assert res.status_code == 200
    assert "not valid JSON" in templates(admin)["deep"]["problem"]


# --- review PR #16, round 2 ----------------------------------------------------------

def deleting_the_event_after_the_check(monkeypatch):
    """admin_event_id() finds the event; another admin deletes it right after."""
    from lanparty import api, events as ev
    from lanparty.db import get_db
    real = api.admin_event_id

    def check_then_delete():
        event_id = real()
        ev.delete(event_id)
        get_db().commit()
        return event_id

    monkeypatch.setattr(api, "admin_event_id", check_then_delete)


def test_saving_a_template_from_a_deleted_event_writes_nothing(admin, folder, monkeypatch):
    draft = new_draft(admin)
    templates(admin)                                   # the examples are in place
    before = (folder / "small-lan.json").read_text(encoding="utf-8")
    deleting_the_event_after_the_check(monkeypatch)
    res = admin.post(f"/api/admin/layout-templates?event={draft}",
                     json={"name": "x", "replace": "small-lan"})
    assert res.status_code == 404
    # not overwritten with the default layout lay.load() falls back to
    assert (folder / "small-lan.json").read_text(encoding="utf-8") == before


def test_loading_a_template_into_a_deleted_event_is_not_found(admin, monkeypatch):
    draft = new_draft(admin)
    deleting_the_event_after_the_check(monkeypatch)
    assert load_template(admin, draft, "small-lan").status_code == 404


def test_saving_a_layout_for_a_deleted_event_is_not_found(admin, monkeypatch):
    draft = new_draft(admin)
    layout = admin.get(f"/api/admin/layout?event={draft}").get_json()
    deleting_the_event_after_the_check(monkeypatch)
    assert admin.put(f"/api/admin/layout?event={draft}", json=layout).status_code == 404


def test_examples_are_copied_under_the_write_lock_and_rechecked(admin, folder, monkeypatch):
    """A worker that saw no marker must not, after waiting, restore an example that
    another worker copied and an admin deleted meanwhile."""
    from contextlib import contextmanager
    real = tpl.write_transaction
    entered = []

    @contextmanager
    def others_finish_first():
        # while this worker waits for the lock: another one copies the examples,
        # then an admin deletes one
        folder.mkdir(exist_ok=True)
        for source in EXAMPLES.glob("*.json"):
            (folder / source.name).write_text(source.read_text(encoding="utf-8"), encoding="utf-8")
        (folder / tpl.EXAMPLES_MARKER).write_text("done")
        (folder / "small-lan.json").unlink()
        with real() as db:
            entered.append(True)
            yield db

    monkeypatch.setattr(tpl, "write_transaction", others_finish_first)
    assert set(templates(admin)) == {"community-hall", "large-hall"}
    assert entered and not (folder / "small-lan.json").exists()
