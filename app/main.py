"""Builds the web app: the JSON API, and the built workspace page when there is one."""

from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from app.config import ROOT, MailboxKind, ReaderKind, Settings

WEB_BUILD = ROOT / "web" / "dist"


class Health(BaseModel):
    status: str
    mailbox: MailboxKind
    reader: ReaderKind


def create_app(settings: Settings, web_build: Path = WEB_BUILD) -> FastAPI:
    app = FastAPI(title="Follow-up agent")

    @app.get("/api/health")
    def health() -> Health:
        return Health(status="ok", mailbox=settings.mailbox, reader=settings.reader)

    # Mounted last, so it never hides an API route.
    if web_build.is_dir():
        app.mount("/", StaticFiles(directory=web_build, html=True), name="workspace")

    return app
