from pathlib import Path

import pytest

from scripts.check_private_files import find_problems


@pytest.mark.parametrize(
    "path",
    ["docs/plan.md", "CLAUDE.md", ".env", ".env.local", "web/.env", "agent.db", "agent.db-wal"],
)
def test_private_files_are_caught(path: str, tmp_path: Path) -> None:
    assert find_problems([path], tmp_path) == [f"{path}: private file is tracked by git"]


@pytest.mark.parametrize("path", [".env.example", "README.md", "app/db.py", "web/src/env.ts"])
def test_public_files_are_allowed(path: str, tmp_path: Path) -> None:
    assert find_problems([path], tmp_path) == []


# Built from pieces, so this file does not look like it holds secrets.
@pytest.mark.parametrize(
    "secret",
    [
        "AIza" + "x" * 35,
        "GOCSPX-" + "x" * 28,
        "ya29." + "x" * 40,
        "-----BEGIN " + "PRIVATE KEY-----",
        "GEMINI_API_KEY" + "=abc123",
    ],
)
def test_secrets_are_caught_but_not_repeated(secret: str, tmp_path: Path) -> None:
    (tmp_path / "notes.md").write_text(f"first line\n{secret}\n")

    problems = find_problems(["notes.md"], tmp_path)

    assert len(problems) == 1
    assert secret not in problems[0]


def test_empty_secret_settings_are_allowed(tmp_path: Path) -> None:
    (tmp_path / ".env.example").write_text("GEMINI_API_KEY=\nGOOGLE_CLIENT_SECRET=\n")

    assert find_problems([".env.example"], tmp_path) == []
