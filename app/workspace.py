"""What the workspace page shows, and what a person can do from it.

The page holds no rules. It is told what to show and which actions fit, and asks for them here.
"""

import sqlite3
from datetime import date, datetime
from typing import Annotated, Any

from fastapi import APIRouter, FastAPI, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, StringConstraints

from app.clock import from_text, india_date
from app.db import Database
from app.formats import long_date, rupees
from app.playbook import Playbook
from app.replies import Replies, ReplyState
from app.state_machine import (
    ACTIONS,
    WITH_A_PERSON,
    HandoffReason,
    Invoices,
    NotAllowed,
    PersonAction,
    Status,
)

WHY = {
    HandoffReason.SAYS_PAID: "Says paid",
    HandoffReason.DISPUTE: "Dispute",
    HandoffReason.PROMISE_PASSED: "Promise date passed",
    HandoffReason.NO_REPLY: "No reply",
    HandoffReason.NO_COMMITMENT: "Replied, but promised nothing",
    HandoffReason.ASKED_TO_STOP: "Asked us to stop",
    HandoffReason.NEW_CONTACT: "Gave a different contact",
    HandoffReason.UNREADABLE: "Reply not understood",
    HandoffReason.EMAIL_FAILED: "Email could not be delivered",
}
HOLDS_BACK_THE_CUSTOMER = {HandoffReason.ASKED_TO_STOP, HandoffReason.UNREADABLE}


class InvoiceView(BaseModel):
    invoice_no: str
    customer: str
    contact_name: str
    amount_inr: int
    outstanding_inr: int
    due_date: date
    status: Status
    next: str
    """What happens next, in words. Empty when the invoice is finished."""
    actions: list[PersonAction]
    seen: int
    """The newest thing that happened to this invoice. Actions send it back, see Act."""


class PromiseView(BaseModel):
    due_on: date
    amount_inr: int


class AttentionItem(InvoiceView):
    reason: HandoffReason
    why: str
    details: str
    """What the agent noted when it handed the invoice over."""
    customer_words: str | None
    waiting_since: datetime
    claimed_inr: int | None
    reference: str | None
    promises: list[PromiseView]
    close_needs_note: bool
    also_on_hold: list[str]
    """Other invoices of this customer that get no email until this is decided."""


class UnmatchedReply(BaseModel):
    message_id: str
    customer: str | None
    text: str
    why: str
    received_at: datetime
    invoices: list[str]
    """The invoices it could be about."""


class Attention(BaseModel):
    invoices: list[AttentionItem]
    replies: list[UnmatchedReply]


class ActivityEntry(BaseModel):
    id: int
    at: datetime
    actor: str
    action: str
    invoice_no: str | None
    customer: str | None
    from_status: Status | None
    to_status: Status | None
    reason: str
    customer_words: str | None


class ActivityPage(BaseModel):
    entries: list[ActivityEntry]
    older: int | None
    """Ask for entries before this one to see more. None when there are no more."""


Note = Annotated[str, StringConstraints(strip_whitespace=True, max_length=1000)]


class Act(BaseModel):
    seen: int
    """What the person was looking at. If anything has happened since, nothing is changed.

    This is what makes a second click harmless, and stops a decision based on old information.
    """
    note: Note | None = None


class RecordPayment(Act):
    amount_inr: int = Field(gt=0)
    settles_in_full: bool | None = None
    """Needed when the amount is smaller than what is owed."""


class ChooseInvoice(BaseModel):
    invoice_no: str


class Dismiss(BaseModel):
    note: Note


class Done(BaseModel):
    status: Status


