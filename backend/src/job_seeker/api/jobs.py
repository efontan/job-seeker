from datetime import UTC, datetime, timedelta
from typing import Annotated, Any, Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import ColumnElement, func, or_, select, update
from sqlalchemy.orm import joinedload, selectinload

from job_seeker.api.dependencies import Session
from job_seeker.models import ApplicationStatus, Company, Job, Listing

router = APIRouter(prefix="/api/jobs")

SORTS = {
    "found": Job.first_seen_at.desc(),
    "posted": Job.posted_at.desc().nulls_last(),
    "company": func.lower(Company.name),
    "title": func.lower(Job.title),
}


class JobFilters(BaseModel):
    q: str = ""
    source_id: list[int] = []
    # "none" selects Jobs without an Application Status.
    application_status: list[ApplicationStatus | Literal["none"]] = []
    closed: Literal["open", "closed", "all"] = "open"
    posted_within_days: int | None = Field(None, ge=1, le=3650)
    found_within_days: int | None = Field(None, ge=1, le=3650)
    sort: Literal["found", "posted", "company", "title"] = "found"
    limit: int = Field(50, ge=1, le=200)
    offset: int = Field(0, ge=0)

    def conditions(self, now: datetime) -> list[ColumnElement[bool]]:
        """WHERE clauses over Job joined with Company."""
        found: list[ColumnElement[bool]] = []
        # Every word must appear somewhere, so "acme backend" finds Acme's backend Jobs.
        for word in self.q.split():
            found.append(
                or_(
                    *(
                        column.icontains(word, autoescape=True)
                        for column in (Job.title, Company.name, Job.location, Job.description)
                    )
                )
            )
        if self.source_id:
            found.append(Job.listings.any(Listing.source_id.in_(self.source_id)))
        if self.application_status:
            named = [s for s in self.application_status if s != "none"]
            matches = Job.application_status.in_(named)
            if "none" in self.application_status:
                matches = or_(matches, Job.application_status.is_(None))
            found.append(matches)
        if self.closed != "all":
            is_open = Job.closed_at.is_(None)
            found.append(is_open if self.closed == "open" else ~is_open)
        if self.posted_within_days:
            found.append(Job.posted_at >= now - timedelta(days=self.posted_within_days))
        if self.found_within_days:
            found.append(Job.first_seen_at >= now - timedelta(days=self.found_within_days))
        return found


class ApplicationStatusChange(BaseModel):
    job_ids: list[int] = Field(min_length=1, max_length=1000)
    application_status: ApplicationStatus | None


def _job_json(job: Job) -> dict[str, Any]:
    return {
        "id": job.id,
        "title": job.title,
        "company": {"id": job.company.id, "name": job.company.name},
        "location": job.location,
        "posted_at": job.posted_at,
        "first_seen_at": job.first_seen_at,
        "closed_at": job.closed_at,
        "is_manual": job.is_manual,
        "application_status": job.application_status,
        "listings": [
            {
                "id": listing.id,
                "source": {"id": listing.source.id, "name": listing.source.name},
                "url": listing.url,
                "first_seen_at": listing.first_seen_at,
                "last_seen_at": listing.last_seen_at,
                "gone_at": listing.gone_at,
            }
            for listing in sorted(job.listings, key=lambda listing: listing.id)
        ],
    }


_LOAD = (joinedload(Job.company), selectinload(Job.listings).joinedload(Listing.source))


@router.get("")
async def list_jobs(session: Session, filters: Annotated[JobFilters, Query()]) -> dict[str, Any]:
    conditions = filters.conditions(datetime.now(UTC))
    total = await session.scalar(
        select(func.count()).select_from(Job).join(Job.company).where(*conditions)
    )
    jobs = await session.scalars(
        select(Job)
        .join(Job.company)
        .where(*conditions)
        .order_by(SORTS[filters.sort], Job.id.desc())
        .limit(filters.limit)
        .offset(filters.offset)
        .options(*_LOAD)
    )
    return {"total": total, "items": [_job_json(job) for job in jobs]}


@router.get("/{job_id}")
async def read_job(job_id: int, session: Session) -> dict[str, Any]:
    job = await session.get(Job, job_id, options=_LOAD)
    if job is None:
        raise HTTPException(404, "Job not found")
    return {**_job_json(job), "description": job.description}


@router.post("/application-status")
async def change_application_status(
    body: ApplicationStatusChange, session: Session
) -> dict[str, int]:
    """Set (or clear, with null) the Application Status of one or many Jobs."""
    async with session.begin():
        result = await session.execute(
            update(Job)
            .where(Job.id.in_(body.job_ids))
            .values(application_status=body.application_status)
        )
    return {"updated": result.rowcount}
