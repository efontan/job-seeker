from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Request

from job_seeker.agent.interface import EVALUATION_CALL
from job_seeker.api.dependencies import Db
from job_seeker.app_settings.queries import read_settings
from job_seeker.assessment.queries import count_assessments, queue_outdated
from job_seeker.spending import start_of_day
from job_seeker.spending.queries import count_calls_since

router = APIRouter(prefix="/api/assessments")


@router.get("")
async def read_assessments(db: Db, request: Request) -> dict[str, int]:
    """How many Jobs wait for Triage or Evaluation, how many are outdated, and how much of the
    daily limit of Evaluations is used."""
    now = datetime.now(UTC)
    today = start_of_day(now, ZoneInfo(request.app.state.settings.collection_timezone))
    async with db.begin() as conn:
        return {
            **await count_assessments(conn, now),
            "evaluations_today": await count_calls_since(conn, EVALUATION_CALL, today),
            "daily_evaluation_limit": (await read_settings(conn))["daily_evaluation_limit"],
        }


@router.post("/re-evaluate", status_code=202)
async def re_evaluate(db: Db, older: bool = False) -> dict[str, int]:
    """Have the worker assess the outdated Jobs against the current Profile: the recent ones,
    or with `older` those posted too long ago to be assessed on their own."""
    async with db.begin() as conn:
        return {"queued": await queue_outdated(conn, datetime.now(UTC), older=older)}
