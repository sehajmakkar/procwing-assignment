"""Shows the rules at work on five of the sample customers. No email and no AI are involved.

Run it with: uv run python -m scripts.demo_rules
It uses a temporary database, so nothing you have is changed.
"""

import tempfile
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from app.clock import INDIA, Clock, from_text
from app.config import ROOT
from app.db import Database
from app.invoices_file import read_invoices
from app.playbook import load_playbook
from app.state_machine import Instalment, Invoices, Reply, ReplyKind


class Demo:
    def __init__(self, folder: Path) -> None:
        self.moment = datetime(2026, 12, 21, 3, 30, tzinfo=UTC)
        self.database = Database(folder / "demo.db")
        clock = Clock(self.database, real=lambda: self.moment)
        self.invoices = Invoices(self.database, clock, load_playbook(ROOT / "playbook.json"))
        self.invoices.add(read_invoices(ROOT / "invoices.csv"))

    def wait(self, days: int) -> None:
        self.moment += timedelta(days=days)
        self.invoices.pass_time()

    def show(self, title: str, invoice_no: str) -> None:
        print(f"\n{title} ({invoice_no})")
        with self.database.transaction() as db:
            rows = db.execute(
                "SELECT * FROM activity WHERE invoice_no = ? ORDER BY id", (invoice_no,)
            ).fetchall()
        for row in rows:
            day = from_text(row["at"]).astimezone(INDIA)
            said = f'"{row["customer_words"]}" ' if row["customer_words"] else ""
            print(f"  {day:%d %b}  {row['actor']:<6}  {said}{row['reason']}")
        print(f"  Now: {self.invoices.get(invoice_no).status.replace('_', ' ')}")


def main() -> None:
    with tempfile.TemporaryDirectory() as folder:
        demo = Demo(Path(folder))
        invoices = demo.invoices
        demo.wait(days=1)

        invoices.apply_reply(
            "INV-101",
            Reply(
                ReplyKind.PROMISE,
                "we will release the payment by 30th December",
                promises=(Instalment(date(2026, 12, 30)),),
            ),
        )
        invoices.apply_reply("INV-103", Reply(ReplyKind.DISPUTE, "2 of the 10 coils were damaged"))
        invoices.apply_reply("INV-103", Reply(ReplyKind.PAID, "Already paid"))
        invoices.apply_reply(
            "INV-121",
            Reply(
                ReplyKind.PAID,
                "Paid Rs 2,00,000 today. Balance by month end",
                paid_inr=2_00_000,
                promises=(Instalment(date(2026, 12, 31)),),
            ),
        )
        invoices.apply_reply(
            "INV-119", Reply(ReplyKind.PAID, "deducted TDS of 2%, paid Rs 40,670", paid_inr=40_670)
        )
        for step, days in ((1, 3), (2, 4), (3, 1)):
            invoices.record_sent("INV-118", step)
            if step == 1:
                invoices.apply_reply("INV-118", Reply(ReplyKind.OTHER, "Noted."))
            demo.wait(days)

        invoices.not_received("INV-103", note="nothing in the bank")
        invoices.record_payment("INV-121", 2_00_000)
        invoices.record_payment("INV-119", 40_670, settles_in_full=True, note="2% TDS")
        demo.wait(days=2)

        demo.show("A promise that passes", "INV-101")
        demo.show("A dispute, then 'already paid'", "INV-103")
        demo.show("Part paid, the rest promised", "INV-121")
        demo.show("Paid less tax", "INV-119")
        demo.show("Replied, but promised nothing", "INV-118")


if __name__ == "__main__":
    main()
