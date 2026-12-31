"""Small GTK helpers shared by the Axon apps.

Apps add ``apps/shared`` to ``sys.path`` and import this module; it sits next
to the apps in the source tree, the .deb and install.sh layouts.
"""

from __future__ import annotations

import os
import re
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any, cast

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk

# services/ is beside apps/ (source tree, .deb) or inside the install dir.
for _base in (Path(__file__).resolve().parents[2], Path(__file__).resolve().parents[1]):
    if (_base / "services").is_dir():
        if str(_base / "services") not in sys.path:
            sys.path.insert(0, str(_base / "services"))
        break
from ui_logic import fit_to_screen


def monitor_size(display: Gdk.Display | None = None) -> tuple[int, int]:
    """Logical size of the first monitor, or (0, 0) when unknown.

    GTK4 has no portable work-area API (Wayland hides it), so callers keep a
    margin for panels and docks.
    """
    display = display or Gdk.Display.get_default()
    if display is None:
        return 0, 0
    monitors = display.get_monitors()
    item = monitors.get_item(0) if monitors.get_n_items() else None
    if item is None:
        return 0, 0
    monitor = cast(Gdk.Monitor, item)
    geometry = monitor.get_geometry()
    return int(geometry.width), int(geometry.height)


def fit_default_size(window: Gtk.Window, width: int, height: int) -> tuple[int, int]:
    """``set_default_size`` clamped so the window fits a small screen.

    Targets include 1366×768 at 100% and 1280×800 at 125% (1024×640 logical).
    """
    mon_w, mon_h = monitor_size(window.get_display())
    size = (fit_to_screen(width, mon_w), fit_to_screen(height, mon_h))
    window.set_default_size(*size)
    return size


# ── Shared stylesheet loading ──────────────────────────────────────────────

SHARED_DIR = Path(__file__).resolve().parent
TOKEN_FILES = {
    "dark": "axon-design-tokens.css",
    "light": "axon-design-tokens-light.css",
    "high-contrast": "axon-design-tokens-hc.css",
}
BASE_CSS = "axon-base.css"
KEYCAPS_DIR = SHARED_DIR / "keycaps"
DEFAULT_KEYCAPS = "classic"
_tokens_provider: Gtk.CssProvider | None = None
_keycaps_provider: Gtk.CssProvider | None = None
_keycaps_loaded = ""
_shell_settings: Any = None
_tokens_variant = ""
_loaded_app_css: set[str] = set()


def token_variant(dark: bool, high_contrast: bool) -> str:
    """Token file variant for the system appearance."""
    if high_contrast:
        return "high-contrast"
    return "dark" if dark else "light"


def keycaps_file(keycaps: str, variant: str) -> Path | None:
    """The GTK colours of a keycap set; unknown names fall back to Classic.

    High contrast has one palette for every set, so it returns None.
    """
    if variant == "high-contrast":
        return None
    path = KEYCAPS_DIR / f"{keycaps}-{variant}.css"
    return path if path.is_file() else KEYCAPS_DIR / f"{DEFAULT_KEYCAPS}-{variant}.css"


def shell_settings() -> Gio.Settings | None:
    """The Shell extension's settings, or None where they lack the keycaps key."""
    global _shell_settings
    if _shell_settings is None:
        try:
            sys.path.insert(0, str(SHARED_DIR.parent / "axon-settings"))
            from shell_settings import load_shell_settings

            _shell_settings = load_shell_settings() or False
            # An older installed schema has no such key, and reading it would abort
            if _shell_settings and not _shell_settings.props.settings_schema.has_key("keycaps"):
                _shell_settings = False
            if _shell_settings:
                _shell_settings.connect("changed::keycaps", _apply_token_variant)
        except Exception:  # no schema: keep the default set
            _shell_settings = False
    return _shell_settings or None


