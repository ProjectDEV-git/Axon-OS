"""Pure helpers for the Axon Semantic Search indexer.

Kept free of D-Bus/GTK imports so the logic is unit-testable.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

from documents import Pages, html_text, read_office, read_pdf
from research import WEB

# File types worth embedding: prose, notes, code, configs.
INDEX_EXTENSIONS = {
    ".md",
    ".txt",
    ".rst",
    ".org",
    ".py",
    ".sh",
    ".bash",
    ".js",
    ".ts",
    ".jsx",
    ".tsx",
    ".c",
    ".h",
    ".cpp",
    ".hpp",
    ".rs",
    ".go",
    ".java",
    ".rb",
    ".lua",
    ".toml",
    ".yaml",
    ".yml",
    ".json",
    ".ini",
    ".cfg",
    ".conf",
    ".css",
    ".html",
    ".sql",
    ".tex",
    ".csv",
    ".pdf",
    ".docx",
    ".odt",
    ".pptx",
}
OFFICE = frozenset({".docx", ".odt", ".pptx"})

DOCUMENTS, WEB_PAGES, NOTES, CODE = KINDS = ("documents", "web", "notes", "code")
_NOTE_EXTENSIONS = frozenset({".md", ".txt", ".rst", ".org"})

# Directory names never descended into.
EXCLUDE_DIRS = {
    ".git",
    ".svn",
    ".hg",
    "node_modules",
    "__pycache__",
    ".venv",
    "venv",
    ".cache",
    ".cargo",
    ".rustup",
    ".npm",
    ".local",
    ".config",
    ".mozilla",
    ".thunderbird",
    "snap",
    ".steam",
    ".var",
    ".axon",
    "dist",
    "build",
    ".mypy_cache",
    ".pytest_cache",
    ".tox",
    "target",
}

# Files larger than this are skipped (embedding huge blobs is wasteful).
MAX_FILE_BYTES = 512 * 1024
_LARGER = {
    ".html": 5 * 1024 * 1024,
    ".pdf": 100 * 1024 * 1024,
    **dict.fromkeys(OFFICE, 50 * 1024 * 1024),
}

# Chunking parameters (characters).
CHUNK_SIZE = 1200
CHUNK_OVERLAP = 200

# Home subdirectories scanned by default (relative to $HOME).
DEFAULT_ROOTS = ("Documents", "Desktop", "Projects", "Notes", "src", "scripts")


def skip_dir(name: str) -> bool:
    """True for folders that hold no files of the user's own, such as ``Page_files``."""
    return name in EXCLUDE_DIRS or name.startswith(".") or name.endswith("_files")


def kind_of(path: str | Path) -> str:
    """Which of KINDS a file belongs to."""
    p = Path(path)
    suffix = p.suffix.lower()
    if suffix == ".html" or p.parent.parts[-len(WEB.parts) :] == WEB.parts:
        return WEB_PAGES
    if suffix == ".pdf" or suffix in OFFICE:
        return DOCUMENTS
    return NOTES if suffix in _NOTE_EXTENSIONS else CODE


def in_excluded_dir(path: str | Path, root: str | Path | None = None) -> bool:
    """True when a directory between *root* and the file is excluded or hidden.

    Only directories below *root* (default: the home directory) count. Names
    above it are not ours to judge: a user called ``build`` or ``snap``, or a
    home under ``/var/.../target``, would otherwise have nothing indexed.
    A path outside *root* is checked in full.
    """
    p = Path(path)
    parts = p.parts[:-1]
    for base in (root, Path.home()):
        if base is None:
            continue
        try:
            parts = p.relative_to(base).parts[:-1]
            break
        except ValueError:
            continue
    return any(skip_dir(part) for part in parts)


def should_index(path: str | Path, root: str | Path | None = None) -> bool:
    """True when *path* is a small enough text-like file we want to embed.

    Args:
        path: File to check.
        root: Directory the scan started from; see ``in_excluded_dir``.
    """
    p = Path(path)
    if p.suffix.lower() not in INDEX_EXTENSIONS:
        return False
    if in_excluded_dir(p, root):
        return False
    if p.name.startswith("."):
        return False
    try:
        if p.stat().st_size > _LARGER.get(p.suffix.lower(), MAX_FILE_BYTES):
            return False
    except OSError:
        return False
    return True


def chunk_text(text: str, size: int = CHUNK_SIZE, overlap: int = CHUNK_OVERLAP) -> list[str]:
    """Split *text* into overlapping chunks, preferring paragraph boundaries."""
    if size <= 0:
        raise ValueError("size must be positive")
    if overlap >= size:
        raise ValueError("overlap must be smaller than size")
    text = text.strip()
    if not text:
        return []
    if len(text) <= size:
        return [text]

    chunks: list[str] = []
    start = 0
    while start < len(text):
        end = min(start + size, len(text))
        window = text[start:end]
        # Prefer to break on a paragraph, then a newline, then a space.
        if end < len(text):
            for sep in ("\n\n", "\n", " "):
                cut = window.rfind(sep)
                if cut > size // 2:
                    end = start + cut
                    window = text[start:end]
                    break
        chunk = window.strip()
        if chunk:
            chunks.append(chunk)
        if end >= len(text):
            break
        start = max(end - overlap, start + 1)
    return chunks


def iter_candidate_files(home: str | Path, roots: tuple[str, ...] = DEFAULT_ROOTS) -> Iterator[str]:
    """Yield indexable file paths beneath the given home-relative roots."""
    home = Path(home)
    seen: set[str] = set()
    for rel in roots:
        base = home / rel
        if not base.is_dir():
            continue
        for dirpath, dirnames, filenames in os.walk(base, followlinks=False):
            dirnames[:] = [d for d in dirnames if not skip_dir(d)]
            for fname in filenames:
                full = os.path.join(dirpath, fname)
                if full in seen:
                    continue
                if should_index(full, home):
                    seen.add(full)
                    yield full


def read_pages(path: str | Path) -> Pages | None:
    """A file's text by page, empty if it has none (a scan), None if it cannot be read."""
    suffix = Path(path).suffix.lower()
    if suffix == ".pdf":
        return read_pdf(path)
    if suffix in OFFICE:
        return read_office(path)
    text = read_text(path)
    if text is None:
        return None
    if suffix == ".html":
        title, body = html_text(text)
        text = f"{title}\n\n{body}"
    return [(0, text)] if text.strip() else []


def read_text(path: str | Path) -> str | None:
    """Read a file as UTF-8 text; None when unreadable or binary-ish."""
    try:
        raw = Path(path).read_bytes()
    except OSError:
        return None
    if b"\x00" in raw[:4096]:
        return None
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        try:
            return raw.decode("latin-1")
        except Exception:
            return None
