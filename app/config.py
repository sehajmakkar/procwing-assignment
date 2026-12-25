"""Settings, read from environment variables or a local .env file.

With no settings at all, the app runs on the local mailbox and saved answers, so it can be
tried without any credentials. Choosing Gmail or Gemini makes their secrets required.
"""

from enum import StrEnum
from pathlib import Path
from typing import Self

from cryptography.fernet import Fernet
from pydantic import SecretStr, ValidationError, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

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
    port: int = 8000
    database_path: Path = ROOT / "var" / "agent.db"

    google_client_id: str | None = None
    google_client_secret: SecretStr | None = None
    token_encryption_key: SecretStr | None = None
    customer_inbox: str | None = None
    gemini_api_key: SecretStr | None = None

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
