"""From the first reminder until every invoice is finished, with a person deciding every case.

Then the same again while things go wrong: the program stops, Gmail fails, Gemini fails. The
history of every invoice must come out exactly the same.
"""

import os
import random
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.clock import from_text, india_date
from app.config import Settings
from app.db import Database
from app.google_auth import GoogleLogin
from app.loop import SAVED_ANSWERS, Agent, Worker
from app.mailbox.base import MailboxError, MailboxUnavailable, NewMail, OutgoingEmail, SentEmail
from app.mailbox.gmail import GmailMailbox
from app.mailbox.local import LocalMailbox
from app.reader import Answer, Question, ReaderUnavailable, SavedReader
from app.workspace import Workspace, add_workspace_routes
from scripts.play_customers import answer
from tests.fake_google import FakeGoogle
from tests.test_replies import SAMPLES

NOTE = "Agreed on the phone"
LONGEST_RUN_DAYS = 60
SEEDS = range(int(os.environ.get("TROUBLE_SEEDS", "2")))

# Why each invoice went to a person and what they chose, worked out by hand from the rules.
EXPECTED = {
    "promise_passed: close": "101 107 109 111 117 131 143",
    "no_commitment: resume, no_reply: close": "102 108 118 120 126 136",
    "says_paid: not_received, no_reply: close": "103 133 141",
    "says_paid: record_payment": "104 112 124 128 130 134",
    "no_commitment: close": "105 125 127 137",
    "dispute: resolve, no_reply: close": "106 116",
    "promise_passed: resume, no_reply: close": "110 114 132 138 140",
    "dispute: close": "113 123 135 139",
    "new_contact: resume, no_reply: close": "115 129",
    "says_paid: record_payment, no_reply: close": "119",
    "says_paid: record_payment, promise_passed: close": "121",
    "asked_to_stop: close": "122 142",
}


class Stopped(BaseException):
    """The program was killed. Like a real kill, no code gets to handle it."""


class Trouble:
    """Something goes wrong at random moments, but the same ones every time for one seed."""

    def __init__(self, kind: str | None = None, seed: int = 0) -> None:
        self.kind = kind
        self.happened: Counter[str] = Counter()
        self._random = random.Random(seed)  # noqa: S311 - not for security

    def strike(self, where: str, kind: str, problem: BaseException, chance: float) -> None:
        if self.kind == kind and self._random.random() < chance:
            self.happened[where] += 1
            raise problem

    def stop(self, where: str) -> None:
        self.strike(where, "stops", Stopped(), 0.05)


class StoppableDatabase(Database):
    """The program may be killed right after anything has been saved."""

    trouble = Trouble()

    @contextmanager
    def transaction(self) -> Iterator[Any]:
        outermost = getattr(self._current, "connection", None) is None
        with super().transaction() as db:
            yield db
            saved = db.total_changes > 0
        if outermost and saved:
            self.trouble.stop("after saving")


class ShakyMailbox(LocalMailbox):
    def __init__(self, database: Database, trouble: Trouble) -> None:
        super().__init__(database)
        self._trouble = trouble

    def _strike(self, where: str) -> None:
        self._trouble.stop(where)
        self._trouble.strike(where, "gmail fails", MailboxUnavailable("no answer"), 0.1)

    def send(self, email: OutgoingEmail) -> SentEmail:
        self._strike("before sending")
        sent = super().send(email)
        self._strike("after sending")  # it went out, but we never hear so
        return sent

    def fetch_since(self, position: str) -> NewMail:
        self._strike("reading mail")
        return super().fetch_since(position)


class ShakyReader:
    def __init__(self, trouble: Trouble) -> None:
        self._reader = SavedReader(SAVED_ANSWERS)
        self._trouble = trouble

    def read(self, question: Question) -> Answer:
        self._trouble.stop("asking Gemini")
        busy = ReaderUnavailable("busy")
        self._trouble.strike("Gemini is busy", "gemini fails", busy, 0.3)
        if self._trouble.kind == "gemini fails" and not self._trouble.happened["nonsense"]:
            self._trouble.happened["nonsense"] += 1
            return Answer("Sure! Here is the answer you asked for", "fake", question.said_on)
        return self._reader.read(question)


