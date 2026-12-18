from pathlib import Path

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql+psycopg://jobseeker:jobseeker@localhost:5432/jobseeker"
    # Host names the app is reached by, separated by commas, besides localhost and any IP
    # address. For example: "homeserver,homeserver.my-tailnet.ts.net".
    allowed_hosts: str = ""
    # Built React app served by the API; absent in local backend-only runs.
    frontend_dist: Path = Path("/app/frontend/dist")

    # Without a key the app works, but nothing that needs a model does.
    openrouter_api_key: SecretStr | None = None

    # The owner's timezone: for the daily Collection Run (its time is set in the
    # dashboard) and for when a new day of spending starts.
    collection_timezone: str = "America/Argentina/Buenos_Aires"
    # How often the worker checks for due or requested runs.
    worker_poll_seconds: float = 15.0
