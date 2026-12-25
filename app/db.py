"""The SQLite database and its versioned changes."""

import sqlite3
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
]


class Database:
    def __init__(self, path: Path) -> None:
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        self._migrate()

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        """Everything inside is saved together, or not at all."""
        connection = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        connection.row_factory = sqlite3.Row
        try:
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute("BEGIN IMMEDIATE")
            try:
                yield connection
            except BaseException:
                connection.execute("ROLLBACK")
                raise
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
