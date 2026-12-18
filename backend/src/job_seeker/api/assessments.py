from fastapi import APIRouter

from job_seeker.api.dependencies import Db
from job_seeker.assessment.service import count_assessments, queue_outdated

router = APIRouter(prefix="/api/assessments")


@router.get("")
async def read_assessments(db: Db) -> dict[str, int]:
    """How many Jobs wait for Triage or Evaluation, and how many are outdated."""
    async with db.begin() as conn:
        return await count_assessments(conn)


@router.post("/re-evaluate", status_code=202)
async def re_evaluate(db: Db) -> dict[str, int]:
    """Have the worker assess every outdated Job against the current Profile."""
    async with db.begin() as conn:
        return {"queued": await queue_outdated(conn)}
