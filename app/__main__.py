"""Starts the program: uv run python -m app"""

import logging
import sys

import uvicorn

from app.config import ConfigError, Settings, load_settings
from app.invoices_file import InvoiceFileError
from app.main import create_app
from app.playbook import PlaybookError


def main(settings: Settings | None = None) -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s:     %(message)s")
    for noisy in ("googleapiclient", "google_genai", "httpx", "httpx2"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    try:
        settings = settings or load_settings()
        app = create_app(settings)
    except (ConfigError, InvoiceFileError, PlaybookError) as error:
        sys.exit(str(error))

    # The workspace has no login, so by default it is reachable only from this computer.
    # Addresses are not logged, because Google's answer carries a sign-in code in its address.
    uvicorn.run(app, host=settings.host, port=settings.port, access_log=False)


if __name__ == "__main__":
    main()
