"""Unit tests for the embedding client's batching, ordering, and
rate-limit-retry logic, using httpx's built-in MockTransport — no real
Voyage API calls or credentials needed.
"""

import json

import httpx
import pytest

from app.embeddings.client import EmbeddingClient


@pytest.mark.asyncio
async def test_embed_documents_preserves_input_order_regardless_of_response_order() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        texts = body["input"]
        # Return embeddings in REVERSED order to prove the client sorts
        # by "index" rather than trusting the response's row order.
        data = [
            {"embedding": [float(len(t))], "index": i}
            for i, t in reversed(list(enumerate(texts)))
        ]
        return httpx.Response(
            200, json={"data": data, "model": body["model"], "usage": {"total_tokens": 1}}
        )

    mock_client = httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://test")
    client = EmbeddingClient(client=mock_client)

    try:
        embeddings = await client.embed_documents(["a", "bb", "ccc"])
        assert embeddings == [[1.0], [2.0], [3.0]]
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_embed_query_uses_query_input_type() -> None:
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        captured["input_type"] = body["input_type"]
        return httpx.Response(
            200,
            json={
                "data": [{"embedding": [0.1, 0.2], "index": 0}],
                "model": body["model"],
                "usage": {"total_tokens": 1},
            },
        )

    mock_client = httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://test")
    client = EmbeddingClient(client=mock_client)

    try:
        result = await client.embed_query("search text")
        assert captured["input_type"] == "query"
        assert result == [0.1, 0.2]
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_retries_on_429_then_succeeds() -> None:
    attempts = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        attempts["count"] += 1
        if attempts["count"] == 1:
            return httpx.Response(429, headers={"Retry-After": "0"}, json={"detail": "slow down"})
        body = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "data": [{"embedding": [1.0], "index": 0}],
                "model": body["model"],
                "usage": {"total_tokens": 1},
            },
        )

    mock_client = httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://test")
    client = EmbeddingClient(client=mock_client)

    try:
        embeddings = await client.embed_documents(["one"])
        assert embeddings == [[1.0]]
        assert attempts["count"] == 2
    finally:
        await client.aclose()
