# Repo Atlas

Repo Atlas is a searchable field guide to open-source GitHub projects. It
helps people find a library or tool by describing what they need, compare
projects by language and popularity, and open a repository to explore its
README and indexed files.

The project includes a responsive browser interface, a FastAPI backend,
live GitHub repository search, PostgreSQL full-text search for locally
indexed code, Redis-backed ranking and rate limiting, and a Celery worker
for background ingestion. The browser searches GitHub directly; full
README/file details are available in Repo Atlas only for repositories that
have also been indexed. Live repository search does not search source code
across every public repository. AI-generated answers are not implemented.

## Quickstart

```powershell
Copy-Item .env.example .env
docker compose -f infra/docker-compose.yml up --build -d
docker compose -f infra/docker-compose.yml exec api alembic upgrade head
```

Open the app at **http://localhost:8000**. Check readiness at
http://localhost:8000/api/v1/health/ready; both Postgres and Redis should
report `ok`. The API reference is at http://localhost:8000/docs.

The API container includes the correct Python runtime and dependencies, so
run database migrations there rather than using a host Python environment
that may have incompatible native packages. If you want to run tests or
linters from Windows, create a local development environment separately:

```powershell
Set-Location backend
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
```

Use Python 3.12 or newer for local development. If changing Python versions,
recreate `.venv`; compiled packages such as Greenlet must match the selected
Python version.

The interface searches GitHub live and reports upstream or rate-limit errors
instead of silently substituting local results. The local index is retained
for repository details and the existing full-text/code search API.

## Maintenance API

Repository imports, discovery, import history, and index statistics are
maintenance operations protected by an `ADMIN_API_KEY`; they are not exposed
in the end-user search interface. Generate a secret of at least 32 characters
and put it in `.env` before starting the services:

