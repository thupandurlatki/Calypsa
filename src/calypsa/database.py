"""Async SQLAlchemy engine and session lifecycle."""
from __future__ import annotations
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

class Database:
    """Owns one process-wide async engine and its session factory."""
    def __init__(self, url: str, *, pool_size: int = 5, max_overflow: int = 10, pool_timeout: int = 30) -> None:
        self.engine = create_async_engine(
            url, pool_pre_ping=True, pool_size=pool_size,
            max_overflow=max_overflow, pool_timeout=pool_timeout, pool_recycle=1800,
        )
        self.sessions = async_sessionmaker(
            self.engine, class_=AsyncSession, expire_on_commit=False, autoflush=False,
        )

    async def check_connection(self) -> None:
        async with self.engine.connect() as connection:
            await connection.execute(text("SELECT 1"))

    @asynccontextmanager
    async def session(self) -> AsyncIterator[AsyncSession]:
        """Provide a session context; callers explicitly manage transactions."""
        async with self.sessions() as session:
            yield session

    async def dispose(self) -> None:
        await self.engine.dispose()
