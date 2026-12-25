import random
import sqlite3
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta

import pytest

from app.clock import Clock
from app.config import ROOT
from app.db import Database
from app.formats import rupees
from app.invoices_file import InvoiceRow, read_invoices
from app.playbook import load_playbook
from app.state_machine import (
    ACTIONS,
    ALLOWED_MOVES,
    FINISHED,
    WITH_A_PERSON,
    HandoffReason,
    Instalment,
    Invoices,
    NotAllowed,
    PersonAction,
    Reply,
    ReplyKind,
    Status,
)

START = datetime(2026, 12, 21, 3, 30, tzinfo=UTC)  # 9 am in India
DEC_30 = date(2026, 12, 30)
JAN_10 = date(2027, 1, 10)
INV = "INV-1"
AMOUNT = 1000


class World:
    """One invoice, and a clock the test moves by hand."""

    def __init__(self, database: Database) -> None:
        self.moment = START
        self.database = database
        clock = Clock(database, real=lambda: self.moment)
        self.invoices = Invoices(database, clock, load_playbook(ROOT / "playbook.json"))
        row = InvoiceRow(
            "A Co", "Ann", "a@x.com", INV, date(2026, 10, 1), date(2026, 11, 1), AMOUNT
        )
        self.invoices.add([row])

    def wait(self, **time: float) -> None:
        self.moment += timedelta(**time)
        self.invoices.pass_time()

    def wait_until(self, moment: datetime) -> None:
        self.moment = moment
        self.invoices.pass_time()

    def says(self, kind: ReplyKind, words: str = "words", **details: object) -> Status:
        if kind is ReplyKind.PROMISE:
            details.setdefault("promises", (Instalment(DEC_30),))
        return self.invoices.apply_reply(INV, Reply(kind, words, **details))  # type: ignore[arg-type]

    def run_playbook(self) -> None:
        for step, days in ((1, 3), (2, 4), (3, 3)):
            self.invoices.record_sent(INV, step)
            self.wait(days=days)

    @property
    def status(self) -> Status:
        return self.invoices.get(INV).status

    @property
    def handoff(self) -> HandoffReason | None:
        handoff = self.invoices.open_handoff(INV)
        return handoff.reason if handoff else None

    def rows(self, sql: str) -> list[sqlite3.Row]:
        with self.database.transaction() as db:
            return db.execute(sql).fetchall()

    def promises(self) -> list[tuple[str, int, str]]:
        rows = self.rows("SELECT due_on, amount_inr, state FROM promise ORDER BY id")
        return [(row["due_on"], row["amount_inr"], row["state"]) for row in rows]


@pytest.fixture
def world(database: Database) -> World:
    return World(database)


def bring_to(world: World, status: Status) -> None:
    match status:
        case Status.CHASING:
            pass
        case Status.PROMISED:
            world.says(ReplyKind.PROMISE)
        case Status.DISPUTED:
            world.says(ReplyKind.DISPUTE)
        case Status.AWAITING_CONFIRMATION:
            world.says(ReplyKind.PAID)
        case Status.NEEDS_REVIEW:
            world.says(ReplyKind.STOP)
        case Status.PAID:
            world.invoices.record_payment(INV)
        case Status.CLOSED:
            world.says(ReplyKind.DISPUTE)
            world.invoices.close(INV)
    assert world.status is status


# Every status with every kind of reply

C, P, D, A, R = (
    Status.CHASING,
    Status.PROMISED,
    Status.DISPUTED,
    Status.AWAITING_CONFIRMATION,
    Status.NEEDS_REVIEW,
)
AFTER_REPLY = {
    #                      from: chasing promised disputed awaiting review
    ReplyKind.PROMISE: dict(zip((C, P, D, A, R), (P, P, D, A, R), strict=True)),
    ReplyKind.DISPUTE: dict(zip((C, P, D, A, R), (D, D, D, D, D), strict=True)),
    ReplyKind.PAID: dict(zip((C, P, D, A, R), (A, A, A, A, A), strict=True)),
    ReplyKind.STOP: dict(zip((C, P, D, A, R), (R, R, D, A, R), strict=True)),
    ReplyKind.NEW_CONTACT: dict(zip((C, P, D, A, R), (R, R, D, A, R), strict=True)),
    ReplyKind.UNREADABLE: dict(zip((C, P, D, A, R), (R, R, D, A, R), strict=True)),
    ReplyKind.OTHER: dict(zip((C, P, D, A, R), (C, P, D, A, R), strict=True)),
}


