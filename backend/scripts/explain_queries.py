"""Runs EXPLAIN (ANALYZE, BUFFERS) against the app's actual, representative
queries and prints a readable summary of each plan — real numbers from
your real database, not anything fabricated here. This is the tool, not
the result: the result depends entirely on what you've ingested.

    cd backend
    python -m scripts.explain_queries

Run this against a database that's been migrated and, ideally, has a
meaningful amount of data — an empty or near-empty table doesn't
exercise the indexes this project is built around, and Postgres
correctly choosing a sequential scan over an index on a tiny table isn't
a bug, it's the planner making the right call at that scale.
"""

import asyncio
import json

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import async_session_factory

# Each query mirrors what the app actually runs — see search_service.py,
# autocomplete_service.py, and facets_service.py for the SQLAlchemy this
# was derived from.
QUERIES = {
    "relevance search (candidate-set build, Phase 5's cache-miss path)": """
        SELECT id, ts_rank_cd(search_vector, websearch_to_tsquery('english', 'web framework'), 32)
               + LEAST(LN(stars + 1) * 0.05, 0.5) AS score
        FROM repositories
        WHERE search_vector @@ websearch_to_tsquery('english', 'web framework')
          AND NOT is_archived
        ORDER BY score DESC
        LIMIT 500
    """,
    "stars-sorted keyset page": """
        SELECT * FROM repositories
        WHERE NOT is_archived
        ORDER BY stars DESC, id DESC
        LIMIT 21
    """,
    "autocomplete prefix + fuzzy": """
        SELECT *, similarity(name, 'reac') AS sim
        FROM repositories
        WHERE (name ILIKE 'reac%' OR name % 'reac') AND NOT is_archived
        ORDER BY sim DESC, stars DESC
        LIMIT 10
    """,
    "language facet count": """
        SELECT primary_language, count(*)
        FROM repositories
        WHERE NOT is_archived AND primary_language IS NOT NULL
        GROUP BY primary_language
        ORDER BY count(*) DESC
        LIMIT 15
    """,
}


def _summarize_plan(plan: dict, depth: int = 0) -> list[str]:
    lines = []
    node_type = plan.get("Node Type", "?")
    rel = f" on {plan['Relation Name']}" if "Relation Name" in plan else ""
    idx = f" using {plan['Index Name']}" if "Index Name" in plan else ""
    actual_time = plan.get("Actual Total Time")
    rows = plan.get("Actual Rows")
    time_str = f" ({actual_time:.3f}ms, {rows} rows)" if actual_time is not None else ""
    lines.append("  " * depth + f"-> {node_type}{rel}{idx}{time_str}")
    for child in plan.get("Plans", []):
        lines.extend(_summarize_plan(child, depth + 1))
    return lines


async def _check_data_volume(session: AsyncSession) -> None:
    count = (await session.execute(text("SELECT count(*) FROM repositories"))).scalar_one()
    print(f"repositories table has {count:,} rows.\n")
    if count < 1000:
        print(
            "Note: with this few rows, Postgres may correctly choose a "
            "sequential scan over an index for some of these queries — "
            "that's the planner making the right call at this scale, not "
            "a sign anything's wrong. Ingest more repos (see the README's "
            "ingestion section) for numbers that reflect real index usage "
            "at the scale this project is meant to demonstrate.\n"
        )


async def run() -> None:
    async with async_session_factory() as session:
        await _check_data_volume(session)

        for label, query in QUERIES.items():
            print(f"{'=' * 70}\n{label}\n{'=' * 70}")
            try:
                result = await session.execute(
                    text(f"EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) {query}")
                )
                raw = result.scalar_one()
                plan_json = json.loads(raw) if isinstance(raw, str) else raw
                plan = plan_json[0]["Plan"]
                for line in _summarize_plan(plan):
                    print(line)
                total_time = plan_json[0].get("Execution Time")
                if total_time is not None:
                    print(f"\nTotal execution time: {total_time:.3f}ms")
            except Exception as exc:
                print(f"  (skipped — {exc})")
            print()


if __name__ == "__main__":
    asyncio.run(run())
