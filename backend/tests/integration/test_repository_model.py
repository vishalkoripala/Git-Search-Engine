"""Verifies the Repository model round-trips through Postgres correctly,
including the database-generated `search_vector` column.

Requires a real, migrated Postgres — run `alembic upgrade head` first (the
CI workflow and the local Docker instructions both do this automatically).
"""

import uuid

import pytest
from sqlalchemy import func, select

from app.db.session import async_session_factory
from app.models import Repository


@pytest.mark.asyncio
async def test_repository_search_vector_is_generated_by_postgres() -> None:
    full_name = f"test-org/test-repo-{uuid.uuid4().hex[:8]}"

    async with async_session_factory() as session:
        repo = Repository(
            github_id=uuid.uuid4().int % 1_000_000_000,
            full_name=full_name,
            owner="test-org",
            name="test-repo",
            description="a repository about distributed search engines",
        )
        session.add(repo)
        await session.commit()
        await session.refresh(repo)

        try:
            assert repo.id is not None
            # We never set search_vector ourselves — this being populated
            # proves Postgres computed it via GENERATED ALWAYS AS.
            assert repo.search_vector is not None

            stmt = select(Repository).where(
                Repository.search_vector.op("@@")(
                    func.websearch_to_tsquery("english", "distributed search")
                )
            )
            found = (await session.execute(stmt)).scalar_one()
            assert found.full_name == full_name
        finally:
            await session.delete(repo)
            await session.commit()
