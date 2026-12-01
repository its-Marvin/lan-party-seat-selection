"""Webhooks for admin notifications: each admin can give one HTTPS address, and the
notifications they chose are POSTed there as JSON (see ``notifications.py`` for
what is sent, ``DEVELOPMENT.md`` for the payload).

A webhook makes the server send requests to an address an admin typed in, so it
must not become a way into the server's own network (SSRF):

* only ``https://`` addresses, without user name or password in them;
* the host must resolve to public addresses only (no loopback, private, link-local,
  shared or reserved ranges), checked when the address is saved **and** again right
  before every request, and the connection goes to exactly the address that was
  checked (a DNS answer that changes in between can't redirect it);
* redirects are not followed, proxies from the environment are not used, the
  certificate is verified, and at most a few hundred bytes of the answer are read.

Every request is signed: ``X-LanParty-Signature: sha256=<hex>`` is the HMAC-SHA256
of ``<X-LanParty-Timestamp>.<body>`` with the admin's webhook secret.

Like mails, webhook requests go through an outbox (``webhook_outbox``): queued in
the transaction of the change they report, sent right after it (``mail.flush_soon``)
and retried by the scheduler. ``WEBHOOK_BACKEND=memory`` (tests) keeps them in
``app.extensions["sent_webhooks"]`` instead of sending them.
"""

import hashlib
import hmac
import http.client
import ipaddress
import json
import logging
import secrets
import socket
import ssl
import time
from urllib.parse import urlsplit

from flask import current_app, g

from .db import get_db, has_unstorable_text, utc_now
from .i18n import tr

log = logging.getLogger(__name__)

BACKENDS = ("", "memory")
MAX_URL_LENGTH = 500
MAX_ATTEMPTS = 6
RETRY_SECONDS = 300
KEEP_DAYS = 7               # delivered requests stay visible (for the admin) this long
TIMEOUT = 10                # seconds per request
USER_AGENT = "LanParty-Webhook/1"


# name lookup and connecting, as module attributes: tests replace these, never the
# socket module itself (the database driver resolves its host through it too)
_lookup = socket.getaddrinfo
_connect = socket.create_connection


class WebhookError(ValueError):
    pass


def configure(app) -> None:
    if app.config["WEBHOOK_BACKEND"] not in BACKENDS:
        raise RuntimeError("WEBHOOK_BACKEND may only be memory (tests).")


def new_secret() -> str:
    return "whsec_" + secrets.token_urlsafe(32)


# --- checking addresses ----------------------------------------------------------------

def _public(address: str) -> bool:
    ip = ipaddress.ip_address(address.split("%", 1)[0])
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    # is_global alone lets through IPv6 site-local (fec0::/10) and reserved ranges
    # (4000::/3, and NAT64 64:ff9b::/96, which can embed 127.0.0.1)
    site_local = isinstance(ip, ipaddress.IPv6Address) and ip.is_site_local
    return ip.is_global and not (ip.is_multicast or ip.is_reserved or site_local)


def check_url(value) -> str:
    """A webhook address as stored (``""`` = none). Raises ``WebhookError`` with a
    message for the admin. Doesn't resolve the host (see ``resolve()``)."""
    url = str(value or "").strip()
    if not url:
        return ""
    if len(url) > MAX_URL_LENGTH or has_unstorable_text(url) or any(c.isspace() or ord(c) < 32 for c in url):
        raise WebhookError(tr("The webhook address is too long or contains invalid characters."))
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        raise WebhookError(tr("The webhook address isn't a valid URL.")) from None
    if parts.scheme.lower() != "https":
        raise WebhookError(tr("The webhook address must start with https://."))
    host = parts.hostname or ""
    if not host:
        raise WebhookError(tr("The webhook address isn't a valid URL."))
    if parts.username is not None or parts.password is not None:
        raise WebhookError(tr("The webhook address must not contain a user name or password."))
    if parts.fragment:
        raise WebhookError(tr("The webhook address must not contain a #fragment."))
    if port == 0:
        raise WebhookError(tr("The webhook address isn't a valid URL."))
    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        literal = None
    if literal is not None and not _public(host):
        raise WebhookError(tr("The webhook address must point to a public server, not to a local or private network."))
    if literal is None and (host.rstrip(".").lower() == "localhost" or host.rstrip(".").lower().endswith(".localhost")):
        raise WebhookError(tr("The webhook address must point to a public server, not to a local or private network."))
    return url


