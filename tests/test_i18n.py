"""Translations: server messages (tr) and browser catalogs (static/locales)."""

import ast
import json
from pathlib import Path
import re

import pytest

from lanparty import create_app
from lanparty.i18n import LANGUAGES, catalog, placeholders
from tests.helpers import EVENT_CODE, set_event_code

ROOT = Path(__file__).parent.parent / "lanparty"
STATIC = ROOT / "static"
ADMIN_PW = "s3cret"


@pytest.fixture
def app(tmp_path):
    return set_event_code(create_app({
        "TESTING": True, "DATABASE": str(tmp_path / "test.sqlite3"), "ADMIN_PASSWORD": ADMIN_PW,
    }))


# --- server side -------------------------------------------------------------------

def server_templates() -> set[str]:
    found = set()
    for path in ROOT.glob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)):
                continue
            # tr("…") and N_("…"); tr_in(lang, "…") for emails in a participant's language
            position = {"tr": 0, "N_": 0, "tr_in": 1}.get(node.func.id)
            if (position is not None and len(node.args) > position
                    and isinstance(node.args[position], ast.Constant) and isinstance(node.args[position].value, str)):
                found.add(node.args[position].value)
    return found


def test_server_templates_are_found():
    templates = server_templates()
    assert "Seat {seat} is already taken." in templates and len(templates) > 80


@pytest.mark.parametrize("lang", [lang for lang in LANGUAGES if lang != "en-US"])
def test_every_server_message_is_translated(lang):
    templates = server_templates()
    messages = catalog(lang)
    assert sorted(templates - set(messages)) == [], "missing translations"
    assert sorted(set(messages) - templates) == [], "translations nobody uses"
    wrong = [t for t in templates if placeholders(t) != placeholders(messages[t])]
    assert wrong == [], "placeholders differ"


def test_api_errors_follow_the_requested_language(app):
    client = app.test_client()
    body = {"name": "X", "email": "x@example.com", "event_code": EVENT_CODE}
    assert client.post("/api/register", json=body).get_json()["error"] == \
        "Name must be between 2 and 60 characters."
    assert client.post("/api/register", json=body, headers={"X-Lang": "de-DE"}).get_json()["error"] == \
        "Der Name muss 2 bis 60 Zeichen lang sein."
    assert client.post("/api/register", json=body, headers={"Accept-Language": "de-AT,de;q=0.9"}).get_json()["error"] == \
        "Der Name muss 2 bis 60 Zeichen lang sein."
    # an unknown X-Lang falls back to Accept-Language, then English
    assert client.post("/api/register", json=body, headers={"X-Lang": "xx", "Accept-Language": "ja"}).get_json()["error"] == \
        "Name must be between 2 and 60 characters."


@pytest.mark.parametrize("accept, lang", [
    ("fr-CA,fr;q=0.9", "fr-FR"), ("es-MX", "es-ES"), ("pt-BR,pt;q=0.8", "pt-PT"), ("sv", "sv-SE"),
    ("da-DK", "da-DK"), ("it-CH", "it-IT"), ("pl", "pl-PL"), ("de-AT", "de-DE"), ("ja,fr;q=0.5", "fr-FR"),
    ("ja", "en-US"), ("en-GB", "en-US"),
    # a regional preference keeps its rank against a lower-ranked exact match
    ("fr-CA,en-US;q=0.8", "fr-FR"), ("pt-BR,de-DE;q=0.9,en;q=0.5", "pt-PT"), ("en-US,fr-CA;q=0.8", "en-US"),
    ("de-AT;q=0.5,es-MX;q=0.9", "es-ES"), ("fr;q=0,en-GB", "en-US"), ("*", "en-US"), ("*,de;q=0.5", "de-DE"),
])
def test_accept_language_picks_the_language_with_that_base(app, accept, lang):
    from lanparty.i18n import request_language
    with app.test_request_context(headers={"Accept-Language": accept}):
        assert request_language() == lang


def test_every_language_has_its_own_mail_date_and_money_format():
    from datetime import datetime
    from lanparty import mail, notify
    moment = datetime(2026, 12, 12, 14, 5)          # a Saturday
    expected = {
        "en-US": ("Sat, Dec 12, 2026, 2:05 PM", "€1,234.50"),
        "de-DE": ("Sa., 12.12.2026, 14:05 Uhr", "1.234,50\u00a0€"),
        "es-ES": ("sáb., 12/12/2026, 14:05", "1.234,50\u00a0€"),
        "fr-FR": ("sam. 12/12/2026 à 14:05", "1\u202f234,50\u00a0€"),
        "da-DK": ("lør. 12.12.2026 kl. 14.05", "1.234,50\u00a0€"),
        "sv-SE": ("lör 2026-12-12 kl. 14:05", "1\u00a0234,50\u00a0€"),
        "it-IT": ("sab 12/12/2026, 14:05", "1.234,50\u00a0€"),
        "pt-PT": ("sáb., 12/12/2026, 14:05", "1\u00a0234,50\u00a0€"),
        "pl-PL": ("sob., 12.12.2026, 14:05", "1\u00a0234,50\u00a0€"),
    }
    assert set(expected) == set(LANGUAGES)
    for lang, (date, money) in expected.items():
        assert mail.format_local(moment, lang) == date
        assert notify._money(123450, lang) == money


