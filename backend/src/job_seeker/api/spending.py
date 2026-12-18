from typing import Any

from fastapi import APIRouter, Request

from job_seeker.api.dependencies import Db
from job_seeker.db import fetch_all

router = APIRouter(prefix="/api/spending")


@router.get("")
async def read_spending(db: Db, request: Request) -> dict[str, Any]:
    """Today's spend against the cap, and the latest Model Calls."""
    today = await request.app.state.ledger.today()
    async with db.begin() as conn:
        calls = await fetch_all(
            conn,
            """
            SELECT id, operation, model, input_tokens, output_tokens,
                   CAST(cost_usd AS float8) AS cost_usd, created_at
            FROM model_calls ORDER BY id DESC LIMIT 20
            """,
        )
    return {
        "today_usd": float(today.today_usd),
        "cap_usd": float(today.cap_usd),
        "paused": today.paused,
        "resets_at": today.resets_at,
        "recent_calls": calls,
    }
