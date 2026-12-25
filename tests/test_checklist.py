"""Keeps checklist.md honest: every test it names must exist."""

import re

from app.config import ROOT


def test_every_test_in_the_checklist_exists() -> None:
    named = set(re.findall(r"`([^`]+)`", (ROOT / "checklist.md").read_text()))
    python = "".join(path.read_text() for path in (ROOT / "tests").glob("test_*.py"))
    page = "".join(path.read_text() for path in (ROOT / "web" / "src").glob("*.test.tsx"))
    missing = [
        name
        for name in named
        if f"def {name}(" not in python and not re.search(rf"test\('{re.escape(name)}'", page)
    ]
    assert len(named) > 30
    assert missing == []
