from enum import StrEnum


class ApplicationStatus(StrEnum):
    """The owner's own progress with a Job. The jobs table constrains the same values."""

    SAVED = "saved"
    APPLIED = "applied"
    INTERVIEWING = "interviewing"
    OFFER = "offer"
    REJECTED = "rejected"
    DISMISSED = "dismissed"
