from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from zoneinfo import ZoneInfo

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy.exc import SQLAlchemyError
from starlette.exceptions import HTTPException
from starlette.responses import Response
from starlette.types import Scope

from job_seeker.agent import Agent, AgentError, AgentNotConfigured
from job_seeker.agent.openrouter_agent import create_agent
from job_seeker.api import (
    app_settings,
    assessments,
    chat,
    collection_runs,
    jobs,
    profile,
    sources,
    spending,
)
from job_seeker.api.chat import SharedChat
from job_seeker.api.security import BrowserProtection
from job_seeker.config import Settings
from job_seeker.conversations import Channel, Conversations
from job_seeker.db import create_database, read_versions
from job_seeker.events import OutboxPublisher
from job_seeker.manual_jobs import PageReader, UnreadableJob
from job_seeker.spending import SpendCapReached, SpendLedger


class FrontendFiles(StaticFiles):
    """The built React app. Its client-side routes (e.g. /jobs/12) all load index.html."""

    async def get_response(self, path: str, scope: Scope) -> Response:
        try:
            return await super().get_response(path, scope)
        except HTTPException as exc:
            is_page = not path.startswith("api/") and "." not in path.rsplit("/", 1)[-1]
            if exc.status_code != 404 or not is_page:
                raise
            return await super().get_response("index.html", scope)


def create_app(
    settings: Settings | None = None,
    agent: Agent | None = None,
    pages: PageReader | None = None,
) -> FastAPI:
    settings = settings or Settings()
    db = create_database(settings.database_url)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        yield
        for shared in chats.values():
            await shared.close()
        await db.dispose()

    app = FastAPI(title="Job Seeker", lifespan=lifespan)
    app.add_middleware(
        BrowserProtection,
        allowed_hosts=[host.strip() for host in settings.allowed_hosts.split(",") if host.strip()],
    )
    app.state.settings = settings
    app.state.db = db
    timezone = ZoneInfo(settings.collection_timezone)
    ledger = SpendLedger(db, OutboxPublisher(), timezone)
    app.state.ledger = ledger
    app.state.agent = agent or create_agent(db, ledger, settings.openrouter_api_key)
    app.state.pages = pages or PageReader()
    conversations = Conversations(db, app.state.agent, app.state.pages, OutboxPublisher(), timezone)
    chats = {
        channel: SharedChat(conversations, channel)
        for channel in (Channel.DASHBOARD, Channel.PROFILE)
    }
    app.state.chats = chats

    @app.exception_handler(SpendCapReached)
    async def spend_cap_reached(_: Request, exc: SpendCapReached) -> JSONResponse:
        return JSONResponse({"detail": str(exc)}, status_code=429)

    @app.exception_handler(AgentError)
    async def agent_failed(_: Request, exc: AgentError) -> JSONResponse:
        status = 503 if isinstance(exc, AgentNotConfigured) else 502
        return JSONResponse({"detail": str(exc)}, status_code=status)

    @app.exception_handler(UnreadableJob)
    async def unreadable_job(_: Request, exc: UnreadableJob) -> JSONResponse:
        return JSONResponse({"detail": str(exc)}, status_code=422)

    @app.get("/api/health")
    async def health() -> JSONResponse:
        try:
            async with db.begin() as conn:
                versions = await read_versions(conn)
        except SQLAlchemyError:
            return JSONResponse({"status": "unavailable"}, status_code=503)
        return JSONResponse({"status": "ok", **versions})

    app.include_router(jobs.router)
    app.include_router(assessments.router)
    app.include_router(sources.router)
    app.include_router(collection_runs.router)
    app.include_router(app_settings.router)
    app.include_router(profile.router)
    app.include_router(spending.router)
    app.include_router(chat.router)

    # Mounted last so /api routes take precedence.
    if settings.frontend_dist.is_dir():
        app.mount("/", FrontendFiles(directory=settings.frontend_dist, html=True), name="frontend")

    return app
