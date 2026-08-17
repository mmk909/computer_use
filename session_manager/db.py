"""Async Postgres engine, session factory and database bootstrap for session_manager."""

from collections.abc import AsyncIterator

import asyncpg
from sqlalchemy.engine import URL
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from config.config import db_config
from config.logger import logger
from models import Base


def _build_async_url(database: str) -> URL:
    return URL.create(
        drivername=f"{db_config.SQL_TYPE}+{db_config.SQL_ASYNC_DRIVER}",
        username=db_config.SQL_USER,
        password=db_config.SQL_PASSWORD,
        host=db_config.SQL_HOST,
        port=db_config.SQL_PORT,
        database=database,
    )


engine: AsyncEngine = create_async_engine(_build_async_url(db_config.SQL_DB_NAME))
session_factory = async_sessionmaker(engine, expire_on_commit=False)


async def get_session() -> AsyncIterator[AsyncSession]:
    async with session_factory() as session:
        yield session


async def _ensure_database() -> None:
    """Create the target database if it does not exist yet."""
    conn = await asyncpg.connect(
        user=db_config.SQL_USER,
        password=db_config.SQL_PASSWORD,
        host=db_config.SQL_HOST,
        port=db_config.SQL_PORT,
        database=db_config.SQL_DEFAULT_DB,
    )
    try:
        exists = await conn.fetchval(
            "SELECT 1 FROM pg_database WHERE datname = $1", db_config.SQL_DB_NAME
        )
        if not exists:
            await conn.execute(f'CREATE DATABASE "{db_config.SQL_DB_NAME}"')
    finally:
        await conn.close()


async def init_db() -> None:
    """Bootstrap the database (create database + tables). Safe to call repeatedly."""
    try:
        await _ensure_database()
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
    except Exception as e:  # noqa: BLE001
        logger.warning(f"init_db skipped: {e}")