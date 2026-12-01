"""Notifications for admins, by mail and/or webhook.

Each admin account chooses on /admin/notifications which kinds it wants on which
channel (``admin_users.notify_prefs``, JSON ``{kind: ["mail", "webhook"]}``), where
mails go (``notify_email``) and its webhook (``webhook_url``, ``webhook_secret``).
Start mode (no accounts) has no notifications.

Kinds (only what participants do, and the clock; admins' own changes are not
reported back to them):

* ``registration_confirmed``: a registration is complete: the participant confirmed
  the address, or registered while mail is off (no confirmation then);
* ``seat_selected``: a participant picked a seat while having none;
* ``seat_changed``: a participant switched seats or gave up a seat;
* ``registration_opened``: an event's registration opened (its status became
  active). Noticed by the scheduler and by the next request, once per opening date,
  and only within ``OPENED_GRACE_HOURS`` of it (an old date set later stays quiet).

Call the functions inside the write transaction of the change they report, then
``mail.flush_soon()`` after it (it sends mails and webhook requests).
"""

from datetime import datetime, timedelta, timezone
import json

from . import appsettings
from . import events as ev
from . import mail
from . import settings as cfg
from . import webhooks
from .db import OPENED_NOTIFIED, get_db, write_transaction
from .i18n import LANGUAGES, tr_in

KINDS = ("registration_confirmed", "seat_selected", "seat_changed", "registration_opened")
CHANNELS = ("mail", "webhook")
# the "type" of a webhook payload (and its X-LanParty-Event header)
TYPES = {"registration_confirmed": "registration.confirmed", "seat_selected": "seat.selected",
         "seat_changed": "seat.changed", "registration_opened": "registration.opened", "test": "test"}
OPENED_GRACE_HOURS = 24


# --- preferences ---------------------------------------------------------------------

def prefs_of(row) -> dict[str, list[str]]:
    """``{kind: [channels]}`` of an admin_users row, every kind present."""
    try:
        stored = json.loads(row["notify_prefs"] or "{}")
    except (TypeError, ValueError):
        stored = {}
    if not isinstance(stored, dict):
        stored = {}
    return {kind: [c for c in CHANNELS if isinstance(stored.get(kind), list) and c in stored[kind]]
            for kind in KINDS}


def validate_prefs(data) -> dict[str, list[str]]:
    """``{kind: {"mail": bool, "webhook": bool}}`` from a request; raises ValueError."""
    if not isinstance(data, dict) or set(data) - set(KINDS):
        raise ValueError("prefs")
    result = {}
    for kind in KINDS:
        entry = data.get(kind, {})
        if not isinstance(entry, dict) or set(entry) - set(CHANNELS) \
                or not all(isinstance(v, bool) for v in entry.values()):
            raise ValueError("prefs")
        result[kind] = [c for c in CHANNELS if entry.get(c)]
    return result


def _lang(row) -> str:
    return row["notify_lang"] if row["notify_lang"] in LANGUAGES else "en-US"


# --- texts ---------------------------------------------------------------------------

def summary(lang: str, kind: str, event: dict, data: dict) -> str:
    """One line saying what happened (mail subject, webhook ``text``)."""
    name, seat, previous = data.get("name", ""), data.get("seat"), data.get("previous_seat")
    event_name = event["event_name"]
    if kind == "registration_confirmed":
        return tr_in(lang, "{event}: {name} has registered", event=event_name, name=name)
    if kind == "seat_selected":
        return tr_in(lang, "{event}: {name} picked seat {seat}", event=event_name, name=name, seat=seat)
    if kind == "seat_changed":
        if seat is None:
            return tr_in(lang, "{event}: {name} gave up seat {previous}", event=event_name, name=name,
                         previous=previous)
        return tr_in(lang, "{event}: {name} switched from seat {previous} to {seat}", event=event_name,
                     name=name, previous=previous, seat=seat)
    if kind == "registration_opened":
        return tr_in(lang, "{event}: registration is open", event=event_name)
    return tr_in(lang, "{event}: test notification", event=event_name)


def _mail(row, kind: str, event: dict, data: dict) -> mail.Mail:
    lang = _lang(row)
    m = mail.Mail(lang, summary(lang, kind, event, data))
    m.p(tr_in(lang, "Hi {name},", name=row["name"]))
    if kind == "registration_opened":
        m.p(tr_in(lang, "registration for {event} has just opened.", event=event["event_name"]))
    elif kind == "test":
        m.p(tr_in(lang, "this is a test of your admin notifications. Mail works."))
    else:
        m.p(tr_in(lang, "there's news on the seat plan:"))
        m.facts([(tr_in(lang, "Participant"), data.get("name", "")),
                 (tr_in(lang, "Email"), data.get("email", "")),
                 (tr_in(lang, "Previous seat"), data.get("previous_seat") or ""),
                 (tr_in(lang, "Seat"), data.get("seat") or ""),
                 (tr_in(lang, "Paid"), tr_in(lang, "yes") if data.get("paid") else "")])
    public = appsettings.value("public_url").rstrip("/")
    m.button(tr_in(lang, "Open the admin area"), f"{public}/admin/events",
             tr_in(lang, "If the button doesn't work, open this link:"))
    return m


