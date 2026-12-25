"""Each case is written the way a real mail program lays out a reply."""

import re

import pytest

from app.config import ROOT
from app.quotes import new_text

ORIGINAL = """Dear Rakesh Sharma,

This is a friendly reminder that invoice INV-101 for Rs 75,090 is still outstanding."""
QUOTED = "\n".join(f"> {line}".rstrip() for line in ORIGINAL.split("\n"))
OUTLOOK_HEADERS = """From: Accounts <agent@gmail.com>
Sent: Thursday, December 24, 2026 6:35 PM
To: Rakesh <rakesh@example.com>
Subject: Payment reminder: INV-101
"""


@pytest.mark.parametrize(
    "after_the_answer",
    [
        pytest.param("", id="nothing quoted"),
        pytest.param(
            f"On Thu, 24 Dec 2026 at 18:35, Agent <agent@gmail.com> wrote:\n\n{QUOTED}", id="Gmail"
        ),
        pytest.param(
            f"On Thu, 24 Dec 2026 at 18:35, A long company name here\n<agent@gmail.com> wrote:\n\n"
            f"{QUOTED}",
            id="Gmail, wrapped",
        ),
        pytest.param(
            f"Sent from my iPhone\n\n> On 24 Dec 2026, at 6:35\u202fPM, agent@gmail.com wrote:\n>\n"
            f"{QUOTED}",
            id="iPhone",
        ),
        pytest.param(
            f"गुरु, 24 दिस॰ 2026 को 6:35 pm बजे को Agent <agent@gmail.com> ने लिखा:\n\n{QUOTED}",
            id="Gmail in Hindi",
        ),
        pytest.param(
            f"________________________________\n{OUTLOOK_HEADERS}\n{ORIGINAL}", id="Outlook"
        ),
        pytest.param(
            f"-----Original Message-----\n{OUTLOOK_HEADERS}\n{ORIGINAL}", id="older Outlook"
        ),
        pytest.param(
            f"On Thursday, 24 December, 2026 at 06:35:11 pm IST, Agent <agent@gmail.com> wrote:\n"
            f"\n\n{ORIGINAL}",
            id="Yahoo",
        ),
        pytest.param(f"--\nRakesh Sharma\nSharma Traders | INV-999\n\n{QUOTED}", id="signature"),
    ],
)
def test_only_the_new_words_remain(after_the_answer: str) -> None:
    answer = "Payment kal tak ho jayega.\nSorry for the delay."

    assert new_text(f"{answer}\n\n{after_the_answer}") == answer


def test_an_answer_below_the_quoted_email_is_found() -> None:
    text = f"On Thu, 24 Dec 2026 at 18:35, A <agent@gmail.com> wrote:\n{QUOTED}\n\nPaid yesterday."

    assert new_text(text) == "Paid yesterday."


def test_answers_between_quoted_lines_are_kept() -> None:
    text = "> Could you share the payment date?\n5th January\n\n> Any issue?\nNo issue."

    assert new_text(text) == "5th January\n\nNo issue."


@pytest.mark.parametrize(
    "text",
    [
        "On Monday I wrote:\nplease send the invoice copy",
        "On 5 December our manager wrote:\nthe rate is wrong",
        "From: our side everything is approved",
        "Paid -- please check",
        "Two options:\n- pay now\n- pay later",
        "---------- Forwarded message ---------\nFrom: Bank <bank@example.com>\n"
        "Date: Tue, 22 Dec 2026\nSubject: Transfer\nTo: Rakesh\n\nRs 75,090 sent",
    ],
)
def test_ordinary_sentences_are_not_cut(text: str) -> None:
    assert new_text(text) == text


def test_nothing_new_gives_nothing() -> None:
    assert new_text(QUOTED) == ""
    assert new_text("") == ""


def test_the_sample_replies_are_left_whole() -> None:
    samples = re.findall(r"^\s*> (.+)$", (ROOT / "sample_replies.md").read_text(), re.MULTILINE)

    assert len(samples) == 41
    assert [new_text(sample) for sample in samples] == samples
