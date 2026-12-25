from collections.abc import Iterator
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import Flow
from pydantic import SecretStr

from app.config import Settings
from app.db import Database
from app.google_auth import GoogleLogin, LoginFailed
from app.mailbox.base import MailboxDisconnected
from app.main import CALLBACK_PATH, STATE_COOKIE, create_app

REFRESH_TOKEN = "the-long-lived-secret"


@pytest.fixture
def client(
    gmail_settings: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[TestClient]:
    def exchange(self: GoogleLogin, code: str, code_verifier: str) -> Credentials:
        assert code == "good-code"
        assert code_verifier
        return Credentials(token="t", refresh_token=REFRESH_TOKEN)  # type: ignore[no-untyped-call]

    monkeypatch.setattr(GoogleLogin, "_exchange", exchange)
    monkeypatch.setattr(GoogleLogin, "_read_address", lambda self, credentials: "Agent@gmail.com")
    app = create_app(gmail_settings, web_build=tmp_path / "none")
    with TestClient(app, base_url="http://127.0.0.1:8000", follow_redirects=False) as client:
        yield client


def start(client: TestClient) -> str:
    """Begins signing in, and returns the state value sent to Google."""
    address = client.get("/api/gmail/connect").headers["location"]
    return parse_qs(urlparse(address).query)["state"][0]


def test_asks_google_for_exactly_what_we_need(client: TestClient) -> None:
    response = client.get("/api/gmail/connect")
    address = urlparse(response.headers["location"])
    query = {name: values[0] for name, values in parse_qs(address.query).items()}

    assert address.hostname == "accounts.google.com"
    assert query["scope"].split() == [
        "https://www.googleapis.com/auth/gmail.send",
        "https://www.googleapis.com/auth/gmail.readonly",
    ]
    assert query["redirect_uri"] == "http://127.0.0.1:8000/api/gmail/callback"
    assert query["access_type"] == "offline"
    assert query["code_challenge_method"] == "S256"
    assert "client-secret" not in response.headers["location"]
    assert "HttpOnly" in response.headers["set-cookie"]


def test_signing_in_connects_gmail(client: TestClient) -> None:
    assert client.get("/api/gmail").json()["connected"] is False

    response = client.get(CALLBACK_PATH, params={"code": "good-code", "state": start(client)})

    assert response.headers["location"] == "/"
    assert client.get("/api/gmail").json() == {
        "in_use": True,
        "connected": True,
        "email": "agent@gmail.com",
        "problem": None,
    }


def test_a_wrong_state_is_rejected(client: TestClient) -> None:
    start(client)
    client.get(CALLBACK_PATH, params={"code": "good-code", "state": "forged"})

    status = client.get("/api/gmail").json()
    assert status["connected"] is False
    assert "did not start here" in status["problem"]


@pytest.mark.parametrize("cookie", [None, "from-another-sign-in"])
def test_another_browser_cannot_finish_the_sign_in(client: TestClient, cookie: str | None) -> None:
    state = start(client)
    client.cookies.clear()
    if cookie:
        client.cookies.set(STATE_COOKIE, cookie)
    client.get(CALLBACK_PATH, params={"code": "good-code", "state": state})

    assert client.get("/api/gmail").json()["connected"] is False


def test_an_answer_works_only_once(client: TestClient) -> None:
    state = start(client)
    cookies = dict(client.cookies)
    client.get(CALLBACK_PATH, params={"code": "good-code", "state": state})
    client.cookies.update(cookies)
    client.get(CALLBACK_PATH, params={"code": "good-code", "state": state})

    assert "already used" in client.get("/api/gmail").json()["problem"]


def test_refusing_access_is_explained(client: TestClient) -> None:
    client.get(CALLBACK_PATH, params={"error": "access_denied", "state": start(client)})

    assert "did not give access" in client.get("/api/gmail").json()["problem"]


def test_sign_in_moves_to_the_address_google_returns_to(client: TestClient) -> None:
    response = client.get("http://localhost:8000/api/gmail/connect")

    assert response.headers["location"] == "http://127.0.0.1:8000/api/gmail/connect"


def test_other_websites_cannot_reach_the_api(client: TestClient) -> None:
    assert client.get("/api/gmail", headers={"host": "evil.example"}).status_code == 400


def test_allowing_only_one_permission_is_refused(
    gmail_settings: Settings, database: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fetch_token(self: Flow, **_: object) -> None:
        raise Warning("Scope has changed")

    monkeypatch.setattr(Flow, "fetch_token", fetch_token)
    login = GoogleLogin(gmail_settings, database)
    _, state = login.start()

    with pytest.raises(LoginFailed, match="Both permissions"):
        login.finish("code", state, browser_state=state)


def test_the_token_cannot_be_read_from_the_database_or_the_api(
    client: TestClient, gmail_settings: Settings
) -> None:
    client.get(CALLBACK_PATH, params={"code": "good-code", "state": start(client)})

    stored = gmail_settings.database_path.read_bytes()
    assert b"agent@gmail.com" in stored  # we are looking at the right file
    assert REFRESH_TOKEN.encode() not in stored
    assert REFRESH_TOKEN not in client.get("/api/gmail").text

    login = GoogleLogin(gmail_settings, Database(gmail_settings.database_path))
    assert login.credentials().refresh_token == REFRESH_TOKEN


def test_a_changed_key_asks_for_a_new_login(gmail_settings: Settings, database: Database) -> None:
    GoogleLogin(gmail_settings, database)._save(REFRESH_TOKEN, "agent@gmail.com")
    new_key = SecretStr(Fernet.generate_key().decode())
    login = GoogleLogin(
        gmail_settings.model_copy(update={"token_encryption_key": new_key}), database
    )

    with pytest.raises(MailboxDisconnected, match="TOKEN_ENCRYPTION_KEY has changed"):
        login.credentials()
    assert not login.status().connected
