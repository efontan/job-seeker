from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql+psycopg://jobseeker:jobseeker@localhost:5432/jobseeker"
    # Host names the app is reached by, separated by commas, besides localhost and any IP
    # address. For example: "homeserver,homeserver.my-tailnet.ts.net".
    allowed_hosts: str = ""
    # Built React app served by the API; absent in local backend-only runs.
    frontend_dist: Path = Path("/app/frontend/dist")

    # Timezone of the daily Collection Run. Its time is set in the dashboard.
    collection_timezone: str = "America/Argentina/Buenos_Aires"
    # How often the worker checks for due or requested runs.
    worker_poll_seconds: float = 15.0
