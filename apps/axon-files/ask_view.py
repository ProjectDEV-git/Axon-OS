"""ask_view.py — "Ask your files": a question, an answer, and the pages it came from.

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
from axon_gtk_utils import allow_cpu_only, announce, open_file, open_page

for _base in (Path(__file__).resolve().parents[2], Path(__file__).resolve().parents[1]):
    if (_base / "services").is_dir():
        sys.path.insert(0, str(_base / "services"))
        break
from i18n import N_, _
from ui_logic import apply_markup, is_game_mode_error

MAX_SOURCES = 6
# Longer than the search service waits for the model, so its own error arrives first
_TIMEOUT_MS = 180_000

_SAVE_TIMEOUT_MS = 60_000

Reply = Callable[[dict[str, Any]], None]
AskFn = Callable[[str, str, Reply], None]
CallFn = Callable[[str, GLib.Variant, int, Reply], None]

KINDS = (
    ("", N_("Everything")),
    ("documents", N_("PDFs and documents")),
    ("web", N_("Web pages")),
    ("notes", N_("Notes")),
    ("code", N_("Code")),
)


def ask_search_service(question: str, kind: str, callback: Reply) -> None:
    """Ask about files of one *kind*, or all if it is empty.

    The reply has ``answer`` or ``error``, and ``citations``.
    """
    arguments = GLib.Variant("(sis)", (question, MAX_SOURCES, kind))
    call_search_service("AskIn", arguments, _TIMEOUT_MS, callback)


def call_search_service(
    method: str, arguments: GLib.Variant, timeout: int, callback: Reply
) -> None:
    """Call the search service without blocking; *callback* gets its JSON reply."""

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
        method,
        arguments,
        GLib.VariantType("(s)"),
        Gio.DBusCallFlags.NONE,
        timeout,
        None,
        done,
    )


class AskView(Gtk.ScrolledWindow):
    """Shows one question at a time: hint, progress, answer with sources, or error."""

    def __init__(self, ask: AskFn = ask_search_service, call: CallFn = call_search_service) -> None:
        super().__init__()
        self._ask = ask
        self._call = call
        self._request = 0
        self._question = ""
        self.set_vexpand(True)
        self.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        box.add_css_class("ask-view")

        tools = Gtk.Box(spacing=8)
        self._kind = Gtk.DropDown.new_from_strings([_(name) for _key, name in KINDS])
        self._kind.set_tooltip_text(_("Where to look"))
        self._kind.update_property([Gtk.AccessibleProperty.LABEL], [_("Where to look")])
        self._kind.connect("notify::selected", lambda *_a: self.ask(self._question))
        tools.append(self._kind)
        tools.append(self._web_page_button())
        tools.append(self._note_button())
        self._saved = Gtk.Label(xalign=0.0, wrap=True, hexpand=True)
        self._saved.add_css_class("file-meta-label")
        tools.append(self._saved)
        box.append(tools)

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
                "Type a question and press Enter. Axon answers from PDFs, documents, notes, "
                "saved web pages and code in your Documents, Desktop, Projects, Notes, src and "
                "scripts folders, and shows the pages it used. Only a model on this computer "
                "reads them. Scanned PDFs without text can't be read."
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

        self._ask(question, KINDS[self._kind.get_selected()][0], reply)

    def _popover(self, label: str, action: str, save: Callable[[], None], *parts: Gtk.Widget):
        """A button that opens a small form with *parts* and an *action* button."""
        form = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, width_request=320)
        for part in parts:
            form.append(part)
        done = Gtk.Button(label=action, halign=Gtk.Align.END)
        done.add_css_class("suggested-action")
        done.connect("clicked", lambda _b: save())
        form.append(done)
        return Gtk.MenuButton(label=label, popover=Gtk.Popover(child=form))

    def _web_page_button(self) -> Gtk.MenuButton:
        address = Gtk.Entry(placeholder_text=_("Web address"), input_purpose=Gtk.InputPurpose.URL)
        address.update_property([Gtk.AccessibleProperty.LABEL], [_("Web address")])

        def save() -> None:
            if address.get_text().strip():
                button.popdown()
                self._saved.set_text(_("Saving…"))
                arguments = GLib.Variant("(s)", (address.get_text(),))
                self._call("SaveWebPage", arguments, _SAVE_TIMEOUT_MS, saved)

        def saved(reply: dict[str, Any]) -> None:
            if self._show_saved(reply):
                address.set_text("")

        address.connect("activate", lambda _e: save())
        button = self._popover(_("Save web page"), _("Save"), save, address)
        return button

    def _note_button(self) -> Gtk.MenuButton:
        title = Gtk.Entry(placeholder_text=_("Title"))
        title.update_property([Gtk.AccessibleProperty.LABEL], [_("Title")])
        text = Gtk.TextView(wrap_mode=Gtk.WrapMode.WORD_CHAR, accepts_tab=False)
        text.update_property([Gtk.AccessibleProperty.LABEL], [_("Note")])
        frame = Gtk.ScrolledWindow(child=text, min_content_height=160, has_frame=True)

        def save() -> None:
            content = text.get_buffer().props.text
            if title.get_text().strip() or content.strip():
                button.popdown()
                arguments = GLib.Variant("(ss)", (title.get_text(), content))
                self._call("SaveNote", arguments, _SAVE_TIMEOUT_MS, saved)

        def saved(reply: dict[str, Any]) -> None:
            if self._show_saved(reply):
                title.set_text("")
                text.get_buffer().set_text("")

        button = self._popover(_("New note"), _("Save"), save, title, frame)
        return button

    def _show_saved(self, reply: dict[str, Any]) -> bool:
        path = str(reply.get("path", ""))
        message = (
            _("Saved as {file}").format(file=Path(path).name)
            if path
            else str(reply.get("error", _("It could not be saved.")))
        )
        self._saved.set_text(message)
        announce(self, message, important=not path)
        return bool(path)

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
            page = cite.get("page")
            page = page if isinstance(page, int) else 0
            title = f"[{cite.get('id')}] {Path(path).name}"
            if page:
                title = _("{file}, page {n}").format(file=title, n=page)
            name = Gtk.Label(label=title, xalign=0.0, wrap=True)
            name.add_css_class("file-name-label")
            row.append(name)
            snippet = Gtk.Label(xalign=0.0, wrap=True, lines=2)
            snippet.set_text(str(cite.get("snippet", "")))
            snippet.set_ellipsize(Pango.EllipsizeMode.END)
            snippet.add_css_class("file-meta-label")
            row.append(snippet)
            if url := str(cite.get("url", "")):
                origin = Gtk.Label(label=url, xalign=0.0, ellipsize=Pango.EllipsizeMode.END)
                origin.add_css_class("file-meta-label")
                row.append(origin)
            btn = Gtk.Button(child=row, tooltip_text=shown)
            btn.add_css_class("ask-source")
            btn.update_property(
                [Gtk.AccessibleProperty.LABEL],
                [_("Open {file}").format(file=f"{shown}, {title}" if page else shown)],
            )
            btn.connect(
                "clicked", lambda b, p=path, n=page: open_page(b, p, n) if n else open_file(b, p)
            )
            self._sources.append(btn)
        self._sources_title.set_visible(self._sources.get_first_child() is not None)
