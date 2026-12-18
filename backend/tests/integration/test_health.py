from pathlib import Path

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory
from fastapi import FastAPI

from job_seeker.api.app import create_app
from job_seeker.config import Settings
from tests.conftest import serve

BACKEND_DIR = Path(__file__).resolve().parents[2]

pytestmark = pytest.mark.integration


def _app(database_url: str) -> FastAPI:
    return create_app(Settings(database_url=database_url, frontend_dist=Path("/nonexistent")))


async def test_health_reads_migrated_database(database_url: str) -> None:
    async with serve(_app(database_url)) as client:
        response = await client.get("/api/health")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    head = ScriptDirectory.from_config(Config(str(BACKEND_DIR / "alembic.ini"))).get_current_head()
    assert body["schema_version"] == head
    assert body["pgvector"]


async def test_health_is_unavailable_when_database_is_unreachable() -> None:
    async with serve(_app("postgresql+psycopg://nobody:nothing@127.0.0.1:1/none")) as client:
        response = await client.get("/api/health")

    assert response.status_code == 503
    assert response.json() == {"status": "unavailable"}
