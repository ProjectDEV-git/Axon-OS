"""The welcome app's "What will you use this computer for?" step."""

from __future__ import annotations

import subprocess
import sys
import threading
from collections.abc import Callable
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Gio, GLib, Gtk

for _base in (Path(__file__).resolve().parents[2], Path(__file__).resolve().parents[1]):
    if (_base / "services").is_dir():
        sys.path.insert(0, str(_base / "services"))
        sys.path.insert(0, str(_base / "services" / "axon-gaming"))
        break
import catalog_installer
import gaming_setup
import purposes
from catalog import Catalog, load_catalog
from i18n import _


def default_browser() -> str:
    """Desktop file of the web browser, or "" when there is none."""
    app = Gio.AppInfo.get_default_for_uri_scheme("https")
    return (app.get_id() or "") if app is not None else ""


class PurposePage(Gtk.Box):
    """Pick what the computer is for; that sets the Spaces, the taskbar and the apps."""

    def __init__(
        self,
        on_back: Callable[[], None],
        on_next: Callable[[list[str]], None],
        settings: Gio.Settings | None = None,
        gnome_shell: Gio.Settings | None = None,
        catalog: Catalog | None = None,
        online: Callable[[], bool] = catalog_installer.is_online,
        launch: Callable[[list[str]], None] | None = None,
        browser: Callable[[], str] = default_browser,
    ) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self._catalog = catalog or load_catalog()
        self._shell = settings
        self._gnome_shell = gnome_shell
        self._launch = launch or self._spawn
        self._browser = browser
        self._on_next = on_next
        self._is_online = False
        for side in ("top", "bottom", "start", "end"):
            getattr(self, f"set_margin_{side}")(24)

        title = Gtk.Label(label=_("What will you use this computer for?"), xalign=0, wrap=True)
        title.add_css_class("title-2")
        self.append(title)
        self.append(
            Gtk.Label(
                label=_(
                    "Pick any that fit. This sets up your Spaces, taskbar and apps, "
                    "and you can change all of it later."
                ),
                wrap=True,
                xalign=0,
            )
        )

        self.purpose_checks: dict[str, Gtk.CheckButton] = {}
        for purpose in purposes.PURPOSES:
            check = Gtk.CheckButton()
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            name = Gtk.Label(label=_(purpose.name), xalign=0)
            name.add_css_class("heading")
            summary = Gtk.Label(label=_(purpose.summary), xalign=0, wrap=True)
            summary.add_css_class("dim-label")
            box.append(name)
            box.append(summary)
            check.set_child(box)
            check.connect("toggled", self._on_purpose_toggled)
            self.purpose_checks[purpose.id] = check
            self.append(check)

        self._apps_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, visible=False)
        heading = Gtk.Label(label=_("Apps to install"), xalign=0, margin_top=8)
        heading.add_css_class("heading")
        self._apps_box.append(heading)
        self.app_checks: dict[str, Gtk.CheckButton] = {}
        for item_id in dict.fromkeys(i for p in purposes.PURPOSES for i, _pin in p.apps):
            item = self._catalog.items[item_id]
            size = GLib.format_size(item.size_mb * 1_000_000)
            check = Gtk.CheckButton(label=f"{item.name} ({size})", tooltip_text=item.summary)
            self.app_checks[item_id] = check
            self._apps_box.append(check)
        self.append(self._apps_box)

        nav = Gtk.Box(spacing=12, halign=Gtk.Align.CENTER, margin_top=12)
        back = Gtk.Button(label=_("← Back"))
        back.connect("clicked", lambda _b: on_back())
        skip = Gtk.Button(label=_("Skip"))
        skip.connect("clicked", lambda _b: on_next([]))
        self._continue = Gtk.Button(label=_("Continue →"), sensitive=False)
        self._continue.add_css_class("suggested-action")
        self._continue.connect("clicked", lambda _b: self.apply())
        for button in (back, skip, self._continue):
            nav.append(button)
        self.append(nav)

        def work() -> None:
            GLib.idle_add(self.set_online, online())

        threading.Thread(target=work, daemon=True).start()

    def chosen(self) -> list[purposes.Purpose]:
        return purposes.pick(i for i, c in self.purpose_checks.items() if c.get_active())

    def chosen_apps(self) -> list[str]:
        if not self._is_online:
            return []
        return [i for i, c in self.app_checks.items() if c.get_visible() and c.get_active()]

    def set_online(self, online: bool) -> bool:
        self._is_online = online
        self._show_apps()
        return False

    def _on_purpose_toggled(self, check: Gtk.CheckButton) -> None:
        for purpose in self.chosen():
            if check is self.purpose_checks[purpose.id] and purpose.apps:
                self.app_checks[purpose.apps[0][0]].set_active(True)
        self._continue.set_sensitive(bool(self.chosen()))
        self._show_apps()

    def _show_apps(self) -> None:
        offered = {item for purpose in self.chosen() for item, _pin in purpose.apps}
        for item_id, check in self.app_checks.items():
            check.set_visible(item_id in offered)
        self._apps_box.set_visible(self._is_online and bool(offered))

    def apply(self) -> None:
        """Set the Spaces and the taskbar, start the downloads and move on."""
        chosen = self.chosen()
        apps = self.chosen_apps()
        if self._shell is not None:
            palette = self._shell.get_default_value("spaces").unpack()
            wanted = purposes.spaces_for(chosen, palette)
            self._shell.set_value("spaces", GLib.Variant("a(ss)", wanted))
        if self._gnome_shell is not None:
            pins = purposes.taskbar_for(
                chosen, self._gnome_shell.get_strv("favorite-apps"), apps, self._browser()
            )
            self._gnome_shell.set_strv("favorite-apps", pins)
        argv = gaming_setup.install_argv(apps)
        if argv is not None:
            self._launch(argv)
        self._on_next([purpose.id for purpose in chosen])

    @staticmethod
    def _spawn(argv: list[str]) -> None:
        subprocess.Popen(  # nosec B603 - our own command, ids come from the catalog
            argv, start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
        )
