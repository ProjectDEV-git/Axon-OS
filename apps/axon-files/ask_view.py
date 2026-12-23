"""ask_view.py — "Ask your files": a question, an answer, and the files it came from.

The answer comes from ``org.axonos.Search.Ask``, which looks up passages in the
semantic index and has the Brain answer from them only.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gio, GLib, Gtk, Pango

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "shared"))
from axon_gtk_utils import allow_cpu_only, announce, open_file

for _base in (Path(__file__).resolve().parents[2], Path(__file__).resolve().parents[1]):
    if (_base / "services").is_dir():
        sys.path.insert(0, str(_base / "services"))
        break
from i18n import _
from ui_logic import apply_markup, is_game_mode_error

MAX_SOURCES = 6
# Longer than the search service waits for the model, so its own error arrives first
_TIMEOUT_MS = 180_000

AskFn = Callable[[str, Callable[[dict[str, Any]], None]], None]


def ask_search_service(question: str, callback: Callable[[dict[str, Any]], None]) -> None:
    """Ask the search service without blocking; *callback* gets its JSON reply.

    The reply has ``answer`` or ``error``, and ``citations``.
    """

    def done(conn: Gio.DBusConnection, result: Gio.AsyncResult) -> None:
        try:
            reply = json.loads(conn.call_finish(result).unpack()[0])
        except (GLib.Error, ValueError):
            reply = None
        if not isinstance(reply, dict):
            reply = {"error": _("The search service isn't answering. Try again in a moment.")}
        callback(reply)

    try:
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
    except GLib.Error:
        callback({"error": _("The search service isn't answering. Try again in a moment.")})
        return
    bus.call(
        "org.axonos.Search",
        "/org/axonos/Search",
        "org.axonos.Search",
        "Ask",
        GLib.Variant("(si)", (question, MAX_SOURCES)),
        GLib.VariantType("(s)"),
        Gio.DBusCallFlags.NONE,
        _TIMEOUT_MS,
        None,
        done,
    )


class AskView(Gtk.ScrolledWindow):
    """Shows one question at a time: hint, progress, answer with sources, or error."""

    def __init__(self, ask: AskFn = ask_search_service) -> None:
        super().__init__()
        self._ask = ask
        self._request = 0
        self._question = ""
        self.set_vexpand(True)
        self.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        box.add_css_class("ask-view")

        self._question_label = Gtk.Label(xalign=0.0, wrap=True, visible=False)
        self._question_label.add_css_class("preview-title")
        box.append(self._question_label)

        progress = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8, visible=False)
        self._spinner = Gtk.Spinner()
        progress.append(self._spinner)
        progress.append(Gtk.Label(label=_("Reading your files…")))
        self._progress = progress
        box.append(progress)

        self._text = Gtk.Label(xalign=0.0, wrap=True, selectable=True)
        self._text.add_css_class("ask-answer")
        box.append(self._text)

        self._action = Gtk.Button(visible=False, halign=Gtk.Align.START)
        self._action.add_css_class("sync-btn")
        self._action.connect("clicked", lambda _b: self._on_action())
        self._on_action: Callable[[], None] = lambda: None
        box.append(self._action)

        self._sources_title = Gtk.Label(label=_("Sources"), xalign=0.0, visible=False)
        self._sources_title.add_css_class("file-name-label")
        box.append(self._sources_title)
        self._sources = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        box.append(self._sources)

        self.set_child(box)
        self.reset()

    def reset(self) -> None:
        """Back to the hint; the reply to a running question is dropped."""
        self._request += 1
        self._question = ""
        self._question_label.set_visible(False)
        self._show(
            _(
                "Type a question and press Enter. Axon answers from text and code files in "
                "your Documents, Desktop, Projects, Notes, src and scripts folders. "
                "PDF and Office files aren't included."
            )
        )

    def ask(self, question: str) -> None:
        """Ask *question*; replaces the previous one."""
        question = question.strip()
        if not question:
            return
        self._request += 1
        request = self._request
        self._question = question
        self._question_label.set_text(question)
        self._question_label.set_visible(True)
        self._show("")
        self._progress.set_visible(True)
        self._spinner.start()

        def reply(result: dict[str, Any]) -> None:
            if request == self._request:  # else a newer question replaced this one
                self._show_result(result)

        self._ask(question, reply)

    def _show(self, text: str, markup: bool = False) -> None:
        self._progress.set_visible(False)
        self._spinner.stop()
        self._action.set_visible(False)
        if markup:
            self._text.set_markup(text)
        else:
            self._text.set_text(text)
        self._text.set_visible(bool(text))
        self._show_sources([])

    def _offer(self, label: str, callback: Callable[[], None]) -> None:
        self._on_action = callback
        self._action.set_label(label)
        self._action.set_visible(True)

    def _show_result(self, result: dict[str, Any]) -> None:
        citations = result.get("citations")
        citations = citations if isinstance(citations, list) else []
        error = result.get("error")
        if error:
            self._show(str(error))
            if is_game_mode_error(str(error)):
                self._offer(_("Run anyway"), self._run_anyway)
            else:
                self._offer(_("Try again"), self._ask_again)
        else:
            self._show(apply_markup(str(result.get("answer", "")).strip()), markup=True)
        # The passages were found even if the AI then failed, so still show them
        self._show_sources(citations)
        announce(self, self._text.get_text(), important=bool(error))

    def _ask_again(self) -> None:
        self.ask(self._question)

    def _run_anyway(self) -> None:
        self._action.set_sensitive(False)

        def allowed(ok: bool) -> None:
            self._action.set_sensitive(True)
            if ok:
                self._ask_again()

        allow_cpu_only(allowed)

    def _show_sources(self, citations: list[dict[str, Any]]) -> None:
        while child := self._sources.get_first_child():
            self._sources.remove(child)
        home = str(Path.home())
        for cite in citations:
            path = str(cite.get("path", ""))
            if not path:
                continue
            shown = "~" + path[len(home) :] if path.startswith(home + "/") else path
            row = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            name = Gtk.Label(label=f"[{cite.get('id')}] {Path(path).name}", xalign=0.0)
            name.add_css_class("file-name-label")
            row.append(name)
            snippet = Gtk.Label(xalign=0.0, wrap=True, lines=2)
            snippet.set_text(str(cite.get("snippet", "")))
            snippet.set_ellipsize(Pango.EllipsizeMode.END)
            snippet.add_css_class("file-meta-label")
            row.append(snippet)
            btn = Gtk.Button(child=row, tooltip_text=shown)
            btn.add_css_class("ask-source")
            btn.update_property(
                [Gtk.AccessibleProperty.LABEL], [_("Open {file}").format(file=shown)]
            )
            btn.connect("clicked", lambda b, p=path: open_file(b, p))
            self._sources.append(btn)
        self._sources_title.set_visible(self._sources.get_first_child() is not None)
