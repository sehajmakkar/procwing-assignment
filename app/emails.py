"""Turns a playbook step into the email for one invoice."""

import re

from app.formats import indian_number, long_date
from app.mailbox.base import OutgoingEmail
from app.mailbox.message import with_tag
from app.playbook import Playbook
from app.state_machine import Invoice


def write_email(
    playbook: Playbook,
    invoice: Invoice,
    step: int,
    agent_address: str,
    customer_inbox: str,
    marker: str,
) -> OutgoingEmail:
    """Asks for what is still owed, which is less than the invoice after a part payment."""
    template = playbook.steps[step - 1]
    details = {
        "invoice_no": invoice.invoice_no,
        "contact_name": invoice.contact_name,
        "amount_inr": indian_number(invoice.outstanding_inr),
        "due_date": long_date(invoice.due_date),
    }
    return OutgoingEmail(
        to=customer_address(invoice.contact_email, customer_inbox),
        subject=template.subject.format(**details),
        body=template.body.format(**details),
        reply_to=with_tag(agent_address, invoice.invoice_no.lower()),
        marker=marker,
    )


def customer_address(contact_email: str, customer_inbox: str) -> str:
    """The addresses in invoices.csv are placeholders, so one test inbox plays every customer.

    sharma.traders@example.com becomes inbox+sharma.traders@host, which shows who was emailed.
    """
    name = re.sub(r"[^a-z0-9.-]", "-", contact_email.partition("@")[0].lower())
    return with_tag(customer_inbox, name)
