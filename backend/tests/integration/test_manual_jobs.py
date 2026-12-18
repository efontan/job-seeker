import json
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest

from job_seeker.agent.interface import JobHeading
from job_seeker.api.app import create_app
from job_seeker.config import Settings
from job_seeker.db import execute, fetch_all
from job_seeker.manual_jobs import PageReader
from tests.conftest import serve
from tests.integration.test_assessment import StubAgent
from tests.integration.test_collection_run import Harness, item

pytestmark = pytest.mark.integration

URL = "https://93.184.215.14/jobs/1"  # a public address, so nothing is looked up
TEXT = "Senior Backend Engineer at Acme\n\nRemote, LATAM. Python <3"
HEADING = JobHeading(title="Senior Backend Engineer", company="Acme", location="Remote (LATAM)")


class ReadingAgent(StubAgent):
    heading = HEADING

    async def read_job_heading(self, text: str) -> JobHeading:
        self.calls.append(("read", text))
        return self.heading


class Web:
    """Stands for every website: answers with `pages` by URL."""

    def __init__(self) -> None:
        self.pages: dict[str, httpx.Response] = {}

    def client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda request: self.pages.get(str(request.url), httpx.Response(404))
            )
        )


@pytest.fixture
def agent() -> ReadingAgent:
    return ReadingAgent()


@pytest.fixture
def web() -> Web:
    return Web()


@pytest.fixture
async def client(db, database_url, agent, web) -> AsyncIterator[httpx.AsyncClient]:
    settings = Settings(database_url=database_url, frontend_dist=Path("/nonexistent"))
    app = create_app(settings, agent, PageReader(web.client))
    async with serve(app) as client:
        yield client


async def add(client, **body) -> httpx.Response:
    return await client.post("/api/jobs/manual", json=body)


async def test_pasted_text_becomes_a_manual_job_in_the_pipeline(client, db) -> None:
    response = await add(client, text=TEXT)

    assert response.status_code == 200
    assert response.json()["created"] is True
    job = (await client.get(f"/api/jobs/{response.json()['id']}")).json()
    assert (job["title"], job["company"]["name"]) == ("Senior Backend Engineer", "Acme")
    assert job["is_manual"] is True and job["listings"] == []
    assert "Python &lt;3" in job["description"]
    async with db.begin() as conn:
        events = await fetch_all(conn, "SELECT type, payload FROM events")
    assert events == [{"type": "JobCollected", "payload": {"job_id": job["id"]}}]


async def test_a_url_is_read_and_kept_as_the_listing(client, web, agent) -> None:
    posting = {
        "@graph": [
            {"@type": "Organization", "name": "Acme"},
            {
                "@type": "JobPosting",
                "title": "Senior Backend Engineer",
                "hiringOrganization": {"name": "Acme"},
                "description": "&lt;p&gt;Build &lt;b&gt;APIs&lt;/b&gt;&lt;/p&gt;",
            },
        ]
    }
    html = f"""<head><script type="application/ld+json">{json.dumps(posting)}</script></head>
               <body><nav>Cookies</nav></body>"""
    web.pages[URL] = httpx.Response(200, html=html)

    response = await add(client, url=f"{URL}#apply")

    job = (await client.get(f"/api/jobs/{response.json()['id']}")).json()
    assert job["description"] == "<p>Build <b>APIs</b></p>"
    assert [listing["url"] for listing in job["listings"]] == [URL]
    assert "Build APIs" in agent.calls[0][1] and "hiringOrganization" in agent.calls[0][1]

    # The same URL again is answered without reading anything.
    again = await add(client, url=URL)
    assert again.json() == {"id": job["id"], "created": False}
    assert len(agent.calls) == 1


async def test_a_page_without_job_data_is_read_as_text(client, web) -> None:
    web.pages[URL] = httpx.Response(200, html="<body><h1>Backend</h1><p>Go &amp; SQL</p></body>")
    response = await add(client, url=URL)
    job = (await client.get(f"/api/jobs/{response.json()['id']}")).json()
    assert job["description"] == "<p>Backend<br>Go &amp; SQL</p>"


