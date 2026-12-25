import time
from collections import Counter
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import MailboxKind, Settings
from app.db import Database
from app.loop import Agent, Worker
from app.mailbox.base import MailboxError, MailboxUnavailable, NewMail
from app.mailbox.local import LocalMailbox
from app.main import create_app
from app.state_machine import HandoffReason, Reply, ReplyKind, Status
from scripts.reset import reset

ONE_DAY_A_MINUTE = 1440


class UnreadableMailbox(LocalMailbox):
    broken = False

    def fetch_since(self, position: str) -> NewMail:
        if self.broken:
            raise MailboxUnavailable("Gmail could not be reached")
        return super().fetch_since(position)


class World:
    """The whole agent on the local mailbox, at one day a minute, without really waiting."""

    def __init__(self, settings: Settings) -> None:
        self.moment = datetime(2026, 12, 21, 4, tzinfo=UTC)
        self.settings = settings.model_copy(update={"clock_speed": ONE_DAY_A_MINUTE})
        self.database = Database(settings.database_path)
        self.mailbox = UnreadableMailbox(self.database)
        self.start()

    def start(self) -> None:
        self.agent = Agent(
            self.settings, self.database, real=lambda: self.moment, mailbox=self.mailbox
        )

    def run(self, minutes: float) -> None:
        for _ in range(int(minutes * 30)):  # a turn every two seconds
            self.agent.turn()
            self.moment += timedelta(seconds=2)

    def count(self, sql: str) -> int:
        with self.database.transaction() as db:
            number: int = db.execute(f"SELECT count(*) FROM {sql}").fetchone()[0]  # noqa: S608
        return number


@pytest.fixture
def world(local_settings: Settings) -> World:
    return World(local_settings)


def test_a_full_cycle_for_all_43_invoices(world: World) -> None:
    """The gate for this phase: everyone is chased three times, and then handed over."""
    world.run(minutes=16)

    with world.database.transaction() as db:
        emails = db.execute("SELECT * FROM outbound_email").fetchall()
        delivered = db.execute(
            "SELECT count(*) FROM local_message WHERE direction = 'sent'"
        ).fetchone()[0]
        sent = db.execute(
            "SELECT invoice_no, at FROM activity WHERE action LIKE 'Sent email%' ORDER BY id"
        ).fetchall()
        statuses = Counter(row["status"] for row in db.execute("SELECT status FROM invoice"))
        reasons = Counter(row["reason"] for row in db.execute("SELECT reason FROM handoff"))
    assert (len(emails), delivered) == (129, 129)
    assert Counter(email["step"] for email in emails) == {1: 43, 2: 43, 3: 43}
    assert statuses == {Status.NEEDS_REVIEW: 43}
    assert reasons == {HandoffReason.NO_REPLY: 43}

    times: dict[str, list[datetime]] = {}
    for row in sent:
        times.setdefault(row["invoice_no"], []).append(datetime.fromisoformat(row["at"]))
    for first, second, third in times.values():
        assert second - first >= timedelta(days=3)
        assert third - second >= timedelta(days=4)


def test_restarting_in_the_middle_sends_nothing_twice(world: World) -> None:
    for _ in range(16):
        world.run(minutes=1)
        world.start()

    assert world.count("local_message WHERE direction = 'sent'") == 129


def test_nothing_happens_while_mail_cannot_be_read(world: World) -> None:
    world.run(minutes=0.1)
    before = world.count("local_message")
    activity = world.count("activity")
    world.mailbox.broken = True
    worker = Worker(world.agent, seconds_between_turns=2)

    waits = []
    for _ in range(8):
        waits.append(worker.run_once())
        world.moment += timedelta(minutes=5)

    assert world.count("local_message") == before
    assert world.count("activity") == activity  # nobody is called silent either
    assert worker.problem == "Gmail could not be reached"
    assert waits == [4, 8, 16, 32, 60, 60, 60, 60]

    world.mailbox.broken = False
    assert worker.run_once() == 2
    assert worker.problem is None
    assert world.count("local_message") == before + 1


