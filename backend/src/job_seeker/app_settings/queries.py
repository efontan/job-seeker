"""Queries over the owner's settings, a table with a single row."""

from typing import Any

from job_seeker.db import Connection, fetch_one

TRIAGE_THRESHOLDS = (
    "triage_min_profession",
    "triage_min_eligibility",
    "triage_min_company_origin",
    "triage_min_match",
    "triage_pass",
)
COLUMNS = ", ".join(
    (
        "collection_time",
        "daily_spend_cap_usd",
        "daily_evaluation_limit",
        "min_seniority",
        "notification_threshold",
        "agent_model",
        "triage_model",
        *TRIAGE_THRESHOLDS,
    )
)


async def read_settings(conn: Connection) -> dict[str, Any]:
    return await fetch_one(conn, f"SELECT {COLUMNS} FROM settings")


async def update_settings(conn: Connection, changes: dict[str, Any]) -> dict[str, Any]:
    """`changes` has every setting; the ones that are None keep their value.
    A `min_seniority` of "none" removes the minimum."""
    thresholds = ", ".join(
        f"{name} = coalesce(CAST(:{name} AS real), {name})" for name in TRIAGE_THRESHOLDS
    )
    return await fetch_one(
        conn,
        f"""
        UPDATE settings SET
            collection_time = coalesce(CAST(:collection_time AS time), collection_time),
            daily_spend_cap_usd =
                coalesce(CAST(:daily_spend_cap_usd AS numeric), daily_spend_cap_usd),
            -- A new cap may be reached again today, and that is worth telling.
            spend_cap_reached_on = CASE
                WHEN CAST(:daily_spend_cap_usd AS numeric) <> daily_spend_cap_usd THEN NULL
                ELSE spend_cap_reached_on END,
            notification_threshold =
                coalesce(CAST(:notification_threshold AS int), notification_threshold),
            daily_evaluation_limit =
                coalesce(CAST(:daily_evaluation_limit AS int), daily_evaluation_limit),
            min_seniority = CASE
                WHEN CAST(:min_seniority AS text) IS NULL THEN min_seniority
                ELSE CAST(nullif(CAST(:min_seniority AS text), 'none') AS seniority) END,
            agent_model = coalesce(CAST(:agent_model AS text), agent_model),
            triage_model = coalesce(CAST(:triage_model AS text), triage_model),
            {thresholds}
        RETURNING {COLUMNS}
        """,
        changes,
    )
