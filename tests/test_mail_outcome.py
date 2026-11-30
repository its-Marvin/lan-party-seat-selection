"""What a test mail reports: the mail server's answer (with its queue id) and an audit
entry written after the attempt, with its outcome. And the payment mail for someone
who paid before picking a seat."""

import json
import smtplib

import pytest

from lanparty import manage
from lanparty import mail as mailmod
from tests.test_mail import (ADMIN_PW, admin, app, client, code_in, confirmed_with_seat,  # noqa: F401
                             enable_mail, register, sent, sql, text_of)


def audit(app, action):
    return [json.loads(r["details"]) for r in
            sql(app, "SELECT details FROM audit_log WHERE action = ? ORDER BY id", (action,))]


class FakeSMTP(smtplib.SMTP):
    """Speaks to no network: answers like a mail server that queues the message."""
    data_reply = (250, b"2.0.0 Ok: queued as 4ABC123")
    sent = []

    def __init__(self, host, port, timeout=None):
        super().__init__()          # no host: doesn't connect

    def ehlo_or_helo_if_needed(self):
        pass

    def has_extn(self, name):
        return False

    def mail(self, sender, options=()):
        return 250, b"ok"

    def rcpt(self, recip, options=()):
        return 250, b"ok"

    def data(self, msg):
        FakeSMTP.sent.append(msg)
        return self.data_reply


@pytest.fixture
def smtp(app, monkeypatch):
    """The real SMTP path (MAIL_BACKEND unset) against FakeSMTP."""
    app.config["MAIL_BACKEND"] = ""
    enable_mail(app, smtp_host="mail.example.com", smtp_security="none")
    monkeypatch.setattr(mailmod.smtplib, "SMTP", FakeSMTP)
    monkeypatch.setattr(FakeSMTP, "sent", [])
    return FakeSMTP


# --- the server's answer ---------------------------------------------------------------

def test_a_test_mail_reports_the_servers_answer(app, admin, smtp):
    res = admin.post("/api/admin/mail/test", json={"to": "me@example.com"})
    assert res.status_code == 200, res.get_json()
    assert res.get_json()["server_reply"] == "250 2.0.0 Ok: queued as 4ABC123"
    assert len(smtp.sent) == 1


def test_a_refused_message_is_an_error_with_the_servers_answer(app, admin, smtp, monkeypatch):
    monkeypatch.setattr(smtp, "data_reply", (554, b"5.7.1 Message rejected"))
    res = admin.post("/api/admin/mail/test", json={"to": "me@example.com"})
    assert res.status_code == 502 and "Message rejected" in res.get_json()["error"]


def test_the_answer_is_one_short_line(app, admin, smtp, monkeypatch):
    monkeypatch.setattr(smtp, "data_reply", (250, b"queued\r\nas X" + b"y" * 1000))
    reply = admin.post("/api/admin/mail/test", json={"to": "me@example.com"}).get_json()["server_reply"]
    assert reply.startswith("250 queued as X") and len(reply) <= 300 and "\n" not in reply


def test_development_backends_say_what_they_did(app):
    with app.app_context():
        app.config["MAIL_BACKEND"] = "console"
        msg = mailmod.build_message("me@example.com", "s", "t", "<p>t</p>", "LAN")
        assert "not sent" in mailmod.transmit(msg)


# --- the audit entry follows the outcome ---------------------------------------------------

def test_a_sent_test_mail_is_audited_with_the_answer(app, admin, smtp):
    admin.post("/api/admin/mail/test", json={"to": "me@example.com"})
    assert audit(app, "mail.test_sent") == [{"to": "me@example.com",
                                             "server_reply": "250 2.0.0 Ok: queued as 4ABC123"}]
    assert audit(app, "mail.test_failed") == []


def test_a_failed_test_mail_is_audited_as_failed(app, admin, monkeypatch):
    def refuse(msg):
        raise OSError("relay denied")
    monkeypatch.setattr(mailmod, "transmit", refuse)
    assert admin.post("/api/admin/mail/test", json={"to": "me@example.com"}).status_code == 502
    assert audit(app, "mail.test_sent") == []      # used to be written before the attempt
    assert audit(app, "mail.test_failed") == [{"to": "me@example.com", "error": "relay denied"}]
    [entry] = [e for e in admin.get("/api/admin/audit").get_json()["entries"] if e["action"] == "mail.test_failed"]
    assert entry["security"] is True


def test_the_command_line_test_mail_prints_and_audits_the_answer(app, smtp, monkeypatch, capsys):
    monkeypatch.setattr(manage, "create_app", lambda: app)
    assert manage.main(["test-mail", "me@example.com"]) == 0
    assert "queued as 4ABC123" in capsys.readouterr().out
    assert audit(app, "mail.test_sent")[0]["server_reply"] == "250 2.0.0 Ok: queued as 4ABC123"


def test_the_page_shows_the_answer():
    from pathlib import Path
    js = (Path(__file__).parent.parent / "lanparty/static/admin-mail.js").read_text()
    assert 't("admin.mailPage.serverReply", { reply })' in js


# --- paid before picking a seat -------------------------------------------------------------

def test_payment_mail_without_a_seat_says_so(app, client, admin):
    headers, _ = register(client)
    assert client.post("/api/confirm", json={"code": code_in(sent(app)[-1], "confirm")}).status_code == 200
    uid = sql(app, "SELECT id FROM users")[0]["id"]
    admin.post(f"/api/admin/users/{uid}/paid", json={"paid": True})
    msg = sent(app)[-1]
    assert msg["Subject"] == "LAN Party: your payment is confirmed"
    assert "seat is confirmed" not in text_of(msg) and "pick one on the site" in text_of(msg)


def test_payment_mail_without_a_seat_in_german(app, client, admin):
    register(client, lang="de-DE")
    uid = sql(app, "SELECT id FROM users")[0]["id"]
    admin.post(f"/api/admin/users/{uid}/paid", json={"paid": True})
    msg = sent(app)[-1]
    assert msg["Subject"] == "LAN Party: deine Zahlung ist bestätigt"
    assert "Platz –" not in msg["Subject"]


def test_payment_mail_with_a_seat_is_unchanged(app, client, admin):
    confirmed_with_seat(app, client, seat="A1")
    uid = sql(app, "SELECT id FROM users")[0]["id"]
    admin.post(f"/api/admin/users/{uid}/paid", json={"paid": True})
    assert sent(app)[-1]["Subject"] == "LAN Party: your seat A1 is confirmed"
