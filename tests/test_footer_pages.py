"""The public footer: repository link, the open-source page and the optional imprint."""

from importlib import metadata
from pathlib import Path
import re

from packaging.requirements import Requirement
import pytest

from lanparty import create_app, opensource

ROOT = Path(__file__).parent.parent
STATIC = ROOT / "lanparty" / "static"
PUBLIC_PAGES = ("index.html", "open-source.html", "imprint.html")
ADMIN_PW = "s3cret"


@pytest.fixture
def app(tmp_path):
    return create_app({"TESTING": True, "DATABASE": str(tmp_path / "test.sqlite3"), "ADMIN_PASSWORD": ADMIN_PW})


@pytest.fixture
def client(app):
    return app.test_client()


@pytest.fixture
def admin(app):
    c = app.test_client()
    assert c.post("/api/admin/login", json={"name": "Alice", "password": ADMIN_PW}).status_code == 200
    return c


# --- footer and pages ------------------------------------------------------------------

@pytest.mark.parametrize("page", PUBLIC_PAGES)
def test_public_pages_have_the_footer(page):
    footer = (STATIC / page).read_text().split("<footer", 1)[1].split("</footer>", 1)[0]
    links = re.findall(r'<a href="([^"]+)"', footer)
    assert links == ["/admin", "/open-source", "/imprint", opensource.REPOSITORY]
    # the imprint link appears only when the imprint is switched on
    assert re.search(r'<a href="/imprint" id="imprint-link" hidden', footer)
    assert 'aria-label="Source code on GitHub"' in footer and 'fill="currentColor"' in footer


@pytest.mark.parametrize(("path", "script"), [("/open-source", "pages.js"), ("/imprint", "pages.js")])
def test_footer_pages_are_served(client, path, script):
    res = client.get(path)
    assert res.status_code == 200 and res.mimetype == "text/html"
    assert f"/static/{script}" in res.get_data(as_text=True)
    assert "Content-Security-Policy" in res.headers


def test_open_source_list_is_public_and_has_no_versions(client):
    data = client.get("/api/open-source").get_json()
    assert data["repository"] == opensource.REPOSITORY and data["license"] == "MIT"
    assert {c["name"] for c in data["components"]} >= {"Python", "Flask", "Psycopg", "Gunicorn", "PostgreSQL"}
    for component in data["components"]:
        # exact versions would only help someone looking for a vulnerable one
        assert set(component) == {"name", "package", "license", "use", "url"}
        assert component["use"] in opensource.USES
        assert component["url"].startswith("https://")


def test_app_license_matches_the_license_file():
    assert (ROOT / "LICENSE").read_text().startswith(f"{opensource.APP_LICENSE} License")


def _installed_requirements(lines, extras=()) -> set[str]:
    """Names of the installed packages these requirement lines pull in, recursively."""
    found, todo = set(), [(Requirement(line), extras) for line in lines]
    while todo:
        req, parent_extras = todo.pop()
        if req.marker and not any(req.marker.evaluate({"extra": e}) for e in (*parent_extras, "")):
            continue
        try:
            dist = metadata.distribution(req.name)
        except metadata.PackageNotFoundError:
            continue                    # e.g. gunicorn outside Docker
        name = dist.metadata["Name"].lower().replace("_", "-")
        if name in found:
            continue
        found.add(name)
        todo += [(Requirement(r), tuple(req.extras)) for r in dist.requires or []]
    return found


def _requirement_lines(path: Path) -> list[str]:
    return [line.split("#")[0].strip() for line in path.read_text().splitlines()
            if line.split("#")[0].strip() and not line.startswith("-r")]


def test_every_installed_dependency_is_listed():
    lines = _requirement_lines(ROOT / "requirements.txt") + _requirement_lines(ROOT / "docker" / "requirements-docker.txt")
    installed = _installed_requirements(lines)
    assert {"flask", "werkzeug", "psycopg"} <= installed
    listed = {c["package"] for c in opensource.COMPONENTS if c["package"]}
    assert sorted(installed - listed) == [], "add these to lanparty/opensource.py"


