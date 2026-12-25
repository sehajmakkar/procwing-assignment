"""Turns our emails into raw messages, and raw messages into text."""

import logging
import re
from datetime import datetime
from email import message_from_bytes, policy
from email.message import EmailMessage
from email.utils import getaddresses
from html.parser import HTMLParser

from app.mailbox.base import Delivery, IncomingEmail, OutgoingEmail

MARKER_HEADER = "X-Followup-Id"

log = logging.getLogger(__name__)


def with_tag(address: str, tag: str) -> str:
    """name@host becomes name+tag@host. Gmail delivers both to the same inbox."""
    name, _, host = address.partition("@")
    return f"{name}+{tag}@{host}"


def without_tag(address: str) -> str:
    name, _, host = address.strip().lower().partition("@")
    return f"{name.partition('+')[0]}@{host}"


def build(email: OutgoingEmail, sender: str) -> EmailMessage:
    message = EmailMessage()
    message["From"] = sender
    message["To"] = email.to
    message["Reply-To"] = email.reply_to
    message["Subject"] = email.subject
    message[MARKER_HEADER] = email.marker
    if email.message_id:
        message["Message-ID"] = email.message_id
    message.set_content(email.body)
    return message


def parse(raw: bytes, id: str, thread_id: str, received_at: datetime) -> IncomingEmail:
    """Never fails, because one broken email must not stop the agent from reading the others."""
    try:
        return _parse(raw, id, thread_id, received_at)
    except Exception as error:
        log.warning("An email could not be read (%s). It is kept without its text.", type(error))
        return IncomingEmail(id, thread_id, "", (), "", "", received_at)


def _parse(raw: bytes, id: str, thread_id: str, received_at: datetime) -> IncomingEmail:
    message = message_from_bytes(raw, policy=policy.default)
    senders = _addresses(message, "From")
    return IncomingEmail(
        id=id,
        thread_id=thread_id,
        sender=senders[0] if senders else "",
        recipients=tuple(_addresses(message, "To", "Cc", "Delivered-To")),
        subject=str(message.get("Subject", "")),
        text=_text(message),
        received_at=received_at,
        delivery=_delivery(message, senders[0] if senders else ""),
    )


def _delivery(message: EmailMessage, sender: str) -> Delivery | None:
    actions = [
        str(section.get("Action", "")).strip().lower()
        for part in message.walk()
        if part.get_content_type() == "message/delivery-status"
        for section in part.walk()
        if section.get("Action")
    ]
    if "failed" in actions:
        return Delivery.FAILED
    if actions:
        return Delivery.DELAYED
    is_mail_server = sender.partition("@")[0] in {"mailer-daemon", "postmaster"}
    return Delivery.FAILED if is_mail_server else None


def _addresses(message: EmailMessage, *headers: str) -> list[str]:
    values = [str(value) for header in headers for value in message.get_all(header, [])]
    found = [address.lower() for _, address in getaddresses(values) if "@" in address]
    return list(dict.fromkeys(found))


def _text(message: EmailMessage) -> str:
    part = message.get_body(preferencelist=("plain", "html"))
    if part is None:
        return ""
    content = ""
    try:
        content = str(part.get_content())
        guess = part.get_content_charset() is None  # most likely UTF-8, though it does not say so
    except (LookupError, UnicodeError):  # the message names a character set that does not exist
        guess = True
    if guess:
        payload = part.get_payload(decode=True)
        content = payload.decode("utf-8", "replace") if isinstance(payload, bytes) else ""
    if part.get_content_type() == "text/html":
        content = _html_to_text(content)
    return content.replace("\r\n", "\n").strip()


class _TextOnly(HTMLParser):
    HIDDEN = frozenset({"style", "script", "head", "title"})
    LINE_BREAKS = frozenset({"br", "p", "div", "tr", "li", "blockquote", "h1", "h2", "h3"})

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.lines: list[str] = [""]
        self._hidden_depth = 0
        self._quote_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in self.HIDDEN:
            self._hidden_depth += 1
        elif tag in self.LINE_BREAKS:
            self._quote_depth += tag == "blockquote"
            self._new_line()

    def handle_endtag(self, tag: str) -> None:
        if tag in self.HIDDEN:
            self._hidden_depth = max(0, self._hidden_depth - 1)
        elif tag == "blockquote" and self._quote_depth:
            self._quote_depth -= 1
            self._new_line()

    def handle_data(self, data: str) -> None:
        if not self._hidden_depth:
            self.lines[-1] += re.sub(r"\s+", " ", data)

    def _new_line(self) -> None:
        """Marks quoted lines with >, as plain text emails do."""
        self.lines.append("> " if self._quote_depth else "")


def _html_to_text(html: str) -> str:
    parser = _TextOnly()
    parser.feed(html)
    parser.close()
    lines = [line.strip() for line in parser.lines]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines))
