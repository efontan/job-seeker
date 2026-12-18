"""The Profile: the owner's structured description of themselves as a candidate."""

from typing import Annotated, Any, Literal

from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field, StringConstraints

from job_seeker.db import Connection, fetch_one

Text = Annotated[str, StringConstraints(strip_whitespace=True)]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class Experience(BaseModel):
    company: Name
    title: Name
    period: Text = Field("", description='As written, e.g. "2021 - present"')
    description: Text = Field("", description="What they did and with which technologies")


class Technology(BaseModel):
    name: Name
    proficiency: Literal["basic", "proficient", "expert"] = "proficient"


class SpokenLanguage(BaseModel):
    name: Name
    level: Literal["basic", "intermediate", "advanced", "native"] = "intermediate"


class EligibilityCriteria(BaseModel):
    """Which Jobs the owner can actually take."""

    remote_regions: list[Name] = ["Argentina", "LATAM"]
    hybrid_city: Text = "Buenos Aires (CABA/AMBA)"
    company_origins: list[Name] = ["United States", "Canada", "LATAM"]


class Profile(BaseModel):
    """Every field is optional, so a Profile can be saved and completed over time."""

    summary: Text = Field("", description="Two to four sentences about the candidate")
    years_of_experience: int | None = Field(None, ge=0, le=70)
    seniority: Literal["junior", "semi_senior", "senior", "staff", "principal"] | None = None
    work_history: list[Experience] = Field([], description="Most recent first")
    technologies: list[Technology] = []
    target_roles: list[Name] = []
    preferred_domains: list[Name] = Field([], description="Industries or product areas they want")
    excluded_domains: list[Name] = Field([], description="Industries or product areas they refuse")
    company_preferences: Text = Field("", description="Preferred Company stage and size")
    salary_expectations: Text = Field("", description="Amount, currency and period")
    languages: list[SpokenLanguage] = []
    work_intensity_tolerance: Literal["low", "moderate", "high", "grind"] | None = Field(
        None, description="The most demanding workplace they would accept"
    )
    dealbreakers: list[Name] = []
    eligibility: EligibilityCriteria = EligibilityCriteria()


async def current_version(conn: Connection) -> dict[str, Any] | None:
    return await fetch_one(
        conn, "SELECT id, data, created_at FROM profile_versions ORDER BY id DESC LIMIT 1"
    )


async def save_profile(conn: Connection, profile: Profile) -> dict[str, Any]:
    """Save `profile` as a new Profile Version. Saving it unchanged keeps the current one,
    so Evaluations do not become outdated for nothing."""
    current = await current_version(conn)
    if current is not None and Profile.model_validate(current["data"]) == profile:
        return current
    return await fetch_one(
        conn,
        "INSERT INTO profile_versions (data) VALUES (:data) RETURNING id, data, created_at",
        {"data": Jsonb(profile.model_dump(mode="json"))},
    )
