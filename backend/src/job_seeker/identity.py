"""Job Identity: the normalized company + title + location that decides whether two
sightings are the same Job (ADR 0001)."""

import hashlib
import re
import unicodedata

_LEGAL_SUFFIXES = {
    "inc", "llc", "ltd", "limited", "corp", "corporation", "co", "gmbh",
    "sa", "srl", "sas", "spa", "sl", "bv", "ag", "plc", "pty",
}  # fmt: skip
_TITLE_ABBREVIATIONS = {"sr": "senior", "jr": "junior", "ssr": "semi senior", "eng": "engineer"}
_LOCATION_SYNONYMS = {
    "latin america": "latam",
    "latinoamerica": "latam",
    "america latina": "latam",
    "anywhere": "worldwide",
    "global": "worldwide",
    "remoto": "remote",
    "hibrido": "hybrid",
    "caba": "buenos aires",
}
_LOCATION_FILLER = {"and", "or", "only", "the", "in", "of", "y", "o"}


def _base(text: str) -> str:
    """Lowercase, strip accents, drop dots (so "S.A." -> "sa"), punctuation -> spaces."""
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    text = text.lower().replace(".", "")
    return " ".join(re.sub(r"[^a-z0-9+#]+", " ", text).split())


def normalize_company(name: str) -> str:
    tokens = _base(name).split()
    while len(tokens) > 1 and tokens[-1] in _LEGAL_SUFFIXES:
        tokens.pop()
    return " ".join(tokens)


def normalize_title(title: str) -> str:
    tokens = [_TITLE_ABBREVIATIONS.get(t, t) for t in _base(title).split()]
    # "(Remote)" / "Fully remote" describe location, not the role.
    tokens = [t for t in tokens if t not in {"remote", "fully"}]
    return " ".join(tokens)


def normalize_location(location: str) -> str:
    text = _base(location)
    for phrase, canonical in _LOCATION_SYNONYMS.items():
        text = re.sub(rf"\b{phrase}\b", canonical, text)
    # Order-insensitive: "Remote - LATAM" == "LATAM (Remote)".
    tokens = sorted({t for t in text.split() if t not in _LOCATION_FILLER})
    return " ".join(tokens)


def job_identity(company: str, title: str, location: str) -> str:
    key = "|".join(
        (normalize_company(company), normalize_title(title), normalize_location(location))
    )
    return hashlib.sha256(key.encode()).hexdigest()
