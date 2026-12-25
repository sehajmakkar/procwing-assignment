"""Checks what the model says a reply means, and turns it into one decision per invoice.

Nothing the model says is trusted by itself. Every date, amount and reference must be backed by the
customer's own words, and every invoice must be theirs. If not, the answer is refused.
"""

import re
from collections.abc import Iterable
from datetime import date, timedelta
from itertools import combinations

from pydantic import ValidationError

from app.formats import rupees
from app.matcher import INVOICE_NUMBER
from app.reader import Answer, BadAnswer, Fields, Question, SaidInstalment, Statement
from app.state_machine import Instalment, Reply, ReplyKind

LONGEST_PROMISE = timedelta(days=180)

# If one reply says several things about an invoice, the first of these counts.
ORDER = [
    ReplyKind.DISPUTE,
    ReplyKind.PAID,
    ReplyKind.STOP,
    ReplyKind.NEW_CONTACT,
    ReplyKind.PROMISE,
    ReplyKind.OTHER,
]

UNITS = {"k": 1_000, "lakh": 100_000, "lac": 100_000, "l": 100_000, "cr": 10**7, "crore": 10**7}
NUMBER = re.compile(r"(\d[\d,]*(?:\.\d+)?)\s*(k|lakh|lac|l|crore|cr)?s?\b", re.IGNORECASE)
DAY_NUMBER = re.compile(
    r"\b(\d{1,2})(?:(?:st|nd|rd|th)\b|\s*(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec))",
    re.IGNORECASE,
)
WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]


def decide(answer: Answer, question: Question) -> dict[str, Reply]:
    """What to do with each invoice. Raises BadAnswer if the model's answer does not hold up."""
    try:
        fields = Fields.model_validate_json(answer.text)
    except ValidationError:
        raise BadAnswer("The answer did not have the expected format") from None
    if not fields.statements:
        raise BadAnswer("The answer said nothing about the reply")
    for statement in fields.statements:
        # If no invoice is named, it is about the one we wrote to them about.
        statement.invoices = statement.invoices or [question.invoice_no]
        _check(statement, question, answer.said_on)
    return _combine(fields, question)


# Is it backed by the customer's words?


def _check(statement: Statement, question: Question, said_on: date) -> None:
    ours = {invoice.invoice_no for invoice in question.invoices}
    if unknown := set(statement.invoices) - ours:
        raise BadAnswer(f"{', '.join(sorted(unknown))} is not an open invoice of this customer")

    written = _numbers(question.text)
    amounts = [statement.paid_inr, *(part.amount_inr for part in statement.promises)]
    for amount in amounts:
        if amount is not None and (amount <= 0 or amount not in written):
            raise BadAnswer(f"The amount {rupees(amount)} is not in the reply")
    if statement.reference and _plain(statement.reference) not in _plain(question.text):
        raise BadAnswer("The payment reference is not in the reply")
    for part in statement.promises:
        if part.due_on is not None:
            _check_date(part, part.due_on, question.text, said_on)


def _check_date(part: SaidInstalment, due_on: date, text: str, said_on: date) -> None:
    if not _plain(part.when) or _plain(part.when) not in _plain(text):
        raise BadAnswer("The words that give the date are not in the reply")
    if not said_on <= due_on <= said_on + LONGEST_PROMISE:
        raise BadAnswer(f"The date {due_on:%d %b %Y} is in the past or too far away")
    days = {int(day) for day in DAY_NUMBER.findall(part.when)}
    if days and due_on.day not in days:
        raise BadAnswer(f'"{part.when}" is not {due_on:%d %b}')
    named = [day for day in WEEKDAYS if day in part.when.lower()]
    if len(named) == 1 and WEEKDAYS[due_on.weekday()] != named[0]:
        raise BadAnswer(f'"{part.when}" is not a {due_on:%A}')


def _numbers(text: str) -> set[int]:
    """Every whole amount written in the text, such as 2,00,000 or 2.5 lakh."""
    found = set()
    for digits, unit in NUMBER.findall(text):
        value = float(digits.replace(",", "")) * UNITS.get(unit.lower(), 1)
        found |= {int(value), round(value)}
    return found


def _plain(text: str) -> str:
    return " ".join(text.split()).casefold()


# One decision per invoice


