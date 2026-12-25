import shutil
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from app.config import Settings
from app.db import Database
from app.emails import customer_address
from app.loop import LOCAL_CUSTOMER_INBOX, Agent
from app.mailbox.local import ADDRESS, LocalMailbox
from app.matcher import INVOICE_NUMBER
from app.quotes import new_text
from app.reader import Answer, Question, Reader, ReaderUnavailable
from app.state_machine import HandoffReason, NotAllowed, Status
from scripts.play_customers import answer
from scripts.samples import read_samples

SAMPLES = read_samples()
STRANGER = "someone@gmail.com"


class NobodyReads:
    """Keeps replies waiting, so these tests see only the matching."""

    def read(self, question: Question) -> Answer:
        raise ReaderUnavailable("not in this test")


class World:
    """All 43 invoices, after the first reminder has gone out to everyone."""

    def __init__(self, settings: Settings, reader: Reader | None = None) -> None:
        self.moment = datetime(2026, 12, 21, 4, tzinfo=UTC)
        self.database = Database(settings.database_path)
        self.mailbox = LocalMailbox(self.database)
        self.agent = Agent(
            settings,
            self.database,
            real=lambda: self.moment,
            mailbox=self.mailbox,
            reader=reader or NobodyReads(),
        )

    def rows(self, sql: str, *values: object) -> list[sqlite3.Row]:
        with self.database.transaction() as db:
            return db.execute(sql, values).fetchall()

    def receive(
        self,
        text: str,
        thread: str | None = None,
        sender: str = LOCAL_CUSTOMER_INBOX,
        to: str = ADDRESS,
        subject: str = "Hello",
        headers: str = "",
    ) -> sqlite3.Row:
        """Delivers one email, runs a turn, and returns what we now know about it."""
        raw = f"From: {sender}\r\nTo: {to}\r\nSubject: {subject}\r\n{headers}\r\n{text}"
        id = self.mailbox.receive(raw.encode(), thread)
        self.agent.turn()
        return self.rows("SELECT * FROM incoming_email WHERE message_id = ?", id)[0]

    def thread(self, invoice_no: str) -> str:
        sql = "SELECT thread_id FROM outbound_email WHERE invoice_no = ?"
        return str(self.rows(sql, invoice_no)[0]["thread_id"])

    def customer(self, invoice_no: str) -> sqlite3.Row:
        return self.rows(
            "SELECT customer.* FROM invoice JOIN customer ON id = customer_id WHERE invoice_no = ?",
            invoice_no,
        )[0]

    def address(self, invoice_no: str) -> str:
        return customer_address(self.customer(invoice_no)["contact_email"], LOCAL_CUSTOMER_INBOX)

    def held_back(self) -> set[str]:
        return {row["invoice_no"] for row in self.rows("SELECT invoice_no FROM waiting_reply")}


