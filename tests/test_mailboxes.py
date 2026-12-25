"""The first group runs against both mailboxes, so the agent can rely on either."""

import contextlib
import socket
import threading
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta

import pytest

from app.config import Settings
from app.db import Database
from app.google_auth import GoogleLogin
from app.inbox import Inbox
from app.mailbox.base import (
    EmailRefused,
    Mailbox,
    MailboxDisconnected,
    MailboxError,
    MailboxUnavailable,
    OutgoingEmail,
    PositionExpired,
    RecipientNotAllowed,
)
from app.mailbox.gmail import GmailMailbox, SendOnceHttp
from app.mailbox.local import LocalMailbox
from tests.fake_google import FakeGoogle

REMINDER = OutgoingEmail(
    to="customers+sharma@gmail.com",
    subject="Payment reminder: INV-101",
    body="Dear Rakesh Sharma,\n\nThis is a friendly reminder.",
    reply_to="agent+inv-101@gmail.com",
    marker="INV-101/1/1",
)


def reply(text: str) -> bytes:
    return f"From: customers@gmail.com\r\nSubject: Re: hi\r\n\r\n{text}".encode()


@dataclass
class Setup:
    mailbox: Mailbox
    receive: Callable[[bytes, str], str]


@pytest.fixture
def google() -> FakeGoogle:
    return FakeGoogle()


@pytest.fixture
def login(gmail_settings: Settings, database: Database) -> GoogleLogin:
    login = GoogleLogin(gmail_settings, database)
    login._save("refresh-token", "agent@gmail.com")
    return login


@pytest.fixture
def gmail(login: GoogleLogin, google: FakeGoogle) -> GmailMailbox:
    return GmailMailbox(login, "customers@gmail.com", http_factory=google.http)


@pytest.fixture(params=["local", "gmail"])
def setup(
    request: pytest.FixtureRequest, database: Database, gmail: GmailMailbox, google: FakeGoogle
) -> Setup:
    if request.param == "gmail":
        return Setup(gmail, google.deliver)
    local = LocalMailbox(database)
    return Setup(local, local.receive)


def test_a_reply_is_found_in_the_thread_it_answers(setup: Setup) -> None:
    start = setup.mailbox.current_position()
    sent = setup.mailbox.send(REMINDER)
    setup.receive(reply("Will pay on 30th December"), sent.thread_id)

    new = setup.mailbox.fetch_since(start)

    assert [email.text for email in new.emails] == ["Will pay on 30th December"]
    assert new.emails[0].thread_id == sent.thread_id
    assert new.emails[0].sender == "customers@gmail.com"
    assert new.emails[0].received_at.tzinfo is not None


def test_each_email_starts_its_own_thread(setup: Setup) -> None:
    assert setup.mailbox.send(REMINDER).thread_id != setup.mailbox.send(REMINDER).thread_id


def test_our_own_emails_are_not_read_as_replies(setup: Setup) -> None:
    start = setup.mailbox.current_position()
    setup.mailbox.send(REMINDER)

    assert setup.mailbox.fetch_since(start).emails == []


def test_mail_is_read_once_and_in_order(setup: Setup) -> None:
    setup.receive(reply("old"), "t0")
    start = setup.mailbox.current_position()
    for number in range(5):
        setup.receive(reply(str(number)), f"t{number}")

    first = setup.mailbox.fetch_since(start)
    second = setup.mailbox.fetch_since(first.position)

    assert [email.text for email in first.emails] == ["0", "1", "2", "3", "4"]
    assert second.emails == []


# Gmail only


def test_nobody_but_the_test_inbox_can_be_emailed(gmail: GmailMailbox, google: FakeGoogle) -> None:
    for address in ["sharma.traders@example.com", "customers@evil.com", "x-customers@gmail.com"]:
        email = OutgoingEmail(address, "Hi", "Hi", "agent@gmail.com", "m")
        with pytest.raises(RecipientNotAllowed):
            gmail.send(email)

    assert google.messages == {}


def test_replies_in_spam_are_still_read(gmail: GmailMailbox, google: FakeGoogle) -> None:
    start = gmail.current_position()
    google.deliver(reply("Paid"), "t", labels=("SPAM",))

    assert [email.text for email in gmail.fetch_since(start).emails] == ["Paid"]


def test_a_message_deleted_before_we_read_it_is_skipped(
    gmail: GmailMailbox, google: FakeGoogle
) -> None:
    start = gmail.current_position()
    del google.messages[google.deliver(reply("gone"), "t")]
    google.deliver(reply("here"), "t")

    assert [email.text for email in gmail.fetch_since(start).emails] == ["here"]


def test_an_old_position_is_reported(gmail: GmailMailbox) -> None:
    with pytest.raises(PositionExpired):
        gmail.fetch_since("5")


def test_the_login_is_renewed_when_needed_and_then_reused(
    gmail: GmailMailbox, google: FakeGoogle
) -> None:
    gmail.current_position()
    gmail.current_position()
    assert google.renewals == 1

    google.valid_access_token = "changed by google"
    gmail.current_position()
    assert google.renewals == 2


