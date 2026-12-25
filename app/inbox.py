"""Fetches new mail and saves it before anything else happens to it."""

import json
import logging
from collections.abc import Callable
from datetime import datetime, timedelta

from app.clock import from_text, real_now, to_text
from app.db import Database
from app.mailbox.base import Mailbox, PositionExpired

log = logging.getLogger(__name__)


OVERLAP = timedelta(hours=1)
"""A full check goes back a little further than needed. Mail we already have is skipped."""


class Inbox:
    def __init__(
        self, database: Database, mailbox: Mailbox, real: Callable[[], datetime] = real_now
    ) -> None:
        self._database = database
        self._mailbox = mailbox
        self._real = real

    def check(self) -> int:
        """Returns how many new emails were saved. Raises if the mailbox cannot be read."""
        address = self._mailbox.address()
        now = to_text(self._real())  # before asking, so nothing falls between two checks
        with self._database.transaction() as db:
            saved = db.execute(
                "SELECT * FROM mail_position WHERE address = ?", (address,)
            ).fetchone()
        if saved is None:  # the first time, start from now and leave older mail alone
            self._save_position(address, self._mailbox.current_position(), now)
            return 0

        try:
            new = self._mailbox.fetch_since(saved["position"])
        except PositionExpired:
            log.info(
                "The agent was away too long for the list of changes. Checking all recent mail"
            )
            since = from_text(saved["checked_at"]) - OVERLAP
            new = self._mailbox.fetch_after(max(since, from_text(saved["started_at"])))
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
            self._save_position(address, new.position, now)
        return added

    def _save_position(self, address: str, position: str, now: str) -> None:
        with self._database.transaction() as db:
            db.execute(
                "INSERT INTO mail_position (address, position, started_at, checked_at)"
                " VALUES (?, ?, ?, ?) ON CONFLICT (address)"
                " DO UPDATE SET position = excluded.position, checked_at = excluded.checked_at",
                (address, position, now, now),
            )
