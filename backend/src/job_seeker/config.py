from dataclasses import dataclass
from pathlib import Path
from typing import Annotated

from pydantic import BeforeValidator, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

# Compose passes variables that are not set as empty ones.
type OptionalId = Annotated[int | None, BeforeValidator(lambda value: value or None)]


@dataclass(frozen=True)
class TelegramConfig:
    bot_token: SecretStr
    chat_id: int
    new_jobs_topic_id: int
    owner_id: int
    ask_topic_id: int | None = None  # without it the bot only notifies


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

    # Notifications on Telegram need all four; without them the rest of the app works.
    telegram_bot_token: SecretStr | None = None
    telegram_chat_id: OptionalId = None
    telegram_new_jobs_topic_id: OptionalId = None
    telegram_owner_id: OptionalId = None
    # And this one to talk to the Agent there.
    telegram_ask_topic_id: OptionalId = None

    # The owner's timezone: for the daily Collection Run (its time is set in the
    # dashboard) and for when a new day of spending starts.
    collection_timezone: str = "America/Argentina/Buenos_Aires"
    # How often the worker checks for due or requested runs.
    worker_poll_seconds: float = 15.0

    @property
    def telegram(self) -> TelegramConfig | None:
        """None unless everything it needs is set."""
        if self.missing_for_telegram:
            return None
        return TelegramConfig(
            self.telegram_bot_token,
            self.telegram_chat_id,
            self.telegram_new_jobs_topic_id,
            self.telegram_owner_id,
            self.telegram_ask_topic_id,
        )

    @property
    def missing_for_telegram(self) -> list[str]:
        values = {
            "TELEGRAM_BOT_TOKEN": self.telegram_bot_token
            and self.telegram_bot_token.get_secret_value(),
            "TELEGRAM_CHAT_ID": self.telegram_chat_id,
            "TELEGRAM_NEW_JOBS_TOPIC_ID": self.telegram_new_jobs_topic_id,
            "TELEGRAM_OWNER_ID": self.telegram_owner_id,
        }
        return [name for name, value in values.items() if not value]
