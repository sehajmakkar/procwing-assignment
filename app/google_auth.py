"""Signing in with Google, and keeping that login safe.

Only the refresh token is stored, and it is encrypted. Short-lived access tokens stay in memory.
"""

import secrets
from dataclasses import dataclass

import google_auth_httplib2
import httplib2
from cryptography.fernet import Fernet, InvalidToken
from google.auth.exceptions import TransportError
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import Flow
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

from app.config import Settings
from app.db import Database
from app.mailbox.base import MailboxDisconnected

SCOPES = [
    "https://www.googleapis.com/auth/gmail.send",
    "https://www.googleapis.com/auth/gmail.readonly",
]
TOKEN_ADDRESS = "https://oauth2.googleapis.com/token"  # noqa: S105
TIMEOUT_SECONDS = 30


class LoginFailed(Exception):
    """The person did not finish signing in, or Google refused. The message is safe to show."""


@dataclass(frozen=True)
class GmailStatus:
    connected: bool
    email: str | None = None
    problem: str | None = None


@dataclass(frozen=True)
class _PendingLogin:
    state: str
    code_verifier: str


class GoogleLogin:
    def __init__(self, settings: Settings, database: Database) -> None:
        if not (
            settings.google_client_id
            and settings.google_client_secret
            and settings.token_encryption_key
        ):
            raise ValueError("Google settings are missing")
        self._client_id = settings.google_client_id
        self._client_secret = settings.google_client_secret
        self._cipher = Fernet(settings.token_encryption_key.get_secret_value())
        self._redirect_address = f"http://127.0.0.1:{settings.port}/api/gmail/callback"
        self._database = database
        self._pending: _PendingLogin | None = None
        self._credentials: Credentials | None = None  # reused until its access token expires

    # Signing in

    def start(self) -> tuple[str, str]:
        """Returns Google's sign-in address, and the state value to keep in the browser."""
        flow = self._flow()
        address, state = flow.authorization_url(access_type="offline", prompt="consent")
        self._pending = _PendingLogin(state=state, code_verifier=flow.code_verifier)
        return address, state

    def finish(self, code: str | None, state: str | None, browser_state: str | None) -> None:
        """Checks the answer belongs to the login we started, then saves the new login."""
        pending, self._pending = self._pending, None  # an answer can be used once
        if (
            pending is None
            or not state
            or not browser_state
            or not secrets.compare_digest(state, pending.state)
            or not secrets.compare_digest(browser_state, pending.state)
        ):
            raise LoginFailed("That sign-in did not start here, or was already used. Try again.")
        if not code:
            raise LoginFailed("Google did not give access. Try again and allow both permissions.")

        credentials = self._exchange(code, pending.code_verifier)
        if not credentials.refresh_token:
            raise LoginFailed("Google did not return a lasting login. Try again.")
        self._save(credentials.refresh_token, self._read_address(credentials))

    def _exchange(self, code: str, code_verifier: str) -> Credentials:
        flow = self._flow(code_verifier)
        try:
            flow.fetch_token(code=code, timeout=TIMEOUT_SECONDS)
        except Warning:  # raised when the permissions given differ from those asked for
            raise LoginFailed("Both permissions are needed: send email and read email.") from None
        except Exception as error:
            raise LoginFailed(f"Google refused the sign-in ({type(error).__name__}).") from None
        credentials = flow.credentials
        if not isinstance(credentials, Credentials):
            raise LoginFailed("Google returned an unexpected kind of login.")
        return credentials

    def _read_address(self, credentials: Credentials) -> str:
        http = google_auth_httplib2.AuthorizedHttp(
            credentials, http=httplib2.Http(timeout=TIMEOUT_SECONDS)
        )
        try:
            gmail = build("gmail", "v1", http=http, cache_discovery=False)
            return str(gmail.users().getProfile(userId="me").execute()["emailAddress"])
        except HttpError as error:
            raise LoginFailed(f"Signed in, but Gmail refused: {error.reason}") from None
        except (TransportError, httplib2.HttpLib2Error, OSError):
            raise LoginFailed("Signed in, but Gmail could not be reached. Try again.") from None

    def _flow(self, code_verifier: str | None = None) -> Flow:
        config = {
            "web": {
                "client_id": self._client_id,
                "client_secret": self._client_secret.get_secret_value(),
                "auth_uri": "https://accounts.google.com/o/oauth2/v2/auth",
                "token_uri": TOKEN_ADDRESS,
            }
        }
        return Flow.from_client_config(
            config,
            scopes=SCOPES,
            redirect_uri=self._redirect_address,
            code_verifier=code_verifier,
            autogenerate_code_verifier=code_verifier is None,
        )

    # The saved login

    def status(self) -> GmailStatus:
        with self._database.transaction() as db:
            row = db.execute("SELECT email, problem FROM gmail_login").fetchone()
        if row is None:
            return GmailStatus(connected=False)
        return GmailStatus(
            connected=row["problem"] is None, email=row["email"], problem=row["problem"]
        )

    def credentials(self) -> Credentials:
        with self._database.transaction() as db:
            row = db.execute("SELECT encrypted_refresh_token, problem FROM gmail_login").fetchone()
        if row is None:
            raise MailboxDisconnected("Gmail has not been connected yet.")
        if row["problem"]:
            raise MailboxDisconnected(row["problem"])
        if self._credentials is not None:
            return self._credentials
        try:
            refresh_token = self._cipher.decrypt(row["encrypted_refresh_token"]).decode()
        except InvalidToken:
            problem = "The saved login cannot be opened, because TOKEN_ENCRYPTION_KEY has changed."
            self.mark_disconnected(problem)
            raise MailboxDisconnected(problem) from None
        self._credentials = Credentials(  # type: ignore[no-untyped-call]
            token=None,
            refresh_token=refresh_token,
            token_uri=TOKEN_ADDRESS,
            client_id=self._client_id,
            client_secret=self._client_secret.get_secret_value(),
            scopes=SCOPES,
        )
        return self._credentials

    def mark_disconnected(self, problem: str) -> None:
        self._credentials = None
        with self._database.transaction() as db:
            db.execute("UPDATE gmail_login SET problem = ?", (problem,))

    def _save(self, refresh_token: str, email: str) -> None:
        self._credentials = None
        encrypted = self._cipher.encrypt(refresh_token.encode())
        with self._database.transaction() as db:
            db.execute(
                "INSERT INTO gmail_login (id, email, encrypted_refresh_token, problem)"
                " VALUES (1, ?, ?, NULL)"
                " ON CONFLICT (id) DO UPDATE SET email = excluded.email,"
                " encrypted_refresh_token = excluded.encrypted_refresh_token, problem = NULL",
                (email.lower(), encrypted),
            )
