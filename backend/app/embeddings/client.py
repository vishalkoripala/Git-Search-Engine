"""Async client for Voyage AI's embeddings API.

Uses input_type="document" for content being indexed and input_type=
"query" for search-time query text — Voyage's models are trained on this
asymmetry, and using the wrong one measurably hurts retrieval quality.
Batches multiple texts per request rather than one request per chunk, and
backs off on 429s: Voyage's free tier is rate-limited per minute, not
just by a monthly token cap, so a backfill of any real size will hit it.
"""

import asyncio

import httpx

from app.core.config import get_settings

VOYAGE_API_BASE = "https://api.voyageai.com/v1"
BATCH_SIZE = 64
MAX_RATE_LIMIT_RETRIES = 5


class EmbeddingClient:
    def __init__(self, client: httpx.AsyncClient | None = None) -> None:
        settings = get_settings()
        self._model = settings.embedding_model
        self._client = client or httpx.AsyncClient(
            base_url=VOYAGE_API_BASE,
            headers={"Authorization": f"Bearer {settings.voyage_api_key}"},
            timeout=60,
        )

    async def _embed_batch(self, texts: list[str], input_type: str) -> list[list[float]]:
        for attempt in range(MAX_RATE_LIMIT_RETRIES + 1):
            response = await self._client.post(
                "/embeddings",
                json={"input": texts, "model": self._model, "input_type": input_type},
            )
            if response.status_code != 429:
                response.raise_for_status()
                break
            if attempt == MAX_RATE_LIMIT_RETRIES:
                response.raise_for_status()
            try:
                retry_after = max(float(response.headers.get("Retry-After", 5)), 0)
            except ValueError:
                retry_after = 5
            await asyncio.sleep(retry_after)
        data = response.json()["data"]
        # The API tags each embedding with the index of its input — sort
        # by it explicitly rather than trusting response row order to
        # match request order.
        ordered = sorted(data, key=lambda d: d["index"])
        return [d["embedding"] for d in ordered]

    async def embed_documents(self, texts: list[str]) -> list[list[float]]:
        """Embeds content being indexed — chunks of file content."""
        results: list[list[float]] = []
        for i in range(0, len(texts), BATCH_SIZE):
            batch = texts[i : i + BATCH_SIZE]
            results.extend(await self._embed_batch(batch, input_type="document"))
        return results

    async def embed_query(self, text: str) -> list[float]:
        """Embeds a search query — asymmetric from embed_documents on
        purpose, see the module docstring."""
        embeddings = await self._embed_batch([text], input_type="query")
        return embeddings[0]

    async def aclose(self) -> None:
        await self._client.aclose()
