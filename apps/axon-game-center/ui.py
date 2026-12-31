"""Axon Game Center window: browse, install and manage gaming apps."""

from __future__ import annotations

import platform
import shutil
import subprocess
import sys
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any, cast

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, GLib, Gtk

# Shared GTK helpers live in apps/shared next to every app
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "shared"))
from axon_gtk_utils import announce, close_on_escape, fit_default_size, load_app_css

# services/ is beside apps/ (source tree, .deb) or inside the install dir.
for _base in (Path(__file__).resolve().parents[2], Path(__file__).resolve().parents[1]):
    if (_base / "services").is_dir():
        sys.path.insert(0, str(_base / "services"))
        sys.path.insert(0, str(_base / "services" / "axon-gaming"))
        break
import catalog_installer as inst
import gaming_settings
import gpu_drivers
import playability as playability_mod
from _log_helper import resolve_logger
from catalog import (
    Catalog,
    Item,
    driver_item,
    gaming_kernel_item,
    gaming_kernel_offered,
    gaming_kernel_removal_item,
    load_catalog,
    ubuntu_codename,
)
from constants import AXON_CONFIG_DIR
from i18n import _

log = resolve_logger("axon-game-center")

PAGES = ("discover", "installed", "compatibility", "performance", "drivers")
PROTONDB_URL = "https://www.protondb.com"
ANTICHEAT_URL = "https://areweanticheatyet.com"


def gb(mb: int) -> str:
    """A download size for people: 450 MB, 1.2 GB."""
    return f"{mb} MB" if mb < 1000 else f"{mb / 1000:.1f} GB"


def find_script(name: str) -> str | None:
    """A helper script from PATH, or from the source tree's scripts/ folder."""
    found = shutil.which(name)
    if found:
        return found
    local = Path(__file__).resolve().parents[2] / "scripts" / name
    return str(local) if local.is_file() else None


def run_in_thread(work: Callable[[], object], done: Callable[[object], None]) -> None:
    """Run ``work`` off the GTK thread and hand its result to ``done`` on it."""

    def target() -> None:
        try:
            result = work()
        except Exception as exc:  # shown by the caller as "nothing found"
            log.warning("background task failed: %s", exc)
            result = None

        def finish() -> bool:
            done(result)
            return False

        GLib.idle_add(finish)

    threading.Thread(target=target, daemon=True).start()


class ItemRow(Adw.ActionRow):
    """One catalog item with the right button for its state."""

    def __init__(self, window: GameCenterWindow, item: Item, mode: str) -> None:
        super().__init__(title=item.name)
        self.item = item
        self._window = window
        self._mode = mode  # "discover" or "installed"
        sub = f"{item.summary} · {gb(item.size_mb)}"
        if item.notes:
            sub += f"\n{item.notes}"
        self.set_subtitle(GLib.markup_escape_text(sub))
        self.set_subtitle_lines(0)
        self._suffix = Gtk.Box(spacing=6, valign=Gtk.Align.CENTER)
        self.add_suffix(self._suffix)
        self.refresh()

    def _clear(self) -> None:
        child = self._suffix.get_first_child()
        while child is not None:
            nxt = child.get_next_sibling()
            self._suffix.remove(child)
            child = nxt

    def _button(
        self, label: str, callback: Callable[[], None], suggested: bool = False
    ) -> Gtk.Button:
        button = Gtk.Button(label=label, valign=Gtk.Align.CENTER)
        if suggested:
            button.add_css_class("suggested-action")
        button.update_property([Gtk.AccessibleProperty.LABEL], [f"{label}: {self.item.name}"])
        button.connect("clicked", lambda _b: callback())
        self._suffix.append(button)
        return button

    def refresh(self) -> None:
        w, item = self._window, self.item
        self._clear()
        self.remove_css_class("error")
        job = w.jobs.get(item.id)
        installed = item.id in w.installed
        if job is not None and job.state in (inst.QUEUED, inst.RUNNING):
            working = {
                "install": _("Installing…"),
                "update": _("Updating…"),
                "remove": _("Removing…"),
            }
            label = Gtk.Label(
                label=_("Waiting…") if job.state == inst.QUEUED else working.get(job.action, "")
            )
            label.add_css_class("dim-label")
            bar = Gtk.ProgressBar(valign=Gtk.Align.CENTER)
            bar.add_css_class("item-progress")
            if job.fraction:
                bar.set_fraction(job.fraction)
            else:
                bar.pulse()
            self._suffix.append(label)
            self._suffix.append(bar)
            return
        if job is not None and job.state == inst.FAILED:
            self.set_subtitle(GLib.markup_escape_text(job.message))
            self.add_css_class("error")
        if installed and self._mode == "installed":
            if self._can_open():
                self._button(_("Open"), lambda: w.open_item(item))
            self._button(_("Update"), lambda: w.queue_update(item)).set_sensitive(w.online)
            self._button(_("Remove"), lambda: w.confirm_remove(item))
        elif installed:
            label = Gtk.Label(label=_("Installed"))
            label.add_css_class("dim-label")
            self._suffix.append(label)
        elif not inst.is_supported(item):
            label = Gtk.Label(label=_("Managed by Axon OS"))
            label.add_css_class("dim-label")
            self._suffix.append(label)
        else:
            button = self._button(
                _("Retry") if job is not None and job.state == inst.FAILED else _("Install"),
                lambda: w.queue_install([item]),
                suggested=True,
            )
            button.set_sensitive(w.online)

    def _can_open(self) -> bool:
        return bool(self.item.kind == "flatpak")


