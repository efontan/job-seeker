import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
import pytest
from alembic import command
from alembic.config import Config
from fastapi import FastAPI
from sqlalchemy import create_engine, make_url, text

from job_seeker.db import Database, create_database, execute

# Whatever the environment or a .env file hold, no test can pay for a model or use the bot.
os.environ["OPENROUTER_API_KEY"] = ""
os.environ["TELEGRAM_BOT_TOKEN"] = ""

BACKEND_DIR = Path(__file__).resolve().parent.parent
TEST_DATABASE_URL = os.environ.get(
    "TEST_DATABASE_URL",
    "postgresql+psycopg://jobseeker:jobseeker@localhost:5432/jobseeker_test",
)
TABLES = (
    "companies, sources, jobs, listings, collection_runs, events, event_consumers,"
    " profile_versions, model_calls, pending_assessments, triages, evaluations,"
    " match_notifications, conversations, conversation_turns, job_embeddings"
)


def _ensure_database_exists(url: str) -> None:
    target = make_url(url)
    engine = create_engine(target.set(database="postgres"), isolation_level="AUTOCOMMIT")
    with engine.connect() as conn:
        found = conn.scalar(
            text("SELECT 1 FROM pg_database WHERE datname = :name"), {"name": target.database}
        )
        if not found:
            conn.execute(text(f'CREATE DATABASE "{target.database}"'))
    engine.dispose()


@pytest.fixture(scope="session")
def database_url() -> str:
    """A migrated test database. Integration tests depend on this fixture."""
    _ensure_database_exists(TEST_DATABASE_URL)
    cfg = Config(str(BACKEND_DIR / "alembic.ini"), attributes={"configure_logger": False})
    cfg.set_main_option("sqlalchemy.url", TEST_DATABASE_URL)
    command.upgrade(cfg, "head")
    return TEST_DATABASE_URL


@pytest.fixture
async def db(database_url: str) -> AsyncIterator[Database]:
    """The test database, emptied (seeded Sources included)."""
    db = create_database(database_url)
    async with db.begin() as conn:
        await execute(conn, f"TRUNCATE {TABLES} RESTART IDENTITY CASCADE")
        await execute(
            conn,
            "UPDATE settings SET collection_time = '09:00', daily_spend_cap_usd = DEFAULT,"
            " agent_model = DEFAULT, triage_model = DEFAULT, triage_min_profession = DEFAULT,"
            " triage_min_eligibility = DEFAULT, triage_min_company_origin = DEFAULT,"
            " triage_min_match = DEFAULT, triage_pass = DEFAULT,"
            " daily_evaluation_limit = DEFAULT, min_seniority = DEFAULT,"
            " notification_threshold = DEFAULT, spend_cap_reached_on = DEFAULT",
        )
    yield db
    await db.dispose()


@asynccontextmanager
async def serve(app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    """A client for `app`, running its startup and shutdown."""
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://localhost"
        ) as client,
    ):
        yield client
