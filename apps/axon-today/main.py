#!/usr/bin/env python3
"""Axon Today: entry point."""

import sys
from pathlib import Path

# Add the directory containing main.py to sys.path to resolve internal imports
sys.path.insert(0, str(Path(__file__).parent.resolve()))

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Adw
from ui import TodayWindow


class TodayApp(Adw.Application):
    def __init__(self):
        super().__init__(application_id="org.axonos.Today")
        self._window = None

    def do_activate(self):
        if self._window is None:
            self._window = TodayWindow(self)
        self._window.present()


app = TodayApp()

if __name__ == "__main__":
    sys.exit(app.run(sys.argv))
