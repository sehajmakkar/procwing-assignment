"""A stand-in mailbox kept in the database. It sends nothing to anyone."""

from datetime import UTC, datetime
from email import message_from_bytes, policy

from app.clock import real_now
from app.db import Database
from app.mailbox.base import NewMail, OutgoingEmail, SentEmail
from app.mailbox.message import MARKER_HEADER, build, parse

ADDRESS = "agent@local.test"


class LocalMailbox:
    def __init__(self, database: Database) -> None:
        self._database = database

    def address(self) -> str:
        return ADDRESS

    def send(self, email: OutgoingEmail) -> SentEmail:
        raw = build(email, sender=ADDRESS).as_bytes()
        id = self._save(raw, "sent", thread_id=None)
        return SentEmail(id=id, thread_id=f"thread-{id}")

    def find_sent(self, marker: str, since: datetime) -> SentEmail | None:
        with self._database.transaction() as db:
            rows = db.execute("SELECT * FROM local_message WHERE direction = 'sent'").fetchall()
        for row in rows:
            if message_from_bytes(row["raw"], policy=policy.default)[MARKER_HEADER] == marker:
                return SentEmail(id=str(row["id"]), thread_id=row["thread_id"])
        return None

    def receive(self, raw: bytes, thread_id: str | None = None) -> str:
        """Plays the part of a customer writing to us. Without a thread, it starts a new one."""
        return self._save(raw, "received", thread_id)

    def current_position(self) -> str:
        with self._database.transaction() as db:
            newest = db.execute("SELECT max(id) FROM local_message").fetchone()[0]
        return str(newest or 0)

    def fetch_since(self, position: str) -> NewMail:
        with self._database.transaction() as db:
            rows = db.execute(
                "SELECT * FROM local_message WHERE id > ? ORDER BY id", (int(position),)
            ).fetchall()
        emails = [
            parse(
                row["raw"],
                id=str(row["id"]),
                thread_id=row["thread_id"],
                received_at=datetime.fromtimestamp(row["received_at_ms"] / 1000, UTC),
            )
            for row in rows
            if row["direction"] == "received"
        ]
        return NewMail(emails=emails, position=str(rows[-1]["id"]) if rows else position)

    def fetch_after(self, moment: datetime) -> NewMail:
        with self._database.transaction() as db:
            before = db.execute(
                "SELECT max(id) FROM local_message WHERE received_at_ms < ?",
                (int(moment.timestamp() * 1000),),
            ).fetchone()[0]
        return self.fetch_since(str(before or 0))

    def _save(self, raw: bytes, direction: str, thread_id: str | None) -> str:
        with self._database.transaction() as db:
            cursor = db.execute(
                "INSERT INTO local_message (thread_id, direction, received_at_ms, raw)"
                " VALUES (?, ?, ?, ?)",
                (thread_id or "", direction, int(real_now().timestamp() * 1000), raw),
            )
            if thread_id is None:
                db.execute(
                    "UPDATE local_message SET thread_id = ? WHERE id = ?",
                    (f"thread-{cursor.lastrowid}", cursor.lastrowid),
                )
        return str(cursor.lastrowid)
