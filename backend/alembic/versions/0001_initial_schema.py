"""Initial schema: repositories and repo_files

Revision ID: 0001
Revises:
Create Date: 2026-09-05

"""

from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")

    op.execute("""
        CREATE TABLE repositories (
            id                BIGSERIAL PRIMARY KEY,
            github_id         BIGINT UNIQUE NOT NULL,
            full_name         TEXT UNIQUE NOT NULL,
            owner             TEXT NOT NULL,
            name              TEXT NOT NULL,
            description       TEXT,
            primary_language  TEXT,
            languages         JSONB DEFAULT '{}',
            topics            TEXT[] DEFAULT '{}',
            license_spdx      TEXT,
            stars             INTEGER NOT NULL DEFAULT 0,
            forks             INTEGER NOT NULL DEFAULT 0,
            open_issues       INTEGER NOT NULL DEFAULT 0,
            is_fork           BOOLEAN NOT NULL DEFAULT FALSE,
            is_archived       BOOLEAN NOT NULL DEFAULT FALSE,
            default_branch    TEXT NOT NULL DEFAULT 'main',
            repo_created_at   TIMESTAMPTZ,
            repo_pushed_at    TIMESTAMPTZ,
            popularity_score  DOUBLE PRECISION NOT NULL DEFAULT 0,
            fetched_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
            search_vector tsvector NOT NULL DEFAULT ''::tsvector
        )
    """)

    op.execute("""
        CREATE FUNCTION update_repository_search_vector() RETURNS trigger AS $$
        BEGIN
            NEW.search_vector :=
                setweight(to_tsvector('english', coalesce(NEW.name, '')), 'A') ||
                setweight(to_tsvector('english', coalesce(NEW.description, '')), 'B') ||
                setweight(to_tsvector('english', array_to_string(NEW.topics, ' ')), 'C');
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql
    """)
    op.execute("""
        CREATE TRIGGER repositories_search_vector_update
        BEFORE INSERT OR UPDATE OF name, description, topics ON repositories
        FOR EACH ROW EXECUTE FUNCTION update_repository_search_vector()
    """)

    op.execute(
        "CREATE INDEX idx_repositories_search_vector ON repositories USING GIN (search_vector)"
    )
    op.execute("CREATE INDEX idx_repositories_stars ON repositories (stars DESC, id DESC)")
    op.execute(
        "CREATE INDEX idx_repositories_pushed ON repositories (repo_pushed_at DESC, id DESC)"
    )
    op.execute(
        "CREATE INDEX idx_repositories_language ON repositories (primary_language) "
        "WHERE NOT is_archived"
    )
    op.execute("CREATE INDEX idx_repositories_topics ON repositories USING GIN (topics)")
    op.execute(
        "CREATE INDEX idx_repositories_name_trgm ON repositories USING GIN (name gin_trgm_ops)"
    )

    op.execute("""
        CREATE TABLE repo_files (
            id              BIGSERIAL PRIMARY KEY,
            repository_id   BIGINT NOT NULL REFERENCES repositories(id) ON DELETE CASCADE,
            path            TEXT NOT NULL,
            extension       TEXT,
            size_bytes      INTEGER NOT NULL,
            detected_lang   TEXT,
            is_readme       BOOLEAN NOT NULL DEFAULT FALSE,
            content         TEXT NOT NULL,
            content_hash    TEXT NOT NULL,
            fetched_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
            search_vector tsvector GENERATED ALWAYS AS (
                to_tsvector('english', coalesce(content, ''))
            ) STORED,
            UNIQUE (repository_id, path)
        )
    """)

    op.execute("CREATE INDEX idx_repo_files_repository ON repo_files (repository_id)")
    op.execute(
        "CREATE INDEX idx_repo_files_search_vector ON repo_files USING GIN (search_vector)"
    )
    op.execute(
        "CREATE INDEX idx_repo_files_readme ON repo_files (repository_id) WHERE is_readme"
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS repo_files")
    op.execute("DROP TABLE IF EXISTS repositories")
    op.execute("DROP FUNCTION IF EXISTS update_repository_search_vector()")