def test_a_withdrawn_login_disconnects_gmail(
    gmail: GmailMailbox, google: FakeGoogle, login: GoogleLogin
) -> None:
    google.login_withdrawn = True

    with pytest.raises(MailboxDisconnected):
        gmail.send(REMINDER)

    status = login.status()
    assert not status.connected
    assert status.email == "agent@gmail.com"
    assert "expired or been withdrawn" in (status.problem or "")

    google.login_withdrawn = False  # nothing is tried again until a person reconnects
    with pytest.raises(MailboxDisconnected):
        gmail.send(REMINDER)
    assert google.messages == {}


@pytest.mark.parametrize(
    ("status", "reason", "expected"),
    [
        (429, "rateLimitExceeded", MailboxUnavailable),
        (403, "userRateLimitExceeded", MailboxUnavailable),
        (503, "backendError", MailboxUnavailable),
        (403, "accessNotConfigured", MailboxError),
        (400, "invalidArgument", EmailRefused),
    ],
)
def test_temporary_and_lasting_errors_are_told_apart(
    gmail: GmailMailbox,
    google: FakeGoogle,
    login: GoogleLogin,
    status: int,
    reason: str,
    expected: type[MailboxError],
) -> None:
    gmail.current_position()
    google.fail_next = (status, reason)

    with pytest.raises(MailboxError) as error:
        gmail.send(REMINDER)

    assert type(error.value) is expected
    assert login.status().connected


def test_no_connection_is_temporary(login: GoogleLogin) -> None:
    class Offline:
        def request(self, *_: object, **__: object) -> None:
            raise OSError("no network")

    mailbox = GmailMailbox(login, "customers@gmail.com", http_factory=Offline)

    with pytest.raises(MailboxUnavailable):
        mailbox.current_position()
    assert login.status().connected


def test_a_sent_email_can_be_found_again_by_its_marker(setup: Setup) -> None:
    before = datetime(2026, 1, 1, tzinfo=UTC)
    first = setup.mailbox.send(REMINDER)
    for n in range(3):  # enough to need a second page
        setup.mailbox.send(replace(REMINDER, marker=f"INV-101/2/{n}"))

    assert setup.mailbox.find_sent(REMINDER.marker, before) == first
    assert setup.mailbox.find_sent("INV-999/1/1", before) is None


def test_an_email_whose_answer_was_lost_can_be_found(
    gmail: GmailMailbox, google: FakeGoogle
) -> None:
    google.lose_next_answer = True
    with pytest.raises(MailboxUnavailable):
        gmail.send(REMINDER)

    assert gmail.find_sent(REMINDER.marker, datetime(2026, 1, 1, tzinfo=UTC)) is not None


@pytest.mark.parametrize(("method", "times_received"), [("GET", 2), ("POST", 1)])
def test_the_network_library_never_sends_an_email_again_by_itself(
    method: str, times_received: int
) -> None:
    """A real connection that closes without an answer, after the request has arrived."""
    received = []
    with socket.create_server(("127.0.0.1", 0)) as server:

        def answer_nobody() -> None:
            with contextlib.suppress(OSError):
                while True:
                    connection, _ = server.accept()
                    received.append(connection.recv(65536))
                    connection.close()

        threading.Thread(target=answer_nobody, daemon=True).start()
        address = f"http://127.0.0.1:{server.getsockname()[1]}/send"
        with pytest.raises(OSError):
            SendOnceHttp(timeout=5).request(address, method)

    assert len(received) == times_received


def test_a_full_check_finds_only_recent_replies_in_order(
    gmail: GmailMailbox, google: FakeGoogle
) -> None:
    cutoff = datetime(2026, 12, 25, 12, tzinfo=UTC)
    google.received_at_ms = int(cutoff.timestamp() * 1000) - 60_000
    google.deliver(reply("too old"), "t")
    google.received_at_ms = int(cutoff.timestamp() * 1000) + 60_000
    for text in ("first", "second", "third"):
        google.deliver(reply(text), "t")
    google.deliver(reply("in spam"), "t", labels=("SPAM",))
    google.deliver(reply("deleted"), "t", labels=("TRASH",))
    gmail.send(REMINDER)

    new = gmail.fetch_after(cutoff)

    assert [email.text for email in new.emails] == ["first", "second", "third", "in spam"]
    assert new.position == gmail.current_position()


@pytest.mark.parametrize("already_seen", [0, 1])
def test_nothing_is_missed_or_repeated_when_the_position_is_too_old(
    gmail: GmailMailbox, google: FakeGoogle, database: Database, already_seen: int
) -> None:
    start = datetime(2026, 12, 25, 12, tzinfo=UTC)
    moment = start
    inbox = Inbox(database, gmail, real=lambda: moment)
    google.received_at_ms = int(start.timestamp() * 1000) - 60_000
    google.deliver(reply("from before the agent started"), "t")
    inbox.check()
    google.received_at_ms = int(start.timestamp() * 1000) + 60_000
    google.deliver(reply("one"), "t")
    if already_seen:
        moment = start + timedelta(minutes=2)
        inbox.check()
    google.received_at_ms = int(start.timestamp() * 1000) + 20 * 86_400_000
    google.deliver(reply("two"), "t")
    moment = start + timedelta(days=30)
    with database.transaction() as db:
        db.execute("UPDATE mail_position SET position = '5'")  # Gmail answers 404 to this

    assert inbox.check() == 2 - already_seen
    assert inbox.check() == 0  # the new position works again
    with database.transaction() as db:
        texts = [row["text"] for row in db.execute("SELECT text FROM incoming_email")]
    assert texts == ["one", "two"]
