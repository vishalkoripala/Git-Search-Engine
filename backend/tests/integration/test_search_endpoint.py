"""Integration tests for the /search endpoint — seeds a few repos under a
unique marker, queries them through the real HTTP interface, and cleans
up afterward. Scoping every query to the marker keeps these tests correct
regardless of how much other data (e.g. from running the ingestion CLI)
is already sitting in the same database.
"""

import uuid

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from app.db.session import async_session_factory
from app.main import app
from app.models import Repository


@pytest_asyncio.fixture
async def seeded_repos():
    marker = uuid.uuid4().hex[:8]
    specs = [
        ("alpha", f"marker-{marker} a distributed search engine", 500, "Python"),
        ("beta", f"marker-{marker} a web framework", 5000, "Python"),
        ("gamma", f"marker-{marker} another distributed search tool", 50, "Go"),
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
async def test_search_matches_full_text(seeded_repos) -> None:
    marker, repos = seeded_repos
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get(
            "/api/v1/search", params={"q": f"marker-{marker} distributed search"}
        )

    assert response.status_code == 200
    full_names = {item["full_name"] for item in response.json()["items"]}
    matching = {r.full_name for r in repos if "distributed" in r.description}
    non_matching = {r.full_name for r in repos if "distributed" not in r.description}

    assert matching.issubset(full_names)
    assert full_names.isdisjoint(non_matching)


@pytest.mark.asyncio
async def test_search_filters_by_language(seeded_repos) -> None:
    marker, repos = seeded_repos
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get(
            "/api/v1/search",
            params={"q": f"marker-{marker}", "sort": "stars", "language": "Go"},
        )

    full_names = {item["full_name"] for item in response.json()["items"]}
    go_repo = next(r for r in repos if r.primary_language == "Go")
    python_repo = next(r for r in repos if r.primary_language == "Python")

    assert go_repo.full_name in full_names
    assert python_repo.full_name not in full_names


@pytest.mark.asyncio
@pytest.mark.parametrize("sort", ["stars", "recency"])
async def test_pagination_covers_all_results_without_duplicates(seeded_repos, sort: str) -> None:
    marker, repos = seeded_repos
    transport = ASGITransport(app=app)
    seen_ids: set[int] = set()
    cursor = None

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        for _ in range(10):  # safety bound against an infinite-loop bug
            params = {"q": f"marker-{marker}", "sort": sort, "page_size": 1}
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
