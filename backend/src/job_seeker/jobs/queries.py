"""Queries over Jobs, Companies and the Listings of Jobs added by hand."""

import re
from datetime import datetime, timedelta
from typing import Any

from job_seeker.application_status import ApplicationStatus
from job_seeker.assessment.queries import SENIORITY, SKIP_REASON, TRACKED, posted_since
from job_seeker.db import Connection, execute, fetch_all, fetch_one
from job_seeker.jobs.filters import JobFilters

# Advisory lock: one transaction at a time looks for known Jobs and stores new ones.
NEW_JOBS_LOCK = 4_002

SORTS = {
    "found": "j.first_seen_at DESC",
    "match": "e.match_score DESC NULLS LAST",
    "posted": "j.posted_at DESC NULLS LAST",
    "company": "lower(c.name)",
    "title": "lower(j.title)",
}

# What every query over Jobs reads from. They all take the parameter `posted_since`.
JOB_TABLES = """
    jobs j
    JOIN companies c ON c.id = j.company_id
    LEFT JOIN evaluations e ON e.job_id = j.id
    LEFT JOIN triage_outcomes t ON t.job_id = j.id
    LEFT JOIN pending_assessments p ON p.job_id = j.id
"""
ELIGIBILITY = f"""
    CASE WHEN e.eligible THEN 'eligible'
         WHEN NOT e.eligible THEN 'ineligible'
         WHEN t.outcome = 'rejected' AND p.scope IS DISTINCT FROM 'requested'
             THEN 'triage_rejected'
         WHEN {SKIP_REASON} IS NOT NULL THEN 'skipped'
         ELSE 'pending' END
"""
RELEVANT = f"""
    ({TRACKED} OR (
        j.closed_at IS NULL AND j.application_status IS DISTINCT FROM 'dismissed'
        AND (j.is_manual OR {ELIGIBILITY} IN ('eligible', 'pending'))
    ))
"""
EVALUATION_OUTDATED = "e.profile_version_id < (SELECT max(id) FROM profile_versions)"

JOB_COLUMNS = f"""
    j.id, j.title, j.location, j.posted_at, j.first_seen_at, j.closed_at, j.is_manual,
    j.application_status,
    jsonb_build_object('id', c.id, 'name', c.name) AS company,
    {ELIGIBILITY} AS eligibility,
    {SKIP_REASON} AS skip_reason,
    {SENIORITY} AS seniority,
    CASE WHEN e.job_id IS NOT NULL THEN jsonb_build_object(
        'match_score', e.match_score,
        'origin_unknown', e.origin_unknown,
        'outdated', {EVALUATION_OUTDATED},
        'rationale', e.rationale,
        'facts', e.facts,
        'model', e.model,
        'created_at', e.created_at
    ) END AS evaluation,
    (SELECT coalesce(jsonb_agg(jsonb_build_object(
                'id', l.id,
                'source', jsonb_build_object('id', s.id, 'name', s.name),
                'url', l.url,
                'first_seen_at', l.first_seen_at,
                'last_seen_at', l.last_seen_at,
                'gone_at', l.gone_at
            ) ORDER BY l.id), '[]')
     FROM listings l JOIN sources s ON s.id = l.source_id
     WHERE l.job_id = j.id
    ) AS listings
"""


def _escape_like(text: str) -> str:
    return re.sub(r"([\\%_])", r"\\\1", text)


# Only one Job's page shows these.
JOB_DETAIL_COLUMNS = """
    j.description,
    CASE WHEN t.job_id IS NOT NULL THEN jsonb_build_object(
        'outcome', t.outcome,
        'profession', t.profession,
        'eligibility', t.eligibility,
        'company_origin', t.company_origin,
        'match', t.match,
        'model', t.model,
        'created_at', t.created_at
    ) END AS triage,
    p.error AS assessment_error
"""


def _where(filters: JobFilters, now: datetime) -> tuple[str, dict[str, Any]]:
    """A WHERE condition over JOB_TABLES, and its parameters. Values only
    ever travel as parameters; the SQL text is made of the constants below."""
    conditions = ["true"]
    params: dict[str, Any] = {"posted_since": posted_since(now)}
    if filters.view == "relevant":
        conditions.append(RELEVANT)
    # Every word must appear somewhere, so "acme backend" finds Acme's backend Jobs.
    for n, word in enumerate(filters.q.split()):
        name = f"word_{n}"
        params[name] = f"%{_escape_like(word)}%"
        conditions.append(
            f"(j.title ILIKE :{name} OR c.name ILIKE :{name}"
            f" OR j.location ILIKE :{name} OR j.description ILIKE :{name})"
        )
    if filters.source_id:
        params["source_ids"] = filters.source_id
        conditions.append(
            "EXISTS (SELECT FROM listings l"
            " WHERE l.job_id = j.id AND l.source_id = ANY(:source_ids))"
        )
    if filters.application_status:
        params["statuses"] = [str(status) for status in filters.application_status]
        conditions.append("coalesce(j.application_status, 'none') = ANY(:statuses)")
    if filters.eligibility:
        params["eligibility"] = filters.eligibility
        conditions.append(f"{ELIGIBILITY} = ANY(:eligibility)")
    if filters.min_match_score is not None:
        params["min_match_score"] = filters.min_match_score
        conditions.append("e.match_score >= :min_match_score")
    if filters.outdated:
        conditions.append(EVALUATION_OUTDATED)
    if filters.closed != "all":
        conditions.append(
            "j.closed_at IS NULL" if filters.closed == "open" else "j.closed_at IS NOT NULL"
        )
    if filters.posted_within_days:
        params["posted_after"] = now - timedelta(days=filters.posted_within_days)
        conditions.append("j.posted_at >= :posted_after")
    if filters.found_within_days:
        params["found_since"] = now - timedelta(days=filters.found_within_days)
        conditions.append("j.first_seen_at >= :found_since")
    return " AND ".join(conditions), params