class Workspace:
    def __init__(
        self, database: Database, invoices: Invoices, replies: Replies, playbook: Playbook
    ) -> None:
        self._database = database
        self._invoices = invoices
        self._replies = replies
        self._playbook = playbook

    # What the page shows

    def invoices(self) -> list[InvoiceView]:
        with self._database.transaction() as db:
            held_back = {row["invoice_no"] for row in db.execute("SELECT * FROM held_back")}
            return [
                InvoiceView(**self._common(db, row["invoice_no"], held_back))
                for row in db.execute("SELECT invoice_no FROM invoice ORDER BY invoice_no")
            ]

    def attention(self) -> Attention:
        """Everything waiting for a person, longest wait first."""
        with self._database.transaction() as db:
            handoffs = db.execute(
                "SELECT * FROM handoff WHERE closed_at IS NULL ORDER BY opened_at, invoice_no"
            ).fetchall()
            return Attention(
                invoices=[self._attention_item(db, row) for row in handoffs],
                replies=self._unmatched_replies(db),
            )

    def activity(
        self, before: int | None = None, invoice_no: str | None = None, limit: int = 50
    ) -> ActivityPage:
        """Newest first."""
        with self._database.transaction() as db:
            rows = db.execute(
                "SELECT activity.*, customer.name AS customer FROM activity"
                " LEFT JOIN invoice USING (invoice_no)"
                " LEFT JOIN customer ON customer.id = customer_id"
                " WHERE (:before IS NULL OR activity.id < :before)"
                " AND (:invoice_no IS NULL OR activity.invoice_no = :invoice_no)"
                " ORDER BY activity.id DESC LIMIT :limit",
                {"before": before, "invoice_no": invoice_no, "limit": limit + 1},
            ).fetchall()
        entries = [ActivityEntry.model_validate(dict(row)) for row in rows[:limit]]
        return ActivityPage(entries=entries, older=entries[-1].id if len(rows) > limit else None)

    # What a person can do

    def record_payment(self, invoice_no: str, asked: RecordPayment) -> Status:
        with self._database.transaction() as db:
            self._check_unchanged(db, invoice_no, asked.seen)
            smaller = asked.amount_inr < self._invoices.get(invoice_no).outstanding_inr
            if smaller and asked.settles_in_full is None:
                raise NotAllowed("Say whether this settles the invoice or the rest is still owed")
            return self._invoices.record_payment(
                invoice_no, asked.amount_inr, bool(asked.settles_in_full), asked.note or None
            )

    def act(self, invoice_no: str, action: PersonAction, asked: Act) -> Status:
        do = {
            PersonAction.NOT_RECEIVED: self._invoices.not_received,
            PersonAction.RESOLVE: self._invoices.resolve_dispute,
            PersonAction.RESUME: self._invoices.resume,
            PersonAction.CLOSE: self._invoices.close,
        }[action]
        with self._database.transaction() as db:
            self._check_unchanged(db, invoice_no, asked.seen)
            return do(invoice_no, asked.note or None)

    def _check_unchanged(self, db: sqlite3.Connection, invoice_no: str, seen: int) -> None:
        if _newest(db, invoice_no) != seen:
            raise NotAllowed(
                f"Something new happened on {invoice_no}, so nothing was changed."
                " Look at it again before you decide"
            )

    # Putting the views together

    def _common(
        self, db: sqlite3.Connection, invoice_no: str, held_back: set[str]
    ) -> dict[str, Any]:
        invoice = self._invoices.get(invoice_no)
        return {
            "invoice_no": invoice_no,
            "customer": invoice.customer,
            "contact_name": invoice.contact_name,
            "amount_inr": invoice.amount_inr,
            "outstanding_inr": invoice.outstanding_inr,
            "due_date": invoice.due_date,
            "status": invoice.status,
            "next": self._next(db, invoice_no, invoice_no in held_back),
            "actions": _in_order(invoice.status),
            "seen": _newest(db, invoice_no),
        }

    def _next(self, db: sqlite3.Connection, invoice_no: str, held_back: bool) -> str:
        invoice = self._invoices.get(invoice_no)
        if invoice.status in WITH_A_PERSON:
            handoff = self._invoices.open_handoff(invoice_no)
            return f"Waiting for a person: {WHY[handoff.reason]}" if handoff else ""
        if invoice.status is Status.PROMISED:
            promises = _open_promises(db, invoice_no)
            return "Waiting for " + " and ".join(
                f"{rupees(item.amount_inr)} by {long_date(item.due_on)}" for item in promises
            )
        if invoice.status is Status.CHASING:
            if held_back:
                return "On hold until a reply from this customer is dealt with"
            assert invoice.next_action_at is not None  # noqa: S101
            when = long_date(india_date(invoice.next_action_at))
            if invoice.next_step is None:
                return f"Goes to a person on {when} if nothing is promised"
            return f"{self._playbook.steps[invoice.next_step - 1].name}, due {when}"
        return ""

    def _attention_item(self, db: sqlite3.Connection, handoff: sqlite3.Row) -> AttentionItem:
        invoice_no = handoff["invoice_no"]
        reason = HandoffReason(handoff["reason"])
        common = self._common(db, invoice_no, held_back=set())
        details = db.execute(
            "SELECT reason FROM activity WHERE invoice_no = ? AND to_status = ? AND at >= ?"
            " ORDER BY actor = 'agent' DESC, id DESC LIMIT 1",
            (invoice_no, common["status"], handoff["opened_at"]),
        ).fetchone()
        claim = db.execute(
            "SELECT claimed_inr, reference FROM payment WHERE invoice_no = ? AND state = 'claimed'",
            (invoice_no,),
        ).fetchone()
        on_hold = (
            db.execute(
                "SELECT invoice_no FROM invoice WHERE status = ? AND customer_id ="
                " (SELECT customer_id FROM invoice WHERE invoice_no = ?) ORDER BY invoice_no",
                (Status.CHASING, invoice_no),
            ).fetchall()
            if reason in HOLDS_BACK_THE_CUSTOMER
            else []
        )
        return AttentionItem(
            **common,
            reason=reason,
            why=WHY[reason],
            details=details["reason"] if details else "",
            customer_words=handoff["customer_words"],
            waiting_since=from_text(handoff["opened_at"]),
            claimed_inr=claim["claimed_inr"] if claim else None,
            reference=claim["reference"] if claim else None,
            promises=_open_promises(db, invoice_no),
            close_needs_note=common["status"] is Status.NEEDS_REVIEW,
            also_on_hold=[row["invoice_no"] for row in on_hold],
        )

    def _unmatched_replies(self, db: sqlite3.Connection) -> list[UnmatchedReply]:
        replies = db.execute(
            "SELECT incoming_email.*, customer.name AS customer FROM incoming_email"
            " LEFT JOIN customer ON customer.id = customer_id"
            " WHERE state = ? ORDER BY received_at, message_id",
            (ReplyState.UNMATCHED,),
        ).fetchall()
        return [
            UnmatchedReply(
                message_id=reply["message_id"],
                customer=reply["customer"],
                text=reply["new_text"] or "",
                why=reply["match_reason"] or "",
                received_at=from_text(reply["received_at"]),
                invoices=[
                    row["invoice_no"]
                    for row in db.execute(
                        "SELECT invoice_no FROM invoice WHERE :customer IS NULL"
                        " OR customer_id = :customer ORDER BY invoice_no",
                        {"customer": reply["customer_id"]},
                    )
                ],
            )
            for reply in replies
        ]