@pytest.mark.parametrize("kind", ReplyKind)
@pytest.mark.parametrize("status", Status)
def test_every_reply_in_every_status(world: World, status: Status, kind: ReplyKind) -> None:
    bring_to(world, status)
    before = len(world.rows("SELECT * FROM activity"))

    after = world.says(kind, words="what they said")

    assert after is world.status
    assert after is (status if status in FINISHED else AFTER_REPLY[kind][status])
    assert (world.handoff is not None) == (after in WITH_A_PERSON)
    new = world.rows("SELECT * FROM activity ORDER BY id")[before:]
    assert [row["customer_words"] for row in new] == ["what they said"]


# Every status with every action a person can take


def act(world: World, action: PersonAction) -> Status:
    actions: dict[PersonAction, Callable[[], Status]] = {
        PersonAction.RECORD_PAYMENT: lambda: world.invoices.record_payment(INV),
        PersonAction.NOT_RECEIVED: lambda: world.invoices.not_received(INV),
        PersonAction.RESOLVE: lambda: world.invoices.resolve_dispute(INV),
        PersonAction.RESUME: lambda: world.invoices.resume(INV),
        PersonAction.CLOSE: lambda: world.invoices.close(INV, note="agreed by phone"),
    }
    return actions[action]()


AFTER_ACTION = {
    PersonAction.RECORD_PAYMENT: Status.PAID,
    PersonAction.NOT_RECEIVED: Status.CHASING,
    PersonAction.RESOLVE: Status.CHASING,
    PersonAction.RESUME: Status.CHASING,
    PersonAction.CLOSE: Status.CLOSED,
}


@pytest.mark.parametrize("action", PersonAction)
@pytest.mark.parametrize("status", Status)
def test_every_action_in_every_status(world: World, status: Status, action: PersonAction) -> None:
    bring_to(world, status)
    before = world.rows("SELECT * FROM activity")

    if action not in ACTIONS[status]:
        with pytest.raises(NotAllowed):
            act(world, action)
        assert world.status is status
        assert world.rows("SELECT * FROM activity") == before
        return

    assert act(world, action) is AFTER_ACTION[action] is world.status
    assert world.handoff is None
    newest = world.rows("SELECT * FROM activity ORDER BY id DESC LIMIT 1")[0]
    assert (newest["actor"], newest["to_status"]) == ("person", world.status)


def test_the_brief_allows_what_we_allow() -> None:
    assert ACTIONS[A] >= {PersonAction.RECORD_PAYMENT, PersonAction.NOT_RECEIVED}
    assert ACTIONS[D] >= {PersonAction.RESOLVE, PersonAction.CLOSE}
    assert ACTIONS[R] >= {PersonAction.RESUME, PersonAction.CLOSE}


def test_doing_the_same_thing_twice_is_refused(world: World) -> None:
    world.says(ReplyKind.PAID)
    world.invoices.not_received(INV)

    with pytest.raises(NotAllowed, match="no longer applies"):
        world.invoices.not_received(INV)
    assert world.invoices.get(INV).round == 2


# The playbook


def test_steps_are_planned_from_the_playbook(world: World) -> None:
    invoice = world.invoices.get(INV)
    assert (invoice.next_step, invoice.next_action_at) == (1, START)

    world.invoices.record_sent(INV, 1)
    invoice = world.invoices.get(INV)
    assert (invoice.next_step, invoice.next_action_at) == (2, START + timedelta(days=3))

    with pytest.raises(NotAllowed):
        world.invoices.record_sent(INV, 1)


