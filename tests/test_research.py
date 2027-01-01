"""Documents with pages, saved web pages, notes, and answers that stay on this computer."""

from __future__ import annotations

import json
import shutil
import subprocess
import threading
import zipfile
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

pytest.importorskip("dbus")

from services.axon_brain.brain_service import BrainService
from services.axon_search import documents, search_service
from tests.test_search_service import _make_service

indexer, research = search_service.indexer, search_service.research

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
A = "http://schemas.openxmlformats.org/drawingml/2006/main"


def make_pdf(path: Path, *pages: str) -> None:
    """Write a PDF with one line of text per page."""
    count = len(pages)
    kids = " ".join(f"{3 + n} 0 R" for n in range(count))
    font = 3 + 2 * count
    objects = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        f"<< /Type /Pages /Kids [{kids}] /Count {count} >>",
    ]
    objects += [
        f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 800] /Contents {3 + count + n} 0 R "
        f"/Resources << /Font << /F1 {font} 0 R >> >> >>"
        for n in range(count)
    ]
    for page in pages:
        stream = f"BT /F1 18 Tf 50 700 Td ({page}) Tj ET"
        objects.append(f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream")
    objects.append("<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    data, offsets = "%PDF-1.4\n", []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(data))
        data += f"{number} 0 obj\n{body}\nendobj\n"
    table = "".join(f"{offset:010} 00000 n \n" for offset in offsets)
    size = len(objects) + 1
    data += f"xref\n0 {size}\n0000000000 65535 f \n{table}trailer\n"
    data += f"<< /Size {size} /Root 1 0 R >>\nstartxref\n{data.index('xref')}\n%%EOF\n"
    path.write_text(data)


def make_zip(path: Path, **files: str) -> Path:
    with zipfile.ZipFile(path, "w") as archive:
        for name, content in files.items():
            archive.writestr(name.replace("__", "/") + ".xml", content)
    return path


@pytest.fixture
def home(tmp_path, monkeypatch) -> Path:
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setattr(search_service, "AXON_DIR", tmp_path / "axon")
    monkeypatch.setattr(search_service, "DB_PATH", tmp_path / "axon" / "index.db")
    (tmp_path / "Documents").mkdir()
    return tmp_path


@pytest.fixture
def service(home):
    made = _make_service()
    made._lock = threading.Lock()
    made._running = threading.Event()
    made._running.set()
    made._embed = lambda _text: None
    return made


needs_pdftotext = pytest.mark.skipif(not shutil.which("pdftotext"), reason="needs poppler-utils")


@needs_pdftotext
def test_a_pdf_answer_names_the_exact_page(service, home) -> None:
    make_pdf(home / "Documents/bees.pdf", "Bees make honey", "", "Drones do not sting")
    (home / "Documents/bees.md").write_text("Drones are male. They never sting.")
    service._scan_once()
    found = json.loads(service._retrieve("sting", 5, "documents"))
    assert [(Path(c["path"]).name, c["page"]) for c in found] == [("bees.pdf", 3)]
    brain = MagicMock()
    brain.GenerateLocal.return_value = "They do not [1]."
    with patch.object(service, "_brain", return_value=brain):
        reply = json.loads(service._ask("do drones sting", 5, "documents"))
    assert reply["citations"][0]["page"] == 3
    assert 'page="3"' in brain.GenerateLocal.call_args[0][0]
    brain.Generate.assert_not_called()
    everything = json.loads(service._retrieve("sting", 5))
    assert {Path(c["path"]).suffix for c in everything} == {".pdf", ".md"}


@needs_pdftotext
def test_a_scan_without_text_is_read_only_once(service, home, monkeypatch) -> None:
    make_pdf(home / "Documents/scan.pdf", "", "")
    read = []
    real = indexer.read_pages
    monkeypatch.setattr(indexer, "read_pages", lambda p: read.append(p) or real(p))
    service._scan_once()
    service._scan_once()
    assert len(read) == 1
    (home / "Documents/scan.pdf").unlink()
    service._scan_once()
    db = search_service.open_db()
    assert db.execute("SELECT COUNT(*) FROM textless").fetchone() == (0,)
    db.close()


def _tools(monkeypatch, missing: str = ""):
    """Stand-ins for poppler and tesseract: a two-page scan whose second page has text."""

    def run(args, **kwargs):
        if args[0] == missing:
            raise FileNotFoundError(args[0])
        if args[0] == "pdftotext":
            return subprocess.CompletedProcess(args, 0, b"\f\f")
        if args[0] == "pdftoppm":
            return subprocess.CompletedProcess(args, 0, args[args.index("-f") + 1].encode())
        text = b"Honey" if kwargs["input"] == b"2" else b" \n"
        return subprocess.CompletedProcess(args, 0, text)

    monkeypatch.setattr(documents.subprocess, "run", run)


def test_a_scanned_pdf_is_recognised_page_by_page(tmp_path, monkeypatch) -> None:
    _tools(monkeypatch)
    assert documents.read_pdf(tmp_path / "scan.pdf") == [(2, "Honey")]


def test_a_scan_has_no_text_without_the_recogniser(tmp_path, monkeypatch) -> None:
    _tools(monkeypatch, missing="tesseract")
    assert documents.read_pdf(tmp_path / "scan.pdf") == []


def test_scans_skipped_earlier_are_read_once_recognition_exists(service, monkeypatch) -> None:
    def skipped(tool: str | None) -> int:
        monkeypatch.setattr(search_service.shutil, "which", lambda _name: tool)
        db = search_service.open_db()
        count = db.execute("SELECT COUNT(*) FROM textless").fetchone()[0]
        db.execute("INSERT OR REPLACE INTO textless VALUES ('/scan.pdf', 1)")
        db.commit()
        db.close()
        return count

    skipped(None)
    assert [skipped(None), skipped("/usr/bin/tesseract"), skipped("/usr/bin/tesseract")] == [
        1,
        0,
        1,
    ]


@needs_pdftotext
def test_a_broken_pdf_is_skipped(tmp_path) -> None:
    (tmp_path / "x.pdf").write_text("not a pdf")
    assert indexer.read_pages(tmp_path / "x.pdf") is None


def test_office_files(tmp_path) -> None:
    text = f'<w:document xmlns:w="{W}"><w:p><w:r><w:t>One </w:t><w:t>two</w:t></w:r></w:p>'
    word = make_zip(tmp_path / "a.docx", word__document=text + "<w:p/></w:document>")
    assert indexer.read_pages(word) == [(0, "One two")]
    slide = f'<s xmlns:a="{A}"><a:p><a:t>Slide {{}}</a:t></a:p></s>'
    slides = {f"ppt__slides__slide{n}": slide.format(n) for n in (10, 2)}
    deck = make_zip(tmp_path / "b.pptx", **slides)
    assert indexer.read_pages(deck) == [(2, "Slide 2"), (10, "Slide 10")]
    bomb = make_zip(tmp_path / "c.odt", content='<!DOCTYPE x [<!ENTITY a "b">]><x>&a;</x>')
    assert indexer.read_pages(bomb) is None
    (tmp_path / "d.docx").write_text("not a zip")
    assert indexer.read_pages(tmp_path / "d.docx") is None


def test_kinds() -> None:
    names = ("a.pdf", "a.docx", "a.html", "a.md", "a.py", "Documents/Research/Web/a.pdf")
    assert [indexer.kind_of(f"/home/u/{name}") for name in names] == [
        "documents",
        "documents",
        "web",
        "notes",
        "code",
        "web",
    ]


def test_an_old_index_is_upgraded(home) -> None:
    db = search_service.open_db()
    db.execute("ALTER TABLE chunks DROP COLUMN page")
    db.execute("INSERT INTO chunks(path, mtime, chunk_idx, text) VALUES ('/a.html', 5, 0, '<p>')")
    db.commit()
    db.close()
    db = search_service.open_db()
    assert db.execute("SELECT mtime, page FROM chunks").fetchone() == (0, 0)
    db.close()


PAGE = b"""<html><head><title>All about
 bees</title><style>p{}</style></head><body><nav>Menu</nav><h1>Bees</h1>
<p>Bees &amp; <b>honey</b></p><ul><li>One</li></ul><script>bad()</script></body></html>"""


class Site(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        kinds = {"/page": ("text/html", PAGE), "/zip": ("application/zip", b"PK")}
        kinds["/empty"] = ("text/html", b"<script>x</script>")
        kinds["/files/My%20paper.pdf"] = ("application/pdf", b"%PDF")
        kind, body = kinds.get(self.path, ("", b""))
        self.send_response(200 if kind else 404)
        self.send_header("Content-Type", kind)
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args: object) -> None:
        pass


@pytest.fixture
def site():
    server = HTTPServer(("127.0.0.1", 0), Site)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()
    server.server_close()


def test_a_web_page_is_saved_with_its_source(service, home, site) -> None:
    path = Path(json.loads(service.SaveWebPage(f"{site}/page"))["path"])
    assert path == home / "Documents/Research/Web/All about bees.md"
    text = path.read_text()
    assert "# Bees\n\nBees & honey" in text and "- One" in text
    assert "Menu" not in text and "bad()" not in text
    assert research.web_source(path) == f"{site}/page"
    again = Path(json.loads(service.SaveWebPage(f"{site}/page"))["path"])
    assert again.name == "All about bees 2.md"
    service._scan_once()
    assert json.loads(service._retrieve("honey", 5, "web"))
    assert json.loads(service._retrieve("honey", 5, "notes")) == []


def test_a_linked_pdf_is_saved_as_it_is(service, home, site) -> None:
    path = Path(json.loads(service.SaveWebPage(f"{site}/files/My%20paper.pdf"))["path"])
    assert (path.name, path.read_bytes()) == ("My paper.pdf", b"%PDF")


@pytest.mark.parametrize(
    ("address", "reason"),
    [
        ("file:///etc/passwd", "not a web address"),
        ("two words", "not a web address"),
        ("{site}/missing", "404"),
        ("{site}/zip", "Only web pages"),
        ("{site}/empty", "no text"),
        ("http://127.0.0.1:1/", "could not be reached"),
    ],
)
def test_what_cannot_be_saved_says_why(service, home, site, address, reason) -> None:
    assert reason in json.loads(service.SaveWebPage(address.format(site=site)))["error"]
    assert not (home / research.WEB).exists()


def test_notes_never_leave_their_folder(service, home) -> None:
    path = Path(json.loads(service.SaveNote("../../../x/.. a", "Text"))["path"])
    assert path.parent == home / research.NOTES
    assert path.read_text().endswith("\n\nText\n")
    assert "error" in json.loads(service.SaveNote(" ", " "))


def brain(installed: list[str] | None, **tiers: str) -> BrainService:
    made = object.__new__(BrainService)
    made.config, made._config_lock = tiers, threading.Lock()
    made._installed_models = lambda: installed
    made._do_generate_sync = lambda _prompt, _system, model: model
    return made


@pytest.mark.parametrize(
    ("installed", "general", "used"),
    [
        (["qwen3:8b"], "qwen3:8b", "qwen3:8b"),
        (["qwen3:8b"], "@openai/gpt-5", "qwen3:8b"),
        (["gpt-oss:120b-cloud", "qwen3:8b"], "gpt-oss:120b-cloud", "qwen3:8b"),
        (["gpt-oss:120b-cloud"], "gpt-oss:120b-cloud", None),
        (["gpt-oss:120b-cloud"], "missing:1b", None),
        (["nomic-embed-text"], "@openai/gpt-5", None),
        ([], "@openai/gpt-5", None),
    ],
)
def test_files_are_only_read_by_a_model_on_this_computer(installed, general, used) -> None:
    with patch("services.axon_brain.brain_service._read_installer_model", return_value=""):
        reply = brain(installed, general_model=general)._generate_local("hello")
    assert reply == used if used else reply.startswith("[Error: This needs a model on this")
