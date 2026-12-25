"""The real mailbox, through the Gmail API."""

import base64
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

import google_auth_httplib2
import httplib2
from google.auth.exceptions import RefreshError, TransportError
from googleapiclient.discovery import build as build_service
from googleapiclient.errors import HttpError

from app.google_auth import TIMEOUT_SECONDS, GoogleLogin
from app.mailbox.base import (
    EmailRefused,
    IncomingEmail,
    MailboxDisconnected,
    MailboxError,
    MailboxUnavailable,
    NewMail,
    OutgoingEmail,
    PositionExpired,
    RecipientNotAllowed,
    SentEmail,
)
from app.mailbox.message import MARKER_HEADER, build, parse, without_tag

NOT_INCOMING = {"SENT", "DRAFT", "TRASH"}
RATE_LIMIT_REASONS = {"rateLimitExceeded", "userRateLimitExceeded"}


class _OneConnection:
    """Refuses to connect again. See SendOnceHttp."""

    _connected = False

    def connect(self) -> None:
        if self._connected:
            raise ConnectionError("The connection was lost before an answer came")
        self._connected = True
        super().connect()  # type: ignore[misc]


class _OneHttpConnection(_OneConnection, httplib2.HTTPConnectionWithTimeout):  # type: ignore[misc]
    pass


class _OneHttpsConnection(_OneConnection, httplib2.HTTPSConnectionWithTimeout):  # type: ignore[misc]
    pass


class SendOnceHttp(httplib2.Http):  # type: ignore[misc]
    """httplib2 repeats a request when the connection drops before the answer.

    That is harmless when reading. When sending, the customer could get the email twice, so here
    a request that changes something is tried once, and the outbox finds out what happened.
    """

    def request(self, uri: str, method: str = "GET", *args: Any, **kwargs: Any) -> Any:
        if method != "GET":
            secure = uri.startswith("https:")
            kwargs["connection_type"] = _OneHttpsConnection if secure else _OneHttpConnection
        return super().request(uri, method, *args, **kwargs)


