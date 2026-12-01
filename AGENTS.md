# AGENTS.md – notes for coding agents

Handover notes for agents continuing work on this repo. `README.md` covers what the app does for
users and admins, `DEVELOPMENT.md` the API, security model, tests, Docker and CI. This file covers
how the code fits together and which rules must not break. It also records how the owner likes to
work and what was decided along the way.

## What this is

A web app for LAN-party seat registration (GitHub: `its-Marvin/lan-party-seat-selection`).
Participants register with name and email, unlock names on the seat plan with an **event
code**, and pick a seat. A popup then asks them to pay the fee to a PayPal address. Admins
confirm payments, move and remove people, edit the seat layout, and configure the event,
payment and access settings.

Requirements from the owner: **no Java**, tests and README required.

## Stack and commands

- Python 3.11+ (dev machine: 3.14), Flask 3.1, plain HTML/CSS/JS with no build step and no
  framework. pytest for tests.
- Database: SQLite through stdlib `sqlite3` (default, dev and tests) **or** PostgreSQL through
  psycopg 3 when `DATABASE_URL` is set (Docker deployment). Same queries for both, see below.
  A `DATABASE` passed in `create_app(config)` without `DATABASE_URL` clears an inherited
  `DATABASE_URL`, so tests can never write to a real database from the shell environment.
- Docker: everything lives in `docker/`, nothing Docker-related in the root (a test checks this).
  `docker/Dockerfile` (python:3.13-slim, gunicorn 27 with `--no-control-socket`, non-root) is built
  with the **repository root as context** (`docker build -f docker/Dockerfile .`); its ignore file is
  `docker/Dockerfile.dockerignore` (BuildKit reads `<Dockerfile>.dockerignore`; patterns are relative
  to the root, so use `**/` for nested files). `docker/docker-compose.yml` (pulls
  `ghcr.io/its-marvin/lan-party-seat-selection:${LANPARTY_VERSION}` + postgres:17-alpine, secrets from
  `docker/.env`, see `docker/.env.example`, custom themes in `docker/themes/`, saved layout templates
  in the named volume `layout-templates` at `/data/layout-templates`, the app container's only
  writable path besides `/tmp`) is run from inside `docker/`. `docker/docker-compose.build.yml` is the override that builds from the checkout instead
  (`context: ..`).
