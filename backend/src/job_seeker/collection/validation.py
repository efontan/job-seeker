from urllib.parse import urlsplit

from job_seeker.db import is_storable
from job_seeker.identity import normalize_company
from job_seeker.sources import FetchedJob


def problem_with(item: FetchedJob) -> str | None:
    """Why a fetched Job can't be stored, or None if it can. Anyone can publish a Job, so a
    malformed one must be skipped instead of failing everything fetched with it."""
    limits = {
        "external id": (item.external_id, 500),
        "URL": (item.url, 2000),
        "title": (item.title, 500),
        "location": (item.location, 500),
        "company": (item.company, 300),
        "normalized company": (normalize_company(item.company), 300),
    }
    for name, (value, limit) in limits.items():
        if len(value) > limit:
            return f"{name} longer than {limit} characters"
    try:
        scheme = urlsplit(item.url).scheme
    except ValueError:
        scheme = ""
    if scheme not in ("http", "https"):
        return "URL is not a web address"
    texts = [item.external_id, item.url, item.title, item.location, item.company, item.description]
    if not is_storable([*texts, item.raw]):
        return "contains characters or numbers Postgres can't store"
    return None