class GmailMailbox:
    def __init__(
        self,
        login: GoogleLogin,
        customer_inbox: str,
        http_factory: Callable[[], Any] = lambda: SendOnceHttp(timeout=TIMEOUT_SECONDS),
    ) -> None:
        self._login = login
        self._customer_inbox = without_tag(customer_inbox)
        self._http_factory = http_factory

    def address(self) -> str:
        email = self._login.status().email
        if email is None:
            raise MailboxDisconnected("Gmail has not been connected yet.")
        return email

    def send(self, email: OutgoingEmail) -> SentEmail:
        # The last line of defence: whatever goes wrong elsewhere, no stranger is emailed.
        if without_tag(email.to) != self._customer_inbox:
            raise RecipientNotAllowed(f"{email.to} is not the test customer inbox")
        raw = base64.urlsafe_b64encode(build(email, self.address()).as_bytes()).decode()
        sent = self._call(lambda gmail: gmail.messages().send(userId="me", body={"raw": raw}))
        return SentEmail(id=sent["id"], thread_id=sent["threadId"])

    def find_sent(self, marker: str, since: datetime) -> SentEmail | None:
        after = int(since.timestamp()) - 60  # in case the two clocks differ
        page: str | None = None
        while True:
            answer = self._sent_since(after, page)
            for item in answer.get("messages", []):
                if self._marker(item["id"]) == marker:
                    return SentEmail(id=item["id"], thread_id=item["threadId"])
            page = answer.get("nextPageToken")
            if not page:
                return None

    def current_position(self) -> str:
        return str(self._call(lambda gmail: gmail.getProfile(userId="me"))["historyId"])

    def fetch_since(self, position: str) -> NewMail:
        ids: dict[str, None] = {}  # keeps the order and drops repeats
        newest, page = position, None
        while True:
            answer = self._history(position, page)
            newest = str(answer.get("historyId", newest))
            for entry in answer.get("history", []):
                for added in entry.get("messagesAdded", []):
                    if not NOT_INCOMING & set(added["message"].get("labelIds", [])):
                        ids[added["message"]["id"]] = None
            page = answer.get("nextPageToken")
            if not page:
                break
        emails = [email for id in ids if (email := self._read(id)) is not None]
        return NewMail(emails=emails, position=newest)

    def fetch_after(self, moment: datetime) -> NewMail:
        # The position is read first, so mail arriving during the check is seen again next time.
        position = self.current_position()
        after = int(moment.timestamp())
        ids: list[str] = []
        page: str | None = None
        while True:
            answer = self._received_since(after, page)
            ids += [item["id"] for item in answer.get("messages", [])]
            page = answer.get("nextPageToken")
            if not page:
                break
        emails = [email for id in reversed(ids) if (email := self._read(id)) is not None]
        return NewMail(emails=emails, position=position)

    def _received_since(self, after: int, page: str | None) -> dict[str, Any]:
        # Gmail may put a real reply in Spam, so Spam is included and the rest is left out.
        return self._call(
            lambda gmail: gmail.messages().list(
                userId="me",
                q=f"after:{after} -in:sent -in:drafts -in:trash",
                includeSpamTrash=True,
                pageToken=page,
            )
        )

    def raw_message(self, id: str) -> bytes:
        answer = self._call(lambda gmail: gmail.messages().get(userId="me", id=id, format="raw"))
        return base64.urlsafe_b64decode(answer["raw"])

    def _sent_since(self, after: int, page: str | None) -> dict[str, Any]:
        return self._call(
            lambda gmail: gmail.messages().list(
                userId="me", labelIds=["SENT"], q=f"after:{after}", pageToken=page
            )
        )

    def _marker(self, id: str) -> str | None:
        try:
            answer = self._call(
                lambda gmail: gmail.messages().get(
                    userId="me", id=id, format="metadata", metadataHeaders=[MARKER_HEADER]
                )
            )
        except _NotFound:  # deleted between the two requests
            return None
        for header in answer.get("payload", {}).get("headers", []):
            if header["name"].lower() == MARKER_HEADER.lower():
                return str(header["value"])
        return None

    def _history(self, position: str, page: str | None) -> dict[str, Any]:
        try:
            return self._call(
                lambda gmail: gmail.history().list(
                    userId="me",
                    startHistoryId=position,
                    historyTypes="messageAdded",
                    pageToken=page,
                )
            )
        except _NotFound:
            raise PositionExpired("Gmail no longer has changes from that far back") from None

    def _read(self, id: str) -> IncomingEmail | None:
        try:
            answer = self._call(
                lambda gmail: gmail.messages().get(userId="me", id=id, format="raw")
            )
        except _NotFound:  # deleted between the two requests
            return None
        if NOT_INCOMING & set(answer.get("labelIds", [])):
            return None
        return parse(
            base64.urlsafe_b64decode(answer["raw"]),
            id=answer["id"],
            thread_id=answer["threadId"],
            received_at=datetime.fromtimestamp(int(answer["internalDate"]) / 1000, UTC),
        )

    def _call(self, request: Callable[[Any], Any]) -> dict[str, Any]:
        """Makes one request, and turns Google's many errors into the few we act on."""
        http = google_auth_httplib2.AuthorizedHttp(
            self._login.credentials(), http=self._http_factory()
        )
        try:
            service = build_service("gmail", "v1", http=http, cache_discovery=False)
            answer: dict[str, Any] = request(service.users()).execute()
            return answer
        except RefreshError as error:
            if error.retryable:
                raise MailboxUnavailable("Google could not renew the login just now") from error
            raise self._disconnected() from error
        except HttpError as error:
            status = int(error.resp.status)
            if status == 401:
                raise self._disconnected() from error
            if status == 404:
                raise _NotFound(error.reason) from error
            if status == 429 or status >= 500 or _reasons(error) & RATE_LIMIT_REASONS:
                raise MailboxUnavailable(f"Gmail answered {status}: {error.reason}") from error
            problem = EmailRefused if status in {400, 413} else MailboxError
            raise problem(f"Gmail answered {status}: {error.reason}") from error
        except (TransportError, httplib2.HttpLib2Error, OSError) as error:
            raise MailboxUnavailable("Gmail could not be reached") from error

    def _disconnected(self) -> MailboxDisconnected:
        problem = "Google no longer accepts the login. It has expired or been withdrawn."
        self._login.mark_disconnected(problem)
        return MailboxDisconnected(problem)


class _NotFound(MailboxError):
    pass


def _reasons(error: HttpError) -> set[str]:
    details = error.error_details
    if not isinstance(details, list):
        return set()
    return {str(item.get("reason")) for item in details if isinstance(item, dict)}
