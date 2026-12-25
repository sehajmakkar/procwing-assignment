"""Reads invoices.csv and checks every row before anything is saved."""

import csv
import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path

COLUMNS = [
    "customer",
    "contact_name",
    "contact_email",
    "invoice_no",
    "invoice_date",
    "due_date",
    "amount_inr",
]


class InvoiceFileError(Exception):
    """The file cannot be used. The message lists every problem with its row number."""


@dataclass(frozen=True)
class InvoiceRow:
    customer: str
    contact_name: str
    contact_email: str
    invoice_no: str
    invoice_date: date
    due_date: date
    amount_inr: int


def read_invoices(path: Path) -> list[InvoiceRow]:
    rows: list[InvoiceRow] = []
    problems: list[str] = []
    seen: set[str] = set()
    contact_of: dict[str, tuple[str, str]] = {}
    owner_of: dict[str, str] = {}

    if not path.is_file():
        raise InvoiceFileError(f"There is no file {path}")
    with path.open(encoding="utf-8-sig", newline="") as file:
        reader = csv.DictReader(file)
        if reader.fieldnames != COLUMNS:
            raise InvoiceFileError(f"{path.name} must have the columns: {', '.join(COLUMNS)}")
        for cells in reader:
            try:
                row = _check(cells)
                if row.invoice_no in seen:
                    raise ValueError(f"{row.invoice_no} appears more than once")
                contact = (row.contact_name, row.contact_email)
                if contact_of.setdefault(row.customer, contact) != contact:
                    raise ValueError(f"{row.customer} has a different contact on another row")
                if owner_of.setdefault(row.contact_email, row.customer) != row.customer:
                    raise ValueError(f"{row.contact_email} belongs to another customer")
            except ValueError as error:
                problems.append(f"row {reader.line_num}: {error}")
                continue
            seen.add(row.invoice_no)
            rows.append(row)

    if problems:
        raise InvoiceFileError(f"{path.name} has problems:\n  " + "\n  ".join(problems))
    return rows


def _check(cells: dict[str, str | None]) -> InvoiceRow:
    if None in cells:
        raise ValueError("too many columns")
    values = {name: (cells[name] or "").strip() for name in COLUMNS}
    if empty := [name for name, value in values.items() if not value]:
        raise ValueError(f"{', '.join(empty)} is empty")
    if not all(value.isprintable() for value in values.values()):
        raise ValueError("a line break or hidden character is inside a value")
    if not re.fullmatch(r"INV-\d+", values["invoice_no"]):
        raise ValueError(f"'{values['invoice_no']}' is not an invoice number like INV-101")
    if not re.fullmatch(r"[^@\s]+@[^@\s]+", values["contact_email"]):
        raise ValueError(f"'{values['contact_email']}' is not an email address")
    if not re.fullmatch(r"[1-9]\d*", values["amount_inr"]):
        raise ValueError(f"amount '{values['amount_inr']}' is not a whole number above 0")
    invoice_date, due_date = _date(values["invoice_date"]), _date(values["due_date"])
    if due_date < invoice_date:
        raise ValueError("due_date is before invoice_date")
    return InvoiceRow(
        customer=values["customer"],
        contact_name=values["contact_name"],
        contact_email=values["contact_email"].lower(),
        invoice_no=values["invoice_no"],
        invoice_date=invoice_date,
        due_date=due_date,
        amount_inr=int(values["amount_inr"]),
    )


def _date(text: str) -> date:
    try:
        return date.fromisoformat(text)
    except ValueError:
        raise ValueError(f"'{text}' is not a date like 2026-11-30") from None