def _combine(fields: Fields, question: Question) -> dict[str, Reply]:
    left = {invoice.invoice_no: invoice.left_inr for invoice in question.invoices}
    promised = {invoice.invoice_no: invoice.promised for invoice in question.invoices}
    said: dict[str, set[ReplyKind]] = {}
    notes: dict[str, list[str]] = {}
    paid: dict[str, int | None] = {}
    references: dict[str, str] = {}
    promises: dict[str, list[Instalment]] = {}

    def say(invoice_no: str, kind: ReplyKind, note: str | None = None) -> None:
        said.setdefault(invoice_no, set()).add(kind)
        if note and note not in notes.setdefault(invoice_no, []):
            notes[invoice_no].append(note)

    # Payments come first, because they decide which invoices "the rest" is about.
    for statement in fields.statements:
        if statement.kind == "paid":
            shares, note = _share_payment(statement, question, left)
            for invoice_no, amount in shares.items():
                say(invoice_no, ReplyKind.PAID, note)
                paid[invoice_no] = amount
                if statement.reference:
                    references[invoice_no] = statement.reference
    settled = {no for no, amount in paid.items() if amount is not None and amount >= left[no]}

    for statement in fields.statements:
        if statement.kind == "promise":
            about = [no for no in statement.invoices if no not in settled]
            if not about and question.invoice_no not in settled:
                about = [question.invoice_no]
            parts = [part for part in statement.promises if part.due_on is not None]
            for no in about:
                if not parts:
                    say(no, ReplyKind.OTHER, "They mean to pay, but give no date")
            for part in parts:
                assert part.due_on is not None  # noqa: S101
                chosen = _share_promise(part.amount_inr, about, left)
                if chosen is None:
                    for no in about:
                        note = f"{rupees(part.amount_inr or 0)} is promised for several invoices"
                        say(no, ReplyKind.UNREADABLE, f"{note}, but not how to divide it")
                    continue
                for no, amount in chosen.items():
                    if no != question.invoice_no and part.due_on in promised[no]:
                        continue  # "with the other one" says nothing new about the other one
                    say(no, ReplyKind.PROMISE)
                    item = Instalment(part.due_on, amount)
                    if item not in promises.setdefault(no, []):
                        promises[no].append(item)
        elif statement.kind != "paid":
            for no in statement.invoices:
                say(no, ReplyKind(statement.kind))

    if question.invoice_no not in said:
        say(question.invoice_no, ReplyKind.OTHER, "The reply is about another invoice")

    decisions = {}
    for no, kinds in sorted(said.items()):
        kind = ReplyKind.UNREADABLE
        if ReplyKind.UNREADABLE not in kinds:
            kind = next(kind for kind in ORDER if kind in kinds)
        parts_of = tuple(promises.get(no, ())) if kind in {"paid", "promise"} else ()
        if sum(part.amount_inr is None for part in parts_of) > 1:
            raise BadAnswer("Two parts of the promise have no amount")
        decisions[no] = Reply(
            kind,
            question.text,
            promises=parts_of,
            paid_inr=paid.get(no) if kind is ReplyKind.PAID else None,
            reference=references.get(no) if kind is ReplyKind.PAID else None,
            note=" ".join(f"{note}." for note in [*notes.get(no, []), _summary(fields)] if note),
        )
    return decisions


def _summary(fields: Fields) -> str:
    text = " ".join(fields.summary.split()).rstrip(".")
    return f"In short: {text[:200]}" if text else ""


def _share_payment(
    statement: Statement, question: Question, left: dict[str, int]
) -> tuple[dict[str, int | None], str | None]:
    """Which invoices a payment is for, and a note for the person who confirms it."""
    amount, about = statement.paid_inr, list(dict.fromkeys(statement.invoices))
    if amount is None:
        return dict.fromkeys(about), None

    numbers = {f"INV-{number}" for number in INVOICE_NUMBER.findall(question.text)}
    named = [no for no in left if no in numbers]
    # If the reply names no invoice, the amount itself may show which ones were paid.
    if match := _exact_match(amount, named or left, left):
        shares: dict[str, int | None] = {no: left[no] for no in match}
        if len(match) > 1:
            return shares, f"{rupees(amount)} is exactly {' plus '.join(match)}"
        return shares, None
    if len(about) > 1:
        return dict.fromkeys(about), f"{rupees(amount)} was paid for {len(about)} invoices together"
    return {about[0]: amount}, _shortfall(amount, left[about[0]])


def _shortfall(amount: int, left: int) -> str | None:
    """Customers often deduct tax before paying, which leaves a round percentage missing."""
    short = left - amount
    for percent in (1, 2, 5, 10):
        if short > 0 and abs(short - left * percent / 100) < 1:
            return f"That is {rupees(short)} short, which is {percent}% and may be tax (TDS)"
    return None


def _share_promise(
    amount: int | None, about: list[str], left: dict[str, int]
) -> dict[str, int | None] | None:
    if amount is None or len(about) == 1:
        return dict.fromkeys(about, amount)
    match = _exact_match(amount, about, left)
    return dict.fromkeys(match) if match else None


def _exact_match(amount: int, among: Iterable[str], left: dict[str, int]) -> tuple[str, ...] | None:
    """The invoices that add up to exactly this amount, if there is only one such group."""
    open_ones = sorted(no for no in among if left[no] > 0)
    groups = [
        group
        for size in range(1, len(open_ones) + 1)
        for group in combinations(open_ones, size)
        if sum(left[no] for no in group) == amount
    ]
    return groups[0] if len(groups) == 1 else None
