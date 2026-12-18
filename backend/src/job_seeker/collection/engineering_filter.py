"""Engineering Filter: the basic title rule that keeps software engineering Jobs."""

import re
import unicodedata

_INCLUDE = re.compile(
    r"\b("
    r"engineers?|developers?|programmers?|devops|devsecops|sre|site reliability|"
    r"architect|tech lead|technical lead|engineering (manager|lead|director)|"
    r"head of engineering|vp of engineering|cto|chief technology officer|"
    r"full ?stack|back ?end|front ?end|software|data scientist|machine learning|"
    r"qa|quality assurance|sdet|"
    r"desarrollador(a)?|programador(a)?|ingenier[oa]|arquitect[oa]"
    r")\b"
)
# Engineering titles outside software, and non-engineering roles that mention it.
_EXCLUDE = re.compile(
    r"\b("
    r"civil|mechanical|electrical|electronics?|aerospace|chemical|structural|hardware|"
    r"rf|electromagnetic|antenna|manufacturing|process engineer|mining|petroleum|"
    r"biomedical|industrial|hvac|cnc|"
    r"sales|pre ?sales|recruit(er|ing)|marketing|account (executive|manager)|"
    r"translat(or|ion)|content writer"
    r")\b"
)


def _normalize(title: str) -> str:
    text = unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode().lower()
    return " ".join(re.sub(r"[^a-z0-9]+", " ", text).split())


def is_engineering_title(title: str) -> bool:
    text = _normalize(title)
    return bool(_INCLUDE.search(text)) and not _EXCLUDE.search(text)
