"""Reads one waiting reply at a time and acts on it.

A reply that cannot be read is tried again, waiting longer each time. If that keeps failing, a
person reads it instead. Until then, that customer gets no other email.
"""

import logging
import sqlite3
from collections.abc import Callable
from datetime import date, datetime, timedelta

from app.checks import decide
from app.clock import from_text, india_date, to_text
from app.db import Database
from app.matcher import INVOICE_NUMBER
from app.reader import (
    BadAnswer,
    KnownInvoice,
    Question,
    Reader,
    ReaderBroken,
    ReaderUnavailable,
)
from app.replies import ReplyState
from app.state_machine import FINISHED, Invoices, NotAllowed, Reply, ReplyKind

BAD_ANSWERS_ALLOWED = 3
FAILED_CALLS_ALLOWED = 8
"""About 20 minutes, with the waits below."""
FIRST_WAIT = timedelta(seconds=15)
LONGEST_WAIT = timedelta(minutes=5)

log = logging.getLogger(__name__)


class ForAPerson(Exception):
    """The reply needs no model to see that a person must read it."""


def check_owner(text: str, other_customers_invoices: set[str]) -> None:
    """A customer who names someone else's invoice made a mistake that a person should see."""
    for number in INVOICE_NUMBER.findall(text):
        if f"INV-{number}" in other_customers_invoices:
            raise ForAPerson(f"The reply names INV-{number}, which is another customer's")


class Understanding:
    def __init__(
        self,
        database: Database,
        invoices: Invoices,
        reader: Reader,
        real: Callable[[], datetime],
        replies_per_minute: int,
    ) -> None:
        self._database = database
        self._invoices = invoices
        self._reader = reader
        self._real = real
        self._gap = timedelta(minutes=1) / replies_per_minute
        self._next_call: datetime | None = None
        self.problem: str | None = None
        """Why replies cannot be read at all, until that is fixed."""

    def read_next(self) -> bool:
        """Reads one reply, if one is due and the pace allows it."""
        now = self._real()
        if self._next_call and now < self._next_call:
            return False
        row = self._next_reply(now)
        if row is None:
            return False

        message_id: str = row["message_id"]
        try:
            question = self._question(row)
            self._next_call = now + self._gap
            answer = self._reader.read(question)
            self.problem = None
            self._apply(message_id, decide(answer, question), answer.text, answer.read_by)
        except ForAPerson as reason:
            self._give_up(message_id, str(reason))
        except ReaderBroken as error:  # not the reply's fault, so it does not count against it
            if self.problem is None:
                log.warning("Replies cannot be read: %s", error)
            self.problem = str(error)
            self._next_call = now + LONGEST_WAIT
        except ReaderUnavailable as error:
            self._try_later(row, "failed_calls", FAILED_CALLS_ALLOWED, str(error))
        except (BadAnswer, NotAllowed, ValueError) as error:
            self._try_later(row, "bad_answers", BAD_ANSWERS_ALLOWED, str(error))
        except sqlite3.OperationalError:  # the disk or the database, so not about this reply
            raise
        except Exception:  # a mistake of ours must not hold up every other customer
            log.exception("A reply could not be processed")
            self._try_later(row, "bad_answers", BAD_ANSWERS_ALLOWED, "It could not be processed")
        return True

    def _next_reply(self, now: datetime) -> sqlite3.Row | None:
        """The oldest reply that is due. A customer's replies are always read in order."""
        with self._database.transaction() as db:
            row: sqlite3.Row | None = db.execute(
                "SELECT * FROM incoming_email AS reply WHERE state = 'matched'"
                " AND (try_again_at IS NULL OR try_again_at <= ?)"
                " AND NOT EXISTS (SELECT 1 FROM incoming_email AS earlier"
                "  WHERE earlier.state = 'matched' AND earlier.customer_id = reply.customer_id"
                "  AND (earlier.received_at, earlier.message_id)"
                "   < (reply.received_at, reply.message_id))"
                " ORDER BY received_at, message_id LIMIT 1",
                (to_text(now),),
            ).fetchone()
        return row

    def _question(self, row: sqlite3.Row) -> Question:
        text: str = row["new_text"].strip()
        if not text:
            raise ForAPerson("The reply has no text. It may hold only a picture or a file")
        with self._database.transaction() as db:
            owners = {
                invoice["invoice_no"]: invoice["customer_id"]
                for invoice in db.execute("SELECT invoice_no, customer_id FROM invoice")
            }
            promised: dict[str, list[date]] = {}
            for promise in db.execute(
                "SELECT invoice_no, due_on FROM promise WHERE state = 'open' ORDER BY due_on"
            ):
                promised.setdefault(promise["invoice_no"], []).append(
                    date.fromisoformat(promise["due_on"])
                )

        check_owner(text, {no for no, owner in owners.items() if owner != row["customer_id"]})
        known = []
        for invoice_no in sorted(no for no, owner in owners.items() if owner == row["customer_id"]):
            invoice = self._invoices.get(invoice_no)
            if invoice.status not in FINISHED or invoice_no == row["invoice_no"]:
                dates = tuple(promised.get(invoice_no, ()))
                known.append(KnownInvoice(invoice_no, invoice.outstanding_inr, dates))
        said_on = india_date(from_text(row["said_at"]))
        return Question(text, row["invoice_no"], tuple(known), said_on)

    def _apply(
        self, message_id: str, decisions: dict[str, Reply], answer: str | None, read_by: str | None
    ) -> None:
        """Saves the answer and every change it leads to, all together."""
        with self._database.transaction() as db:
            updated = db.execute(
                "UPDATE incoming_email SET state = ?, answer = ?, read_by = ?"
                " WHERE message_id = ? AND state = ?",
                (ReplyState.DONE, answer, read_by, message_id, ReplyState.MATCHED),
            )
            if updated.rowcount == 0:
                return
            for invoice_no, reply in decisions.items():
                self._invoices.apply_reply(invoice_no, reply)

    def _give_up(self, message_id: str, reason: str) -> None:
        with self._database.transaction() as db:
            row = db.execute(
                "SELECT * FROM incoming_email WHERE message_id = ?", (message_id,)
            ).fetchone()
            reply = Reply(ReplyKind.UNREADABLE, row["new_text"], note=f"{reason}.")
            self._apply(message_id, {row["invoice_no"]: reply}, None, None)

    def _try_later(self, row: sqlite3.Row, counter: str, allowed: int, problem: str) -> None:
        count = row[counter] + 1
        log.info("A reply about %s could not be read (%s)", row["invoice_no"], problem)
        if count >= allowed:
            self._give_up(row["message_id"], f"{problem}, after {count} tries")
            return
        wait = min(FIRST_WAIT * 2 ** (count - 1), LONGEST_WAIT)
        with self._database.transaction() as db:
            db.execute(
                f"UPDATE incoming_email SET {counter} = ?, try_again_at = ?"  # noqa: S608
                " WHERE message_id = ?",
                (count, to_text(self._real() + wait), row["message_id"]),
            )
