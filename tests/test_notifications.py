"""Admin notifications (notifications.py, webhooks.py): preferences per admin and
kind, mail and webhook delivery, the registration-opened check, and the checks
that keep webhooks from reaching into the server's own network."""

from datetime import datetime, timedelta
import hashlib
from pathlib import Path
import hmac
import json
import socket

import pytest

from lanparty import create_app, jobs, notifications, webhooks
from lanparty.db import get_db
from tests.helpers import EVENT_CODE, set_event_code, set_event_setting
from tests.test_mail import enable_mail, sent, text_of

START_PW = "correct horse battery"
ALICE_PW = "alice password 1"
HOOK = "https://hooks.example.com/lan/abc123"
ALL_ON = {kind: {"mail": True, "webhook": True} for kind in notifications.KINDS}


def make_app(tmp_path, mail=False):
    app = set_event_code(create_app({
        "TESTING": True, "DATABASE": str(tmp_path / "notify.sqlite3"), "ADMIN_PASSWORD": START_PW,
        "MAIL_BACKEND": "memory", "WEBHOOK_BACKEND": "memory"}))
    set_event_setting(app, "paypal_address", "orga@example.com")
    if mail:
        enable_mail(app)
    return app


@pytest.fixture
def app(tmp_path):
    return make_app(tmp_path)


def sql(app, query, params=()):
    with app.app_context():
        db = get_db()
        cur = db.execute(query, params)
        rows = cur.fetchall() if cur.description else []
        db.commit()
        return rows


def login(app, name, password):
    client = app.test_client()
    assert client.post("/api/admin/login", json={"name": name, "password": password}).status_code == 200
    return client


@pytest.fixture
def alice(app):
    """An admin account (notifications need one), logged in."""
    starter = login(app, "Setup", START_PW)
    res = starter.post("/api/admin/admins", json={"name": "Alice", "password": ALICE_PW, "current": START_PW})
    assert res.status_code == 201
    return login(app, "Alice", ALICE_PW)


def hooks(app):
    return app.extensions.setdefault("sent_webhooks", [])


def bodies(app):
    return [json.loads(h["body"]) for h in hooks(app)]


def set_up(client, prefs=None, email="", url=HOOK):
    res = client.put("/api/admin/notifications/targets", json={"email": email, "webhook_url": url, "current": ALICE_PW})
    assert res.status_code == 200, res.get_json()
    res = client.put("/api/admin/notifications/prefs", json={"prefs": ALL_ON if prefs is None else prefs})
    assert res.status_code == 200, res.get_json()
    return res.get_json()


def register(client, n=1):
    res = client.post("/api/register", json={"name": f"User{n}", "email": f"u{n}@example.com",
                                             "event_code": EVENT_CODE})
    assert res.status_code == 201, res.get_json()
    return {"X-User-Token": res.get_json()["token"]}


# --- page and preferences --------------------------------------------------------------

def test_start_mode_has_no_notifications(app):
    starter = login(app, "Setup", START_PW)
    assert starter.get("/api/admin/notifications").get_json()["account"] is False
    res = starter.put("/api/admin/notifications/prefs", json={"prefs": ALL_ON})
    assert res.status_code == 409


def test_notifications_need_a_session(app):
    assert app.test_client().get("/api/admin/notifications").status_code == 401
    assert app.test_client().put("/api/admin/notifications/prefs", json={"prefs": ALL_ON}).status_code == 401


def test_everything_is_off_by_default(app, alice):
    data = alice.get("/api/admin/notifications").get_json()
    assert data["account"] is True and data["email"] == "" and data["webhook_url"] == ""
    assert data["prefs"] == {kind: {"mail": False, "webhook": False} for kind in notifications.KINDS}
    register(app.test_client())
    assert hooks(app) == []


@pytest.mark.parametrize("prefs", [
    None, [], {"unknown": {"mail": True}}, {"seat_selected": {"sms": True}},
    {"seat_selected": {"mail": 1}}, {"seat_selected": ["mail"]},
])
def test_preferences_are_validated(app, alice, prefs):
    assert alice.put("/api/admin/notifications/prefs", json={"prefs": prefs}).status_code == 400


