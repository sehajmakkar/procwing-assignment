"""The preparation only. The run itself uses real Gmail and is started by hand."""

from pathlib import Path

from app.config import Settings
from app.db import Database
from app.invoices_file import read_invoices
from app.loop import Agent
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
