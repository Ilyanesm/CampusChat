import asyncio
from logging.config import fileConfig

from alembic import context
from sqlalchemy import text
from sqlalchemy.engine import Connection

from app.config import DatabaseSettings
from app.db import make_engine
from app.models import Base

config = context.config
if config.config_file_name and config.attributes.get("configure_logging", True):
    fileConfig(config.config_file_name, disable_existing_loggers=False)

database_url = config.attributes.get("database_url") or DatabaseSettings().database_url


def run_offline() -> None:
    context.configure(
        url=database_url,
        target_metadata=Base.metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def update_legacy_revision(connection: Connection) -> None:
    """Распознать базы, созданные до переименования трёх миграций."""
    revisions = {
        "20261203_0001": "b1d9e2c88203",
        "20261214_0002": "deb3a2ad53d0",
        "20261214_0003": "3b80e713073c",
    }
    current = context.get_context().get_current_revision()
    if current in revisions:
        connection.execute(
            text("UPDATE alembic_version SET version_num = :new WHERE version_num = :old"),
            {"old": current, "new": revisions[current]},
        )


def run_with_connection(connection: Connection) -> None:
    context.configure(
        connection=connection,
        target_metadata=Base.metadata,
        render_as_batch=connection.dialect.name == "sqlite",
    )
    # Команды просмотра истории и проверки схемы не меняют базу.
    if context.get_context().opts.get("destination_rev"):
        update_legacy_revision(connection)
    with context.begin_transaction():
        context.run_migrations()


async def run_online() -> None:
    engine = make_engine(database_url)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(run_with_connection)
    finally:
        await engine.dispose()


if context.is_offline_mode():
    run_offline()
else:
    asyncio.run(run_online())
