"""Starts again from day 0: uv run python -m scripts.reset

Deletes everything the agent has recorded, but keeps the Gmail login. Emails already sent stay in
the mailboxes. Stop the agent first.
"""

import sys

from app.config import ConfigError, load_settings
from app.db import Database

KEEP = {"gmail_login"}


def reset(database: Database) -> None:
    with database.transaction() as db:
        db.execute("PRAGMA defer_foreign_keys = ON")  # so the order of deleting does not matter
        tables = db.execute(
            "SELECT name FROM sqlite_schema WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
        ).fetchall()
        for table in tables:
            if table["name"] not in KEEP:
                db.execute(f"DELETE FROM {table['name']}")  # noqa: S608


def main() -> None:
    try:
        path = load_settings().database_path
    except ConfigError as error:
        sys.exit(str(error))
    if not path.exists():
        sys.exit("There is nothing to reset.")
    if input(f"Delete all invoices, replies and activity in {path}? Type yes: ") != "yes":
        sys.exit("Nothing was changed.")
    reset(Database(path))
    print("Done. The agent will start again from day 0.")


if __name__ == "__main__":
    main()
