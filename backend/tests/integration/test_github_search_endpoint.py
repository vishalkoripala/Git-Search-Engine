"""Tests for live GitHub repository discovery."""

import uuid

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from app.core.pagination import InvalidCursorError, encode_cache_cursor
from app.db.session import async_session_factory
from app.ingestion.github_client import GitHubRateLimitError
from app.main import app
from app.models import Repository
from app.services.github_search_service import (
    decode_github_search_page,
    github_search_cursor_key,
)


@pytest_asyncio.fixture
async def indexed_repository():
    github_id = uuid.uuid4().int % 2_000_000_000
    async with async_session_factory() as session:
        repository = Repository(
            github_id=github_id,
            full_name=f"repo-atlas-test-{uuid.uuid4().hex[:8]}/indexed",
            owner="repo-atlas-test",
            name="indexed",
            description="Already indexed",
            stars=10,
            primary_language="Python",
        )
        session.add(repository)
        await session.commit()
        await session.refresh(repository)
        yield repository
        await session.delete(repository)
        await session.commit()


@pytest.mark.asyncio
async def test_live_search_builds_github_query_maps_indexed_results_and_pages(
    indexed_repository, monkeypatch
) -> None:
    external_id = (indexed_repository.github_id + 1) % 2_000_000_000

    class FakeGitHubClient:
        calls = []

        async def search_repositories_page(
            self, query, page, per_page, sort=None, *, raise_on_rate_limit=False
        ):
            self.calls.append((query, page, per_page, sort, raise_on_rate_limit))
            if page == 1:
                return ([{
                    "id": indexed_repository.github_id,
                    "full_name": indexed_repository.full_name,
                    "description": "Already indexed",
                    "language": "Python",
                    "topics": ["web"],
                    "license": {"spdx_id": "MIT"},
                    "stargazers_count": 10,
                    "forks_count": 2,
                    "archived": False,
                    "pushed_at": None,
                }], 42)
            return ([{
                "id": external_id,
                "full_name": "example/not-indexed",
                "description": "Discovered live",
                "language": "Python",
                "topics": [],
                "license": None,
                "stargazers_count": 20,
                "forks_count": 3,
                "archived": False,
                "pushed_at": None,
            }], 42)

        async def aclose(self):
            pass

    monkeypatch.setattr(
        "app.api.v1.routes.search.GitHubClient", FakeGitHubClient
    )
    params = {
        "q": "architecture",
        "language": "Python",
        "min_stars": 5,
        "license": "MIT",
        "topic": "web",
        "sort": "stars",
        "page_size": 1,
    }
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        first = await client.get("/api/v1/github-search", params=params)
        cursor = first.json()["next_cursor"]
        second = await client.get(
            "/api/v1/github-search", params={**params, "cursor": cursor}
        )

    assert first.status_code == second.status_code == 200
    first_body = first.json()
    second_body = second.json()
    assert first_body["source"] == "github"
    assert first_body["total_count"] == 42
    assert first_body["items"][0]["id"] == indexed_repository.id
    assert first_body["items"][0]["is_indexed"] is True
    assert second_body["items"][0]["id"] == external_id
    assert second_body["items"][0]["is_indexed"] is False
    expected_query = "architecture language:Python stars:>=5 license:MIT topic:web archived:false"
    assert FakeGitHubClient.calls == [
        (expected_query, 1, 1, "stars", True),
        (expected_query, 2, 1, "stars", True),
    ]


@pytest.mark.asyncio
async def test_live_search_rejects_cursor_from_a_different_query(
    indexed_repository, monkeypatch
) -> None:
    class UnusedGitHubClient:
        async def search_repositories_page(self, *args, **kwargs):
            return [], 2

        async def aclose(self):
            pass

    monkeypatch.setattr(
        "app.api.v1.routes.search.GitHubClient", UnusedGitHubClient
    )
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        first = await client.get(
            "/api/v1/github-search", params={"q": "first", "page_size": 1}
        )
        cursor = first.json()["next_cursor"]
        changed = await client.get(
            "/api/v1/github-search",
            params={"q": "second", "page_size": 1, "cursor": cursor},
        )

    assert changed.status_code == 400


@pytest.mark.asyncio
async def test_live_search_reports_github_rate_limit(monkeypatch) -> None:
    class LimitedGitHubClient:
        async def search_repositories_page(self, *args, **kwargs):
            raise GitHubRateLimitError(30)

        async def aclose(self):
            pass

    monkeypatch.setattr(
        "app.api.v1.routes.search.GitHubClient", LimitedGitHubClient
    )
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/api/v1/github-search", params={"q": "python"})

    assert response.status_code == 429
    assert response.headers["Retry-After"] == "30"
    assert "rate limit" in response.json()["detail"].lower()


def test_github_search_cursor_covers_the_full_github_result_limit() -> None:
    key = github_search_cursor_key("query", "relevance", 20)
    last_supported_page = encode_cache_cursor(
        sort="github", cache_key=key, offset=50
    )
    beyond_supported_page = encode_cache_cursor(
        sort="github", cache_key=key, offset=51
    )

    assert decode_github_search_page(last_supported_page, key, 20) == 50
    with pytest.raises(InvalidCursorError):
        decode_github_search_page(beyond_supported_page, key, 20)