- CI: `.github/workflows/tests.yml` (every branch push; SQLite on 3.11/3.13 and Postgres 17) and
  `docker.yml` (PRs: build only; a **published release** whose tag is on `main`: checks that,
  calls tests.yml, then pushes a multi-arch image `:X.Y.Z` to GHCR. A separate `aliases` job in
  the global `docker-aliases` concurrency group runs `.github/scripts/update-image-aliases.sh`:
  every `:X`/`:X.Y` = newest stable release in that line, `:latest` = GitHub's
  `releases/latest`. Each run reconciles **all** lines from the full release list, because GitHub
  cancels older *pending* jobs in a concurrency group even with `cancel-in-progress: false`. `tests/test_ci.py` runs the script with stub
  `gh`/`docker`.
  The owner wants images published **only on releases**, never on pushes to main. Keep actions
  on their Node 24 majors (Node 20 actions trigger deprecation warnings). Lint workflows with
  `docker run --rm -v "$PWD:/repo" -w /repo rhysd/actionlint:latest`. The repo is public; after
  the first publish, check that the GHCR package is public too (new packages can start private).
- Supply chain: actions are pinned to **commit SHAs** with a `# vX.Y.Z` comment, and the Python
  base image to a digest; Dependabot (`.github/dependabot.yml`) updates both, plus pip and the
  compose Postgres image (no majors; pip watches `/` and `/docker`, docker and compose `/docker`). `tests/test_owasp.py` fails on an unpinned `uses:`. To add an
  action, look up the release commit (`gh api repos/<o>/<r>/git/ref/tags/<tag>`). The image installs
  `docker/requirements-docker.txt` (`-r ../requirements.txt` + gunicorn), which the `audit` job
  checks with `pip-audit`.
- The venv is at `.venv`. There is no system pip, and Node is not installed.

```bash
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/pytest -q                                   # ~700 tests, ~30 s
# the same suite on PostgreSQL (~30 s; a schema per test, sqlite_only tests skipped):
docker run -d --rm --name lanparty-pg-test -e POSTGRES_PASSWORD=test -p 127.0.0.1:55432:5432 postgres:17-alpine
LANPARTY_TEST_DATABASE_URL=postgresql://postgres:test@127.0.0.1:55432/postgres .venv/bin/pytest -q
ADMIN_PASSWORD='at-least-12-chars' .venv/bin/python -m lanparty   # dev server (HOST/PORT env)
```

- `.vscode/launch.json` has three configurations. "LAN Party: Server starten" (127.0.0.1 only)
  uses `instance/dev.sqlite3` with `ADMIN_PASSWORD=admin` and `ALLOW_WEAK_ADMIN_PASSWORD=1`.
  "Server im lokalen Netz" listens on 0.0.0.0 for phone tests: it must use its own throwaway DB
  (`instance/lan-test.sqlite3`) and a prompted password (`${input:…}`), never the real data or
  a known password (`tests/test_review_pr2.py` checks this). Plus "LAN Party: Tests (pytest)".
- `instance/dev.sqlite3` holds **real personal data** (it is gitignored). Never commit it,
  print its contents, or send them anywhere. Test against a copy or a fresh temp DB.

## Code map

| Path | Role |
|---|---|
| `lanparty/__init__.py` | `create_app(config)`: reads config from env, adds security headers (strict CSP), JSON error handlers for `/api`, routes `/open-source`, `/imprint`, `/` (`public_page_head()`: event name in `<title>`, `og:*` tags, heading; reads the event in one `read_snapshot()`), `/admin`, `/favicon.ico` |
| `lanparty/api.py` | Blueprint `/api`: participant, login-link, event-code and admin endpoints; `assign_seat()`; reservation expiry in `before_request` |
| `lanparty/db.py` | `SCHEMA` (SQLite) and `PG_SCHEMA`, `SqliteConnection` / `PgConnection` (sqlite3-style adapter over psycopg), `get_db()`, `write_transaction()`, `read_snapshot()`, `utc_now()`, `IntegrityError`, `has_unstorable_text()` (NUL / lone surrogates; used by `json_body()` and for template files), `_migrate()` |
| `lanparty/events.py` | Events and their status from dates (`local_now()` in `TIMEZONE`), `active_id()` (cached in `g`), `default_admin_id()`, overlap check, `create()`/`delete()` (no commit) |
| `lanparty/settings.py` | Per-event settings: `DEFAULTS`, `load(event_id)`, `validate_update(data, event_id)`, `save(values, event_id)` (does **not** commit) |
| `lanparty/layout.py` | Seat layout model: validation, `seat_ids`, `plan_seat_moves`, `load(event_id)`, `save(layout, moves, event_id)` (no commit) |
| `lanparty/security.py` | IP hashing (peppered), rate limits `consume()`/`release()`, audit log (`audit_page()` with cursor and filters, `is_security_relevant()`, `audit_summary()`), server-side admin sessions, admin accounts (`admin_users`, scrypt; `authenticate_admin()`, `check_session_password()`, `session_still_valid()`, `session_tag()`), start mode with `ADMIN_PASSWORD` while no account exists |
| `lanparty/appsettings.py` | App-wide settings edited on `/admin/settings`, `/admin/mail`, `/admin/security`: `FIELDS` (section, type, env default), `value(key)`, `config_value(CONFIG_KEY)`, `validate_update()`, `save()` (no commit). Stored as `cfg.<key>` in `settings`; unset = `app.config` (env) default |
| `lanparty/admin_api.py` | Endpoints of the admin areas (config sections, overview, mail queue/test/retry, admin accounts and own password, sessions, participant access, security checks, own notifications `/admin/notifications/*`); adds routes to the `/api` blueprint |
| `lanparty/mail.py` | Mail core: `enabled()`/`problems()`, `Mail` blocks → text + HTML in the event theme's light tokens (`palette()`), outbox `enqueue()` / `enqueue_to()` (inside the write transaction; the latter for admin notifications, no user), `deliver_pending()` (claims rows; skips test mails), `send_test()` → `(error, reply)`, `flush_soon()` (background thread that also delivers webhooks; runs when mail is on or a webhook was queued in this request; synchronous under TESTING), `transmit()` (SMTP, or `MAIL_BACKEND` console/memory; returns the server's answer to DATA via `_send_with_reply()`) |
| `lanparty/notifications.py` | Admin notifications: `KINDS` (registration_confirmed, seat_selected, seat_changed, registration_opened), `CHANNELS` (mail, webhook), `prefs_of()` / `validate_prefs()` (`admin_users.notify_prefs` JSON), `dispatch()` (inside the write transaction), `seat_changed()`, `registration_confirmed()`, `check_registration_opened()` (marker `_opened_notified` in `event_settings`), texts in the admin's `notify_lang` |
| `lanparty/webhooks.py` | Webhook delivery: `check_url()` (https, no userinfo/fragment, no private literals), `resolve()` (public addresses only), `post()` (re-resolves, connects to the checked IP via `_PinnedHTTPSConnection`, HMAC signature, no redirects), outbox `enqueue()` / `deliver_pending()` / `prune()`; `WEBHOOK_BACKEND=memory` for tests |
| `lanparty/notify.py` | The wording of each mail (`tr_in(lang, …)`, participant's `users.lang`): confirmation, payment request/reminder/confirmed, new personal link, admin message, test mail |
| `lanparty/jobs.py` | Scheduler `python -m lanparty.jobs [--once] [--check]`: expiry, reminders, mail retries, pruning, heartbeat (`_jobs_last_run`) |
| `lanparty/opensource.py` | `COMPONENTS` for the `/open-source` page (name, PyPI `package`, SPDX license, `use`, url), `REPOSITORY`; no versions |
| `lanparty/manage.py` | `python -m lanparty.manage reset-admin-password \| test-mail ADDRESS` |
| `lanparty/static/common.js` | `api()`, token and event-code storage, `el()`, `showMessage`, `buildArea()` (shared seat-map renderer, optional `view` crop), `contentBounds()` |
| `lanparty/static/app.js` | Public page: access cards, seat map (fit and crop on phones), payment dialog, login links, 15 s polling |
| `lanparty/static/admin-events.js` | `/admin/events`: session, event switcher, participants table, messages, event settings, unsaved-work handling |
| `lanparty/static/admin-common.js` | Shared by `/admin`, `/admin/settings`, `/admin/mail`, `/admin/security`, `/admin/notifications`, `/admin/audit`: `AdminShell` (login card, keeps form edits across re-login; optional `onLogout` hook), `configForm()` (renders appsettings fields; label keys in `CONFIG_TEXT`) |
| `lanparty/static/admin-{overview,settings,mail,security,notifications,audit}.js` | One script per admin area |
| `lanparty/static/layout-editor.js` | Drag-and-drop layout editor (`window.LayoutEditor`) |
| `lanparty/i18n.py` | Server translations: `tr(template, **params)` (English template = key into `lanparty/locales/<lang>.json`), `tr_in(lang, template, …)` for mails, `N_()` marks constants; language from `X-Lang`, else `Accept-Language` |
| `lanparty/static/i18n.js` | Browser translations: `t(key, params)`, `tNodes()` (placeholders as DOM nodes), plural via `key.one/.other`, applies `data-i18n*` attributes on DOMContentLoaded; language switch reloads the page |
| `lanparty/static/locales/*.js` | Browser catalogs (one per language in `LANGUAGES`), plain JSON inside `I18N.add(...)`; server catalogs in `lanparty/locales/<lang>.json` |
| `lanparty/static/pages.js` | The footer pages `/open-source` and `/imprint` (`open-source.html`, `imprint.html`) and their footer's imprint link |
| `lanparty/static/theme.js` | Auto/Light/Dark colour mode → `data-mode` on `<html>`, `?theme=<id>` preview; loaded **without defer** in `<head>` |
| `lanparty/themes.py` | Theme discovery (built-in `lanparty/themes/<id>/`, custom `THEMES_DIR`), validation (both `data-mode` blocks required), `get()` |
| `lanparty/layout_templates.py` | Seat layout templates in `LAYOUT_TEMPLATES_DIR`: `ensure_examples()` (copies the examples once, marker `.examples-copied`, under the write lock: endpoints call it **before** their own `write_transaction()`), `discover()` (unusable files listed with `problem`), `get(id)`, `slug(name)`, `validate_new()`, `save(…, replace)` / `delete()` (call inside `write_transaction()`) |
| `lanparty/layout_templates/` | The three examples `small-lan` (16 seats), `community-hall` (48), `large-hall` (120), with `name`/`description` per language; only the source for `ensure_examples()` |
| `lanparty/static/layout-templates.js` | Template panel in the layout card (`window.LayoutTemplates`: list, preview via `buildArea`, load/save/delete) |
| `lanparty/static/favicon.svg`, `favicon.ico`, `apple-touch-icon.png` | Icons (the PNG/ICO are rendered from the SVG; the touch icon without rounded corners, iOS rounds them) |
| `lanparty/themes/` | Built-in themes `default` (empty overrides) and `retro`; `THEMES.md` is the guide for theme authors |
| `tests/` | `test_mail.py` (mail flows, admin areas, scheduler; mails land in `app.extensions["sent_mail"]`), `test_owasp.py` (regressions from the OWASP Top 10 review), `conftest.py` (autouse `frozen_event_clock`: tests run at 2026-06-01 12:00), `helpers.py` (`EVENT_CODE`, `set_event_code`, `set_event_setting`), `test_app`, `test_events`, `test_layout`, `test_security`, `test_event_code`, `test_review_fixes`, `test_review_round2`, `test_themes`, `test_i18n`, `test_database` (adapter, schema parity, portable SQL, Docker files), `test_admins` (accounts, start mode, races), `test_review_pr2`…`test_review_pr4_round2`, `test_review_pr14` (regression tests per Copilot review), `test_layout_templates`, `test_page_meta` (favicon, public page head), `test_footer_pages` (footer, open-source list, imprint), `test_audit_page` (audit log paging, filters, parameters), `test_mail_outcome` (test mail answer and audit, paid without seat), `test_notifications` (admin notifications, webhook SSRF checks, signature, retries, registration opened) |

## Rules that must not break

### Data and concurrency
- **SQL must run on SQLite and PostgreSQL.** Write it SQLite-style (`?` placeholders;
  `PgConnection` translates them) but portable: timestamps come from `utc_now(hours)` as a
  parameter (no `datetime('now')`), `ON CONFLICT DO NOTHING` (no `INSERT OR IGNORE`; after an
  `INSERT … SELECT` SQLite needs `WHERE true`), `db.insert(sql)` for new ids (no `lastrowid`),
  `db.rowid` for `rate_events`, `CASE WHEN ? = 1` (Postgres wants booleans there), catch
  `db.IntegrityError`. `test_database.py::test_app_sql_is_portable` checks the obvious cases;
  run the suite on Postgres after SQL changes.
- Postgres text columns use `COLLATE "C"`, so timestamp text compares and `ORDER BY` match SQLite.
  Use `DOUBLE PRECISION`, never `REAL` (float4).
- `PgConnection` mimics `sqlite3`: autocommit, and a write statement outside a transaction opens
  one **and takes the global advisory lock** until `commit()`. `write_transaction()` = `BEGIN` +
  `pg_advisory_xact_lock`; `read_snapshot()` = `REPEATABLE READ` (a concurrent writer is not
  blocked but stays invisible). In Postgres, an error aborts the transaction: don't keep using it
  after a failed statement.
- The app runs with **several workers on one database**. Any read-modify-write must run
  inside `db.write_transaction()`. Code inside it must not call `commit()` (`settings.save` and
  `layout.save` deliberately don't).
- `security.ip_hash()` can write (it creates the pepper on first use). Call it **before**
  opening a write transaction.
- Reads that must agree with each other (for example layout plus occupants in `/api/seats`) go
  in `db.read_snapshot()`. Do anything that writes, such as rate limits or admin session
  refresh, after it.
- Rate limits are keyed by `security.ip_hash()`, which hashes `client_network()`: the IPv4
  address or the **IPv6 /64** (one subscriber can use any address in it). Never key a limit
  on the raw `client_ip()`.
- Rate limits use `security.consume()`, which checks and records atomically. Call
  `release(event_id)` on success where attempts should only count failures (admin login,
  event code).
- Schema changes go in `SCHEMA`, `PG_SCHEMA` **and** `_migrate()` (`db.columns()` works for both;
  `test_sqlite_and_postgres_schemas_have_the_same_columns` checks parity). `_migrate()` takes the
  write lock **before** inspecting columns (Postgres also creates its tables under it). Old DBs
  must keep working (tests cover this). The legacy SQLite rebuild steps never run on Postgres.

### Events
- Per-event data lives in `event_settings(event_id, key, value)` (settings **and** the layout under
  key `layout`). The global `settings` table only holds app-wide values such as the IP pepper.
- `users.event_id`: email and seat are unique **per event** (`UNIQUE(event_id, …)`). Every query on
  `users` must filter by event. Participants, tokens and login codes only count for the **active**
  event (`current_user()`, `lookup_login_code()`).
- The status comes from the dates; there is no stored "active" flag: draft (no `registration_opens`),
  upcoming, active, archived (`now >= event_end`). Registration windows `[registration_opens,
  event_end)` must not overlap (checked in `settings.validate_update` inside the write transaction).
- Anything that depends on the status and then writes (seat changes, registration, payments,
  layout saves) re-reads it **inside** `write_transaction()` via `ev.status(cfg.load(id))`. Don't
  rely on the per-request cache there.
- Archived events: participants and layout are read-only (409); settings stay editable so a wrong
  end date can be fixed; removing people is allowed (data deletion).
- Admin endpoints take `?event=<id>` (`admin_event_id()`); the admin UI always sends it.
- Admin UI: the settings form and the layout draft are bound to the event they were loaded from
  (`settingsEventId`, `LayoutEditor.eventId()`), and saves go there, never to `currentEvent`.
  While another event loads, the form and layout saving are locked; a failed load keeps them
  locked. An event deleted elsewhere triggers a normal (unsaved-work-aware) switch, once.
- Background polls send `X-Background: 1` (`api(…, {background: true})`); `admin_required` and
  `/admin/session` then don't refresh the session, so the idle timeout still works with an open
  tab. `AdminShell` polls `/admin/session` that way every 30 s and hides the admin data when the
  session is gone (form edits stay).
- Migration: an old single-event DB becomes event 1 with `registration_opens` = migration time.
  The `users` table is rebuilt (with `PRAGMA foreign_keys = OFF` around the transaction).

### Seats and layout
- Seat id = group label + number (`A1`…). Table `t` holds seats `2t+1` and `2t+2`.
- Seat identity across layout edits is resolved through the **original group id**, not the
  label (`plan_seat_moves`, mirrored in `layout-editor.js` `seatTargets()`). Renames use a
  two-pass rename with a `~` temp prefix. A layout save that would drop occupied seats returns 409.
- Area items (door, window, sleeping, food, other) may overlap each other but not groups.
- Layout templates: loading one (`POST /admin/layout/template`) is allowed only while the event is
  `draft` or `upcoming`, re-checked **inside** `write_transaction()`, and goes through
  `api.store_layout()` like a normal layout save (409 when occupied seats would be lost; seats map
  through the group ids, so a template reusing `g-a`/`g-b` keeps people seated). Saving takes the
  event's **stored** layout, never a draft from the request. Template file writes happen under the
  write lock (it serialises the workers; `os.replace` from a temp file). File names come only from
  `slug(name)` (or `replace`, an existing id) and ids must match `TEMPLATE_ID_RE`; files with an
  unusable name get the id `invalid:<file>` so list ids stay unique. Template files get the same text checks as request bodies (`has_unstorable_text`).
  The examples are **not**
  special: the owner wants admins to change and delete them. They are copied into the folder once
  (marker file, re-checked under the write lock), never overwritten, and a deleted example doesn't
  come back. Anything that reads an event's layout or settings to write under the lock first calls
  `api.require_event_exists()` there (`store_layout()` does): `lay.load()` of a deleted event
  returns the default layout. The template form follows the editor's save lock too. In the UI,
  loading uses the editor's save lock (`LayoutEditor.applyTemplate`) and holds it until the reload has
  finished, so event switches and other saves wait for it.
- Unpaid reservations expire after `reservation_hours` (default 48; 0 = never). The window
  counts from the **first** pick and is not reset by switching seats.
- Participants may switch seats **even after paying** (the payment moves with them; this is
  audited as `user.seat_switched`). Only an admin can release a **paid** seat, because that
  means a refund. The per-IP pending limit only counts new unpaid reservations.
- Confirming a payment stores `paid_amount_cents`. "Received" in the admin view sums those
  amounts, not the current fee. Confirming or revoking again when nothing changes is a no-op.

### Access and security
- **Secure by default:** with no event code set, registration is closed (403) and names are
  hidden. With a code (`[A-Z0-9]{4,6}`, normalised to uppercase), names show only to code
  holders (`X-Event-Code` header), participants and admins. Wrong codes are rate-limited on
  every endpoint. `/api/info` never contains the code.
- Admins must give a name at login (400 otherwise, checked before the rate limit so it costs no
  attempt); it is the `actor` in the audit log. There is no `"admin"` fallback.
- Admin auth uses a server-side session (`lp_admin` cookie: HttpOnly, SameSite=Strict,
  Path=/api) with 60 min idle and 12 h max. Each session row stores `admin_id` and a tag derived from
  that admin's password hash (`session_tag()`): a password change ends only that admin's sessions, a
  removed account ends them all, and start-mode sessions (`admin_id` NULL, `ADMIN_PASSWORD`) end as
  soon as the first account exists.
- Admin accounts: start mode (no `admin_users` rows) accepts `ADMIN_PASSWORD` with any name; after
  the first account only accounts work. Names are unique by `casefold()` (`name_key`). Adding or
  removing admins and changing a password re-check the acting admin's password
  (`_reauthenticate`, counted in `admin_login_fail`). Nobody removes their own account.
- Password checks (scrypt) run **before** the write lock, so whatever follows must re-check
  under the lock that the verified credential is still current: `authenticate_admin()` and
  `check_session_password()` return the verified credential's tag; `create_admin_session()` /
  `insert_admin_session()` issue a session only while it matches `session_tag()`, and account
  changes call `_still_authorized(verified)` inside their `write_transaction()` (401 otherwise).
  The first account is decided under the lock and ends only start-mode sessions. Hash new
  passwords (`hash_password()`) before taking the lock.
  `manage reset-admin-password` deletes all accounts and sessions.
  Passwords under 12 characters are refused unless `ALLOW_WEAK_ADMIN_PASSWORD=1` or TESTING.
- Participants use device tokens (`user_tokens`, stored hashed). `/api/me/logout` deletes this
  device's token; `/api/me/logout-others` deletes the others and the person's login codes.
  Revoke only through `revoke_tokens()`: it also replaces the legacy `users.token_hash` copy.
  The startup backfill from that column runs **once** (`_legacy_tokens_copied` in `settings`),
  or revoked tokens would come back. Redeeming a code + issuing the token, re-checking the
  token + creating a link, and logging out others each run in one `write_transaction()`. One-time login links are
  `/#login=<code>`, kept in the URL fragment so they stay out of server logs. They are valid
  for `LOGIN_CODE_HOURS` (default **168 h = 7 days**, the owner wants at least a week).
- Strict JSON parsing (rejects NaN/Infinity, overflowing numbers, and NUL characters or lone
  surrogates anywhere, which the databases can't store), 256 KB body limit,
  `Cache-Control: no-store` on `/api`, `TRUSTED_PROXIES` for ProxyFix.
- The audit log never gets full IPs: use `security.anonymized_ip()` (IPv4 /24, IPv6 /48).
  `prune_audit_log()` deletes entries older than `AUDIT_LOG_RETENTION_DAYS` (on admin login and
  when the log is read).
- Audit everything an admin would want to trace (`security.audit`). Inside a write transaction
  use `security.record_audit()` (no commit), so the entry describes exactly the change made under
  that lock; `assign_seat()` audits seat moves and paid switches that way.
- Which entries count as security-relevant is decided only on the server
  (`security.is_security_relevant()`, entries carry `security`); the audit page and the overview
  count use that flag. A new sensitive action goes into `SECURITY_ACTIONS`. Audit search runs in
  Python (`casefold()`), not in SQL, so it behaves the same on SQLite and PostgreSQL and the text
  is never part of a query; a filtered request reads at most `AUDIT_SCAN_MAX` rows and hands back
  a `next_before` cursor. Query-string text that reaches SQL gets `has_unstorable_text()` like
  JSON bodies (PostgreSQL refuses NUL). In `admin-audit.js` a cursor carries the filters that
  produced it, and any filter edit or reload drops it at once (`invalidate()`).
- Numbers from query strings or JSON text: check `isascii()` as well as `isdigit()` and bound
  the length (`"²".isdigit()` is true, but `int("²")` raises).

### Mail and app-wide settings
- Mail is optional; every mail feature must degrade to the old behaviour when `mail.enabled()` is
  false. Mail config lives **only** in the admin area (`appsettings`), never in env (except the
  development `MAIL_BACKEND=console`; tests use `memory`).
- Queue mails with the `notify.*` functions **inside** the write transaction of the change they
  report, then call `mail.flush_soon()` after it. Never talk to the mail server while holding the
  write lock (`deliver_pending()` commits its claim before sending).
- Test mails (`kind = 'test'`) are never sent by the queue: `notify.test_mail()` returns the outbox
  id, `mail.send_test(id)` sends exactly that mail, reports its own error and the server's answer
  (queue id, for the provider's log) and deletes it. The audit entry is written **after** the
  attempt: `mail.test_sent` with `server_reply`, or `mail.test_failed` with `error` (an entry
  written before used to claim success for a failed mail). "Accepted" only means the SMTP server
  took it; what happens later (receiver's filters, quarantine, bounces) the app can't see.
- The payment-confirmed mail has its own subject and text for someone without a seat (an admin
  can confirm a payment before a seat is picked).
- Registrations with mail need confirmation: `confirm_until` set, `email_confirmed_at` NULL
  (`pending_confirmation()`). Their seat is held, but `reserved_at` stays NULL until confirmation,
  which starts the payment window. Expired ones are deleted in **every** event, also one that has
  ended (`expire_unconfirmed()`, request hook and scheduler). A confirmed
  payment also confirms the address.
- A new payment window (`reserved_at` changed in `assign_seat`, or confirmation) mails the payment
  request; reminders go once per window (`reminder_sent_at < reserved_at`).
- Personal links (`users.access_code_hash`) are reusable until the event ends; replacing them
  (logout-others, admin reset) mails a new one when mail is on.
- Runtime settings with an env default: read them through `appsettings.value()` /
  `api.conf()` (which goes through `config_value()`), not `current_app.config`. The time zone is
  `events.timezone_name()`, also for dates in mails (`mail.utc_to_local(text, plus)` adds a
  duration in UTC before converting, so deadlines across a DST change stay right).
- `appsettings` caches stored values in `g` per request. Code that validates and saves them
  inside a write transaction calls `appsettings.clear_cache()` first. Secrets are stored
  verbatim (never stripped); SMTP IPv6 hosts are stored without brackets.
- Secrets in appsettings are write-only: `Field.public()` never returns them, the audit says
  "(changed)". Admin passwords live in `admin_users` (scrypt), never in appsettings.
- Theme values reach mails only via `mail.palette()`, which drops anything but plain values.
- The imprint is the `imprint` section of appsettings (`imprint_enabled`, `imprint_text` of the
  `longtext` kind: line breaks and tabs allowed, other control characters refused; one-line
  `text` fields refuse all of them). It can't be on without text; `appsettings.imprint()` is the
  public text ("" while off). It is plain text, shown with `textContent`, never HTML.

### Admin notifications and webhooks
- Notifications belong to **admin accounts** (`admin_users.notify_*`, `webhook_url`, `webhook_secret`);
  start mode has none (409). Every admin sees and edits only their own; the webhook URL and secret
  are never returned to anyone else (`/admin/admins` doesn't include them). The overview card on
  `/admin` (`notifications_overview()`) shows only the acting admin's counts, no addresses.
- Only participants' actions and the clock are reported, never an admin's own change: call
  `notifications.seat_changed()` only for `by_participant` in `assign_seat()`. A new kind goes into
  `KINDS`, `TYPES`, `summary()`, the `admin.notify.kind.*`/`kindHelp.*` keys and the README table.
- Queue notifications inside the write transaction of the change (`notifications.dispatch()`), then
  `mail.flush_soon()` after it; `webhooks.enqueue()` sets `g.webhooks_queued` so the flush runs even
  with mail off. Never send a webhook while holding the write lock (`deliver_pending()` claims first).
- Webhook payloads never contain participants' email addresses (admin mails may). The audit log
  stores only the webhook's host (`webhooks.host_of()`), never the URL (its path is often a token).
- SSRF rules: `check_url()` when saving, `check_reachable()` (DNS) before the lock, and `post()`
  **re-resolves and refuses** before every request, connecting to exactly the checked IP (keep
  `_PinnedHTTPSConnection`; don't switch to a client that resolves on its own, follows redirects or
  reads proxy settings). Changing targets or the secret needs `_reauthenticate()`; a new URL gets a
  new secret.
- `/admin/notifications` keeps unsaved edits only for the **same** account: the page compares
  `admin_id` and drops drafts (and the typed password) when another admin logs in in that tab.
- `webhooks._public()` needs `is_global` **and** not reserved, multicast or IPv6 site-local
  (`is_global` accepts `fec0::/10`, `4000::/3` and NAT64). Tests patch `webhooks._lookup` /
  `_connect`, never `socket` itself (the PostgreSQL driver resolves its host through it).
- "Registration opened" fires once per `registration_opens` value (marker `db.OPENED_NOTIFIED` in
  `event_settings`) within `OPENED_GRACE_HOURS`; `_migrate_to_events()` marks a fresh DB's first
  event. `check_registration_opened()` runs in the `/api` request hook (one read when nothing to do)
  and in the scheduler.

### Translations
- **No user-visible string literals** in JS or HTML. Use `t("key")` / `tNodes()` in scripts and
  `data-i18n` / `data-i18n-html` / `data-i18n-attr` in HTML (wrap label text in a `<span>` so the
  input inside the label survives). Add every key to **all nine** `static/locales/*.js`
  (`LANGUAGES` in `i18n.py` and `i18n.js`: en-US, de-DE, es-ES, fr-FR, da-DK, sv-SE, it-IT, pt-PT,
  pl-PL). Plural keys need every CLDR form the language uses: Polish has `.one`, `.few`, `.many`
  and `.other` (`EXTRA_PLURAL_FORMS` in `tests/test_i18n.py`).
- Server messages that reach users go through `tr("English template {x}", x=…)` (or `N_()` for
  constants). Add the translation to every `lanparty/locales/<lang>.json`. Server strings have no
  plural forms, so phrase counts neutrally ("Failed: {count}."). Audit log entries stay English.
- Don't name a local variable `t` where `t()` is needed (it shadows the global translator).
- Mail texts use `tr_in(lang, "…")` (found by `tests/test_i18n.py` like `tr`). Greetings end with
  a comma, so the next sentence starts in lower case in every language (tested).
- Dates and money use `window.I18N.lang` (`formatDateTime`, `formatMoney` in `common.js`). Mails
  format them per language with `mail.DATE_FORMATS` and `notify.THOUSANDS`.
- Every language addresses people informally (du, tú, tu, ty). `Accept-Language` maps any regional
  variant to the language with that base (`fr-CA` → fr-FR), keeping its rank (`i18n.negotiate()`:
  "fr-CA,en-US;q=0.8" is French). `t(key, {count})` uses plural forms when the key has them and
  the plain key otherwise ("attempt {count} failed"). Every HTML page loads every catalog
  and lists every language in `#lang-select`. `tests/test_i18n.py` checks completeness, unused keys,
  placeholders, plural forms, pages and mail formats.

### Frontend
- The CSP allows **no inline scripts or inline `style` attributes**. Set styles via CSSOM
  (`node.style.x = …`, `style.setProperty`), and put scripts in separate files.
- `[hidden]` is forced to `display:none !important`. Use `hidden` to toggle panels.
- The public page's head is filled in by `public_page_head()`, which replaces exact strings of
  `index.html` (`<html lang="en">`, the `<title>` and the `<h1 id="event-name">`); change them
  together (`tests/test_page_meta.py` notices). It may only use what `/api/info` shows anyone, and
  must escape it. Every HTML page links the three icons.
- **Colours come only from CSS custom properties** in `style.css`. There are two blocks: dark
  `:root` and `:root[data-mode="light"]` (`theme.js` always sets `data-mode`). Add every new
  colour token to both, **and to the `retro` theme's two blocks** (`tests/test_themes.py` checks
  this and the 4.5:1 text contrast of every built-in theme; add new text pairs to `TEXT_PAIRS`).
  Fonts and corner radii go through `--font-body`, `--font-mono` and `--radius-scale`.
  Hover states count too: primary buttons use `--accent-hover`, not the brightness filter that
  other buttons get (it pushed white-on-accent below 4.5:1 in light mode).
- Themes: the public page links `/theme.css` (`@import` of the active event's theme plus
  `--lp-theme: "<id>"`, which `app.js` reads to know what it got). The admin
  page doesn't load event themes. Theme files are served only with allowlisted extensions.
- Public-page polling skips unchanged panels (fingerprints in `rendered`) and keeps focus via
  `data-focus-key` and `keepFocus()`. Keep this when re-rendering.
- Admin pages: `/admin` (login + overview), `/admin/events`, `/admin/settings`, `/admin/mail`,
  `/admin/security`, `/admin/notifications`, `/admin/audit`, each a static HTML page with the same header and login card
  (a new one goes into `admin_pages` in `__init__.py`, every page's nav and `PAGE_PATHS`). Never show
  admin data without a session. Unsaved layout or settings changes stay
  in memory across a re-login (`LayoutEditor.isDirty()`, `settingsDirty`). Lock forms or
  snapshot drafts while a save is pending.
- The public pages (`index.html`, `open-source.html`, `imprint.html`) share one footer: Admin,
  open-source page, imprint (hidden unless `/api/info` says `imprint`), GitHub icon
  (`opensource.REPOSITORY`, inline SVG with `currentColor`). Change it in all three.
- A new Python dependency (also indirect) goes into `opensource.COMPONENTS`, or
  `test_every_installed_dependency_is_listed` fails.
- A new page goes into `PAGE_PATHS` in `i18n.js`, so links to it keep a `?lang=` choice
  (`test_links_between_pages_keep_the_language_choice`).
- Mobile: no horizontal page scroll down to 320 px. Free text shown with `.prewrap` also wraps overlong words. Admin tables use `table.stack` plus
  `labelCells()`.

## How the owner likes to work

- The owner writes in English and sometimes German. Answer in the language they use.
- **Security first.** Write every change with security in mind, not as an afterthought: think
  about who can call it, what input an attacker controls, races between workers, and what
  data ends up stored or logged. Check new features against known threat lists such as the
  [OWASP Top 10](https://owasp.org/Top10/), and repeat a full review of the app regularly (the
  last one, 2026-11-27, is in PR #11 and `tests/test_owasp.py`). Fix findings with a regression
  test, and record deliberately accepted risks under "Ideas not done yet".
- Commit or push **only when asked**. Branch off `main` first, using `feature/...` names. End
  commit messages with the `Co-Authored-By` trailer the harness specifies.
- PR review loop (GitHub Copilot reviews the PRs):
  1. Fetch the comments (`gh api repos/its-Marvin/lan-party-seat-selection/pulls/<n>/comments`)
     **and the latest review body**. Copilot also lists "previously missed issues" only in the
     review summary, with no inline thread.
  2. Check each finding against the code. Fix it, and add a regression test that fails
     without the fix, where that is possible.
  3. When asked: commit, push, reply to each thread
     (`.../pulls/<n>/comments/<id>/replies`) with the fix and its test, answer summary-only
     findings in one PR comment (`gh pr comment`), then resolve threads through GraphQL
     `resolveReviewThread`.
- Check UI changes in a real browser, not only with unit tests. A Playwright venv lived in the
  session scratchpad, with Chromium cached at `~/.cache/ms-playwright/chromium-1228/`; recreate
  it if it is gone. Test at 1280, 375 and 320 px, in both themes.
- Keep the README (users and organizers) and `DEVELOPMENT.md` (API, security, tests, Docker, CI) up
  to date with behaviour and config changes. The README starts with a table of contents.
- Update this file **inside each PR**, written as the state after that PR is merged (the
  "Current state" section, new rules, the code map). Never leave it for a follow-up PR after
  the merge.
- README screenshots live in `docs/screenshots/` and show a **fictional** demo event ("Winter LAN
  2027", made-up names, `@example.com`), built in a temp DB via the API and captured with
  Playwright at 1280 px (phone: 375 px, scale 2). Never take them from `instance/dev.sqlite3`.
  Retake them when the UI they show changes visibly. The demo server needs its own temp
  `DATABASE` **and** `LAYOUT_TEMPLATES_DIR`, plus higher registration limits on
  `/api/admin/config/security` (the demo registers about 20 people from one address).
  `layout-templates.png` shows the Templates panel in an upcoming second event.

## Current state (2026-11-30)

- Everything is merged into `main`: #1 (the app), #2 (mobile layout, paid seat switching,
  Auto/Light/Dark, 7-day login links), #3 (several events, `TIMEZONE`), #4 (per-event themes,
  `THEMES_DIR`, retro theme, `THEMES.md`), #5 (English/German), #10 (Docker + PostgreSQL, CI,
  release-only image publishing, required admin name), #11 (OWASP Top 10 fixes, README overview
  with screenshots), #13 (AGENTS.md state) and #14: optional mail
  (confirmation within 2 h, payment request, reminders, seat confirmation with a personal link,
  admin messages, themed mails, scheduler service), admin areas `/admin/events`, `/settings`,
  `/mail`, `/security` (admin accounts with own passwords, sessions, participant access, checks), default
  payment window one week. #15 moved the Docker files into `docker/`, split the
  developer docs into `DEVELOPMENT.md` (README with a table of contents) and added es-ES, fr-FR,
  da-DK, sv-SE, it-IT, pt-PT and pl-PL. #16 added seat layout templates
  (`layout_templates.py`, three examples copied into `LAYOUT_TEMPLATES_DIR` once, Docker volume).
  #17 added the favicon and the event name in the public page's `<title>` and
  Open Graph tags (rendered on the server, for link previews). The PR after that added the public
  footer (GitHub link, `/open-source` page, optional imprint on `/admin/settings`). The audit
  log then moved from `/admin/security` to its own page `/admin/audit` (paging, search, action
  and security filters, an overview card with the last 24 hours). After that, test mails show and
  audit the mail server's answer, and the payment mail for someone without a seat got its own subject (#21). The PR after that added admin
  notifications (`/admin/notifications`: mail and/or signed HTTPS webhooks per admin and kind,
  SSRF-checked, #22), and the PR after that a notifications card on `/admin`. After the stack went wrong (see below), #3 and #4 reached `main`
  through #7, and #5 through #8. All review threads are resolved.
- Dependabot opens weekly update PRs (the first, #12, bumps the Python group). Merging them is the
  owner's call; it publishes no image.
- Nothing since #10 is in a published image until the next GitHub release.
- Stacked PRs, lessons learned: merge them bottom-up, and delete each head branch right after
  its merge, so GitHub moves the next PR's base to `main`. A PR merged into an already-merged
  base never reaches `main`. PRs in a GitHub *stack* can't have their base changed, and
  `gh pr merge` / the normal merge API refuse them; use
  `PUT /repos/{owner}/{repo}/pulls/{n}/merge-async` (with `sha` pinned) or the stack view on GitHub.

## Ideas not done yet (only if asked)

- A tool to copy an existing SQLite database into PostgreSQL. New Postgres databases start empty.
- A cut-off for self-service seat switching (for example none after the event starts).
- Mailing the one-time login links that admins create (they still copy them by hand).
- Webhooks to servers in the local network (refused on purpose, SSRF); an opt-in app-wide switch
  would be needed. Notifications per event (they currently cover every event).
- Translating event content (name, description) per language; translating audit log actions.
- From the OWASP review, deliberately left open: verifying participant emails, personal admin
  accounts or a second factor, signed images / SBOM, a global cap on wrong event codes (it would
  let anyone lock real participants out).
