"""Storage helpers: SQLite by default, PostgreSQL when ``DATABASE_URL`` is set.

Application code is written once, in SQLite style (``?`` placeholders, rows
indexable by name and position). ``PgConnection`` adapts that to psycopg, so
both backends share the same queries and the same transaction rules:

* ``write_transaction()`` serialises all writers: ``BEGIN IMMEDIATE`` in SQLite,
  a transaction-level advisory lock in PostgreSQL. Like SQLite, PostgreSQL also
  takes that lock for implicit write transactions (a write outside the block,
  followed by ``commit()``), so no write can slip in between.
* ``read_snapshot()`` sees one consistent state: a deferred transaction in
  SQLite, ``REPEATABLE READ`` in PostgreSQL.

SQL must stay portable: no SQLite-only functions such as ``datetime('now')``
(pass ``utc_now()`` as a parameter), ``INSERT OR IGNORE`` (use ``ON CONFLICT
DO NOTHING``) or ``lastrowid`` (use ``db.insert()``).
"""

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from functools import lru_cache
import json
import re
import sqlite3

from flask import current_app, g

try:
    import psycopg
except ImportError:  # only needed for PostgreSQL
    psycopg = None

IntegrityError = (sqlite3.IntegrityError, *((psycopg.IntegrityError,) if psycopg else ()))


def is_unavailable(err: BaseException) -> bool:
    """The database is busy (lock timeout) or unreachable: worth a retry (503),
    unlike a bug in a query (500)."""
    if isinstance(err, sqlite3.OperationalError):
        return "locked" in str(err) or "busy" in str(err)
    # psycopg's OperationalError: connection lost or refused, lock_timeout (LockNotAvailable)
    return psycopg is not None and isinstance(err, psycopg.OperationalError)

