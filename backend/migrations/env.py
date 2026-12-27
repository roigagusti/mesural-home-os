from logging.config import fileConfig

from alembic import context
from sqlalchemy import pool

from mesural import models  # noqa: F401  (registers tables)
from mesural.db import Base

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name, disable_existing_loggers=False)
target_metadata = Base.metadata


def run_migrations_online() -> None:
    from sqlalchemy import create_engine

    import os

    url = config.get_main_option("sqlalchemy.url") or f"sqlite:///{os.environ['MESURAL_DATABASE_PATH']}"
    connectable = create_engine(url, poolclass=pool.NullPool)
    with connectable.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata, render_as_batch=True)
        with context.begin_transaction():
            context.run_migrations()


run_migrations_online()
