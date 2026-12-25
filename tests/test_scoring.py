"""The accuracy we reached is kept. The answers were given by real Gemini and saved."""

import json

import pytest

from app.loop import SAVED_ANSWERS
from app.reader import saved_key
from scripts.samples import read_samples
from scripts.score_replies import EVALS, load_cases, report, score

SAVED = json.loads(SAVED_ANSWERS.read_text(encoding="utf-8"))["answers"]
SAMPLE_CASES, NEW_CASES = load_cases()


def test_every_sample_has_a_label_for_its_own_invoices() -> None:
    samples = read_samples()
    assert [case.question.text for case in SAMPLE_CASES] == [sample.text for sample in samples]
    for case, sample in zip(SAMPLE_CASES, samples, strict=True):
        assert set(case.expected) == set(sample.invoices)
    assert len(NEW_CASES) >= 15
    assert not {case.question.text for case in NEW_CASES} & {sample.text for sample in samples}


def test_the_41_samples_meet_the_target() -> None:
    result = score(SAMPLE_CASES, SAVED)
    assert result.right_kind >= 39, result.misses
    assert result.dangerous == 0, result.misses
    assert result.right_promises == result.promises == 13, result.misses


def test_the_new_replies_meet_the_target() -> None:
    result = score(NEW_CASES, SAVED)
    assert result.right_kind >= 0.9 * result.cases, result.misses
    assert result.dangerous == 0, result.misses


@pytest.mark.parametrize("wrong", ["promise", "other"])
def test_the_score_notices_wrong_answers(wrong: str) -> None:
    case = next(case for case in SAMPLE_CASES if case.name == "#4")  # "Already paid"
    key = saved_key(case.question.invoice_no, case.question.text)
    changed = json.loads(json.dumps(SAVED[key]))
    changed["answer"]["statements"][0]["kind"] = wrong
    result = score([case], {key: changed})
    assert (result.right_kind, result.dangerous, len(result.misses)) == (0, 1, 1)


def test_the_published_report_is_up_to_date() -> None:
    assert (EVALS / "report.md").read_text(encoding="utf-8") == report()
