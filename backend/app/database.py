from collections.abc import AsyncIterator

from sqlalchemy import URL
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase

from app.config import DatabaseSettings


class Base(DeclarativeBase):
    pass


def database_url(settings: DatabaseSettings) -> URL:
    return URL.create(
        drivername="mysql+asyncmy",
        username=settings.mysql_user,
        password=settings.mysql_password.get_secret_value(),
        host=settings.mysql_host,
        port=settings.mysql_port,
        database=settings.mysql_database,
        query={"charset": "utf8mb4"},
    )


def create_database_engine(**options) -> AsyncEngine:
    settings = DatabaseSettings()
    return create_async_engine(
        database_url(settings),
        connect_args={"allow_public_key_retrieval": settings.mysql_allow_public_key_retrieval},
        **options,
    )


engine = create_database_engine(pool_pre_ping=True)
session_factory = async_sessionmaker(engine, expire_on_commit=False)


async def get_async_session() -> AsyncIterator[AsyncSession]:
    async with session_factory() as session:
        yield session
