"""Web pages and notes saved for later, as ordinary files in Documents/Research.

They are plain Markdown (or the PDF itself), so the search index picks them up like any other
file and they can be read, moved or deleted without Axon.
"""

from __future__ import annotations

import os
import re
import urllib.error
import urllib.request
from datetime import date
from pathlib import Path
from urllib.parse import unquote, urlsplit

from documents import html_text
from i18n import _

WEB = Path("Documents/Research/Web")
NOTES = Path("Documents/Research/Notes")
MAX_PAGE_BYTES = 5 * 1024 * 1024
MAX_PDF_BYTES = 100 * 1024 * 1024
FETCH_TIMEOUT = 20
MAX_NOTE_CHARS = 200_000


class ResearchError(Exception):
    """Something the person can act on; the message is shown to them."""


def web_source(path: str | Path) -> str:
    """The address a saved page came from, or an empty string."""
    if WEB.parts != Path(path).parent.parts[-len(WEB.parts) :]:
        return ""
    try:
        with open(path, encoding="utf-8", errors="replace") as saved:
            head = saved.read(4096)
    except OSError:
        return ""
    match = re.search(r"^Source: (https?://\S+)$", head, re.MULTILINE)
    return match[1] if match else ""


def _new_file(folder: Path, title: str, suffix: str, content: bytes) -> Path:
    """Write *content* under a name made from *title* without replacing anything."""
    name = re.sub(r'[\x00-\x1f/\\:*?"<>|]+', " ", title)
    name = " ".join(name.split()).strip(". ")
    name = name.encode()[:150].decode("utf-8", "ignore").strip() or date.today().isoformat()
    folder.mkdir(parents=True, exist_ok=True)
    for number in range(1, 1000):
        path = folder / f"{name}{f' {number}' if number > 1 else ''}{suffix}"
        try:
            handle = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            continue
        with os.fdopen(handle, "wb") as saved:
            saved.write(content)
        return path
    raise ResearchError(_("There are too many files with that name."))


def save_note(title: str, text: str, home: Path) -> Path:
    """Save a note and return its file."""
    title, text = title.strip(), text.strip()
    if not title and not text:
        raise ResearchError(_("The note is empty."))
    if len(text) > MAX_NOTE_CHARS:
        raise ResearchError(_("The note is too long."))
    title = title or text.splitlines()[0][:80]
    return _new_file(home / NOTES, title, ".md", f"# {title}\n\n{text}\n".encode())


def save_web_page(address: str, home: Path) -> Path:
    """Download the page at *address* and save its text, or the file itself if it is a PDF."""
    address = address.strip()
    if "://" not in address:
        address = f"https://{address}"
    parts = urlsplit(address)
    if parts.scheme not in ("http", "https") or not parts.hostname or re.search(r"\s", address):
        raise ResearchError(_("That is not a web address."))
    request = urllib.request.Request(address, headers={"User-Agent": "Mozilla/5.0 (Axon OS)"})
    try:
        with urllib.request.urlopen(request, timeout=FETCH_TIMEOUT) as reply:  # nosec B310
            kind = reply.headers.get_content_type()
            limit = MAX_PDF_BYTES if kind == "application/pdf" else MAX_PAGE_BYTES
            data = reply.read(limit + 1)
            charset = reply.headers.get_content_charset() or "utf-8"
    except urllib.error.HTTPError as error:
        raise ResearchError(
            _("The site answered with an error ({code}).").format(code=error.code)
        ) from error
    except (OSError, ValueError) as error:
        raise ResearchError(_("The page could not be reached.")) from error
    if len(data) > limit:
        raise ResearchError(_("The page is too large."))
    if kind == "application/pdf":
        name = Path(unquote(parts.path)).stem or parts.hostname
        return _new_file(home / WEB, name, ".pdf", data)
    if kind not in ("text/html", "application/xhtml+xml", "text/plain", "text/markdown"):
        raise ResearchError(_("Only web pages, text and PDFs can be saved."))
    try:
        source = data.decode(charset, "replace")
    except LookupError:
        source = data.decode("utf-8", "replace")
    title, text = html_text(source) if "html" in kind else ("", source.strip())
    if not text:
        raise ResearchError(_("There is no text on that page to save."))
    title = title or parts.hostname
    head = f"# {title}\n\nSource: {address}\nSaved: {date.today().isoformat()}\n\n"
    return _new_file(home / WEB, title, ".md", (head + text + "\n").encode())