@pytest.mark.parametrize("lang", [lang for lang in LANGUAGES if lang != "en-US"])
def test_mail_greetings_end_with_a_comma(lang):
    # the next sentence starts in lower case in every language (see AGENTS.md)
    assert catalog(lang)["Hi {name},"].endswith(",")


def test_formatted_messages_are_translated(app):
    admin = app.test_client()
    admin.post("/api/admin/login", json={"name": "Test Admin", "password": ADMIN_PW})
    layout = admin.get("/api/admin/layout").get_json()
    layout["groups"][1]["y"] = layout["groups"][0]["y"]
    res = admin.put("/api/admin/layout", json=layout, headers={"X-Lang": "de-DE"})
    assert res.get_json()["error"] == "Die Gruppen A und B überlappen sich."
    res = admin.put("/api/admin/settings", json={"event_name": "x" * 200}, headers={"X-Lang": "de-DE"})
    assert res.get_json()["error"] == "Eventname darf höchstens 120 Zeichen lang sein."
    res = admin.put("/api/admin/layout", json={"area": {"width": 2, "height": 10}, "groups": []},
                    headers={"X-Lang": "de-DE"})
    assert res.get_json()["error"] == "Flächenbreite muss zwischen 4 und 200 liegen."


def test_payment_reference_uses_the_language(app):
    client = app.test_client()
    res = client.post("/api/register", json={"name": "Alice", "email": "a@example.com", "event_code": EVENT_CODE})
    headers = {"X-User-Token": res.get_json()["token"], "X-Lang": "de-DE"}
    data = client.post("/api/me/seat", json={"seat": "A1"}, headers=headers).get_json()
    assert data["payment"]["reference"] == "LAN Party - Platz A1 - Alice"


# --- browser catalogs ---------------------------------------------------------------

def js_catalog(lang: str) -> dict[str, str]:
    text = (STATIC / "locales" / f"{lang}.js").read_text(encoding="utf-8")
    match = re.search(r'I18N\.add\("' + re.escape(lang) + r'", (\{.*\})\);\s*$', text, re.S)
    assert match, f"{lang}.js must call I18N.add with a JSON object"
    return json.loads(match.group(1))


def js_placeholders(text: str) -> set[str]:
    return set(re.findall(r"\{(\w+)\}", text))


KEY_RE = re.compile(r"^(common|pub|admin|editor|item|itemOption)\.[A-Za-z0-9.]+$")
# keys built at runtime: t(`admin.status.${status}`), describeUnsaved(), ITEM_TYPES[...].key
DYNAMIC_FAMILIES = ("admin.status.", "admin.unsaved.", "item.", "admin.notify.kind.", "admin.notify.kindHelp.",
                    "admin.notify.channel.")


def used_keys() -> set[str]:
    keys = set()
    for path in STATIC.glob("*.js"):
        for literal in re.findall(r'"([^"\\]*)"', path.read_text(encoding="utf-8")):
            if KEY_RE.match(literal):
                keys.add(literal)
    for path in STATIC.glob("*.html"):
        html = path.read_text(encoding="utf-8")
        keys.update(re.findall(r'data-i18n(?:-html)?="([^"]+)"', html))
        for attr in re.findall(r'data-i18n-attr="([^"]+)"', html):
            keys.update(pair.split(":")[1].strip() for pair in attr.split(";"))
    return keys


# CLDR plural categories a language uses beyond "one" and "other" (Intl.PluralRules picks
# them; a missing form falls back to "other", which would read wrong)
EXTRA_PLURAL_FORMS = {"pl-PL": ("few", "many")}


@pytest.mark.parametrize("lang", [lang for lang in LANGUAGES if lang != "en-US"])
def test_browser_catalogs_have_the_same_keys_and_placeholders(lang):
    english, other = js_catalog("en-US"), js_catalog(lang)
    plural_bases = {k[:-4] for k in english if k.endswith(".one")}
    assert all(f"{base}.other" in english for base in plural_bases)
    expected = set(english) | {f"{b}.{f}" for b in plural_bases for f in EXTRA_PLURAL_FORMS.get(lang, ())}
    assert sorted(set(other) ^ expected) == []
    reference = {k: english.get(k) or english[k.rsplit(".", 1)[0] + ".other"] for k in other}
    wrong = [k for k in other if js_placeholders(reference[k]) != js_placeholders(other[k])]
    assert wrong == []


