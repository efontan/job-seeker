import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
import psycopg
import pytest
from alembic import command
from alembic.config import Config
from fastapi import FastAPI
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from job_seeker.db import Database, create_database

BACKEND_DIR = Path(__file__).resolve().parent.parent
TEST_DATABASE_URL = os.environ.get(
    "TEST_DATABASE_URL",
    "postgresql://jobseeker:jobseeker@localhost:5432/jobseeker_test",
)
TABLES = (
    "companies, sources, jobs, listings, collection_runs, events, profile_versions, model_calls"
)


def _ensure_database_exists(url: str) -> None:
    name = conninfo_to_dict(url)["dbname"]
    with psycopg.connect(make_conninfo(url, dbname="postgres"), autocommit=True) as conn:
        if not conn.execute("SELECT 1 FROM pg_database WHERE datname = %s", (name,)).fetchone():
            conn.execute(f'CREATE DATABASE "{name}"')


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
    async with create_database(database_url) as db:
        async with db.connection() as conn:
            await conn.execute(f"TRUNCATE {TABLES} RESTART IDENTITY CASCADE")
            await conn.execute(
                "UPDATE settings SET collection_time = '09:00',"
                " daily_spend_cap_usd = DEFAULT, agent_model = DEFAULT"
            )
        yield db


@asynccontextmanager
async def serve(app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    """A client for `app`, running its startup and shutdown."""
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client,
    ):
        yield client
