"""The model's answers here are made up, to show what the checks accept and refuse."""

import json
from datetime import date
from typing import Any

import pytest

from app.checks import decide
from app.reader import Answer, BadAnswer, KnownInvoice, Question
from app.state_machine import Instalment, Reply, ReplyKind

TUESDAY = date(2026, 12, 22)


def check(
    text: str,
    *statements: dict[str, Any],
    invoices: dict[str, int] | None = None,
    about: str = "INV-101",
) -> dict[str, Reply]:
    known = tuple(KnownInvoice(no, left) for no, left in (invoices or {"INV-101": 75_090}).items())
    answer = {"summary": "What they said", "statements": list(statements)}
    question = Question(text, about, known, TUESDAY)
    return decide(Answer(json.dumps(answer), "test", TUESDAY), question)


def says(kind: str, *invoices: str, **fields: Any) -> dict[str, Any]:
    empty: dict[str, Any] = {"promises": [], "paid_inr": None, "reference": None}
    return {"kind": kind, "invoices": list(invoices or ["INV-101"]), **empty, **fields}


def part(when: str, due_on: str | None, amount: int | None = None) -> dict[str, Any]:
    return {"when": when, "due_on": due_on, "amount_inr": amount}


# Dates


def test_a_promise_with_two_parts() -> None:
    text = "We'll pay Rs 20,000 this Friday and the rest by mid-January."
    promises = [part("this Friday", "2026-12-25", 20_000), part("by mid-January", "2027-01-15")]
    reply = check(text, says("promise", promises=promises))["INV-101"]

    assert reply.kind is ReplyKind.PROMISE
    assert reply.promises == (
        Instalment(date(2026, 12, 25), 20_000),
        Instalment(date(2027, 1, 15), None),
    )
    assert reply.words == text


@pytest.mark.parametrize(
    ("text", "when", "due_on"),
    [
        ("Paying today", "today", "2026-12-21"),  # already past
        ("Paying in July", "in July", "2027-07-31"),  # too far away
        ("Will be paid on 31st", "on 31st", "2026-12-30"),  # not the day they wrote
        ("On 5th Jan", "5th Jan", "2027-01-06"),
        ("Paying this Friday", "this Friday", "2026-12-24"),  # a Thursday
        ("Will pay soon", "on 30th December", "2026-12-30"),  # words that are not there
        ("Will pay soon", "", "2026-12-30"),
    ],
)
def test_dates_that_do_not_fit_the_words_are_refused(text: str, when: str, due_on: str) -> None:
    with pytest.raises(BadAnswer):
        check(text, says("promise", promises=[part(when, due_on)]))


def test_a_promise_without_a_date_is_not_a_promise() -> None:
    promises = [part("once our buyer pays us", None)]
    reply = check("We pay once our buyer pays us", says("promise", promises=promises))["INV-101"]

    assert (reply.kind, reply.promises) == (ReplyKind.OTHER, ())
    assert "give no date" in reply.note


def test_two_parts_without_an_amount_are_refused() -> None:
    promises = [part("today", "2026-12-22"), part("tomorrow", "2026-12-23")]
    with pytest.raises(BadAnswer, match="no amount"):
        check("Some today, some tomorrow", says("promise", promises=promises))


# Amounts and references


@pytest.mark.parametrize(
    ("text", "amount"),
    [
        ("Paid Rs 2,00,000 today", 200_000),
        ("Paid 2.5 lakh", 250_000),
        ("Paid 50k", 50_000),
        ("Paid Rs. 40670/-", 40_670),
        ("Paid Rs 40,670.40", 40_670),
        ("Sent 1 crore", 10_000_000),
    ],
)
def test_ways_to_write_an_amount(text: str, amount: int) -> None:
    left = {"INV-101": 20_000_000}
    assert check(text, says("paid", paid_inr=amount), invoices=left)["INV-101"].paid_inr == amount


def test_an_amount_or_reference_the_customer_did_not_write_is_refused() -> None:
    with pytest.raises(BadAnswer, match="Rs 75,090 is not in the reply"):
        check("Paid", says("paid", paid_inr=75_090))
    with pytest.raises(BadAnswer, match="reference"):
        check("Paid by NEFT", says("paid", reference="HDFC123"))
    with pytest.raises(BadAnswer, match="Rs 0"):
        check("Paid 0", says("paid", paid_inr=0))


TRIDENT = {"INV-132": 584_590, "INV-133": 35_950, "INV-134": 131_660}


@pytest.mark.parametrize("named", [["INV-132"], ["INV-132", "INV-133", "INV-134"]])
def test_a_payment_that_equals_two_invoices_is_suggested_for_both(named: list[str]) -> None:
    result = check(
        "We have released Rs 1,67,610 today. Remaining by end of January.",
        says("paid", *named, paid_inr=167_610),
        says("promise", *named, promises=[part("by end of January", "2027-01-31")]),
        invoices=TRIDENT,
        about="INV-132",
    )

    assert {no: (reply.kind, reply.paid_inr) for no, reply in result.items()} == {
        "INV-132": ("promise", None),
        "INV-133": ("paid", 35_950),
        "INV-134": ("paid", 131_660),
    }
    assert "Rs 1,67,610 is exactly INV-133 plus INV-134" in result["INV-133"].note
    assert result["INV-132"].promises == (Instalment(date(2027, 1, 31), None),)
    assert result["INV-133"].promises == ()  # nothing is left to pay there


