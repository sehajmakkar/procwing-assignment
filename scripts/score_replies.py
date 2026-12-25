"""Measures how well Gemini's answers, after our checks, match the results we wrote down.

uv run python -m scripts.score_replies ask gemini-3.5-flash-lite   (real Gemini, needs a key)
uv run python -m scripts.score_replies report                      (uses the saved answers)

Answers are saved in evals/answers. Asking again only fills in what is missing, so delete a file
after changing the prompt. The report is written to evals/report.md.
"""

import json
import re
import sys
import time
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

from app.checks import decide
from app.config import ROOT, ConfigError, load_settings
from app.formats import rupees
from app.invoices_file import read_invoices
from app.reader import (
    Answer,
    BadAnswer,
    GeminiReader,
    KnownInvoice,
    Question,
    ReaderBroken,
    ReaderUnavailable,
    saved_key,
)
from app.state_machine import Reply, ReplyKind
from app.understanding import BAD_ANSWERS_ALLOWED, ForAPerson, check_owner
from scripts.samples import read_samples

EVALS = ROOT / "evals"
ANSWERS = EVALS / "answers"
MUST_NOT_MISS = {"paid", "dispute", "stop"}
SECONDS_BETWEEN_CALLS = 4.5
PATIENCE = 60
"""Longer than the agent waits, so that a slow model can still be compared."""

Outcome = dict[str, dict[str, Any]]


@dataclass(frozen=True)
class Case:
    name: str
    question: Question
    expected: Outcome
    accept: tuple[str, ...] = ()
    """Other kinds that are just as safe, for the one reply where it does not matter."""


@dataclass
class Score:
    cases: int = 0
    right_kind: int = 0
    all_right: int = 0
    dangerous: int = 0
    promises: int = 0
    right_promises: int = 0
    several_tries: int = 0
    misses: list[str] = field(default_factory=list)


def load_cases() -> tuple[list[Case], list[Case]]:
    """The 41 samples, and our own new replies."""
    rows = {row.invoice_no: row for row in read_invoices(ROOT / "invoices.csv")}
    owners = {no: row.customer for no, row in rows.items()}

    def case(name: str, item: dict[str, Any], invoice: str, text: str, read_on: date) -> Case:
        before = {no: (date.fromisoformat(day),) for no, day in item.get("before", {}).items()}
        known = tuple(
            KnownInvoice(no, row.amount_inr, before.get(no, ()))
            for no, row in sorted(rows.items())
            if row.customer == owners[invoice]
        )
        accept = tuple(item.get("accept", ()))
        return Case(name, Question(text, invoice, known, read_on), item["expect"], accept)

    samples = {sample.number: sample for sample in read_samples()}
    ours = json.loads((EVALS / "samples.json").read_text(encoding="utf-8"))
    new = json.loads((EVALS / "new_replies.json").read_text(encoding="utf-8"))
    return [
        case(
            f"#{item['number']}",
            item,
            samples[item["number"]].invoices[0],
            samples[item["number"]].text,
            date.fromisoformat(ours["read_on"]),
        )
        for item in ours["replies"]
    ], [
        case(item["id"], item, item["invoice"], item["text"], date.fromisoformat(new["read_on"]))
        for item in new["replies"]
    ]


def outcome(decisions: dict[str, Reply], question: Question) -> Outcome:
    """The decisions in the form of our labels, with every amount written out."""
    return {
        no: _written_out(
            reply.kind,
            [(part.due_on.isoformat(), part.amount_inr) for part in reply.promises],
            reply.paid_inr,
            reply.reference,
            question,
            no,
        )
        for no, reply in decisions.items()
    }


def expected(case: Case) -> Outcome:
    return {
        no: _written_out(
            item["kind"],
            [(part["due_on"], part.get("amount_inr")) for part in item.get("promises", [])],
            item.get("paid_inr"),
            item.get("reference"),
            case.question,
            no,
        )
        for no, item in case.expected.items()
    }


def _written_out(
    kind: str,
    promises: list[tuple[str, int | None]],
    paid: int | None,
    reference: str | None,
    question: Question,
    invoice_no: str,
) -> dict[str, Any]:
    left = next(item.left_inr for item in question.invoices if item.invoice_no == invoice_no)
    left -= (paid or 0) + sum(amount or 0 for _, amount in promises)
    return {
        "kind": str(kind),
        "promises": sorted((day, amount or left) for day, amount in promises),
        "paid": paid,
        "reference": reference,
    }


def read(case: Case, saved: dict[str, Any]) -> tuple[Outcome, int]:
    """What the agent would do, and how many answers it took."""
    question = case.question
    try:
        rows = read_invoices(ROOT / "invoices.csv")
        ours = {invoice.invoice_no for invoice in question.invoices}
        check_owner(question.text, {row.invoice_no for row in rows} - ours)
    except ForAPerson as reason:
        return _to_a_person(question, str(reason)), 0
    item = saved.get(saved_key(question.invoice_no, question.text))
    if item is None:
        raise KeyError(case.name)
    if item["answer"] is None:
        return _to_a_person(question, item["problem"]), item["tries"]
    answer = Answer(json.dumps(item["answer"]), "saved", question.said_on)
    try:
        return outcome(decide(answer, question), question), item["tries"]
    except BadAnswer as error:  # the checks have become stricter since it was saved
        return _to_a_person(question, str(error)), item["tries"]


def _to_a_person(question: Question, reason: str) -> Outcome:
    reply = Reply(ReplyKind.UNREADABLE, question.text, note=reason)
    return outcome({question.invoice_no: reply}, question)


