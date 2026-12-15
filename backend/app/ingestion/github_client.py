"""Thin async client over GitHub's REST and Search APIs.

Handles the two things that matter for bulk discovery:
- The Search API's own rate limit — 30 req/min authenticated, 10 req/min
  unauthenticated — a much stricter, separate bucket from the general
  REST API's 5,000/hour (used by get_repository).
- The Search API's 1,000-results-per-query cap. Working around that (by
  splitting into narrower queries) is discovery.py's job, not this
  client's — this class just executes whatever query it's given.
"""

import asyncio
import hashlib
import math
import time

import httpx
import structlog

from app.core.cache import redis_client
from app.core.config import get_settings

logger = structlog.get_logger(__name__)

GITHUB_API_BASE = "https://api.github.com"
_RESERVE_SEARCH_SLOT = """
local time = redis.call('TIME')
local now = tonumber(time[1]) * 1000 + math.floor(tonumber(time[2]) / 1000)
local next_allowed = tonumber(redis.call('GET', KEYS[1]) or '0')
local slot = math.max(now, next_allowed)
local wait = slot - now
local interval = tonumber(ARGV[1])
redis.call('SET', KEYS[1], slot + interval, 'PX', wait + interval * 2)
return wait
"""


class GitHubRateLimitError(Exception):
    def __init__(self, retry_after: int) -> None:
        self.retry_after = retry_after
        super().__init__(f"GitHub search rate limit reached; retry in {retry_after} seconds")


def _rate_limit_retry_after(response: httpx.Response) -> int:
    retry_after = response.headers.get("Retry-After")
    if retry_after is not None:
        try:
            return max(math.ceil(float(retry_after)), 1)
        except ValueError:
            logger.warning("github_invalid_retry_after", value=retry_after)

    reset_at = response.headers.get("X-RateLimit-Reset")
    try:
        reset_time = float(reset_at) if reset_at is not None else time.time() + 60
    except ValueError:
        logger.warning("github_invalid_rate_limit_reset", value=reset_at)
        reset_time = time.time() + 60
    return max(math.ceil(reset_time - time.time()), 1)


class GitHubClient:
    def __init__(self, token: str | None = None) -> None:
        settings = get_settings()
        self._token = token or settings.github_token
        # Share the pacing slot across API requests and workers using Redis.
        identity = hashlib.sha256(self._token.encode()).hexdigest() if self._token else "public"
        self._search_rate_limit_key = f"github-search-slot:{identity}"
        self._search_interval_ms = 60_000 // (30 if self._token else 10)
        self._client = httpx.AsyncClient(
            base_url=GITHUB_API_BASE,
            headers=self._headers(),
            timeout=30,
            follow_redirects=True,
        )

    def _headers(self) -> dict[str, str]:
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        if self._token:
            headers["Authorization"] = f"Bearer {self._token}"
        return headers

    async def _throttle_search(self) -> None:
        wait_ms = await redis_client.eval(
            _RESERVE_SEARCH_SLOT,
            1,
            self._search_rate_limit_key,
            self._search_interval_ms,
        )
        if wait_ms > 0:
            await asyncio.sleep(wait_ms / 1000)

    async def search_repositories(
        self, query: str, page: int = 1, per_page: int = 100
    ) -> list[dict]:
        """One page of GitHub's repository search. `query` follows GitHub's
        search qualifier syntax, e.g. "language:python stars:500..999"."""
        items, _ = await self.search_repositories_page(
            query, page, per_page, sort="stars"
        )
        return items

    async def search_repositories_page(
        self,
        query: str,
        page: int = 1,
        per_page: int = 100,
        sort: str | None = None,
        *,
        raise_on_rate_limit: bool = True,
    ) -> tuple[list[dict], int]:
        """Return one search page and GitHub's total matching result count."""
        await self._throttle_search()

        params = {
            "q": query,
            "per_page": per_page,
            "page": page,
        }
        if sort:
            params["sort"] = sort
            params["order"] = "desc"
        response = await self._client.get(
            "/search/repositories",
            params=params,
        )

        is_rate_limited = response.status_code in (403, 429) and (
            "rate limit" in response.text.lower()
            or response.headers.get("X-RateLimit-Remaining") == "0"
        )
        if is_rate_limited:
            wait = _rate_limit_retry_after(response)
            logger.warning("github_rate_limited", wait_seconds=wait)
            if raise_on_rate_limit:
                raise GitHubRateLimitError(wait)
            await asyncio.sleep(wait)
            response = await self._client.get(
                "/search/repositories",
                params=params,
            )
            if response.status_code in (403, 429) and (
                "rate limit" in response.text.lower()
                or response.headers.get("X-RateLimit-Remaining") == "0"
            ):
                raise GitHubRateLimitError(_rate_limit_retry_after(response))

        response.raise_for_status()
        payload = response.json()
        return payload["items"], payload["total_count"]

    async def search_all_pages(self, query: str, max_results: int = 1000) -> list[dict]:
        """Pages through a single query up to GitHub's hard 1,000-result
        cap. To discover more than 1,000 repos overall, the caller should
        split into several narrower queries (see discovery.py) rather than
        raising max_results past what a single query can actually return.
        """
        results: list[dict] = []
        page = 1
        while len(results) < max_results:
            per_page = min(100, max_results - len(results))
            batch = await self.search_repositories(query, page=page, per_page=per_page)
            if not batch:
                break
            results.extend(batch)
            page += 1
            if page > 10:  # 10 pages x 100 = GitHub's 1,000-result ceiling
                break
        return results

    async def get_repository(self, full_name: str) -> dict:
        """Fetch one repo's metadata directly (e.g. for --repo mode). Uses
        the core REST API's 5,000 req/hour budget, not the Search API's —
        no throttling needed here."""
        response = await self._client.get(f"/repos/{full_name}")
        response.raise_for_status()
        return response.json()

    async def aclose(self) -> None:
        await self._client.aclose()
