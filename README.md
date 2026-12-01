# LAN Party Seat Selection

Seat registration for your LAN party. Participants sign up, pick their seat on a map of your
venue and see straight away what to pay and where. You confirm the payments and keep everything
in one place, instead of in a group chat, a spreadsheet and a PayPal inbox.

![The public page: event details, your registration and the seat map](docs/screenshots/public-page.png)

## Contents

- [What it does](#what-it-does)
- [Why use it](#why-use-it)
- [Quick start](#quick-start)
- [Additional infos](#configuration)
- [Deployment notes](#deployment-notes)
- [License](#license)
- For developers and operators, in [DEVELOPMENT.md](DEVELOPMENT.md): [Docker](DEVELOPMENT.md#docker) ·
  [API](DEVELOPMENT.md#api) · [Security](DEVELOPMENT.md#security) · [Tests](DEVELOPMENT.md#tests) ·
  [Continuous integration](DEVELOPMENT.md#continuous-integration)
- Building your own look: [THEMES.md](THEMES.md)

## What it does

**For participants**

- Sign up with a name and email, then click a free seat on a map that shows the real venue:
  tables, doors, windows, the sleeping area and food & drinks.
- After picking a seat, a popup shows the fee, the PayPal address, a payment reference and the
  payment deadline.
- See who sits where (with the event code), switch seats later (a payment moves along), and
  log in on other devices with a one-time link. No passwords to remember.
- **With mail switched on:** confirm the email address with one click, get the payment details by
  mail, a reminder before the deadline, and after paying a seat confirmation with a personal link
  that logs you in on any device.
- Works on phones, in light and dark mode, in nine languages (see [Languages](#languages)).

<p>
  <img src="docs/screenshots/payment-dialog.png" alt="Payment popup after picking a seat" width="62%">
  <img src="docs/screenshots/phone.png" alt="The seat map on a phone" width="30%">
</p>

**For organizers**

- **Participants and payments:** confirm payments, move people to other seats, remove them, or
  send someone a login link. The summary shows how many seats are taken and paid, and how much
  money came in and is still outstanding.
- **Unpaid reservations expire** after a set time (one week by default), so nobody blocks a seat
  without paying. Optionally, a reminder mail goes out 48 hours before.
- **Optional mail**, set up on its own admin page: confirmation of new registrations, payment
  requests, seat confirmations, reminders and messages to everyone, to open payments or to the
  paid participants. Every mail comes in the colours of its event's theme.
- **Seat layout editor:** drag groups of two-person tables and area elements into place on a grid.
  Seats are numbered automatically (A1, A2, …), and people keep their seats when you rearrange.
- **Layout templates:** save a seat layout and load it into the next event. Three examples
  (16, 48 and 120 seats) are included to start from, change or delete.
- **Several events:** prepare the next LAN in advance. Each event opens on its registration date
  and is archived when it ends.
- **Link previews:** the page title carries the event's name, so a link shared in a chat or
  on social media shows "Winter LAN 2027 – Seat Registration" and the event description
  (before registration opens: the next event's name only).
- **Footer:** links to the admin area, a page listing the open-source software the app is
  built on, the source code on GitHub and, when you switch it on, your imprint.
- **Themes:** give each event its own look; a retro terminal theme is included, and you can add
  your own (see [THEMES.md](THEMES.md)).
- **Security area:** an account for each admin (own name and password), see and end admin
  sessions, void participants' links or log them out, adjust the rate limits, and a list of checks (HTTPS, proxy settings,
  event codes, mail encryption, failed logins).
- **Audit log:** every admin action is recorded with the admin's name, so a changed PayPal
  address or a confirmed payment can always be traced.

![Participants table in the admin area, with payment summary](docs/screenshots/admin-participants.png)

![The drag-and-drop seat layout editor](docs/screenshots/layout-editor.png)

![The public seat map in the included retro theme](docs/screenshots/retro-theme.png)

## Why use it

- **Made for LAN parties:** two-person tables, seat groups, a fee paid via PayPal, and the
  question everyone asks ("who sits next to me?") are built in, not bolted onto a generic
  booking tool.
- **Private by default:** registration stays closed and names stay hidden until you set an
  **event code**, which you share only with your guests. Email addresses are only shown to admins (and each participant sees their own).
- **Secure:** rate limits on every guessable code, server-side admin sessions, a strict
  content security policy and an audit log; reviewed against the OWASP Top 10
  (see [Security](DEVELOPMENT.md#security)).
- **Easy to run:** one `docker compose up -d` with PostgreSQL, or just Python and SQLite on a
  laptop. No build step, no JavaScript framework, no external services: your participants' data
  stays on your server.
- **Free and open source** (see [License](#license)).

Stack: Python 3.11+ with Flask, SQLite (Python's built-in `sqlite3`) or PostgreSQL, and plain
HTML/CSS/JS with no build step. A Docker Compose setup with PostgreSQL is included
(see [Docker](DEVELOPMENT.md#docker)). The screenshots show a fictional demo event.

## Quick start

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt

export ADMIN_PASSWORD='choose-a-strong-password'   # at least 12 characters
.venv/bin/python -m lanparty
```

Open <http://127.0.0.1:5000> for the public page and <http://127.0.0.1:5000/admin> for the admin area.
For a real event, use [Docker](DEVELOPMENT.md#docker) instead. To get started, log in as admin with any name and
`ADMIN_PASSWORD`, create your own admin account under *Security* (after that, everyone logs in with
their own account), then fill in the event details, the PayPal address and the amount,
arrange the seat layout, and **set an event code**. Until there is a code, registration is closed.
The first event is created automatically and is open straight away; see [Events](#events) for
planning the next one.

<details>
  <summary>Additional infos</summary>

## Configuration
<details>
  <summary>show</summary>

Most settings are made on the admin pages (see [Admins](#admins)). Environment variables set up
the server; the ones marked ⚙ are only the **defaults** of settings that admins can change on
`/admin/settings` or `/admin/security` (a saved value wins). Mail is configured only on
`/admin/mail`.

| Variable                | Default                      | Purpose |
|-------------------------|------------------------------|---------|
| `ADMIN_PASSWORD`        | *(empty → admin disabled)*   | Start password for `/admin`, used until the first admin account exists (see [Admins](#admins)). Must be at least 12 characters, or the app refuses to start. Changing it logs out all start-mode sessions. `python -m lanparty.manage reset-admin-password` deletes all admin accounts, so it works again. |
| `ALLOW_WEAK_ADMIN_PASSWORD` | `0`                      | `1` allows a shorter password. **Local development only.** |
| `DATABASE`              | `instance/lanparty.sqlite3`  | Path to the SQLite file. It is created automatically. |
| `DATABASE_URL`          | *(empty → SQLite)*           | PostgreSQL connection URL, e.g. `postgresql://lanparty@db:5432/lanparty`. When set, it replaces `DATABASE`. The password can be part of the URL or come from `PGPASSWORD` (libpq's other `PG*` variables work too). The tables are created at startup. |
| `HOST` / `PORT`         | `127.0.0.1` / `5000`         | Address for the development server (`python -m lanparty`). |
| `SESSION_COOKIE_SECURE` | `0`                          | Set this to `1` when you serve the app over HTTPS. The admin cookie is then only sent over HTTPS. |
| `TRUSTED_PROXIES`       | `0`                          | Number of reverse proxies in front of the app. Needed so that rate limits see the real client IP (see [Deployment](#deployment-notes)). |
| `MAX_CONTENT_LENGTH`    | `262144` (256 KB)            | Maximum request size in bytes. |
| ⚙ `ADMIN_LOGIN_MAX_PER_IP` / `ADMIN_LOGIN_MAX_GLOBAL` | `5` / `50` | Failed admin logins allowed per IP / in total, per `ADMIN_LOGIN_WINDOW_MINUTES` (`15`). "Per IP" limits count IPv6 clients per `/64` network (see [Security](DEVELOPMENT.md#security)). |
| ⚙ `REGISTER_MAX_PER_IP` | `10`                         | Registrations per IP per hour. Failed attempts count too. |
| ⚙ `MAX_PENDING_PER_IP` | `4`                          | Unpaid seat reservations made from one IP at the same time. |
| ⚙ `LOGIN_CODE_MAX_PER_IP` | `20`                         | Login link attempts per IP per 15 minutes. |
| ⚙ `EVENT_CODE_MAX_PER_IP` | `10`                         | Wrong event codes per IP per 15 minutes. |
| ⚙ `LOGIN_CODE_HOURS` | `168`                        | How long a one-time login link stays valid (default 7 days). |
| ⚙ `AUDIT_LOG_RETENTION_DAYS` | `365`                     | Audit log entries older than this are deleted (the log names participants and their emails). `0` keeps them forever. |
| ⚙ `ADMIN_SESSION_IDLE_MINUTES` / `ADMIN_SESSION_MAX_HOURS` | `60` / `12` | An admin session ends after this much inactivity, or after this total time at the latest. |
| `THEMES_DIR`            | `instance/themes`            | Folder with your own themes, one sub-folder per theme (see [THEMES.md](THEMES.md)). |
| `LAYOUT_TEMPLATES_DIR`  | `instance/layout-templates`  | Folder where seat layout templates are saved, one JSON file per template (see [Layout templates](#layout-templates)). The app must be able to write to it. |
| ⚙ `PUBLIC_URL`          | *(empty)*                    | The site's address, e.g. `https://lan.example.com`; links in mails point there. Usually set on `/admin/settings`. |
| `MAIL_BACKEND`          | *(empty)*                    | Development only: `console` writes mails to the log instead of sending them (the SMTP server can then stay empty). |
| ⚙ `TIMEZONE` | *(server's local time)*      | IANA time zone of the event dates, e.g. `Europe/Berlin`. Decides when registration opens and when an event is archived. Set it when the server runs in UTC (e.g. in a container). |

You don't need a `SECRET_KEY`: admin sessions are stored in the database, not in signed cookies.

Admins change everything else in the admin UI, separately for each event:

- event name, when registration opens, start and end, location, description
- the **theme** of the public page (see [THEMES.md](THEMES.md))
- PayPal address (an email address or a `paypal.me/...` link) and the amount due in €
- how long unpaid reservations are held (default 168 hours = one week; 0 = forever), and whether
  a payment reminder is mailed before the deadline (only shown when mail is on)
- the **event code** (see below)
- the seat layout (see below)

</details>

## Events
<details>
  <summary>show</summary>

The app can hold several events, for example last summer's party, the one that is open now, and
the next one that is already being planned. Each event has its own settings, seat layout, event
code and participants. People register again for each event; their email address may be used once
per event.

An event's status follows from its dates (in `TIMEZONE`):

| Status | When | What happens |
|---|---|---|
| **draft** | No "Registration opens" date yet | Only admins see it. |
| **upcoming** | Registration opens in the future | Listed on the public page under *Upcoming events* (name, dates, location, opening date). |
| **active** | Registration has opened and the event hasn't ended | The public page shows this event. Participants register (with its event code) and pick seats. |
| **archived** | The end date has passed | Kept for reference. Its participants and seat plan are read-only, but its settings can still be corrected; fixing a wrong end date brings the event back. |

Registration windows (from "Registration opens" to the end) of two events may not overlap, so
**registration can only open after the previous event has ended**. An event without an end date
blocks every later opening until an end is set. Between two events, the public page says that no
event is open and lists the upcoming ones.

On the admin page, the **Event** card at the top picks the event to show and edit:

- **+ New event** copies the selected event's settings and seat layout, but not its dates, event
  code or participants. The new event starts as a draft.
- **Delete event** deletes an event that isn't active, with all of its participants. Use it, for
  example, to remove old personal data once an event is long over.

Login links and device logins belong to one event. Once an event is archived, its participants
are logged out on the public page and register again for the next event.

Databases from versions before multi-event support are migrated automatically: everything becomes
the first event, which stays open.

</details>

## Event code
<details>
  <summary>show</summary>

The event code is 4–6 letters or digits that you share with your guests, for example in the
invitation. **The app is secure by default: until an admin sets a code, registration is
closed and visitors see no names.** The admin page shows a warning banner while no code is set. *Generate* in the admin settings creates a random one without easily confused
characters (0/O, 1/I).

- **Without the code**, visitors see the seat plan, including which seats are free, reserved and
  paid, but **not who sits where**, and they **can't register**.
- **After entering the code** they see the names, so friends can find each other and sit
  together. This works before registering. The code is stored in the browser.
- Registered participants and admins always see the names.
- **Changing the code** locks out visitors who only had the old code. They are asked for the new
  one. People who are already registered aren't affected.
- **Removing the code** closes registration again. Codes visitors entered earlier stop working,
  and only participants and admins see names.
- Case doesn't matter.

Wrong codes are rate-limited: after 10 wrong attempts from one IP within 15 minutes, no codes
from that IP are checked at all, whether entered on the page, sent with the seat plan request or at
registration. Since the code is shared with every guest, treat it as a barrier against spam and
curious strangers, not as a password. Use 6 characters.

</details>

## Languages
<details>
  <summary>show</summary>

The pages and mails are available in **English (en-US)**, **German (de-DE)**, **Spanish (es-ES)**,
**French (fr-FR)**, **Danish (da-DK)**, **Swedish (sv-SE)**, **Italian (it-IT)**, **Portuguese
(pt-PT)** and **Polish (pl-PL)**. All of them address participants informally (*du*, *tú*, *tu*,
*ty*), as fits a LAN party. Visitors get the language of their browser; a regional variant counts
as its language (`fr-CA` gets French, `pt-BR` Portuguese), anything else gets English. The selector
in the header switches the language and remembers the choice in that browser. If the browser doesn't
allow storing it (privacy settings), the choice is kept in the address instead (`?lang=de-DE`), and
links between the public and the admin pages carry it along. Dates, times and amounts are formatted
for the chosen language, in mails too.

Error messages from the server follow the same language: the browser sends it in the `X-Lang`
header, and other clients can use `Accept-Language`. Event content that admins type in (name,
description, location) is shown as entered. The audit log stays in English.

To change a text or add a language:

- Browser texts: `lanparty/static/locales/<lang>.js`, plain JSON inside `I18N.add(...)`. Keys like
  `pub.*` (public page), `admin.*`, `editor.*` (layout editor) and `common.*`. `key.one` / `key.other`
  are plural forms, and `{name}` is a placeholder. Static HTML refers to keys with `data-i18n`,
  `data-i18n-html` or `data-i18n-attr`. Scripts use `t("key", {…})`.
- Server messages: the English text in the code is the key (`tr("Seat {seat} is already taken.", seat=…)`),
  and `lanparty/locales/<lang>.json` maps it to the translation.
- Plural forms follow the language's CLDR rules (`Intl.PluralRules`): Polish, for example, also has
  `key.few` and `key.many`.
- A new language also needs an entry in `LANGUAGES` in `lanparty/i18n.py` and
  `lanparty/static/i18n.js`, a `<script>` tag for its catalog and an option in the language
  selector on every HTML page, and its date and money format for mails (`DATE_FORMATS` in
  `lanparty/mail.py`, `THOUSANDS` in `lanparty/notify.py`).

`tests/test_i18n.py` fails when a key or server message has no translation in any language, when a
translation is no longer used, when placeholders differ between languages, or when a language is
missing a plural form, its catalog on a page or its mail formats.

</details>

## Seat layout
<details>
  <summary>show</summary>

The layout editor in the admin area shows the event area as a grid. One grid square is the width
of one seat.

- **Tables** always seat two people. A horizontal table is 2 × 1 squares.
- **Groups** are blocks of tables. Each group has:
  - a **label** of 1–3 letters (`A`, `B`, `VIP`, …), which seat numbers start with
  - an optional **name**, e.g. "Clan corner", shown next to the label
  - the **number of tables**, and how many **tables per row** (e.g. 8 tables, 4 per row
    = two rows of four tables facing each other)
  - an **orientation**: horizontal (rows run left → right) or vertical (the same block turned
    sideways)
  - a **position** on the area
- Seats are numbered per group, left to right and row by row: table 1 has `A1`/`A2`, table 2 has `A3`/`A4`, and so on.
- To arrange groups, **drag** them, or select one and use the **arrow keys**. The X/Y fields
  in the side panel work too. *Add group* puts a new group in the next free spot,
  *Duplicate* copies the selected group next to it, and *Delete* (or the Del key) removes it.
- **Area elements** mark everything on the plan that isn't a table:
  🚪 door, 🪟 window, 🛏️ sleeping area, 🍕 food & drinks, and 📍 other (stage, toilets, …).
  Each has an optional label, e.g. "Bar & Pizza" or "Emergency exit". Add them with the buttons above
  the plan, drag them into place, and resize them with the handle in their bottom-right corner
  (or Shift + arrow keys, or the width/height fields). Elements may overlap each other, for example
  a window at the edge of the sleeping area, but not a table group.
- The area width and height are in grid squares (4–200 each). The editor warns
  you about groups that overlap or stick out of the area. Nothing changes until you
  click **Save layout**, and *Discard changes* goes back to the saved version.

When you save, the server checks the layout again and protects seats that are already taken:

- If you **change a group's label**, the people sitting in that group stay put and get new
  seat numbers (`A3` → `C3`). Swapping two labels works as well.
- Moving or rotating a group, or resizing the area, never affects anyone's seat.
- If the new layout **would remove an occupied seat** (fewer tables, or a deleted group), the save is
  refused and the message names the people affected. Move them first.

Limits: at most 60 groups, 60 tables per group, 1000 seats in total and 100 area elements.

### Layout templates

Templates let you reuse a seat layout in other events. The **Templates** panel at the top of the
layout editor shows them with a small preview.

![The Templates panel with a preview of the "Large hall" example](docs/screenshots/layout-templates.png)

- **Load template** replaces the event's seat layout with the template. This only works **before
  registration opens**: in a draft event, or an upcoming one whose registration date is still
  in the future. Once people can reserve seats, change the layout in the editor instead. As with
  a normal save, a template that would remove an occupied seat is refused.
- **Save as template…** stores the event's *saved* layout under a name, with an optional
  description. Save or discard unsaved changes in the editor first. Tick *Replace "…"* to write
  over the selected template instead of adding a new one; saving under an existing name also asks
  before replacing. **Delete template** removes the selected template.
- Three examples come with the app: *Small LAN* (16 seats), *Community hall* (48 seats) and
  *Large hall* (120 seats). They are copied into the template folder the first time it is used
  and are then ordinary templates: change or delete them like your own. Deleted examples don't
  come back; to restore missing ones, delete the file `.examples-copied` in the folder.

Saved templates are JSON files in `LAYOUT_TEMPLATES_DIR`, named after the template
(`Hall 2 (South)` → `hall-2-south.json`):

```json
{"name": "Hall 2 (South)", "description": "Our usual hall", "layout": {"area": {…}, "groups": […], "items": […]}}
```

You can copy such files between installations. A file the app can't use, for example invalid JSON
or a layout with overlapping groups, still shows up in the list with the reason, but can't be
loaded. In Docker the folder is the `layout-templates` volume (see
[DEVELOPMENT.md](DEVELOPMENT.md#docker)).

</details>

## How it works
<details>
  <summary>show</summary>

### Participants
1. Register with name and email. Each email address can only be registered once. With mail on,
   a confirmation link goes to that address; see [Mail](#mail).
2. The browser receives a random **device token** and keeps it in `localStorage`. The server
   stores only a SHA-256 hash of it.
3. Click a free seat → confirm → the payment popup shows the amount, the PayPal address, a
   payment reference (`<event> - Seat <seat> - <name>`) and the **payment deadline**.
4. Participants can **switch to another free seat themselves**, before and after paying.
   A confirmed payment moves with them (switches of paid participants appear in the audit log).
   Unpaid participants can also release their seat; giving up a *paid* seat means a refund, so
   only an admin can do that.
5. **Unpaid reservations expire.** If the payment isn't confirmed within the configured time
   (default one week), the seat is released automatically. The time counts from the first
   seat pick: switching seats, or releasing and picking again within that time, doesn't extend it.
6. **Logging in on another device:** *Create login link* gives a one-time link (`/#login=…`).
   It works once, stays valid for 7 days (`LOGIN_CODE_HOURS`), and gives that device its own token. The device the link
   came from stays logged in. If a browser that is already logged in as someone else opens a link,
   it asks before switching accounts. People who lost access can get a link from an admin.
7. **Logging out:** *Log out* ends the login on this device; the token stops working on the server
   too, not only in the browser. *Log out other devices* ends every other login of that person
   (for example on a lost phone) and voids their unused login links. With mail, their personal
   link is replaced too, and the new one is mailed to them.

Seat colours: free, reserved (payment pending), paid, your seat. The public seat map shows
the tables and groups exactly as the admin arranged them. Hovering over a seat (or clicking a taken
one) shows who sits there. The map never shows email addresses, and it refreshes every 15 seconds.

**Phones:** the pages work at phone widths. When the whole event area doesn't fit, the seat map
shows just the part with tables and area elements and shrinks the seats (down to 26 px); if it
still doesn't fit, it scrolls sideways and says so. On the admin page, the participant and audit
tables turn into one card per row.

**Light / dark mode:** both pages follow the browser/system setting (`prefers-color-scheme`).
The *Auto / Light / Dark* selector in the header overrides it; the choice is remembered in that
browser (`localStorage`). Every theme has both modes.

**Themes:** the public page uses the theme chosen for the active event. Admins pick it under
*Settings → Appearance* and can preview any theme with `/?theme=<id>`. Custom themes go in
`THEMES_DIR`; [THEMES.md](THEMES.md) explains how to build one.

### Admins
The admin area has one page per topic; all of them need an admin login.

**Admin accounts:** every admin logs in with their own name and password. As long as no account
exists (start mode, e.g. right after installing), `ADMIN_PASSWORD` works with any name; use it once
to create the first account on `/admin/security`. From then on `ADMIN_PASSWORD` no longer works,
every start-mode session ends, and further admins are added (or removed) there. Names are unique
regardless of upper/lower case; passwords need at least 12 characters and are stored as scrypt
hashes. Adding or removing an admin, and changing your own password, need your current password.
Nobody can remove their own account, so there is always at least one. If nobody can log in any
more, `python -m lanparty.manage reset-admin-password` on the server deletes every account and
session, and `ADMIN_PASSWORD` works again.

- **`/admin`**: login and an overview of the areas: the current event's numbers, mail status and
  the number of security warnings, your own notifications (how many go by mail and by webhook,
  and a warning when some can't be sent or webhook requests failed), and the audit log entries of
  the last 24 hours.
- **`/admin/events`**: everything about one event (pick it at the top):
  - **Event** card: switch between events, create the next one, delete old ones (see [Events](#events)).
  - **Participants:** *Confirm payment* / *Mark unpaid*, **move** a person to any free seat or to
    "no seat", **remove** a person (frees the seat; the email can register again), and create a
    one-time **login link** for someone who lost access. Unconfirmed registrations (mail on) are
    marked with their deadline. The summary line shows registrations, seats taken and paid, money
    received (the amounts actually confirmed) and outstanding (open reservations at the current fee).
  - **Message participants** (mail on): a mail to everyone, to open payments or to the paid
    participants, after showing how many people get it.
  - **Seat layout editor** (see [Seat layout](#seat-layout)) and the event's **settings**.
- **`/admin/settings`**: settings for all events: the site address (for links in mails), the time
  zone of the event dates and how long login links stay valid. Below them, the **imprint**: write
  who runs the site (plain text, line breaks are kept) and switch it on. The public pages then
  link it as *Imprint* in their footer (`/imprint`). Many countries require one, for example
  Germany (§ 5 DDG). It is off by default and can't be switched on without text.
- **`/admin/mail`**: switch mail on and set the SMTP server, port, encryption, login and sender;
  how long new registrations have to confirm their address (default 120 minutes) and how long
  before the deadline reminders go out (default 48 hours). Shows the mail status, sends a test
  mail, and lists mails that are waiting or failed (with a button to try failed ones again).
  After a test mail it shows the mail server's answer, for example `250 2.0.0 Ok: queued as
  4ABC123`; look that id up in your mail provider's log if the mail doesn't arrive. "Sent" means
  your mail server accepted it: if it then gets lost, check the recipient's spam folder or
  quarantine and the sender address's mailbox for a bounce.
- **`/admin/security`**:
  - **Checks:** HTTPS and the secure cookie flag, the proxy setting, start mode or the number of
    admin accounts (and passwords unchanged for a year), events without (or with short) event codes, mail encryption and failures, whether the
    scheduler runs, failed admin logins and event-code lockouts in the last 24 hours, audit retention.
  - **Admin accounts:** list (last login, created by whom), add, remove; **your password:** change
    it (your other sessions end, other admins aren't affected).
  - **Admin sessions:** who is logged in, since when, last activity; end single sessions. *Log out
    everywhere* (in the header) ends all of them.
  - **Participants' access** for one event: void unused login links, replace the personal links
    (optionally mailing new ones), or log every participant out on every device.
  - **Limits and timeouts:** rate limits, admin session lengths, audit log retention.
- **`/admin/notifications`**: your own notifications, by mail and/or webhook (see
  [Admin notifications](#admin-notifications)). Each admin chooses for themselves.
- **`/admin/audit`**, the audit log: admin logins (including failed attempts, with the network they
  came from), payments, moves, removals, login links, settings and configuration changes, messages
  sent, released reservations and expired registrations, reminders, and networks that used up their
  attempts at guessing the event code. Newest first, 200 at a time (*Load older entries* for more).
  Search for a name, email or seat, pick one action, or show only the security-relevant entries,
  which are highlighted. The overview counts the entries of the last 24 hours. Entries are deleted
  after 365 days by default.

</details>

### Admin notifications
Every admin can be told when something happens, on `/admin/notifications`. The settings belong to
your account (in start mode there are none: create an account first), so each admin picks their own:

| Notification | When |
|---|---|
| New registration | Someone completed a registration: right away while mail is off, otherwise once they confirmed their address |
| Seat picked | A participant picked a seat while having none (with mail: only once their address is confirmed; the registration notice names the seat) |
| Seat changed | A participant switched to another seat or gave theirs up |
| Registration opened | An event's registration opened (noticed within a minute by the scheduler, or by the next visit to the site) |

Changes admins make themselves (moving people, confirming payments) are not reported.

Each one can go by **mail** (needs mail to be set up, see [Mail](#mail)) to an address you enter,
and/or to a **webhook**: an `https://` address that receives every notification as a JSON
`POST`. The payload carries a ready-made line in `text` and `content`, so a Discord, Slack or
Mattermost webhook address works as it is. Webhooks only go to public servers (not to addresses in
your local network), are signed with a secret shown on the page, and are tried again up to 6 times
when the receiver is down. Participants' email addresses are never sent to a webhook; the mails to
your own address do name them. Changing the mail address or webhook needs your current password.
Buttons send a test mail or test webhook, and the page lists your recent webhook requests. The
payload format and how to check the signature are in [DEVELOPMENT.md](DEVELOPMENT.md#admin-notifications-and-webhooks).

## Mail
<details>
  <summary>show</summary>

Mail is optional and off by default; without it the app works as described above. An admin turns
it on at `/admin/mail` (SMTP server, sender address, and the site address on `/admin/settings`,
because the links in mails point there). From then on:

1. **Confirming the address:** after registering, the participant gets a confirmation link. Their
   seat is held meanwhile, but the payment window hasn't started. Registrations not confirmed
   within 120 minutes are deleted and their seat becomes free. The page offers to send the mail
   again (up to 3 times an hour; the deadline stays the same). The link also logs in the device
   it is opened on, unless that browser belongs to someone else.
2. **Payment request:** once the address is confirmed and the participant has a seat, the payment
   window starts and a mail with event, seat, amount, PayPal address, payment reference and
   deadline goes out.
3. **Reminder** (if the event enables it): 48 hours before the deadline, once per payment window.
4. **Seat confirmation:** when an admin confirms the payment, the participant gets a confirmation
   with a **personal link** (`/#access=…`). Unlike login links it works on any number of devices,
   until the event ends, so nobody needs an admin to get back in. *Log out other devices* replaces
   it (and mails the new one); admins can replace all of them on `/admin/security`.
5. **Messages** from admins (see above). Only confirmed addresses get mails; registrations from
   before mail was switched on count as confirmed.

Mails are written to the database in the same transaction as the change they report, sent right
away in the background, and tried again by the **scheduler** (up to 8 times) if the mail server
was unreachable. Each mail is plain text plus HTML in the light colours and fonts of the event's
theme (see [THEMES.md](THEMES.md)), in the participant's language. Sent mails are deleted after
30 days. The SMTP password is stored in the database (it is needed to log in to the mail server)
and is never sent back to the browser.

**Scheduler:** `python -m lanparty.jobs` runs once a minute: it sends payment reminders, retries
failed mails, deletes unconfirmed registrations and expired reservations even when nobody visits
the site, and cleans up old mails and audit entries. In Docker it is the `scheduler` service. Without
Docker, run it as a service, or every few minutes from cron with `--once` (which exits with 1 if the
pass failed). `--check` exits with 0 if
a pass finished recently (for health checks); the admin pages warn when it isn't running.

**Maintenance:** `python -m lanparty.manage test-mail you@example.com` sends a test mail with the
saved settings and prints the mail server's answer; `python -m lanparty.manage reset-admin-password` deletes every admin account and
session, so `ADMIN_PASSWORD` works again (start mode).

</details>

</details>

## Deployment notes

- `python -m lanparty` runs Flask's development server. For a real event, use [Docker](DEVELOPMENT.md#docker)
  or a WSGI server, e.g.:
  ```bash
  .venv/bin/pip install -r docker/requirements-docker.txt
  .venv/bin/gunicorn -w 2 -b 0.0.0.0:8000 'lanparty:create_app()'
  ```
- **Always serve it over HTTPS** in production, behind a reverse proxy such as Caddy, nginx or Traefik:
  - Set `SESSION_COOKIE_SECURE=1`. It stays `0` by default only because a LAN-only setup often has
    no HTTPS; then the admin cookie travels in plain text over the network.
  - Set `TRUSTED_PROXIES=1`, so the app takes the client IP from `X-Forwarded-For`. Without it,
    every visitor seems to come from the proxy's IP, and the per-IP limits apply to everyone together.
    Only set it when a proxy really is in front of the app; otherwise clients can fake their IP.
  - Let the proxy add `Strict-Transport-Security` and remove the `Server` header.
- Rate limits, sessions and the audit log are stored in the database, so they also work with
  several gunicorn workers. Both databases serialise writes: SQLite with its write lock,
  PostgreSQL with an advisory lock, so seat picks can't overlap.
- Back up the SQLite file (or the PostgreSQL database) to keep your data, and the
  `LAYOUT_TEMPLATES_DIR` folder (Docker: the `layout-templates` volume) to keep saved layout templates. SQLite databases from
  older versions of the app are upgraded automatically at startup, and existing participant
  tokens keep working. There is no automatic copy from SQLite to PostgreSQL: a new PostgreSQL
  database starts empty.
- Limitations: PayPal payments are confirmed by hand (there is no PayPal API integration).
- The API, the security model, the tests and the CI setup are described in
  [DEVELOPMENT.md](DEVELOPMENT.md).

## License

MIT, see [LICENSE](LICENSE). The open-source software the app uses is listed on the
`/open-source` page of every installation (linked in the footer).
