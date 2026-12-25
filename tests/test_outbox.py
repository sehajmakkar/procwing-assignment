import sqlite3
from datetime import UTC, date, datetime, timedelta

import pytest

from app.clock import Clock
from app.config import ROOT
from app.db import Database
from app.inbox import Inbox
from app.invoices_file import InvoiceRow
from app.mailbox.base import (
    MailboxDisconnected,
    MailboxError,
    MailboxUnavailable,
    OutgoingEmail,
    RecipientNotAllowed,
    SentEmail,
)
from app.mailbox.local import LocalMailbox
from app.outbox import Outbox
from app.playbook import load_playbook
from app.state_machine import HandoffReason, Instalment, Invoices, Reply, ReplyKind, Status

INV = "INV-1"


class PowerCut(BaseException):
    """The program stops dead. Nothing in the code can catch and tidy up after it."""


class FaultyMailbox(LocalMailbox):
    """The local mailbox, with a problem before or after the email goes out."""

    before: BaseException | None = None
    after: BaseException | None = None

    def send(self, email: OutgoingEmail) -> SentEmail:
        if self.before:
            raise self.before
        sent = super().send(email)
        if self.after:
            raise self.after
        return sent


class World:
    """One real second is one agent second. The test moves both by hand."""

    def __init__(self, database: Database, invoices: int = 1, daily_limit: int = 100) -> None:
        self.database = database
        self.moment = datetime(2026, 12, 21, 4, tzinfo=UTC)
        self.daily_limit = daily_limit
        self.mailbox = FaultyMailbox(database)
        self.start()
        self.invoices.add(
            InvoiceRow(
                f"Co {n}", "Ann", f"a{n}@x.com", f"INV-{n}", date(2026, 10, 1), date(2026, 11, 1), 9
            )
            for n in range(1, invoices + 1)
        )
        self.inbox.check()

    def start(self) -> None:
        """Also stands in for starting the program again: only the database is kept."""
        clock = Clock(self.database, real=lambda: self.moment)
        playbook = load_playbook(ROOT / "playbook.json")
        self.invoices = Invoices(self.database, clock, playbook)
        self.inbox = Inbox(self.database, self.mailbox)
        self.outbox = Outbox(
            self.database,
            clock,
            self.invoices,
            playbook,
            self.mailbox,
            "customers@local.test",
            self.daily_limit,
            real=lambda: self.moment,
        )

    def wait(self, **time: float) -> None:
        self.moment += timedelta(**time)

    def rows(self, sql: str) -> list[sqlite3.Row]:
        with self.database.transaction() as db:
            return db.execute(sql).fetchall()

    def delivered(self) -> int:
        """What the customer really received, whatever our records say."""
        return len(self.rows("SELECT * FROM local_message WHERE direction = 'sent'"))

    def states(self) -> list[str]:
        return [row["state"] for row in self.rows("SELECT state FROM outbound_email ORDER BY id")]


@pytest.fixture
def world(database: Database) -> World:
    return World(database)


def test_an_email_is_sent_recorded_and_explained(world: World) -> None:
    assert world.outbox.send_next() is True

    assert world.delivered() == 1
    assert world.states() == ["sent"]
    assert world.invoices.get(INV).next_step == 2
    newest = world.rows("SELECT * FROM activity ORDER BY id DESC LIMIT 1")[0]
    assert (newest["action"], newest["reason"]) == ("Sent email: Reminder", "Step 1 of 3 was due")


def test_steps_go_out_on_days_0_3_and_7_and_not_before(world: World) -> None:
    assert world.outbox.send_next() is True
    for days, hours in ((3, 0), (4, 0)):
        world.wait(days=days, hours=hours, seconds=-1)
        assert world.outbox.send_next() is False
        world.wait(seconds=1)
        assert world.outbox.send_next() is True
    world.wait(days=100)
    assert world.outbox.send_next() is False
    assert world.delivered() == 3


# Stopping before, during and after a send


@pytest.mark.parametrize("problem", [PowerCut(), MailboxUnavailable("no answer")])
@pytest.mark.parametrize("moment", ["before", "after"])
def test_one_email_arrives_whenever_the_program_stops(
    world: World, moment: str, problem: BaseException
) -> None:
    setattr(world.mailbox, moment, problem)
    with pytest.raises(type(problem)):
        world.outbox.send_next()
    setattr(world.mailbox, moment, None)
    world.start()

    # At once: it may still be on its way, so nothing is decided and nothing is sent.
    world.outbox.settle_unsure()
    assert world.outbox.send_next() is False
    assert world.states() == ["sending"]

    world.wait(seconds=61)
    world.outbox.settle_unsure()
    world.outbox.send_next()
    assert world.delivered() == 1
    assert world.states()[-1] == "sent"
    assert world.invoices.get(INV).next_step == 2


def test_one_email_arrives_if_the_program_stops_while_recording(world: World) -> None:
    with world.database.transaction() as db:
        db.execute(
            "CREATE TRIGGER broken BEFORE INSERT ON activity"
            " BEGIN SELECT RAISE(ABORT, 'power cut'); END"
        )
    with pytest.raises(sqlite3.IntegrityError):
        world.outbox.send_next()
    assert world.states() == ["sending"]  # "sent" and its activity are saved together, or neither
    assert world.invoices.get(INV).next_step == 1

    with world.database.transaction() as db:
        db.execute("DROP TRIGGER broken")
    world.wait(seconds=61)
    world.outbox.settle_unsure()
    world.outbox.send_next()

    assert (world.delivered(), world.states()) == (1, ["sent"])


