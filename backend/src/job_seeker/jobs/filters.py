"""Which Jobs the owner wants to see."""

from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, Field

from job_seeker.application_status import ApplicationStatus
from job_seeker.db import is_storable


def _searchable(words: str) -> str:
    if not is_storable(words):
        raise ValueError("contains characters that can't be searched")
    return words


type Words = Annotated[str, Field(max_length=200), AfterValidator(_searchable)]


class JobFilters(BaseModel):
    # "relevant" leaves out what the owner can't take, dismissed, or was not worth assessing.
    view: Literal["relevant", "all"] = "all"
    q: Words = ""
    source_id: list[int] = []
    # "none" selects Jobs without an Application Status.
    application_status: list[ApplicationStatus | Literal["none"]] = []
    eligibility: list[
        Literal["eligible", "ineligible", "triage_rejected", "pending", "skipped"]
    ] = []
    min_match_score: int | None = Field(None, ge=0, le=100)
    max_match_score: int | None = Field(None, ge=0, le=100)
    outdated: bool = False
    closed: Literal["open", "closed", "all"] = "open"
    posted_within_days: int | None = Field(None, ge=1, le=3650)
    found_within_days: int | None = Field(None, ge=1, le=3650)
    sort: Literal["found", "match", "posted", "company", "title"] = "found"
    limit: int = Field(50, ge=1, le=200)
    offset: int = Field(0, ge=0, le=1_000_000)
