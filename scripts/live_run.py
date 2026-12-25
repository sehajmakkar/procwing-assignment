"""The whole agent on real Gmail, with five invoices: uv run python -m scripts.live_run

One invoice for each kind of answer: a promise, a dispute, a payment, something else, and silence.
It starts the normal program and page at one day a minute, so it ends after about 11 minutes.
It keeps its own database in var/, so the agent's records are not touched. Each run starts again.
"""

import csv
import sys

from app.__main__ import main as run_agent
from app.config import ROOT, ConfigError, MailboxKind, ReaderKind, Settings, load_settings
from app.db import Database
from app.google_auth import GoogleLogin
from scripts.live_cycle import copy_login

FOLDER = ROOT / "var" / "live_run"
ONE_DAY_A_MINUTE = 1440

ANSWERS = {
    "INV-101": "We will pay this tomorrow.",
    "INV-104": "The rate on this invoice is wrong. We agreed on a lower price.",
    "INV-108": "Paid this morning by NEFT, UTR N355261987654.",
    "INV-112": "Ok, noted.",
    "INV-122": None,
}
"""What to reply to each reminder, from the customer inbox. Any wording may be used."""


def prepare(settings: Settings) -> Settings:
    """Copies the Gmail login into an empty database, and picks the five invoices."""
    FOLDER.mkdir(parents=True, exist_ok=True)
    database = FOLDER / "live.db"
    database.unlink(missing_ok=True)
    copy_login(settings.database_path, database)

    invoices = FOLDER / "invoices.csv"
    with settings.invoices_file.open(encoding="utf-8-sig", newline="") as source:
        rows = [row for row in csv.reader(source) if {"invoice_no", *ANSWERS} & set(row)]
    with invoices.open("w", newline="") as file:
        csv.writer(file).writerows(rows)
    return settings.model_copy(
        update={
            "database_path": database,
            "invoices_file": invoices,
            "clock_speed": ONE_DAY_A_MINUTE,
            "sending": True,
            "reader": ReaderKind.GEMINI,
        }
    )


def main() -> None:
    try:
        settings = load_settings()
    except ConfigError as error:
        sys.exit(str(error))
    if settings.mailbox is not MailboxKind.GMAIL or settings.gemini_api_key is None:
        sys.exit("Set MAILBOX=gmail and GEMINI_API_KEY in .env first.")
    if not settings.database_path.exists():
        sys.exit("Connect Gmail first: start the agent, open the page and choose Connect Gmail.")
    login = GoogleLogin(settings, Database(settings.database_path)).status()
    if not login.connected:
        sys.exit("Gmail needs to be connected again: start the agent and open the page.")

    settings = prepare(settings)
    print("Five reminders go out now. Answer them from the customer inbox within 3 minutes:")
    for invoice_no, words in ANSWERS.items():
        print(f"  {invoice_no}: {words or '(do not answer, to see what silence does)'}")
    print(f"Watch it at http://127.0.0.1:{settings.port} and press Ctrl+C here to stop.")
    run_agent(settings)


if __name__ == "__main__":
    main()
