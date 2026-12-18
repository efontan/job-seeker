"""The Agent as the rest of the app sees it (ADR 0002): no LLM framework leaks out."""

from typing import Protocol

from job_seeker.profile import Profile


class AgentError(Exception):
    """The Agent could not do what was asked. The message is fit to show the owner."""


class AgentNotConfigured(AgentError):
    pass


class Agent(Protocol):
    """Every method raises AgentError when it fails, and SpendCapReached when the daily
    spend cap leaves no budget for it."""

    async def draft_profile(self, text: str, current: Profile) -> Profile:
        """Propose a Profile from free text (a CV, notes), starting from `current`.
        Nothing is saved."""
        ...