def test_preferences_are_stored_per_admin_and_audited(app, alice):
    data = set_up(alice, prefs={"seat_selected": {"webhook": True}})
    assert data["prefs"]["seat_selected"] == {"mail": False, "webhook": True}
    assert data["prefs"]["seat_changed"] == {"mail": False, "webhook": False}
    [entry] = sql(app, "SELECT details FROM audit_log WHERE action = 'notifications.changed'")
    assert json.loads(entry["details"])["seat_selected"] == "webhook"


# --- targets: password, validation, secret ---------------------------------------------

def test_targets_need_the_current_password(app, alice):
    res = alice.put("/api/admin/notifications/targets", json={"webhook_url": HOOK, "current": "wrong password"})
    assert res.status_code == 403
    assert sql(app, "SELECT webhook_url FROM admin_users")[0]["webhook_url"] is None


@pytest.mark.parametrize("url", [
    "http://hooks.example.com/x",            # https only
    "ftp://hooks.example.com/x",
    "https://user:pw@hooks.example.com/x",
    "https://hooks.example.com/x#frag",
    "https://localhost/x", "https://api.localhost/x",
    "https://127.0.0.1/x", "https://10.0.0.5/x", "https://192.168.1.10/x", "https://169.254.169.254/latest",
    "https://[::1]/x", "https://[fd00::1]/x", "https://[::ffff:127.0.0.1]/x", "https://100.64.0.1/x",
    # is_global accepts these: site-local, reserved, NAT64 around 127.0.0.1 (PR #22 review)
    "https://[fec0::1]/x", "https://[4000::1]/x", "https://[64:ff9b::7f00:1]/x",
    "https://0.0.0.0/x", "https://hooks.example.com:0/x", "https://hooks.example.com:99999/x",
    "https://hooks.example.com/" + "a" * 600, "https://hooks.example.com/a b", "https:///x",
])
def test_unsafe_webhook_addresses_are_refused(app, alice, url):
    res = alice.put("/api/admin/notifications/targets", json={"webhook_url": url, "current": ALICE_PW})
    assert res.status_code == 400, url
    assert sql(app, "SELECT webhook_url FROM admin_users")[0]["webhook_url"] is None


def test_invalid_email_is_refused(app, alice):
    res = alice.put("/api/admin/notifications/targets", json={"email": "not-an-address", "current": ALICE_PW})
    assert res.status_code == 400


def test_a_webhook_gets_a_secret_that_changes_with_the_address(app, alice):
    first = set_up(alice)["webhook_secret"]
    assert first.startswith("whsec_") and len(first) > 30
    assert set_up(alice)["webhook_secret"] == first                 # same address: same secret
    other = set_up(alice, url="https://other.example.org/hook")["webhook_secret"]
    assert other != first
    res = alice.post("/api/admin/notifications/secret", json={"current": ALICE_PW})
    assert res.status_code == 200 and res.get_json()["webhook_secret"] not in (first, other)
    assert alice.post("/api/admin/notifications/secret", json={"current": "nope"}).status_code == 403
    # the audit log names the host only: the path may be a token
    details = [json.loads(r["details"]) for r in sql(
        app, "SELECT details FROM audit_log WHERE action = 'notifications.targets_changed' ORDER BY id")]
    assert details[0]["webhook_host"] == "hooks.example.com"
    assert "abc123" not in json.dumps(details)
    assert sql(app, "SELECT COUNT(*) FROM audit_log WHERE action = 'notifications.secret_renewed'")[0][0] == 1


def test_another_admin_never_sees_my_webhook(app, alice):
    set_up(alice)
    alice.post("/api/admin/admins", json={"name": "Bob", "password": "bob password 12", "current": ALICE_PW})
    bob = login(app, "Bob", "bob password 12")
    data = bob.get("/api/admin/notifications").get_json()
    assert data["webhook_url"] == "" and data["webhook_secret"] == ""
    assert HOOK not in json.dumps(bob.get("/api/admin/admins").get_json())


# --- what is sent ----------------------------------------------------------------------

