from typing import Annotated, Any

from pydantic import Field

from job_seeker.agent.interface import AgentError
from job_seeker.assessment.models import JobFacts
from job_seeker.html_text import html_to_text
from job_seeker.jobs import queries
from job_seeker.jobs.filters import (
    Closed,
    Days,
    Eligibility,
    JobFilters,
    Offset,
    Score,
    Sort,
    StatusFilter,
    View,
    Words,
)
from job_seeker.profile import Profile
from job_seeker.profile.queries import current_version
from job_seeker.skills.context import SkillContext, Tools
from job_seeker.skills.types import JobId
from job_seeker.sources.queries import read_sources

MAX_DESCRIPTION_CHARS = 20_000


def tools(context: SkillContext) -> Tools:
    async def search_jobs(
        meaning: Words | None = None,
        words: Words = "",
        view: View = "all",
        sources: list[str] | None = None,
        application_status: list[StatusFilter] | None = None,
        eligibility: list[Eligibility] | None = None,
        min_match_score: Score | None = None,
        max_match_score: Score | None = None,
        possibly_outdated: bool = False,
        closed: Closed = "open",
        posted_within_days: Days | None = None,
        found_within_days: Days | None = None,
        sort: Sort = "found",
        limit: Annotated[int, Field(ge=1, le=100)] = 20,
        offset: Offset = 0,
    ) -> dict[str, Any]:
        """Search the Jobs in the app. All the filters given must hold.

        Args:
            meaning: What the Jobs should be about, in a few words: "payments infrastructure". The
                closest come first, whatever `sort` says, and none is left out for being far.
            words: All of them must appear in the title, Company, location or description.
            sources: Names of the Sources that list the Job, such as "Himalayas". Any of these.
            application_status: Any of these. "none" is for Jobs without one.
            possibly_outdated: Only Jobs evaluated against an older Profile Version.
            found_within_days: When the app found the Job. 1 is the last 24 hours.
            limit: How many Jobs to give, 100 at most.
            offset: How many Jobs to skip, to get the ones after them.
            sort: "found" and "posted" put the newest first, "match" the best.
        """
        source_ids = []
        if sources:
            async with context.db.begin() as conn:
                known = {s["name"].lower(): s for s in await read_sources(conn)}
            if not all(name.lower() in known for name in sources):
                names = ", ".join(source["name"] for source in known.values())
                return {"error": f"There is no such Source. The Sources are: {names}."}
            source_ids = [known[name.lower()]["id"] for name in sources]
        filters = JobFilters(
            q=words,
            view=view,
            source_id=source_ids,
            outdated=possibly_outdated,
            application_status=application_status or [],
            eligibility=eligibility or [],
            min_match_score=min_match_score,
            max_match_score=max_match_score,
            closed=closed,
            posted_within_days=posted_within_days,
            found_within_days=found_within_days,
            sort=sort,
            limit=limit,
            offset=offset,
        )
        near = None
        if meaning:
            try:
                [near] = await context.agent.embed([meaning])
            except AgentError as exc:
                return {"error": f"{exc} Search by words instead."}
        async with context.db.begin() as conn:
            total, jobs = await queries.list_jobs(conn, filters, context.now, near)
        return {"total": total, "jobs": [_summary(job) for job in jobs]}

    async def read_job(job_id: JobId) -> dict[str, Any]:
        """Everything the app knows about one Job."""
        async with context.db.begin() as conn:
            job = await queries.read_job(conn, job_id, context.now)
        if job is None:
            return {"error": "There is no such Job."}
        evaluation = job["evaluation"] or {}
        return {
            **_summary(job),
            **evaluation.get("facts", {}),
            "rationale": evaluation.get("rationale"),
            "urls": [listing["url"] for listing in job["listings"]],
            "description": html_to_text(job["description"])[:MAX_DESCRIPTION_CHARS],
        }

    async def read_profile() -> dict[str, Any]:
        """The owner's Profile as it is now."""
        if context.draft is not None:
            return context.draft.profile.model_dump(mode="json")
        async with context.db.begin() as conn:
            version = await current_version(conn)
        if version is None:
            return {"error": "There is no Profile yet."}
        return Profile.model_validate(version["data"]).model_dump(mode="json")

    return [search_jobs, read_job, read_profile]


def _summary(job: dict[str, Any]) -> dict[str, Any]:
    """What tells Jobs apart, without what is not known."""
    summary = {
        "id": job["id"],
        "title": job["title"],
        "company": job["company"]["name"],
        "location": job["location"],
        "posted": job["posted_at"] and f"{job['posted_at']:%Y-%m-%d}",
        "found": f"{job['first_seen_at']:%Y-%m-%d}",
        "closed": job["closed_at"] is not None or None,
        "application_status": job["application_status"],
        "eligibility": job["eligibility"],
        "skipped_because": job["skip_reason"],
        "sources": sorted({listing["source"]["name"] for listing in job["listings"]}) or None,
        "url": next((listing["url"] for listing in job["listings"]), None),
    }
    if evaluation := job["evaluation"]:
        facts = JobFacts.model_validate(evaluation["facts"])
        summary |= {
            "match_score": evaluation["match_score"],
            "possibly_outdated": evaluation["outdated"] or None,
            "company_origin_unknown": evaluation["origin_unknown"] or None,
            "seniority": facts.seniority,
            "stack": facts.stack[:8] or None,
            "salary_min": facts.salary_min,
            "salary_max": facts.salary_max,
            "salary_currency": facts.salary_currency,
            "salary_period": facts.salary_period,
        }
    return {name: value for name, value in summary.items() if value is not None}