SCHEMA = """
-- one row per event; its settings and layout live in event_settings
CREATE TABLE IF NOT EXISTS events (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS event_settings (
    event_id INTEGER NOT NULL REFERENCES events(id) ON DELETE CASCADE,
    key      TEXT NOT NULL,
    value    TEXT NOT NULL,
    PRIMARY KEY (event_id, key)
);

-- participants register per event: email and seat are unique within one event
CREATE TABLE IF NOT EXISTS users (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id         INTEGER NOT NULL REFERENCES events(id) ON DELETE CASCADE,
    name             TEXT NOT NULL,
    email            TEXT NOT NULL,
    token_hash       TEXT NOT NULL UNIQUE,   -- token of the registering device (legacy)
    seat             TEXT,
    paid             INTEGER NOT NULL DEFAULT 0,
    created_at       TEXT NOT NULL DEFAULT (datetime('now')),
    seat_selected_at TEXT,
    paid_at          TEXT,
    paid_amount_cents INTEGER,               -- amount confirmed with the payment
    reserved_at      TEXT,                   -- start of the unpaid reservation window
    reserved_ip_hash TEXT,                   -- keyed hash of the IP that reserved the seat
    lang             TEXT,                   -- language for emails (en-US, de-DE)
    confirm_code_hash TEXT,                  -- email confirmation link (mail enabled only)
    confirm_until    TEXT,                   -- unconfirmed registrations are deleted after this
    email_confirmed_at TEXT,
    access_code_hash TEXT,                   -- reusable personal link, sent after payment
    reminder_sent_at TEXT,                   -- payment reminder for the current reservation window
    UNIQUE (event_id, email),
    UNIQUE (event_id, seat)
);

-- global key-value store (e.g. the IP hash pepper); per-event values are in event_settings
CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

-- one row per logged-in participant device
CREATE TABLE IF NOT EXISTS user_tokens (
    token_hash TEXT PRIMARY KEY,
    user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- one-time login codes ("log in on another device" links)
CREATE TABLE IF NOT EXISTS login_codes (
    code_hash  TEXT PRIMARY KEY,
    user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    expires_at REAL NOT NULL
);

-- admin accounts (security.py); none = start mode with ADMIN_PASSWORD
CREATE TABLE IF NOT EXISTS admin_users (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    name          TEXT NOT NULL,
    name_key      TEXT NOT NULL UNIQUE,      -- case-folded name: names are unique ignoring case
    password_hash TEXT NOT NULL,             -- scrypt
    created_at    TEXT NOT NULL DEFAULT (datetime('now')),
    created_by    TEXT NOT NULL DEFAULT '',
    password_changed_at TEXT,
    last_login_at TEXT,
    notify_prefs  TEXT,                      -- admin notifications: JSON {kind: [channels]} (notifications.py)
    notify_email  TEXT,                      -- where notification mails go
    notify_lang   TEXT,                      -- language of notification mails and webhook texts
    webhook_url   TEXT,                      -- https only, checked against private addresses (webhooks.py)
    webhook_secret TEXT                      -- signs webhook requests (HMAC-SHA256)
);

CREATE TABLE IF NOT EXISTS admin_sessions (
    token_hash       TEXT PRIMARY KEY,
    actor            TEXT NOT NULL,
    admin_id         INTEGER REFERENCES admin_users(id) ON DELETE CASCADE,   -- NULL: start mode
    password_tag     TEXT NOT NULL,          -- invalidates sessions when ADMIN_PASSWORD changes
    created_at       REAL NOT NULL,
    last_seen        REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS audit_log (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    ts      TEXT NOT NULL DEFAULT (datetime('now')),
    actor   TEXT NOT NULL,
    action  TEXT NOT NULL,
    details TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS rate_events (
    bucket TEXT NOT NULL,
    key    TEXT NOT NULL,
    ts     REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS rate_events_lookup ON rate_events (bucket, key, ts);

-- emails waiting to be sent (or sent recently); see mail.py
CREATE TABLE IF NOT EXISTS mail_outbox (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    INTEGER REFERENCES users(id) ON DELETE CASCADE,
    recipient  TEXT NOT NULL,
    kind       TEXT NOT NULL,
    subject    TEXT NOT NULL,
    body_text  TEXT NOT NULL,
    body_html  TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    claimed_at REAL,                         -- a sender is working on it (or failed then)
    attempts   INTEGER NOT NULL DEFAULT 0,
    sent_at    TEXT,
    last_error TEXT
);
CREATE INDEX IF NOT EXISTS mail_outbox_pending ON mail_outbox (sent_at, id);

-- admin notifications waiting to be posted to the admin's webhook (or posted recently); see webhooks.py
CREATE TABLE IF NOT EXISTS webhook_outbox (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    admin_id   INTEGER NOT NULL REFERENCES admin_users(id) ON DELETE CASCADE,
    kind       TEXT NOT NULL,
    payload    TEXT NOT NULL,                -- the JSON body; URL and secret are read when sending
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    claimed_at REAL,
    attempts   INTEGER NOT NULL DEFAULT 0,
    sent_at    TEXT,
    last_error TEXT
);
CREATE INDEX IF NOT EXISTS webhook_outbox_pending ON webhook_outbox (sent_at, id);
"""


# The same tables for PostgreSQL. Text uses the "C" collation, so comparisons and
# ORDER BY behave like SQLite's (timestamps are compared as ISO text).
PG_SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    id         INTEGER GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
    created_at {text} NOT NULL DEFAULT {now}
);

CREATE TABLE IF NOT EXISTS event_settings (
    event_id INTEGER NOT NULL REFERENCES events(id) ON DELETE CASCADE,
    key      {text} NOT NULL,
    value    {text} NOT NULL,
    PRIMARY KEY (event_id, key)
);

