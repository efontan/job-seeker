"""Manual Jobs: added by the owner from a URL or a pasted description."""

import asyncio
import hashlib
import ipaddress
import json
import re
import socket
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import datetime
from html import unescape
from typing import Any
from urllib.parse import urldefrag

import httpx

from job_seeker.agent.interface import Agent
from job_seeker.db import Connection, Database, execute, fetch_one, is_storable
from job_seeker.events import EventPublisher
from job_seeker.html_text import html_to_text, text_to_html
from job_seeker.identity import job_identity
from job_seeker.jobs import MANUAL_SOURCE_KIND, insert_job, lock_new_jobs

MAX_PAGE_BYTES = 3_000_000
MAX_TEXT_CHARS = 100_000
PAGE_TIMEOUT_SECONDS = 20
_JSON_LD = re.compile(
    r"<script[^>]*application/ld\+json[^>]*>(.*?)</script>", re.IGNORECASE | re.DOTALL
)


class UnreadableJob(Exception):
    """No Job could be made out of what the owner gave. The message says what to do."""


@dataclass(frozen=True)
class JobText:
    text: str  # everything that may say which Job it is
    description: str  # HTML


class PageReader:
    """Reads the Job on a public web page."""

    def __init__(
        self,
        client_factory: Callable[[], httpx.AsyncClient] = lambda: httpx.AsyncClient(
            timeout=PAGE_TIMEOUT_SECONDS
        ),
    ) -> None:
        self._client_factory = client_factory

    async def read(self, url: str) -> JobText:
        try:
            async with asyncio.timeout(2 * PAGE_TIMEOUT_SECONDS):
                page = await self._download(url)
        except (
            httpx.HTTPError,
            httpx.InvalidURL,
            TimeoutError,
            OSError,
            ValueError,
            LookupError,
        ) as exc:
            raise UnreadableJob(
                "This page could not be read. Paste the Job's description instead."
            ) from exc
        return _job_text(page)

    async def _download(self, url: str) -> str:
        async with self._client_factory() as client:
            client.event_hooks = {"request": [_require_public_address]}
            async with client.stream(
                "GET", url, follow_redirects=True, headers={"Accept": "text/html"}
            ) as response:
                response.raise_for_status()
                content = bytearray()
                async for chunk in response.aiter_bytes():
                    content += chunk
                    if len(content) > MAX_PAGE_BYTES:
                        raise ValueError("page too large")
                return content.decode(response.charset_encoding or "utf-8", errors="replace")


async def _require_public_address(request: httpx.Request) -> None:
    """Runs for every redirect too: a page must not lead the app to the owner's network."""
    addresses = await asyncio.get_running_loop().getaddrinfo(
        request.url.host, request.url.port or 443, type=socket.SOCK_STREAM
    )
    for *_, address in addresses:
        if not ipaddress.ip_address(address[0]).is_global:
            raise ValueError("not a public address")


def _job_text(page: str) -> JobText:
    postings = list(_job_postings(page))
    if len(postings) == 1:  # schema.org data, which most job sites publish for search engines
        posting = dict(postings[0])
        description = str(posting.pop("description", None) or "")
        if "<" not in description:
            description = unescape(description)
        if "<" not in description:
            description = text_to_html(description)
        if description:
            text = f"{json.dumps(posting, ensure_ascii=False)}\n{html_to_text(description)}"
            return JobText(text, description[:MAX_TEXT_CHARS])
    text = html_to_text(page)[:MAX_TEXT_CHARS]
    return JobText(text, text_to_html(text))


def _job_postings(page: str) -> Iterator[dict[str, Any]]:
    for script in _JSON_LD.findall(page):
        try:
            found = [json.loads(script, strict=False)]
        except ValueError, RecursionError:
            continue
        while found:
            match found.pop():
                case list() as items:
                    found.extend(items)
                case {"@type": "JobPosting" | ["JobPosting", *_]} as posting:
                    yield posting
                case {"@graph": graph}:
                    found.append(graph)


async def add_manual_job(
    db: Database,
    agent: Agent,
    pages: PageReader,
    publisher: EventPublisher,
    *,
    url: str | None,
    text: str | None,
    now: datetime,
) -> tuple[int, bool]:
    """The id of the Job, and whether it is new. A Job Identity already known gains a Listing
    instead. Pasted text wins over the page: the owner pastes it when the page is no good."""
    if url is not None:
        page, fragment = urldefrag(url)
        if "/" not in fragment:  # a place in the page, not a page of its own
            url = page
    if url is not None and not text:
        async with db.begin() as conn:
            known = await fetch_one(
                conn, "SELECT job_id FROM listings WHERE url = :url LIMIT 1", {"url": url}
            )
            if known is not None:
                await _reopen(conn, known["job_id"])
                return known["job_id"], False

    if text:
        job = JobText(text, text_to_html(text))
    elif url:
        job = await pages.read(url)
    else:
        raise UnreadableJob("Give the Job's URL or paste its description.")
    if not (job.text.strip() and is_storable(job.description)):
        raise UnreadableJob("This page has no readable text. Paste the Job's description instead.")

    heading = await agent.read_job_heading(job.text)
    if heading.title is None or heading.company is None:
        raise UnreadableJob(
            "The Job's title and Company could not be found. Paste its description, with both "
            "at the top."
        )
    location = heading.location or "Not stated"

    async with db.begin() as conn:
        await lock_new_jobs(conn)
        identity = job_identity(heading.company, heading.title, location)
        known = await fetch_one(
            conn, "SELECT id FROM jobs WHERE identity_hash = :identity", {"identity": identity}
        )
        if known is not None:
            job_id = known["id"]
            await _reopen(conn, job_id)
        else:
            job_id = await insert_job(
                conn,
                publisher,
                title=heading.title,
                company=heading.company,
                location=location,
                description=job.description,
                posted_at=None,
                now=now,
                is_manual=True,
            )
        if url is not None:
            await _add_listing(conn, job_id, url, now)
    return job_id, known is None


async def _reopen(conn: Connection, job_id: int) -> None:
    """The owner adding a Closed Job says it is open. It becomes a Manual Job, or the next
    Collection Run would close it again."""
    await execute(
        conn,
        """
        UPDATE jobs SET closed_at = NULL, is_manual = true
        WHERE id = :job_id AND closed_at IS NOT NULL
        """,
        {"job_id": job_id},
    )


async def _add_listing(conn: Connection, job_id: int, url: str, now: datetime) -> None:
    source = await fetch_one(
        conn,
        """
        INSERT INTO sources (kind, name, enabled) VALUES (:kind, 'Added by hand', false)
        ON CONFLICT (name) DO UPDATE SET kind = excluded.kind
        RETURNING id
        """,
        {"kind": MANUAL_SOURCE_KIND},
    )
    await execute(
        conn,
        """
        INSERT INTO listings
            (job_id, source_id, external_id, url, raw, first_seen_at, last_seen_at)
        VALUES (:job_id, :source_id, :external_id, :url, '{}', :now, :now)
        ON CONFLICT (source_id, external_id) DO NOTHING
        """,
        {
            "job_id": job_id,
            "source_id": source["id"],
            # With the Job, since a careers page can list several under one URL.
            "external_id": hashlib.sha256(f"{job_id} {url}".encode()).hexdigest(),
            "url": url,
            "now": now,
        },
    )