```powershell
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

Copy the output to `ADMIN_API_KEY` in `.env`, then restart the stack. Send the
key in the `X-Admin-Key` header when calling maintenance endpoints. Without a
configured key, those endpoints fail closed with HTTP 503.

## Product Workflow

Users can search GitHub immediately without importing repositories. Searches
use GitHub's repository Search API (names, descriptions, topics, and README
metadata); they do not search source code across all repositories. A result
that is already indexed locally opens its README and indexed files in Repo
Atlas. Other results link to GitHub. Optional filters include language,
minimum stars, license, topic, and archived status.

The GitHub Search API has a low unauthenticated quota (10 requests/minute);
set `GITHUB_TOKEN` in `.env` to increase the available quota. The app returns
an explicit rate-limit response rather than silently falling back to local
search. For deeper local code search, administrators can ingest repositories
through the protected API. This requires the Celery worker to be running. Its
command is:

```powershell
Set-Location backend
.\.venv\Scripts\celery.exe -A app.workers.celery_app worker --loglevel=info --pool=solo
```

For a single import without a worker, run
`.\.venv\Scripts\python.exe -m app.ingestion.cli --repo owner/name`.
Operational state is available at `GET /api/v1/index-stats` and
`GET /api/v1/ingestion-jobs` (both require the admin key).

Postgres now runs as `pgvector/pgvector:pg16` rather than the plain
`postgres:16-alpine` image used through Phase 5 — same underlying
Postgres 16, just with the pgvector extension compiled in, which
`CREATE EXTENSION vector` (migration 0003) needs. If you have an existing
`postgres_data` volume from an earlier phase, it's compatible — Docker
will just pull the new image and reuse the same data.

## Running tests locally

Requires the migrations to have been applied (above) — several tests
round-trip rows through the real tables.

```bash
cd backend
pytest -v
ruff check .
```

## Searching

The browser uses live GitHub repository search:

```bash
curl "http://localhost:8000/api/v1/github-search?q=web+framework"
curl "http://localhost:8000/api/v1/github-search?language=Python&min_stars=1000&topic=web"
```

The response includes `total_count`, `source: "github"`, and `is_indexed` for
each result. Use the opaque `next_cursor` with the same query and filters to
request the next page. GitHub only exposes up to 1,000 results for one search.
The sort modes are `relevance`, `stars`, and `recency`. A GitHub rate-limit
response is HTTP 429 and includes `Retry-After`.

The existing local-index search remains available separately:

```bash
curl "http://localhost:8000/api/v1/search?q=web+framework"
curl "http://localhost:8000/api/v1/search?sort=stars&language=Python&min_stars=1000"
curl "http://localhost:8000/api/v1/search?q=cli+tool&page_size=5"
# then, using the next_cursor from the response above:
curl "http://localhost:8000/api/v1/search?q=cli+tool&page_size=5&cursor=<next_cursor>"
```

`/api/v1/search` only searches locally indexed repositories. `sort=relevance`
(the default, when `q` is given) ranks by Postgres
full-text match strength blended with a damped popularity signal; `sort=
stars` and `sort=recency` are true keyset-paginated sorts on indexed
columns and work with or without `q`. Filters (`language`, `min_stars`,
`max_stars`, `license`, `topic`, `include_archived`) combine with any sort
mode. Pagination is cursor-based throughout — `next_cursor` in a response
is opaque and gets passed back as `cursor` for the next page; there's no
`?page=3` style offset paging, since that degrades badly at scale (see
the architecture notes on why). `sort=relevance`'s cursor works
differently under the hood from `stars`/`recency`'s: the first page for a
given query+filters computes up to 500 candidates, ranks them, and caches
that ranked list in Redis for 5 minutes; every later page for that exact
search just slices into the cache instead of re-ranking. A cursor that
outlives the cache (a link someone comes back to after 10 minutes)
rebuilds transparently rather than erroring — you'll just land back on a
freshly ranked page 1 instead of resuming mid-list, which is the accepted
tradeoff of not caching forever.

## Typeahead and facets

These endpoints belong to the local-index search API and are not used by the
live GitHub search page:

```bash
curl "http://localhost:8000/api/v1/autocomplete?q=flas"
curl "http://localhost:8000/api/v1/facets?q=web+framework"
curl "http://localhost:8000/api/v1/facets?q=web+framework&language=Python"
```

Autocomplete is trigram-accelerated (the GIN index on `repositories.name`
from migration 0001): it prefix-matches first, falling back to fuzzy
similarity so a typo like `djago` still has a shot at surfacing `django`.
Facets return counts by language and license for the given `q` and
filters — each facet excludes its *own* active filter when counting, so
filtering to `language=Python` doesn't collapse the language facet down
to just "Python" with nothing to switch to; it still shows the other
languages you could pick instead.

## Repository and file detail

```bash
curl "http://localhost:8000/api/v1/repositories/1"
curl "http://localhost:8000/api/v1/repositories/1/files?page_size=10"
curl "http://localhost:8000/api/v1/repositories/1/files/1"
```

The repository endpoint includes the README's content and a file count
alongside the metadata; the files endpoint is keyset-paginated
alphabetically by path (ascending — `?cursor=...` from a response's
`next_cursor` fetches the next batch).

## Rate limiting

Every request is limited to 100/minute per client IP (fixed-window,
tracked in Redis), with `X-RateLimit-Limit`/`X-RateLimit-Remaining`
headers on every response so a client can see how close it is. Health
checks are exempt — a load balancer polling `/health/ready` every few
seconds shouldn't compete with real traffic for the same budget.

## Query-plan analysis

```bash
cd backend
python -m scripts.explain_queries
```

Runs `EXPLAIN (ANALYZE, BUFFERS)` against the same query shapes the app
actually issues (the relevance candidate-set build, a stars-sorted
keyset page, autocomplete, a facet count) and prints each plan in a
readable form — real numbers from your real database. This only tells
you something useful once there's a meaningful amount of data ingested;
the script warns you if the table looks too small for the results to be
representative.

## Benchmarking

```bash
cd backend
python -m tests.benchmarks.search_benchmark
```

Fires a fixed set of representative queries at `/search` with bounded
concurrency and reports p50/p95/p99 latency, saving a timestamped JSON
snapshot to `tests/benchmarks/results/` (gitignored — these are local
data points, not something to commit). Run this only after ingesting a
meaningful number of repos; against an empty database it measures
nothing. The same script gets run again, unmodified, after Phase 5's
caching pass and after Phase 9's OpenSearch migration, so those phases
have a real number to improve on rather than a guess.

## Ingesting repositories

`docker compose up` also starts a `worker` service — a Celery worker that
processes ingestion (and, as of Phase 6, embedding backfill) tasks in the
background. Check it's running with
`docker compose -f infra/docker-compose.yml logs -f worker`.

```bash
cd backend
python -m app.ingestion.cli --repo torvalds/linux            # always sequential, one repo
python -m app.ingestion.cli --query "language:python" --limit 200   # enqueues to the worker
python -m app.ingestion.cli --query "language:rust" --limit 50 --sync   # runs here instead, no worker needed
```

By default, `--query` enqueues one Celery task per discovered repo and
returns immediately — the worker processes them in the background (watch
its logs to see progress). `--sync` runs the same work sequentially in
the CLI process itself, useful for quick testing without a worker
running at all. Every ingestion attempt — either path — is recorded in
`ingestion_jobs`, so `SELECT status, count(*) FROM ingestion_jobs GROUP
BY status;` always tells you exactly where a batch stands, and a repo
that failed can simply be re-submitted; the upsert keyed on
(job_type, target) means retrying never duplicates history.

Transient failures (a clone that times out, a momentary DB hiccup) are
retried automatically up to 3 times with exponential backoff — see
`app/workers/tasks.py`.

A `GITHUB_TOKEN` in `.env` is optional but recommended — it triples the
Search API's rate limit (10 → 30 requests/min). `--query` accepts any
GitHub search qualifiers (`language:`, `topic:`, `stars:`, etc.) and
automatically splits the request into star-count buckets behind the
scenes to get past GitHub's 1,000-results-per-query cap. Content is
filtered to an allowlist of source/doc extensions, capped at 200KB per
file, and generated/vendored directories (`node_modules`, `vendor`,
`dist`, ...) are skipped entirely — see `app/ingestion/extractor.py` for
the exact rules.

Ingestion is idempotent at every level: re-ingesting a repo updates its
row (fresh star count, refreshed file content) instead of erroring on the
unique constraint, and re-submitting a job keyed on (job_type, target)
updates its existing `ingestion_jobs` row rather than duplicating history.

## Embedding backfill (Phase 6)

```bash
cd backend
python -m app.embeddings.cli --repo torvalds/linux
python -m app.embeddings.cli --all
```

Chunks every ingested file that doesn't already have chunks (~1500 chars
each, ~200 char overlap, preferring paragraph/block boundaries) and
embeds them via Voyage AI's `voyage-code-3` — a code-specialized
embedding model, since this corpus is source code and docs, not general
prose. Requires `VOYAGE_API_KEY` in `.env`
(https://dashboard.voyageai.com/ — the free tier is generous enough to
embed a portfolio-scale corpus, but is rate-limited per minute, which is
why the client batches requests and backs off on 429s rather than firing
one call per chunk). Like ingestion, this enqueues to Celery by default —
a worker needs to be running to actually process it.

Chunk content is queried with `input_type="document"`; semantic search embeds
query text with `input_type="query"` and uses pgvector cosine distance to
return the strongest matching file excerpt per repository. The browser's
**Code meaning** mode is enabled only when `VOYAGE_API_KEY` is configured and
embedded chunks exist. With a configured key, Celery automatically backfills
embeddings after ingesting a repository. Existing repositories can be
backfilled with the CLI commands above. Capability state is available at
`GET /api/v1/capabilities`; semantic retrieval is available at
`GET /api/v1/semantic-search?q=...`.

## Database migrations

Schema changes live in `backend/alembic/versions/` as plain SQL (not
SQLAlchemy's DDL-generation) — this project is explicitly about
demonstrating Postgres-specific search features (generated `tsvector`
columns, GIN indexes, pgvector's HNSW index), so the migrations show
exactly what's being created rather than going through an abstraction
layer for them.

```bash
cd backend
alembic upgrade head        # apply all pending migrations
alembic downgrade -1        # roll back the most recent one
alembic revision -m "..."   # scaffold a new migration
```

## Project layout

```
git-search-engine/
├── backend/            # FastAPI app
│   ├── app/
│   │   ├── main.py
│   │   ├── static/       # Repo Atlas browser interface (HTML, CSS, JS)
│   │   ├── core/         # config, logging, middleware, pagination, cache, rate limiting
│   │   ├── models/       # SQLAlchemy models (Repository, RepoFile, IngestionJob, FileChunk)
│   │   ├── api/v1/       # routes
│   │   ├── services/     # search, repository/file detail, autocomplete, facets
│   │   ├── ingestion/    # GitHub client, discovery, extractor, pipeline, job tracking, CLI
│   │   ├── embeddings/   # chunker, Voyage client, backfill pipeline, CLI
│   │   └── workers/      # Celery app and tasks
│   ├── alembic/          # migrations
│   ├── scripts/          # EXPLAIN ANALYZE tooling
│   └── tests/
│       ├── unit/         # pure logic, no I/O
│       ├── integration/  # real Postgres/Redis required
│       └── benchmarks/   # latency measurement, not correctness tests
├── infra/                # docker-compose.yml
└── .github/workflows/    # CI
```

AI-generated answers are not implemented. The browser interface is served
directly by FastAPI, so no separate frontend build or development server is
required.
