# Development and operations

Technical details for people who run, extend or review the app. What it does and how to use it
is in the [README](README.md); custom themes are described in [THEMES.md](THEMES.md), and notes
for coding agents in [AGENTS.md](AGENTS.md).

## Contents

- [Docker](#docker)
- [API](#api)
- [Security](#security)
- [Tests](#tests)
- [Continuous integration](#continuous-integration)

## Docker

Everything Docker-related is in the [`docker/`](docker/) folder:

| File | Purpose |
|---|---|
| `docker-compose.yml` | Runs the app (gunicorn, 4 workers), the scheduler (`python -m lanparty.jobs`, for mail retries, reminders and expiry) and PostgreSQL 17 |
| `docker-compose.build.yml` | Override that builds the image from the checkout instead of pulling it |
| `.env.example` | Template for `.env` (passwords, time zone, port) |
| `Dockerfile`, `Dockerfile.dockerignore` | The image; built with the repository root as context |
| `requirements-docker.txt` | What the image installs: the app's requirements plus gunicorn |

You only need `docker-compose.yml` and `.env.example`, not the code: the image is pulled from
`ghcr.io/its-marvin/lan-party-seat-selection` (amd64 and arm64). Run the commands in the folder
that holds them (`docker/` in a checkout):

```bash
cd docker
cp .env.example .env      # set ADMIN_PASSWORD and POSTGRES_PASSWORD, check TIMEZONE
docker compose up -d
```

To build the image from a checkout instead, add the build override (still in `docker/`):
`docker compose -f docker-compose.yml -f docker-compose.build.yml up -d --build`. Without Compose:
`docker build -f docker/Dockerfile .` from the repository root.

The app is then at <http://127.0.0.1:8000>. Settings in `.env`:

| Variable | Default | Purpose |
|---|---|---|
| `LANPARTY_VERSION` | `latest` | Image tag: `latest` (the newest release), or a release such as `1.2.3`, `1.2` or `1`. |
| `ADMIN_PASSWORD` | *(required)* | Start admin password (at least 12 characters), used until you create the first admin account on `/admin/security`. |
| `POSTGRES_PASSWORD` | *(required)* | Password of the database user. The database is only reachable inside the compose network; its port is not published. |
| `TIMEZONE` | `UTC` | Time zone of the event dates. Containers run in UTC, so set this (e.g. `Europe/Berlin`). |
| `BIND_ADDRESS` / `PORT` | `127.0.0.1` / `8000` | Where the app listens on the host. The default only lets a reverse proxy on the same machine in; use `0.0.0.0` to serve the local network directly. |
| `TRUSTED_PROXIES` / `SESSION_COOKIE_SECURE` | `0` / `0` | Set both to `1` behind an HTTPS reverse proxy (see [Deployment notes](README.md#deployment-notes)). |
| `WEB_CONCURRENCY` | `4` | Number of gunicorn worker processes. |

Other variables from [Configuration](README.md#configuration) can be added to the `app` service's
`environment` in `docker-compose.yml` (the scheduler shares it). Mail is set up afterwards on
`/admin/mail`, not in `.env`; test it there or with
`docker compose exec app python -m lanparty.manage test-mail you@example.com`.

- **Data** lives in the `db-data` volume and survives `docker compose down` and image rebuilds
  (`docker compose down -v` deletes it). Back it up with
  `docker compose exec db pg_dump -U lanparty lanparty > backup.sql`.
- **Custom themes** go into `themes/<id>/` next to the compose file (`docker/themes/` in a
  checkout), which is mounted read-only as `THEMES_DIR`.
- **Layout templates** that admins save live in the `layout-templates` volume, mounted at
  `/data/layout-templates` (`LAYOUT_TEMPLATES_DIR`). It survives updates and `docker compose down`
  like `db-data`; it is the only writable path of the app container besides `/tmp`. To copy a
  template in or out: `docker compose cp app:/data/layout-templates/hall.json .` (or the other way
  round). Back it up with
  `docker run --rm -v lanparty_layout-templates:/t -v "$PWD":/b alpine tar czf /b/templates.tgz -C /t .`.
- **Coming from a checkout where the compose file was in the repository root:** move `.env` and
  `themes/` into `docker/` and run Compose from there. The project name is fixed (`lanparty`), so
  the `db-data` volume and its data carry over.
- **Updating:** `docker compose pull && docker compose up -d`. The schema is updated at startup.
  Pin `LANPARTY_VERSION` to a release to update only when you choose to.
- The containers run as an unprivileged user; the app has a health check on `/api/info`, the
  scheduler one on its last run (`python -m lanparty.jobs --check`). The compose
  file also makes its filesystem read-only (except a small `/tmp`), drops all Linux capabilities
  and sets `no-new-privileges`; the database container keeps only the capabilities its entrypoint
  needs.
- **Security updates** of the image come with releases (each release rebuilds it from the
  current base image). To check a running image yourself:
  `docker run --rm -v /var/run/docker.sock:/var/run/docker.sock aquasec/trivy image ghcr.io/its-marvin/lan-party-seat-selection:latest`.

## API

The public page `/` is `static/index.html` with its head filled in on the server
(`public_page_head()` in `lanparty/__init__.py`): `<title>`, `og:title`, `og:site_name`,
`og:type` and, when there is one, `description` / `og:description`. They name the active event,
else the next upcoming one (name only, no description: `/api/info` doesn't show that either);
a draft is never named. The texts are HTML-escaped; the page is sent with `Cache-Control: no-cache`.
The footer pages `/open-source` and `/imprint` are static (`open-source.html`, `imprint.html`,
both run `static/pages.js`) and load their content from `/api/open-source` and `/api/imprint`.

The icons are `static/favicon.svg`, `/favicon.ico` (16, 32 and 48 px PNGs in an ICO) and
`static/apple-touch-icon.png` (180 px); every HTML page links all three.

All endpoints are under `/api` and use JSON.

| Method | Path | Auth | Description |
|--------|------|------|-------------|
| GET    | `/info` | – | The active event's settings, plus `active`, `seat_count`, `registration_open` (never the code itself), `upcoming` (name, dates, location and opening date of each upcoming event) and `imprint` (whether the footer links the imprint) |
| GET    | `/imprint` | – | `{text}` of the imprint; 404 while it is switched off |
| GET    | `/open-source` | – | `{repository, license, components: [{name, package, license, use, url}]}` for the `/open-source` page (no version numbers) |
| GET    | `/seats` | – (token optional, marks `mine`) | `{layout, seats, names_visible}` of the active event (`layout` is `null` while none is active). Occupant names are only included for code holders (`X-Event-Code` header), participants and admins. |
| POST   | `/event-code` | – | `{code}` → checks the event code (rate-limited; 403 while no code is set) |
| POST   | `/register` | – | `{name, email, event_code}` → `{token, user, confirmation_required}` (rate-limited; with mail, `user.confirm_until` is the confirmation deadline) |
| GET    | `/me` | token | Current user and payment info (incl. `reserved_until`) |
| POST   | `/me/seat` | token | `{seat: "B3"}` → reserve or change seat; returns payment info |
| DELETE | `/me/seat` | token | Release your seat (only before payment is confirmed) |
| POST   | `/me/login-link` | token | → `{code, expires_at}`: a one-time login code |
| POST   | `/me/logout` | token | Invalidate this device's token |
| POST   | `/me/logout-others` | token | → `{devices, new_link_sent}`: invalidate all other tokens of this person, their unused login codes and their personal link (a new one is mailed) |
| POST   | `/me/confirmation` | token | Send the confirmation mail again (mail on; 3 per hour) |
| POST   | `/confirm` | – | `{code, login}` → `{user, payment, token}`: confirm the email address; `login: true` also returns a device token |
| POST   | `/access/preview` | – | `{code}` → `{user_id, name}` for a personal link |
| POST   | `/access` | – | `{code}` → `{token, user}`; personal links can be used again |
| POST   | `/login/preview` | – | `{code}` → `{user_id, name}`; doesn't use up the code |
| POST   | `/login` | – | `{code}` → `{token, user}`; uses up the code |
| POST   | `/admin/login` | – | `{name, password}` (rate-limited; `name` is required, 400 without it). With accounts, the name selects the account; one error message for a wrong name or password |
| POST   | `/admin/logout` | – | |
| POST   | `/admin/logout-all` | admin | End every admin session |
| GET    | `/admin/session` | – | `{admin: bool, actor}` |
| GET    | `/admin/audit` | admin | → `{entries, next_before, actions}`, newest first. `?limit=` 1–500 (default 200), `?before=<id>` continues with older entries (pass the previous `next_before`; `null` when nothing older is left), `?action=` one action, `?q=` text in actor, action or details (case-insensitive, at most 100 characters), `?security=1` only security-relevant entries. Each entry has `security: bool`; `actions` lists every action in the log. A filtered request reads at most 20,000 rows and may return fewer entries with a cursor to continue |
| POST   | `/admin/users/<id>/login-link` | admin | One-time login code for that person |
| GET    | `/admin/themes` | admin | Usable themes `{id, name, description, builtin}`, theme folders with `problems`, and `themes_dir` |
| GET    | `/admin/events` | admin | All events with `status` and participant counts, plus `active_id`, `default_id` and `timezone` |
| POST   | `/admin/events` | admin | `{copy_from: <id> \| null}` → a new draft event |
| DELETE | `/admin/events/<id>` | admin | Delete an event that isn't active, with its participants |
| GET    | `/admin/seats` | admin | Like `/seats`, for any event and always with names |
| GET    | `/admin/users` | admin | All registrations of the event, including emails |
| POST   | `/admin/users/<id>/paid` | admin | `{paid: true \| false}` |
| POST   | `/admin/users/<id>/move` | admin | `{seat: "C4" \| null}` |
| DELETE | `/admin/users/<id>` | admin | Remove the person |
| GET/PUT| `/admin/settings` | admin | Read or update the event's settings (partial updates allowed; `amount` in €, `payment_reminders` true/false); also returns `mail_enabled` and `scheduler_last_run` |
| POST   | `/admin/messages` | admin | `{audience: all \| open \| paid, subject, body}` → `{recipients}`; with `dry_run: true` only counts (mail on) |
| GET    | `/admin/overview` | admin | Summary for `/admin`: current event, mail status, number of security warnings, `audit: {count, security}` (entries of the last 24 hours), `notifications: {mail, webhook, blocked, failed}` (the acting admin's own: kinds per channel, kinds that can't be sent yet, given-up webhook requests; `null` in start mode) |
| GET/PUT| `/admin/config/<section>` | admin | App-wide settings of `general`, `imprint`, `mail` or `security`: `{fields: [{key, type, value, …}]}`; secrets only report `set`. `PUT` takes `{key: value}`; an empty secret keeps it, `<key>_clear: true` removes it |
| GET    | `/admin/mail/queue` | admin | Mail status and the mails that weren't sent yet |
| POST   | `/admin/mail/retry` | admin | Try given-up mails again |
| POST   | `/admin/mail/test` | admin | `{to}`: send a test mail now → `{ok, server_reply}` (the mail server's answer to the message, with its queue id); 502 with the server's error if it fails. Audited after the attempt as `mail.test_sent` (with `server_reply`) or `mail.test_failed` (with `error`) |
| GET    | `/admin/admins` | admin | Admin accounts (`id`, `name`, `created_at`, `created_by`, `last_login_at`, `current`) and `start_mode` |
| POST   | `/admin/admins` | admin | `{name, password, current}`: add an admin (your `current` password confirms it); the first one ends start mode and every session |
| DELETE | `/admin/admins/<id>` | admin | `{current}`: remove another admin and end their sessions |
| POST   | `/admin/password` | admin | `{current, new}`: change your own password; your other sessions end |
| GET    | `/admin/sessions` | admin | Admin sessions (`id`, `actor`, times, `current`) and where the password comes from |
| DELETE | `/admin/sessions/<id>` | admin | End one admin session |
| POST   | `/admin/participant-access` | admin | `{action: login_links \| personal_links \| devices, resend}` for `?event=`: void login links, replace personal links (and mail new ones), or log out every device → `{count, mailed}` |
| GET    | `/admin/security/checks` | admin | The security checks `[{id, level: ok \| info \| warn, text}]` |
| GET    | `/admin/notifications` | admin | Your own notification settings: `{account, admin_id, kinds, channels, prefs: {kind: {mail, webhook}}, email, webhook_url, webhook_secret, mail_ready, given_up, deliveries}` (`deliveries`: your last 20 webhook requests; `given_up` counts every given-up request of yours). In start mode only `{account: false, …}` |
| PUT    | `/admin/notifications/prefs` | admin (account) | `{prefs: {kind: {mail: bool, webhook: bool}}}`: which notifications go where; also stores your language for them |
| PUT    | `/admin/notifications/targets` | admin (account) | `{email, webhook_url, current}`: where they go (`""` = none). Needs your password; the webhook address is checked (see below). A new address gets a new signing secret; removing it drops what is still queued |
| POST   | `/admin/notifications/secret` | admin (account) | `{current}`: a new signing secret |
| POST   | `/admin/notifications/test` | admin (account) | `{channel: mail \| webhook}`: send a test now → `{ok, server_reply}`, 502 with the error (10 per hour). Audited as `notifications.test_sent` / `notifications.test_failed` |
| POST   | `/admin/notifications/retry` | admin (account) | Try your given-up webhook requests again → `{retried}` |
| GET/PUT| `/admin/layout` | admin | Read or replace the seat layout; `PUT` returns `{layout, moved}` |
| GET    | `/admin/layout-templates` | admin | Templates `[{id, name, description, problem, layout, groups, seats}]`, by name. Unusable files have a `problem` (and `layout: null`). The first call copies the examples into the folder (once) |
| POST   | `/admin/layout-templates` | admin | `{name, description?, overwrite?, replace?}`: save the **stored** layout of `?event=` as a template → `{id, replaced}`. The file name comes from `name`; 409 if it exists and `overwrite` isn't `true`. `replace: <id>` writes over that template instead (404 if there is none). 503 if the folder isn't writable |
| DELETE | `/admin/layout-templates/<id>` | admin | Delete a template (examples too) |
| POST   | `/admin/layout/template` | admin | `{template: id}`: replace the layout of `?event=` with a template → `{layout, moved}`. Only while the event is a draft or upcoming (409 otherwise), and never when it would remove an occupied seat (409) |

The event-specific admin endpoints (`/admin/users`, `/admin/seats`, `/admin/settings`,
`/admin/layout`, `/admin/layout/template`, `/admin/layout-templates` (POST), `/admin/messages`, `/admin/participant-access`) take `?event=<id>`. Without it they use the active event, otherwise the next
upcoming one, otherwise the newest. Changing participants or the layout of an archived event
returns 409.

Layout format:

```json
{
  "area": {"width": 24, "height": 12},
  "groups": [
    {"id": "g-a", "label": "A", "name": "", "x": 2, "y": 2,
     "tables": 8, "per_row": 4, "orientation": "horizontal"}
  ],
  "items": [
    {"id": "i-1", "type": "door", "label": "Main entrance", "x": 0, "y": 5, "w": 1, "h": 2}
  ]
}
```

`type` is one of `door`, `window`, `sleeping`, `food`, `other`. You can leave out `items`.

"token" means the `X-User-Token` header. "admin" means the `lp_admin` cookie set by `/admin/login`.
Request bodies must be sent as `Content-Type: application/json`. Other content types get a 415 error,
malformed JSON gets a 400 error, and requests over the size limit get a 413 error. When a rate limit
is hit, the response is a 429 error with a `Retry-After` header. When the database is unreachable or
a write waits too long for its lock, the response is a 503 error with a `Retry-After` header.

### Admin notifications and webhooks

`notifications.py` decides who gets what (`admin_users.notify_prefs`), `webhooks.py` checks the
addresses and delivers. Like mails, webhook requests are queued (`webhook_outbox`) in the
transaction of the change they report, sent right after it and retried by the scheduler (every 5
minutes, up to 6 attempts); they are deleted 7 days later. Each request is a `POST` with
`Content-Type: application/json` and these headers:

| Header | Value |
|---|---|
| `X-LanParty-Event` | the `type` below |
| `X-LanParty-Delivery` | `lp-<id>`, the same on every retry (skip duplicates with it) |
| `X-LanParty-Timestamp` | Unix time of this attempt |
| `X-LanParty-Signature` | `sha256=` + hex HMAC-SHA256 of `<timestamp>.<body>`, keyed with your secret |

```json
{
  "type": "seat.changed",
  "created_at": "2026-12-01T18:04:11Z",
  "text": "Winter LAN 2027: Mia switched from seat A1 to B4",
  "content": "Winter LAN 2027: Mia switched from seat A1 to B4",
  "event": {"id": 2, "name": "Winter LAN 2027", "registration_opens": "2026-12-01T18:00",
            "event_start": "2027-01-15T16:00", "event_end": "2027-01-17T12:00"},
  "participant": {"id": 17, "name": "Mia", "seat": "B4", "previous_seat": "A1", "paid": false}
}
```

`type` is `registration.confirmed`, `seat.selected`, `seat.changed` (`seat` is `null` when the
seat was given up), `registration.opened` (no `participant`) or `test`. `text` and `content` are
the same line in the admin's language, for Slack/Mattermost and Discord. The payload never has the
participant's email address. Only a 2xx answer counts as delivered; redirects are not followed.

Checking the signature (Python):

```python
import hashlib, hmac, time

def valid(secret: str, headers, body: bytes) -> bool:
    timestamp = headers["X-LanParty-Timestamp"]
    if abs(time.time() - int(timestamp)) > 300:      # refuse replays of old requests
        return False
    mac = hmac.new(secret.encode(), timestamp.encode() + b"." + body, hashlib.sha256).hexdigest()
    return hmac.compare_digest("sha256=" + mac, headers["X-LanParty-Signature"])
```

"Registration opened" is noticed by the scheduler and by `/api` requests: the event's
`_opened_notified` setting remembers the `registration_opens` value that was announced, so each
opening date is announced once, and only within 24 hours of it (a date far in the past, or an
upgraded database, stays quiet). A fresh database's first event counts as announced.

## Security

What the app protects against, and how:

| Threat | Protection |
|--------|------------|
| Guessing admin passwords | At most 5 failed logins per IP and 50 overall per 15 minutes (adjustable on `/admin/security`). While locked, even the right password is refused. Passwords under 12 characters are rejected. Each admin has an account with a scrypt-hashed password; a wrong name and a wrong password take as long and get the same answer. Adding or removing admins and changing a password need the current password (failures count as failed logins), so a stolen session alone can't take over the admin area. |
| Stolen or forged admin cookies | Sessions are stored in the database, behind a random `HttpOnly`, `SameSite=Strict` cookie with `Path=/api`. They end after 60 minutes of inactivity or 12 hours at most, on logout, with *Log out everywhere* or *End session* on `/admin/security`, or when that admin's password changes or the account is removed. |
| Admin actions nobody can trace (e.g. a changed PayPal address) | The audit log records the admin's name for each action. |
| One person reserving every seat | Registrations limited per IP, at most 4 unpaid reservations per IP, unpaid reservations expire. Registration requires the event code. |
| Dodging per-IP limits with IPv6 | Every IPv6 user can choose among the 2^64 addresses of their `/64` network, so IPv6 clients are counted per `/64`. IPv4-mapped addresses count as the IPv4 address. |
| A lost phone that is still logged in | *Log out other devices* invalidates every other device token and unused login link of that person; admins can also remove the person. |
| Strangers seeing who attends | The seat plan shows names only to code holders, participants and admins. Guessing the code is rate-limited. Without a code (the default), nobody but participants and admins sees names. |
| Login tokens leaking via URLs or logs | Login, confirmation and personal links carry their code in the URL fragment (`#login=…`, `#confirm=…`, `#access=…`), which browsers never send to the server. Tokens and codes are stored only as SHA-256 hashes. Personal links end with the event, and participants or admins can replace them. |
| Being tricked into using someone else's account | A login link asks before replacing an existing login. |
| XSS / clickjacking | All user text, including the imprint (plain text, never HTML), is inserted with `textContent`; the event name and description in the public page's head are HTML-escaped on the server. Strict CSP (`default-src 'self'`, no inline scripts, `object-src`/`base-uri 'none'`), `X-Frame-Options: DENY`. |
| CSRF | The admin cookie is `SameSite=Strict`, and the API only accepts `application/json` bodies. Participant requests use a custom header. |
| Oversized or malicious requests | 256 KB size limit. `NaN`/`Infinity`, deeply nested JSON, NUL characters and lone UTF-16 surrogates are rejected with a 400 error. |
| Email addresses that rewrite a mail link (`a@b.de?cc=…`) | Addresses with `?`, `#`, `%`, `<`, `>` or quotes are refused at registration, and the admin page escapes mail links. |
| Vulnerable or tampered dependencies | Dependabot proposes weekly updates for Python packages, base images and GitHub Actions. CI runs `pip-audit` on every push and weekly. Actions are pinned to commit SHAs and the Python base image to a digest. |
| Mails as an attack vector | Mail subjects are reduced to one line (no header injection); all text, including admin messages, is HTML-escaped; theme colours are only taken over when they are plain values. Confirmation mails need the event code to register and are rate-limited like registrations, resending to 3 an hour. Messages only go to confirmed addresses. |
| Mail server credentials | The SMTP password is write-only in the admin area (never sent back) and never logged; changes are audited as "(changed)". |
| Webhooks used to reach the server's own network (SSRF) | Only `https://` addresses without user info. The host must resolve to public addresses only (no loopback, private, link-local, shared, reserved, IPv6 site-local or multicast ranges, also not as IPv4-mapped IPv6 or NAT64; `is_global` alone isn't enough); this is checked when the address is saved and again before every request, and the connection goes to exactly the checked address, so a changing DNS answer can't redirect it. No redirects, no proxies from the environment, verified certificates, 10 s timeout, at most 512 bytes of the answer are read. Setting a webhook or notification address needs the admin's current password, and the audit log names only the webhook's host (its path may be a token). |
| Webhook requests forged by others | Every request is signed with HMAC-SHA256 and a timestamp (see [above](#admin-notifications-and-webhooks)); a new address gets a new secret. |
| Caching of personal data | `Cache-Control: no-store` on all API responses. |
| SQL injection | Only parameterised queries. |
| Path traversal through layout templates | Template ids must match `[a-z0-9][a-z0-9_-]{0,39}`; file names are derived from the name (`slug()`), never taken from the request. Files over 256 KB are not read, files with NUL characters or lone surrogates anywhere are refused (like request bodies), and every layout is validated like one saved in the editor. Writes go to a temporary file that is renamed, under the global write lock. |

The rate-limit tables store keyed hashes of IP addresses, not the addresses themselves. The
audit log keeps only the network of admin login attempts and event-code lockouts (IPv4 `/24`,
IPv6 `/48`): enough to see where an attack comes from, without storing addresses. Entries
written by older versions with full IPs are shortened the same way at startup.

Known limitations:
- The app never checks that an email address is real. Someone can register with another
  person's address (an admin can remove that registration), and the "already registered" message
  reveals whether an address is in use (rate-limited).
- The per-IP limits are best-effort: a determined attacker with many IP addresses (or several
  IPv6 networks) can still reserve several seats. Those seats are released when the reservation
  time runs out, and the admin sees all reservations. The event code is 4 to 6 characters; use
  6 for events you announce publicly.
- Admin accounts have no second factor. The overall limit on failed
  admin logins means that someone with many IP addresses can lock the admins out for 15 minutes.
- Participant device tokens stay valid until the participant logs out, is removed, or the event
  ends (tokens only work for the active event).
- Webhooks can't reach servers in the local network, even when that is what you want (for example
  a Home Assistant on the LAN). Use a public relay, or a mail notification instead.
- The names of participants are visible to everyone who has the event code. Mention this in your
  event's privacy notice.

## Tests

```bash
.venv/bin/pytest
```

The tests use Flask's test client with a separate SQLite database for each test. To run them
against PostgreSQL, point `LANPARTY_TEST_DATABASE_URL` at an empty database. Each test then gets
its own schema, and the tests that migrate old SQLite files are skipped:

```bash
docker run -d --rm --name lanparty-pg-test -e POSTGRES_PASSWORD=test -p 127.0.0.1:55432:5432 postgres:17-alpine
LANPARTY_TEST_DATABASE_URL=postgresql://postgres:test@127.0.0.1:55432/postgres .venv/bin/pytest
```

They cover registration, seat selection and conflicts, payment confirmation, moving and removing people,
settings validation and admin access control (`tests/test_app.py`). `tests/test_layout.py` covers
the layout: geometry, validation (overlaps, bounds, labels, limits), protection of occupied seats,
and renumbering when a group is renamed. `tests/test_security.py` covers the protections:
rate limits, session expiry and revocation, rejection of forged cookies, reservation expiry,
one-time login links, input hardening, the audit log, and migration of databases from older versions.
`tests/test_event_code.py` covers hiding names, the registration check and the limits on code guessing.
`tests/test_layout_templates.py` covers templates: copying the examples once, saving, replacing
and deleting, loading only before registration opens, occupied seats, broken files and odd ids.
`tests/test_footer_pages.py` covers the footer, the open-source list (every installed dependency
must be in `lanparty/opensource.py`) and the imprint settings.
`tests/test_page_meta.py` covers the favicon and the public page's title and link-preview tags
(escaping, upcoming and draft events, language).
`tests/test_mail_outcome.py` covers what a test mail reports (the server's answer, the audit of
the outcome) and the payment mail for someone without a seat.
`tests/test_audit_page.py` covers the audit log page: paging without gaps, search, action and
security filters (the same on SQLite and PostgreSQL), the bounded scan, strict query parameters
and the overview count.
`tests/test_notifications.py` covers admin notifications: preferences per admin, which actions
are reported (and that admins' own aren't), the payload, signature, retries, the
registration-opened check, and the webhook address checks (private addresses, DNS answers that
change before a request, connecting to the checked address). Tests set `WEBHOOK_BACKEND=memory`,
which keeps webhook requests in `app.extensions["sent_webhooks"]` (`app.extensions["webhook_status"]`
sets the answer) instead of sending them.
`tests/test_owasp.py` covers the fixes from the OWASP Top 10 review: limits per IPv6 network, the
audit log's privacy and retention, participant logout, input checks, 503 responses, and the
supply-chain and container settings.

## Continuous integration

GitHub Actions run the tests on every push, on SQLite (Python 3.11 and 3.13) and on PostgreSQL 17
(`.github/workflows/tests.yml`). The same workflow audits the image's Python dependencies
(`docker/requirements-docker.txt`) with `pip-audit`, and runs weekly as well so new vulnerabilities show up
without a push. Dependabot (`.github/dependabot.yml`) opens weekly update PRs for Python
packages, the base image, the PostgreSQL image (no major upgrades) and the actions, which are
pinned to commit SHAs. `.github/workflows/docker.yml` builds the image for pull requests
without publishing it.

A new image is published only when a **GitHub release** is published, and only if its tag points to
a commit on `main`. The workflow runs the tests first. A release `v1.2.3` publishes `:1.2.3`.
Then, one run at a time, all alias tags are brought up to date: every `:X.Y` and `:X` points at
the newest stable release in its line, and `:latest` at the release GitHub marks as latest. A fix
for an older version line (`v1.1.5` after `v1.2.0`) or several releases published at once can't
move an alias backwards or leave one stale. A pre-release publishes only its own tag. Release tags must be
semantic versions (`v1.2.3`). Pushes to `main` publish
nothing.