def test_participant_actions_reach_the_webhook(app, alice):
    set_up(alice)
    client = app.test_client()
    user = register(client)                                   # mail is off: complete right away
    client.post("/api/me/seat", json={"seat": "A1"}, headers=user)
    client.post("/api/me/seat", json={"seat": "A2"}, headers=user)
    client.delete("/api/me/seat", headers=user)
    got = bodies(app)
    assert [b["type"] for b in got] == ["registration.confirmed", "seat.selected", "seat.changed", "seat.changed"]
    assert got[1]["participant"]["seat"] == "A1" and got[1]["participant"]["previous_seat"] is None
    assert got[2]["participant"] == {"id": got[0]["participant"]["id"], "name": "User1", "seat": "A2",
                                     "previous_seat": "A1", "paid": False}
    assert got[3]["participant"]["seat"] is None and "gave up seat A2" in got[3]["text"]
    assert got[2]["text"] == got[2]["content"] == "LAN Party: User1 switched from seat A1 to A2"
    assert got[0]["event"]["name"] == "LAN Party"
    # participants' addresses never leave the app through a webhook
    assert all("u1@example.com" not in h["body"].decode() for h in hooks(app))
    assert [h["headers"]["X-LanParty-Event"] for h in hooks(app)][:2] == ["registration.confirmed", "seat.selected"]


def test_requests_are_signed(app, alice):
    secret = set_up(alice)["webhook_secret"]
    register(app.test_client())
    [hook] = hooks(app)
    headers = hook["headers"]
    expected = hmac.new(secret.encode(), headers["X-LanParty-Timestamp"].encode() + b"." + hook["body"],
                        hashlib.sha256).hexdigest()
    assert headers["X-LanParty-Signature"] == "sha256=" + expected
    assert headers["Content-Type"].startswith("application/json") and headers["X-LanParty-Delivery"].startswith("lp-")


def test_admin_moves_are_not_reported(app, alice):
    set_up(alice)
    register(app.test_client())
    user_id = sql(app, "SELECT id FROM users")[0]["id"]
    hooks(app).clear()
    assert alice.post(f"/api/admin/users/{user_id}/move", json={"seat": "B1"}).status_code == 200
    assert hooks(app) == []


def test_only_chosen_kinds_and_channels_are_sent(app, alice):
    set_up(alice, prefs={"seat_changed": {"webhook": True}})
    client = app.test_client()
    user = register(client)
    client.post("/api/me/seat", json={"seat": "A1"}, headers=user)
    assert hooks(app) == []
    client.post("/api/me/seat", json={"seat": "A2"}, headers=user)
    assert [b["type"] for b in bodies(app)] == ["seat.changed"]


def test_with_mail_the_registration_counts_once_confirmed(tmp_path):
    app = make_app(tmp_path, mail=True)
    starter = login(app, "Setup", START_PW)
    starter.post("/api/admin/admins", json={"name": "Alice", "password": ALICE_PW, "current": START_PW})
    alice = login(app, "Alice", ALICE_PW)
    set_up(alice, email="alice@example.org", prefs={"registration_confirmed": {"mail": True, "webhook": True},
                                                     "seat_selected": {"webhook": True}})
    client = app.test_client()
    user = register(client)
    client.post("/api/me/seat", json={"seat": "A3"}, headers=user)
    assert hooks(app) == []                                   # not confirmed yet: no seat notice either
    code = text_of(sent(app)[-1]).split("#confirm=")[1].split()[0]
    assert client.post("/api/confirm", json={"code": code}).status_code == 200
    assert [b["type"] for b in bodies(app)] == ["registration.confirmed"]
    assert bodies(app)[0]["participant"]["seat"] == "A3"
    [notice] = [m for m in sent(app) if m["To"] == "alice@example.org"]
    assert notice["To"] == "alice@example.org" and notice["Subject"] == "LAN Party: User1 has registered"
    body = text_of(notice)
    # the admin's own mail may name the participant's address
    assert "Hi Alice," in body and "u1@example.com" in body and "/admin/notifications" in body


def test_mail_channel_needs_mail_and_an_address(app, alice):
    set_up(alice, email="alice@example.org", prefs={"registration_confirmed": {"mail": True}})
    register(app.test_client())
    assert sent(app) == [] and hooks(app) == []               # mail is off on this server


