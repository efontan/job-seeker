from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy.exc import SQLAlchemyError
from starlette.exceptions import HTTPException
from starlette.responses import Response
from starlette.types import Scope

from job_seeker.api import app_settings, collection_runs, jobs, sources
from job_seeker.api.security import BrowserProtection
from job_seeker.config import Settings
from job_seeker.db import create_database, fetch_one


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


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()
    db = create_database(settings.database_url)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        yield
        await db.dispose()

    app = FastAPI(title="Job Seeker", lifespan=lifespan)
    app.add_middleware(
        BrowserProtection,
        allowed_hosts=[host.strip() for host in settings.allowed_hosts.split(",") if host.strip()],
    )
    app.state.settings = settings
    app.state.db = db

    @app.get("/api/health")
    async def health() -> JSONResponse:
        try:
            async with db.begin() as conn:
                versions = await fetch_one(
                    conn,
                    """
                    SELECT (SELECT version_num FROM alembic_version) AS schema_version,
                           (SELECT extversion FROM pg_extension WHERE extname = 'vector')
                               AS pgvector
                    """,
                )
        except SQLAlchemyError:
            return JSONResponse({"status": "unavailable"}, status_code=503)
        return JSONResponse({"status": "ok", **versions})

    app.include_router(jobs.router)
    app.include_router(sources.router)
    app.include_router(collection_runs.router)
    app.include_router(app_settings.router)

    # Mounted last so /api routes take precedence.
    if settings.frontend_dist.is_dir():
        app.mount("/", FrontendFiles(directory=settings.frontend_dist, html=True), name="frontend")

    return app
