"""The Agent as the rest of the app sees it (ADR 0002): no LLM framework leaks out."""

from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from dataclasses import dataclass
from typing import Annotated, Any, Literal, Protocol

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


@dataclass(frozen=True)
class Skill:
    """One capability of the Agent in a conversation. The tools are plain async functions: the
    model sees their names, docstrings and typed parameters, and what they return."""

    name: str
    description: str
    instructions: str
    tools: Sequence[Callable[..., Awaitable[Any]]]


@dataclass(frozen=True)
class AnswerText:
    """The next piece of the answer. A SkillUsed after it means it was only a remark."""

    text: str


@dataclass(frozen=True)
class SkillUsed:
    skill: str


class ToolStep(BaseModel):
    """The Agent used a tool. What is here is JSON."""

    type: Literal["tool"] = "tool"
    name: str
    arguments: dict[str, Any]
    result: Any


class TextStep(BaseModel):
    """A remark before it went on."""

    type: Literal["text"] = "text"
    text: str


type Step = Annotated[ToolStep | TextStep, Field(discriminator="type")]


class TurnMemory(BaseModel):
    """What the Agent did before it answered, as it is stored (ADR 0009). Raise the version when
    what is stored can't be read as before, and keep reading the older ones."""

    version: Literal[1] = 1
    steps: list[Step] = []


@dataclass(frozen=True)
class PastTurn:
    question: str
    answer: str
    memory: TurnMemory


@dataclass(frozen=True)
class AnswerFinished:
    """The whole answer, and what to remember of how it was reached."""

    answer: str
    memory: TurnMemory


type ChatEvent = AnswerText | SkillUsed | AnswerFinished


class Agent(Protocol):
    """Every method raises AgentError when it fails, and SpendCapReached when the daily
    spend cap leaves no budget for it."""

    def chat(
        self, text: str, *, instructions: str, skills: Sequence[Skill], past: Sequence[PastTurn]
    ) -> AsyncIterator[ChatEvent]:
        """Answer what the owner says in a conversation, using `skills` as needed. `past`
        are the turns before, in order. Ends with AnswerFinished."""
        ...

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

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        """An embedding of each text, of the size that the job_embeddings table has (ADR 0008).
        The closer two are, the closer their meanings."""
        ...