def _footer(row) -> str:
    return tr_in(_lang(row), "You get this mail because you switched on notifications on {url}.",
                 url=appsettings.value("public_url").rstrip("/") + "/admin/notifications")


def _payload(row, kind: str, event_id: int, event: dict, data: dict) -> dict:
    lang = _lang(row)
    text = summary(lang, kind, event, data)
    payload = {
        "type": TYPES[kind],
        "created_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        # a ready-made line for chat tools: "text" (Slack, Mattermost), "content" (Discord)
        "text": text, "content": text,
        "event": {"id": event_id, "name": event["event_name"], "registration_opens": event["registration_opens"],
                  "event_start": event["event_start"], "event_end": event["event_end"]},
    }
    if "name" in data:
        # no email address: it would leave the app for whatever service the webhook belongs to
        payload["participant"] = {"id": data.get("user_id"), "name": data["name"], "seat": data.get("seat"),
                                  "previous_seat": data.get("previous_seat"), "paid": bool(data.get("paid"))}
    return payload


def dispatch(kind: str, event_id: int, event: dict, data: dict | None = None) -> int:
    """Queue ``kind`` for every admin who wants it; returns how many were queued.
    Call inside the write transaction of the change it reports."""
    data = data or {}
    db = get_db()
    mail_on = mail.enabled()
    queued = 0
    for row in db.execute("SELECT * FROM admin_users ORDER BY id").fetchall():
        channels = prefs_of(row)[kind]
        if "mail" in channels and mail_on and row["notify_email"]:
            mail.enqueue_to(row["notify_email"], _mail(row, kind, event, data), f"admin_{kind}",
                            event=event, footer=_footer(row))
            queued += 1
        if "webhook" in channels and row["webhook_url"]:
            webhooks.enqueue(row["id"], TYPES[kind], _payload(row, kind, event_id, event, data))
            queued += 1
    return queued


def _participant(user, previous_seat=None) -> dict:
    return {"user_id": user["id"], "name": user["name"], "email": user["email"], "seat": user["seat"],
            "previous_seat": previous_seat, "paid": bool(user["paid"])}


def registration_confirmed(user, event: dict) -> None:
    dispatch("registration_confirmed", user["event_id"], event, _participant(user))


def seat_changed(before, after, event: dict) -> None:
    """A participant's own seat change (``assign_seat`` with ``by_participant``).
    Registrations whose address isn't confirmed yet stay quiet: they may be deleted
    soon, and the confirmation's notice names the seat."""
    if before["seat"] == after["seat"]:
        return
    if after["confirm_until"] and not after["email_confirmed_at"] and not after["paid"]:
        return
    if before["seat"] is None:
        dispatch("seat_selected", after["event_id"], event, _participant(after))
    else:
        dispatch("seat_changed", after["event_id"], event, _participant(after, before["seat"]))


def test_payload(row, event_id: int, event: dict) -> dict:
    return _payload(row, "test", event_id, event, {})


def test_mail(row, event: dict) -> int:
    """Queue a test notification mail for ``row`` (sent with ``mail.send_test()``)."""
    return mail.enqueue_to(row["notify_email"], _mail(row, "test", event, {}), "test", event=event,
                           footer=_footer(row))


# --- registration opened ------------------------------------------------------------

def check_registration_opened() -> bool:
    """Notify once when the active event's registration has opened. Cheap when
    nothing is to do (one read); returns True if notifications were queued."""
    event_id = ev.active_id()
    if event_id is None:
        return False
    db = get_db()
    stored = {r["key"]: r["value"] for r in db.execute(
        "SELECT key, value FROM event_settings WHERE event_id = ? AND key IN ('registration_opens', ?)",
        (event_id, OPENED_NOTIFIED)).fetchall()}
    if stored.get(OPENED_NOTIFIED) == stored.get("registration_opens"):
        return False
    with write_transaction() as db:
        event = cfg.load(event_id)       # fresh, under the lock: the dates may just have changed
        if ev.status(event) != "active":
            return False
        marker = db.execute("SELECT value FROM event_settings WHERE event_id = ? AND key = ?",
                            (event_id, OPENED_NOTIFIED)).fetchone()
        if marker is not None and marker["value"] == event["registration_opens"]:
            return False                  # another worker got here first
        db.execute("INSERT INTO event_settings (event_id, key, value) VALUES (?, ?, ?) "
                   "ON CONFLICT(event_id, key) DO UPDATE SET value = excluded.value",
                   (event_id, OPENED_NOTIFIED, event["registration_opens"]))
        opened = datetime.fromisoformat(event["registration_opens"])
        if ev.local_now() - opened > timedelta(hours=OPENED_GRACE_HOURS):
            return False                  # an opening date long past (set late, or an old database)
        return dispatch("registration_opened", event_id, event) > 0
