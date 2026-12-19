"""The seniority a Job asks for, when it is certain enough to discard the Job by it."""

import re
from collections.abc import Iterable
from enum import StrEnum


class Seniority(StrEnum):
    """From lowest to highest."""

    JUNIOR = "junior"
    SEMI_SENIOR = "semi_senior"
    SENIOR = "senior"
    LEAD = "lead"


_RANK = {level: rank for rank, level in enumerate(Seniority)}

# In this order: the words of a level are taken out before looking for the next one, so
# "semi senior" is not also "senior".
_TITLE_WORDS = [
    (Seniority.SEMI_SENIOR, r"semi (?:senior|sr)|ssr|mid(?: level)?(?! (?:market|size|sized))"),
    (Seniority.SENIOR, r"senior|sr"),
    (Seniority.JUNIOR, r"junior|jr|trainee"),
    (Seniority.LEAD, r"lead|staff|principal|expert|manager|director"),
]
_TITLE_PATTERNS = [(level, re.compile(rf"\b(?:{words})\b")) for level, words in _TITLE_WORDS]

# How the Sources call the levels.
_LABELS = {
    "entry level": Seniority.JUNIOR,
    "junior": Seniority.JUNIOR,
    "mid level": Seniority.SEMI_SENIOR,
    "midweight": Seniority.SEMI_SENIOR,
    "semi senior": Seniority.SEMI_SENIOR,
    "senior": Seniority.SENIOR,
    "expert": Seniority.LEAD,
    "manager": Seniority.LEAD,
    "director": Seniority.LEAD,
    "executive": Seniority.LEAD,
}


def certain_seniority(
    title: str, labels: Iterable[str], *, labels_suffice: bool
) -> Seniority | None:
    """The highest level that the title or the Source's labels name, or None when in doubt: no
    level is named, a label is unknown, or only labels name one and they don't suffice."""
    in_labels = [_LABELS.get(_normalize(label)) for label in labels]
    if None in in_labels:
        return None
    in_title = _levels_in(title)
    if not in_title and not labels_suffice:
        return None
    return max([*in_title, *in_labels], key=_RANK.__getitem__, default=None)


def _levels_in(title: str) -> list[Seniority]:
    text = _normalize(title)
    levels = []
    for level, pattern in _TITLE_PATTERNS:
        text, found = pattern.subn(" ", text)
        if found:
            levels.append(level)
    return levels


def _normalize(text: str) -> str:
    return " ".join(re.sub(r"[\W_]+", " ", text.lower()).split())
