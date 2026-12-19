"""Storing new Jobs, whichever way they arrive."""

from datetime import datetime

from job_seeker.db import Connection
from job_seeker.events import EventPublisher, JobCollected
from job_seeker.identity import job_identity, normalize_company
from job_seeker.jobs import queries


async def insert_job(
    conn: Connection,
    publisher: EventPublisher,
    *,
    title: str,
    company: str,
    location: str,
    description: str,
    posted_at: datetime | None,
    now: datetime,
    is_manual: bool = False,
) -> int:
    """Store a Job whose Job Identity is not known yet, and publish JobCollected."""
    job_id = await queries.add_job(
        conn,
        identity=job_identity(company, title, location),
        company_id=await _company_id(conn, company),
        title=title,
        location=location,
        description=description,
        posted_at=posted_at,
        now=now,
        is_manual=is_manual,
    )
    await publisher.publish(conn, JobCollected(job_id))
    return job_id


async def _company_id(conn: Connection, name: str) -> int:
    normalized = normalize_company(name)
    company_id = await queries.find_company(conn, normalized)
    if company_id is None:
        company_id = await queries.add_company(conn, name.strip(), normalized)
    return company_id
