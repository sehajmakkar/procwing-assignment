import re
from datetime import date

import pytest

from app.clock import Clock
from app.config import ROOT
from app.db import Database
from app.emails import customer_address, write_email
from app.formats import long_date
from app.invoices_file import read_invoices
from app.mailbox.base import OutgoingEmail
from app.playbook import load_playbook
from app.state_machine import Invoices

PLAYBOOK = load_playbook(ROOT / "playbook.json")
ROWS = read_invoices(ROOT / "invoices.csv")


@pytest.fixture
def invoices(database: Database) -> Invoices:
    invoices = Invoices(database, Clock(database), PLAYBOOK)
    invoices.add(ROWS)
    return invoices


def write(invoices: Invoices, invoice_no: str, step: int) -> OutgoingEmail:
    return write_email(
        PLAYBOOK, invoices.get(invoice_no), step, "agent@gmail.com", "customers@gmail.com", "m"
    )


def test_the_first_reminder_in_full(invoices: Invoices) -> None:
    email = write(invoices, "INV-101", 1)

    assert email.to == "customers+sharma.traders@gmail.com"
    assert email.reply_to == "agent+inv-101@gmail.com"
    assert email.subject == "Payment reminder: INV-101"
    assert email.body == (
        "Dear Rakesh Sharma,\n\n"
        "This is a friendly reminder that invoice INV-101 for Rs 75,090, due on "
        "30 November 2026, is still outstanding.\n\n"
        "Could you please share the expected payment date?\n\n"
        "Regards,\nAccounts Receivable"
    )


def test_all_129_emails_are_complete_and_go_only_to_the_test_inbox(invoices: Invoices) -> None:
    emails = [write(invoices, row.invoice_no, step) for row in ROWS for step in (1, 2, 3)]

    assert len(emails) == 129
    for email in emails:
        assert not re.search(r"[{}]", email.subject + email.body)
        assert re.fullmatch(r"customers\+[a-z0-9.-]+@gmail\.com", email.to)
        assert "example.com" not in email.to + email.reply_to + email.subject + email.body


def test_every_customer_gets_a_different_address() -> None:
    contacts = {row.contact_email for row in ROWS}

    assert len({customer_address(contact, "customers@gmail.com") for contact in contacts}) == 20


def test_after_a_part_payment_only_the_rest_is_asked_for(invoices: Invoices) -> None:
    invoices.record_payment("INV-101", 25_090)

    body = write(invoices, "INV-101", 2).body
    assert "Rs 50,000" in body
    assert "75,090" not in body


def test_dates_have_no_leading_zero() -> None:
    assert long_date(date(2026, 12, 5)) == "5 December 2026"