def test_notification_language_follows_the_admin(app, alice):
    alice.put("/api/admin/notifications/targets", json={"webhook_url": HOOK, "current": ALICE_PW})
    alice.put("/api/admin/notifications/prefs", json={"prefs": ALL_ON}, headers={"X-Lang": "de-DE"})
    register(app.test_client())
    assert bodies(app)[0]["text"] == "LAN Party: User1 hat sich angemeldet"


# --- delivery, failures, retries -------------------------------------------------------

def test_failed_requests_are_retried_and_shown(app, alice):
    set_up(alice)
    app.extensions["webhook_status"] = 500
    register(app.test_client())
    [row] = sql(app, "SELECT * FROM webhook_outbox")
    assert row["sent_at"] is None and row["attempts"] == 1 and row["last_error"] == "HTTP 500"
    shown = alice.get("/api/admin/notifications").get_json()["deliveries"]
    assert shown[0]["last_error"] == "HTTP 500" and shown[0]["given_up"] is False
    app.extensions["webhook_status"] = 204
    sql(app, "UPDATE webhook_outbox SET claimed_at = 0")      # the retry delay has passed
    jobs.run_once(app)
    [row] = sql(app, "SELECT * FROM webhook_outbox")
    assert row["sent_at"] is not None and row["attempts"] == 2
    # the same delivery id each time, so a receiver can skip duplicates
    assert hooks(app)[0]["headers"]["X-LanParty-Delivery"] == hooks(app)[1]["headers"]["X-LanParty-Delivery"]


def test_given_up_requests_can_be_retried(app, alice):
    set_up(alice)
    app.extensions["webhook_status"] = 500
    register(app.test_client())
    sql(app, "UPDATE webhook_outbox SET attempts = ?", (webhooks.MAX_ATTEMPTS,))
    assert alice.get("/api/admin/notifications").get_json()["deliveries"][0]["given_up"] is True
    app.extensions["webhook_status"] = 200
    assert alice.post("/api/admin/notifications/retry").get_json() == {"retried": 1}
    assert sql(app, "SELECT sent_at FROM webhook_outbox")[0]["sent_at"] is not None


def test_failures_beyond_the_shown_rows_still_count(app, alice):
    """The page shows the newest 20 requests; retrying must stay possible for an
    older given-up one (PR #22 review)."""
    set_up(alice)
    app.extensions["webhook_status"] = 500
    register(app.test_client())
    sql(app, "UPDATE webhook_outbox SET attempts = ?", (webhooks.MAX_ATTEMPTS,))
    app.extensions["webhook_status"] = 204
    client = app.test_client()
    user = register(client, 2)
    for i in range(22):
        client.post("/api/me/seat", json={"seat": "A1" if i % 2 == 0 else "A2"}, headers=user)
    data = alice.get("/api/admin/notifications").get_json()
    assert len(data["deliveries"]) == 20 and not any(d["given_up"] for d in data["deliveries"])
    assert data["given_up"] == 1
    assert alice.post("/api/admin/notifications/retry").get_json() == {"retried": 1}
    assert alice.get("/api/admin/notifications").get_json()["given_up"] == 0


def test_the_answer_names_the_account(app, alice):
    """The page binds unsaved edits to this id and drops them when someone else logs
    in in the same tab (PR #22 review)."""
    alice_id = sql(app, "SELECT id FROM admin_users WHERE name = 'Alice'")[0]["id"]
    assert alice.get("/api/admin/notifications").get_json()["admin_id"] == alice_id
    script = (Path(__file__).parent.parent / "lanparty/static/admin-notifications.js").read_text()
    assert "data.admin_id !== accountId" in script and "forgetDrafts()" in script
    assert "onLogout" in script


def test_removing_the_webhook_drops_what_is_still_queued(app, alice):
    set_up(alice)
    app.extensions["webhook_status"] = 500
    register(app.test_client())
    alice.put("/api/admin/notifications/targets", json={"webhook_url": "", "current": ALICE_PW})
    assert sql(app, "SELECT COUNT(*) FROM webhook_outbox")[0][0] == 0
    assert sql(app, "SELECT webhook_secret FROM admin_users")[0]["webhook_secret"] is None