CREATE TABLE IF NOT EXISTS users (
    id               INTEGER GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
    event_id         INTEGER NOT NULL REFERENCES events(id) ON DELETE CASCADE,
    name             {text} NOT NULL,
    email            {text} NOT NULL,
    token_hash       {text} NOT NULL UNIQUE,
    seat             {text},
    paid             INTEGER NOT NULL DEFAULT 0,
    created_at       {text} NOT NULL DEFAULT {now},
    seat_selected_at {text},
    paid_at          {text},
    paid_amount_cents INTEGER,
    reserved_at      {text},
    reserved_ip_hash {text},
    lang             {text},
    confirm_code_hash {text},
    confirm_until    {text},
    email_confirmed_at {text},
    access_code_hash {text},
    reminder_sent_at {text},
    UNIQUE (event_id, email),
    UNIQUE (event_id, seat)
);

CREATE TABLE IF NOT EXISTS settings (
    key   {text} PRIMARY KEY,
    value {text} NOT NULL
);

CREATE TABLE IF NOT EXISTS user_tokens (
    token_hash {text} PRIMARY KEY,
    user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at {text} NOT NULL DEFAULT {now}
);

CREATE TABLE IF NOT EXISTS login_codes (
    code_hash  {text} PRIMARY KEY,
    user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    expires_at DOUBLE PRECISION NOT NULL
);

CREATE TABLE IF NOT EXISTS admin_users (
    id            INTEGER GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
    name          {text} NOT NULL,
    name_key      {text} NOT NULL UNIQUE,
    password_hash {text} NOT NULL,
    created_at    {text} NOT NULL DEFAULT {now},
    created_by    {text} NOT NULL DEFAULT '',
    password_changed_at {text},
    last_login_at {text},
    notify_prefs  {text},
    notify_email  {text},
    notify_lang   {text},
    webhook_url   {text},
    webhook_secret {text}
);

CREATE TABLE IF NOT EXISTS admin_sessions (
    token_hash       {text} PRIMARY KEY,
    actor            {text} NOT NULL,
    admin_id         INTEGER REFERENCES admin_users(id) ON DELETE CASCADE,
    password_tag     {text} NOT NULL,
    created_at       DOUBLE PRECISION NOT NULL,
    last_seen        DOUBLE PRECISION NOT NULL
);

CREATE TABLE IF NOT EXISTS audit_log (
    id      BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
    ts      {text} NOT NULL DEFAULT {now},
    actor   {text} NOT NULL,
    action  {text} NOT NULL,
    details {text} NOT NULL DEFAULT ''
);

-- SQLite addresses these rows by their implicit rowid; PostgreSQL needs a column
CREATE TABLE IF NOT EXISTS rate_events (
    id     BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    bucket {text} NOT NULL,
    key    {text} NOT NULL,
    ts     DOUBLE PRECISION NOT NULL
);
CREATE INDEX IF NOT EXISTS rate_events_lookup ON rate_events (bucket, key, ts);

CREATE TABLE IF NOT EXISTS mail_outbox (
    id         BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
    user_id    INTEGER REFERENCES users(id) ON DELETE CASCADE,
    recipient  {text} NOT NULL,
    kind       {text} NOT NULL,
    subject    {text} NOT NULL,
    body_text  {text} NOT NULL,
    body_html  {text} NOT NULL,
    created_at {text} NOT NULL DEFAULT {now},
    claimed_at DOUBLE PRECISION,
    attempts   INTEGER NOT NULL DEFAULT 0,
    sent_at    {text},
    last_error {text}
);
CREATE INDEX IF NOT EXISTS mail_outbox_pending ON mail_outbox (sent_at, id);

CREATE TABLE IF NOT EXISTS webhook_outbox (
    id         BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
    admin_id   INTEGER NOT NULL REFERENCES admin_users(id) ON DELETE CASCADE,
    kind       {text} NOT NULL,
    payload    {text} NOT NULL,
    created_at {text} NOT NULL DEFAULT {now},
    claimed_at DOUBLE PRECISION,
    attempts   INTEGER NOT NULL DEFAULT 0,
    sent_at    {text},
    last_error {text}
);
CREATE INDEX IF NOT EXISTS webhook_outbox_pending ON webhook_outbox (sent_at, id);
""".format(text='TEXT COLLATE "C"',
           now="(to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS'))")

# arbitrary constant: the one advisory lock all writers take ("LANP")
PG_WRITE_LOCK = 0x4C414E50


def utc_now(hours: float = 0) -> str:
    """The current UTC time (plus ``hours``) as stored in the ``*_at`` columns,
    the same text SQLite's ``datetime('now')`` produces."""
    return (datetime.now(timezone.utc) + timedelta(hours=hours)).strftime("%Y-%m-%d %H:%M:%S")


