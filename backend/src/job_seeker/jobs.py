"""Storing new Jobs, whichever way they arrive."""

from datetime import datetime

from job_seeker.db import Connection, execute, fetch_one
from job_seeker.events import EventPublisher, JobCollected
from job_seeker.identity import job_identity, normalize_company

# Advisory lock: one transaction at a time looks for known Jobs and stores new ones.
NEW_JOBS_LOCK = 4_002

# Kind of the Source that holds the Listings of Jobs the owner adds by hand. It is never
# fetched, so its Listings say nothing about whether a Job is still open.
MANUAL_SOURCE_KIND = "manual"


async def lock_new_jobs(conn: Connection) -> None:
    """Take turns with other transactions storing Jobs, until this one ends. Without it, two
    could both find a Job Identity missing and store it. Take it before any other lock."""
    await execute(conn, "SELECT pg_advisory_xact_lock(:lock)", {"lock": NEW_JOBS_LOCK})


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
    row = await fetch_one(
        conn,
        """
        INSERT INTO jobs (identity_hash, company_id, title, location, description,
                          posted_at, first_seen_at, last_seen_at, is_manual)
        VALUES (:identity, :company_id, :title, :location, :description,
                :posted_at, :now, :now, :is_manual)
        RETURNING id
        """,
        {
            "identity": job_identity(company, title, location),
            "company_id": await _company_id(conn, company),
            "title": title,
            "location": location,
            "description": description,
            "posted_at": posted_at,
            "now": now,
            "is_manual": is_manual,
        },
    )
    await publisher.publish(conn, JobCollected(row["id"]))
    return row["id"]


async def _company_id(conn: Connection, name: str) -> int:
    normalized = normalize_company(name)
    company = await fetch_one(
        conn,
        "SELECT id FROM companies WHERE normalized_name = :normalized",
        {"normalized": normalized},
    )
    if company is None:
        company = await fetch_one(
            conn,
            """
            INSERT INTO companies (name, normalized_name)
            VALUES (:name, :normalized) RETURNING id
            """,
            {"name": name.strip(), "normalized": normalized},
        )
    return company["id"]
