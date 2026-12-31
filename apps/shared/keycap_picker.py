"""The keycap set picker, shared by Axon Preferences and the welcome screen."""

from __future__ import annotations

import gi

gi.require_version("Gtk", "4.0")
from axon_gtk_utils import shell_settings
from gi.repository import Gio, Gtk
from i18n import N_, _

# Keycap sets: (setting value, name, (base, accent, mod) key colours, nearest
# GNOME accent for apps Axon doesn't theme). The colours are the "keycaps" group
# in theme/tokens/axon-tokens.json; a test keeps them in sync.
KEYCAPS: list[tuple[str, str, tuple[str, str, str], str]] = [
    ("classic", N_("Classic"), ("#EDE6D6", "#C9452A", "#3A3F4A"), "red"),
    ("harbour", N_("Harbour"), ("#E4E9EF", "#F2C14E", "#22304F"), "yellow"),
    ("blossom", N_("Blossom"), ("#F7E4E8", "#C2476B", "#7D4A5C"), "pink"),
    ("matcha", N_("Matcha"), ("#EFF1E0", "#A9C25D", "#46583A"), "green"),
    ("espresso", N_("Espresso"), ("#EBE0D0", "#D79A55", "#4A3428"), "orange"),
    ("polar", N_("Polar"), ("#F3F5F7", "#1F6FB2", "#5A6875"), "blue"),
    ("grape", N_("Grape"), ("#E9E3F5", "#F2A154", "#3D2F5E"), "purple"),
    ("sunset", N_("Sunset"), ("#FBE3CB", "#F08A52", "#5A3A5E"), "orange"),
    ("mono", N_("Mono"), ("#EFEFEC", "#FFD400", "#2E2E2E"), "yellow"),
    ("arcade", N_("Arcade"), ("#34363E", "#7FD1AE", "#1F2025"), "teal"),
    ("phosphor", N_("Phosphor"), ("#2B3A32", "#6BE38C", "#18211C"), "green"),
    ("lava", N_("Lava"), ("#3B3231", "#FF8A5C", "#221C1C"), "orange"),
]
SWATCH_COLUMNS = 6

# Each swatch is three flat bands, one per key colour
_SWATCH_CSS = "".join(
    f".keycaps-swatch-{key} {{ background: linear-gradient(to right, {base} 33%, "
    f"{accent} 33%, {accent} 67%, {mod} 67%); min-width: 32px; min-height: 28px; "
    "padding: 0; border-radius: 6px; border: 1px solid alpha(@window_fg_color, 0.35); }\n"
    f".keycaps-swatch-{key}:checked {{ box-shadow: 0 0 0 2px @window_bg_color, "
    "0 0 0 4px @window_fg_color; }\n"
    for key, _name, (base, accent, mod), _gnome in KEYCAPS
)


def keycaps_name(keycaps: str) -> str:
    """The translated name of a keycap set."""
    return next((_(name) for key, name, _c, _g in KEYCAPS if key == keycaps), "")


def gnome_settings(schema_id: str, key: str) -> Gio.Settings | None:
    """The GNOME settings for schema_id, or None if this system lacks the key.

    Reading a key that doesn't exist aborts the app, so callers check here first
    (accent-color, for one, only exists from GNOME 47).
    """
    source = Gio.SettingsSchemaSource.get_default()
    schema = source.lookup(schema_id, True) if source else None
    if schema is None or not schema.has_key(key):
        return None
    return Gio.Settings.new_full(schema, None, None)


def match_wallpaper(background: Gio.Settings, keycaps: str) -> None:
    """Switch an Axon wallpaper to the one for this keycap set; leave any other alone."""
    for key, style in (("picture-uri", "light"), ("picture-uri-dark", "dark")):
        folder, _slash, name = background.get_string(key).rpartition("/")
        # axon-neural-*: the default up to v1.2.1
        if not name.startswith(("axon-keycaps-", "axon-neural-")):
            continue
        uri = f"{folder}/axon-keycaps-{keycaps}-{style}.png"
        if Gio.File.new_for_uri(uri).query_exists(None):
            background.set_string(key, uri)


class KeycapPicker(Gtk.Grid):
    """One swatch per keycap set: one choice, applied at once to the whole desktop."""

    def __init__(self, shell: Gio.Settings) -> None:
        super().__init__(column_spacing=10, row_spacing=10, valign=Gtk.Align.CENTER)
        self._shell = shell
        provider = Gtk.CssProvider()
        provider.load_from_string(_SWATCH_CSS)
        Gtk.StyleContext.add_provider_for_display(
            self.get_display(), provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 2
        )
        self.buttons: dict[str, Gtk.ToggleButton] = {}
        first: Gtk.ToggleButton | None = None
        for i, (key, name, _colours, _gnome) in enumerate(KEYCAPS):
            button = Gtk.ToggleButton()
            button.add_css_class(f"keycaps-swatch-{key}")
            button.set_tooltip_text(_(name))
            button.update_property([Gtk.AccessibleProperty.LABEL], [_(name)])
            if first is None:
                first = button
            else:
                button.set_group(first)
            self.attach(button, i % SWATCH_COLUMNS, i // SWATCH_COLUMNS, 1, 1)
            self.buttons[key] = button
        self._show_current()
        for key, button in self.buttons.items():
            button.connect("toggled", self._on_toggled, key)
        # The set can also change from the other picker or from gsettings
        handler = shell.connect("changed::keycaps", self._show_current)
        self.connect("destroy", lambda *_args: shell.disconnect(handler))

    def _show_current(self, *_args: object) -> None:
        button = self.buttons.get(self._shell.get_string("keycaps"))
        if button is not None:
            button.set_active(True)

    def _on_toggled(self, button: Gtk.ToggleButton, key: str) -> None:
        if not button.get_active() or self._shell.get_string("keycaps") == key:
            return
        self._shell.set_string("keycaps", key)
        gnome = gnome_settings("org.gnome.desktop.interface", "accent-color")
        if gnome is not None:
            gnome.set_string("accent-color", next(g for k, _n, _c, g in KEYCAPS if k == key))
        background = gnome_settings("org.gnome.desktop.background", "picture-uri-dark")
        if background is not None:
            match_wallpaper(background, key)


def keycap_picker() -> KeycapPicker | None:
    """A picker on the real shell settings, or None where the Shell extension is missing."""
    shell = shell_settings()
    return KeycapPicker(shell) if shell is not None else None
