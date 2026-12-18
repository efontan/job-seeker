from pathlib import Path

import pytest
from sqlalchemy.exc import SQLAlchemyError

from job_seeker.api.app import create_app
from job_seeker.config import Settings
from job_seeker.db import execute
from tests.conftest import serve

pytestmark = pytest.mark.integration


@pytest.fixture
async def client(db, database_url):
    settings = Settings(
        database_url=database_url,
        frontend_dist=Path("/nonexistent"),
        allowed_hosts="homeserver, Homeserver.tail1234.ts.net",
    )
    async with serve(create_app(settings)) as client:
        yield client


@pytest.mark.parametrize(
    ("host", "status"),
    [
        ("localhost:8347", 200),
        ("192.168.1.20:8347", 200),
        ("[::1]:8347", 200),
        ("homeserver:8347", 200),
        ("homeserver.tail1234.ts.net", 200),
        ("evil.example", 400),
        ("homeserver.evil.example", 400),
        ("192.168.1.20.evil.example", 400),
        ("[broken", 400),
        ("", 400),
    ],
)
async def test_only_known_host_names_are_answered(client, host, status) -> None:
    assert (await client.get("/api/settings", headers={"Host": host})).status_code == status


@pytest.mark.parametrize(
    ("origin", "status"),
    [
        (None, 202),  # not a browser
        ("http://homeserver:8347", 202),
        ("https://evil.example", 403),
        ("http://homeserver:9999", 403),  # another app on the same server
        ("null", 403),  # sandboxed frames
    ],
)
async def test_other_origins_cannot_make_changes(client, origin, status) -> None:
    headers = {"Host": "homeserver:8347"} | ({"Origin": origin} if origin else {})

    assert (await client.post("/api/collection-runs", headers=headers)).status_code == status
    runs = (await client.get("/api/collection-runs")).json()
    assert len(runs) == (1 if status == 202 else 0)


async def test_responses_cannot_be_framed_or_run_foreign_scripts(client) -> None:
    headers = (await client.get("/api/settings")).headers

    assert headers["X-Frame-Options"] == "DENY"
    assert "default-src 'self'" in headers["Content-Security-Policy"]


async def test_database_errors_do_not_reveal_the_data(db) -> None:
    with pytest.raises(SQLAlchemyError) as error:
        async with db.begin() as conn:
            await execute(
                conn, "INSERT INTO companies (name) VALUES (:name)", {"name": "private" * 100}
            )

    assert "private" not in str(error.value)


@pytest.mark.parametrize("params", [{"q": "\0"}, {"q": "x" * 201}, {"offset": 10**20}])
async def test_unusable_filters_are_rejected(client, params) -> None:
    assert (await client.get("/api/jobs", params=params)).status_code == 422