def _keycaps_setting() -> str:
    """The keycap set chosen in Axon Preferences (the Shell's keycaps key)."""
    shell = shell_settings()
    return str(shell.get_string("keycaps")) if shell else DEFAULT_KEYCAPS


def dark_colours(keycaps: str = "") -> dict[str, str]:
    """A keycap set's dark colours by name (the chosen set by default).

    For what CSS can't style, such as the terminal, which is dark in every style.
    """
    path = keycaps_file(keycaps or _keycaps_setting(), "dark")
    assert path is not None  # only high contrast has no file
    return dict(re.findall(r"@define-color (\w+) ([^;]+);", path.read_text(encoding="utf-8")))


def logo(*css_classes: str) -> Gtk.Image:
    """The Axon mark. CSS sizes it with -gtk-icon-size and colours it."""
    image = Gtk.Image(icon_name="axon-os-symbolic", accessible_role=Gtk.AccessibleRole.PRESENTATION)
    for css_class in css_classes:
        image.add_css_class(css_class)
    return image


def _apply_token_variant(*_args: object) -> None:
    """(Re)load the token and keycap files that match the appearance right now."""
    global _tokens_variant, _keycaps_loaded
    if _tokens_provider is None:
        return
    manager = Adw.StyleManager.get_default()
    variant = token_variant(manager.get_dark(), manager.get_high_contrast())
    if variant != _tokens_variant:
        _tokens_provider.load_from_path(str(SHARED_DIR / TOKEN_FILES[variant]))
        _tokens_variant = variant
    if _keycaps_provider is not None:
        path = keycaps_file(_keycaps_setting(), variant)
        if str(path or "") != _keycaps_loaded:
            if path is None:
                _keycaps_provider.load_from_string("")
            else:
                _keycaps_provider.load_from_path(str(path))
            _keycaps_loaded = str(path or "")


def install_axon_style(display: Gdk.Display | None = None) -> None:
    """Install the design tokens, the keycap set and the shared base style once.

    Every Axon window calls this (load_app_css does it for apps with their
    own stylesheet). The token variant follows the system appearance through
    Adw.StyleManager (light, dark, high contrast) and the keycap set follows Axon
    Preferences; both are swapped live when they change.
    """
    global _tokens_provider, _keycaps_provider
    display = display or Gdk.Display.get_default()
    if display is None or _tokens_provider is not None:
        return
    _tokens_provider = Gtk.CssProvider()
    Gtk.StyleContext.add_provider_for_display(
        display, _tokens_provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
    )
    # Added after the tokens, so its @define-color lines win
    _keycaps_provider = Gtk.CssProvider()
    Gtk.StyleContext.add_provider_for_display(
        display, _keycaps_provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
    )
    _apply_token_variant()
    # Shared press feedback and type details, under each app's own CSS
    base = Gtk.CssProvider()
    base.load_from_path(str(SHARED_DIR / BASE_CSS))
    Gtk.StyleContext.add_provider_for_display(
        display, base, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
    )
    manager = Adw.StyleManager.get_default()
    manager.connect("notify::dark", _apply_token_variant)
    manager.connect("notify::high-contrast", _apply_token_variant)


def load_app_css(css_path: Path, display: Gdk.Display | None = None) -> None:
    """Install the Axon style (see install_axon_style), then one app stylesheet.

    App CSS refers to colours as ``@axon_*`` (see apps/shared/
    axon-design-tokens.css, generated from theme/tokens/axon-tokens.json).
    Each file loads once.
    """
    display = display or Gdk.Display.get_default()
    if display is None:
        return
    install_axon_style(display)
    key = str(css_path)
    if key in _loaded_app_css:
        return
    provider = Gtk.CssProvider()
    provider.load_from_path(key)
    Gtk.StyleContext.add_provider_for_display(
        display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 1
    )
    _loaded_app_css.add(key)


