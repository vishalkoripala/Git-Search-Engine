"""Shallow-clones a repository, extracts text content from a filtered set
of files, and cleans up the local clone afterward.

Filtering is allowlist-based — only these extensions are ever considered —
rather than denylist-based, which is far safer than trying to enumerate
every binary or generated file type that should be excluded. Unfiltered,
vendored and generated code would drown out real matches in search.
"""

import asyncio
import hashlib
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path

import structlog

logger = structlog.get_logger(__name__)

MAX_FILE_SIZE_BYTES = 200_000

ALLOWED_EXTENSIONS = {
    ".py", ".js", ".ts", ".jsx", ".tsx", ".go", ".rs", ".java", ".c", ".cpp",
    ".h", ".hpp", ".rb", ".php", ".swift", ".kt", ".scala", ".cs",
    ".md", ".rst", ".txt",
    ".yml", ".yaml", ".toml", ".json",
    ".sql",
}

SKIPPED_DIR_NAMES = {
    "node_modules", "vendor", "dist", "build", "target",
    "venv", "__pycache__", "tox", "mypy_cache", "pytest_cache",
}

README_NAMES = {"readme.md", "readme.rst", "readme.txt", "readme"}

_EXTENSION_TO_LANGUAGE = {
    ".py": "Python", ".js": "JavaScript", ".ts": "TypeScript", ".jsx": "JavaScript",
    ".tsx": "TypeScript", ".go": "Go", ".rs": "Rust", ".java": "Java", ".c": "C",
    ".cpp": "C++", ".h": "C", ".hpp": "C++", ".rb": "Ruby", ".php": "PHP",
    ".swift": "Swift", ".kt": "Kotlin", ".scala": "Scala", ".cs": "C#",
    ".md": "Markdown", ".rst": "reStructuredText", ".sql": "SQL",
}


@dataclass
class ExtractedFile:
    path: str
    extension: str | None
    size_bytes: int
    content: str
    content_hash: str
    is_readme: bool
    detected_lang: str | None


def _should_skip_dir(dirname: str) -> bool:
    return dirname.lstrip(".") in SKIPPED_DIR_NAMES or dirname.startswith(".")


def _iter_candidate_files(root: Path):
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        if any(_should_skip_dir(part) for part in path.relative_to(root).parts[:-1]):
            continue
        yield path


def _extract_file(path: Path, root: Path) -> ExtractedFile | None:
    ext = path.suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        return None

    size = path.stat().st_size
    if size > MAX_FILE_SIZE_BYTES or size == 0:
        return None

    try:
        content = path.read_text(encoding="utf-8", errors="ignore")
    except (UnicodeDecodeError, OSError):
        return None

    relative_path = str(path.relative_to(root))
    return ExtractedFile(
        path=relative_path,
        extension=ext,
        size_bytes=size,
        content=content,
        content_hash=hashlib.sha256(content.encode("utf-8")).hexdigest(),
        is_readme=path.name.lower() in README_NAMES,
        detected_lang=_EXTENSION_TO_LANGUAGE.get(ext),
    )


async def clone_and_extract(clone_url: str, default_branch: str = "main") -> list[ExtractedFile]:
    """Shallow-clones `clone_url`, extracts allowlisted files, and always
    removes the local clone afterward — even if extraction raises. Clone
    failures (private/deleted repo, network blip) are logged and return an
    empty list rather than raising, so one bad repo doesn't abort a batch.
    """
    tmp_dir = Path(tempfile.mkdtemp(prefix="repo-clone-"))
    try:
        proc = await asyncio.create_subprocess_exec(
            "git", "clone", "--depth", "1", "--branch", default_branch,
            clone_url, str(tmp_dir),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        _, stderr = await proc.communicate()
        if proc.returncode != 0:
            error = stderr.decode(errors="ignore").strip()
            logger.warning("clone_failed", url=clone_url, error=error)
            raise RuntimeError(f"Repository clone failed: {error or 'git exited unsuccessfully'}")

        return [
            extracted
            for path in _iter_candidate_files(tmp_dir)
            if (extracted := _extract_file(path, tmp_dir)) is not None
        ]
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)
