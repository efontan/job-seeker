"""Runs the migrations. Alembic needs SQLAlchemy to connect; nothing else here uses it."""

from logging.config import fileConfig

from alembic import context
from sqlalchemy import create_engine, make_url

from job_seeker.config import Settings

config = context.config
if config.config_file_name is not None and config.attributes.get("configure_logger", True):
    fileConfig(config.config_file_name)

# Callers (e.g. tests) may pass an explicit URL; otherwise use app settings.
url = make_url(config.get_main_option("sqlalchemy.url") or Settings().database_url)

engine = create_engine(url.set(drivername="postgresql+psycopg"))
with engine.connect() as connection:
    context.configure(connection=connection)
    with context.begin_transaction():
        context.run_migrations()
engine.dispose()
