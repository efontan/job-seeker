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


type View = Literal["relevant", "all"]
# "none" selects Jobs without an Application Status.
type StatusFilter = ApplicationStatus | Literal["none"]
type Eligibility = Literal["eligible", "ineligible", "triage_rejected", "pending", "skipped"]
type Score = Annotated[int, Field(ge=0, le=100)]
type Closed = Literal["open", "closed", "all"]
type Days = Annotated[int, Field(ge=1, le=3650)]
type Sort = Literal["found", "match", "posted", "company", "title"]
type Offset = Annotated[int, Field(ge=0, le=1_000_000)]


class JobFilters(BaseModel):
    # "relevant" leaves out what the owner can't take, dismissed, or was not worth assessing.
    view: View = "all"
    q: Words = ""
    source_id: list[int] = []
    application_status: list[StatusFilter] = []
    eligibility: list[Eligibility] = []
    min_match_score: Score | None = None
    max_match_score: Score | None = None
    outdated: bool = False
    closed: Closed = "open"
    posted_within_days: Days | None = None
    found_within_days: Days | None = None
    sort: Sort = "found"
    limit: int = Field(50, ge=1, le=200)
    offset: Offset = 0
