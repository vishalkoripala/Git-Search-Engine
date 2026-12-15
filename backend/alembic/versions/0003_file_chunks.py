"""Add file_chunks table with pgvector embedding column

Revision ID: 0003
Revises: 0002
Create Date: 2026-09-19

"""

from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")

    op.execute("""
        CREATE TABLE file_chunks (
            id              BIGSERIAL PRIMARY KEY,
            repo_file_id    BIGINT NOT NULL REFERENCES repo_files(id) ON DELETE CASCADE,
            repository_id   BIGINT NOT NULL REFERENCES repositories(id) ON DELETE CASCADE,
            chunk_index     INTEGER NOT NULL,
            content         TEXT NOT NULL,
            token_count     INTEGER NOT NULL,
            embedding       vector(1024),
            UNIQUE (repo_file_id, chunk_index)
        )
    """)

    op.execute("CREATE INDEX idx_file_chunks_repository ON file_chunks (repository_id)")
    op.execute("""
        CREATE INDEX idx_file_chunks_embedding ON file_chunks
        USING hnsw (embedding vector_cosine_ops) WITH (m = 16, ef_construction = 64)
    """)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS file_chunks")
