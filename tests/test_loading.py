import json
from pathlib import Path

import pytest

from app.config import ROOT
from app.invoices_file import COLUMNS, InvoiceFileError, read_invoices
from app.playbook import PlaybookError, load_playbook

GOOD = "A Co,Ann,a@x.com,INV-1,2026-10-01,2026-11-01,500"


def invoice_file(folder: Path, *rows: str) -> Path:
    path = folder / "invoices.csv"
    path.write_text("\n".join([",".join(COLUMNS), *rows]))
    return path


def test_the_real_invoices() -> None:
    rows = read_invoices(ROOT / "invoices.csv")

    assert len(rows) == 43
    assert len({row.customer for row in rows}) == 20
    assert sum(row.amount_inr for row in rows) == 98_88_360


@pytest.mark.parametrize(
    ("row", "problem"),
    [
        (GOOD, "INV-1 appears more than once"),
        ("B Co,Bob,b@x.com,INV-2,2026-10-01,2026-11-01,12.5", "'12.5' is not a whole number"),
        ("B Co,Bob,b@x.com,INV-2,2026-10-01,2026-11-01,0", "not a whole number above 0"),
        ("B Co,Bob,b@x.com,INV-2,2026-10-01,2026-11-01,-5", "not a whole number above 0"),
        ("B Co,Bob,b@x.com,INV-2,2026-10-01,30/11/2026,5", "'30/11/2026' is not a date"),
        ("B Co,Bob,b@x.com,INV-2,2026-10-01,2026-09-01,5", "due_date is before invoice_date"),
        ("B Co,Bob,not-an-email,INV-2,2026-10-01,2026-11-01,5", "is not an email address"),
        ("B Co,,b@x.com,INV-2,2026-10-01,2026-11-01,5", "contact_name is empty"),
        ("B Co,Bob,b@x.com,102,2026-10-01,2026-11-01,5", "is not an invoice number"),
        ("B Co,Bob,a@x.com,INV-2,2026-10-01,2026-11-01,5", "belongs to another customer"),
        ("A Co,Bob,b@x.com,INV-2,2026-10-01,2026-11-01,5", "different contact on another row"),
        ("B Co,Bob,b@x.com,INV-2,2026-10-01,2026-11-01,5,extra", "too many columns"),
        ("B Co,Bo\tb,b@x.com,INV-2,2026-10-01,2026-11-01,5", "hidden character"),
    ],
)
def test_a_bad_row_is_named(tmp_path: Path, row: str, problem: str) -> None:
    with pytest.raises(InvoiceFileError) as error:
        read_invoices(invoice_file(tmp_path, GOOD, row))

    assert "row 3: " in str(error.value)
    assert problem in str(error.value)


def test_every_problem_is_listed_at_once(tmp_path: Path) -> None:
    with pytest.raises(InvoiceFileError) as error:
        read_invoices(invoice_file(tmp_path, GOOD, GOOD, ",,,,,,"))

    assert "row 3" in str(error.value)
    assert "row 4" in str(error.value)


def test_missing_columns_are_explained(tmp_path: Path) -> None:
    path = tmp_path / "invoices.csv"
    path.write_text("customer,amount\nA,5\n")

    with pytest.raises(InvoiceFileError, match="must have the columns"):
        read_invoices(path)


def test_the_real_playbook() -> None:
    playbook = load_playbook(ROOT / "playbook.json")

    assert [step.day for step in playbook.steps] == [0, 3, 7]
    waits = [playbook.wait_after(step) for step in (1, 2, 3)]
    assert [wait.days if wait else None for wait in waits] == [3, 4, None]


@pytest.mark.parametrize(
    ("changes", "problem"),
    [
        ({"day": 3}, "later day"),
        ({"step": 5}, "numbered"),
        ({"body": "Hello {customer_mood}"}, "unknown field customer_mood"),
        ({"subject": ""}, "at least 1 character"),
    ],
)
def test_a_broken_playbook_is_refused(
    tmp_path: Path, changes: dict[str, object], problem: str
) -> None:
    steps = [
        {"step": 1, "name": "First", "day": 3, "subject": "s", "body": "b"},
        {"step": 2, "name": "Second", "day": 4, "subject": "s", "body": "b"} | changes,
    ]
    path = tmp_path / "playbook.json"
    path.write_text(json.dumps({"steps": steps}))

    with pytest.raises(PlaybookError, match=problem):
        load_playbook(path)