class System:
    """The agent, the customers and the person at the workspace."""

    def __init__(self, settings: Settings, trouble: Trouble) -> None:
        self.settings = settings
        self.trouble = trouble
        self.moment = datetime(2026, 12, 21, 4, tzinfo=UTC)
        self.database = Database(settings.database_path)  # for looking, so it never fails
        self.visits: Counter[str] = Counter()
        self.start()

    def start(self) -> None:
        """Starts the program. Nothing is kept from before except the database file."""
        self.agent_database = database = StoppableDatabase(self.settings.database_path)
        self.agent = Agent(
            self.settings,
            database,
            real=lambda: self.moment,
            mailbox=ShakyMailbox(self.database, self.trouble),
            reader=ShakyReader(self.trouble),
        )
        database.trouble = self.trouble  # from here on, it can be stopped

    def rows(self, sql: str) -> list[Any]:
        with self.database.transaction() as db:
            return db.execute(sql).fetchall()

    def run_until_quiet(self) -> None:
        """Until every reply has been read and every email that is due has gone out."""
        quiet = 0
        while quiet < 3:
            before = self.rows("SELECT count(*) FROM activity")[0][0]
            went_well = self._turn()
            self.moment += timedelta(seconds=1)
            unsettled = self.rows(
                "SELECT 1 FROM outbound_email WHERE state = 'sending'"
                " UNION ALL SELECT 1 FROM incoming_email WHERE state IN ('new', 'matched')"
            )
            if unsettled:
                self.moment += timedelta(seconds=20)
            changed = self.rows("SELECT count(*) FROM activity")[0][0] != before
            quiet = quiet + 1 if went_well and not unsettled and not changed else 0

    def _turn(self) -> bool:
        try:
            self.agent.turn()
        except Stopped:
            self.start()
            return False
        except MailboxError:
            return False
        return True

    def decide(self) -> None:
        """A person handles every case on the page, and clicks every button twice."""
        self.trouble.kind, kind = None, self.trouble.kind
        app = FastAPI()
        agent = self.agent
        workspace = Workspace(self.agent_database, agent.invoices, agent.replies, agent.playbook)
        add_workspace_routes(app, workspace, agent.replies)
        page = TestClient(app)
        for item in page.get("/api/attention").json()["invoices"]:
            action, more = self._decision(item)
            path = f"/api/invoices/{item['invoice_no']}/{action}"
            asked = {"seen": item["seen"], "note": NOTE, **more}
            assert action in item["actions"]
            assert page.post(path, json=asked).status_code == 200
            assert page.post(path, json=asked).status_code == 409
        self.trouble.kind = kind

    def _decision(self, item: dict[str, Any]) -> tuple[str, dict[str, Any]]:
        """Even invoice numbers go one way and odd ones the other, so every action is used.

        If the same invoice comes back, the person finishes it.
        """
        number, owed = int(item["invoice_no"][-3:]), item["outstanding_inr"]
        self.visits[item["invoice_no"]] += 1
        even, again = number % 2 == 0, self.visits[item["invoice_no"]] > 1
        claimed = min(item["claimed_inr"] or owed, owed)
        paid = {"amount_inr": claimed, "settles_in_full": again}
        match item["reason"]:
            case "says_paid":
                received = even or again or claimed < owed  # the rest of a part payment stays owed
                return ("record_payment", paid) if received else ("not_received", {})
            case "dispute":
                return ("resolve", {}) if even and not again else ("close", {})
            case "asked_to_stop":
                return "close", {}
            case "new_contact":
                return "resume", {}
            case _:
                return ("resume", {}) if even and not again else ("close", {})

    def run(self) -> None:
        self.run_until_quiet()
        for sample in SAMPLES:
            assert answer(self.database, sample)
            self._turn()  # so something can go wrong while each reply arrives
            self.moment += timedelta(seconds=1)
        for _ in range(LONGEST_RUN_DAYS):
            self.run_until_quiet()
            self.decide()
            self.run_until_quiet()
            if not self.rows("SELECT 1 FROM invoice WHERE status NOT IN ('paid', 'closed')"):
                return
            self.moment += timedelta(days=1)
        raise AssertionError("Some invoices never finish")

    def history(self) -> dict[tuple[str, bool], list[tuple[Any, ...]]]:
        """Everything that happened to each invoice, in order, and on which day.

        Arriving replies are listed apart. After a delay, a second reply can arrive before the
        first has been read, which changes nothing about what is decided or in which order.
        """
        found: dict[tuple[str, bool], list[tuple[Any, ...]]] = {}
        for row in self.rows("SELECT * FROM activity ORDER BY id"):
            arrival = row["action"] == "Matched a reply"
            found.setdefault((row["invoice_no"], arrival), []).append(
                (india_date(from_text(row["at"])), *tuple(row)[2:])
            )
        return found


@pytest.fixture(scope="module")
def finished(tmp_path_factory: pytest.TempPathFactory) -> System:
    path = tmp_path_factory.mktemp("whole") / "whole.db"
    system = System(Settings(_env_file=None, database_path=path), Trouble())
    system.run()
    return system


# Nothing goes wrong


