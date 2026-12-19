"""What the messages on Telegram say, in its HTML."""

from collections.abc import Sequence
from html import escape
from typing import Any

from job_seeker.application_status import ApplicationStatus
from job_seeker.assessment.models import JobFacts
from job_seeker.events import CollectionRunFinished, SpendCapHit
from job_seeker.telegram import Buttons

# A message holds 4096 characters, and the other parts are far shorter.
MAX_RATIONALE_CHARS = 1500
# After a long outage only the latest alerts matter.
MAX_ALERTS = 10

# What each button does, by the name it sends.
BUTTONS = {
    "save": (ApplicationStatus.SAVED, "Save"),
    "dismiss": (ApplicationStatus.DISMISSED, "Dismiss"),
}


def match_message(job: dict[str, Any]) -> str:
    facts = JobFacts.model_validate(job["facts"])
    title = f"<b>{escape(job['title'])}</b>"
    if job["url"]:
        title = f'<a href="{escape(job["url"])}">{title}</a>'
    place = [facts.remote_policy and facts.remote_policy.capitalize(), escape(job["location"])]
    flags = [
        "⚠️ Company origin unknown" if job["origin_unknown"] else None,
        "Contractor" if facts.employment_type == "contractor" else None,
    ]
    rationale = job["rationale"]
    if len(rationale) > MAX_RATIONALE_CHARS:
        rationale = rationale[:MAX_RATIONALE_CHARS].rstrip() + "…"
    lines = [
        title,
        escape(job["company"]),
        _join(place),
        escape(_salary(facts)),
        f"Match Score: <b>{job['match_score']}</b>",
        _join(flags),
    ]
    return "\n".join(line for line in lines if line) + f"\n\n{escape(rationale)}"


def match_buttons(job_id: int, status: str | None = None) -> Buttons:
    return [
        (f"✓ {status.capitalize()}" if status == sets else label, f"{name}:{job_id}")
        for name, (sets, label) in BUTTONS.items()
    ]


def failed_runs_message(events: Sequence[CollectionRunFinished]) -> str:
    """Empty when none failed."""
    failed = [event.run_id for event in events if event.status == "failed"]
    return "\n".join(
        f"⚠️ Collection Run {run_id} failed. The Sources page of the dashboard says why."
        for run_id in failed[-MAX_ALERTS:]
    )


def spend_cap_message(events: Sequence[SpendCapHit]) -> str:
    latest = events[-1]
    return (
        f"⚠️ The daily Spend Cap of ${latest.cap_usd} was reached: ${latest.spent_usd} was spent "
        "and the next model call could cost more than what is left. Jobs and questions to the "
        "Agent may have to wait until the day after, or until you raise the cap in Settings."
    )


def _join(parts: list[str | None]) -> str:
    return " · ".join(part for part in parts if part)


def _salary(facts: JobFacts) -> str:
    amounts = dict.fromkeys(
        f"{amount:,.2f}".removesuffix(".00")
        for amount in (facts.salary_min, facts.salary_max)
        if amount is not None
    )
    if not amounts:
        return ""
    salary = f"{facts.salary_currency or ''} {'–'.join(amounts)}".strip()
    return f"{salary} per {facts.salary_period}" if facts.salary_period else salary
