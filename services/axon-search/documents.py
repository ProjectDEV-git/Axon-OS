"""Text from PDFs, office documents and saved web pages, page by page.

A document becomes a list of ``(page, text)``. Pages count from 1; page 0 means the format
has no fixed pages. Everything is read on this computer.
"""

from __future__ import annotations

import os
import re
import subprocess
import time
import zipfile
from html.parser import HTMLParser
from pathlib import Path
from xml.etree import ElementTree

Pages = list[tuple[int, str]]

PDF_TIMEOUT = 60
SCAN_TIMEOUT = 300
MAX_XML_BYTES = 40 * 1024 * 1024
_SKIP_TAGS = frozenset(
    {"script", "style", "noscript", "template", "svg", "nav", "header", "footer", "aside", "form"}
)
_BLOCK_TAGS = frozenset(
    {"p", "div", "section", "article", "main", "br", "tr", "table", "ul", "ol", "pre", "blockquote"}
)
_HEADINGS = {f"h{n}": "#" * n for n in range(1, 7)}


def read_pdf(path: str | Path) -> Pages | None:
    """Pages of a PDF that have text, recognised if it is a scan; None when it cannot be read."""
    try:
        result = subprocess.run(  # nosec B603 B607
            ["pdftotext", "-q", "-enc", "UTF-8", str(Path(path).absolute()), "-"],
            capture_output=True,
            timeout=PDF_TIMEOUT,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return []
    except OSError:
        return None
    if result.returncode != 0:
        return None
    pages = result.stdout.decode("utf-8", "replace").split("\f")
    found = [(n, page) for n, page in enumerate(pages, start=1) if page.strip()]
    return found or _recognise(path, len(pages) - 1)


def _recognise(path: str | Path, count: int) -> Pages:
    """Text read from the page images of a scan; empty without tesseract.

    shortcut: English only, and a long scan stops at the pages read within SCAN_TIMEOUT; pass
    ``-l`` with the installed languages or resume per page when people need more.
    """
    found: Pages = []
    deadline = time.monotonic() + SCAN_TIMEOUT
    source = str(Path(path).absolute())
    for n in range(1, count + 1):
        try:
            image = subprocess.run(  # nosec B603 B607
                [
                    "pdftoppm",
                    "-q",
                    "-gray",
                    "-scale-to",
                    "3500",
                    "-f",
                    str(n),
                    "-l",
                    str(n),
                    source,
                ],
                capture_output=True,
                timeout=max(1, deadline - time.monotonic()),
                check=True,
            )
            text = subprocess.run(  # nosec B603 B607
                ["tesseract", "stdin", "stdout"],
                input=image.stdout,
                capture_output=True,
                timeout=max(1, deadline - time.monotonic()),
                check=True,
                env={**os.environ, "OMP_THREAD_LIMIT": "1"},
            )
        except subprocess.CalledProcessError:
            continue
        except (OSError, subprocess.TimeoutExpired):
            break
        page = text.stdout.decode("utf-8", "replace")
        if page.strip():
            found.append((n, page))
    return found


def _xml(archive: zipfile.ZipFile, name: str) -> ElementTree.Element:
    if archive.getinfo(name).file_size > MAX_XML_BYTES:
        raise ValueError("document is too large")
    data = archive.read(name)
    if b"<!DOCTYPE" in data or b"<!ENTITY" in data:
        raise ValueError("document defines its own entities")
    return ElementTree.fromstring(data)  # nosec B314


def _paragraphs(root: ElementTree.Element, names: tuple[str, ...]) -> str:
    found = (node for node in root.iter() if node.tag.rpartition("}")[2] in names)
    lines = (" ".join("".join(node.itertext()).split()) for node in found)
    return "\n\n".join(line for line in lines if line)


def read_office(path: str | Path) -> Pages | None:
    """Text of a .docx, .odt or .pptx file; slides count as pages. None if unreadable."""
    kind = Path(path).suffix.lower()
    try:
        with zipfile.ZipFile(path) as archive:
            if kind == ".pptx":
                slides = (
                    re.fullmatch(r"ppt/slides/slide(\d+)\.xml", n) for n in archive.namelist()
                )
                numbers = sorted(int(match[1]) for match in slides if match)
                pages = [
                    (n, _paragraphs(_xml(archive, f"ppt/slides/slide{n}.xml"), ("p",)))
                    for n in numbers
                ]
            elif kind == ".docx":
                pages = [(0, _paragraphs(_xml(archive, "word/document.xml"), ("p",)))]
            else:
                pages = [(0, _paragraphs(_xml(archive, "content.xml"), ("p", "h")))]
    except (
        OSError,
        KeyError,
        ValueError,
        RuntimeError,
        zipfile.BadZipFile,
        ElementTree.ParseError,
    ):
        return None
    return [(n, text) for n, text in pages if text]


class _PageText(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.title = ""
        self._parts: list[str] = []
        self._skipping: list[str] = []
        self._in_title = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _SKIP_TAGS:
            self._skipping.append(tag)
        elif tag == "title":
            self._in_title = True
        elif tag in _HEADINGS:
            self._parts.append(f"\n\n{_HEADINGS[tag]} ")
        elif tag == "li":
            self._parts.append("\n- ")
        elif tag in _BLOCK_TAGS:
            self._parts.append("\n\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in self._skipping:
            del self._skipping[self._skipping.index(tag) :]
        elif tag == "title":
            self._in_title = False
        elif tag in _HEADINGS or tag in _BLOCK_TAGS:
            self._parts.append("\n\n")

    def handle_data(self, data: str) -> None:
        if self._in_title and not self._skipping:
            self.title += data
        elif not self._skipping:
            self._parts.append(re.sub(r"\s+", " ", data))

    def text(self) -> str:
        lines = [" ".join(line.split()) for line in "".join(self._parts).split("\n")]
        return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def html_text(source: str) -> tuple[str, str]:
    """The title and the readable text of a web page, without menus and scripts."""
    parser = _PageText()
    parser.feed(source)
    parser.close()
    return " ".join(parser.title.split()), parser.text()