def test_every_invoice_is_finished_as_the_person_decided(finished: System) -> None:
    decided: dict[str, list[str]] = {}
    for row in finished.rows("SELECT * FROM handoff ORDER BY id"):
        step = f"{row['reason']}: {row['resolution']}"
        decided.setdefault(row["invoice_no"].removeprefix("INV-"), []).append(step)
    found: dict[str, list[str]] = {}
    for number, steps in sorted(decided.items()):
        found.setdefault(", ".join(steps), []).append(number)
    ended = Counter(row["status"] for row in finished.rows("SELECT status FROM invoice"))

    assert {story: " ".join(numbers) for story, numbers in found.items()} == EXPECTED
    assert ended == {"paid": 6, "closed": 37}


def test_everything_is_in_the_activity_with_a_reason(finished: System) -> None:
    activity = finished.rows("SELECT * FROM activity ORDER BY id")
    assert all(row["reason"].strip() for row in activity)
    actions = Counter(row["action"].split(":")[0] for row in activity)

    emails = finished.rows("SELECT * FROM outbound_email")
    delivered = finished.rows("SELECT * FROM local_message WHERE direction = 'sent'")
    assert actions["Sent email"] == len(emails) == len(delivered)

    replies = finished.rows("SELECT * FROM incoming_email")
    assert len(replies) == actions["Matched a reply"] == 41
    read = {row["customer_words"] for row in activity if row["action"] == "Read reply"}
    assert all(row["new_text"] in read for row in replies)


def test_the_activity_alone_explains_every_status(finished: System) -> None:
    """Follows each invoice through its log. No step is missing, and only chasing sends email."""
    status: dict[str, str] = {}
    for row in finished.rows("SELECT * FROM activity ORDER BY id"):
        invoice_no = row["invoice_no"]
        if row["action"].startswith("Sent email"):
            assert status[invoice_no] == "chasing"
        if row["to_status"]:
            assert row["from_status"] == status.get(invoice_no)
            status[invoice_no] = row["to_status"]
    now = {row["invoice_no"]: row["status"] for row in finished.rows("SELECT * FROM invoice")}
    assert status == now


def test_only_a_person_finishes_an_invoice(finished: System) -> None:
    endings = finished.rows("SELECT * FROM activity WHERE to_status IN ('paid', 'closed')")
    assert {row["actor"] for row in endings} == {"person"}
    assert finished.rows("SELECT * FROM handoff WHERE closed_at IS NULL") == []
    assert len(endings) == 43


# The same run, while things go wrong


@pytest.mark.parametrize("seed", SEEDS)
@pytest.mark.parametrize("kind", ["stops", "gmail fails", "gemini fails"])
def test_trouble_changes_nothing_in_the_end(
    finished: System, tmp_path: Path, kind: str, seed: int
) -> None:
    trouble = Trouble(kind, seed)
    system = System(Settings(_env_file=None, database_path=tmp_path / "trouble.db"), trouble)
    system.run()

    assert trouble.happened.total() >= 10
    assert system.history() == finished.history()
    delivered = system.rows("SELECT * FROM local_message WHERE direction = 'sent'")
    assert len(delivered) == len(finished.rows("SELECT * FROM outbound_email"))


def test_a_withdrawn_login_stops_everything_until_someone_reconnects(
    gmail_settings: Settings, database: Database
) -> None:
    google = FakeGoogle()
    login = GoogleLogin(gmail_settings, database)
    login._save("first-login", "agent@gmail.com")
    moment = [datetime.fromtimestamp(google.received_at_ms / 1000, UTC)]
    agent = Agent(
        gmail_settings.model_copy(update={"sending": True}),
        database,
        real=lambda: moment[0],
        mailbox=GmailMailbox(login, "customers@gmail.com", http_factory=google.http),
        reader=SavedReader(SAVED_ANSWERS),
    )
    worker = Worker(agent, seconds_between_turns=1)
    for _ in range(3):
        worker.run_once()
    assert (len(google.messages), worker.problem) == (3, None)

    google.login_withdrawn = True
    google.valid_access_token = "none"  # Google refuses the old one at once
    reply = b"From: customers@gmail.com\r\nSubject: Re: hi\r\n\r\nStop sending me reminders."
    google.deliver(reply, thread_id=next(iter(google.messages.values()))["threadId"])
    for _ in range(3):
        worker.run_once()
        moment[0] += timedelta(days=4)  # the next reminder is long due
    assert len(google.messages) == 4  # three of ours, and the reply
    assert "expired or been withdrawn" in (worker.problem or "")
    assert not login.status().connected

    google.login_withdrawn = False
    login._save("second-login", "agent@gmail.com")
    worker.run_once()
    assert worker.problem is None
    with database.transaction() as db:
        kept = db.execute("SELECT invoice_no, new_text FROM incoming_email").fetchall()
        first = db.execute("SELECT invoice_no FROM outbound_email ORDER BY id").fetchone()[0]
    assert [tuple(row) for row in kept] == [(first, "Stop sending me reminders.")]
