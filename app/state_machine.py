"""Every change to an invoice happens here, whether the agent or a person asks for it.

The rules, in short:
- An invoice is being chased, waiting for a promised date, in front of a person, or finished.
- Every change and its reason are saved together in the activity log, or not at all.
- Only a person closes a handoff. Later replies update it, but never remove it.
"""

import sqlite3
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from enum import StrEnum

from app.clock import Clock, from_text, india_date, to_text
from app.db import Database
from app.formats import rupees
from app.invoices_file import InvoiceRow
from app.playbook import Playbook


class Status(StrEnum):
    CHASING = "chasing"
    PROMISED = "promised"
    DISPUTED = "disputed"
    AWAITING_CONFIRMATION = "awaiting_confirmation"
    NEEDS_REVIEW = "needs_review"
    PAID = "paid"
    CLOSED = "closed"


FINISHED = {Status.PAID, Status.CLOSED}
WITH_A_PERSON = {Status.DISPUTED, Status.AWAITING_CONFIRMATION, Status.NEEDS_REVIEW}

ALLOWED_MOVES: dict[Status, set[Status]] = {
    Status.CHASING: {Status.PROMISED, Status.PAID, *WITH_A_PERSON},
    Status.PROMISED: {Status.CHASING, Status.PAID, *WITH_A_PERSON},
    Status.DISPUTED: {
        Status.CHASING,
        Status.PROMISED,
        Status.AWAITING_CONFIRMATION,
        Status.PAID,
        Status.CLOSED,
    },
    Status.AWAITING_CONFIRMATION: {
        Status.CHASING,
        Status.PROMISED,
        Status.DISPUTED,
        Status.PAID,
    },
    Status.NEEDS_REVIEW: {
        Status.CHASING,
        Status.PROMISED,
        Status.DISPUTED,
        Status.AWAITING_CONFIRMATION,
        Status.PAID,
        Status.CLOSED,
    },
    Status.PAID: set(),
    Status.CLOSED: set(),
}


class HandoffReason(StrEnum):
    SAYS_PAID = "says_paid"
    DISPUTE = "dispute"
    PROMISE_PASSED = "promise_passed"
    NO_REPLY = "no_reply"
    NO_COMMITMENT = "no_commitment"
    ASKED_TO_STOP = "asked_to_stop"
    NEW_CONTACT = "new_contact"
    UNREADABLE = "unreadable"
    EMAIL_FAILED = "email_failed"


class ReplyKind(StrEnum):
    PROMISE = "promise"
    DISPUTE = "dispute"
    PAID = "paid"
    STOP = "stop"
    NEW_CONTACT = "new_contact"
    UNREADABLE = "unreadable"
    OTHER = "other"


class PersonAction(StrEnum):
    RECORD_PAYMENT = "record_payment"
    NOT_RECEIVED = "not_received"
    RESOLVE = "resolve"
    RESUME = "resume"
    CLOSE = "close"


ACTIONS: dict[Status, set[PersonAction]] = {
    Status.CHASING: {PersonAction.RECORD_PAYMENT},
    Status.PROMISED: {PersonAction.RECORD_PAYMENT},
    Status.DISPUTED: {PersonAction.RESOLVE, PersonAction.CLOSE, PersonAction.RECORD_PAYMENT},
    Status.AWAITING_CONFIRMATION: {PersonAction.RECORD_PAYMENT, PersonAction.NOT_RECEIVED},
    Status.NEEDS_REVIEW: {PersonAction.RESUME, PersonAction.CLOSE, PersonAction.RECORD_PAYMENT},
    Status.PAID: set(),
    Status.CLOSED: set(),
}

PAUSES_CHASING = {
    ReplyKind.STOP: (HandoffReason.ASKED_TO_STOP, "The customer asked us to stop emailing"),
    ReplyKind.NEW_CONTACT: (HandoffReason.NEW_CONTACT, "The customer gave a different contact"),
    ReplyKind.UNREADABLE: (HandoffReason.UNREADABLE, "The agent could not understand the reply"),
}


ALREADY_WITH_A_PERSON = "A person is already handling this"


class NotAllowed(Exception):
    """The action does not fit the invoice as it is now. Nothing was changed."""


