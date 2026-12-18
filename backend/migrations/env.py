from logging.config import fileConfig

from alembic import context
from sqlalchemy import create_engine

from job_seeker.config import Settings

config = context.config
if config.config_file_name is not None and config.attributes.get("configure_logger", True):
    fileConfig(config.config_file_name)

# Callers (e.g. tests) may pass an explicit URL; otherwise use app settings.
url = config.get_main_option("sqlalchemy.url") or Settings().database_url

# Models' metadata is wired in from Phase 1 for autogenerate.
target_metadata = None


def run_migrations_offline() -> None:
    context.configure(url=url, target_metadata=target_metadata, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    engine = create_engine(url)
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata)
        with context.begin_transaction():
            context.run_migrations()
    engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
