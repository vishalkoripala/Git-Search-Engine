"""FileChunk is the retrieval unit for semantic search and RAG — chunked,
not whole-file, so a RAG answer can cite the 40 lines that actually
matter instead of "somewhere in this file." repository_id is denormalized
onto every chunk (rather than requiring a join through repo_files) so a
filtered vector search — "semantic search, but only Python repos" — can
push the filter into the same index scan.
"""

from pgvector.sqlalchemy import Vector
from sqlalchemy import BigInteger, ForeignKey, Integer, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base

EMBEDDING_DIMENSIONS = 1024  # matches voyage-code-3's default output size


class FileChunk(Base):
    __tablename__ = "file_chunks"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    repo_file_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("repo_files.id", ondelete="CASCADE"), nullable=False
    )
    repository_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("repositories.id", ondelete="CASCADE"), nullable=False
    )
    chunk_index: Mapped[int] = mapped_column(Integer, nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    # An approximation (len(content) // 4), not an exact tokenizer count —
    # exact counts would need either an API round-trip or a tokenizer
    # library matched to Voyage's own, neither of which is worth it just
    # for an informational column.
    token_count: Mapped[int] = mapped_column(Integer, nullable=False)
    embedding: Mapped[list[float] | None] = mapped_column(Vector(EMBEDDING_DIMENSIONS))

    __table_args__ = (UniqueConstraint("repo_file_id", "chunk_index"),)
