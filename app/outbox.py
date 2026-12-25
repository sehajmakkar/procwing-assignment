"""Sends playbook emails, and does everything it can to never send one twice.

An email is saved as "sending" before it goes out. If the program stops, or the answer is lost,
that record stays. A minute later we look in the Sent folder: if the email is there it is marked
as sent, and if not it may be written again.
"""

import secrets
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from app.clock import Clock, from_text, real_now, to_text
from app.db import Database
from app.emails import write_email
from app.mailbox.base import (
    EmailRefused,
    Mailbox,
    OutgoingEmail,
    SentEmail,
)
from app.playbook import Playbook
from app.state_machine import Invoices, Status

CHECK_AFTER = timedelta(seconds=60)
"""Longer than a send can take, so we never look while it is still on its way."""


@dataclass(frozen=True)
class _Attempt:
    id: int
    invoice_no: str
    round: int
    step: int
    marker: str
    tried_at: datetime


class Outbox:
    def __init__(
        self,
        database: Database,
        clock: Clock,
        invoices: Invoices,
        playbook: Playbook,
        mailbox: Mailbox,
        customer_inbox: str,
        daily_limit: int,
        real: Callable[[], datetime] = real_now,
    ) -> None:
        self._database = database
        self._clock = clock
        self._invoices = invoices
        self._playbook = playbook
        self._mailbox = mailbox
        self._customer_inbox = customer_inbox
        self._daily_limit = daily_limit
        self._real = real

    def settle_unsure(self) -> None:
        """Finds out what happened to emails we never got an answer about."""
        with self._database.transaction() as db:
            rows = db.execute(
                "SELECT * FROM outbound_email WHERE state = 'sending' AND tried_at <= ?"
                " ORDER BY id",
                (to_text(self._real() - CHECK_AFTER),),
            ).fetchall()
        for row in rows:
            attempt = _attempt(row)
            sent = self._mailbox.find_sent(attempt.marker, attempt.tried_at)
            if sent:
                self._mark_sent(attempt, sent)
            else:
                self._mark_not_sent(attempt, "It was not in the Sent folder")

    def send_next(self) -> bool:
        """Sends the email that has waited longest. Returns False if nothing may be sent.

        If the mailbox itself fails, the email may still have gone out. The error is passed on,
        and settle_unsure finds out later.
        """
        address = self._mailbox.address()
        with self._database.transaction() as db:
            invoice_no = self._next_due(db)
            if invoice_no is None or self.sent_today() >= self._daily_limit:
                return False
            attempt, email = self._save_attempt(db, invoice_no, address)
        try:
            sent = self._mailbox.send(email)
        except EmailRefused as error:
            with self._database.transaction():
                self._mark_not_sent(attempt, str(error))
                self._invoices.email_failed(invoice_no, f"The email could not be sent: {error}")
            return False
        self._mark_sent(attempt, sent)
        return True

    def sent_today(self) -> int:
        """Emails in the last 24 real hours. Those we are unsure about count too."""
        with self._database.transaction() as db:
            count: int = db.execute(
                "SELECT count(*) FROM outbound_email WHERE state <> 'not_sent' AND tried_at > ?",
                (to_text(self._real() - timedelta(days=1)),),
            ).fetchone()[0]
        return count

    def _next_due(self, db: sqlite3.Connection) -> str | None:
        """Leaves out invoices with an unread reply, or an email we are unsure about."""
        row = db.execute(
            "SELECT invoice_no FROM invoice"
            " WHERE status = ? AND next_step IS NOT NULL AND next_action_at <= ?"
            " AND invoice_no NOT IN (SELECT invoice_no FROM waiting_reply)"
            " AND NOT EXISTS (SELECT 1 FROM outbound_email AS email"
            "  WHERE email.invoice_no = invoice.invoice_no AND email.state <> 'not_sent'"
            "  AND email.round = invoice.round AND email.step = invoice.next_step)"
            " ORDER BY next_action_at, invoice_no LIMIT 1",
            (Status.CHASING, to_text(self._clock.now())),
        ).fetchone()
        return row["invoice_no"] if row else None

    def _save_attempt(
        self, db: sqlite3.Connection, invoice_no: str, address: str
    ) -> tuple[_Attempt, OutgoingEmail]:
        invoice = self._invoices.get(invoice_no)
        step = invoice.next_step
        assert step is not None  # noqa: S101 - _next_due only returns invoices with a step
        # The random part keeps markers from an earlier database from being mistaken for this one.
        marker = f"{invoice_no}/{invoice.round}/{step}/{secrets.token_hex(4)}"
        email = write_email(self._playbook, invoice, step, address, self._customer_inbox, marker)
        row = db.execute(
            "INSERT INTO outbound_email"
            " (invoice_no, round, step, marker, to_address, subject, body, tried_at, state)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'sending') RETURNING *",
            (
                invoice_no,
                invoice.round,
                step,
                marker,
                email.to,
                email.subject,
                email.body,
                to_text(self._real()),
            ),
        ).fetchone()
        return _attempt(row), email

    def _mark_sent(self, attempt: _Attempt, sent: SentEmail) -> None:
        with self._database.transaction() as db:
            db.execute(
                "UPDATE outbound_email SET state = 'sent', message_id = ?, thread_id = ?"
                " WHERE id = ?",
                (sent.id, sent.thread_id, attempt.id),
            )
            invoice = self._invoices.get(attempt.invoice_no)
            expected = (Status.CHASING, attempt.round, attempt.step)
            if (invoice.status, invoice.round, invoice.next_step) == expected:
                self._invoices.record_sent(attempt.invoice_no, attempt.step)
            else:
                name = self._playbook.steps[attempt.step - 1].name
                self._invoices.note(
                    attempt.invoice_no,
                    f"Sent email: {name}",
                    f"Step {attempt.step} was already on its way when the invoice changed",
                )

    def _mark_not_sent(self, attempt: _Attempt, problem: str) -> None:
        with self._database.transaction() as db:
            db.execute(
                "UPDATE outbound_email SET state = 'not_sent', problem = ? WHERE id = ?",
                (problem, attempt.id),
            )


def _attempt(row: sqlite3.Row) -> _Attempt:
    return _Attempt(
        id=row["id"],
        invoice_no=row["invoice_no"],
        round=row["round"],
        step=row["step"],
        marker=row["marker"],
        tried_at=from_text(row["tried_at"]),
    )
