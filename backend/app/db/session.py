"""Async SQLAlchemy engine and session factory.

One engine per process, with a connection pool sized for a single API
instance. PgBouncer sits in front of this once we're running multiple API
instances — see the scaling plan.
"""

from collections.abc import AsyncGenerator

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.config import get_settings


def _asyncpg_url(database_url: str) -> str:
    """asyncpg needs the postgresql+asyncpg:// prefix; every other consumer
    in this project (Alembic, docker-compose, psql) uses plain
    postgresql://, so the translation happens in this one place."""
    if database_url.startswith("postgresql://"):
        return database_url.replace("postgresql://", "postgresql+asyncpg://", 1)
    return database_url


settings = get_settings()
engine = create_async_engine(
    _asyncpg_url(settings.database_url),
    pool_size=10,
    max_overflow=5,
    pool_pre_ping=True,
)
async_session_factory = async_sessionmaker(engine, expire_on_commit=False)


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    """FastAPI dependency: `session: AsyncSession = Depends(get_db)`."""
    async with async_session_factory() as session:
        yield session