def test_silence_is_handed_over_three_days_after_the_last_email(world: World) -> None:
    world.invoices.record_sent(INV, 1)
    world.wait(days=3)
    world.invoices.record_sent(INV, 2)
    world.wait(days=4)
    world.invoices.record_sent(INV, 3)
    world.wait(days=2, hours=23)
    assert world.status is C

    world.wait(hours=1)
    assert (world.status, world.handoff) == (R, HandoffReason.NO_REPLY)


def test_a_reply_without_a_commitment_is_not_called_silence(world: World) -> None:
    world.says(ReplyKind.OTHER, words="Noted.")
    world.run_playbook()

    handoff = world.invoices.open_handoff(INV)
    assert handoff is not None
    assert (handoff.reason, handoff.customer_words) == (HandoffReason.NO_COMMITMENT, "Noted.")


def test_resuming_starts_a_new_round_from_the_first_email(world: World) -> None:
    world.says(ReplyKind.OTHER)
    world.run_playbook()
    world.invoices.resume(INV)

    invoice = world.invoices.get(INV)
    assert (invoice.round, invoice.next_step, invoice.replied_this_round) == (2, 1, False)
    world.run_playbook()
    assert world.handoff is HandoffReason.NO_REPLY


# Promises


def test_a_promise_is_good_until_its_day_ends_in_india(world: World) -> None:
    world.says(ReplyKind.PROMISE, words="by 30th December")
    world.wait_until(datetime(2026, 12, 30, 18, 29, 59, tzinfo=UTC))
    assert world.status is P

    world.wait_until(datetime(2026, 12, 30, 18, 30, tzinfo=UTC))
    handoff = world.invoices.open_handoff(INV)
    assert world.status is R
    assert handoff is not None
    assert handoff.reason is HandoffReason.PROMISE_PASSED
    assert handoff.customer_words == "by 30th December"


def test_a_promise_without_an_amount_covers_everything(world: World) -> None:
    world.says(ReplyKind.PROMISE)
    assert world.promises() == [("2026-12-30", AMOUNT, "open")]


def test_a_newer_promise_replaces_the_old_one(world: World) -> None:
    world.says(ReplyKind.PROMISE)
    world.says(ReplyKind.PROMISE, promises=(Instalment(JAN_10),))
    world.wait_until(datetime(2027, 1, 5, tzinfo=UTC))

    assert world.status is P
    assert [state for _, _, state in world.promises()] == ["replaced", "open"]


def test_two_instalments_are_followed_one_by_one(world: World) -> None:
    world.says(ReplyKind.PROMISE, promises=(Instalment(JAN_10), Instalment(DEC_30, 400)))
    assert world.promises() == [("2026-12-30", 400, "open"), ("2027-01-10", 600, "open")]

    world.wait_until(datetime(2026, 12, 31, tzinfo=UTC))
    assert world.handoff is HandoffReason.PROMISE_PASSED

    # The first one did arrive, so we go back to waiting for the second.
    assert world.invoices.record_payment(INV, 400) is P
    assert [state for _, _, state in world.promises()] == ["kept", "open"]
    world.wait_until(datetime(2027, 1, 11, tzinfo=UTC))
    assert world.handoff is HandoffReason.PROMISE_PASSED
    assert world.invoices.record_payment(INV) is Status.PAID


def test_part_of_a_late_instalment_is_not_enough_to_wait(world: World) -> None:
    world.says(ReplyKind.PROMISE, promises=(Instalment(DEC_30, 400), Instalment(JAN_10)))
    world.wait_until(datetime(2026, 12, 31, tzinfo=UTC))

    assert world.invoices.record_payment(INV, 300) is C
    assert world.invoices.get(INV).outstanding_inr == 700


def test_choosing_to_chase_ends_the_old_promises(world: World) -> None:
    world.says(ReplyKind.PROMISE, promises=(Instalment(DEC_30, 400), Instalment(JAN_10)))
    world.wait_until(datetime(2026, 12, 31, tzinfo=UTC))

    assert world.invoices.resume(INV) is C
    assert [state for _, _, state in world.promises()] == ["cancelled", "cancelled"]


