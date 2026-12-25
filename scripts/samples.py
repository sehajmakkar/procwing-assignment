"""Reads the 41 customer replies in sample_replies.md."""

import re
from dataclasses import dataclass
from pathlib import Path

from app.config import ROOT

ENTRY = re.compile(r"^(\d+)\. \*\*(.+?)\*\*\s*\n((?:\s*> .*\n?)+)", re.MULTILINE)


@dataclass(frozen=True)
class Sample:
    number: int
    customer: str
    invoices: tuple[str, ...]
    text: str


def read_samples(path: Path = ROOT / "sample_replies.md") -> list[Sample]:
    samples = []
    for number, heading, quote in ENTRY.findall(path.read_text(encoding="utf-8")):
        customer, *invoices = heading.split(", ")
        text = "\n".join(line.strip().removeprefix("> ") for line in quote.strip().split("\n"))
        samples.append(Sample(int(number), customer, tuple(invoices), text))
    return samples
