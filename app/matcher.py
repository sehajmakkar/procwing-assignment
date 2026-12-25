"""Works out which customer and invoice a reply is about. It never guesses.

The strongest evidence is used first: the email thread, then the address the reply was sent to,
then an invoice number, then the sender. Only facts are used here, never the model.
"""

import re
import sqlite3
from dataclasses import dataclass
from enum import StrEnum

from app.emails import customer_address
from app.mailbox.message import without_tag
from app.state_machine import FINISHED

INVOICE_NUMBER = re.compile(
    r"\binv(?:oices?)?(?:\s*(?:no|number|num)\b)?[\s.:#-]*(\d{3,})\b", re.IGNORECASE
)
"""INV-101, inv 101, INV101, Invoice no. 101 and Invoice #101."""


class Clue(StrEnum):
    THREAD = "thread"
    ADDRESS = "address"
    NUMBER = "number"
    SENDER = "sender"
    PERSON = "person"


@dataclass(frozen=True)
class Match:
    invoice_no: str | None
    customer_id: int | None
    """Can be known even when the invoice is not."""
    clue: Clue | None
    reason: str
    related: bool = True
    """False when nothing connects the email to our invoices."""


@dataclass(frozen=True)
class ReplyFacts:
    thread_id: str
    sender: str
    recipients: tuple[str, ...]
    subject: str
    new_text: str


def match(
    db: sqlite3.Connection, facts: ReplyFacts, agent_address: str, customer_inbox: str
) -> Match:
    row = db.execute(
        "SELECT invoice_no FROM outbound_email WHERE thread_id = ?", (facts.thread_id,)
    ).fetchone()
    if row:
        return _found(db, row["invoice_no"], Clue.THREAD, "It is in the thread of our email")

    addressed = _invoices(db, _numbers_in_addresses(facts.recipients, agent_address))
    if len(addressed) == 1:
        reason = "It was sent to this invoice's own reply address"
        return _found(db, addressed[0], Clue.ADDRESS, reason)

    is_test_inbox = facts.sender == without_tag(customer_inbox)
    customer_id = _customer(db, facts.sender, customer_inbox)
    known_sender = customer_id is not None or is_test_inbox

    named = _invoices(db, INVOICE_NUMBER.findall(f"{facts.subject}\n{facts.new_text}"))
    if named:
        owners = {_owner(db, invoice_no) for invoice_no in named}
        if not known_sender:
            return Match(None, None, None, f"An unknown sender wrote about {', '.join(named)}")
        if len(owners) > 1 or (customer_id is not None and owners != {customer_id}):
            reason = f"It names {', '.join(named)}, which do not all belong to this customer"
            return Match(None, customer_id, None, reason)
        return _found(db, named[0], Clue.NUMBER, f"It names {named[0]}")

    if customer_id is not None:
        invoices = db.execute(
            "SELECT invoice_no, status FROM invoice WHERE customer_id = ? ORDER BY invoice_no",
            (customer_id,),
        ).fetchall()
        unfinished = [row["invoice_no"] for row in invoices if row["status"] not in FINISHED]
        if len(unfinished) == 1:
            reason = "The sender has only one open invoice"
            return _found(db, unfinished[0], Clue.SENDER, reason)
        reason = f"The sender has {len(unfinished) or 'no'} open invoices, and names none"
        return Match(None, customer_id, None, reason)

    if is_test_inbox:
        reason = "It came from the test inbox, which plays every customer, and names no invoice"
        return Match(None, None, None, reason)
    if addressed or _is_reply_address(facts.recipients, agent_address):
        reason = "An unknown sender used a reply address we could not match"
        return Match(None, None, None, reason)
    return Match(None, None, None, "The sender is not a customer", related=False)


def _found(db: sqlite3.Connection, invoice_no: str, clue: Clue, reason: str) -> Match:
    return Match(invoice_no, _owner(db, invoice_no), clue, reason)


def _owner(db: sqlite3.Connection, invoice_no: str) -> int:
    row = db.execute(
        "SELECT customer_id FROM invoice WHERE invoice_no = ?", (invoice_no,)
    ).fetchone()
    return int(row["customer_id"])


def _invoices(db: sqlite3.Connection, numbers: list[str]) -> list[str]:
    """Only numbers that exist, in the order they were written."""
    found = []
    for invoice_no in dict.fromkeys(f"INV-{number}" for number in numbers):
        if db.execute("SELECT 1 FROM invoice WHERE invoice_no = ?", (invoice_no,)).fetchone():
            found.append(invoice_no)
    return found


def _numbers_in_addresses(recipients: tuple[str, ...], agent_address: str) -> list[str]:
    return [
        found[1]
        for address in recipients
        if without_tag(address) == agent_address.lower()
        and (found := re.search(r"\+inv-(\d+)@", address))
    ]


def _is_reply_address(recipients: tuple[str, ...], agent_address: str) -> bool:
    return bool(_numbers_in_addresses(recipients, agent_address))


def _customer(db: sqlite3.Connection, sender: str, customer_inbox: str) -> int | None:
    for row in db.execute("SELECT id, contact_email FROM customer"):
        contact = row["contact_email"]
        if sender in {contact, customer_address(contact, customer_inbox)}:
            return int(row["id"])
    return None