def score(cases: list[Case], saved: dict[str, Any]) -> Score:
    result = Score(cases=len(cases))
    for case in cases:
        want = expected(case)
        got, tries = read(case, saved)
        # "Anything else" changes nothing, so it does not matter on an invoice we did not list.
        got = {no: item for no, item in got.items() if no in want or item["kind"] != "other"}
        kinds = {no: item["kind"] for no, item in got.items()}
        right = {no: item["kind"] for no, item in want.items()}
        result.several_tries += tries > 1
        if case.accept:
            kind_ok = set(kinds.values()) <= set(case.accept)
            details_ok = kind_ok
        else:
            kind_ok, details_ok = kinds == right, got == want
        result.right_kind += kind_ok
        result.all_right += details_ok
        if any(right[no] in MUST_NOT_MISS and kinds.get(no, "other") == "other" for no in right):
            result.dangerous += 1
        for no, item in want.items():
            if item["promises"]:
                result.promises += 1
                result.right_promises += got.get(no, {}).get("promises") == item["promises"]
        if not details_ok:
            result.misses.append(
                f"- **{case.name}** ({case.question.invoice_no}): "
                f"expected {_describe(want)}; got {_describe(got)}"
            )
    return result


def _describe(items: Outcome) -> str:
    parts = []
    for no, item in sorted(items.items()):
        text = f"{no} {item['kind']}"
        if item["paid"]:
            text += f" {rupees(item['paid'])}"
        if item["reference"]:
            text += f" ({item['reference']})"
        for day, amount in item["promises"]:
            text += f", {rupees(amount)} by {day}"
        parts.append(text)
    return "; ".join(parts)


def report() -> str:
    samples, new = load_cases()
    everything = {saved_key(c.question.invoice_no, c.question.text) for c in [*samples, *new]}
    models = {path.stem: _load(path)["answers"] for path in sorted(ANSWERS.glob("*.json"))}
    models = {name: saved for name, saved in models.items() if everything <= set(saved)}
    lines = [
        "# How well replies are understood",
        "",
        "Written by `uv run python -m scripts.score_replies report` from saved Gemini answers.",
        "It scores what the agent would do after our checks, against results written down before",
        "any prompt was tried. The new replies were not used to improve the prompt. Two of them",
        "were typed on real Gmail. The rest were written for this test, so real customers will be",
        "harder.",
        "",
        "| Model | Replies | Right kind | Everything right | Promise dates and amounts "
        "| Payment, dispute or stop missed | Needed another try |",
        "|---|---|---|---|---|---|---|",
    ]
    misses = []
    for model, saved in models.items():
        for title, cases in (("41 samples", samples), ("new replies", new)):
            result = score(cases, saved)
            lines.append(
                f"| `{model}` | {title} | {result.right_kind} of {result.cases} "
                f"| {result.all_right} of {result.cases} "
                f"| {result.right_promises} of {result.promises} "
                f"| {result.dangerous} | {result.several_tries} |"
            )
            if result.misses:
                misses += ["", f"### `{model}`, {title}", "", *result.misses]
    return "\n".join([*lines, "", "## Every miss", *(misses or ["", "None."]), ""])


def ask(model: str) -> None:
    key = load_settings().gemini_api_key
    if key is None:
        sys.exit("Set GEMINI_API_KEY in .env first.")
    reader = GeminiReader(key.get_secret_value(), [model], seconds_to_wait=PATIENCE)
    path = ANSWERS / f"{model}.json"
    samples, new = load_cases()
    saved: dict[str, Any] = {"model": model, "read_on": "", "answers": {}}
    if path.exists():
        saved = _load(path)
    saved["read_on"] = samples[0].question.said_on.isoformat()
    for case in [*samples, *new]:
        question = case.question
        name = saved_key(question.invoice_no, question.text)
        if name in saved["answers"]:
            continue
        saved["answers"][name] = _ask_until_good(reader, question)
        path.parent.mkdir(exist_ok=True)
        path.write_text(json.dumps(saved, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        print(f"{case.name}: {'answered' if saved['answers'][name]['answer'] else 'refused'}")


def _ask_until_good(reader: GeminiReader, question: Question) -> dict[str, Any]:
    """Tries as often as the agent would. Waits while Gemini is busy, but not for ever."""
    problem, busy, tries = "", 0, 0
    while tries < BAD_ANSWERS_ALLOWED:
        time.sleep(SECONDS_BETWEEN_CALLS)
        try:
            answer = reader.read(question)
            decide(answer, question)
            return {"tries": tries + 1, "answer": json.loads(answer.text)}
        except BadAnswer as error:
            tries += 1
            problem = str(error)
            print(f"  refused: {problem}")
        except ReaderUnavailable as error:
            busy += 1
            print(f"  waiting: {error}")
            if busy > 6:
                sys.exit(f"Stopped, because Gemini is not available ({error}). Run it again later.")
            time.sleep(10)
    return {"tries": tries, "answer": None, "problem": problem}


def _load(path: Path) -> dict[str, Any]:
    data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return data


def main() -> None:
    match sys.argv[1:]:
        case ["ask", model] if re.fullmatch(r"gemini-[\w.-]+", model):
            try:
                ask(model)
            except (ConfigError, ReaderBroken) as error:
                sys.exit(str(error))
        case ["report"]:
            text = report()
            (EVALS / "report.md").write_text(text, encoding="utf-8")
            print(text)
        case _:
            sys.exit(__doc__)


if __name__ == "__main__":
    main()