def test_promises_never_exceed_what_is_owed(world: World) -> None:
    world.says(ReplyKind.PROMISE, promises=(Instalment(DEC_30, 5000), Instalment(JAN_10)))

    assert world.promises() == [("2026-12-30", AMOUNT, "open")]


def test_an_unclear_promise_is_refused_and_changes_nothing(world: World) -> None:
    for promises in ((), (Instalment(DEC_30), Instalment(JAN_10))):
        with pytest.raises(ValueError, match=r"needs a date|only one instalment"):
            world.says(ReplyKind.PROMISE, promises=promises)

    assert world.status is C
    assert world.invoices.get(INV).replied_this_round is False


def test_a_promise_made_during_a_dispute_counts_once_it_is_resolved(world: World) -> None:
    world.says(ReplyKind.DISPUTE)
    world.says(ReplyKind.PROMISE)
    assert (world.status, world.handoff) == (D, HandoffReason.DISPUTE)

    assert world.invoices.resolve_dispute(INV) is P


# Payments


def test_part_paid_and_the_rest_promised(world: World) -> None:
    world.says(ReplyKind.PAID, paid_inr=400, promises=(Instalment(DEC_30),))
    assert world.promises() == [("2026-12-30", 600, "open")]

    assert world.invoices.record_payment(INV, 400) is P
    assert world.promises() == [("2026-12-30", 600, "open")]
    assert world.invoices.get(INV).outstanding_inr == 600


def test_a_smaller_amount_can_settle_the_invoice(world: World) -> None:
    world.says(ReplyKind.PAID, paid_inr=980)

    status = world.invoices.record_payment(INV, 980, settles_in_full=True, note="2% TDS")

    assert status is Status.PAID
    assert world.invoices.get(INV).outstanding_inr == 0
    reason = world.rows("SELECT reason FROM activity ORDER BY id DESC LIMIT 1")[0]["reason"]
    assert reason == "Received Rs 980, accepted as full payment (Rs 20 short). Note: 2% TDS"


@pytest.mark.parametrize("amount", [0, -5, AMOUNT + 1])
def test_impossible_payments_are_refused(world: World, amount: int) -> None:
    with pytest.raises(NotAllowed, match="between"):
        world.invoices.record_payment(INV, amount)
    assert world.status is C


def test_a_part_payment_while_chasing_does_not_restart_the_emails(world: World) -> None:
    world.invoices.record_sent(INV, 1)

    assert world.invoices.record_payment(INV, 300) is C
    invoice = world.invoices.get(INV)
    assert (invoice.round, invoice.next_step, invoice.outstanding_inr) == (1, 2, 700)


def test_a_part_payment_does_not_end_a_dispute(world: World) -> None:
    world.says(ReplyKind.DISPUTE)

    assert world.invoices.record_payment(INV, 300) is D
    assert world.handoff is HandoffReason.DISPUTE


def test_a_dispute_and_then_already_paid(world: World) -> None:
    """Kaveri Steel Works, INV-103."""
    world.says(ReplyKind.DISPUTE, words="2 of the 10 coils were damaged")
    world.says(ReplyKind.PAID, words="Already paid")

    handoffs = world.rows("SELECT * FROM handoff")
    assert len(handoffs) == 1
    assert (handoffs[0]["reason"], handoffs[0]["customer_words"]) == ("says_paid", "Already paid")
    said = world.rows("SELECT customer_words FROM activity WHERE customer_words IS NOT NULL")
    assert [row["customer_words"] for row in said] == [
        "2 of the 10 coils were damaged",
        "Already paid",
    ]


def test_an_unchecked_payment_is_never_forgotten(world: World) -> None:
    world.says(ReplyKind.PAID, words="Paid. UTR 123")
    world.says(ReplyKind.DISPUTE, words="and the rate was wrong")

    assert world.invoices.resolve_dispute(INV) is A
    assert world.handoff is HandoffReason.SAYS_PAID


# Records