def _in_order(status: Status) -> list[PersonAction]:
    """The likeliest decision first. A payment comes first only when the customer says they paid."""
    first = status is Status.AWAITING_CONFIRMATION
    return sorted(
        (action for action in PersonAction if action in ACTIONS[status]),
        key=lambda action: action is PersonAction.RECORD_PAYMENT and not first,
    )


def _newest(db: sqlite3.Connection, invoice_no: str) -> int:
    newest: int = db.execute(
        "SELECT coalesce(max(id), 0) FROM activity WHERE invoice_no = ?", (invoice_no,)
    ).fetchone()[0]
    return newest


def _open_promises(db: sqlite3.Connection, invoice_no: str) -> list[PromiseView]:
    return [
        PromiseView(due_on=row["due_on"], amount_inr=row["unpaid"])
        for row in db.execute(
            "SELECT due_on, amount_inr - received_inr AS unpaid FROM promise"
            " WHERE invoice_no = ? AND state = 'open' ORDER BY due_on, id",
            (invoice_no,),
        )
    ]


def add_workspace_routes(app: FastAPI, workspace: Workspace, replies: Replies) -> None:
    api = APIRouter(prefix="/api")

    @app.exception_handler(NotAllowed)
    def not_allowed(_: Request, error: Exception) -> JSONResponse:
        return JSONResponse({"detail": str(error)}, status_code=409)

    @api.get("/attention")
    def attention() -> Attention:
        return workspace.attention()

    @api.get("/invoices")
    def invoices() -> list[InvoiceView]:
        return workspace.invoices()

    @api.get("/activity")
    def activity(
        before: int | None = None,
        invoice_no: str | None = None,
        limit: Annotated[int, Query(ge=1, le=200)] = 50,
    ) -> ActivityPage:
        return workspace.activity(before, invoice_no, limit)

    @api.post("/invoices/{invoice_no}/record_payment")
    def record_payment(invoice_no: str, asked: RecordPayment) -> Done:
        return Done(status=workspace.record_payment(invoice_no, asked))

    @api.post("/invoices/{invoice_no}/not_received")
    def not_received(invoice_no: str, asked: Act) -> Done:
        return Done(status=workspace.act(invoice_no, PersonAction.NOT_RECEIVED, asked))

    @api.post("/invoices/{invoice_no}/resolve")
    def resolve(invoice_no: str, asked: Act) -> Done:
        return Done(status=workspace.act(invoice_no, PersonAction.RESOLVE, asked))

    @api.post("/invoices/{invoice_no}/resume")
    def resume(invoice_no: str, asked: Act) -> Done:
        return Done(status=workspace.act(invoice_no, PersonAction.RESUME, asked))

    @api.post("/invoices/{invoice_no}/close")
    def close(invoice_no: str, asked: Act) -> Done:
        return Done(status=workspace.act(invoice_no, PersonAction.CLOSE, asked))

    @api.post("/replies/{message_id}/choose_invoice", status_code=204)
    def choose_invoice(message_id: str, asked: ChooseInvoice) -> None:
        replies.assign(message_id, asked.invoice_no)

    @api.post("/replies/{message_id}/dismiss", status_code=204)
    def dismiss(message_id: str, asked: Dismiss) -> None:
        replies.dismiss(message_id, asked.note)

    app.include_router(api)
