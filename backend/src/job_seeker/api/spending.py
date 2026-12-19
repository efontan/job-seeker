from typing import Any

from fastapi import APIRouter, Request

from job_seeker.api.dependencies import Db
from job_seeker.spending import queries

router = APIRouter(prefix="/api/spending")


@router.get("")
async def read_spending(db: Db, request: Request) -> dict[str, Any]:
    """Today's spend against the cap, and the latest Model Calls."""
    today = await request.app.state.ledger.today()
    async with db.begin() as conn:
        calls = await queries.latest_calls(conn)
    return {
        "today_usd": float(today.today_usd),
        "cap_usd": float(today.cap_usd),
        "paused": today.paused,
        "resets_at": today.resets_at,
        "recent_calls": calls,
    }