def test_an_amount_that_fits_two_ways_is_not_guessed() -> None:
    left = {"INV-1": 300, "INV-2": 100, "INV-3": 200}  # 300 is INV-1, or INV-2 plus INV-3
    result = check("Paid Rs 300", says("paid", "INV-2", paid_inr=300), invoices=left, about="INV-2")
    assert {no: reply.paid_inr for no, reply in result.items()} == {"INV-2": 300}


def test_a_payment_for_several_invoices_that_does_not_add_up_is_left_to_a_person() -> None:
    result = check(
        "Paid Rs 1,00,000 for these",
        says("paid", "INV-132", "INV-133", paid_inr=100_000),
        invoices=TRIDENT,
        about="INV-132",
    )
    assert {reply.paid_inr for reply in result.values()} == {None}
    assert "Rs 1,00,000 was paid for 2 invoices together" in result["INV-132"].note


def test_an_invoice_number_in_the_text_beats_a_matching_amount() -> None:
    text = "Paid Rs 35,950 against INV-132"
    paid = says("paid", "INV-132", paid_inr=35_950)
    result = check(text, paid, invoices=TRIDENT, about="INV-132")
    assert result["INV-132"].paid_inr == 35_950
    assert "INV-133" not in result


def test_two_per_cent_missing_is_explained_as_tax() -> None:
    left = {"INV-119": 41_500, "INV-120": 379_700}
    paid = says("paid", "INV-119", paid_inr=40_670)
    result = check("Paid the balance Rs 40,670", paid, invoices=left, about="INV-119")
    assert "Rs 830 short, which is 2% and may be tax (TDS)" in result["INV-119"].note


def test_a_promised_amount_for_several_invoices_needs_a_person_to_divide_it() -> None:
    promise = says(
        "promise", "INV-132", "INV-133", promises=[part("on 5th Jan", "2027-01-05", 100_000)]
    )
    result = check("Rs 1,00,000 on 5th Jan", promise, invoices=TRIDENT, about="INV-132")
    assert {reply.kind for reply in result.values()} == {ReplyKind.UNREADABLE}


# Invoices, and several things in one reply


@pytest.mark.parametrize("kind", ["other", "paid"])
def test_a_statement_without_an_invoice_is_about_the_one_we_asked_about(kind: str) -> None:
    left = {"INV-101": 75_090, "INV-102": 99_040}
    result = check("Hello", {**says(kind), "invoices": []}, invoices=left)
    assert {no: reply.kind for no, reply in result.items()} == {"INV-101": kind}


def test_only_this_customers_invoices_are_accepted() -> None:
    with pytest.raises(BadAnswer, match="INV-999 is not an open invoice of this customer"):
        check("INV-999 is paid", says("paid", "INV-999"))


def test_a_payment_and_a_promise_for_the_same_invoice_stay_together() -> None:
    reply = check(
        "Paid Rs 20,000 today. Balance by month end",
        says("paid", paid_inr=20_000),
        says("promise", promises=[part("by month end", "2026-12-31")]),
    )["INV-101"]
    assert (reply.kind, reply.paid_inr) == (ReplyKind.PAID, 20_000)
    assert reply.promises == (Instalment(date(2026, 12, 31), None),)


@pytest.mark.parametrize(
    ("kinds", "winner"),
    [
        (["promise", "dispute"], "dispute"),
        (["paid", "dispute"], "dispute"),
        (["other", "stop"], "stop"),
        (["promise", "stop"], "stop"),
        (["other", "new_contact"], "new_contact"),
        (["other", "paid"], "paid"),
    ],
)
def test_the_most_serious_statement_wins(kinds: list[str], winner: str) -> None:
    promises = [part("on 31st", "2026-12-31")]
    said = [says(kind, promises=promises if kind == "promise" else []) for kind in kinds]
    reply = check("Something on 31st", *said)["INV-101"]
    assert reply.kind == winner
    assert reply.promises == ()


def test_the_invoice_we_asked_about_is_never_forgotten() -> None:
    left = {"INV-101": 75_090, "INV-102": 99_040}
    result = check("INV-102 is paid", says("paid", "INV-102"), invoices=left)
    assert (result["INV-101"].kind, result["INV-102"].kind) == (ReplyKind.OTHER, ReplyKind.PAID)


def test_paying_with_the_other_invoice_does_not_change_the_other_plan() -> None:
    plan = (date(2026, 12, 25), date(2027, 1, 15))
    known = (KnownInvoice("INV-106", 78_730), KnownInvoice("INV-107", 38_470, plan))
    question = Question("Along with the other one", "INV-106", known, TUESDAY)
    promises = [part("along with the other one", "2027-01-15")]
    said = says("promise", "INV-106", "INV-107", promises=promises)
    answer = json.dumps({"summary": "", "statements": [said]})

    result = decide(Answer(answer, "test", TUESDAY), question)
    assert set(result) == {"INV-106"}
    assert result["INV-106"].promises == (Instalment(date(2027, 1, 15), None),)


@pytest.mark.parametrize(
    "answer",
    ["", "not json", "{}", '{"summary": "x", "statements": []}', '{"summary":"x","status":"paid"}'],
)
def test_answers_in_the_wrong_shape_are_refused(answer: str) -> None:
    question = Question("Paid", "INV-101", (KnownInvoice("INV-101", 1),), TUESDAY)
    with pytest.raises(BadAnswer):
        decide(Answer(answer, "test", TUESDAY), question)
