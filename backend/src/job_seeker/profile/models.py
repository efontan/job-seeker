"""The Profile: the owner's structured description of themselves as a candidate."""

from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints

from job_seeker.db import is_storable


def _storable(text: str) -> str:
    if not is_storable(text):
        raise ValueError("contains characters that can't be saved")
    return text


# Bounded, since all of it is sent to the model with every request that uses the Profile.
Text = Annotated[
    str, StringConstraints(strip_whitespace=True, max_length=5000), AfterValidator(_storable)
]
Name = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=200),
    AfterValidator(_storable),
]
type Items[Item] = Annotated[list[Item], Field(max_length=100)]


class Experience(BaseModel):
    company: Name
    title: Name = Field(description="If they held several there, the latest one")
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

    remote_regions: Items[Name] = ["Argentina", "LATAM"]
    hybrid_city: Text = "Buenos Aires (CABA/AMBA)"
    company_origins: Items[Name] = ["United States", "Canada", "LATAM"]


class Profile(BaseModel):
    """Every field is optional, so a Profile can be saved and completed over time."""

    # Validation errors end up in logs; personal data should not.
    model_config = ConfigDict(hide_input_in_errors=True)

    summary: Text = Field("", description="Two to four sentences about the candidate")
    years_of_experience: int | None = Field(None, ge=0, le=70)
    seniority: Literal["junior", "semi_senior", "senior", "staff", "principal"] | None = None
    work_history: Items[Experience] = Field(
        [], description="One entry per company, most recent first"
    )
    technologies: Items[Technology] = []
    target_roles: Items[Name] = []
    preferred_domains: Items[Name] = Field([], description="Industries or product areas they want")
    excluded_domains: Items[Name] = Field([], description="Industries or product areas they refuse")
    company_preferences: Text = Field("", description="Preferred Company stage and size")
    salary_expectations: Text = Field("", description="Amount, currency and period")
    languages: Items[SpokenLanguage] = []
    min_work_life_balance: Literal["high", "moderate", "low", "poor"] | None = Field(
        None, description="The lowest work-life balance they would accept in a workplace"
    )
    dealbreakers: Items[Name] = []
    eligibility: EligibilityCriteria = EligibilityCriteria()
