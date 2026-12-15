"""Baseline latency benchmark for /search.

Run manually — this measures performance, not correctness, so it's
deliberately not part of the pytest suite:

    cd backend
    python -m tests.benchmarks.search_benchmark

Fires a fixed set of representative queries at /search with bounded
concurrency, measures wall-clock latency per request, and reports
p50/p95/p99. Results are also saved as timestamped JSON in
tests/benchmarks/results/ so later phases — Redis caching in Phase 5, the
OpenSearch migration in Phase 9 — can be benchmarked identically and
compared against this baseline instead of a vague memory of "it used to
feel slower."

Run this AFTER ingesting a meaningful number of repos (see the README's
ingestion section). Against an empty or near-empty database every query
returns instantly, which measures nothing about real search performance.
"""

import asyncio
import json
import statistics
import time
from datetime import UTC, datetime
from pathlib import Path

import httpx

BASE_URL = "http://localhost:8000/api/v1"
CONCURRENCY = 10
REQUESTS_PER_QUERY = 20

QUERIES = [
    {"q": "web framework"},
    {"q": "machine learning"},
    {"sort": "stars", "language": "Python"},
    {"q": "cli tool", "sort": "relevance"},
    {"sort": "recency", "min_stars": 100},
]

RESULTS_DIR = Path(__file__).parent / "results"


async def _timed_request(
    client: httpx.AsyncClient, params: dict, semaphore: asyncio.Semaphore
) -> float:
    async with semaphore:
        start = time.perf_counter()
        response = await client.get("/search", params=params)
        response.raise_for_status()
        return (time.perf_counter() - start) * 1000  # ms


def _percentile(values: list[float], pct: float) -> float:
    ordered = sorted(values)
    index = min(int(len(ordered) * pct), len(ordered) - 1)
    return ordered[index]


async def run_benchmark() -> dict:
    semaphore = asyncio.Semaphore(CONCURRENCY)
    all_latencies: list[float] = []
    per_query: dict[str, list[float]] = {}

    async with httpx.AsyncClient(base_url=BASE_URL, timeout=30) as client:
        for query in QUERIES:
            label = json.dumps(query)
            tasks = [_timed_request(client, query, semaphore) for _ in range(REQUESTS_PER_QUERY)]
            latencies = await asyncio.gather(*tasks)
            per_query[label] = list(latencies)
            all_latencies.extend(latencies)

    return {
        "timestamp": datetime.now(UTC).isoformat(),
        "concurrency": CONCURRENCY,
        "requests_per_query": REQUESTS_PER_QUERY,
        "total_requests": len(all_latencies),
        "latency_ms": {
            "mean": round(statistics.mean(all_latencies), 2),
            "p50": round(_percentile(all_latencies, 0.50), 2),
            "p95": round(_percentile(all_latencies, 0.95), 2),
            "p99": round(_percentile(all_latencies, 0.99), 2),
            "max": round(max(all_latencies), 2),
        },
        "per_query_p95_ms": {
            label: round(_percentile(vals, 0.95), 2) for label, vals in per_query.items()
        },
    }


def _print_report(report: dict) -> None:
    print(f"\n{'=' * 60}")
    print(
        f"Search benchmark — {report['total_requests']} requests, "
        f"concurrency={report['concurrency']}"
    )
    print("=" * 60)
    for stat, value in report["latency_ms"].items():
        print(f"  {stat:>6}: {value:>8.2f} ms")
    print("\nPer-query p95:")
    for label, value in report["per_query_p95_ms"].items():
        print(f"  {value:>8.2f} ms  {label}")
    print()


def main() -> None:
    report = asyncio.run(run_benchmark())
    _print_report(report)

    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    filename = RESULTS_DIR / f"{report['timestamp'].replace(':', '-')}.json"
    filename.write_text(json.dumps(report, indent=2))
    print(f"Saved to {filename}")


if __name__ == "__main__":
    main()
