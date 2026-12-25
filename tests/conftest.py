from pathlib import Path

import pytest
from cryptography.fernet import Fernet
from pydantic import SecretStr

from app.config import MailboxKind, Settings
from app.db import Database


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the developer's own environment variables out of the tests."""
    for name in Settings.model_fields:
        monkeypatch.delenv(name.upper(), raising=False)
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def database(tmp_path: Path) -> Database:
    return Database(tmp_path / "test.db")


@pytest.fixture
def local_settings(tmp_path: Path) -> Settings:
    return Settings(_env_file=None, database_path=tmp_path / "test.db")


@pytest.fixture
def gmail_settings(tmp_path: Path) -> Settings:
    return Settings(
        _env_file=None,
        mailbox=MailboxKind.GMAIL,
        database_path=tmp_path / "test.db",
        google_client_id="client-id",
        google_client_secret=SecretStr("client-secret"),
        token_encryption_key=SecretStr(Fernet.generate_key().decode()),
        customer_inbox="customers@gmail.com",
    )