def resolve(url: str) -> list[str]:
    """The addresses to connect to for ``url``; raises ``WebhookError`` unless the
    host resolves, and only to public addresses (one private answer is enough to
    refuse: which one a client would pick is up to chance)."""
    parts = urlsplit(url)
    host, port = parts.hostname, parts.port or 443
    try:
        infos = _lookup(host, port, type=socket.SOCK_STREAM)
    except (socket.gaierror, UnicodeError, OSError):
        raise WebhookError(tr("The webhook server's name can't be resolved.")) from None
    addresses = list(dict.fromkeys(info[4][0] for info in infos))
    if not addresses:
        raise WebhookError(tr("The webhook server's name can't be resolved."))
    if not all(_public(a) for a in addresses):
        raise WebhookError(tr("The webhook address must point to a public server, not to a local or private network."))
    return addresses


def check_reachable(url: str) -> None:
    """When an address is saved: the host must resolve, to public addresses only
    (checked again before every request). Skipped with WEBHOOK_BACKEND=memory."""
    if current_app.config["WEBHOOK_BACKEND"] != "memory":
        resolve(url)


def host_of(url: str) -> str:
    """The host of a webhook address, for the audit log (the path may be a token)."""
    try:
        return urlsplit(url).hostname or ""
    except ValueError:
        return ""


# --- sending -----------------------------------------------------------------------------

class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    """HTTPS to ``host`` (certificate and SNI) over a connection to the checked ``ip``."""

    def __init__(self, host: str, port: int, ip: str, context: ssl.SSLContext, timeout: float):
        super().__init__(host, port, timeout=timeout, context=context)
        self._pinned_ip = ip
        self._tls = context

    def connect(self):
        sock = _connect((self._pinned_ip, self.port), self.timeout)
        self.sock = self._tls.wrap_socket(sock, server_hostname=self.host)


def signature(secret: str, timestamp: str, body: bytes) -> str:
    mac = hmac.new(secret.encode(), timestamp.encode() + b"." + body, hashlib.sha256)
    return "sha256=" + mac.hexdigest()


def post(url: str, secret: str, kind: str, delivery_id: str, body: bytes) -> str:
    """POST ``body`` to ``url``; returns the answer's status line. Raises
    ``WebhookError`` (address refused) or ``OSError``/``http.client`` errors."""
    url = check_url(url)
    if not url:
        raise WebhookError(tr("No webhook address is set."))
    timestamp = str(int(time.time()))
    headers = {
        "Content-Type": "application/json; charset=utf-8",
        "User-Agent": USER_AGENT,
        "X-LanParty-Event": kind,
        "X-LanParty-Delivery": delivery_id,
        "X-LanParty-Timestamp": timestamp,
        "X-LanParty-Signature": signature(secret or "", timestamp, body),
    }
    if current_app.config["WEBHOOK_BACKEND"] == "memory":
        sent = current_app.extensions.setdefault("sent_webhooks", [])
        sent.append({"url": url, "headers": headers, "body": body})
        status = current_app.extensions.get("webhook_status", 204)
        if not 200 <= status < 300:
            raise WebhookError(f"HTTP {status}")
        return f"{status} (WEBHOOK_BACKEND=memory)"
    parts = urlsplit(url)
    addresses = resolve(url)
    path = parts.path or "/"
    if parts.query:
        path += "?" + parts.query
    conn = _PinnedHTTPSConnection(parts.hostname, parts.port or 443, addresses[0],
                                  ssl.create_default_context(), TIMEOUT)
    try:
        conn.request("POST", path, body=body, headers=headers)
        resp = conn.getresponse()
        resp.read(512)          # a short answer is enough; the rest is never read
        status = f"{resp.status} {resp.reason}".strip()
    finally:
        conn.close()
    if not 200 <= resp.status < 300:
        # also 3xx: redirects are not followed
        raise WebhookError(f"HTTP {status}")
    return status


