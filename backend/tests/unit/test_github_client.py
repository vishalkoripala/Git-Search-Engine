"""Unit tests for GitHub API pacing and rate-limit handling."""

import asyncio
import hashlib
from unittest.mock import AsyncMock

import httpx
import pytest

from app.ingestion.github_client import GitHubClient, GitHubRateLimitError


@pytest.mark.asyncio
async def test_search_pacing_is_shared_between_client_instances(monkeypatch) -> None:
    redis_eval = AsyncMock(return_value=250)
    sleep = AsyncMock()
    monkeypatch.setattr("app.ingestion.github_client.redis_client.eval", redis_eval)
    monkeypatch.setattr(asyncio, "sleep", sleep)

    clients = [GitHubClient(token="private-test-token") for _ in range(2)]
    try:
        for client in clients:
            await client._throttle_search()
    finally:
        for client in clients:
            await client.aclose()

    expected_key = "github-search-slot:" + hashlib.sha256(
        b"private-test-token"
    ).hexdigest()
    assert [call.args[2] for call in redis_eval.await_args_list] == [
        expected_key,
        expected_key,
    ]
    assert [call.args[3] for call in redis_eval.await_args_list] == [2000, 2000]
    assert [call.args[0] for call in sleep.await_args_list] == [0.25, 0.25]


@pytest.mark.asyncio
async def test_search_rate_limit_raises_a_rounded_retry_delay(monkeypatch) -> None:
    monkeypatch.setattr(
        "app.ingestion.github_client.redis_client.eval", AsyncMock(return_value=0)
    )
    client = GitHubClient(token="private-test-token")
    response = httpx.Response(
        429,
        headers={"Retry-After": "2.2"},
        json={"message": "API rate limit exceeded"},
        request=httpx.Request("GET", "https://api.github.com/search/repositories"),
    )
    monkeypatch.setattr(client._client, "get", AsyncMock(return_value=response))

    try:
        with pytest.raises(GitHubRateLimitError) as raised:
            await client.search_repositories_page("python")
    finally:
        await client.aclose()

    assert raised.value.retry_after == 3