def test_an_email_we_were_unsure_about_is_logged_even_if_the_invoice_moved_on(world: World) -> None:
    world.mailbox.after = PowerCut()
    with pytest.raises(PowerCut):
        world.outbox.send_next()
    world.invoices.record_payment(INV)
    world.wait(seconds=61)
    world.outbox.settle_unsure()

    assert world.states() == ["sent"]
    assert world.invoices.get(INV).status is Status.PAID
    newest = world.rows("SELECT * FROM activity ORDER BY id DESC LIMIT 1")[0]
    assert "already on its way" in newest["reason"]


def test_the_database_refuses_a_second_email_for_the_same_step(world: World) -> None:
    world.outbox.send_next()
    with pytest.raises(sqlite3.IntegrityError), world.database.transaction() as db:
        db.execute(
            "INSERT INTO outbound_email (invoice_no, round, step, marker, to_address, subject,"
            " body, tried_at, state) VALUES (?, 1, 1, 'other', 'a', 's', 'b', 't', 'sending')",
            (INV,),
        )


# When not to send


@pytest.mark.parametrize("status", [status for status in Status if status is not Status.CHASING])
def test_only_invoices_being_chased_get_email(world: World, status: Status) -> None:
    kinds = {
        Status.DISPUTED: ReplyKind.DISPUTE,
        Status.CLOSED: ReplyKind.DISPUTE,
        Status.AWAITING_CONFIRMATION: ReplyKind.PAID,
        Status.PAID: ReplyKind.PAID,
        Status.NEEDS_REVIEW: ReplyKind.STOP,
    }
    if status is Status.PROMISED:
        promise = Reply(ReplyKind.PROMISE, "w", promises=(Instalment(date(2027, 1, 30)),))
        world.invoices.apply_reply(INV, promise)
    else:
        world.invoices.apply_reply(INV, Reply(kinds[status], "words"))
    if status is Status.PAID:
        world.invoices.record_payment(INV)
    if status is Status.CLOSED:
        world.invoices.close(INV)
    assert world.invoices.get(INV).status is status

    world.wait(days=30)
    assert world.outbox.send_next() is False
    assert world.delivered() == 0


def customer_replies(world: World) -> None:
    thread = world.rows("SELECT thread_id FROM outbound_email LIMIT 1")[0]["thread_id"]
    raw = b"From: customers@local.test\r\nTo: agent@local.test\r\n\r\nPaid yesterday"
    world.mailbox.receive(raw, thread)
    assert world.inbox.check() == 1


def test_an_unread_reply_holds_back_the_next_email(world: World) -> None:
    world.outbox.send_next()
    customer_replies(world)
    world.wait(days=30)
    assert world.outbox.send_next() is False

    with world.database.transaction() as db:
        db.execute("UPDATE incoming_email SET state = 'read'")
    assert world.outbox.send_next() is True


def test_an_unread_reply_is_not_called_silence(world: World) -> None:
    for _ in range(3):
        world.outbox.send_next()
        world.wait(days=4)
    customer_replies(world)
    world.wait(days=30)
    world.invoices.pass_time()

    assert world.invoices.get(INV).status is Status.CHASING


def test_the_daily_limit(database: Database) -> None:
    world = World(database, invoices=3, daily_limit=2)
    assert [world.outbox.send_next() for _ in range(3)] == [True, True, False]
    assert world.outbox.sent_today() == 2

    world.wait(days=1)
    assert world.outbox.send_next() is True


def test_a_refused_email_goes_to_a_person_and_does_not_hold_up_others(database: Database) -> None:
    world = World(database, invoices=2)
    world.mailbox.before = RecipientNotAllowed("a@b is not the test customer inbox")
    assert world.outbox.send_next() is False
    world.mailbox.before = None

    handoff = world.invoices.open_handoff("INV-1")
    assert handoff is not None
    assert handoff.reason is HandoffReason.EMAIL_FAILED
    assert world.outbox.send_next() is True
    assert world.invoices.get("INV-2").next_step == 2

    world.invoices.resume("INV-1")
    assert world.outbox.send_next() is True


@pytest.mark.parametrize("problem", [MailboxDisconnected("reconnect"), MailboxError("blocked")])
def test_a_problem_with_the_whole_mailbox_is_not_blamed_on_one_invoice(
    world: World, problem: MailboxError
) -> None:
    world.mailbox.before = problem
    with pytest.raises(type(problem)):
        world.outbox.send_next()
    assert world.invoices.get(INV).status is Status.CHASING


# New mail


def test_new_mail_is_saved_once_and_older_mail_is_left_alone(database: Database) -> None:
    mailbox = LocalMailbox(database)
    raw = b"From: A <Customers@local.test>\r\nTo: agent+inv-1@local.test\r\n\r\nhello"
    mailbox.receive(raw)
    inbox = Inbox(database, mailbox)
    assert inbox.check() == 0

    mailbox.receive(raw)
    assert (inbox.check(), inbox.check()) == (1, 0)
    with database.transaction() as db:
        db.execute("UPDATE mail_position SET position = '0'")  # everything is fetched again
    assert inbox.check() == 1  # only the older one is new to us
    with database.transaction() as db:
        saved = db.execute("SELECT * FROM incoming_email").fetchall()
    assert [row["recipients"] for row in saved] == ['["agent+inv-1@local.test"]'] * 2
