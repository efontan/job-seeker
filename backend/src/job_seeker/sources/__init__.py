from job_seeker.sources.base import FetchedJob, SourceAdapter
from job_seeker.sources.getonboard import GetOnBoardAdapter
from job_seeker.sources.himalayas import HimalayasAdapter
from job_seeker.sources.jobicy import JobicyAdapter


def default_adapters() -> dict[str, SourceAdapter]:
    """Adapters by Source kind."""
    adapters: list[SourceAdapter] = [GetOnBoardAdapter(), HimalayasAdapter(), JobicyAdapter()]
    return {adapter.kind: adapter for adapter in adapters}


__all__ = ["FetchedJob", "SourceAdapter", "default_adapters"]
