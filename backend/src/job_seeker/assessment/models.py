"""What Triage and Evaluation read about a Job and what they conclude."""

from dataclasses import dataclass
from typing import Annotated, Literal

from pydantic import BaseModel, Field

from job_seeker.profile import Items, Name, Text

type Probability = Annotated[float, Field(ge=0, le=1)]


@dataclass(frozen=True)
class JobContent:
    title: str
    company: str
    location: str
    description: str  # HTML
    id: int | None = None  # null when it is not stored


class TriageProbabilities(BaseModel):
    """How likely the answer to each question is yes."""

    profession: Probability = Field(
        description="Is this a job in the candidate's profession, the one their target roles and "
        "technologies belong to? Yes for any specialty of that profession and for leading the "
        "people who practice it, even if it is not one of the target roles."
    )
    eligibility: Probability = Field(
        description="Can someone living where the candidate lives take this job? Yes if it is "
        "remote and open to one of the candidate's accepted regions or to anywhere, if it is "
        "remote and names no restriction, or if it is hybrid in the candidate's hybrid city. "
        "No if it must be done on site or hybrid elsewhere, or is limited to other countries, "
        "even ones in an accepted region (only Brazil, for a candidate in Argentina)."
    )
    company_origin: Probability = Field(
        description="Is the company from one of the candidate's accepted company origins?"
    )
    match: Probability = Field(
        description="Does this job fit the candidate's target roles, technologies and "
        "seniority, without hitting a dealbreaker or an excluded domain?"
    )


class JobFacts(BaseModel):
    """What the Job's own text says. Empty when it does not say."""

    seniority: Literal["junior", "semi_senior", "senior", "staff", "principal"] | None = None
    stack: Items[Name] = Field([], description="Technologies the role works with")
    employment_type: Literal["employee", "contractor"] | None = None
    remote_policy: Literal["remote", "hybrid", "onsite"] | None = None
    allowed_locations: Items[Name] = Field(
        [], description="Countries or regions the person hired may live in"
    )
    timezone_requirements: Text = Field("", description='For example "4h overlap with EST"')
    salary_min: float | None = Field(None, ge=0, le=1e12, description="Lowest pay stated")
    salary_max: float | None = Field(None, ge=0, le=1e12, description="Highest pay stated")
    salary_currency: Name | None = Field(None, description="ISO code, such as USD")
    salary_period: Literal["hour", "day", "month", "year"] | None = None
    company_origin: Name | None = Field(
        None,
        description="Country the Company is from, from the text or from knowing the Company. "
        "Null when not certain",
    )
    work_life_balance: Items[Text] = Field(
        [],
        description="Short quotes about work-life balance: flexible hours, time off, working "
        "hours, on-call or pace",
    )


class Evaluation(BaseModel):
    facts: JobFacts
    location_eligible: bool = Field(
        description="Whether the candidate can take this Job from where they live: remote and "
        "open to one of their accepted regions (or to anywhere), or hybrid in "
        "their hybrid city. A remote Job that names no restriction is open to them. One "
        "limited to other countries is not, even if those are in an accepted region: a Job "
        "only for Brazil is not open to a candidate in Argentina"
    )
    company_origin_accepted: bool | None = Field(
        description="Whether facts.company_origin is, or belongs to, one of the candidate's "
        "accepted Company origins. Null when the origin is unknown"
    )
    match_score: int = Field(
        ge=0,
        le=100,
        description="How well the role fits the Profile, whatever its location or the "
        "Company's origin: 90+ is an excellent fit, 70 worth applying, 50 partial, "
        "below 30 a poor one. A dealbreaker or excluded domain keeps it below 30",
    )
    rationale: Text = Field(
        min_length=1,
        description="Two or three sentences to the candidate on why this score: what fits "
        "best and what does not",
    )

    @property
    def origin_unknown(self) -> bool:
        return self.facts.company_origin is None or self.company_origin_accepted is None

    @property
    def eligible(self) -> bool:
        """An unknown origin does not rule a Job out; it is flagged instead."""
        return self.location_eligible and (
            self.origin_unknown or self.company_origin_accepted is True
        )