def test_closing_after_silence_needs_a_note(world: World) -> None:
    world.run_playbook()
    for note in (None, "", "   "):
        with pytest.raises(NotAllowed, match="needs a note"):
            world.invoices.close(INV, note)

    assert world.invoices.close(INV, "written off") is Status.CLOSED
    handoff = world.rows("SELECT * FROM handoff")[0]
    assert (handoff["resolution"], handoff["note"]) == ("close", "written off")


def test_a_change_is_undone_if_its_activity_cannot_be_saved(world: World) -> None:
    with world.database.transaction() as db:
        db.execute(
            "CREATE TRIGGER broken BEFORE INSERT ON activity"
            " BEGIN SELECT RAISE(ABORT, 'disk full'); END"
        )

    with pytest.raises(sqlite3.IntegrityError, match="disk full"):
        world.says(ReplyKind.DISPUTE)
    assert (world.status, world.handoff) == (C, None)


def test_the_real_invoices_load_once(database: Database) -> None:
    clock = Clock(database, real=lambda: START)
    invoices = Invoices(database, clock, load_playbook(ROOT / "playbook.json"))
    rows = read_invoices(ROOT / "invoices.csv")

    assert (invoices.add(rows), invoices.add(rows)) == (43, 0)
    with database.transaction() as db:
        counts = [
            db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]  # noqa: S608
            for table in ("customer", "invoice", "activity")
        ]
    assert counts == [20, 43, 43]


def test_rupees_are_written_the_indian_way() -> None:
    assert [rupees(n) for n in (5, 999, 1000, 75090, 988360, 9888360, 123456789)] == [
        "Rs 5",
        "Rs 999",
        "Rs 1,000",
        "Rs 75,090",
        "Rs 9,88,360",
        "Rs 98,88,360",
        "Rs 12,34,56,789",
    ]


# Anything can happen, in any order


def check_nothing_is_stuck(world: World) -> None:
    invoice = world.invoices.get(INV)
    open_promises = [row for row in world.promises() if row[2] == "open"]
    match invoice.status:
        case Status.CHASING:
            assert invoice.next_action_at is not None
        case Status.PROMISED:
            assert open_promises
        case Status.PAID | Status.CLOSED:
            assert not open_promises
    assert (world.handoff is not None) == (invoice.status in WITH_A_PERSON)
    assert 0 <= invoice.outstanding_inr <= AMOUNT
    assert (invoice.status is Status.PAID) or invoice.outstanding_inr > 0


@pytest.mark.parametrize("seed", range(150))
def test_random_events_never_leave_an_invoice_stuck(world: World, seed: int) -> None:
    pick = random.Random(seed)  # noqa: S311
    for _ in range(25):
        before = world.status
        match pick.choice(["reply", "reply", "wait", "wait", "email", "person"]):
            case "reply":
                kind = pick.choice(list(ReplyKind))
                soon = world.moment.date() + timedelta(days=pick.randint(0, 6))
                later = Instalment(soon + timedelta(days=5))
                promises = pick.choice([(Instalment(soon),), (Instalment(soon, 300), later)])
                if kind is ReplyKind.PROMISE:
                    world.says(kind, promises=promises)
                elif kind is ReplyKind.PAID:
                    extra = pick.choice([(), promises])
                    world.says(kind, paid_inr=pick.choice([None, 200, 2000]), promises=extra)
                else:
                    world.says(kind)
            case "wait":
                world.wait(days=pick.randint(0, 5))
            case "email":
                invoice = world.invoices.get(INV)
                due = invoice.next_action_at
                if invoice.next_step and due and due <= world.moment:
                    world.invoices.record_sent(INV, invoice.next_step)
            case "person" if ACTIONS[before]:
                action = pick.choice(sorted(ACTIONS[before]))
                left = world.invoices.get(INV).outstanding_inr
                if action is PersonAction.RECORD_PAYMENT and left > 1:
                    world.invoices.record_payment(INV, pick.randint(1, left - 1))
                else:
                    act(world, action)
        check_nothing_is_stuck(world)
        assert world.status is before or world.status in ALLOWED_MOVES[before] | WITH_A_PERSON
