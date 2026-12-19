"""Queries over Collection Runs, and over what they change in Jobs and Listings."""

from datetime import datetime
from typing import Any

from psycopg.types.json import Jsonb

from job_seeker.db import Connection, execute, execute_many, fetch_all, fetch_one
from job_seeker.sources import FetchedJob
from job_seeker.sources.queries import MANUAL_SOURCE_KIND

RUN_COLUMNS = "id, trigger, status, requested_at, started_at, finished_at, stats"


async def last_runs_requested_at(conn: Connection) -> tuple[datetime | None, datetime | None]:
    """When the last run was requested, and when the last scheduled one was."""
    row = await fetch_one(
        conn,
        """
        SELECT max(requested_at) AS any_run,
               max(requested_at) FILTER (WHERE trigger = 'schedule') AS scheduled_run
        FROM collection_runs
        """,
    )
    return row["any_run"], row["scheduled_run"]


async def active_run(conn: Connection) -> dict[str, Any] | None:
    """The run already requested or running."""
    return await fetch_one(
        conn,
        f"""
        SELECT {RUN_COLUMNS} FROM collection_runs
        WHERE status IN ('requested', 'running')
        ORDER BY id LIMIT 1
        """,
    )


async def add_run(conn: Connection, trigger: str, now: datetime) -> dict[str, Any]:
    return await fetch_one(
        conn,
        f"""
        INSERT INTO collection_runs (trigger, status, requested_at)
        VALUES (:trigger, 'requested', :now)
        RETURNING {RUN_COLUMNS}
        """,
        {"trigger": trigger, "now": now},
    )


async def latest_runs(conn: Connection, limit: int) -> list[dict[str, Any]]:
    return await fetch_all(
        conn,
        f"SELECT {RUN_COLUMNS} FROM collection_runs ORDER BY id DESC LIMIT :limit",
        {"limit": limit},
    )


async def claim_next_run(conn: Connection, now: datetime) -> int | None:
    row = await fetch_one(
        conn,
        """
        UPDATE collection_runs SET status = 'running', started_at = :now
        WHERE id = (
            SELECT id FROM collection_runs WHERE status = 'requested'
            ORDER BY id LIMIT 1 FOR UPDATE SKIP LOCKED
        )
        RETURNING id
        """,
        {"now": now},
    )
    return row and row["id"]


async def fail_interrupted_runs(conn: Connection, now: datetime) -> list[int]:
    """Runs left `running` by a worker that died or failed will never finish. Returns their
    ids."""
    failed = await fetch_all(
        conn,
        """
        UPDATE collection_runs
        SET status = 'failed', finished_at = :now, stats = '{"error": "worker interrupted"}'
        WHERE status = 'running'
        RETURNING id
        """,
        {"now": now},
    )
    return [run["id"] for run in failed]


async def finish_run(
    conn: Connection, run_id: int, status: str, stats: dict[str, Any], now: datetime
) -> None:
    await execute(
        conn,
        """
        UPDATE collection_runs
        SET status = :status, finished_at = :finished_at, stats = :stats
        WHERE id = :run_id
        """,
        {"status": status, "finished_at": now, "stats": Jsonb(stats), "run_id": run_id},
    )


async def jobs_by_listing(
    conn: Connection, source_id: int, external_ids: list[str]
) -> dict[str, int]:
    """The ids of the Jobs whose Listings in this Source are already known, by external id."""
    rows = await fetch_all(
        conn,
        """
        SELECT external_id, job_id FROM listings
        WHERE source_id = :source_id AND external_id = ANY(:external_ids)
        """,
        {"source_id": source_id, "external_ids": external_ids},
    )
    return {row["external_id"]: row["job_id"] for row in rows}


async def add_listings(
    conn: Connection, source_id: int, listings: list[tuple[int, FetchedJob]], now: datetime
) -> None:
    """Each Listing comes with the id of its Job."""
    await execute_many(
        conn,
        """
        INSERT INTO listings
            (job_id, source_id, external_id, url, raw, seniority, first_seen_at, last_seen_at)
        VALUES (:job_id, :source_id, :external_id, :url, :raw,
                CAST(:seniority AS seniority), :now, :now)
        """,
        [{"job_id": job_id, **_listing_params(source_id, item, now)} for job_id, item in listings],
    )


async def update_seen_listings(
    conn: Connection, source_id: int, listings: list[FetchedJob], now: datetime
) -> None:
    await execute_many(
        conn,
        """
        UPDATE listings SET last_seen_at = :now, gone_at = NULL, url = :url, raw = :raw,
            seniority = CAST(:seniority AS seniority)
        WHERE source_id = :source_id AND external_id = :external_id
        """,
        [_listing_params(source_id, item, now) for item in listings],
    )


async def update_seen_jobs(conn: Connection, job_ids: list[int], now: datetime) -> None:
    """A Closed Job that is seen again reopens."""
    await execute(
        conn,
        "UPDATE jobs SET last_seen_at = :now, closed_at = NULL WHERE id = ANY(:job_ids)",
        {"now": now, "job_ids": job_ids},
    )


async def mark_unseen_listings_gone(conn: Connection, source_id: int, started: datetime) -> int:
    """Those not seen since the run started. Returns how many."""
    result = await execute(
        conn,
        """
        UPDATE listings SET gone_at = :started
        WHERE source_id = :source_id AND gone_at IS NULL AND last_seen_at < :started
        """,
        {"started": started, "source_id": source_id},
    )
    return result.rowcount


async def close_vanished_jobs(conn: Connection, now: datetime) -> list[int]:
    """Close the Jobs that are gone from all their Sources. Returns their ids."""
    vanished = await fetch_all(
        conn,
        """
        UPDATE jobs SET closed_at = :now
        WHERE closed_at IS NULL AND NOT is_manual AND NOT EXISTS (
            SELECT FROM listings l JOIN sources s ON s.id = l.source_id
            WHERE l.job_id = jobs.id AND l.gone_at IS NULL AND s.kind <> :manual
        )
        RETURNING id
        """,
        {"now": now, "manual": MANUAL_SOURCE_KIND},
    )
    return [job["id"] for job in vanished]


def _listing_params(source_id: int, item: FetchedJob, now: datetime) -> dict[str, Any]:
    return {
        "source_id": source_id,
        "external_id": item.external_id,
        "url": item.url,
        "raw": Jsonb(item.raw),
        "seniority": item.seniority,
        "now": now,
    }
