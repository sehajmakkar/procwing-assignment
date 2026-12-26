from pathlib import Path

import pytest

from app.config import ROOT, ConfigError, MailboxKind, ReaderKind, load_settings
from scripts.create_key import add_key


def write_env(folder: Path, text: str) -> Path:
    path = folder / ".env"
    path.write_text(text)
    return path


def test_runs_without_any_settings() -> None:
    settings = load_settings(env_file=None)

    assert settings.mailbox is MailboxKind.LOCAL
    assert settings.reader is ReaderKind.SAVED


def test_example_file_works_when_copied_unchanged() -> None:
    settings = load_settings(env_file=ROOT / ".env.example")

    assert settings.mailbox is MailboxKind.LOCAL
    assert settings.google_client_id is None


def test_gmail_names_every_missing_setting(tmp_path: Path) -> None:
    env = write_env(tmp_path, "MAILBOX=gmail\nGOOGLE_CLIENT_ID=abc\n")

    with pytest.raises(ConfigError) as error:
        load_settings(env)

    message = str(error.value)
    assert "GOOGLE_CLIENT_SECRET" in message
    assert "TOKEN_ENCRYPTION_KEY" in message
    assert "GOOGLE_CLIENT_ID" not in message


def test_gemini_needs_a_key(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="GEMINI_API_KEY"):
        load_settings(write_env(tmp_path, "READER=gemini\n"))


def test_unknown_choice_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="MAILBOX"):
        load_settings(write_env(tmp_path, "MAILBOX=pigeon\n"))


def test_errors_and_printed_settings_hide_secrets(tmp_path: Path) -> None:
    secret = "do-not-show-me"
    bad = write_env(tmp_path, f"MAILBOX=gmail\nGOOGLE_CLIENT_SECRET={secret}\nPORT={secret}\n")
    with pytest.raises(ConfigError) as error:
        load_settings(bad)
    assert secret not in str(error.value)

    good = write_env(tmp_path, f"GEMINI_API_KEY={secret}\n")
    assert secret not in repr(load_settings(good))


def test_an_unusable_encryption_key_is_explained_without_showing_it(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="create_key") as error:
        load_settings(write_env(tmp_path, "TOKEN_ENCRYPTION_KEY=too-short\n"))

    assert "too-short" not in str(error.value)


def test_create_key_fills_an_empty_setting_once(tmp_path: Path) -> None:
    env = write_env(tmp_path, "PORT=9000\nTOKEN_ENCRYPTION_KEY=\nCUSTOMER_INBOX=a@b.c\n")

    assert add_key(env) is True
    first = env.read_text()
    assert add_key(env) is False

    assert env.read_text() == first
    settings = load_settings(env)
    assert settings.token_encryption_key is not None
    assert (settings.port, settings.customer_inbox) == (9000, "a@b.c")


@pytest.mark.parametrize(
    ("line", "name"),
    [
        ("CUSTOMER_INBOX=sharma.traders@example.com", "CUSTOMER_INBOX"),
        ("CUSTOMER_INBOX=not-an-address", "CUSTOMER_INBOX"),
        ("CLOCK_SPEED=0", "CLOCK_SPEED"),
        ("CLOCK_SPEED=100000", "CLOCK_SPEED"),
        ("DAILY_EMAIL_LIMIT=501", "DAILY_EMAIL_LIMIT"),
        ("SECONDS_BETWEEN_TURNS=0", "SECONDS_BETWEEN_TURNS"),
        ("START_DATE=tomorrow", "START_DATE"),
    ],
)
def test_unsafe_sending_settings_are_refused(tmp_path: Path, line: str, name: str) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text(line)

    with pytest.raises(ConfigError, match=name):
        load_settings(env_file)


def test_the_example_settings_work_as_they_are() -> None:
    settings = load_settings(ROOT / ".env.example")

    assert settings.sends_email is True
    assert settings.start_date is None


def test_the_page_is_reachable_only_from_this_computer() -> None:
    assert load_settings(env_file=None).host == "127.0.0.1"


def test_the_example_file_leaves_the_address_to_the_docker_image() -> None:
    """The image sets HOST. A value in .env would replace it and make the page unreachable."""
    assert "HOST=" not in (ROOT / ".env.example").read_text()