@pytest.fixture(scope="module")
def after_the_first_reminders(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Prepared once and copied for each test, because it takes 43 turns."""
    path = tmp_path_factory.mktemp("prepared") / "prepared.db"
    world = World(Settings(_env_file=None, database_path=path))
    for _ in range(43):
        world.agent.turn()
    return path


@pytest.fixture
def world(local_settings: Settings, after_the_first_reminders: Path) -> World:
    shutil.copy(after_the_first_reminders, local_settings.database_path)
    return World(local_settings)


# The 41 samples, with one clue at a time


def test_the_samples_are_read_completely() -> None:
    assert [sample.number for sample in SAMPLES] == list(range(1, 42))
    assert SAMPLES[31].invoices == ("INV-132", "INV-133", "INV-134")
    assert SAMPLES[25].text.startswith("We will pay once our buyer in Dubai pays us.")


@pytest.mark.parametrize("clue", ["thread", "address", "number"])
def test_all_41_samples_reach_the_right_customer_and_invoice(world: World, clue: str) -> None:
    for sample in SAMPLES:
        invoice_no = sample.invoices[0]
        # Everyone writes from the same test inbox, so the sender never helps here.
        if clue == "thread":
            saved = world.receive(sample.text, thread=world.thread(invoice_no))
        elif clue == "address":
            saved = world.receive(sample.text, to=f"agent+{invoice_no.lower()}@local.test")
        else:
            saved = world.receive(sample.text, subject=f"Re: Payment reminder: {invoice_no}")

        assert (saved["state"], saved["invoice_no"]) == ("matched", invoice_no), sample
        assert saved["matched_by"] == clue
        assert world.customer(invoice_no)["name"] == sample.customer
        assert saved["customer_id"] == world.customer(invoice_no)["id"]
        assert saved["new_text"] == sample.text


def test_the_script_that_plays_the_customers(world: World) -> None:
    """The gate for this phase: complete replies, with our own email quoted below."""
    assert all(answer(world.database, sample) for sample in SAMPLES)
    world.agent.turn()

    saved = world.rows("SELECT * FROM incoming_email ORDER BY CAST(message_id AS INTEGER)")
    assert [row["invoice_no"] for row in saved] == [sample.invoices[0] for sample in SAMPLES]
    assert [row["new_text"] for row in saved] == [sample.text for sample in SAMPLES]
    assert {row["state"] for row in saved} == {"matched"}
    assert all("wrote:" in row["text"] for row in saved)


def test_customers_we_have_not_emailed_do_not_answer(database: Database) -> None:
    assert answer(database, SAMPLES[0]) is False


def test_with_only_the_sender_to_go_on_nothing_is_guessed(world: World) -> None:
    matched = 0
    for sample in SAMPLES:
        saved = world.receive(sample.text, sender=world.address(sample.invoices[0]))

        assert saved["customer_id"] == world.customer(sample.invoices[0])["id"]
        if saved["state"] == "matched":
            matched += 1
            assert saved["invoice_no"] == sample.invoices[0]
        else:
            assert saved["state"] == "unmatched"
    # Two customers have a single invoice (4 replies), and 4 other replies name theirs.
    assert matched == 8


# Clues that disagree or are missing


def test_the_thread_wins_over_weaker_clues(world: World) -> None:
    saved = world.receive(
        "About INV-102", thread=world.thread("INV-101"), to="agent+inv-104@local.test"
    )
    assert (saved["invoice_no"], saved["matched_by"]) == ("INV-101", "thread")


def test_a_number_in_quoted_text_does_not_count(world: World) -> None:
    text = "Paid.\r\n\r\nOn 22 Dec 2026, Agent <agent@local.test> wrote:\r\n> INV-101 is due"
    saved = world.receive(text)

    assert (saved["state"], saved["new_text"]) == ("unmatched", "Paid.")
    assert "INV-101" in saved["text"]  # the original is kept


def test_a_similar_address_that_is_not_ours_does_not_count(world: World) -> None:
    saved = world.receive("Paid", to="agent+inv-101@elsewhere.com")
    assert (saved["state"], saved["invoice_no"]) == ("unmatched", None)


def test_the_only_open_invoice_is_used_even_if_others_are_paid(world: World) -> None:
    world.agent.invoices.record_payment("INV-101")
    saved = world.receive("Will pay soon", sender=world.address("INV-101"))

    assert (saved["invoice_no"], saved["matched_by"]) == ("INV-102", "sender")


def test_a_number_that_belongs_to_another_customer_is_not_believed(world: World) -> None:
    saved = world.receive("INV-104 is paid", sender=world.address("INV-101"))

    assert (saved["state"], saved["invoice_no"]) == ("unmatched", None)


def test_a_stranger_who_names_an_invoice_goes_to_a_person(world: World) -> None:
    saved = world.receive("INV-101 is paid", sender=STRANGER)

    assert saved["state"] == "unmatched"
    assert "unknown sender" in saved["match_reason"]
    assert world.held_back() == set()  # a stranger cannot stop us chasing


def test_a_colleague_replying_in_the_thread_is_matched(world: World) -> None:
    saved = world.receive("Paid", sender=STRANGER, thread=world.thread("INV-101"))
    assert saved["invoice_no"] == "INV-101"


def test_unrelated_mail_is_ignored_and_its_text_is_not_kept(world: World) -> None:
    saved = world.receive("My private news", sender=STRANGER, subject="Private")

    assert saved["state"] == "ignored"
    kept = [saved[name] for name in ("sender", "recipients", "subject", "text", "new_text")]
    assert kept == ["", "[]", "", "", None]
    log = world.rows("SELECT * FROM activity ORDER BY id DESC LIMIT 1")[0]
    assert (log["action"], log["customer_words"]) == ("Ignored an email", None)


@pytest.mark.parametrize(
    ("text", "number"),
    [
        ("INV-101", "101"),
        ("inv 101", "101"),
        ("INV101", "101"),
        ("Invoice no. 101", "101"),
        ("invoice #101", "101"),
        ("your invoice number: 101", "101"),
        ("Rs 101", None),
        ("invoice for 101", None),
        ("INV-1019", "1019"),
    ],
)
def test_ways_to_write_an_invoice_number(text: str, number: str | None) -> None:
    assert INVOICE_NUMBER.findall(text) == ([number] if number else [])


# Holding back emails


def test_a_waiting_reply_holds_back_all_of_that_customers_invoices(world: World) -> None:
    world.receive("All three are approved", thread=world.thread("INV-109"))
    assert world.held_back() == {"INV-109", "INV-110", "INV-111"}

    world.moment += timedelta(days=3)
    for _ in range(45):
        world.agent.turn()
    emailed = {row["invoice_no"] for row in world.rows("SELECT * FROM outbound_email WHERE step=2")}
    assert len(emailed) == 40
    assert not emailed & world.held_back()


def test_a_known_customer_with_an_unclear_invoice_is_also_held_back(world: World) -> None:
    saved = world.receive("Will clear this", sender=world.address("INV-101"))

    assert saved["state"] == "unmatched"
    assert world.held_back() == {"INV-101", "INV-102"}


# What a person does with an unmatched reply


def test_a_person_can_choose_the_invoice_once(world: World) -> None:
    saved = world.receive("Paid", subject="Hi")
    assert saved["state"] == "unmatched"
    world.agent.replies.assign(saved["message_id"], "INV-128")

    after = world.rows("SELECT * FROM incoming_email")[0]
    assert (after["state"], after["invoice_no"], after["matched_by"]) == (
        "matched",
        "INV-128",
        "person",
    )
    assert after["customer_id"] == world.customer("INV-128")["id"]
    log = world.rows("SELECT * FROM activity ORDER BY id DESC LIMIT 1")[0]
    assert (log["actor"], log["invoice_no"]) == ("person", "INV-128")

    with pytest.raises(NotAllowed, match="already been handled"):
        world.agent.replies.assign(saved["message_id"], "INV-129")


def test_a_wrong_invoice_number_changes_nothing(world: World) -> None:
    saved = world.receive("Paid", subject="Hi")
    with pytest.raises(NotAllowed, match="no invoice"):
        world.agent.replies.assign(saved["message_id"], "INV-999")

    assert world.rows("SELECT state FROM incoming_email")[0]["state"] == "unmatched"


def test_a_person_can_dismiss_a_reply_with_a_note(world: World) -> None:
    saved = world.receive("Happy new year", subject="Hi")
    with pytest.raises(NotAllowed, match="needs a note"):
        world.agent.replies.dismiss(saved["message_id"], " ")
    world.agent.replies.dismiss(saved["message_id"], "just a greeting")

    assert world.rows("SELECT state FROM incoming_email")[0]["state"] == "dismissed"
    with pytest.raises(NotAllowed):
        world.agent.replies.dismiss(saved["message_id"], "again")


# Notices, repeats and broken emails


def test_a_bounced_email_goes_to_a_person_and_is_not_a_reply(world: World) -> None:
    saved = world.receive(
        "Address not found", sender="mailer-daemon@x.com", thread=world.thread("INV-101")
    )

    assert saved["state"] == "done"
    handoff = world.agent.invoices.open_handoff("INV-101")
    assert handoff is not None
    assert handoff.reason is HandoffReason.EMAIL_FAILED
    assert world.agent.invoices.get("INV-101").status is Status.NEEDS_REVIEW
    assert world.held_back() == set()


def test_a_reply_fetched_twice_is_handled_once(world: World) -> None:
    world.receive("Paid", thread=world.thread("INV-101"))
    activity = len(world.rows("SELECT * FROM activity"))
    with world.database.transaction() as db:
        db.execute("UPDATE mail_position SET position = '0'")
    world.agent.turn()

    assert len(world.rows("SELECT * FROM incoming_email")) == 1
    assert len(world.rows("SELECT * FROM activity")) == activity


def test_one_strange_email_does_not_hold_up_the_others(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    def sometimes_fails(text: str) -> str:
        if "strange" in text:
            raise RecursionError("a bug in the cleaner")
        return new_text(text)

    monkeypatch.setattr("app.replies.new_text", sometimes_fails)
    strange = world.receive("strange", thread=world.thread("INV-101"))
    normal = world.receive("Paid", thread=world.thread("INV-104"))

    assert (strange["state"], strange["text"]) == ("unmatched", "strange")
    assert normal["state"] == "matched"
    assert world.held_back() == {"INV-101", "INV-102", "INV-104", "INV-105"}
