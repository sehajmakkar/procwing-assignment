"""Checks matching with replies typed by a person on real Gmail.

1. uv run python -m scripts.live_replies send
2. Reply from the customer inbox to both emails, one on the web and one on a phone.
3. uv run python -m scripts.live_replies check

It keeps its own small database in var/, so the agent's records are not touched.
"""

import sys
import time

from app.config import ROOT, ConfigError, MailboxKind, Settings, load_settings
from app.db import Database
from app.google_auth import GoogleLogin
from app.loop import Agent
from app.mailbox.base import MailboxError
from scripts.live_cycle import prepare

FOLDER = ROOT / "var" / "live_replies"


def start(settings: Settings, sending: bool) -> tuple[Agent, Database]:
    settings = settings.model_copy(
        update={
            "database_path": FOLDER / "live.db",
            "invoices_file": FOLDER / "invoices.csv",
            "clock_speed": 1,
            "sending": sending,
        }
    )
    database = Database(settings.database_path)
    return Agent(settings, database, GoogleLogin(settings, database)), database


def send(settings: Settings) -> None:
    FOLDER.mkdir(parents=True, exist_ok=True)
    prepare(settings, FOLDER)
    agent, database = start(settings, sending=True)
    for _ in range(2):
        agent.turn()
        time.sleep(settings.seconds_between_turns)
    with database.transaction() as db:
        for row in db.execute("SELECT subject FROM outbound_email WHERE state = 'sent'"):
            print(f"Sent: {row['subject']}")
    print("Reply to both from the customer inbox, then run this again with 'check'.")


def check(settings: Settings) -> bool:
    if not (FOLDER / "live.db").exists():
        sys.exit("Nothing has been sent yet. Run this with 'send' first.")
    agent, database = start(settings, sending=False)
    agent.turn()
    with database.transaction() as db:
        replies = db.execute(
            "SELECT * FROM incoming_email WHERE state <> 'ignored' ORDER BY received_at"
        ).fetchall()
    for row in replies:
        print(f"Reply about {row['invoice_no'] or 'an unknown invoice'}")
        print(f"  How we know: {row['match_reason']}")
        print(f"  New words:   {row['new_text']!r}")
    matched = {row["invoice_no"] for row in replies if row["state"] == "matched"}
    print(f"\nInvoices with a matched reply: {len(matched)} of 2")
    return len(matched) == 2


def main() -> None:
    if sys.argv[1:] not in (["send"], ["check"]):
        sys.exit(__doc__)
    try:
        settings = load_settings()
        if settings.mailbox is not MailboxKind.GMAIL:
            sys.exit("Set MAILBOX=gmail in .env first.")
        if sys.argv[1] == "send":
            send(settings)
        elif not check(settings):
            sys.exit(1)
    except (ConfigError, MailboxError) as error:
        sys.exit(str(error))


if __name__ == "__main__":
    main()
