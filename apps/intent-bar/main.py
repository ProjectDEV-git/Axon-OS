"""Entry point for the Axon OS Intent Bar application."""

from __future__ import annotations

import importlib.util
import os
import sys

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Adw, Gio

_pkg_dir = os.path.dirname(os.path.abspath(__file__))
_spec = importlib.util.spec_from_file_location(
    "intent_bar",
    os.path.join(_pkg_dir, "__init__.py"),
    submodule_search_locations=[_pkg_dir],
)
assert _spec is not None and _spec.loader is not None
_pkg = importlib.util.module_from_spec(_spec)
sys.modules["intent_bar"] = _pkg
_spec.loader.exec_module(_pkg)

from intent_bar.ollama_client import OllamaClient
from intent_bar.spaces_manager import SpacesManager
from intent_bar.ui.window import IntentBarWindow


class IntentBarApp(Adw.Application):
    """The top-level Adwaita application for Intent Bar."""

    def __init__(self) -> None:
        super().__init__(
            application_id="io.github.axon_os.IntentBar",
            flags=Gio.ApplicationFlags.FLAGS_NONE,
        )
        self._ollama = OllamaClient()
        self._spaces = SpacesManager()

    def do_activate(self) -> None:  # type: ignore[override]
        window = IntentBarWindow(
            ollama_client=self._ollama,
            spaces_manager=self._spaces,
        )
        window.set_application(self)
        window.present()

    def do_shutdown(self) -> None:  # type: ignore[override]
        self._ollama.close()
        super().do_shutdown()


if __name__ == "__main__":
    app = IntentBarApp()
    sys.exit(app.run(sys.argv))
