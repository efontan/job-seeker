from pathlib import Path

import httpx
import pytest

from job_seeker.api.app import create_app
from job_seeker.config import Settings

pytestmark = pytest.mark.integration


async def test_manual_trigger_coalesces_with_an_active_run(session_factory, database_url) -> None:
    app = create_app(Settings(database_url=database_url, frontend_dist=Path("/nonexistent")))
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        first = await client.post("/api/collection-runs")
        second = await client.post("/api/collection-runs")
        runs = (await client.get("/api/collection-runs")).json()

    assert first.status_code == 202
    assert first.json()["status"] == "requested"
    assert second.json()["id"] == first.json()["id"]
    assert len(runs) == 1
