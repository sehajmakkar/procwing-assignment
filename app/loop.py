"""The agent's work, one turn at a time, for as long as the program runs."""

import logging
import threading
from collections.abc import Callable
from datetime import datetime
from typing import Protocol

from app.clock import Clock, real_now
from app.config import ROOT, MailboxKind, ReaderKind, Settings
from app.db import Database
from app.google_auth import GoogleLogin
from app.inbox import Inbox
from app.invoices_file import read_invoices
from app.mailbox.base import Mailbox, MailboxError
from app.mailbox.gmail import GmailMailbox
from app.mailbox.local import LocalMailbox
from app.outbox import Outbox
from app.playbook import load_playbook
from app.reader import GeminiReader, Reader, SavedReader
from app.replies import Replies
from app.state_machine import Invoices
from app.understanding import Understanding

LOCAL_CUSTOMER_INBOX = "customers@local.test"
LONGEST_WAIT_SECONDS = 60.0
SAVED_ANSWERS = ROOT / "evals" / "answers" / "gemini-3.5-flash-lite.json"

log = logging.getLogger(__name__)


class Agent:
    """Everything the agent is made of, and the order it works in."""

    def __init__(
        self,
        settings: Settings,
        database: Database,
        login: GoogleLogin | None = None,
        real: Callable[[], datetime] = real_now,
        mailbox: Mailbox | None = None,
        reader: Reader | None = None,
    ) -> None:
        self.playbook = playbook = load_playbook(settings.playbook_file)
        rows = read_invoices(settings.invoices_file)
        self.clock = Clock(database, settings.clock_speed, settings.first_day, real)
        self.invoices = Invoices(database, self.clock, playbook, settings.silence_days)
        self.sending = settings.sends_email
        self.daily_limit = settings.daily_email_limit
        customer_inbox = settings.customer_inbox or LOCAL_CUSTOMER_INBOX
        if mailbox is None:
            if settings.mailbox is MailboxKind.GMAIL:
                assert login is not None  # noqa: S101
                mailbox = GmailMailbox(login, customer_inbox)
            else:
                mailbox = LocalMailbox(database)
        self._mailbox = mailbox
        self.inbox = Inbox(database, mailbox, real)
        self.replies = Replies(database, self.invoices, self.clock, customer_inbox)
        self.understanding = Understanding(
            database,
            self.invoices,
            reader or _reader(settings),
            real,
            settings.replies_per_minute if settings.reader is ReaderKind.GEMINI else 600,
        )
        self.outbox = Outbox(
            database,
            self.clock,
            self.invoices,
            playbook,
            mailbox,
            customer_inbox,
            settings.daily_email_limit,
            real,
        )
        self.invoices.add(rows)

    def turn(self) -> None:
        """Always reads before it sends. If the mailbox cannot be read, nothing else happens.

        At most one email goes out per turn, so mail is checked again right before every email,
        and the time between turns sets the pace.
        """
        self.clock.remember()
        self.inbox.check()
        self.replies.match_new(self._mailbox.address())
        self.understanding.read_next()
        self.outbox.settle_unsure()
        self.invoices.pass_time()
        if self.sending and not self.clock.paused:
            self.outbox.send_next()


def _reader(settings: Settings) -> Reader:
    if settings.reader is ReaderKind.SAVED:
        return SavedReader(SAVED_ANSWERS)
    assert settings.gemini_api_key is not None  # noqa: S101
    models = [settings.gemini_model]
    if settings.gemini_backup_model and settings.gemini_backup_model not in models:
        models.append(settings.gemini_backup_model)
    return GeminiReader(settings.gemini_api_key.get_secret_value(), models)


class HasTurns(Protocol):
    def turn(self) -> None: ...


class Worker:
    """Runs turns in the background. A failed turn is tried again, waiting longer each time."""

    def __init__(self, agent: HasTurns, seconds_between_turns: float) -> None:
        self._agent = agent
        self._seconds = seconds_between_turns
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._failures = 0
        self.problem: str | None = None
        """Why the last turn failed, until one succeeds."""

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="agent", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        """Lets the current turn finish, so an email is not left half recorded."""
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=35)

    def run_once(self) -> float:
        """Does one turn, and returns how many seconds to wait before the next."""
        try:
            self._agent.turn()
        except MailboxError as error:
            self._failed(str(error))
        except Exception as error:  # the loop must survive anything, or invoices are forgotten
            log.exception("A turn failed unexpectedly")
            self._failed(f"Unexpected problem ({type(error).__name__}). See the program's output.")
        else:
            if self.problem:
                log.info("Working again")
            self.problem, self._failures = None, 0
        return min(self._seconds * 2.0 ** min(self._failures, 10), LONGEST_WAIT_SECONDS)

    def _failed(self, problem: str) -> None:
        if problem != self.problem:
            log.warning("The agent is held up: %s", problem)
        self.problem = problem
        self._failures += 1

    def _run(self) -> None:
        while not self._stop.is_set():
            self._stop.wait(self.run_once())
