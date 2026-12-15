"""Integration tests for relevance-mode search caching — pagination
across the cached candidate list, and graceful rebuilding when a cursor
outlives the cache's TTL.
"""

import uuid

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from app.core.cache import redis_client
from app.db.session import async_session_factory
from app.main import app
from app.models import Repository


@pytest_asyncio.fixture
async def seeded_repos():
    marker = uuid.uuid4().hex[:8]
    specs = [
        (f"cache-a-{marker}", f"marker{marker} caching test alpha", 10, "Python"),
        (f"cache-b-{marker}", f"marker{marker} caching test beta", 20, "Python"),
        (f"cache-c-{marker}", f"marker{marker} caching test gamma", 30, "Python"),
    ]

    async with async_session_factory() as session:
        created = []
        for name, description, stars, language in specs:
            repo = Repository(
                github_id=uuid.uuid4().int % 1_000_000_000,
                full_name=f"test-{marker}/{name}",
                owner=f"test-{marker}",
                name=name,
                description=description,
                stars=stars,
                primary_language=language,
            )
            session.add(repo)
            created.append(repo)
        await session.commit()
        for repo in created:
            await session.refresh(repo)

        yield marker, created

        for repo in created:
            await session.delete(repo)
        await session.commit()


@pytest.mark.asyncio
async def test_relevance_pagination_covers_all_results_via_cache(seeded_repos) -> None:
    marker, repos = seeded_repos
    transport = ASGITransport(app=app)
    seen_ids: set[int] = set()
    cursor = None

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        for _ in range(10):  # safety bound against an infinite-loop bug
            params = {"q": f"marker{marker}", "page_size": 1}
            if cursor:
                params["cursor"] = cursor
            response = await client.get("/api/v1/search", params=params)
            body = response.json()

            for item in body["items"]:
                assert item["id"] not in seen_ids
                seen_ids.add(item["id"])

            cursor = body["next_cursor"]
            if not cursor:
                break

    assert seen_ids == {r.id for r in repos}


@pytest.mark.asyncio
async def test_expired_cache_rebuilds_instead_of_erroring(seeded_repos) -> None:
    marker, _repos = seeded_repos
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        first = await client.get(
            "/api/v1/search", params={"q": f"marker{marker}", "page_size": 1}
        )
        cursor = first.json()["next_cursor"]
        assert cursor is not None

        # Simulate the cache expiring between pages — the next request
        # should transparently rebuild rather than 400ing on a dead
        # cursor.
        async for key in redis_client.scan_iter("search:relevance:*"):
            await redis_client.delete(key)

        second = await client.get(
            "/api/v1/search",
            params={"q": f"marker{marker}", "page_size": 1, "cursor": cursor},
        )

    assert second.status_code == 200
    assert second.json()["items"]  # rebuilt, not an error