def test_the_browser_and_the_server_offer_the_same_languages():
    script = (STATIC / "i18n.js").read_text()
    listed = json.loads(re.search(r"const LANGUAGES = (\[[^\]]*\]);", script).group(1))
    assert listed == list(LANGUAGES)
    for lang in LANGUAGES:
        assert (STATIC / "locales" / f"{lang}.js").is_file()


def test_every_used_key_exists_and_every_key_is_used():
    english = js_catalog("en-US")
    resolvable = set(english) | {k.rsplit(".", 1)[0] for k in english if k.endswith((".one", ".other"))}
    used = used_keys()
    assert sorted(k for k in used if k not in resolvable) == [], "keys without a translation"
    unused = [k for k in english
              if k not in used and k.rsplit(".", 1)[0] not in used and not k.startswith(DYNAMIC_FAMILIES)]
    assert unused == [], "translations nobody uses"


def test_dynamic_key_families_are_complete():
    english = js_catalog("en-US")
    assert {f"admin.status.{s}" for s in ("draft", "upcoming", "active", "archived")} <= set(english)
    assert {f"admin.unsaved.{s}" for s in ("layout", "settings", "both")} <= set(english)
    from lanparty import notifications
    assert {f"admin.notify.{part}.{kind}" for kind in notifications.KINDS for part in ("kind", "kindHelp")} \
        | {f"admin.notify.channel.{c}" for c in notifications.CHANNELS} | {"admin.notify.kind.test"} <= set(english)
    item_types = re.findall(r'key: "(item\.\w+)"', (STATIC / "common.js").read_text())
    assert len(item_types) == 5 and set(item_types) <= set(english)


def test_pages_load_the_translation_scripts_before_the_app(app):
    client = app.test_client()
    pages = (("/", "app.js"), ("/admin", "admin-overview.js"), ("/admin/events", "admin-events.js"),
             ("/admin/settings", "admin-settings.js"), ("/admin/mail", "admin-mail.js"),
             ("/admin/security", "admin-security.js"), ("/admin/audit", "admin-audit.js"),
             ("/open-source", "pages.js"), ("/imprint", "pages.js"))
    for page, script in pages:
        html = client.get(page).get_data(as_text=True)
        catalogs = [f"locales/{lang}.js" for lang in LANGUAGES]
        order = [html.index(name) for name in ("i18n.js", *catalogs, "common.js", script)]
        assert order == sorted(order)
        assert 'id="lang-select"' in html
        selector = html.split('id="lang-select"', 1)[1].split("</select>", 1)[0]
        assert sorted(re.findall(r'<option value="([\w-]+)"', selector)) == sorted(LANGUAGES)


def test_texts_with_a_count_need_no_plural_forms():
    """t("key", {count}) falls back to the plain key, so a text like "attempt {count} failed"
    shows in every language (it used to show the key itself)."""
    script = (STATIC / "i18n.js").read_text()
    assert "lookup(`${key}.other`) ?? lookup(key)" in script
    english = js_catalog("en-US")
    calls = set()
    for path in STATIC.glob("*.js"):
        found = re.findall(r't\("([\w.]+)", \{[^}]*\bcount:', path.read_text(encoding="utf-8"))
        calls.update(k for k in found if KEY_RE.match(k))        # not the example in a comment
    plain = sorted(k for k in calls if f"{k}.other" not in english)
    assert "admin.mailPage.retrying" in plain and "admin.overview.noEvent" in plain
    assert all(k in english for k in plain)


def test_links_between_pages_keep_the_language_choice():
    """keepLangInLinks() only rewrites the paths in PAGE_PATHS: a page link missing there
    drops a ?lang= choice (PR #18 review: the footer's /open-source and /imprint links)."""
    script = (STATIC / "i18n.js").read_text()
    pages = set(json.loads(re.search(r"const PAGE_PATHS = (\[[^\]]*\]);", script).group(1).replace("\n", " ")))
    linked = set()
    for path in STATIC.glob("*.html"):
        linked.update(href for href in re.findall(r'<a href="(/[^"]*)"', path.read_text())
                      if not href.startswith(("//", "/static/", "/api/")))
    assert linked >= {"/", "/admin", "/open-source", "/imprint"}
    assert sorted(linked - pages) == []
