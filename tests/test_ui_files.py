"""GTK tests for asking questions in Axon Files (skipped without a display)."""

from __future__ import annotations

import sys
from collections.abc import Iterator
from typing import Any

import pytest

from tests.gtk_helpers import ROOT, load_module, pump, require_gtk

Gtk, Adw, GLib = require_gtk()
from gi.repository import Gdk

# ui.py imports its siblings by bare name, as main.py does
sys.path.insert(0, str(ROOT / "apps" / "axon-files"))
ask_mod = load_module("ask_view", "apps/axon-files/ask_view.py")
files_mod = load_module("axon_files_ui", "apps/axon-files/ui.py")

CITE = {"id": 1, "path": "/data/Notes/rent.md", "snippet": "Rent is due on the 5th."}


class FakeAsk:
    """Keeps each question and its callback so a test decides when the reply comes."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, Any]] = []
        self.kinds: list[str] = []

    def __call__(self, question: str, kind: str, callback: Any) -> None:
        self.kinds.append(kind)
        self.calls.append((question, callback))

    def reply(self, index: int = -1, **result: Any) -> None:
        self.calls[index][1](result)


def _sources(view: Any) -> list[Any]:
    out, child = [], view._sources.get_first_child()
    while child:
        out.append(child)
        child = child.get_next_sibling()
    return out


@pytest.fixture
def view() -> Any:
    return ask_mod.AskView(ask=FakeAsk())


def test_hint_says_what_is_searched(view: Any) -> None:
    hint = view._text.get_text()
    assert "Documents" in hint and "PDF" in hint
    view.ask("   ")
    assert view._ask.calls == []


def test_answer_with_sources(view: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    opened: list[str] = []
    monkeypatch.setattr(ask_mod, "open_file", lambda _w, path: opened.append(path))
    view.ask(" When is rent due? ")
    assert view._ask.calls[0][0] == "When is rent due?"
    assert view._progress.get_visible() and not view._text.get_visible()

    view._ask.reply(answer="On the **5th** <of each month> [1]", citations=[CITE])
    assert not view._progress.get_visible()
    assert view._text.get_text() == "On the 5th <of each month> [1]"
    (source,) = _sources(view)
    source.emit("clicked")
    assert opened == ["/data/Notes/rent.md"]


def test_a_pdf_source_opens_at_its_page(view: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    opened: list[tuple[str, int]] = []
    monkeypatch.setattr(ask_mod, "open_page", lambda _w, path, page: opened.append((path, page)))
    view.ask("q")
    cite = {"id": 2, "path": "/data/thesis.pdf", "snippet": "x", "page": 14}
    view._ask.reply(answer="a [2]", citations=[cite])
    (source,) = _sources(view)
    assert source.get_child().get_first_child().get_text() == "[2] thesis.pdf, page 14"
    source.emit("clicked")
    assert opened == [("/data/thesis.pdf", 14)]


def test_choosing_a_kind_asks_again(view: Any) -> None:
    view._kind.set_selected(1)
    assert view._ask.calls == []
    view.ask("q")
    view._kind.set_selected(2)
    assert view._ask.kinds == ["documents", "web"]


def test_what_was_saved_is_shown(view: Any) -> None:
    assert view._show_saved({"path": "/home/u/Documents/Research/Web/Bees.md"})
    assert view._saved.get_text() == "Saved as Bees.md"
    assert not view._show_saved({"error": "The page could not be reached."})
    assert view._saved.get_text() == "The page could not be reached."


def test_error_can_be_retried(view: Any) -> None:
    view.ask("q")
    view._ask.reply(error="The AI is offline", citations=[CITE])
    assert view._text.get_text() == "The AI is offline"
    assert len(_sources(view)) == 1  # the files found are still useful
    assert view._action.get_visible()
    view._action.emit("clicked")
    assert [q for q, _cb in view._ask.calls] == ["q", "q"]
    assert not view._action.get_visible() and _sources(view) == []


def test_game_mode_offers_to_run_anyway(view: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ask_mod, "is_game_mode_error", lambda _text: True)
    monkeypatch.setattr(ask_mod, "allow_cpu_only", lambda callback: callback(True))
    view.ask("q")
    view._ask.reply(error="paused")
    assert view._action.get_label() == "Run anyway"
    view._action.emit("clicked")
    assert len(view._ask.calls) == 2


def test_late_reply_is_dropped(view: Any) -> None:
    view.ask("first")
    view.ask("second")
    view._ask.reply(0, answer="old")
    assert view._progress.get_visible()
    view._ask.reply(1, answer="new")
    assert view._text.get_text() == "new"
    view.ask("third")
    view.reset()
    view._ask.reply(2, answer="late")
    assert "late" not in view._text.get_text()


class FakeIndexer:
    def __init__(self, *_args: Any, **_kwargs: Any) -> None:
        self.searches: list[str] = []

    def search_local(self, query: str, use_semantic: bool = False) -> list[dict[str, Any]]:
        self.searches.append(query)
        return []

    def get_indexed_count(self) -> int:
        return 0

    def scan_directories(self, *_args: Any, **_kwargs: Any) -> int:
        return 0


@pytest.fixture
def window(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> Iterator[Any]:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(files_mod, "FileIndexer", FakeIndexer)
    win = files_mod.FilesWindow(None)
    win.ask_view._ask = FakeAsk()
    pump(GLib)
    yield win
    win.destroy()
    pump(GLib)


def test_enter_asks_only_in_ask_mode(window: Any) -> None:
    window.search_entry.set_text("where is my cv?")
    window.search_entry.emit("activate")
    assert window.ask_view._ask.calls == []

    window.ask_toggle.set_active(True)
    assert window.main_stack.get_visible_child() is window.ask_view
    assert not window.ai_toggle.get_sensitive()
    window.indexer.searches.clear()
    window.search_entry.emit("search-changed")
    window.search_entry.emit("activate")
    assert [q for q, _cb in window.ask_view._ask.calls] == ["where is my cv?"]
    assert window.indexer.searches == []


def test_escape_and_sidebar_leave_ask_mode(window: Any) -> None:
    window.ask_toggle.set_active(True)
    window.search_entry.set_text("a question")
    window.search_entry.emit("stop-search")
    assert window.main_stack.get_visible_child_name() == "files"
    assert window.search_entry.get_text() == "" == window.search_query
    assert window.ai_toggle.get_sensitive()

    window.ask_toggle.set_active(True)
    window.navigate_to("/")
    assert not window.ask_toggle.get_active()


def test_file_shortcuts_are_off_while_asking(
    window: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    """Delete must not act on a file selected in the hidden list."""
    target = tmp_path / "keep.txt"
    target.write_text("x")
    row = Gtk.ListBoxRow()
    row.file_info = {"file_path": str(target), "file_name": "keep.txt", "is_dir": False}
    window.file_list.append(row)
    window.file_list.select_row(row)
    window.copied_file_path = None
    copied: list[str] = []
    monkeypatch.setattr(window, "copy_file", copied.append)
    ctrl_c = (None, Gdk.KEY_c, 0, Gdk.ModifierType.CONTROL_MASK)

    assert window.on_key_pressed(*ctrl_c) and copied == [str(target)]
    window.ask_toggle.set_active(True)
    assert window.on_key_pressed(*ctrl_c) is False
    assert window.on_key_pressed(None, Gdk.KEY_Delete, 0, Gdk.ModifierType(0)) is False
    assert copied == [str(target)] and target.exists()