async def list_jobs(
    conn: Connection, filters: JobFilters, now: datetime
) -> tuple[int, list[dict[str, Any]]]:
    """How many Jobs match the filters, and the page of them that was asked for."""
    where, params = _where(filters, now)
    count = await fetch_one(
        conn,
        f"""
        SELECT count(*) AS total FROM {JOB_TABLES}
        WHERE {where}
        """,
        params,
    )
    # The page is picked first, so Listings are only gathered for the Jobs on it.
    jobs = await fetch_all(
        conn,
        f"""
        WITH page AS (
            SELECT j.id, row_number() OVER (
                ORDER BY {SORTS[filters.sort]}, j.id DESC
            ) AS position
            FROM {JOB_TABLES}
            WHERE {where}
            ORDER BY position LIMIT :limit OFFSET :offset
        )
        SELECT {JOB_COLUMNS}
        FROM {JOB_TABLES} JOIN page ON page.id = j.id
        ORDER BY page.position
        """,
        {**params, "limit": filters.limit, "offset": filters.offset},
    )
    return count["total"], jobs


async def read_job(conn: Connection, job_id: int, now: datetime) -> dict[str, Any] | None:
    return await fetch_one(
        conn,
        f"""
        SELECT {JOB_COLUMNS}, {JOB_DETAIL_COLUMNS}
        FROM {JOB_TABLES}
        WHERE j.id = :job_id
        """,
        {"job_id": job_id, "posted_since": posted_since(now)},
    )


async def set_application_status(
    conn: Connection, job_ids: list[int], status: ApplicationStatus | None
) -> int:
    """Set it and record when it changed. Returns how many of these Jobs exist."""
    jobs = await fetch_one(
        conn,
        """
        WITH before AS (
            SELECT id, application_status FROM jobs WHERE id = ANY(:job_ids) FOR UPDATE
        ), updated AS (
            UPDATE jobs j SET application_status = :status FROM before b WHERE j.id = b.id
        ), recorded AS (
            INSERT INTO application_status_changes (job_id, status)
            SELECT id, :status FROM before
            WHERE application_status IS DISTINCT FROM CAST(:status AS varchar)
        )
        SELECT count(*) AS found FROM before
        """,
        {"status": status, "job_ids": job_ids},
    )
    return jobs["found"]


async def lock_new_jobs(conn: Connection) -> None:
    """Take turns with other transactions storing Jobs, until this one ends. Without it, two
    could both find a Job Identity missing and store it. Take it before any other lock."""
    await execute(conn, "SELECT pg_advisory_xact_lock(:lock)", {"lock": NEW_JOBS_LOCK})


async def jobs_by_identity(conn: Connection, identities: list[str]) -> dict[str, int]:
    """The ids of the Jobs already known, by Job Identity."""
    rows = await fetch_all(
        conn,
        "SELECT id, identity_hash FROM jobs WHERE identity_hash = ANY(:identities)",
        {"identities": identities},
    )
    return {row["identity_hash"]: row["id"] for row in rows}


async def add_job(
    conn: Connection,
    *,
    identity: str,
    company_id: int,
    title: str,
    location: str,
    description: str,
    posted_at: datetime | None,
    now: datetime,
    is_manual: bool,
) -> int:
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
            "identity": identity,
            "company_id": company_id,
            "title": title,
            "location": location,
            "description": description,
            "posted_at": posted_at,
            "now": now,
            "is_manual": is_manual,
        },
    )
    return row["id"]


async def find_company(conn: Connection, normalized_name: str) -> int | None:
    company = await fetch_one(
        conn,
        "SELECT id FROM companies WHERE normalized_name = :normalized",
        {"normalized": normalized_name},
    )
    return company and company["id"]


async def add_company(conn: Connection, name: str, normalized_name: str) -> int:
    company = await fetch_one(
        conn,
        """
        INSERT INTO companies (name, normalized_name)
        VALUES (:name, :normalized) RETURNING id
        """,
        {"name": name, "normalized": normalized_name},
    )
    return company["id"]


async def find_job_by_url(conn: Connection, url: str) -> int | None:
    known = await fetch_one(
        conn, "SELECT job_id FROM listings WHERE url = :url LIMIT 1", {"url": url}
    )
    return known and known["job_id"]


async def reopen_as_manual(conn: Connection, job_id: int) -> None:
    """Does nothing to a Job that is open."""
    await execute(
        conn,
        """
        UPDATE jobs SET closed_at = NULL, is_manual = true
        WHERE id = :job_id AND closed_at IS NOT NULL
        """,
        {"job_id": job_id},
    )


async def add_manual_listing(
    conn: Connection, *, job_id: int, source_id: int, external_id: str, url: str, now: datetime
) -> None:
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
            "source_id": source_id,
            "external_id": external_id,
            "url": url,
            "now": now,
        },
    )