def test_removing_an_admin_removes_their_webhook_queue(app, alice):
    alice.post("/api/admin/admins", json={"name": "Bob", "password": "bob password 12", "current": ALICE_PW})
    bob = login(app, "Bob", "bob password 12")
    bob.put("/api/admin/notifications/targets", json={"webhook_url": HOOK, "current": "bob password 12"})
    bob.put("/api/admin/notifications/prefs", json={"prefs": ALL_ON})
    app.extensions["webhook_status"] = 500
    register(app.test_client())
    bob_id = sql(app, "SELECT id FROM admin_users WHERE name = 'Bob'")[0]["id"]
    assert alice.delete(f"/api/admin/admins/{bob_id}", json={"current": ALICE_PW}).status_code == 200
    assert sql(app, "SELECT COUNT(*) FROM webhook_outbox")[0][0] == 0


def test_old_requests_are_pruned(app, alice):
    set_up(alice)
    register(app.test_client())
    sql(app, "UPDATE webhook_outbox SET created_at = '2000-01-01 00:00:00'")
    jobs.run_once(app)
    assert sql(app, "SELECT COUNT(*) FROM webhook_outbox")[0][0] == 0


def test_an_empty_preference_set_switches_everything_off(app, alice):
    """set_up(prefs={}) used to enable everything ({} is falsy; PR #22 review)."""
    data = set_up(alice, prefs={})
    assert not any(c for kind in data["prefs"].values() for c in kind.values())
    register(app.test_client())
    assert hooks(app) == []


def test_test_notifications_report_the_outcome(app, alice):
    assert alice.post("/api/admin/notifications/test", json={"channel": "webhook"}).status_code == 409
    set_up(alice, prefs={})
    res = alice.post("/api/admin/notifications/test", json={"channel": "webhook"})
    assert res.status_code == 200 and "204" in res.get_json()["server_reply"]
    assert bodies(app)[-1]["type"] == "test"
    app.extensions["webhook_status"] = 404
    res = alice.post("/api/admin/notifications/test", json={"channel": "webhook"})
    assert res.status_code == 502 and "HTTP 404" in res.get_json()["error"]
    actions = [r["action"] for r in sql(app, "SELECT action FROM audit_log WHERE action LIKE 'notifications.test%'")]
    assert actions == ["notifications.test_sent", "notifications.test_failed"]
    assert alice.post("/api/admin/notifications/test", json={"channel": "mail"}).status_code == 409
    assert alice.post("/api/admin/notifications/test", json={"channel": "sms"}).status_code == 400


def test_test_mail_goes_to_the_admins_address(tmp_path):
    app = make_app(tmp_path, mail=True)
    login(app, "Setup", START_PW).post("/api/admin/admins", json={"name": "Alice", "password": ALICE_PW,
                                                                  "current": START_PW})
    alice = login(app, "Alice", ALICE_PW)
    set_up(alice, email="alice@example.org", url="", prefs={})
    res = alice.post("/api/admin/notifications/test", json={"channel": "mail"})
    assert res.status_code == 200
    assert sent(app)[-1]["To"] == "alice@example.org"
    assert sql(app, "SELECT COUNT(*) FROM mail_outbox")[0][0] == 0      # test mails aren't kept


# --- registration opened ---------------------------------------------------------------

def test_a_fresh_database_doesnt_announce_its_first_event(app, alice):
    set_up(alice)
    app.test_client().get("/api/info")
    jobs.run_once(app)
    assert hooks(app) == []


def schedule(alice, opens):
    first = alice.get("/api/admin/events").get_json()["events"][0]["id"]
    assert alice.put(f"/api/admin/settings?event={first}", json={
        "event_start": "2026-06-20T14:00", "event_end": "2026-07-01T12:00"}).status_code == 200
    second = alice.post("/api/admin/events", json={"copy_from": first}).get_json()["event"]["id"]
    res = alice.put(f"/api/admin/settings?event={second}", json={
        "event_name": "Winter LAN", "registration_opens": opens,
        "event_start": "2026-12-12T14:00", "event_end": "2026-12-14T12:00", "event_code": "NEXT1"})
    assert res.status_code == 200, res.get_json()
    return second


