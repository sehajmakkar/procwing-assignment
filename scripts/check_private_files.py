"""Fails if git tracks a private file, or a tracked file contains something like a secret.

Run it with: uv run python -m scripts.check_private_files
"""

import re
import subprocess
import sys
from collections.abc import Iterable
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

PRIVATE_PATHS = re.compile(
    r"^docs/|(^|/)CLAUDE\.md$|(^|/)\.env(?!\.example$)(\.|$)|\.db(-shm|-wal)?$|^var/"
)

SECRETS = {
    "Google API key": re.compile(r"AIza[0-9A-Za-z_-]{35}"),
    "Google client secret": re.compile(r"GOCSPX-[0-9A-Za-z_-]{20,}"),
    "Google login token": re.compile(r"\b(ya29\.|1//0)[0-9A-Za-z_-]{20,}"),
    "private key": re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    "filled-in secret setting": re.compile(
        r"^(GOOGLE_CLIENT_SECRET|TOKEN_ENCRYPTION_KEY|GEMINI_API_KEY)=[^\s\"'\\]+", re.MULTILINE
    ),
}


def find_problems(paths: Iterable[str], root: Path = ROOT) -> list[str]:
    """Describes each problem by file and kind. Never includes the secret itself."""
    problems = []
    for path in paths:
        if PRIVATE_PATHS.search(path):
            problems.append(f"{path}: private file is tracked by git")
            continue
        file = root / path
        if not file.is_file():
            continue
        text = file.read_text(encoding="utf-8", errors="ignore")
        problems += [
            f"{path}: looks like a {kind}" for kind, rx in SECRETS.items() if rx.search(text)
        ]
    return problems


def tracked_files() -> list[str]:
    output = subprocess.run(
        ["git", "ls-files", "-z"],  # noqa: S607
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return [path for path in output.split("\0") if path]


def main() -> int:
    paths = tracked_files()
    problems = find_problems(paths)
    for problem in problems:
        print(problem)
    if not problems:
        print(f"Checked {len(paths)} tracked files: no private files or secrets.")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
