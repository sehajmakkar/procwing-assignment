"""Settings, read from environment variables or a local .env file.

With no settings at all, the app runs on the local mailbox and saved answers, so it can be
tried without any credentials. Choosing Gmail or Gemini makes their secrets required.
"""

import re
from datetime import date
from enum import StrEnum
from pathlib import Path
from typing import Self

from cryptography.fernet import Fernet
from pydantic import Field, SecretStr, ValidationError, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.clock import FASTEST

ROOT = Path(__file__).resolve().parent.parent


class MailboxKind(StrEnum):
    LOCAL = "local"
    GMAIL = "gmail"


class ReaderKind(StrEnum):
    SAVED = "saved"
    GEMINI = "gemini"


class ConfigError(Exception):
    """The settings are unusable. The message names settings but never shows their values."""


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=ROOT / ".env",
        env_ignore_empty=True,
        extra="ignore",
        hide_input_in_errors=True,
    )

    mailbox: MailboxKind = MailboxKind.LOCAL
    reader: ReaderKind = ReaderKind.SAVED
    host: str = "127.0.0.1"  # only the Docker image changes this
    port: int = 8000
    database_path: Path = ROOT / "var" / "agent.db"
    invoices_file: Path = ROOT / "invoices.csv"
    playbook_file: Path = ROOT / "playbook.json"

    sending: bool | None = None
    clock_speed: float = Field(default=1, gt=0, le=FASTEST)
    start_date: date | None = None
    silence_days: int = Field(default=3, ge=0)
    daily_email_limit: int = Field(default=200, ge=1, le=500)
    seconds_between_turns: float = Field(default=2, ge=1, le=60)

    google_client_id: str | None = None
    google_client_secret: SecretStr | None = None
    token_encryption_key: SecretStr | None = None
    customer_inbox: str | None = None
    gemini_api_key: SecretStr | None = None
    gemini_model: str = "gemini-3.5-flash-lite"
    gemini_backup_model: str | None = "gemini-3.1-flash-lite"
    replies_per_minute: int = Field(default=10, ge=1, le=600)

    @property
    def sends_email(self) -> bool:
        """Real email starts only when someone asks for it. The local mailbox reaches nobody."""
        return self.mailbox is MailboxKind.LOCAL if self.sending is None else self.sending

    @property
    def first_day(self) -> date | None:
        """The sample replies were written around 22 December 2026, so that is when they fit."""
        trying_it_out = self.mailbox is MailboxKind.LOCAL and self.reader is ReaderKind.SAVED
        return self.start_date or (date(2026, 12, 21) if trying_it_out else None)

    @field_validator("customer_inbox")
    @classmethod
    def inbox_must_be_real(cls, address: str | None) -> str | None:
        if address is not None:
            address = address.strip().lower()
            if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", address):
                raise ValueError("not an email address")
            if re.search(r"[@.]example\.(com|org|net)$", address):
                raise ValueError("a placeholder; use an inbox you control")
        return address

    @field_validator("token_encryption_key")
    @classmethod
    def key_must_be_usable(cls, key: SecretStr | None) -> SecretStr | None:
        if key is not None:
            try:
                Fernet(key.get_secret_value())
            except ValueError:
                raise ValueError(
                    "not a valid key; clear it and run: uv run python -m scripts.create_key"
                ) from None
        return key

    @model_validator(mode="after")
    def require_secrets_for_chosen_services(self) -> Self:
        needed: list[str] = []
        if self.mailbox is MailboxKind.GMAIL:
            needed += [
                "google_client_id",
                "google_client_secret",
                "token_encryption_key",
                "customer_inbox",
            ]
        if self.reader is ReaderKind.GEMINI:
            needed += ["gemini_api_key"]

        missing = [name.upper() for name in needed if getattr(self, name) is None]
        if missing:
            raise ValueError(f"missing {', '.join(missing)}")
        return self


def load_settings(env_file: Path | None = ROOT / ".env") -> Settings:
    try:
        return Settings(_env_file=env_file)
    except ValidationError as error:
        problems = []
        for item in error.errors(include_input=False, include_context=False, include_url=False):
            name = ".".join(str(part) for part in item["loc"]).upper()
            problems.append(
                f"  - {name + ': ' if name else ''}{item['msg'].removeprefix('Value error, ')}"
            )
        raise ConfigError(
            "Cannot start. Fix these settings in .env (see .env.example):\n" + "\n".join(problems)
        ) from None
