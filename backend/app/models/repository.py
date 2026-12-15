"""Repository and RepoFile ORM models.

Schema and indexing decisions live in the Alembic migration
(alembic/versions/0001_initial_schema.py) as raw SQL, not here — that file
is the single source of truth for the generated tsvector columns, GIN
indexes, and the composite indexes pagination relies on. Raw SQL was
chosen over SQLAlchemy's DDL abstraction specifically so those Postgres-
specific features are expressed exactly, with no autogenerate guesswork.
These models exist purely for querying via the ORM.
"""

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    Computed,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, TSVECTOR
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base


class Repository(Base):
    __tablename__ = "repositories"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    github_id: Mapped[int] = mapped_column(BigInteger, unique=True, nullable=False)
    full_name: Mapped[str] = mapped_column(String, unique=True, nullable=False)
    owner: Mapped[str] = mapped_column(String, nullable=False)
    name: Mapped[str] = mapped_column(String, nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    primary_language: Mapped[str | None] = mapped_column(String)
    languages: Mapped[dict] = mapped_column(JSONB, default=dict)
    topics: Mapped[list[str]] = mapped_column(ARRAY(String), default=list)
    license_spdx: Mapped[str | None] = mapped_column(String)
    stars: Mapped[int] = mapped_column(Integer, default=0)
    forks: Mapped[int] = mapped_column(Integer, default=0)
    open_issues: Mapped[int] = mapped_column(Integer, default=0)
    is_fork: Mapped[bool] = mapped_column(Boolean, default=False)
    is_archived: Mapped[bool] = mapped_column(Boolean, default=False)
    default_branch: Mapped[str] = mapped_column(String, default="main")
    repo_created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    repo_pushed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    popularity_score: Mapped[float] = mapped_column(Float, default=0.0)
    fetched_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    search_vector: Mapped[str | None] = mapped_column(
        TSVECTOR, nullable=False, server_default=text("''::tsvector")
    )

    files: Mapped[list["RepoFile"]] = relationship(
        back_populates="repository", cascade="all, delete-orphan"
    )


class RepoFile(Base):
    __tablename__ = "repo_files"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    repository_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("repositories.id", ondelete="CASCADE"), nullable=False
    )
    path: Mapped[str] = mapped_column(String, nullable=False)
    extension: Mapped[str | None] = mapped_column(String)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    detected_lang: Mapped[str | None] = mapped_column(String)
    is_readme: Mapped[bool] = mapped_column(Boolean, default=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    content_hash: Mapped[str] = mapped_column(String, nullable=False)
    fetched_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    search_vector: Mapped[str | None] = mapped_column(
        TSVECTOR, Computed("to_tsvector('english', coalesce(content, ''))", persisted=True)
    )

    repository: Mapped["Repository"] = relationship(back_populates="files")

    __table_args__ = (UniqueConstraint("repository_id", "path"),)
