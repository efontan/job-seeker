"""The Agent as the rest of the app sees it (ADR 0002): no LLM framework leaks out."""

from typing import Protocol

from pydantic import BaseModel, Field

from job_seeker.assessment.models import Evaluation, JobContent, TriageProbabilities
from job_seeker.profile import Name, Profile

# How Evaluations are called in the ledger of Model Calls.
EVALUATION_CALL = "evaluate"


class AgentError(Exception):
    """The Agent could not do what was asked. The message is fit to show the owner."""


class AgentNotConfigured(AgentError):
    pass


class JobHeading(BaseModel):
    """What identifies a Job. A part is null when the text does not say it."""

    title: Name | None = Field(None, description="Job title, without Company or location")
    company: Name | None = Field(None, description="The employer, not the site listing the Job")
    location: Name | None = Field(
        None,
        description='Where the work is done: "Remote (Argentina, Brazil)", "Remote (LATAM)", '
        '"Remote (Worldwide)", or "Hybrid - Buenos Aires"',
    )


class Agent(Protocol):
    """Every method raises AgentError when it fails, and SpendCapReached when the daily
    spend cap leaves no budget for it."""

    async def draft_profile(self, text: str, current: Profile) -> Profile:
        """Propose a Profile from free text (a CV, notes), starting from `current`.
        Nothing is saved."""
        ...

    async def triage(self, job: JobContent, profile: Profile) -> tuple[TriageProbabilities, str]:
        """How likely `job` is to be worth an Evaluation, and the id of the model that said."""
        ...

    async def evaluate(self, job: JobContent, profile: Profile) -> tuple[Evaluation, str]:
        """Assess `job` against `profile`. Also returns the id of the model that did."""
        ...

    async def read_job_heading(self, text: str) -> JobHeading:
        """Find the title, Company and location of the Job that `text` describes."""
        ...
