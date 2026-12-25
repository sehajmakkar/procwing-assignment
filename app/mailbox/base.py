"""What the rest of the agent knows about email. It never knows which mailbox is in use."""

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Protocol


@dataclass(frozen=True)
class OutgoingEmail:
    to: str
    subject: str
    body: str
    reply_to: str
    marker: str
    """Our own label for this email, used to find it again after a crash."""
    message_id: str | None = None
    """Usually left for the mail server to choose."""


@dataclass(frozen=True)
class SentEmail:
    id: str
    thread_id: str


class Delivery(StrEnum):
    """What a mail server told us about an email we sent."""

    FAILED = "failed"
    DELAYED = "delayed"


@dataclass(frozen=True)
class IncomingEmail:
    id: str
    thread_id: str
    sender: str
    recipients: tuple[str, ...]
    subject: str
    text: str
    received_at: datetime
    delivery: Delivery | None = None
    """Set when this is a notice from a mail server, not a person's reply."""


@dataclass(frozen=True)
class NewMail:
    emails: list[IncomingEmail]
    position: str
    """Where to continue from next time."""


class MailboxError(Exception):
    """Email could not be sent or read."""


class MailboxUnavailable(MailboxError):
    """A temporary problem. Trying again later may work."""


class MailboxDisconnected(MailboxError):
    """The login is missing, expired or withdrawn. A person has to connect again."""


class PositionExpired(MailboxError):
    """The saved position is too old, so the mailbox has to be checked in full."""


class EmailRefused(MailboxError):
    """This one email will never be accepted. Other emails may be fine."""


class RecipientNotAllowed(EmailRefused):
    """The address is not one of our test inboxes."""


class Mailbox(Protocol):
    def address(self) -> str:
        """The agent's own email address."""

    def send(self, email: OutgoingEmail) -> SentEmail: ...

    def find_sent(self, marker: str, since: datetime) -> SentEmail | None:
        """Looks for an email we may have sent, when a crash or lost answer left us unsure."""

    def current_position(self) -> str:
        """The position to start from, so older mail is not read as new."""

    def fetch_since(self, position: str) -> NewMail:
        """Mail received after the position, oldest first. Never includes our own emails."""

    def fetch_after(self, moment: datetime) -> NewMail:
        """The slower full check, for when the position is too old."""
