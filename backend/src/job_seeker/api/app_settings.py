from decimal import Decimal
from typing import Annotated, Any

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from job_seeker.api.dependencies import Db
from job_seeker.assessment.service import retry_now
from job_seeker.db import fetch_one

router = APIRouter(prefix="/api/settings")

TRIAGE_THRESHOLDS = (
    "triage_min_engineering",
    "triage_min_eligibility",
    "triage_min_company_origin",
    "triage_min_match",
    "triage_pass",
)
COLUMNS = ", ".join(
    ("collection_time", "daily_spend_cap_usd", "agent_model", "triage_model", *TRIAGE_THRESHOLDS)
)

type ModelId = Annotated[str, Field(max_length=200, pattern=r"^[\w.~-]+/[\w.:-]+$")]
type Threshold = Annotated[float, Field(ge=0, le=1)]


class SettingsUpdate(BaseModel):
    """The settings to change; those left out keep their value."""

    collection_time: str | None = Field(None, pattern=r"^([01][0-9]|2[0-3]):[0-5][0-9]$")
    daily_spend_cap_usd: Decimal | None = Field(None, ge=0, le=1000, decimal_places=2)
    agent_model: ModelId | None = None
    triage_model: ModelId | None = None
    triage_min_engineering: Threshold | None = None
    triage_min_eligibility: Threshold | None = None
    triage_min_company_origin: Threshold | None = None
    triage_min_match: Threshold | None = None
    triage_pass: Threshold | None = None


def _settings_json(row: dict[str, Any], request: Request) -> dict[str, Any]:
    config = request.app.state.settings
    return {
        "collection_time": row["collection_time"].strftime("%H:%M"),
        "collection_timezone": config.collection_timezone,
        "daily_spend_cap_usd": float(row["daily_spend_cap_usd"]),
        "agent_model": row["agent_model"],
        "triage_model": row["triage_model"],
        **{name: row[name] for name in TRIAGE_THRESHOLDS},
        "agent_configured": bool(
            config.openrouter_api_key and config.openrouter_api_key.get_secret_value()
        ),
    }


@router.get("")
async def read_settings(db: Db, request: Request) -> dict[str, Any]:
    async with db.begin() as conn:
        row = await fetch_one(conn, f"SELECT {COLUMNS} FROM settings")
    return _settings_json(row, request)


@router.patch("")
async def save_settings(body: SettingsUpdate, db: Db, request: Request) -> dict[str, Any]:
    """Save the owner's settings. The worker and the Agent read them when they next act."""
    thresholds = ", ".join(
        f"{name} = coalesce(CAST(:{name} AS real), {name})" for name in TRIAGE_THRESHOLDS
    )
    async with db.begin() as conn:
        row = await fetch_one(
            conn,
            f"""
            UPDATE settings SET
                collection_time = coalesce(CAST(:collection_time AS time), collection_time),
                daily_spend_cap_usd =
                    coalesce(CAST(:daily_spend_cap_usd AS numeric), daily_spend_cap_usd),
                agent_model = coalesce(CAST(:agent_model AS text), agent_model),
                triage_model = coalesce(CAST(:triage_model AS text), triage_model),
                {thresholds}
            RETURNING {COLUMNS}
            """,
            body.model_dump(),
        )
        if body.agent_model or body.triage_model:
            await retry_now(conn)
    return _settings_json(row, request)
