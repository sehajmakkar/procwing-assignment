"""Decides where each new email goes: to an invoice, to a person, or nowhere.

A reply that is matched waits to be understood. Until then, none of that customer's invoices get
another email, because "all three are approved" may cover more than the one it was sent about.
"""

import json
import logging
import sqlite3
from enum import StrEnum

from app.clock import Clock, from_text, to_text
from app.db import Database
from app.mailbox.base import Delivery
from app.matcher import Clue, Match, ReplyFacts, match
from app.quotes import new_text
from app.state_machine import Invoices, NotAllowed

log = logging.getLogger(__name__)


class ReplyState(StrEnum):
    NEW = "new"
    MATCHED = "matched"
    """The invoice is known. Waiting to be understood."""
    UNMATCHED = "unmatched"
    """Waiting for a person to choose the invoice."""
    DONE = "done"
    IGNORED = "ignored"
    DISMISSED = "dismissed"
    """A person decided it is not about an invoice."""


class Replies:
    def __init__(
        self, database: Database, invoices: Invoices, clock: Clock, customer_inbox: str
    ) -> None:
        self._database = database
        self._clock = clock
        self._invoices = invoices
        self._customer_inbox = customer_inbox

    def match_new(self, agent_address: str) -> None:
        with self._database.transaction() as db:
            ids = [
                row["message_id"]
                for row in db.execute(
                    "SELECT message_id FROM incoming_email WHERE state = 'new'"
                    " ORDER BY received_at, message_id"
                )
            ]
        for message_id in ids:
            try:
                self._place(message_id, agent_address)
            except Exception:  # one strange email must not hold up all the others
                log.exception("A reply could not be matched")
                self._to_a_person(message_id, "It could not be processed")

    def assign(self, message_id: str, invoice_no: str) -> None:
        """A person says which invoice an unmatched reply is about."""
        with self._database.transaction() as db:
            self._unmatched(db, message_id)
            invoice = self._invoices.get(invoice_no)
            db.execute(
                "UPDATE incoming_email SET state = ?, invoice_no = ?, matched_by = ?,"
                " customer_id = (SELECT customer_id FROM invoice WHERE invoice_no = ?)"
                " WHERE message_id = ?",
                (ReplyState.MATCHED, invoice_no, Clue.PERSON, invoice_no, message_id),
            )
            self._invoices.note(
                invoice.invoice_no,
                "Matched a reply",
                "A person chose this invoice",
                actor="person",
            )

    def dismiss(self, message_id: str, note: str) -> None:
        """A person says an unmatched reply needs nothing."""
        with self._database.transaction() as db:
            row = self._unmatched(db, message_id)
            if not note.strip():
                raise NotAllowed("Dismissing a reply needs a note")
            db.execute(
                "UPDATE incoming_email SET state = ? WHERE message_id = ?",
                (ReplyState.DISMISSED, message_id),
            )
            self._invoices.note(
                None, "Dismissed a reply", note.strip(), actor="person", words=row["new_text"]
            )

    def _place(self, message_id: str, agent_address: str) -> None:
        with self._database.transaction() as db:
            row = db.execute(
                "SELECT * FROM incoming_email WHERE message_id = ?", (message_id,)
            ).fetchone()
            text = new_text(row["text"])
            facts = ReplyFacts(
                thread_id=row["thread_id"],
                sender=row["sender"],
                recipients=tuple(json.loads(row["recipients"])),
                subject=row["subject"],
                new_text=text,
            )
            found = match(db, facts, agent_address, self._customer_inbox)
            if row["delivery"]:
                self._handle_notice(db, message_id, Delivery(row["delivery"]), found)
            elif not found.related:
                self._ignore(db, message_id, found.reason)
            else:
                self._save(db, message_id, text, found)

    def _save(self, db: sqlite3.Connection, message_id: str, text: str, found: Match) -> None:
        state = ReplyState.MATCHED if found.invoice_no else ReplyState.UNMATCHED
        received_at = db.execute(
            "SELECT received_at FROM incoming_email WHERE message_id = ?", (message_id,)
        ).fetchone()["received_at"]
        db.execute(
            "UPDATE incoming_email SET state = ?, new_text = ?, customer_id = ?, invoice_no = ?,"
            " matched_by = ?, match_reason = ?, said_at = ? WHERE message_id = ?",
            (
                state,
                text,
                found.customer_id,
                found.invoice_no,
                found.clue,
                found.reason,
                to_text(self._clock.at(from_text(received_at))),
                message_id,
            ),
        )
        if found.invoice_no:
            self._invoices.note(found.invoice_no, "Matched a reply", found.reason)
        else:
            self._invoices.note(None, "Could not match a reply", found.reason, words=text)

    def _handle_notice(
        self, db: sqlite3.Connection, message_id: str, delivery: Delivery, found: Match
    ) -> None:
        if found.clue is not Clue.THREAD or found.invoice_no is None:
            self._ignore(db, message_id, "It is a notice from a mail server, not about our email")
            return
        db.execute(
            "UPDATE incoming_email SET state = ?, customer_id = ?, invoice_no = ?, matched_by = ?"
            " WHERE message_id = ?",
            (ReplyState.DONE, found.customer_id, found.invoice_no, found.clue, message_id),
        )
        if delivery is Delivery.FAILED:
            self._invoices.email_failed(
                found.invoice_no, "The email came back, so the customer has not seen it"
            )
        else:
            self._invoices.note(
                found.invoice_no, "Email delayed", "The mail server is still trying to deliver it"
            )

    def _ignore(self, db: sqlite3.Connection, message_id: str, reason: str) -> None:
        """Keeps only the ID, so it is not looked at again. The mailbox may hold private mail."""
        db.execute(
            "UPDATE incoming_email SET state = ?, sender = '', recipients = '[]', subject = '',"
            " text = '', new_text = NULL, match_reason = ? WHERE message_id = ?",
            (ReplyState.IGNORED, reason, message_id),
        )
        self._invoices.note(None, "Ignored an email", reason)

    def _to_a_person(self, message_id: str, reason: str) -> None:
        with self._database.transaction() as db:
            row = db.execute(
                "SELECT text, (SELECT customer_id FROM outbound_email JOIN invoice"
                "  USING (invoice_no) WHERE thread_id = incoming_email.thread_id) AS customer_id"
                " FROM incoming_email WHERE message_id = ?",
                (message_id,),
            ).fetchone()
            self._save(db, message_id, row["text"], Match(None, row["customer_id"], None, reason))

    def _unmatched(self, db: sqlite3.Connection, message_id: str) -> sqlite3.Row:
        row: sqlite3.Row | None = db.execute(
            "SELECT * FROM incoming_email WHERE message_id = ? AND state = ?",
            (message_id, ReplyState.UNMATCHED),
        ).fetchone()
        if row is None:
            raise NotAllowed("This reply has already been handled")
        return row