def test_registration_opening_is_announced_once(app, alice, frozen_event_clock):
    set_up(alice)
    second = schedule(alice, "2026-07-02T00:00")
    frozen_event_clock["now"] = datetime(2026, 7, 2, 0, 5)
    app.test_client().get("/api/info")
    app.test_client().get("/api/info")
    jobs.run_once(app)
    [body] = bodies(app)
    assert body["type"] == "registration.opened" and body["event"]["id"] == second
    assert body["event"]["name"] == "Winter LAN" and "participant" not in body
    assert body["text"] == "Winter LAN: registration is open"


def test_the_scheduler_announces_it_too(app, alice, frozen_event_clock):
    set_up(alice)
    schedule(alice, "2026-07-02T00:00")
    frozen_event_clock["now"] = datetime(2026, 7, 2, 0, 5)
    assert jobs.run_once(app)["opened"] == 1
    assert [b["type"] for b in bodies(app)] == ["registration.opened"]


def test_a_new_opening_date_is_announced_again(app, alice, frozen_event_clock):
    set_up(alice)
    second = schedule(alice, "2026-07-02T00:00")
    frozen_event_clock["now"] = datetime(2026, 7, 2, 0, 5)
    jobs.run_once(app)
    # back to upcoming, then open again later
    alice.put(f"/api/admin/settings?event={second}", json={"registration_opens": "2026-07-03T00:00"})
    jobs.run_once(app)
    frozen_event_clock["now"] = datetime(2026, 7, 3, 0, 1)
    jobs.run_once(app)
    assert [b["type"] for b in bodies(app)] == ["registration.opened"] * 2


def test_an_opening_long_past_stays_quiet(app, alice, frozen_event_clock):
    set_up(alice)
    schedule(alice, "2026-07-02T00:00")
    frozen_event_clock["now"] = datetime(2026, 7, 2) + timedelta(hours=notifications.OPENED_GRACE_HOURS + 1)
    jobs.run_once(app)
    jobs.run_once(app)
    assert hooks(app) == []


# --- the address checks themselves -------------------------------------------------------

def fake_dns(monkeypatch, *addresses):
    """Only the webhooks' own lookup: patching socket.getaddrinfo would also answer
    the database driver's lookup of its host (PostgreSQL in CI)."""
    def getaddrinfo(host, port, *args, **kwargs):
        return [(socket.AF_INET6 if ":" in a else socket.AF_INET, socket.SOCK_STREAM, 6, "", (a, port))
                for a in addresses]
    monkeypatch.setattr(webhooks, "_lookup", getaddrinfo)


@pytest.mark.parametrize("answer", [("127.0.0.1",), ("10.1.2.3",), ("93.184.215.14", "192.168.0.1"),
                                    ("::1",), ("fe80::1",), ("::ffff:10.0.0.1",), ("100.100.1.1",),
                                    ("fec0::1",), ("4000::1",), ("93.184.215.14", "64:ff9b::7f00:1")])
def test_names_resolving_to_private_addresses_are_refused(app, monkeypatch, answer):
    fake_dns(monkeypatch, *answer)
    with app.app_context(), pytest.raises(webhooks.WebhookError):
        webhooks.resolve("https://hooks.example.com/x")


def test_public_addresses_resolve(app, monkeypatch):
    fake_dns(monkeypatch, "93.184.215.14", "2606:2800:21f:cb07:6820:80da:af6b:8b2c")
    with app.app_context():
        assert webhooks.resolve("https://hooks.example.com/x")[0] == "93.184.215.14"


def test_saving_checks_the_name_when_really_sending(tmp_path, monkeypatch):
    app = make_app(tmp_path)
    app.config["WEBHOOK_BACKEND"] = ""
    login(app, "Setup", START_PW).post("/api/admin/admins", json={"name": "Alice", "password": ALICE_PW,
                                                                  "current": START_PW})
    alice = login(app, "Alice", ALICE_PW)
    fake_dns(monkeypatch, "192.168.178.1")
    res = alice.put("/api/admin/notifications/targets", json={"webhook_url": HOOK, "current": ALICE_PW})
    assert res.status_code == 400 and "public server" in res.get_json()["error"]