@dataclass(frozen=True)
class Instalment:
    due_on: date
    amount_inr: int | None = None
    """None means whatever is left."""


@dataclass(frozen=True)
class Reply:
    """What a customer said about one invoice, already checked."""

    kind: ReplyKind
    words: str
    promises: tuple[Instalment, ...] = ()
    paid_inr: int | None = None
    """For a payment: how much they say they paid. None means they did not say."""
    reference: str | None = None
    note: str = ""
    """Anything else worth knowing, in full sentences."""


@dataclass(frozen=True)
class Invoice:
    invoice_no: str
    customer: str
    contact_name: str
    contact_email: str
    due_date: date
    amount_inr: int
    outstanding_inr: int
    status: Status
    round: int
    next_step: int | None
    next_action_at: datetime | None
    replied_this_round: bool


@dataclass(frozen=True)
class Handoff:
    reason: HandoffReason
    customer_words: str | None


class Invoices:
    def __init__(
        self, database: Database, clock: Clock, playbook: Playbook, silence_days: int = 3
    ) -> None:
        self._database = database
        self._clock = clock
        self._playbook = playbook
        self._silence = timedelta(days=silence_days)

    # Reading

    def get(self, invoice_no: str) -> Invoice:
        with self._database.transaction() as db:
            return self._load(db, invoice_no)

    def open_handoff(self, invoice_no: str) -> Handoff | None:
        with self._database.transaction() as db:
            row = db.execute(
                "SELECT reason, customer_words FROM handoff"
                " WHERE invoice_no = ? AND closed_at IS NULL",
                (invoice_no,),
            ).fetchone()
        return Handoff(HandoffReason(row["reason"]), row["customer_words"]) if row else None

    # The agent

    def add(self, rows: Iterable[InvoiceRow]) -> int:
        """Adds invoices we do not have yet and starts chasing them. Returns how many."""
        added = 0
        with self._database.transaction() as db:
            for row in rows:
                if db.execute(
                    "SELECT 1 FROM invoice WHERE invoice_no = ?", (row.invoice_no,)
                ).fetchone():
                    continue
                db.execute(
                    "INSERT INTO customer (name, contact_name, contact_email) VALUES (?, ?, ?)"
                    " ON CONFLICT (name) DO NOTHING",
                    (row.customer, row.contact_name, row.contact_email),
                )
                db.execute(
                    "INSERT INTO invoice (invoice_no, customer_id, invoice_date, due_date,"
                    " amount_inr, status, round, next_step, next_action_at)"
                    " SELECT ?, id, ?, ?, ?, ?, 1, 1, ? FROM customer WHERE name = ?",
                    (
                        row.invoice_no,
                        row.invoice_date.isoformat(),
                        row.due_date.isoformat(),
                        row.amount_inr,
                        Status.CHASING,
                        self._now_text(),
                        row.customer,
                    ),
                )
                self._log(
                    db,
                    row.invoice_no,
                    actor="agent",
                    action="Started chasing",
                    reason=f"{rupees(row.amount_inr)} was due on {row.due_date:%d %b %Y}",
                    to=Status.CHASING,
                )
                added += 1
        return added

    def record_sent(self, invoice_no: str, step: int) -> None:
        """Notes that a playbook email went out, and plans what comes next."""
        with self._database.transaction() as db:
            invoice = self._load(db, invoice_no)
            if invoice.status is not Status.CHASING or invoice.next_step != step:
                raise NotAllowed(f"{invoice_no} is not waiting for step {step}")
            wait = self._playbook.wait_after(step)
            due = self._clock.now() + (self._silence if wait is None else wait)
            db.execute(
                "UPDATE invoice SET next_step = ?, next_action_at = ? WHERE invoice_no = ?",
                (None if wait is None else step + 1, to_text(due), invoice_no),
            )
            name = self._playbook.steps[step - 1].name
            self._log(
                db,
                invoice_no,
                actor="agent",
                action=f"Sent email: {name}",
                reason=f"Step {step} of {len(self._playbook.steps)} was due",
            )

    def email_failed(self, invoice_no: str, problem: str) -> None:
        """Hands over an invoice we cannot reach, because trying again would not help."""
        with self._database.transaction() as db:
            invoice = self._load(db, invoice_no)
            if invoice.status is Status.CHASING:
                self._hand_over(db, invoice, HandoffReason.EMAIL_FAILED, None)
                self._move(db, invoice, Status.NEEDS_REVIEW, "agent", problem)
            else:
                self._log(db, invoice_no, "agent", "Email failed", problem)

    def note(
        self,
        invoice_no: str | None,
        action: str,
        reason: str,
        actor: str = "agent",
        words: str | None = None,
    ) -> None:
        """Records something that was done without changing an invoice."""
        with self._database.transaction() as db:
            self._log(db, invoice_no, actor, action, reason, words=words)

    def apply_reply(self, invoice_no: str, reply: Reply) -> Status:
        with self._database.transaction() as db:
            invoice = self._load(db, invoice_no)
            if invoice.status in FINISHED:
                self._log_reply(db, invoice, reply, f"The invoice is already {invoice.status}")
                return invoice.status
            db.execute(
                "UPDATE invoice SET replied_this_round = 1 WHERE invoice_no = ?", (invoice_no,)
            )
            match reply.kind:
                case ReplyKind.OTHER:
                    reason = _explained("Nothing to act on, so nothing changes", reply)
                    self._log_reply(db, invoice, reply, reason)
                case ReplyKind.PROMISE:
                    self._promise(db, invoice, reply)
                case ReplyKind.DISPUTE:
                    self._hand_over(db, invoice, HandoffReason.DISPUTE, reply.words)
                    reason = _explained("The customer disputes the invoice", reply)
                    self._move(db, invoice, Status.DISPUTED, "agent", reason, words=reply.words)
                case ReplyKind.PAID:
                    self._claim_payment(db, invoice, reply)
                case ReplyKind.STOP | ReplyKind.NEW_CONTACT | ReplyKind.UNREADABLE:
                    self._pause(db, invoice, reply)
            return self._load(db, invoice_no).status

    def pass_time(self) -> None:
        """Hands over invoices whose promised date has passed or whose playbook has run out."""
        now = self._clock.now()
        with self._database.transaction() as db:
            self._break_promises(db, today=india_date(now))
            finished = db.execute(
                "SELECT invoice_no FROM invoice"
                " WHERE status = ? AND next_step IS NULL AND next_action_at <= ?"
                " AND invoice_no NOT IN (SELECT invoice_no FROM held_back)"
                " ORDER BY invoice_no",
                (Status.CHASING, to_text(now)),
            ).fetchall()
            for row in finished:
                invoice = self._load(db, row["invoice_no"])
                if invoice.replied_this_round:
                    handoff = HandoffReason.NO_COMMITMENT
                    reason = "The playbook ended. The customer replied, but promised nothing"
                else:
                    handoff = HandoffReason.NO_REPLY
                    reason = "The playbook ended and the customer never replied"
                words = self._last_words(db, invoice) if invoice.replied_this_round else None
                self._hand_over(db, invoice, handoff, words)
                self._move(db, invoice, Status.NEEDS_REVIEW, "agent", reason)

    # A person

    def record_payment(
        self,
        invoice_no: str,
        amount_inr: int | None = None,
        settles_in_full: bool = False,
        note: str | None = None,
    ) -> Status:
        """Records money received. No amount means everything outstanding.

        A smaller amount can still settle the invoice, for example after tax was deducted.
        """
        with self._database.transaction() as db:
            invoice = self._load_for(db, invoice_no, PersonAction.RECORD_PAYMENT)
            amount = invoice.outstanding_inr if amount_inr is None else amount_inr
            if not 0 < amount <= invoice.outstanding_inr:
                raise NotAllowed(
                    f"The amount must be between Rs 1 and {rupees(invoice.outstanding_inr)}"
                )
            self._confirm_claim(db, invoice_no, amount)
            left = invoice.outstanding_inr - amount
            reason = f"Received {rupees(amount)}"

            if left == 0 or settles_in_full:
                if left:
                    reason += f", accepted as full payment ({rupees(left)} short)"
                self._settle_promises(db, invoice_no, still_owed=0)
                self._close_handoff(db, invoice_no, PersonAction.RECORD_PAYMENT, note)
                self._move(db, invoice, Status.PAID, "person", _with_note(reason, note))
                return Status.PAID

            reason = _with_note(f"{reason}, {rupees(left)} still to pay", note)
            self._settle_promises(db, invoice_no, still_owed=left)
            if invoice.status in {Status.CHASING, Status.DISPUTED}:  # the rest is still unsettled
                self._move(db, invoice, invoice.status, "person", reason)
                return invoice.status
            self._close_handoff(db, invoice_no, PersonAction.RECORD_PAYMENT, note)
            return self._continue(db, invoice, reason)

    def not_received(self, invoice_no: str, note: str | None = None) -> Status:
        with self._database.transaction() as db:
            invoice = self._load_for(db, invoice_no, PersonAction.NOT_RECEIVED)
            db.execute(
                "UPDATE payment SET state = 'not_received'"
                " WHERE invoice_no = ? AND state = 'claimed'",
                (invoice_no,),
            )
            self._close_handoff(db, invoice_no, PersonAction.NOT_RECEIVED, note)
            reason = _with_note("The payment was not received, so chasing resumes", note)
            self._move(db, invoice, Status.CHASING, "person", reason)
            return Status.CHASING

    def resolve_dispute(self, invoice_no: str, note: str | None = None) -> Status:
        return self._resume(invoice_no, PersonAction.RESOLVE, "The dispute is resolved", note)

    def resume(self, invoice_no: str, note: str | None = None) -> Status:
        return self._resume(invoice_no, PersonAction.RESUME, "A person chose to continue", note)

    def close(self, invoice_no: str, note: str | None = None) -> Status:
        with self._database.transaction() as db:
            invoice = self._load_for(db, invoice_no, PersonAction.CLOSE)
            note = (note or "").strip() or None
            if note is None and invoice.status is Status.NEEDS_REVIEW:
                raise NotAllowed("Closing this invoice needs a note")
            self._end_promises(db, invoice_no, "cancelled")
            self._close_handoff(db, invoice_no, PersonAction.CLOSE, note)
            reason = _with_note("A person closed the invoice", note)
            self._move(db, invoice, Status.CLOSED, "person", reason)
            return Status.CLOSED

    # Handling replies

    def _promise(self, db: sqlite3.Connection, invoice: Invoice, reply: Reply) -> None:
        plan = self._save_promises(db, invoice, reply, already_paid=0)
        reason = "The customer promised " + " and ".join(
            f"{rupees(amount)} by {due_on:%d %b %Y}" for due_on, amount in plan
        )
        reason = _explained(reason, reply)
        if invoice.status in WITH_A_PERSON:
            self._update_words(db, invoice.invoice_no, reply.words)
            self._log_reply(db, invoice, reply, f"{reason} {ALREADY_WITH_A_PERSON}")
        else:
            self._move(db, invoice, Status.PROMISED, "agent", reason, words=reply.words)

    def _claim_payment(self, db: sqlite3.Connection, invoice: Invoice, reply: Reply) -> None:
        db.execute(
            "UPDATE payment SET state = 'replaced' WHERE invoice_no = ? AND state = 'claimed'",
            (invoice.invoice_no,),
        )
        db.execute(
            "INSERT INTO payment (invoice_no, claimed_inr, reference, state)"
            " VALUES (?, ?, ?, 'claimed')",
            (invoice.invoice_no, reply.paid_inr, reply.reference),
        )
        amount = rupees(reply.paid_inr) if reply.paid_inr else "the invoice"
        reason = f"The customer says they paid {amount}"
        if reply.reference:
            reason += f" (reference {reply.reference})"
        if reply.promises:
            plan = self._save_promises(db, invoice, reply, already_paid=reply.paid_inr or 0)
            for due_on, promised in plan:
                reason += f", and will pay {rupees(promised)} by {due_on:%d %b %Y}"
        reason = _explained(reason, reply)
        self._hand_over(db, invoice, HandoffReason.SAYS_PAID, reply.words)
        self._move(db, invoice, Status.AWAITING_CONFIRMATION, "agent", reason, words=reply.words)

    def _pause(self, db: sqlite3.Connection, invoice: Invoice, reply: Reply) -> None:
        handoff, reason = PAUSES_CHASING[reply.kind]
        reason = _explained(reason, reply)
        if invoice.status in WITH_A_PERSON:
            self._update_words(db, invoice.invoice_no, reply.words)
            self._log_reply(db, invoice, reply, f"{reason} {ALREADY_WITH_A_PERSON}")
            return
        self._hand_over(db, invoice, handoff, reply.words)
        self._move(db, invoice, Status.NEEDS_REVIEW, "agent", reason, words=reply.words)

    # Promises and payments

    def _save_promises(
        self, db: sqlite3.Connection, invoice: Invoice, reply: Reply, already_paid: int
    ) -> list[tuple[date, int]]:
        """Replaces earlier promises. Never promises more than is left to pay."""
        if not reply.promises:
            raise ValueError("a promise needs a date")
        if sum(item.amount_inr is None for item in reply.promises) > 1:
            raise ValueError("only one instalment can leave out its amount")
        self._end_promises(db, invoice.invoice_no, "replaced")

        left = max(invoice.outstanding_inr - already_paid, 0)
        amounts: dict[Instalment, int] = {}
        ordered = sorted(reply.promises, key=lambda item: item.due_on)
        for item in sorted(ordered, key=lambda item: item.amount_inr is None):  # "the rest" last
            amounts[item] = left if item.amount_inr is None else min(item.amount_inr, left)
            left -= amounts[item]
        plan = [(item.due_on, amounts[item]) for item in ordered if amounts[item] > 0]
        db.executemany(
            "INSERT INTO promise (invoice_no, due_on, amount_inr, customer_words, state)"
            " VALUES (?, ?, ?, ?, 'open')",
            [(invoice.invoice_no, due.isoformat(), amount, reply.words) for due, amount in plan],
        )
        return plan

    def _settle_promises(self, db: sqlite3.Connection, invoice_no: str, still_owed: int) -> None:
        """Marks promises as kept, earliest first, until what is promised fits what is owed.

        A payment for a part that was never promised therefore leaves the promises alone.
        """
        rows = db.execute(
            "SELECT id, amount_inr - received_inr AS unpaid FROM promise"
            " WHERE invoice_no = ? AND state IN ('open', 'broken') ORDER BY due_on, id",
            (invoice_no,),
        ).fetchall()
        excess = sum(row["unpaid"] for row in rows) - still_owed
        for row in rows:
            if excess <= 0:
                break
            received = min(excess, row["unpaid"])
            excess -= received
            db.execute(
                "UPDATE promise SET received_inr = received_inr + ?,"
                " state = CASE WHEN ? THEN 'kept' ELSE state END WHERE id = ?",
                (received, received == row["unpaid"], row["id"]),
            )

    def _confirm_claim(self, db: sqlite3.Connection, invoice_no: str, amount: int) -> None:
        updated = db.execute(
            "UPDATE payment SET state = 'confirmed', confirmed_inr = ?"
            " WHERE invoice_no = ? AND state = 'claimed'",
            (amount, invoice_no),
        )
        if updated.rowcount == 0:  # money arrived without the customer telling us
            db.execute(
                "INSERT INTO payment (invoice_no, confirmed_inr, state) VALUES (?, ?, 'confirmed')",
                (invoice_no, amount),
            )

    def _break_promises(self, db: sqlite3.Connection, today: date) -> None:
        """A promise is good until the end of its day in India."""
        late = db.execute(
            "SELECT * FROM promise WHERE state = 'open' AND due_on < ? ORDER BY due_on, id",
            (today.isoformat(),),
        ).fetchall()
        for row in late:
            db.execute("UPDATE promise SET state = 'broken' WHERE id = ?", (row["id"],))
            invoice = self._load(db, row["invoice_no"])
            unpaid = rupees(row["amount_inr"] - row["received_inr"])
            due_on = date.fromisoformat(row["due_on"])
            reason = f"{unpaid} promised by {due_on:%d %b %Y} has not been confirmed"
            if invoice.status is Status.PROMISED:
                self._hand_over(db, invoice, HandoffReason.PROMISE_PASSED, row["customer_words"])
                self._move(db, invoice, Status.NEEDS_REVIEW, "agent", reason)
            else:
                self._log(db, invoice.invoice_no, "agent", "Promise passed", reason)

    def _end_promises(self, db: sqlite3.Connection, invoice_no: str, state: str) -> None:
        db.execute(
            "UPDATE promise SET state = ? WHERE invoice_no = ? AND state IN ('open', 'broken')",
            (state, invoice_no),
        )

    # Continuing after a person has decided

    def _resume(
        self, invoice_no: str, action: PersonAction, reason: str, note: str | None
    ) -> Status:
        with self._database.transaction() as db:
            invoice = self._load_for(db, invoice_no, action)
            reason = _with_note(reason, note)
            claimed = db.execute(
                "SELECT 1 FROM payment WHERE invoice_no = ? AND state = 'claimed'", (invoice_no,)
            ).fetchone()
            words = self._last_words(db, invoice) if claimed else None
            self._close_handoff(db, invoice_no, action, note)
            if claimed:  # never chase someone whose payment nobody has checked
                self._hand_over(db, invoice, HandoffReason.SAYS_PAID, words)
                reason += ". The customer also says they paid, so that is checked next"
                self._move(db, invoice, Status.AWAITING_CONFIRMATION, "person", reason)
                return Status.AWAITING_CONFIRMATION
            return self._continue(db, invoice, reason)

    def _continue(self, db: sqlite3.Connection, invoice: Invoice, reason: str) -> Status:
        """Waits if there is a promise still to come and none is late. Otherwise chases."""
        states = {
            row["state"]
            for row in db.execute(
                "SELECT state FROM promise WHERE invoice_no = ? AND state IN ('open', 'broken')",
                (invoice.invoice_no,),
            )
        }
        if states == {"open"}:
            reason += ". Waiting for the promised date"
            self._move(db, invoice, Status.PROMISED, "person", reason)
            return Status.PROMISED
        self._move(db, invoice, Status.CHASING, "person", f"{reason}. Chasing starts again")
        return Status.CHASING

    # The one place a status changes

    def _move(
        self,
        db: sqlite3.Connection,
        invoice: Invoice,
        to: Status,
        actor: str,
        reason: str,
        words: str | None = None,
    ) -> None:
        if to is not invoice.status:
            if to not in ALLOWED_MOVES[invoice.status]:
                raise NotAllowed(f"{invoice.invoice_no} cannot go from {invoice.status} to {to}")
            if to is Status.CHASING:
                self._end_promises(db, invoice.invoice_no, "cancelled")
                db.execute(
                    "UPDATE invoice SET status = ?, round = round + 1, next_step = 1,"
                    " next_action_at = ?, replied_this_round = 0 WHERE invoice_no = ?",
                    (to, self._now_text(), invoice.invoice_no),
                )
            else:
                db.execute(
                    "UPDATE invoice SET status = ?, next_step = NULL, next_action_at = NULL"
                    " WHERE invoice_no = ?",
                    (to, invoice.invoice_no),
                )
        if words is not None:
            action = "Read reply"
        else:
            action = "Status changed" if to is not invoice.status else "Payment recorded"
        self._log(
            db,
            invoice.invoice_no,
            actor,
            action,
            reason,
            came_from=invoice.status,
            to=to,
            words=words,
        )

    # Handoffs and the activity log

    def _hand_over(
        self, db: sqlite3.Connection, invoice: Invoice, reason: HandoffReason, words: str | None
    ) -> None:
        db.execute(
            "INSERT INTO handoff (invoice_no, reason, customer_words, opened_at)"
            " VALUES (?, ?, ?, ?)"
            " ON CONFLICT (invoice_no) WHERE closed_at IS NULL"
            " DO UPDATE SET reason = excluded.reason, customer_words = excluded.customer_words",
            (invoice.invoice_no, reason, words, self._now_text()),
        )

    def _update_words(self, db: sqlite3.Connection, invoice_no: str, words: str) -> None:
        db.execute(
            "UPDATE handoff SET customer_words = ? WHERE invoice_no = ? AND closed_at IS NULL",
            (words, invoice_no),
        )

    def _close_handoff(
        self, db: sqlite3.Connection, invoice_no: str, resolution: PersonAction, note: str | None
    ) -> None:
        handoff = self.open_handoff(invoice_no)
        db.execute(
            "UPDATE handoff SET closed_at = ?, resolution = ?, note = ?"
            " WHERE invoice_no = ? AND closed_at IS NULL",
            (self._now_text(), resolution, note, invoice_no),
        )
        if (
            handoff
            and handoff.reason is HandoffReason.ASKED_TO_STOP
            and resolution is not PersonAction.RESUME
        ):
            self._ask_about_the_others(db, invoice_no, handoff.customer_words)

    def _ask_about_the_others(
        self, db: sqlite3.Connection, invoice_no: str, words: str | None
    ) -> None:
        """Finishing one invoice is not permission to email the customer about the others."""
        others = db.execute(
            "SELECT invoice_no FROM invoice WHERE status = ? AND invoice_no <> ?"
            " AND customer_id = (SELECT customer_id FROM invoice WHERE invoice_no = ?)"
            " ORDER BY invoice_no",
            (Status.CHASING, invoice_no, invoice_no),
        ).fetchall()
        for row in others:
            other = self._load(db, row["invoice_no"])
            self._hand_over(db, other, HandoffReason.ASKED_TO_STOP, words)
            reason = f"The customer asked us to stop emailing, in a reply about {invoice_no}"
            self._move(db, other, Status.NEEDS_REVIEW, "agent", reason)

    def _log_reply(
        self, db: sqlite3.Connection, invoice: Invoice, reply: Reply, reason: str
    ) -> None:
        self._log(db, invoice.invoice_no, "agent", "Read reply", reason, words=reply.words)

    def _log(
        self,
        db: sqlite3.Connection,
        invoice_no: str | None,
        actor: str,
        action: str,
        reason: str,
        came_from: Status | None = None,
        to: Status | None = None,
        words: str | None = None,
    ) -> None:
        db.execute(
            "INSERT INTO activity"
            " (at, actor, action, invoice_no, from_status, to_status, reason, customer_words)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (self._now_text(), actor, action, invoice_no, came_from, to, reason, words),
        )

    # Small helpers

    def _now_text(self) -> str:
        return to_text(self._clock.now())

    def _last_words(self, db: sqlite3.Connection, invoice: Invoice) -> str | None:
        row = db.execute(
            "SELECT customer_words FROM activity"
            " WHERE invoice_no = ? AND customer_words IS NOT NULL ORDER BY id DESC LIMIT 1",
            (invoice.invoice_no,),
        ).fetchone()
        return row["customer_words"] if row else None

    def _load_for(self, db: sqlite3.Connection, invoice_no: str, action: PersonAction) -> Invoice:
        invoice = self._load(db, invoice_no)
        if action not in ACTIONS[invoice.status]:
            raise NotAllowed(f"{invoice_no} is {invoice.status}, so this no longer applies")
        return invoice

    def _load(self, db: sqlite3.Connection, invoice_no: str) -> Invoice:
        row = db.execute(
            "SELECT *, amount_inr - (SELECT coalesce(sum(confirmed_inr), 0) FROM payment"
            " WHERE payment.invoice_no = invoice.invoice_no) AS outstanding_inr"
            " FROM invoice JOIN customer ON customer.id = customer_id WHERE invoice_no = ?",
            (invoice_no,),
        ).fetchone()
        if row is None:
            raise NotAllowed(f"There is no invoice {invoice_no}")
        return Invoice(
            invoice_no=row["invoice_no"],
            customer=row["name"],
            contact_name=row["contact_name"],
            contact_email=row["contact_email"],
            due_date=date.fromisoformat(row["due_date"]),
            amount_inr=row["amount_inr"],
            outstanding_inr=0 if row["status"] == Status.PAID else row["outstanding_inr"],
            status=Status(row["status"]),
            round=row["round"],
            next_step=row["next_step"],
            next_action_at=from_text(row["next_action_at"]) if row["next_action_at"] else None,
            replied_this_round=bool(row["replied_this_round"]),
        )


def _explained(reason: str, reply: Reply) -> str:
    return f"{reason}. {reply.note}" if reply.note else reason


def _with_note(reason: str, note: str | None) -> str:
    return f"{reason}. Note: {note}" if note else reason
