"""The welcome app's question about what the computer is for."""

from __future__ import annotations

from typing import Any

import pytest

from tests.gtk_helpers import load_module, pump, require_gtk
from tests.test_ui_preferences import memory_settings

Gtk, Adw, GLib = require_gtk()
module = load_module("axon_purpose_page", "apps/axon-welcome/purpose_page.py")


class Taskbar:
    def __init__(self) -> None:
        self.pins = ["axon-welcome.desktop"]

    def get_strv(self, _key: str) -> list[str]:
        return self.pins

    def set_strv(self, _key: str, pins: list[str]) -> None:
        self.pins = pins


@pytest.fixture
def page() -> Any:
    calls: dict[str, Any] = {"next": [], "launched": []}
    shell, taskbar = memory_settings(), Taskbar()
    made = module.PurposePage(
        on_back=lambda: None,
        on_next=calls["next"].append,
        settings=shell,
        gnome_shell=taskbar,
        online=lambda: True,
        launch=calls["launched"].append,
        browser=lambda: "web.desktop",
    )
    made.set_online(True)
    made.calls, made.shell, made.taskbar = calls, shell, taskbar
    return made


def test_an_answer_sets_spaces_taskbar_and_apps(page: Any) -> None:
    assert not page._continue.get_sensitive()
    page.purpose_checks["study"].set_active(True)
    assert page.chosen_apps() == ["zotero"]
    page.apply()
    assert page.shell.get_value("spaces").unpack()[0][0] == "Study"
    assert page.taskbar.pins[0] == "web.desktop"
    assert "org.zotero.Zotero.desktop" in page.taskbar.pins
    assert page.calls["launched"][0][-1] == "zotero"
    assert page.calls["next"] == [["study"]]


def test_nothing_downloads_offline_or_for_an_unticked_purpose(page: Any) -> None:
    page.purpose_checks["study"].set_active(True)
    page.purpose_checks["study"].set_active(False)
    assert page.chosen_apps() == []
    page.purpose_checks["code"].set_active(True)
    page.set_online(False)
    assert page.chosen_apps() == []
    page.apply()
    assert page.calls["launched"] == []
    pump(GLib)