def test_every_request_checks_the_name_again(app, monkeypatch):
    """DNS rebinding: a name that resolved publicly when saved and privately now is
    refused before any connection is made."""
    app.config["WEBHOOK_BACKEND"] = ""
    fake_dns(monkeypatch, "127.0.0.1")
    connections = []
    monkeypatch.setattr(webhooks, "_connect", lambda *a, **k: connections.append(a))
    with app.test_request_context(), pytest.raises(webhooks.WebhookError):
        webhooks.post(HOOK, "secret", "test", "lp-1", b"{}")
    assert connections == []


def test_requests_connect_to_the_checked_address(app, monkeypatch):
    app.config["WEBHOOK_BACKEND"] = ""
    fake_dns(monkeypatch, "93.184.215.14")
    connections = []

    def create_connection(address, timeout=None):
        connections.append(address)
        raise ConnectionRefusedError("stop here")
    monkeypatch.setattr(webhooks, "_connect", create_connection)
    with app.test_request_context(), pytest.raises(ConnectionRefusedError):
        webhooks.post("https://hooks.example.com:8443/x?y=1", "secret", "test", "lp-1", b"{}")
    assert connections == [("93.184.215.14", 8443)]


# --- old databases ---------------------------------------------------------------------

@pytest.mark.sqlite_only
def test_old_admin_tables_get_the_new_columns(tmp_path):
    app = make_app(tmp_path)
    with app.app_context():
        db = get_db()
        for column in ("notify_prefs", "notify_email", "notify_lang", "webhook_url", "webhook_secret"):
            db.execute(f"ALTER TABLE admin_users DROP COLUMN {column}")
        db.commit()
    app = make_app(tmp_path)
    with app.app_context():
        assert {"notify_prefs", "webhook_url", "webhook_secret"} <= get_db().columns("admin_users")


# --- overview card (/admin) ---------------------------------------------------------------

def overview(client):
    return client.get("/api/admin/overview").get_json()["notifications"]


def test_the_overview_has_a_notifications_card():
    static = Path(__file__).resolve().parent.parent / "lanparty" / "static"
    grid = (static / "admin.html").read_text().split('class="overview-grid"', 1)[1]
    assert 'href="/admin/notifications"' in grid and 'id="ov-notifications"' in grid
    assert '$("ov-notifications").textContent' in (static / "admin-overview.js").read_text()


def test_the_overview_shows_no_notifications_in_start_mode(app):
    assert overview(login(app, "Setup", START_PW)) is None


def test_the_overview_counts_my_own_notifications(app, alice):
    assert overview(alice) == {"mail": 0, "webhook": 0, "blocked": 0, "failed": 0}
    prefs = {kind: {"mail": True, "webhook": kind != "registration_opened"} for kind in notifications.KINDS}
    set_up(alice, prefs)
    # mail is off here, so every kind with mail can't be sent yet
    assert overview(alice) == {"mail": 4, "webhook": 3, "blocked": 4, "failed": 0}
    sql(app, "INSERT INTO webhook_outbox (admin_id, kind, payload, attempts) "
             "SELECT id, 'test', '{}', ? FROM admin_users", (webhooks.MAX_ATTEMPTS,))
    assert overview(alice)["failed"] == 1


def test_the_overview_never_shows_anothers_settings_or_addresses(app, alice):
    set_up(alice)
    login(app, "Alice", ALICE_PW).post("/api/admin/admins",
                                       json={"name": "Bob", "password": "bob password 12", "current": ALICE_PW})
    bob = login(app, "Bob", "bob password 12")
    data = bob.get("/api/admin/overview").get_json()
    assert data["notifications"] == {"mail": 0, "webhook": 0, "blocked": 0, "failed": 0}
    assert HOOK not in json.dumps(data) and "whsec_" not in json.dumps(data)


def test_a_complete_mail_setup_is_not_blocked(tmp_path):
    app = make_app(tmp_path, mail=True)
    starter = login(app, "Setup", START_PW)
    starter.post("/api/admin/admins", json={"name": "Alice", "password": ALICE_PW, "current": START_PW})
    client = login(app, "Alice", ALICE_PW)
    set_up(client, {kind: {"mail": True} for kind in notifications.KINDS}, email="alice@example.com", url="")
    assert overview(client) == {"mail": 4, "webhook": 0, "blocked": 0, "failed": 0}
