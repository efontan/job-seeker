"""What the tools of the Skills work with."""

from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from job_seeker.agent.interface import Agent
from job_seeker.db import Database
from job_seeker.events import EventPublisher
from job_seeker.manual_jobs import PageReader
from job_seeker.profile import Profile

type Tools = list[Callable[..., Awaitable[Any]]]


@dataclass
class ProfileDraft:
    """The Profile in the form, which the Agent can change but not save."""

    profile: Profile
    changed: set[str] = field(default_factory=set)  # names of fields


@dataclass(frozen=True)
class SkillContext:
    db: Database
    agent: Agent
    pages: PageReader
    publisher: EventPublisher
    now: datetime
    owner_messages: Sequence[str]  # in this conversation, the latest one last
    draft: ProfileDraft | None  # only next to the Profile form
