from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field, HttpUrl, field_validator, model_validator

from job_seeker.api.dependencies import Db
from job_seeker.application_status import ApplicationStatus
from job_seeker.assessment.queries import request_evaluation
from job_seeker.db import is_storable
from job_seeker.events import OutboxPublisher
from job_seeker.jobs import queries
from job_seeker.jobs.filters import JobFilters
from job_seeker.manual_jobs import MAX_TEXT_CHARS, add_manual_job

router = APIRouter(prefix="/api/jobs")


class ApplicationStatusChange(BaseModel):
    job_ids: list[int] = Field(min_length=1, max_length=1000)
    application_status: ApplicationStatus | None


class ManualJob(BaseModel):
    """A URL, a pasted description, or both."""

    url: HttpUrl | None = Field(None, max_length=2000)
    text: str | None = Field(None, max_length=MAX_TEXT_CHARS)

    @field_validator("text")
    @classmethod
    def _storable(cls, text: str | None) -> str | None:
        if text is not None and not is_storable(text):
            raise ValueError("contains characters that can't be saved")
        return text and text.strip()

    @model_validator(mode="after")
    def _not_empty(self) -> ManualJob:
        if not (self.url or self.text):
            raise ValueError("give a URL or a description")
        return self


@router.get("")
async def list_jobs(db: Db, filters: Annotated[JobFilters, Query()]) -> dict[str, Any]:
    async with db.begin() as conn:
        total, items = await queries.list_jobs(conn, filters, datetime.now(UTC))
    return {"total": total, "items": items}


@router.get("/{job_id}")
async def read_job(job_id: int, db: Db) -> dict[str, Any]:
    async with db.begin() as conn:
        job = await queries.read_job(conn, job_id, datetime.now(UTC))
    if job is None:
        raise HTTPException(404, "Job not found")
    return job


@router.post("/{job_id}/evaluate", status_code=202)
async def evaluate_job(job_id: int, db: Db) -> dict[str, bool]:
    """Have the worker evaluate this Job even if filters, limits or Triage leave it out."""
    async with db.begin() as conn:
        if not await request_evaluation(conn, job_id):
            raise HTTPException(
                409, "Only open Jobs that are not Dismissed or Rejected are evaluated"
            )
    return {"queued": True}


@router.post("/application-status")
async def change_application_status(body: ApplicationStatusChange, db: Db) -> dict[str, int]:
    """Set (or clear, with null) the Application Status of one or many Jobs."""
    async with db.begin() as conn:
        updated = await queries.set_application_status(conn, body.job_ids, body.application_status)
    return {"updated": updated}


@router.post("/manual")
async def add_job(body: ManualJob, db: Db, request: Request) -> dict[str, Any]:
    """Add a Manual Job, or find the one already known. The Agent reads which Job it is."""
    state = request.app.state
    job_id, created = await add_manual_job(
        db,
        state.agent,
        state.pages,
        OutboxPublisher(),
        url=body.url and str(body.url),
        text=body.text,
        now=datetime.now(UTC),
    )
    return {"id": job_id, "created": created}