def database_target(config) -> str:
    """``DATABASE_URL`` (PostgreSQL) if set, else the SQLite path ``DATABASE``."""
    return config.get("DATABASE_URL") or config["DATABASE"]


def is_postgres(target: str) -> bool:
    return target.startswith(("postgres://", "postgresql://"))


class SqliteConnection(sqlite3.Connection):
    dialect = "sqlite"
    rowid = "rowid"

    def insert(self, sql: str, params=()) -> int:
        """Run an INSERT and return the new row's id."""
        return self.execute(sql, params).lastrowid

    def begin_write(self) -> None:
        self.execute("BEGIN IMMEDIATE")

    def begin_snapshot(self) -> None:
        self.execute("BEGIN")

    def columns(self, table: str) -> set:
        return {row[1] for row in self.execute(f"PRAGMA table_info({table})")}


class PgRow:
    """A result row like ``sqlite3.Row``: ``row["name"]``, ``row[0]``, ``dict(row)``."""

    __slots__ = ("_index", "_values")

    def __init__(self, index: dict, values):
        self._index = index
        self._values = values

    def __getitem__(self, key):
        return self._values[self._index[key] if isinstance(key, str) else key]

    def keys(self):
        return list(self._index)

    def __iter__(self):
        return iter(self._values)

    def __len__(self):
        return len(self._values)

    def __repr__(self):
        return f"PgRow({dict(zip(self._index, self._values))!r})"


def _pg_row_factory(cursor):
    index = {}
    for i, column in enumerate(cursor.description or ()):
        index.setdefault(column.name, i)  # duplicate names: the first wins, as in SQLite
    return lambda values: PgRow(index, values)


_SQL_TOKENS = re.compile(r"'(?:[^']|'')*'|\"(?:[^\"]|\"\")*\"|\?|%")
_DML = re.compile(r"\s*(INSERT|UPDATE|DELETE|REPLACE)\b", re.IGNORECASE)


@lru_cache(maxsize=512)
def pg_sql(sql: str) -> str:
    """``?`` placeholders to psycopg's ``%s``. A ``?`` inside quotes stays text; every
    ``%`` is doubled, inside quotes too (psycopg reads ``%`` everywhere)."""
    def swap(m):
        token = m.group()
        return "%s" if token == "?" else token.replace("%", "%%")
    return _SQL_TOKENS.sub(swap, sql)


