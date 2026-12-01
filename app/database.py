import asyncio
import os
from collections.abc import AsyncIterator

from sqlalchemy import URL
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    pass


def database_url() -> URL:
    return URL.create(
        drivername="postgresql+asyncpg",
        username=os.getenv("POSTGRES_USER", "cinema"),
        password=os.getenv("POSTGRES_PASSWORD", "cinema-local"),
        host=os.getenv("POSTGRES_HOST", "127.0.0.1"),
        port=int(os.getenv("POSTGRES_PORT", "15432")),
        database=os.getenv("POSTGRES_DB", "online_cinema"),
    )


engine = create_async_engine(
    database_url(),
    connect_args={"timeout": 3},
    pool_pre_ping=True,
    pool_timeout=3,
)
session_factory = async_sessionmaker(engine, expire_on_commit=False)


async def get_session() -> AsyncIterator[AsyncSession]:
    async with session_factory() as session:
        yield session


async def database_is_ready() -> bool:
    try:
        async with engine.connect() as connection:
            await asyncio.wait_for(connection.exec_driver_sql("SELECT 1"), timeout=3)
    except (OSError, asyncio.TimeoutError, SQLAlchemyError):
        return False
    return True
