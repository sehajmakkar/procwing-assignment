"""Creates the key that protects the saved Google login, and writes it into .env.

Run it with: uv run python -m scripts.create_key
"""

import re
import sys
from pathlib import Path

from cryptography.fernet import Fernet

ENV_FILE = Path(__file__).resolve().parent.parent / ".env"


def add_key(env_file: Path) -> bool:
    """Returns False, changing nothing, if a key is already there. Never shows the key."""
    text = env_file.read_text()
    if re.search(r"^TOKEN_ENCRYPTION_KEY=\S", text, re.MULTILINE):
        return False
    line = f"TOKEN_ENCRYPTION_KEY={Fernet.generate_key().decode()}"
    text, replaced = re.subn(r"^TOKEN_ENCRYPTION_KEY=.*$", line, text, flags=re.MULTILINE)
    if not replaced:
        text = f"{text.rstrip()}\n{line}\n"
    env_file.write_text(text)
    return True


if __name__ == "__main__":
    if not ENV_FILE.exists():
        sys.exit("There is no .env file yet. Copy .env.example to .env first.")
    if add_key(ENV_FILE):
        print("Added a new TOKEN_ENCRYPTION_KEY to .env.")
    else:
        print("TOKEN_ENCRYPTION_KEY is already set. Nothing was changed.")