class PgConnection:
    """psycopg connection with the ``sqlite3`` interface the app uses.

    It runs in autocommit mode and opens transactions itself, the way Python's
    ``sqlite3`` does: a write statement outside a transaction starts one (and
    takes the write lock) that lasts until ``commit()``. Plain reads outside a
    transaction run on their own.
    """

    dialect = "postgresql"
    rowid = "id"

    def __init__(self, url: str):
        self._conn = psycopg.connect(url, autocommit=True, row_factory=_pg_row_factory)
        # like SQLite's busy timeout: give up instead of waiting forever for the lock
        self._conn.execute("SET lock_timeout = '10s'")

    @property
    def in_transaction(self) -> bool:
        return self._conn.info.transaction_status != psycopg.pq.TransactionStatus.IDLE

    def _autobegin(self, sql: str) -> None:
        if not self.in_transaction and _DML.match(sql):
            self.begin_write()

    def execute(self, sql: str, params=None):
        self._autobegin(sql)
        if params is None:
            return self._conn.execute(sql)
        return self._conn.execute(pg_sql(sql), params)

    def executemany(self, sql: str, seq_of_params):
        self._autobegin(sql)
        cur = self._conn.cursor()
        cur.executemany(pg_sql(sql), list(seq_of_params))
        return cur

    def executescript(self, script: str) -> None:
        self._conn.execute(script)

    def insert(self, sql: str, params=()) -> int:
        return self.execute(sql + " RETURNING id", params).fetchone()[0]

    def begin_write(self) -> None:
        self._conn.execute("BEGIN")
        self._conn.execute("SELECT pg_advisory_xact_lock(%s)", (PG_WRITE_LOCK,))

    def begin_snapshot(self) -> None:
        self._conn.execute("BEGIN ISOLATION LEVEL REPEATABLE READ")

    def commit(self) -> None:
        if self.in_transaction:
            self._conn.execute("COMMIT")

    def rollback(self) -> None:
        if self.in_transaction:
            self._conn.execute("ROLLBACK")

    def columns(self, table: str) -> set:
        rows = self.execute(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema = current_schema() AND table_name = ?", (table,))
        return {row[0] for row in rows}

    def close(self) -> None:
        self._conn.close()


def connect(target: str):
    if is_postgres(target):
        if psycopg is None:
            raise RuntimeError("DATABASE_URL points to PostgreSQL, but psycopg is not installed "
                               "(pip install 'psycopg[binary]').")
        return PgConnection(target)
    conn = sqlite3.connect(target, timeout=10, factory=SqliteConnection)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def get_db():
    if "db" not in g:
        g.db = connect(database_target(current_app.config))
    return g.db


# NUL can't be stored in PostgreSQL text; a lone UTF-16 surrogate (\ud800 in JSON)
# is no character at all and can't be encoded as UTF-8 for either database
_UNSTORABLE = re.compile("[\x00\ud800-\udfff]")


def has_unstorable_text(value) -> bool:
    """Any string (or key) at any depth with NUL or a lone surrogate. Iterative:
    json.loads accepts nesting deeper than Python's recursion limit allows a recursive walk."""
    pending = [value]
    while pending:
        item = pending.pop()
        if isinstance(item, str):
            if _UNSTORABLE.search(item):
                return True
        elif isinstance(item, dict):
            pending.extend(item.keys())
            pending.extend(item.values())
        elif isinstance(item, list):
            pending.extend(item)
    return False


@contextmanager
def write_transaction():
    """Run a read-modify-write sequence atomically across worker processes.

    The write lock is taken up front (``BEGIN IMMEDIATE`` in SQLite, an advisory
    lock in PostgreSQL), so everything read inside the block is still current
    when the block commits. Code inside must not call ``commit()`` itself.
    """
    db = get_db()
    if db.in_transaction:
        db.commit()
    db.begin_write()
    try:
        yield db
    except BaseException:
        db.rollback()
        raise
    db.commit()


@contextmanager
def read_snapshot():
    """Run several reads against one consistent database state.

    In SQLite the deferred transaction takes the shared lock at the first read
    and keeps it until the block ends, so no writer can commit in between; in
    PostgreSQL a REPEATABLE READ transaction reads from one snapshot. Keep the
    block short and free of writes.
    """
    db = get_db()
    if db.in_transaction:
        db.commit()
    db.begin_snapshot()
    try:
        yield db
    finally:
        db.commit()


def close_db(_exc=None) -> None:
    conn = g.pop("db", None)
    if conn is not None:
        conn.close()


LEGACY_TOKENS_COPIED = "_legacy_tokens_copied"
MAIL_USER_COLUMNS = ("lang", "confirm_code_hash", "confirm_until", "email_confirmed_at",
                     "access_code_hash", "reminder_sent_at")
ADMIN_NOTIFY_COLUMNS = ("notify_prefs", "notify_email", "notify_lang", "webhook_url", "webhook_secret")


def _migrate(db) -> None:
    """Create the schema and bring databases created by older versions up to date.

    Several workers may start at once: the write lock is taken before the
    schema is inspected, so a worker that waited sees the migrated schema.
    (PostgreSQL also creates its tables under that lock: parallel ``CREATE
    TABLE IF NOT EXISTS`` can collide there.) PostgreSQL support is newer than
    every legacy layout, so the SQLite-only rebuild steps never run there.
    """
    from .settings import DEFAULTS

    sqlite = db.dialect == "sqlite"
    if db.in_transaction:
        db.commit()
    if sqlite:
        # rebuilding the users table must not cascade into user_tokens/login_codes;
        # this pragma cannot change inside a transaction
        db.execute("PRAGMA foreign_keys = OFF")
    db.begin_write()
    try:
        if not sqlite:
            db.executescript(PG_SCHEMA)
        columns = db.columns("users")
        if "reserved_at" not in columns:
            db.execute("ALTER TABLE users ADD COLUMN reserved_at TEXT")
            db.execute(
                "UPDATE users SET reserved_at = seat_selected_at WHERE seat IS NOT NULL AND paid = 0"
            )
        if "reserved_ip_hash" not in columns:
            db.execute("ALTER TABLE users ADD COLUMN reserved_ip_hash TEXT")
        if "paid_amount_cents" not in columns:
            db.execute("ALTER TABLE users ADD COLUMN paid_amount_cents INTEGER")
            # best guess for payments confirmed before amounts were stored
            db.execute(
                "UPDATE users SET paid_amount_cents = COALESCE("
                "  (SELECT CAST(value AS INTEGER) FROM settings WHERE key = 'amount_cents'), ?) "
                "WHERE paid = 1",
                (int(DEFAULTS["amount_cents"]),),
            )
        # Every user's original device token keeps working: copied once from the
        # legacy column. Only once, or a token a participant revoked (logout) would
        # come back at the next start.
        if not db.execute("SELECT 1 FROM settings WHERE key = ?", (LEGACY_TOKENS_COPIED,)).fetchone():
            # (WHERE true: SQLite needs it to parse ON CONFLICT after a SELECT)
            db.execute(
                "INSERT INTO user_tokens (token_hash, user_id, created_at) "
                "SELECT token_hash, id, created_at FROM users WHERE true ON CONFLICT DO NOTHING"
            )
            db.execute("INSERT INTO settings (key, value) VALUES (?, '1') ON CONFLICT DO NOTHING",
                       (LEGACY_TOKENS_COPIED,))
        _migrate_to_events(db, DEFAULTS, columns)
        # email features (mail.py); read the columns again, the rebuild above may have run
        columns = db.columns("users")
        for name in MAIL_USER_COLUMNS:
            if name not in columns:
                db.execute(f"ALTER TABLE users ADD COLUMN {name} TEXT")
        db.execute("CREATE INDEX IF NOT EXISTS users_confirm_code ON users (confirm_code_hash)")
        if "admin_id" not in db.columns("admin_sessions"):
            db.execute("ALTER TABLE admin_sessions ADD COLUMN admin_id INTEGER "
                       "REFERENCES admin_users(id) ON DELETE CASCADE")
        db.execute("CREATE INDEX IF NOT EXISTS users_access_code ON users (access_code_hash)")
        admin_columns = db.columns("admin_users")
        for name in ADMIN_NOTIFY_COLUMNS:
            if name not in admin_columns:
                db.execute(f"ALTER TABLE admin_users ADD COLUMN {name} TEXT")
        _anonymize_logged_ips(db)
        if sqlite:
            problems = db.execute("PRAGMA foreign_key_check").fetchall()
            if problems:
                raise RuntimeError(f"Migration left broken references: {problems[:5]}")
    except BaseException:
        db.rollback()
        if sqlite:
            db.execute("PRAGMA foreign_keys = ON")
        raise
    db.commit()
    if sqlite:
        db.execute("PRAGMA foreign_keys = ON")


def _anonymize_logged_ips(db) -> None:
    """Older versions logged the full client IP of admin logins; keep only the
    network, as new entries do (see security.anonymized_ip)."""
    from .security import anonymized_ip

    rows = db.execute(
        "SELECT id, details FROM audit_log WHERE action IN ('admin.login', 'admin.login_failed') "
        "AND details LIKE ?", ('%"ip": %',)).fetchall()
    for row in rows:
        details = json.loads(row["details"])
        if "ip" not in details:
            continue
        details["network"] = anonymized_ip(str(details.pop("ip")))
        db.execute("UPDATE audit_log SET details = ? WHERE id = ?",
                   (json.dumps(details, ensure_ascii=False), row["id"]))


PER_EVENT_KEYS = ("layout",)  # besides settings.DEFAULTS
# the registration_opens value the admins were last notified about (notifications.py)
OPENED_NOTIFIED = "_opened_notified"


def _migrated_opening(db, event_id: int) -> str:
    """When registration "opened" for a migrated event.

    Registration has been open so far, so normally that is now and the event
    stays open. An event that has already ended is archived instead, with a
    valid window: registration opens at its start (or a day before its end).
    """
    from datetime import datetime, timedelta

    from .events import local_now

    def stored(key):
        row = db.execute("SELECT value FROM event_settings WHERE event_id = ? AND key = ?",
                         (event_id, key)).fetchone()
        try:
            return datetime.fromisoformat(row["value"]) if row and row["value"] else None
        except ValueError:
            return None

    now = local_now().replace(second=0)
    end = stored("event_end")
    if end is None or end > now:
        return now.strftime("%Y-%m-%dT%H:%M")
    start = stored("event_start")
    opens = start if start is not None and start < end else end - timedelta(days=1)
    return opens.strftime("%Y-%m-%dT%H:%M")


def _migrate_to_events(db, defaults: dict, user_columns: set) -> None:
    """Single-event databases: everything becomes event 1, which stays open.

    A fresh database gets its first event the same way, so the app works
    right after installation (registration still needs an event code).
    """
    if db.execute("SELECT 1 FROM events LIMIT 1").fetchone() is None:
        event_id = db.insert("INSERT INTO events DEFAULT VALUES")
        keys = [*defaults, *PER_EVENT_KEYS]
        marks = ",".join("?" * len(keys))
        db.execute(
            f"INSERT INTO event_settings (event_id, key, value) "
            f"SELECT ?, key, value FROM settings WHERE key IN ({marks})",
            (event_id, *keys),
        )
        db.execute(f"DELETE FROM settings WHERE key IN ({marks})", keys)
        db.execute(
            "INSERT INTO event_settings (event_id, key, value) VALUES (?, 'registration_opens', ?) "
            "ON CONFLICT DO NOTHING",
            (event_id, _migrated_opening(db, event_id)),
        )
        # its registration "opened" at installation: nobody needs a notification for that
        db.execute(
            "INSERT INTO event_settings (event_id, key, value) "
            "SELECT event_id, ?, value FROM event_settings WHERE event_id = ? AND key = 'registration_opens' "
            "ON CONFLICT DO NOTHING", (OPENED_NOTIFIED, event_id))
    if "event_id" not in user_columns:  # SQLite only (see _migrate)
        first = db.execute("SELECT MIN(id) FROM events").fetchone()[0]
        # SQLite cannot change UNIQUE constraints in place: rebuild the table
        create = SCHEMA.split("CREATE TABLE IF NOT EXISTS users", 1)[1].split(";", 1)[0]
        db.execute("CREATE TABLE users_new" + create)
        copied = ("id, name, email, token_hash, seat, paid, created_at, seat_selected_at, "
                  "paid_at, paid_amount_cents, reserved_at, reserved_ip_hash")
        db.execute(f"INSERT INTO users_new (event_id, {copied}) SELECT ?, {copied} FROM users", (first,))
        db.execute("DROP TABLE users")
        db.execute("ALTER TABLE users_new RENAME TO users")


def init_db(app) -> None:
    with app.app_context():
        db = get_db()
        if db.dialect == "sqlite":
            db.executescript(SCHEMA)
        _migrate(db)
        close_db()
    app.teardown_appcontext(close_db)