def _one_line(text) -> str:
    return " ".join(str(text).split())[:300]


def describe_error(err: BaseException) -> str:
    return _one_line(err) or err.__class__.__name__


# --- outbox -------------------------------------------------------------------------------

def enqueue(admin_id: int, kind: str, payload: dict) -> int:
    """Queue ``payload`` for the webhook of ``admin_id``. Call inside the write
    transaction of the change it reports, and ``mail.flush_soon()`` after it."""
    g.webhooks_queued = True
    return get_db().insert(
        "INSERT INTO webhook_outbox (admin_id, kind, payload) VALUES (?, ?, ?)",
        (admin_id, kind, json.dumps(payload, ensure_ascii=False, separators=(",", ":"))))


def queued_in_request() -> bool:
    return bool(g.get("webhooks_queued"))


def deliver_pending(limit: int = 100) -> int:
    """Send queued webhook requests; returns how many were delivered. Each row is
    claimed before it is sent, so several processes can run this at once, and the
    write lock is never held while waiting for the receiving server."""
    db = get_db()
    rows = db.execute(
        "SELECT id FROM webhook_outbox WHERE sent_at IS NULL AND attempts < ? "
        "AND (claimed_at IS NULL OR claimed_at < ?) ORDER BY id LIMIT ?",
        (MAX_ATTEMPTS, time.time() - RETRY_SECONDS, limit)).fetchall()
    db.commit()
    delivered = 0
    for row in rows:
        claimed = db.execute(
            "UPDATE webhook_outbox SET claimed_at = ?, attempts = attempts + 1 "
            "WHERE id = ? AND sent_at IS NULL AND (claimed_at IS NULL OR claimed_at < ?)",
            (time.time(), row["id"], time.time() - RETRY_SECONDS)).rowcount
        db.commit()
        if not claimed:
            continue
        item = db.execute(
            "SELECT o.*, a.webhook_url, a.webhook_secret FROM webhook_outbox o "
            "JOIN admin_users a ON a.id = o.admin_id WHERE o.id = ?", (row["id"],)).fetchone()
        db.commit()
        if item is None:
            continue
        if not item["webhook_url"]:
            # the admin removed the address in the meantime: nothing to send it to
            db.execute("UPDATE webhook_outbox SET attempts = ?, last_error = ? WHERE id = ?",
                       (MAX_ATTEMPTS, "no webhook address", item["id"]))
            db.commit()
            continue
        try:
            post(item["webhook_url"], item["webhook_secret"], item["kind"], f"lp-{item['id']}",
                 item["payload"].encode("utf-8"))
        except Exception as err:  # noqa: BLE001 - retried later, shown on /admin/notifications
            log.warning("Webhook %s (%s) failed: %s", item["id"], item["kind"], describe_error(err))
            db.execute("UPDATE webhook_outbox SET last_error = ?, claimed_at = ? WHERE id = ?",
                       (describe_error(err), time.time(), item["id"]))
        else:
            db.execute("UPDATE webhook_outbox SET sent_at = ?, last_error = NULL WHERE id = ?",
                       (utc_now(), item["id"]))
            delivered += 1
        db.commit()
    return delivered


def prune() -> int:
    """Delete delivered and given-up requests after KEEP_DAYS (they name participants)."""
    db = get_db()
    count = db.execute(
        "DELETE FROM webhook_outbox WHERE created_at < ? AND (sent_at IS NOT NULL OR attempts >= ?)",
        (utc_now(-24 * KEEP_DAYS), MAX_ATTEMPTS)).rowcount
    db.commit()
    return count
