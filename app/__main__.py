"""Starts the program: uv run python -m app"""

import sys

import uvicorn

from app.config import ConfigError, load_settings
from app.main import create_app


def main() -> None:
    try:
        settings = load_settings()
    except ConfigError as error:
        sys.exit(str(error))

    # The workspace has no login, so it is reachable only from this computer.
    # Addresses are not logged, because Google's answer carries a sign-in code in its address.
    uvicorn.run(create_app(settings), host="127.0.0.1", port=settings.port, access_log=False)


if __name__ == "__main__":
    main()
