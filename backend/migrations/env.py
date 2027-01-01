import asyncio

from alembic import context
from sqlalchemy import Connection
from sqlalchemy.pool import NullPool

from app.config import DatabaseSettings
from app.database import create_database_engine, database_url
from app.models import Base


def run_migrations(connection: Connection | None = None) -> None:
    context.configure(
        connection=connection,
        url=database_url(DatabaseSettings()) if connection is None else None,
        target_metadata=Base.metadata,
        literal_binds=connection is None,
    )
    with context.begin_transaction():
        context.run_migrations()


async def run_online() -> None:
    engine = create_database_engine(poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            await connection.run_sync(run_migrations)
    finally:
        await engine.dispose()


if context.is_offline_mode():
    run_migrations()
else:
    asyncio.run(run_online())
