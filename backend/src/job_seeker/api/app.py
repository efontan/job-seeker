from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from job_seeker.collection.runs import request_run
from job_seeker.config import Settings
from job_seeker.db import create_engine, create_session_factory
from job_seeker.models import CollectionRun


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    async with request.app.state.session_factory() as session:
        yield session


Session = Annotated[AsyncSession, Depends(get_session)]


def _run_json(run: CollectionRun) -> dict[str, Any]:
    return {
        "id": run.id,
        "trigger": run.trigger,
        "status": run.status,
        "requested_at": run.requested_at,
        "started_at": run.started_at,
        "finished_at": run.finished_at,
        "stats": run.stats,
    }


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()
    engine = create_engine(settings.database_url)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        yield
        await engine.dispose()

    app = FastAPI(title="Job Seeker", lifespan=lifespan)
    app.state.session_factory = create_session_factory(engine)

    @app.get("/api/health")
    async def health() -> JSONResponse:
        try:
            async with engine.connect() as conn:
                schema_version = await conn.scalar(text("SELECT version_num FROM alembic_version"))
                pgvector = await conn.scalar(
                    text("SELECT extversion FROM pg_extension WHERE extname = 'vector'")
                )
        except SQLAlchemyError:
            return JSONResponse({"status": "unavailable"}, status_code=503)
        return JSONResponse(
            {"status": "ok", "schema_version": schema_version, "pgvector": pgvector}
        )

    @app.post("/api/collection-runs", status_code=202)
    async def trigger_collection_run(session: Session) -> dict[str, Any]:
        """Request a manual run; the worker picks it up. Coalesces with an active run."""
        async with session.begin():
            run = await request_run(session, "manual", datetime.now(UTC))
        return _run_json(run)

    @app.get("/api/collection-runs")
    async def list_collection_runs(session: Session, limit: int = 20) -> list[dict[str, Any]]:
        runs = await session.scalars(
            select(CollectionRun).order_by(CollectionRun.id.desc()).limit(min(limit, 100))
        )
        return [_run_json(run) for run in runs]

    # Mounted last so /api routes take precedence.
    if settings.frontend_dist.is_dir():
        app.mount("/", StaticFiles(directory=settings.frontend_dist, html=True), name="frontend")

    return app
