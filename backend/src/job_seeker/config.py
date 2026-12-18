from datetime import time
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql+psycopg://jobseeker:jobseeker@localhost:5432/jobseeker"
    # Built React app served by the API; absent in local backend-only runs.
    frontend_dist: Path = Path("/app/frontend/dist")

    # Daily Collection Run.
    collection_timezone: str = "America/Argentina/Buenos_Aires"
    collection_time: time = time(9, 0)
    # How often the worker checks for due or requested runs.
    worker_poll_seconds: float = 15.0
