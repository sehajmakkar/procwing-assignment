"""Fetches new mail and saves it before anything else happens to it."""

import json

from app.clock import to_text
from app.db import Database
from app.mailbox.base import Mailbox


class Inbox:
    def __init__(self, database: Database, mailbox: Mailbox) -> None:
        self._database = database
        self._mailbox = mailbox

    def check(self) -> int:
        """Returns how many new emails were saved. Raises if the mailbox cannot be read."""
        address = self._mailbox.address()
        with self._database.transaction() as db:
            saved = db.execute(
                "SELECT position FROM mail_position WHERE address = ?", (address,)
            ).fetchone()
        if saved is None:  # the first time, start from now and leave older mail alone
            self._save_position(address, self._mailbox.current_position())
            return 0

        new = self._mailbox.fetch_since(saved["position"])
        added = 0
        with self._database.transaction() as db:  # the mail and the position, or neither
            for email in new.emails:
                added += db.execute(
                    "INSERT INTO incoming_email"
                    " (message_id, thread_id, sender, recipients, subject, text, received_at,"
                    " delivery) VALUES (?, ?, ?, ?, ?, ?, ?, ?)"
                    " ON CONFLICT (message_id) DO NOTHING",
                    (
                        email.id,
                        email.thread_id,
                        email.sender,
                        json.dumps(email.recipients),
                        email.subject,
                        email.text,
                        to_text(email.received_at),
                        email.delivery,
                    ),
                ).rowcount
            self._save_position(address, new.position)
        return added

    def _save_position(self, address: str, position: str) -> None:
        with self._database.transaction() as db:
            db.execute(
                "INSERT INTO mail_position VALUES (?, ?)"
                " ON CONFLICT (address) DO UPDATE SET position = excluded.position",
                (address, position),
            )
