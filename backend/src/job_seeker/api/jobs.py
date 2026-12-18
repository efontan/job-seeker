import re
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any, Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field, field_validator

from job_seeker.api.dependencies import Db
from job_seeker.application_status import ApplicationStatus
from job_seeker.db import execute, fetch_all, fetch_one, is_storable

router = APIRouter(prefix="/api/jobs")

SORTS = {
    "found": "j.first_seen_at DESC",
    "posted": "j.posted_at DESC NULLS LAST",
    "company": "lower(c.name)",
    "title": "lower(j.title)",
}

JOB_COLUMNS = """
    j.id, j.title, j.location, j.posted_at, j.first_seen_at, j.closed_at, j.is_manual,
    j.application_status,
    jsonb_build_object('id', c.id, 'name', c.name) AS company,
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


class JobFilters(BaseModel):
    q: str = Field("", max_length=200)
    source_id: list[int] = []
    # "none" selects Jobs without an Application Status.
    application_status: list[ApplicationStatus | Literal["none"]] = []
    closed: Literal["open", "closed", "all"] = "open"
    posted_within_days: int | None = Field(None, ge=1, le=3650)
    found_within_days: int | None = Field(None, ge=1, le=3650)
    sort: Literal["found", "posted", "company", "title"] = "found"
    limit: int = Field(50, ge=1, le=200)
    offset: int = Field(0, ge=0, le=1_000_000)

    @field_validator("q")
    @classmethod
    def _searchable(cls, q: str) -> str:
        if not is_storable(q):
            raise ValueError("contains characters that can't be searched")
        return q

    def where(self, now: datetime) -> tuple[str, dict[str, Any]]:
        """A WHERE condition over jobs j and companies c, and its parameters. Values only
        ever travel as parameters; the SQL text is made of the constants below."""
        conditions = ["true"]
        params: dict[str, Any] = {}
        # Every word must appear somewhere, so "acme backend" finds Acme's backend Jobs.
        for n, word in enumerate(self.q.split()):
            name = f"word_{n}"
            params[name] = f"%{_escape_like(word)}%"
            conditions.append(
                f"(j.title ILIKE :{name} OR c.name ILIKE :{name}"
                f" OR j.location ILIKE :{name} OR j.description ILIKE :{name})"
            )
        if self.source_id:
            params["source_ids"] = self.source_id
            conditions.append(
                "EXISTS (SELECT FROM listings l"
                " WHERE l.job_id = j.id AND l.source_id = ANY(:source_ids))"
            )
        if self.application_status:
            params["statuses"] = [str(status) for status in self.application_status]
            conditions.append("coalesce(j.application_status, 'none') = ANY(:statuses)")
        if self.closed != "all":
            conditions.append(
                "j.closed_at IS NULL" if self.closed == "open" else "j.closed_at IS NOT NULL"
            )
        if self.posted_within_days:
            params["posted_since"] = now - timedelta(days=self.posted_within_days)
            conditions.append("j.posted_at >= :posted_since")
        if self.found_within_days:
            params["found_since"] = now - timedelta(days=self.found_within_days)
            conditions.append("j.first_seen_at >= :found_since")
        return " AND ".join(conditions), params


class ApplicationStatusChange(BaseModel):
    job_ids: list[int] = Field(min_length=1, max_length=1000)
    application_status: ApplicationStatus | None


@router.get("")
async def list_jobs(db: Db, filters: Annotated[JobFilters, Query()]) -> dict[str, Any]:
    where, params = filters.where(datetime.now(UTC))
    async with db.begin() as conn:
        count = await fetch_one(
            conn,
            f"""
            SELECT count(*) AS total
            FROM jobs j JOIN companies c ON c.id = j.company_id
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
                FROM jobs j JOIN companies c ON c.id = j.company_id
                WHERE {where}
                ORDER BY position LIMIT :limit OFFSET :offset
            )
            SELECT {JOB_COLUMNS}
            FROM page JOIN jobs j ON j.id = page.id JOIN companies c ON c.id = j.company_id
            ORDER BY page.position
            """,
            {**params, "limit": filters.limit, "offset": filters.offset},
        )
    return {"total": count["total"], "items": jobs}


@router.get("/{job_id}")
async def read_job(job_id: int, db: Db) -> dict[str, Any]:
    async with db.begin() as conn:
        job = await fetch_one(
            conn,
            f"""
            SELECT {JOB_COLUMNS}, j.description
            FROM jobs j JOIN companies c ON c.id = j.company_id
            WHERE j.id = :job_id
            """,
            {"job_id": job_id},
        )
    if job is None:
        raise HTTPException(404, "Job not found")
    return job


@router.post("/application-status")
async def change_application_status(body: ApplicationStatusChange, db: Db) -> dict[str, int]:
    """Set (or clear, with null) the Application Status of one or many Jobs."""
    async with db.begin() as conn:
        result = await execute(
            conn,
            "UPDATE jobs SET application_status = :status WHERE id = ANY(:job_ids)",
            {"status": body.application_status, "job_ids": body.job_ids},
        )
    return {"updated": result.rowcount}
