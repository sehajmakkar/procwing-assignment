"""The preparation only. The run itself uses real Gmail and is started by hand."""

from pathlib import Path

import pytest

from app.config import MailboxKind, ReaderKind, Settings
from app.db import Database
from app.invoices_file import read_invoices
from app.loop import Agent
from scripts import live_run
from scripts.live_cycle import CUSTOMERS, prepare


def test_the_live_check_uses_two_customers_and_leaves_the_real_records_alone(
    gmail_settings: Settings, tmp_path: Path
) -> None:
    original = Database(gmail_settings.database_path)
    Agent(gmail_settings.model_copy(update={"mailbox": "local"}), original)  # loads 43 invoices
    with original.transaction() as db:
        db.execute("INSERT INTO gmail_login VALUES (1, 'agent@gmail.com', x'00', NULL)")
    folder = tmp_path / "trial"
    folder.mkdir()

    settings = prepare(gmail_settings, folder)

    rows = read_invoices(settings.invoices_file)
    assert {row.customer for row in rows} == CUSTOMERS
    assert len(rows) == 2
    with Database(settings.database_path).transaction() as db:
        assert db.execute("SELECT email FROM gmail_login").fetchone()[0] == "agent@gmail.com"
        assert db.execute("SELECT count(*) FROM invoice").fetchone()[0] == 0
    with original.transaction() as db:
        assert db.execute("SELECT count(*) FROM invoice").fetchone()[0] == 43


def test_the_live_run_has_five_invoices_of_different_customers(
    gmail_settings: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(live_run, "FOLDER", tmp_path / "live_run")
    original = Database(gmail_settings.database_path)
    with original.transaction() as db:
        db.execute("INSERT INTO gmail_login VALUES (1, 'agent@gmail.com', x'00', NULL)")

    for _ in range(2):  # a second run starts again
        settings = live_run.prepare(gmail_settings)
        rows = read_invoices(settings.invoices_file)
        assert {row.invoice_no for row in rows} == set(live_run.ANSWERS)
        assert len({row.customer for row in rows}) == 5  # so one answer never holds back another
        assert (settings.sending, settings.reader) == (True, ReaderKind.GEMINI)
        copy = Database(settings.database_path)
        with copy.transaction() as db:
            assert db.execute("SELECT count(*) FROM invoice").fetchone()[0] == 0
            assert db.execute("SELECT email FROM gmail_login").fetchone()[0] == "agent@gmail.com"
        Agent(
            settings.model_copy(update={"mailbox": MailboxKind.LOCAL, "reader": ReaderKind.SAVED}),
            copy,
        )
    with original.transaction() as db:
        assert db.execute("SELECT count(*) FROM invoice").fetchone()[0] == 0