async def test_pasted_text_is_used_when_the_page_cannot_be_read(client, web) -> None:
    web.pages[URL] = httpx.Response(999)
    refused = await add(client, url=URL)
    assert refused.status_code == 422
    assert "Paste" in refused.json()["detail"]

    response = await add(client, url=URL, text=TEXT)
    job = (await client.get(f"/api/jobs/{response.json()['id']}")).json()
    assert [listing["url"] for listing in job["listings"]] == [URL]


async def test_a_page_that_is_not_a_job_is_refused(client, web, agent) -> None:
    web.pages[URL] = httpx.Response(200, html="<body>Sign in to continue</body>")
    agent.heading = JobHeading()
    assert (await add(client, url=URL)).status_code == 422
    assert (await client.get("/api/jobs")).json()["total"] == 0


@pytest.mark.parametrize(
    "target",
    ["http://127.0.0.1/", "http://192.168.1.1/", "http://[::1]/", "http://169.254.169.254/x"],
)
async def test_pages_inside_the_network_are_not_read(client, web, agent, target) -> None:
    web.pages[target] = httpx.Response(200, html="<body>Router password</body>")
    web.pages[URL] = httpx.Response(302, headers={"Location": target})
    for url in (target, URL):
        assert (await add(client, url=url)).status_code == 422
    assert agent.calls == []


@pytest.mark.parametrize(
    "body", [{}, {"text": "  "}, {"url": "ftp://x.com/a"}, {"url": "javascript:1"}, {"text": "\0"}]
)
async def test_unusable_requests_are_refused(client, body) -> None:
    assert (await add(client, **body)).status_code == 422


async def test_a_manual_job_already_collected_becomes_a_listing(client, db) -> None:
    harness = Harness(db)
    source = await harness.add_source("a")
    source.result = [item("a1", "Sr. Backend Engineer", "Acme Inc.", "LATAM - Remote")]
    await harness.run()
    [job] = await harness.jobs()

    response = await add(client, url=URL, text=TEXT)

    assert response.json() == {"id": job.id, "created": False}
    read = (await client.get(f"/api/jobs/{job.id}")).json()
    assert [listing["source"]["name"] for listing in read["listings"]] == ["a", "Added by hand"]
    assert read["is_manual"] is False
    assert (await harness.event_types()).count("JobCollected") == 1

    # It still closes when its Source drops it: the hand-added Listing says nothing about that.
    source.result = []
    await harness.run()
    [job] = await harness.jobs()
    assert job.closed_at is not None

    # Adding it once more is the owner saying it is open, which no Source can contradict.
    await add(client, text=TEXT)
    await harness.run()
    [job] = await harness.jobs()
    assert job.closed_at is None and job.is_manual


async def test_collection_runs_never_close_or_fetch_manual_jobs(client, db) -> None:
    await add(client, url=URL, text=TEXT)
    harness = Harness(db)
    harness.now = datetime.now(UTC)
    await harness.add_source("a")
    run = await harness.run()
    assert run.status == "succeeded" and list(run.stats) == ["a"]
    assert [job.closed_at for job in await harness.jobs()] == [None]
    async with db.begin() as conn:
        await execute(conn, "UPDATE sources SET enabled = true")
    assert list((await harness.run()).stats) == ["a"]


async def test_different_jobs_under_one_url_stay_apart(client, agent, web) -> None:
    first = (await add(client, url=URL, text=TEXT)).json()
    agent.heading = HEADING.model_copy(update={"title": "Data Engineer"})
    second = (await add(client, url=URL, text="Data Engineer at Acme")).json()
    assert second["created"] is True and second["id"] != first["id"]
    job = (await client.get(f"/api/jobs/{second['id']}")).json()
    assert [listing["url"] for listing in job["listings"]] == [URL]

    # Some sites keep the Job in the fragment.
    agent.heading = HEADING.model_copy(update={"title": "SRE"})
    web.pages[f"{URL}#/sre"] = web.pages[URL] = httpx.Response(200, html="<body>SRE at Acme")
    third = (await add(client, url=f"{URL}#/sre")).json()
    assert third["created"] is True


async def test_a_page_in_an_unknown_encoding_asks_for_the_text(client, web) -> None:
    headers = {"Content-Type": "text/html; charset=utf8mb4"}
    web.pages[URL] = httpx.Response(200, content=b"<body>Job", headers=headers)
    assert (await add(client, url=URL)).status_code == 422
