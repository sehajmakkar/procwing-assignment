"""The SQLite database and its versioned changes."""

import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

# Each entry runs once, in order. Never edit an entry that has been released: add a new one.
MIGRATIONS = [
    """
    CREATE TABLE gmail_login (
        id INTEGER PRIMARY KEY CHECK (id = 1),
        email TEXT NOT NULL,
        encrypted_refresh_token BLOB NOT NULL,
        problem TEXT
    ) STRICT;

    CREATE TABLE local_message (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        thread_id TEXT NOT NULL,
        direction TEXT NOT NULL CHECK (direction IN ('sent', 'received')),
        received_at_ms INTEGER NOT NULL,
        raw BLOB NOT NULL
    ) STRICT;
    """,
    # Times are UTC text of a fixed length, so they sort correctly. Amounts are whole rupees.
    """
    CREATE TABLE clock (
        id INTEGER PRIMARY KEY CHECK (id = 1),
        real_anchor TEXT NOT NULL,
        agent_anchor TEXT NOT NULL,
        last_seen TEXT NOT NULL,
        speed REAL NOT NULL CHECK (speed > 0),
        paused INTEGER NOT NULL CHECK (paused IN (0, 1))
    ) STRICT;

    CREATE TABLE customer (
        id INTEGER PRIMARY KEY,
        name TEXT NOT NULL UNIQUE,
        contact_name TEXT NOT NULL,
        contact_email TEXT NOT NULL UNIQUE
    ) STRICT;

    CREATE TABLE invoice (
        invoice_no TEXT PRIMARY KEY,
        customer_id INTEGER NOT NULL REFERENCES customer (id),
        invoice_date TEXT NOT NULL,
        due_date TEXT NOT NULL,
        amount_inr INTEGER NOT NULL CHECK (amount_inr > 0),
        status TEXT NOT NULL,
        round INTEGER NOT NULL DEFAULT 0,
        next_step INTEGER,
        next_action_at TEXT,
        replied_this_round INTEGER NOT NULL DEFAULT 0 CHECK (replied_this_round IN (0, 1)),
        CHECK ((status = 'chasing') = (next_action_at IS NOT NULL))
    ) STRICT;

    CREATE TABLE promise (
        id INTEGER PRIMARY KEY,
        invoice_no TEXT NOT NULL REFERENCES invoice (invoice_no),
        due_on TEXT NOT NULL,
        amount_inr INTEGER NOT NULL CHECK (amount_inr > 0),
        received_inr INTEGER NOT NULL DEFAULT 0 CHECK (received_inr BETWEEN 0 AND amount_inr),
        customer_words TEXT NOT NULL,
        state TEXT NOT NULL CHECK (state IN ('open', 'broken', 'kept', 'replaced', 'cancelled'))
    ) STRICT;

    CREATE TABLE payment (
        id INTEGER PRIMARY KEY,
        invoice_no TEXT NOT NULL REFERENCES invoice (invoice_no),
        claimed_inr INTEGER CHECK (claimed_inr > 0),
        confirmed_inr INTEGER CHECK (confirmed_inr > 0),
        reference TEXT,
        state TEXT NOT NULL CHECK (state IN ('claimed', 'confirmed', 'not_received', 'replaced')),
        CHECK ((state = 'confirmed') = (confirmed_inr IS NOT NULL))
    ) STRICT;

    CREATE UNIQUE INDEX one_open_claim ON payment (invoice_no) WHERE state = 'claimed';

    CREATE TABLE handoff (
        id INTEGER PRIMARY KEY,
        invoice_no TEXT NOT NULL REFERENCES invoice (invoice_no),
        reason TEXT NOT NULL,
        customer_words TEXT,
        opened_at TEXT NOT NULL,
        closed_at TEXT,
        resolution TEXT,
        note TEXT
    ) STRICT;

    CREATE UNIQUE INDEX one_open_handoff ON handoff (invoice_no) WHERE closed_at IS NULL;

    CREATE TABLE activity (
        id INTEGER PRIMARY KEY,
        at TEXT NOT NULL,
        actor TEXT NOT NULL CHECK (actor IN ('agent', 'person')),
        action TEXT NOT NULL,
        invoice_no TEXT REFERENCES invoice (invoice_no),
        from_status TEXT,
        to_status TEXT,
        reason TEXT NOT NULL CHECK (reason <> ''),
        customer_words TEXT
    ) STRICT;
    """,
    # Sending and receiving are limited by the real world, so these times are real, not agent time.
    """
    CREATE TABLE outbound_email (
        id INTEGER PRIMARY KEY,
        invoice_no TEXT NOT NULL REFERENCES invoice (invoice_no),
        round INTEGER NOT NULL,
        step INTEGER NOT NULL,
        marker TEXT NOT NULL UNIQUE,
        to_address TEXT NOT NULL,
        subject TEXT NOT NULL,
        body TEXT NOT NULL,
        tried_at TEXT NOT NULL,
        state TEXT NOT NULL CHECK (state IN ('sending', 'sent', 'not_sent')),
        problem TEXT,
        message_id TEXT,
        thread_id TEXT,
        CHECK ((state = 'sent') = (thread_id IS NOT NULL))
    ) STRICT;

    CREATE UNIQUE INDEX one_email_per_step ON outbound_email (invoice_no, round, step)
        WHERE state <> 'not_sent';

    CREATE INDEX sent_thread ON outbound_email (thread_id);

    CREATE TABLE incoming_email (
        message_id TEXT PRIMARY KEY,
        thread_id TEXT NOT NULL,
        sender TEXT NOT NULL,
        recipients TEXT NOT NULL,
        subject TEXT NOT NULL,
        text TEXT NOT NULL,
        received_at TEXT NOT NULL,
        state TEXT NOT NULL DEFAULT 'new'
    ) STRICT;

    CREATE TABLE mail_position (
        address TEXT PRIMARY KEY,
        position TEXT NOT NULL
    ) STRICT;

    CREATE VIEW waiting_reply AS
        SELECT DISTINCT outbound_email.invoice_no
        FROM incoming_email JOIN outbound_email USING (thread_id)
        WHERE incoming_email.state = 'new';
    """,
    # What a reply is about. A customer's replies hold back all of that customer's invoices.
    """
    ALTER TABLE incoming_email ADD COLUMN delivery TEXT;
    ALTER TABLE incoming_email ADD COLUMN new_text TEXT;
    ALTER TABLE incoming_email ADD COLUMN customer_id INTEGER REFERENCES customer (id);
    ALTER TABLE incoming_email ADD COLUMN invoice_no TEXT REFERENCES invoice (invoice_no);
    ALTER TABLE incoming_email ADD COLUMN matched_by TEXT;
    ALTER TABLE incoming_email ADD COLUMN match_reason TEXT;

    DROP VIEW waiting_reply;

    CREATE VIEW waiting_reply AS
        SELECT invoice_no FROM invoice WHERE customer_id IN (
            SELECT customer_id FROM incoming_email WHERE state IN ('matched', 'unmatched')
        )
        UNION
        SELECT outbound_email.invoice_no
        FROM incoming_email JOIN outbound_email USING (thread_id)
        WHERE incoming_email.state = 'new';
    """,
    # When mail was first and last checked, for a full check after a long break.
    # The date only fills in rows saved before these columns existed.
    """
    ALTER TABLE mail_position
        ADD COLUMN started_at TEXT NOT NULL DEFAULT '2026-12-24T00:00:00.000+00:00';
    ALTER TABLE mail_position
        ADD COLUMN checked_at TEXT NOT NULL DEFAULT '2026-12-24T00:00:00.000+00:00';
    """,
    # Understanding replies. said_at is agent time, because "tomorrow" is counted from it.
    # try_again_at is real time, because the model lives in the real world.
    """
    ALTER TABLE incoming_email ADD COLUMN said_at TEXT;
    ALTER TABLE incoming_email ADD COLUMN bad_answers INTEGER NOT NULL DEFAULT 0;
    ALTER TABLE incoming_email ADD COLUMN failed_calls INTEGER NOT NULL DEFAULT 0;
    ALTER TABLE incoming_email ADD COLUMN try_again_at TEXT;
    ALTER TABLE incoming_email ADD COLUMN answer TEXT;
    ALTER TABLE incoming_email ADD COLUMN read_by TEXT;
    UPDATE incoming_email SET said_at = received_at;

    CREATE VIEW held_back AS
        SELECT invoice_no FROM waiting_reply
        UNION
        SELECT invoice_no FROM invoice WHERE customer_id IN (
            SELECT customer_id FROM handoff JOIN invoice USING (invoice_no)
            WHERE closed_at IS NULL AND reason IN ('asked_to_stop', 'unreadable')
        );
    """,
]


class Database:
    def __init__(self, path: Path) -> None:
        self.path = path
        self._current = threading.local()
        path.parent.mkdir(parents=True, exist_ok=True)
        self._migrate()

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        """Everything inside is saved together, or not at all.

        A transaction opened inside another one joins it, so two parts can save as one.
        """
        if outer := getattr(self._current, "connection", None):
            yield outer
            return
        connection = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        connection.row_factory = sqlite3.Row
        try:
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute("BEGIN IMMEDIATE")
            self._current.connection = connection
            try:
                yield connection
            except BaseException:
                connection.execute("ROLLBACK")
                raise
            finally:
                self._current.connection = None
            connection.execute("COMMIT")
        finally:
            connection.close()

    def _migrate(self) -> None:
        with self.transaction() as db:
            version: int = db.execute("PRAGMA user_version").fetchone()[0]
            for number, script in enumerate(MIGRATIONS[version:], start=version + 1):
                for statement in script.split(";"):
                    if statement.strip():
                        db.execute(statement)
                db.execute(f"PRAGMA user_version = {number}")