def close_on_escape(window: Gtk.Window) -> None:
    """Let Escape close a secondary window, as GNOME dialogs do."""
    keys = Gtk.EventControllerKey()

    def on_key(_ctrl: Gtk.EventControllerKey, keyval: int, _code: int, _state: object) -> bool:
        if keyval == Gdk.KEY_Escape:
            window.close()
            return True
        return False

    keys.connect("key-pressed", on_key)
    window.add_controller(keys)


_a11y_bus: bool | None = None


def accessibility_bus_available() -> bool:
    """True when the AT-SPI accessibility bus answers (cached).

    GTK 4.14's announce() crashes when there is no accessibility bus (seen
    with no session bus at all), so announcements are only sent when the bus
    is there and GTK_A11Y isn't "none".
    """
    global _a11y_bus
    if _a11y_bus is None:
        _a11y_bus = False
        if os.environ.get("GTK_A11Y", "") != "none":
            try:
                bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
                bus.call_sync(
                    "org.a11y.Bus",
                    "/org/a11y/bus",
                    "org.a11y.Bus",
                    "GetAddress",
                    None,
                    GLib.VariantType.new("(s)"),
                    Gio.DBusCallFlags.NONE,
                    500,
                    None,
                )
                _a11y_bus = True
            except Exception:
                _a11y_bus = False
    return _a11y_bus


def announce(widget: Gtk.Widget, text: str, important: bool = False) -> None:
    """Ask screen readers to read *text* (GTK 4.14+; a no-op on older GTK)."""
    if not text or not hasattr(widget, "announce") or not accessibility_bus_available():
        return
    priority = (
        Gtk.AccessibleAnnouncementPriority.HIGH
        if important
        else Gtk.AccessibleAnnouncementPriority.MEDIUM
    )
    widget.announce(text, priority)


def open_file(widget: Gtk.Widget, path: str) -> None:
    """Open *path* in the user's default app."""
    gfile = Gio.File.new_for_path(path)
    launcher_cls = getattr(Gtk, "FileLauncher", None)
    root = widget.get_root()
    try:
        if launcher_cls is not None:
            launcher_cls.new(gfile).launch(root if isinstance(root, Gtk.Window) else None, None)
        else:
            Gio.AppInfo.launch_default_for_uri(gfile.get_uri(), None)
    except GLib.Error:
        pass  # best effort: no app opens this type, or the file is gone


def open_page(widget: Gtk.Widget, path: str, page: int) -> None:
    """Open a PDF at *page* if its default viewer can do that, else just open the file."""
    app = Gio.AppInfo.get_default_for_type("application/pdf", False)
    viewer = Path(app.get_executable() or "").name if app else ""
    option = {"evince": "--page-index", "papers": "--page-index", "okular": "--page"}.get(viewer)
    if page < 1 or not path.lower().endswith(".pdf") or not option:
        open_file(widget, path)
        return
    try:
        Gio.Subprocess.new([viewer, f"{option}={page}", path], Gio.SubprocessFlags.NONE)
    except GLib.Error:
        open_file(widget, path)


def allow_cpu_only(callback: Callable[[bool], None], seconds: int = 120) -> None:
    """Ask Brain to allow the Speed model on the CPU while game mode has the AI paused.

    This is "Run anyway": it never uses the GPU. *callback* gets True once Brain
    agreed, on the GTK thread; the call itself does not block.
    """

    def done(conn: Gio.DBusConnection, result: Gio.AsyncResult) -> None:
        try:
            ok = bool(conn.call_finish(result).unpack()[0])
        except GLib.Error:
            ok = False
        callback(ok)

    try:
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        bus.call(
            "org.axonos.Brain",
            "/org/axonos/Brain",
            "org.axonos.Brain",
            "AllowCpuOnly",
            GLib.Variant("(u)", (seconds,)),
            None,
            Gio.DBusCallFlags.NONE,
            5000,
            None,
            done,
        )
    except GLib.Error:
        callback(False)
