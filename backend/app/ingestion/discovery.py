"""Splits GitHub repo discovery into star-count buckets to work around the
Search API's 1,000-results-per-query cap. A single "language:python" query
would silently truncate at the top 1,000 most-starred Python repos; running
many narrower queries across star ranges and merging them gets past that.
"""

import structlog

from app.ingestion.github_client import GitHubClient, GitHubRateLimitError

logger = structlog.get_logger(__name__)

# Chosen so no single bucket is likely to hit 1,000 repos even for a
# popular language. If a bucket turns out denser than expected, narrow it
# further rather than raising GitHubClient's max_results past 1,000 — that
# cap is GitHub's, not ours, and can't be raised.
STAR_BUCKETS: list[tuple[int, int | None]] = [
    (10000, None),
    (5000, 9999),
    (2000, 4999),
    (1000, 1999),
    (500, 999),
    (200, 499),
    (100, 199),
    (50, 99),
]


def _bucket_query(base_query: str, min_stars: int, max_stars: int | None) -> str:
    if max_stars is None:
        return f"{base_query} stars:>={min_stars}"
    return f"{base_query} stars:{min_stars}..{max_stars}"


async def discover_repositories(
    client: GitHubClient, base_query: str, limit: int | None = None
) -> list[dict]:
    """Runs `base_query` (e.g. "language:python") across all star buckets
    and returns the merged, deduplicated results, capped at `limit` total
    repos if given. A single bucket failing (network blip, etc.) is
    logged and skipped rather than aborting the whole discovery run."""
    seen_ids: set[int] = set()
    results: list[dict] = []

    for min_stars, max_stars in STAR_BUCKETS:
        if limit is not None and len(results) >= limit:
            break

        query = _bucket_query(base_query, min_stars, max_stars)
        try:
            batch = await client.search_all_pages(query)
        except GitHubRateLimitError:
            raise
        except Exception:
            logger.exception("bucket_discovery_failed", query=query)
            continue

        for repo in batch:
            if repo["id"] not in seen_ids:
                seen_ids.add(repo["id"])
                results.append(repo)

    return results[:limit] if limit else results
