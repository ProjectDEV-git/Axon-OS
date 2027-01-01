"""Tests for the Axon Settings preferences window and shell settings helper."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from tests.gtk_helpers import ROOT, load_module, pump, require_gtk

Gtk, Adw, GLib = require_gtk()
from gi.repository import Gdk, Gio

shell_settings = load_module("axon_shell_settings", "apps/axon-settings/shell_settings.py")
prefs = load_module("axon_preferences_window", "apps/axon-settings/preferences_window.py")
import keycap_picker  # on sys.path once the preferences window is loaded

SCHEMA_DIR = ROOT / "shell" / "axon-shell" / "schemas"


def memory_settings() -> Any:
    source = Gio.SettingsSchemaSource.new_from_directory(str(SCHEMA_DIR), None, False)
    schema = source.lookup(shell_settings.SCHEMA_ID, False)
    return Gio.Settings.new_full(schema, Gio.memory_settings_backend_new(), None)


def test_schema_dirs_order(tmp_path: Path) -> None:
    dirs = shell_settings.schema_dirs(home=tmp_path, data_dirs="/a:/b")
    assert dirs[0] == tmp_path / ".local/share/gnome-shell/extensions/axon-shell@axon-os/schemas"
    assert Path("/a/gnome-shell/extensions/axon-shell@axon-os/schemas") in dirs
    assert dirs[-1] == SCHEMA_DIR


def test_load_from_checkout() -> None:
    settings = shell_settings.load_shell_settings([SCHEMA_DIR])
    assert settings is not None
    assert "auto-route-windows" in settings.props.settings_schema.list_keys()


def test_load_missing(tmp_path: Path) -> None:
    assert shell_settings.load_shell_settings([tmp_path]) is None


def test_describe_rule() -> None:
    assert shell_settings.describe_rule("gimp", "__never__") == ("gimp", "Never moved")
    assert shell_settings.describe_rule("firefox", "Web") == ("firefox", "Always goes to Web")


def test_rules_listed_and_removable() -> None:
    settings = memory_settings()
    settings.set_value(
        "space-rules", GLib.Variant("a{ss}", {"firefox": "Web", "gimp": "__never__"})
    )
    win = prefs.PreferencesWindow(shell_settings=settings)
    pump(GLib)
    assert len(win._rule_rows) == 2
    win._remove_rule("gimp")
    pump(GLib)
    assert dict(settings.get_value("space-rules").unpack()) == {"firefox": "Web"}
    assert len(win._rule_rows) == 1
    win.destroy()


def test_without_extension_shows_explanation(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(prefs, "load_shell_settings", lambda: None)
    win = prefs.PreferencesWindow()
    assert win._shell is None
    win.destroy()


def test_privacy_switches_write_context_settings(tmp_path: Path) -> None:
    import context_settings

    path = tmp_path / "context.json"
    win = prefs.PreferencesWindow(shell_settings=memory_settings(), context_path=path)
    win._context_switches["share_clipboard"].set_active(False)
    assert context_settings.load_settings(path).share_clipboard is False
    win._context_master.set_active(False)
    loaded = context_settings.load_settings(path)
    assert loaded.share_context is False
    assert not win._context_switches["share_open_files"].get_sensitive()
    win.destroy()


def test_downloads_are_searched_only_when_turned_on(tmp_path: Path) -> None:
    import context_settings

    path = tmp_path / "context.json"
    win = prefs.PreferencesWindow(shell_settings=memory_settings(), context_path=path)
    assert not win._downloads_row.get_active()
    win._context_switches["share_clipboard"].set_active(False)
    win._downloads_row.set_active(True)
    assert context_settings.switch_on("index_downloads", path, default=False)
    assert context_settings.load_settings(path).share_clipboard is False
    win.destroy()


def test_always_allowed_commands_listed_and_cleared(tmp_path: Path) -> None:
    import command_approvals

    path = tmp_path / "approved.json"
    command_approvals.add_approval("df -h", path)
    command_approvals.add_approval("uptime", path)
    win = prefs.PreferencesWindow(
        shell_settings=memory_settings(), context_path=tmp_path / "c.json", approvals_path=path
    )
    assert [r.get_title() for r in win._approval_rows] == ["uptime", "df -h"]
    win._remove_approval("uptime")
    assert command_approvals.load_approvals(path) == ["df -h"]
    win._clear_approvals()
    assert command_approvals.load_approvals(path) == []
    assert [r.get_title() for r in win._approval_rows] == ["None"]
    win.destroy()


def test_escape_closes_preferences(tmp_path: Path) -> None:
    win = prefs.PreferencesWindow(
        shell_settings=memory_settings(),
        context_path=tmp_path / "c.json",
        approvals_path=tmp_path / "a.json",
    )
    closed: list[bool] = []
    win.connect("close-request", lambda _w: closed.append(True) or False)
    win.present()
    pump(GLib)
    controllers = win.observe_controllers()
    keys = [controllers.get_item(i) for i in range(controllers.get_n_items())]
    key_ctrl = next(c for c in keys if isinstance(c, Gtk.EventControllerKey))
    key_ctrl.emit("key-pressed", Gdk.KEY_Escape, 0, 0)
    assert closed == [True]


def test_keycap_swatches_match_the_tokens() -> None:
    import json

    tokens = json.loads((ROOT / "theme" / "tokens" / "axon-tokens.json").read_text())
    sets = {k: v for k, v in tokens["keycaps"].items() if not k.startswith("$")}
    assert [key for key, *_rest in keycap_picker.KEYCAPS] == list(sets)
    for key, _name, fills, _gnome in keycap_picker.KEYCAPS:
        assert fills == (sets[key]["base"], sets[key]["accent"], sets[key]["mod"]), key


def test_wallpaper_follows_the_keycaps_unless_the_user_chose_their_own(tmp_path: Path) -> None:
    source = Gio.SettingsSchemaSource.get_default()
    schema = source.lookup("org.gnome.desktop.background", True) if source else None
    if schema is None:
        pytest.skip("GNOME desktop schemas not installed")
    background = Gio.Settings.new_full(schema, Gio.memory_settings_backend_new(), None)
    for style in ("light", "dark"):
        (tmp_path / f"axon-keycaps-grape-{style}.png").touch()
    folder = tmp_path.as_uri()

    background.set_string("picture-uri", f"{folder}/axon-neural-light.png")
    background.set_string("picture-uri-dark", "file:///home/me/cat.png")
    keycap_picker.match_wallpaper(background, "grape")
    assert background.get_string("picture-uri") == f"{folder}/axon-keycaps-grape-light.png"
    assert background.get_string("picture-uri-dark") == "file:///home/me/cat.png"

    keycap_picker.match_wallpaper(background, "missing")  # no such file: keep a working wallpaper
    assert background.get_string("picture-uri") == f"{folder}/axon-keycaps-grape-light.png"


def test_appearance_choices_write_the_shell_keys(tmp_path: Path) -> None:
    settings = memory_settings()
    win = prefs.PreferencesWindow(
        shell_settings=settings,
        context_path=tmp_path / "c.json",
        approvals_path=tmp_path / "a.json",
    )
    assert win._keycap_buttons["classic"].get_active()
    win._keycap_buttons["matcha"].set_active(True)
    assert settings.get_string("keycaps") == "matcha"
    assert not win._keycap_buttons["classic"].get_active()  # one choice at a time
    settings.set_string("keycaps", "grape")  # changed elsewhere, such as the welcome page
    assert win._keycap_buttons["grape"].get_active()
    assert settings.get_string("keycaps") == "grape"
    # Every choice must be one the schema accepts, or the write is dropped
    for row, key, choices in (
        (win._key_shape_row, "key-shape", prefs.KEY_SHAPES),
        (win._taskbar_row, "taskbar-style", prefs.TASKBAR_STYLES),
    ):
        for index, choice in enumerate(choices):
            row.set_selected(index)
            assert settings.get_string(key) == choice[0]
    win.destroy()


def test_gaming_switches_write_settings(tmp_path: Path) -> None:
    import gaming_settings

    path = tmp_path / "gaming.json"
    win = prefs.PreferencesWindow(
        shell_settings=memory_settings(),
        context_path=tmp_path / "c.json",
        approvals_path=tmp_path / "a.json",
        gaming_path=path,
    )
    switches = win._gaming_switches
    assert switches["pause_ai"].get_active() and not switches["use_cloud"].get_active()
    switches["use_cloud"].set_active(True)
    switches["pause_indexing"].set_active(False)
    assert gaming_settings.load(path) == {
        "pause_ai": True,
        "use_cloud": True,
        "pause_indexing": False,
        "steam_games": True,
        "gpu_optimisations": False,
    }
    # The cloud option only makes sense while AI is paused
    switches["pause_ai"].set_active(False)
    assert not switches["use_cloud"].get_sensitive()
    assert gaming_settings.load(path)["pause_ai"] is False
    win.destroy()


def test_spaces_can_be_renamed_added_and_removed() -> None:
    settings = memory_settings()
    settings.set_value("spaces", GLib.Variant("a(ss)", [("Web", "#59cbcf"), ("Chat", "#64c48c")]))
    settings.set_value("space-rules", GLib.Variant("a{ss}", {"firefox": "Web"}))
    win = prefs.PreferencesWindow(shell_settings=settings)

    def names() -> list[str]:
        pump(GLib)
        return [name for name, _color in settings.get_value("spaces").unpack()]

    win._rename_space(0, "Net")
    assert names() == ["Net", "Chat"]
    assert settings.get_value("space-rules").unpack() == {"firefox": "Net"}
    win._rename_space(0, "chat")
    assert names() == ["Net", "Chat"]
    win._add_space()
    assert names() == ["Net", "Chat", "Space 3"]
    assert len(win._space_rows) == 4
    win._move_space_up(2)
    assert names() == ["Net", "Space 3", "Chat"]
    assert settings.get_value("space-rules").unpack() == {"firefox": "Net"}
    win._move_space_up(2)
    win._remove_space(0)
    assert names() == ["Chat", "Space 3"]
    assert settings.get_value("space-rules").unpack() == {}
    colour = Gdk.RGBA()
    colour.parse("#102030")
    win._recolor_space(0, colour)
    assert settings.get_value("spaces").unpack()[0] == ("Chat", "#102030")
    win._remove_space(0)
    win._remove_space(0)
    assert names() == ["Space 3"]
    win.destroy()
