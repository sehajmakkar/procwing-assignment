"""Builds the web app: the JSON API, and the built workspace page when there is one."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app.clock import FASTEST
from app.config import ROOT, MailboxKind, ReaderKind, Settings
from app.db import Database
from app.google_auth import GoogleLogin, LoginFailed
from app.loop import Agent, Worker
from app.workspace import Workspace, add_workspace_routes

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


class AgentStatus(BaseModel):
    time: datetime
    """The agent's own time, which can run faster than real time."""
    speed: float
    paused: bool
    sending: bool
    sent_today: int
    daily_limit: int
    problem: str | None
    reading_problem: str | None
    """Why replies cannot be understood, for example because the Gemini key is wrong."""


class AgentChange(BaseModel):
    """Anything left out stays as it is."""

    paused: bool | None = None
    speed: float | None = Field(default=None, gt=0, le=FASTEST)


def create_app(settings: Settings, web_build: Path = WEB_BUILD) -> FastAPI:
    database = Database(settings.database_path)
    login = GoogleLogin(settings, database) if settings.mailbox is MailboxKind.GMAIL else None
    agent = Agent(settings, database, login)
    worker = Worker(agent, settings.seconds_between_turns)

    @asynccontextmanager
    async def run_agent(_: FastAPI) -> AsyncIterator[None]:
        worker.start()
        yield
        await run_in_threadpool(worker.stop)

    app = FastAPI(title="Follow-up agent", lifespan=run_agent)
    # The workspace has no login. This stops other websites from reaching it through a browser.
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])

    @app.get("/api/health")
    def health() -> Health:
        return Health(status="ok", mailbox=settings.mailbox, reader=settings.reader)

    @app.get("/api/agent")
    def agent_status() -> AgentStatus:
        return AgentStatus(
            time=agent.clock.now(),
            speed=agent.clock.speed,
            paused=agent.clock.paused,
            sending=agent.sending,
            sent_today=agent.outbox.sent_today(),
            daily_limit=agent.daily_limit,
            problem=worker.problem,
            reading_problem=agent.understanding.problem,
        )

    @app.post("/api/agent")
    def change_agent(change: AgentChange) -> AgentStatus:
        if change.speed is not None:
            agent.clock.set_speed(change.speed)
        if change.paused is not None:
            agent.clock.pause() if change.paused else agent.clock.resume()
        return agent_status()

    workspace = Workspace(database, agent.invoices, agent.replies, agent.playbook)
    add_workspace_routes(app, workspace, agent.replies)

    if login is not None:
        _add_gmail_routes(app, login, settings.port)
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
