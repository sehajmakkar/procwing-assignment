"""Builds the web app: the JSON API, and the built workspace page when there is one."""

from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app.config import ROOT, MailboxKind, ReaderKind, Settings
from app.db import Database
from app.google_auth import GoogleLogin, LoginFailed

WEB_BUILD = ROOT / "web" / "dist"
STATE_COOKIE = "gmail_login_state"
CALLBACK_PATH = "/api/gmail/callback"


class Health(BaseModel):
    status: str
    mailbox: MailboxKind
    reader: ReaderKind


class GmailConnection(BaseModel):
    in_use: bool
    connected: bool = False
    email: str | None = None
    problem: str | None = None


def create_app(settings: Settings, web_build: Path = WEB_BUILD) -> FastAPI:
    app = FastAPI(title="Follow-up agent")
    # The workspace has no login. This stops other websites from reaching it through a browser.
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])
    database = Database(settings.database_path)

    @app.get("/api/health")
    def health() -> Health:
        return Health(status="ok", mailbox=settings.mailbox, reader=settings.reader)

    if settings.mailbox is MailboxKind.GMAIL:
        _add_gmail_routes(app, GoogleLogin(settings, database), settings.port)
    else:

        @app.get("/api/gmail")
        def gmail_not_in_use() -> GmailConnection:
            return GmailConnection(in_use=False)

    # Mounted last, so it never hides an API route.
    if web_build.is_dir():
        app.mount("/", StaticFiles(directory=web_build, html=True), name="workspace")

    return app


def _add_gmail_routes(app: FastAPI, login: GoogleLogin, port: int) -> None:
    last_failure: list[str] = []  # why the most recent sign-in failed, until one succeeds

    @app.get("/api/gmail")
    def connection() -> GmailConnection:
        status = login.status()
        return GmailConnection(
            in_use=True,
            connected=status.connected,
            email=status.email,
            problem=last_failure[-1] if last_failure else status.problem,
        )

    @app.get("/api/gmail/connect")
    def connect(request: Request) -> RedirectResponse:
        # Google returns to 127.0.0.1, and the cookie must be set on that same address.
        if request.url.hostname != "127.0.0.1":
            return RedirectResponse(f"http://127.0.0.1:{port}/api/gmail/connect")
        address, state = login.start()
        response = RedirectResponse(address)
        response.set_cookie(
            STATE_COOKIE, state, max_age=600, path=CALLBACK_PATH, httponly=True, samesite="lax"
        )
        return response

    @app.get(CALLBACK_PATH)
    def callback(
        request: Request, code: str | None = None, state: str | None = None
    ) -> RedirectResponse:
        last_failure.clear()
        try:
            login.finish(code, state, browser_state=request.cookies.get(STATE_COOKIE))
        except LoginFailed as error:
            last_failure.append(str(error))
        response = RedirectResponse("/")
        response.delete_cookie(STATE_COOKIE, path=CALLBACK_PATH)
        return response