# --- imprint ---------------------------------------------------------------------------

def test_imprint_is_off_by_default(client):
    assert client.get("/api/info").get_json()["imprint"] is False
    assert client.get("/api/imprint").status_code == 404


def test_admin_switches_the_imprint_on_and_off(client, admin):
    text = "LAN Club e.V.\r\nMusterstraße 1\n12345 Musterstadt\n\n\tmail: lan@example.com"
    res = admin.put("/api/admin/config/imprint", json={"imprint_enabled": True, "imprint_text": text})
    assert res.status_code == 200, res.get_json()
    assert client.get("/api/info").get_json()["imprint"] is True
    shown = client.get("/api/imprint").get_json()["text"]
    assert shown == "LAN Club e.V.\nMusterstraße 1\n12345 Musterstadt\n\n\tmail: lan@example.com"
    audit = [e for e in admin.get("/api/admin/audit").get_json()["entries"] if e["action"] == "config.changed"]
    assert audit and audit[0]["details"]["section"] == "imprint"

    # switched off, the text is kept for later but no longer public
    assert admin.put("/api/admin/config/imprint", json={"imprint_enabled": False}).status_code == 200
    assert client.get("/api/info").get_json()["imprint"] is False
    assert client.get("/api/imprint").status_code == 404
    fields = {f["key"]: f for f in admin.get("/api/admin/config/imprint").get_json()["fields"]}
    assert fields["imprint_text"]["value"].startswith("LAN Club") and fields["imprint_text"]["type"] == "longtext"


def test_imprint_needs_text_to_be_switched_on(admin):
    res = admin.put("/api/admin/config/imprint", json={"imprint_enabled": True, "imprint_text": "   "})
    assert res.status_code == 400 and "imprint" in res.get_json()["error"]
    assert admin.put("/api/admin/config/imprint", json={"imprint_text": "Someone"}).status_code == 200
    assert admin.put("/api/admin/config/imprint", json={"imprint_enabled": True}).status_code == 200
    # emptying the text of a shown imprint is refused too
    assert admin.put("/api/admin/config/imprint", json={"imprint_text": ""}).status_code == 400


@pytest.mark.parametrize("text", ["bell\x07", "escape \x1b[31m", "x" * 5001, 42, ["list"]])
def test_bad_imprint_texts_are_refused(admin, client, text):
    res = admin.put("/api/admin/config/imprint", json={"imprint_enabled": True, "imprint_text": text})
    assert res.status_code == 400
    assert client.get("/api/imprint").status_code == 404


def test_one_line_settings_refuse_control_characters(admin):
    res = admin.put("/api/admin/config/mail", json={"smtp_username": "user\nBcc: x@example.com"})
    assert res.status_code == 400


def test_only_admins_change_the_imprint(client):
    assert client.put("/api/admin/config/imprint", json={"imprint_enabled": False}).status_code == 401
    assert client.get("/api/admin/config/imprint").status_code == 401


def test_imprint_fields_stay_in_their_section(admin):
    res = admin.put("/api/admin/config/general", json={"imprint_text": "sneaky"})
    assert res.status_code == 400


def test_imprint_text_is_inserted_as_text_only():
    script = (STATIC / "pages.js").read_text()
    assert '$("imprint-text").textContent' in script and "innerHTML" not in script


def test_long_imprint_words_wrap():
    """A long email address or URL must not widen the page on a phone (PR #18 review)."""
    assert '<div id="imprint-text" class="prewrap">' in (STATIC / "imprint.html").read_text()
    rule = re.search(r"\.prewrap \{([^}]*)\}", (STATIC / "style.css").read_text()).group(1)
    assert "white-space: pre-wrap" in rule and "overflow-wrap: anywhere" in rule
