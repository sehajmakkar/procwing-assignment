"""Runs one fast playbook cycle on real Gmail: uv run python -m scripts.live_cycle

Sends 6 emails to the customer inbox: three each for the two customers with a single invoice.
It works on a temporary copy of the database, so the agent's own records are not touched.
"""

import csv
import sqlite3
import sys
import tempfile
import time
from pathlib import Path

from app.clock import from_text
from app.config import ConfigError, MailboxKind, Settings, load_settings
from app.db import Database
from app.google_auth import GoogleLogin
from app.loop import Agent, Worker
from app.mailbox.gmail import GmailMailbox
from scripts.reset import reset

CUSTOMERS = {"Kaveri Steel Works", "Mehta Logistics"}
ONE_DAY_IN_20_SECONDS = 4320
LONGEST_RUN_SECONDS = 420


def copy_login(source: Path, copy: Path) -> None:
    """Makes an empty database that holds only the Gmail login."""
    with sqlite3.connect(source) as original, sqlite3.connect(copy) as target:
        original.backup(target)
    original.close()
    target.close()
    reset(Database(copy))


def prepare(settings: Settings, folder: Path) -> Settings:
    """Copies the Gmail login into an empty database, and picks the two customers."""
    copy = folder / "live.db"
    copy_login(settings.database_path, copy)

    invoices = folder / "invoices.csv"
    with settings.invoices_file.open(encoding="utf-8-sig", newline="") as source:
        rows = [row for row in csv.reader(source) if row[0] in CUSTOMERS | {"customer"}]
    with invoices.open("w", newline="") as file:
        csv.writer(file).writerows(rows)
    return settings.model_copy(
        update={
            "database_path": copy,
            "invoices_file": invoices,
            "clock_speed": ONE_DAY_IN_20_SECONDS,
            "sending": True,
        }
    )


def run(settings: Settings) -> bool:
    database = Database(settings.database_path)
    assert settings.customer_inbox is not None  # noqa: S101 - required when Gmail is used
    mailbox = GmailMailbox(GoogleLogin(settings, database), settings.customer_inbox)
    agent = Agent(settings, database, mailbox=mailbox)
    worker = Worker(agent, settings.seconds_between_turns)
    shown = 0
    started = time.monotonic()
    while time.monotonic() - started < LONGEST_RUN_SECONDS:
        wait = worker.run_once()
        if worker.problem:
            print(f"  Held up: {worker.problem}")
        with database.transaction() as db:
            rows = db.execute(
                "SELECT * FROM activity WHERE id > ? ORDER BY id", (shown,)
            ).fetchall()
            left = db.execute("SELECT count(*) FROM invoice WHERE status = 'chasing'").fetchone()[0]
            emails = db.execute("SELECT * FROM outbound_email ORDER BY id").fetchall()
        for row in rows:
            shown = row["id"]
            print(f"  {row['at'][:10]}  {row['invoice_no']}  {row['action']}: {row['reason']}")
        if not left:
            break
        time.sleep(wait)

    found = all(
        mailbox.find_sent(email["marker"], from_text(email["tried_at"])) for email in emails
    )
    print(f"\nSent: {sum(email['state'] == 'sent' for email in emails)} of 6")
    print(f"Every email found in Gmail's Sent folder by its marker: {'yes' if found else 'NO'}")
    print(f"Both invoices handed over at the end: {'yes' if not left else 'NO'}")
    return len(emails) == 6 and found and not left


def main() -> None:
    try:
        settings = load_settings()
    except ConfigError as error:
        sys.exit(str(error))
    if settings.mailbox is not MailboxKind.GMAIL:
        sys.exit("Set MAILBOX=gmail in .env first.")
    with tempfile.TemporaryDirectory() as folder:
        sys.exit(0 if run(prepare(settings, Path(folder))) else 1)


if __name__ == "__main__":
    main()