def test_a_customer_who_disputes_is_not_emailed_again(world: World) -> None:
    world.run(minutes=2)
    world.agent.invoices.apply_reply("INV-101", Reply(ReplyKind.DISPUTE, "wrong rate"))
    world.run(minutes=14)

    assert world.count("outbound_email WHERE invoice_no = 'INV-101'") == 1
    assert world.count("outbound_email") == 43 * 3 - 2


def test_resuming_sends_a_new_round_from_the_first_email(world: World) -> None:
    world.run(minutes=16)
    world.agent.invoices.resume("INV-101")
    world.run(minutes=1)

    assert (
        world.count("outbound_email WHERE invoice_no = 'INV-101' AND round = 2 AND step = 1") == 1
    )
    assert world.count("outbound_email") == 130


def test_no_email_goes_out_while_paused_or_switched_off(world: World) -> None:
    world.agent.clock.pause()
    world.run(minutes=1)
    assert world.count("outbound_email") == 0

    world.agent.clock.resume()
    world.settings = world.settings.model_copy(update={"sending": False})
    world.start()
    world.run(minutes=1)
    assert world.count("outbound_email") == 0


def test_real_email_is_off_until_someone_turns_it_on(gmail_settings: Settings) -> None:
    assert gmail_settings.sends_email is False
    assert gmail_settings.model_copy(update={"sending": True}).sends_email is True
    assert Settings(_env_file=None).sends_email is True  # the local mailbox reaches nobody


@pytest.mark.parametrize("problem", [MailboxError("no"), KeyError("bug"), OSError("disk")])
def test_the_loop_survives_any_failure(problem: Exception) -> None:
    class Failing:
        def turn(self) -> None:
            raise problem

    worker = Worker(Failing(), seconds_between_turns=1)
    assert [worker.run_once() for _ in range(3)] == [2, 4, 8]
    assert worker.problem


def test_the_agent_works_while_the_app_runs(local_settings: Settings, tmp_path: Path) -> None:
    app = create_app(local_settings, web_build=tmp_path / "none")
    with TestClient(app, base_url="http://127.0.0.1") as client:
        for _ in range(50):
            status = client.get("/api/agent").json()
            if status["sent_today"]:
                break
            time.sleep(0.1)

    assert status["sent_today"] >= 1
    assert (status["sending"], status["paused"], status["problem"]) == (True, False, None)


def test_the_app_with_gmail_not_connected_says_so(gmail_settings: Settings, tmp_path: Path) -> None:
    app = create_app(gmail_settings, web_build=tmp_path / "none")
    with TestClient(app, base_url="http://127.0.0.1") as client:
        for _ in range(50):
            status = client.get("/api/agent").json()
            if status["problem"]:
                break
            time.sleep(0.1)

    assert status["problem"] == "Gmail has not been connected yet."
    assert status["sending"] is False


def test_reset_starts_from_day_0_but_keeps_the_login(world: World) -> None:
    with world.database.transaction() as db:
        db.execute("INSERT INTO gmail_login VALUES (1, 'agent@gmail.com', x'00', NULL)")
    world.run(minutes=1)

    reset(world.database)

    tables = ("invoice", "customer", "activity", "outbound_email", "clock", "mail_position")
    assert [world.count(table) for table in tables] == [0] * 6
    assert world.count("gmail_login") == 1
    world.settings = world.settings.model_copy(update={"start_date": date(2027, 1, 1)})
    world.start()
    assert world.agent.clock.now() == datetime(2027, 1, 1, 3, 30, tzinfo=UTC)
    assert world.count("invoice") == 43


def test_only_the_local_mailbox_is_used_by_default(local_settings: Settings) -> None:
    assert local_settings.mailbox is MailboxKind.LOCAL