class GameCenterWindow(Adw.ApplicationWindow):
    def __init__(
        self,
        catalog: Catalog | None = None,
        runner: inst.Runner = inst.run_command,
        online: Callable[[], bool] = inst.is_online,
        config_dir: Path | None = None,
        gaming_path: Path | None = None,
        detect: Callable[[], dict] | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        load_app_css(Path(__file__).resolve().parent / "main.css", self.get_display())
        self.set_title(_("Game Center"))
        fit_default_size(self, 900, 700)
        close_on_escape(self)

        self.catalog = catalog or load_catalog()
        self._runner = runner
        self._online_check = online
        self._config_dir = config_dir or Path(GLib.get_user_config_dir())
        self._gaming_path = gaming_path or AXON_CONFIG_DIR / "gaming.json"
        self._detect = detect or gpu_drivers.detect_graphics
        self.online = True
        self.installed: set[str] = set()
        self.jobs: dict[str, inst.Event] = {}
        self.runtime_present = False
        self._rows: list[ItemRow] = []
        self._open_after: set[str] = set()

        def on_job_event(event: inst.Event) -> None:
            GLib.idle_add(self._on_event, event)

        self.jobs_queue = inst.JobQueue(on_job_event, runner=runner, online=online)
        self.connect("close-request", self._on_close)

        self._stack = Adw.ViewStack()
        toolbar = Adw.ToolbarView()
        header = Adw.HeaderBar()
        switcher = Adw.ViewSwitcher(stack=self._stack, policy=Adw.ViewSwitcherPolicy.WIDE)
        header.set_title_widget(switcher)
        toolbar.add_top_bar(header)
        self._banner = Adw.Banner(title=_(inst.OFFLINE_MESSAGE))
        toolbar.add_top_bar(self._banner)
        toolbar.set_content(self._stack)
        bar = Adw.ViewSwitcherBar(stack=self._stack)
        toolbar.add_bottom_bar(bar)
        breakpoint_ = Adw.Breakpoint.new(Adw.BreakpointCondition.parse("max-width: 600sp"))
        breakpoint_.add_setter(bar, "reveal", True)
        breakpoint_.add_setter(switcher, "policy", Adw.ViewSwitcherPolicy.NARROW)
        self.add_breakpoint(breakpoint_)
        self.set_content(toolbar)

        self._add_page(self._build_discover(), "discover", _("Discover"), "system-search-symbolic")
        self._add_page(self._build_installed(), "installed", _("Installed"), "object-select-symbolic")
        self._add_page(
            self._build_compat(),
            "compatibility",
            _("Compatibility"),
            "applications-engineering-symbolic",
        )
        self._add_page(
            self._build_performance(), "performance", _("Performance"), "power-profile-performance-symbolic"
        )
        self._add_page(self._build_drivers(), "drivers", _("Drivers"), "computer-symbolic")
        self.refresh_state()

    # -- plumbing ------------------------------------------------------------

    def _add_page(self, content: Gtk.Widget, name: str, title: str, icon: str) -> None:
        scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER, vexpand=True)
        clamp = Adw.Clamp(
            maximum_size=760, margin_top=12, margin_bottom=24, margin_start=12, margin_end=12
        )
        clamp.set_child(content)
        scroll.set_child(clamp)
        page = self._stack.add_titled(scroll, name, title)
        page.set_icon_name(icon)

    def show_page(self, name: str) -> None:
        if name in PAGES:
            self._stack.set_visible_child_name(name)

    def _group(self, title: str = "", description: str = "") -> Adw.PreferencesGroup:
        return Adw.PreferencesGroup(title=title, description=description)

    def _on_close(self, *_args: object) -> bool:
        busy = [j for j in self.jobs.values() if j.state in (inst.QUEUED, inst.RUNNING)]
        if busy:
            # Keep installing after the window closes; the app stays alive until done
            log.info("window closed with %d job(s) running", len(busy))
        return False

    def refresh_state(self) -> None:
        """Re-read what is installed and whether we are online (off the GTK thread)."""

        def work() -> tuple[set[str], bool, bool]:
            online = self._online_check()
            return (
                inst.installed_ids(list(self.catalog.items.values()), self._runner),
                online,
                inst.flatpak_runtime_present(self._runner),
            )

        def done(result: object) -> None:
            if result is None:
                return
            self.installed, self.online, self.runtime_present = result  # type: ignore[misc]
            self._banner.set_revealed(not self.online)
            self._update_starter_card()
            self.refresh_rows()
            self._refresh_installed_page()

        run_in_thread(work, done)

    def refresh_rows(self) -> None:
        for row in self._rows:
            row.refresh()

    # -- installing ----------------------------------------------------------

    def queue_install(self, items: list[Item]) -> None:
        for item in items:
            if item.id in self.installed:
                continue
            if item.id == "gaming-kernel":
                # A restart into the new kernel needs the matching NVIDIA modules, or the
                # driver is gone
                item = gaming_kernel_item(item, inst.installed_linux_packages(self._runner))
            log.info(
                "install requested: %s (%s)", item.id, ", ".join(item.source.get("packages", []))
            )
            self.jobs_queue.install(item)

    def queue_update(self, item: Item) -> None:
        log.info("update requested: %s", item.id)
        self.jobs_queue.update(item)

    def confirm_remove(self, item: Item) -> None:
        dialog = Adw.AlertDialog(
            heading=_("Remove {name}?").format(name=item.name),
            body=_("The app is removed from this computer. Its settings and saved games are kept."),
        )
        dialog.add_response("cancel", _("Cancel"))
        dialog.add_response("remove", _("Remove"))
        dialog.set_response_appearance("remove", Adw.ResponseAppearance.DESTRUCTIVE)
        check = None
        if item.kind == "flatpak":
            check = Gtk.CheckButton(label=_("Also remove runtimes no other app uses"))
            dialog.set_extra_child(check)

        def on_response(_d: Adw.AlertDialog, response: str) -> None:
            if response != "remove":
                return
            target = item
            if item.id == "gaming-kernel":
                kernel = gaming_kernel_removal_item(
                    item, inst.installed_linux_packages(self._runner), platform.release()
                )
                if kernel is None:
                    self._tell(
                        _("Restart into the standard kernel first"),
                        _(
                            "You are running the gaming kernel, which cannot be removed while it "
                            "is in use. Restart, choose the standard kernel under Advanced "
                            "options in the boot menu, then remove it here."
                        ),
                    )
                    return
                target = kernel
            log.info("remove requested: %s", item.id)
            self.jobs_queue.remove(target, remove_unused=bool(check and check.get_active()))

        dialog.connect("response", on_response)
        dialog.present(self)

    def _tell(self, heading: str, body: str) -> None:
        dialog = Adw.AlertDialog(heading=heading, body=body)
        dialog.add_response("ok", _("OK"))
        dialog.present(self)

    def _on_event(self, event: inst.Event) -> None:
        self.jobs[event.item_id] = event
        item = self.catalog.items.get(event.item_id)
        if event.state in (inst.DONE, inst.FAILED):
            log.info("%s %s: %s %s", event.action, event.item_id, event.state, event.message)
            name = item.name if item else event.item_id
            if event.state == inst.DONE:
                if event.action == "remove":
                    self.installed.discard(event.item_id)
                else:
                    self.installed.add(event.item_id)
                text = _("{name} {done}").format(
                    name=name, done=_("removed") if event.action == "remove" else _("is ready")
                )
                self._notify(text)
                announce(self, text)
                if event.item_id in self._open_after and item is not None:
                    self._open_after.discard(event.item_id)
                    self.open_item(item)
                self.refresh_state()  # runtime and shared dependencies
            else:
                self._notify(f"{name}: {event.message}")
                announce(self, f"{name}: {event.message}", important=True)
        self.refresh_rows()
        self._refresh_installed_page()
        self._update_starter_card()

    def _notify(self, text: str) -> None:
        app = self.get_application()
        if app is None:
            return
        note = Gio.Notification.new(_("Game Center"))
        note.set_body(text)
        app.send_notification(None, note)

    def open_item(self, item: Item) -> None:
        if item.kind != "flatpak":
            return
        info = Gio.DesktopAppInfo.new(item.source["ref"] + ".desktop")
        if info is not None and info.launch([], None):
            return
        flatpak = shutil.which("flatpak")
        if flatpak:
            subprocess.Popen([flatpak, "run", item.source["ref"]], start_new_session=True)  # nosec B603

    def _item_row(self, item: Item, mode: str) -> ItemRow:
        row = ItemRow(self, item, mode)
        self._rows.append(row)
        return row

    # -- Discover ------------------------------------------------------------

    def _build_discover(self) -> Gtk.Widget:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        self._runtime_note = Gtk.Label(
            label=_(
                "The first Flatpak app also downloads a shared runtime "
                "(about {size}) that many apps use."
            ).format(size=gb(800)),
            wrap=True,
            xalign=0,
        )
        self._runtime_note.add_css_class("dim-label")
        self._starter_group = self._group(
            _("Starter Pack"),
        )
        self._starter_button = Gtk.Button(label=_("Install"), valign=Gtk.Align.CENTER)
        self._starter_button.add_css_class("suggested-action")
        self._starter_button.connect("clicked", lambda _b: self.install_preset("starter"))
        self._starter_row = Adw.ActionRow(title=self.catalog.presets["starter"].name)
        self._starter_row.add_suffix(self._starter_button)
        self._starter_group.add(self._starter_row)
        box.append(self._starter_group)
        box.append(self._runtime_note)
        self._update_starter_card()
        for category, name in self.catalog.categories.items():
            # Items for one kind of graphics card live on the Drivers page
            if category == "kernel":
                continue  # on the Performance page
            items = [i for i in self.catalog.in_category(category) if not i.requires.get("gpu")]
            if not items:
                continue
            group = self._group(name)
            for item in items:
                group.add(self._item_row(item, "discover"))
            box.append(group)
        return box

    def install_preset(self, preset_id: str) -> None:
        self.queue_install(self.catalog.preset_items(preset_id))

    def _update_starter_card(self) -> None:
        preset = self.catalog.presets["starter"]
        missing = [i for i in preset.items if i not in self.installed]
        names = ", ".join(self.catalog.items[i].name for i in preset.items)
        size = self.catalog.total_size_mb(missing, self.runtime_present)
        if missing:
            self._starter_row.set_subtitle(
                GLib.markup_escape_text(
                    _("Install {names} — about {size}").format(names=names, size=gb(size))
                )
            )
        else:
            self._starter_row.set_subtitle(_("Everything in the Starter Pack is installed"))
        busy = any(
            self.jobs.get(i) and self.jobs[i].state in (inst.QUEUED, inst.RUNNING)
            for i in preset.items
        )
        self._starter_button.set_sensitive(bool(missing) and self.online and not busy)
        self._runtime_note.set_visible(not self.runtime_present)

    # -- Installed -----------------------------------------------------------

    def _build_installed(self) -> Gtk.Widget:
        self._installed_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        self._installed_rows: list[ItemRow] = []
        return self._installed_box

    def _refresh_installed_page(self) -> None:
        box = self._installed_box
        child = box.get_first_child()
        while child is not None:
            nxt = child.get_next_sibling()
            box.remove(child)
            child = nxt
        self._rows = [r for r in self._rows if r not in self._installed_rows]
        self._installed_rows = []
        mine = [
            i
            for i in self.catalog.items.values()
            if i.id in self.installed and inst.is_supported(i)
        ]
        if not mine:
            status = Adw.StatusPage(
                title=_("Nothing installed yet"),
                description=_("Apps you install from Discover show up here."),
                icon_name="applications-games-symbolic",
            )
            box.append(status)
            return
        group = self._group(_("Installed from Game Center"))
        for item in mine:
            row = ItemRow(self, item, "installed")
            self._installed_rows.append(row)
            self._rows.append(row)
            group.add(row)
        box.append(group)

    # -- Compatibility ---------------------------------------------------------

    def _build_compat(self) -> Gtk.Widget:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        self._play_db = playability_mod.default_db()

        look = self._group(
            _("Will it run?"),
            _(
                "Look up a Steam game or Windows .exe. Kernel anti-cheat titles are marked "
                "Won't run — Axon never bypasses them."
            ),
        )
        self._play_entry = Gtk.Entry(
            placeholder_text=_("Steam app id, title, or game.exe"),
            hexpand=True,
        )
        self._play_entry.connect("activate", lambda _e: self._lookup_playability())
        entry_row = Adw.ActionRow(title=_("Look up"))
        entry_row.add_suffix(self._play_entry)
        btn = Gtk.Button(label=_("Check"), valign=Gtk.Align.CENTER)
        btn.add_css_class("suggested-action")
        btn.connect("clicked", lambda _b: self._lookup_playability())
        entry_row.add_suffix(btn)
        look.add(entry_row)
        self._play_result = Adw.ActionRow(
            title=_("No lookup yet"),
            subtitle=_("Try “Cyberpunk”, “1172470”, or “valorant.exe”."),
        )
        self._play_fix = Gtk.Button(
            label=_("Fix"), valign=Gtk.Align.CENTER, visible=False, sensitive=self.online
        )
        self._play_fix.connect("clicked", lambda _b: self._fix_playability())
        self._play_result.add_suffix(self._play_fix)
        look.add(self._play_result)
        box.append(look)

        library = self._group(
            _("Example badges"),
            _("Curated samples from the Axon playability database."),
        )
        for app_id in ("570", "1091500", "1172470"):
            play = self._play_db.by_steam_app_id(app_id)
            row = Adw.ActionRow(
                title=play.name,
                subtitle=f"{play.badge}"
                + (f" · {play.anticheat}" if play.anticheat else "")
                + (f" · {play.notes}" if play.notes else ""),
            )
            badge = Gtk.Label(label=play.badge)
            badge.add_css_class("playability-badge")
            badge.add_css_class(f"tier-{play.tier}")
            row.add_suffix(badge)
            if play.fix == "proton-ge":
                fix = Gtk.Button(label=_("Fix"), valign=Gtk.Align.CENTER)
                fix.connect("clicked", lambda _b: self._fix_proton_ge())
                row.add_suffix(fix)
            library.add(row)
        box.append(library)

        self._runner_group = self._group(
            _("Proton and Wine versions"),
            _("Windows programs started with Axon APEX use the version you choose here."),
        )
        box.append(self._runner_group)
        self._runner_rows: list[Gtk.Widget] = []
        self._runner_script = find_script("axon-proton-runners")
        self._refresh_runners()

        manage = self._group(_("Get more versions"))
        self._ge_row = Adw.ActionRow(
            title=_("Proton-GE"), subtitle=_("Recommended for most Windows games")
        )
        self._get_ge = Gtk.Button(label=_("Get Proton-GE"), valign=Gtk.Align.CENTER)
        self._get_ge.connect("clicked", lambda _b: self._fix_proton_ge())
        self._ge_row.add_suffix(self._get_ge)
        manage.add(self._ge_row)
        row = Adw.ActionRow(
            title=_("ProtonPlus"),
            subtitle=_("Download other compatibility tools"),
        )
        button = Gtk.Button(label=_("Open ProtonPlus"), valign=Gtk.Align.CENTER)
        button.connect("clicked", lambda _b: self.open_or_install("protonplus"))
        row.add_suffix(button)
        manage.add(row)
        box.append(manage)

        mac = self._group(
            _("Mac apps (experimental)"),
            _(
                "Starts Intel macOS .app bundles with Darling, which you install yourself from "
                "darlinghq.org. Few apps with windows work."
            ),
        )
        darling = self.catalog.items.get("darling")
        if darling is not None:
            mac.add(self._item_row(darling, "discover"))
        else:
            mac.add(
                Adw.ActionRow(
                    title=_("Darling runtime"),
                    subtitle=_("Add the darling catalog item to install the experimental runtime."),
                )
            )
        box.append(mac)

        links = self._group(_("Community reports"))
        for title, url in (
            (_("ProtonDB: player reports for each game"), PROTONDB_URL),
            (_("Are We Anti-Cheat Yet: which anti-cheats work"), ANTICHEAT_URL),
        ):
            link = Adw.ActionRow(title=title, activatable=True)
            link.add_suffix(Gtk.Image.new_from_icon_name("adw-external-link-symbolic"))
            link.connect(
                "activated", lambda _r, u=url: Gtk.UriLauncher.new(u).launch(self, None, None, None)
            )
            links.add(link)
        box.append(links)
        return box

    def _lookup_playability(self) -> None:
        query = self._play_entry.get_text().strip()
        play = self._play_db.lookup(query) if query else playability_mod.untested()
        self._last_play = play
        sub = play.badge
        if play.anticheat:
            sub += f" · {play.anticheat}"
        if play.notes:
            sub += f" · {play.notes}"
        warn = self._play_db.launch_warning(play)
        if warn:
            sub = warn
        self._play_result.set_title(play.name)
        self._play_result.set_subtitle(GLib.markup_escape_text(sub))
        needs_fix = play.fix == "proton-ge" and not play.blocks_launch
        self._play_fix.set_visible(needs_fix)
        self._play_fix.set_sensitive(self.online and needs_fix)
        if play.blocks_launch:
            self._show_wont_run_dialog(play, warn or "")

    def _show_wont_run_dialog(self, play: playability_mod.Playability, warning: str) -> None:
        dialog = Adw.AlertDialog(
            heading=_("{name} won't run").format(name=play.name),
            body=warning
            or _(
                "This title needs a Windows kernel anti-cheat driver. "
                "Axon does not bypass kernel anti-cheat."
            ),
        )
        dialog.add_response("ok", _("OK"))
        dialog.add_response("awacy", _("Are We Anti-Cheat Yet"))
        dialog.set_response_appearance("awacy", Adw.ResponseAppearance.SUGGESTED)
        dialog.connect("response", self._on_wont_run_response)
        dialog.present(self)

    def _on_wont_run_response(self, _dialog: Adw.AlertDialog, response: str) -> None:
        if response == "awacy":
            Gtk.UriLauncher.new(ANTICHEAT_URL).launch(self, None, None, None)

    def _fix_playability(self) -> None:
        play = getattr(self, "_last_play", None)
        if play is not None and play.fix == "proton-ge":
            self._fix_proton_ge()

    def _fix_proton_ge(self) -> None:
        """Get the newest Proton-GE, through ProtonPlus."""
        announce(self, _("Installing Proton-GE…"))
        if inst.PROTONPLUS_ID not in self.installed:
            self.open_or_install(inst.PROTONPLUS_ID)
            return
        self._get_ge.set_sensitive(False)

        def done(result: object) -> None:
            self._get_ge.set_sensitive(True)
            text = _("Proton-GE is ready.") if result else _(inst.PROTON_GE_LATER)
            self._ge_row.set_subtitle(text)
            announce(self, text)
            self._refresh_runners()

        run_in_thread(inst.install_proton_ge, done)

    def open_or_install(self, item_id: str) -> None:
        item = self.catalog.items[item_id]
        if item.id in self.installed:
            self.open_item(item)
        elif self.online:
            self._open_after.add(item.id)
            self.queue_install([item])

    def _runner_output(self, *args: str) -> str:
        if not self._runner_script:
            return ""
        out = subprocess.run(  # nosec B603 - our own script, fixed arguments
            [self._runner_script, *args], capture_output=True, text=True, timeout=10, check=False
        )
        return out.stdout

    def _refresh_runners(self) -> None:
        def work() -> tuple[str, list[str]]:
            return self._runner_output("get").strip(), self._runner_output("list").splitlines()

        def done(result: object) -> None:
            for row in self._runner_rows:
                self._runner_group.remove(row)
            self._runner_rows = []
            selected, lines = cast("tuple[str, list[str]]", result or ("system", []))
            entries = [("", _("System Wine"), "system")]
            for line in lines:
                name, _t, path = line.partition("\t")
                entries.append((name, name, path))
            first: Gtk.CheckButton | None = None
            for name, title, path in entries:
                row = Adw.ActionRow(title=title, activatable=True)
                check = Gtk.CheckButton(valign=Gtk.Align.CENTER)
                if first is None:
                    first = check
                else:
                    check.set_group(first)
                check.set_active(path == selected or (not name and selected == "system"))
                check.connect("toggled", self._on_runner_toggled, name)
                row.add_prefix(check)
                row.set_activatable_widget(check)
                if name and path:
                    row.set_subtitle(GLib.markup_escape_text(path))
                self._runner_group.add(row)
                self._runner_rows.append(row)
            if len(entries) == 1:
                self._runner_group.set_description(
                    _("No Proton or Wine versions found yet. Open ProtonPlus below to get one.")
                )

        run_in_thread(work, done)

    def _on_runner_toggled(self, check: Gtk.CheckButton, name: str) -> None:
        if not check.get_active():
            return
        args = ("set", name) if name else ("clear",)
        log.info("runner choice: %s", name or "system")
        run_in_thread(lambda: self._runner_output(*args), lambda _r: None)

    # -- Performance ---------------------------------------------------------------

    def _build_performance(self) -> Gtk.Widget:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        status = self._group(_("Game mode"))
        self._gm_row = Adw.ActionRow(title=_("Status"), subtitle=_("Checking…"))
        status.add(self._gm_row)
        box.append(status)
        self._watch_game_mode()

        settings = gaming_settings.load(self._gaming_path)
        self._perf_switches: dict[str, Adw.SwitchRow] = {}
        rows = (
            (
                "pause_ai",
                _("Pause AI during games"),
                _("Unloads local AI models so they don't take GPU memory from your game"),
            ),
            (
                "use_cloud",
                _("Use cloud provider during games"),
                _(
                    "Answers questions with your cloud model instead of pausing. Your prompts leave this computer."
                ),
            ),
            (
                "pause_indexing",
                _("Pause file indexing during games"),
                _("Stops scanning your files until the game ends"),
            ),
            (
                "steam_games",
                _("Recognize Steam games automatically"),
                _(
                    "Starts game mode when a Steam game opens, even without a GameMode launch option. "
                    "Turn off if you only want game mode for games that ask for it"
                ),
            ),
            (
                "gpu_optimisations",
                _("GPU performance tweaks (experimental)"),
                _(
                    "Asks GameMode for a high GPU performance level. Off by default until "
                    "benchmarks in docs/benchmarks/ show a win over stock Ubuntu."
                ),
            ),
        )
        group = self._group(_("While you play"))
        for key, title, subtitle in rows:
            row = Adw.SwitchRow(title=title, subtitle=subtitle)
            row.set_active(settings[key])
            row.connect("notify::active", self._on_perf_toggled, key)
            group.add(row)
            self._perf_switches[key] = row
        self._perf_switches["use_cloud"].set_sensitive(settings["pause_ai"])
        box.append(group)

        kernel = self.catalog.items.get("gaming-kernel")
        if kernel is not None and gaming_kernel_offered(ubuntu_codename()):
            kernel_group = self._group(
                _("Kernel"),
                _("Running kernel: {release}").format(release=platform.release()),
            )
            kernel_group.add(self._item_row(kernel, "installed"))
            box.append(kernel_group)

        overlay = self._group(_("Overlay"))
        self._fps_row = Adw.SwitchRow(
            title=_("Show FPS overlay in all games"),
            subtitle=_(
                "Uses MangoHud. Takes effect the next time you sign in. "
                "Right Shift + F12 shows or hides it in a game."
            ),
        )
        self._fps_row.set_active(self._overlay_file().exists())
        self._fps_row.connect("notify::active", self._on_fps_toggled)
        overlay.add(self._fps_row)
        goverlay = Adw.ActionRow(title=_("GOverlay"), subtitle=_("Choose what the overlay shows"))
        button = Gtk.Button(label=_("Open GOverlay"), valign=Gtk.Align.CENTER)
        button.connect("clicked", lambda _b: self.open_or_install("goverlay"))
        goverlay.add_suffix(button)
        overlay.add(goverlay)
        box.append(overlay)
        return box

    def _overlay_file(self) -> Path:
        return self._config_dir / "environment.d" / "90-axon-mangohud.conf"

    def _ensure_overlay_layout(self) -> None:
        """Give the user Axon's overlay layout unless they already have their own.

        MangoHud only reads ~/.config/MangoHud/MangoHud.conf; new users get it from /etc/skel,
        but an upgraded system may not have it.
        """
        target = self._config_dir / "MangoHud" / "MangoHud.conf"
        if target.exists():
            return
        for source in (
            Path("/usr/share/axon/mangohud/MangoHud.conf"),
            Path(__file__).resolve().parents[2] / "data" / "mangohud" / "MangoHud.conf",
        ):
            if source.is_file():
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source, target)
                return

    def _on_fps_toggled(self, row: Adw.SwitchRow, _pspec: object) -> None:
        path = self._overlay_file()
        try:
            if row.get_active():
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("MANGOHUD=1\n", encoding="utf-8")
                self._ensure_overlay_layout()
            else:
                path.unlink(missing_ok=True)
        except OSError as exc:
            log.warning("could not change the overlay setting: %s", exc)

    def _on_perf_toggled(self, row: Adw.SwitchRow, _pspec: object, key: str) -> None:
        value = row.get_active()
        if key == "pause_ai":
            self._perf_switches["use_cloud"].set_sensitive(value)
        if key == "gpu_optimisations":
            try:
                gaming_settings.apply_gpu_optimisations(value, config_home=self._config_dir)
            except OSError as exc:
                log.warning("could not change gamemode.ini: %s", exc)
                message = (
                    _("You have your own gamemode.ini, so Axon left it alone.")
                    if isinstance(exc, FileExistsError)
                    else _("Could not change gamemode.ini.")
                )
                row.set_subtitle(message)
                announce(row, message, important=True)
                if value:
                    row.set_active(False)
                return
        settings = gaming_settings.load(self._gaming_path)
        settings[key] = value
        try:
            gaming_settings.save(self._gaming_path, settings)
        except OSError:
            return
        try:
            bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
            bus.call(
                "org.axonos.Gaming",
                "/org/axonos/Gaming",
                "org.axonos.Gaming",
                "SetSetting",
                GLib.Variant("(sb)", (key, value)),
                None,
                Gio.DBusCallFlags.NO_AUTO_START,
                3000,
                None,
                None,
            )
        except GLib.Error:
            pass

    def _watch_game_mode(self) -> None:
        def on_proxy(_src: object, result: Gio.AsyncResult) -> None:
            try:
                proxy = Gio.DBusProxy.new_for_bus_finish(result)
            except GLib.Error:
                self._gm_row.set_subtitle(_("The game mode service isn't running"))
                return
            self._gm_proxy = proxy
            proxy.connect("g-properties-changed", lambda *_a: self._show_game_mode())
            self._show_game_mode()

        Gio.DBusProxy.new_for_bus(
            Gio.BusType.SESSION,
            Gio.DBusProxyFlags.DO_NOT_AUTO_START | Gio.DBusProxyFlags.GET_INVALIDATED_PROPERTIES,
            None,
            "org.axonos.Gaming",
            "/org/axonos/Gaming",
            "org.axonos.Gaming",
            None,
            on_proxy,
        )

    def _show_game_mode(self) -> None:
        active = self._gm_proxy.get_cached_property("Active")
        if active is None:
            self._gm_row.set_subtitle(_("The game mode service isn't running"))
        elif active.get_boolean():
            games = self._gm_proxy.get_cached_property("ActiveGames")
            names = sorted({g[1] or _("A game") for g in games.unpack()}) if games else []
            self._gm_row.set_subtitle(
                _("On: {games}. AI is paused.").format(games=", ".join(names) or _("a game"))
            )
        else:
            self._gm_row.set_subtitle(_("Off. It turns on by itself when a game starts."))

    # -- Drivers -----------------------------------------------------------------------

    def _build_drivers(self) -> Gtk.Widget:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        self._gpu_group = self._group(_("Graphics"))
        self._gpu_group.add(Adw.ActionRow(title=_("Looking for graphics cards…")))
        box.append(self._gpu_group)
        self._driver_group = self._group(_("Driver"))
        box.append(self._driver_group)
        self._ai_group = self._group(
            _("AI acceleration"),
            _("Lets local AI models use your graphics card instead of only the processor."),
        )
        box.append(self._ai_group)
        self._gpu_rows: list[Gtk.Widget] = []
        run_in_thread(self._detect, self._show_graphics)
        return box

    def _show_graphics(self, result: object) -> None:
        for row in self._gpu_rows:
            self._gpu_group.remove(row)
        self._gpu_rows = []
        for row in getattr(self, "_extra_rows", []):
            group = row.get_ancestor(Adw.PreferencesGroup)
            if group is not None:
                group.remove(row)
        self._extra_rows: list[Gtk.Widget] = []
        info = cast("dict[str, Any]", result) or {
            "gpus": [],
            "recommended": None,
            "nvidia_version": None,
            "secure_boot": None,
        }
        gpus = info["gpus"]
        if not gpus:
            row = Adw.ActionRow(title=_("No graphics card found"))
            self._gpu_group.add(row)
            self._gpu_rows.append(row)
        for gpu in gpus:
            vram = f" · {gpu.vram_gb:g} GB" if gpu.vram_gb else ""
            row = Adw.ActionRow(
                title=GLib.markup_escape_text(gpu.name),
                subtitle=GLib.markup_escape_text(
                    _("Driver in use: {driver}").format(driver=gpu.driver or _("none")) + vram
                ),
            )
            self._gpu_group.add(row)
            self._gpu_rows.append(row)
        nvidia = any(g.vendor == "nvidia" for g in gpus)
        recommended = info["recommended"]
        version = info["nvidia_version"]
        if nvidia and recommended and not version:
            row = Adw.ActionRow(
                title=_("Recommended driver: {name}").format(name=recommended),
                subtitle=_(
                    "The open-source driver is slow in games. The NVIDIA driver is much faster."
                ),
            )
            button = Gtk.Button(label=_("Install"), valign=Gtk.Align.CENTER)
            button.add_css_class("suggested-action")
            button.connect("clicked", lambda _b: self._install_driver(recommended))
            button.set_sensitive(self.online)
            row.add_suffix(button)
            self._driver_group.add(row)
            self._extra_rows.append(row)
            if info["secure_boot"]:
                if info.get("signed_modules"):
                    detail = _(
                        "This driver comes signed by Ubuntu, so it loads with Secure Boot on."
                    )
                else:
                    detail = _(
                        "This kernel has no signed NVIDIA driver, so the driver would not load. "
                        "Turn Secure Boot off in your computer's firmware settings first."
                    )
                warn = Adw.ActionRow(title=_("Secure Boot is on"), subtitle=detail)
                self._driver_group.add(warn)
                self._extra_rows.append(warn)
        elif nvidia and version:
            row = Adw.ActionRow(
                title=_("NVIDIA driver {version} is installed").format(version=version)
            )
            self._driver_group.add(row)
            self._extra_rows.append(row)
        else:
            row = Adw.ActionRow(
                title=_("The open-source graphics driver is in use"),
                subtitle=_("Nothing to install. AMD and Intel graphics work out of the box."),
            )
            self._driver_group.add(row)
            self._extra_rows.append(row)
        # Local AI on the graphics card: a normal install row for the matching card
        self._rows = [r for r in self._rows if r not in getattr(self, "_ai_rows", [])]
        self._ai_rows: list[ItemRow] = []
        wanted = {"nvidia": "ollama-cuda", "amd": "ollama-rocm"}
        for gpu in gpus:
            item = self.catalog.items.get(wanted.get(gpu.vendor, ""))
            if item is None or any(r.item.id == item.id for r in self._ai_rows):
                continue
            row = ItemRow(self, item, "installed")  # Update and Remove once installed
            self._rows.append(row)
            self._ai_rows.append(row)
            self._ai_group.add(row)
            self._extra_rows.append(row)

    def _install_driver(self, package: str) -> None:
        item = driver_item(package)
        self.catalog.items[item.id] = item
        log.info("driver install requested: %s", package)
        self.jobs_queue.install(item)
