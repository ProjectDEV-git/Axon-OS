#!/usr/bin/env python3
"""
Axon OS Updater

A seamless, self-healing graphical update manager for Axon OS.
Takes a BTRFS snapshot via timeshift, updates system packages via APT,
updates sandboxed apps via Flatpak, and refreshes the GRUB bootloader.

Rewritten for GTK4 + libadwaita.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import threading
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Gdk", "4.0")
from gi.repository import Adw, Gdk, GLib, Gtk

# Translations (services/i18n.py); plain English when services/ isn't found
for _base in (*Path(__file__).resolve().parents, Path("/usr/lib/axon")):
    if (_base / "services" / "i18n.py").is_file():
        sys.path.insert(0, str(_base / "services"))
        break
try:
    from i18n import _
except ImportError:

    def _(text: str) -> str:  # type: ignore[no-redef]
        return text


try:
    import nvidia_kernel_guard
except ImportError:
    nvidia_kernel_guard = None  # type: ignore[assignment]


# ---------------------------------------------------------------------------
# Logging — use the shared Axon logger when available, otherwise stdlib
# ---------------------------------------------------------------------------
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
try:
    from axon_logger import configure_app_logger

    logger = configure_app_logger(__name__)
except ImportError:
    import logging

    logging.basicConfig(level=logging.INFO)
    logger = logging.getLogger("axon-updater")


# ---------------------------------------------------------------------------
# Shared update pipeline helpers
# ---------------------------------------------------------------------------
# Unattended: keep the user's edited config files instead of stopping at
# dpkg's "configuration file modified" prompt, which has no one to answer it.
APT_UPGRADE_CMD = [
    "apt-get",
    "dist-upgrade",
    "-y",
    "-q",
    "-o",
    "Dpkg::Options::=--force-confdef",
    "-o",
    "Dpkg::Options::=--force-confold",
]


def _run_cmd_logged(cmd: list[str], extra_env: dict[str, str] | None = None) -> bool:
    """Run a subprocess; returns True on success. Logs output on failure."""
    try:
        run_env = os.environ.copy()
        if extra_env:
            run_env.update(extra_env)
        result = subprocess.run(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            env=run_env,
        )
        if result.returncode != 0:
            logger.error("Error running '%s':\n%s", " ".join(cmd), result.stdout)
            return False
        return True
    except Exception as exc:
        logger.exception("Exception running '%s': %s", " ".join(cmd), exc)
        return False


def _run_capture(cmd: list[str]) -> tuple[int, str]:
    """Run a command, echoing its output as it comes; returns (exit code, the last of its output).

    The release upgrade runs for a long time and prints as it goes, so unlike
    ``_run_cmd_logged`` this does not wait for the end to show anything.
    """
    env = os.environ.copy()
    env["DEBIAN_FRONTEND"] = "noninteractive"
    try:
        proc = subprocess.Popen(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=env
        )
    except OSError as exc:
        return 127, f"{cmd[0]}: {exc}"
    tail = ""
    assert proc.stdout is not None
    for line in proc.stdout:
        logger.info("%s", line.rstrip())
        tail = (tail + line)[-4000:]
    return proc.wait(), tail


def _disk_free_mb(path: str) -> int:
    try:
        return shutil.disk_usage(path).free // (1024 * 1024)
    except OSError:
        return 0


def _sources_cli(ru, argv: list[str]) -> int:
    """``--list-sources`` (what the upgrade turns off, and what it has) and ``--enable-sources``."""
    from pathlib import Path

    root = Path("/")
    if "--enable-sources" in argv:
        rest = argv[argv.index("--enable-sources") + 1 :]
        only = rest[0] if rest and not rest[0].startswith("-") else None
        done = ru.enable_sources(root, only)
        for item in done:
            print(_("Turned on: {name}  ({file})").format(name=item.summary, file=item.path))  # noqa: T201
        if not done:
            print(_("Nothing to turn on."))  # noqa: T201
        return 0
    off = ru.disabled_sources(root)
    for item in off:
        print(_("Off: {name}  ({file})").format(name=item.summary, file=item.path))  # noqa: T201
    codename = ru.read_codename(root)
    would = ru.third_party_preview(root, codename)
    for item in would:
        print(_("Would be turned off: {name}  ({file})").format(name=item.summary, file=item.path))  # noqa: T201
    if not off and not would:
        print(_("No outside software sources."))  # noqa: T201
    return 0


def run_release_upgrade_cli(argv: list[str]) -> int:
    """``axon-update --release-upgrade`` and its companions; see services/release_upgrade.py."""
    import tempfile
    from datetime import datetime

    import release_upgrade as ru

    report = "--progress" in argv

    def progress(fraction: float, phase: str, message: str) -> None:
        logger.info("Release upgrade: %s", message)
        if report:
            _print_progress(fraction, phase, message)
        else:
            print(message, flush=True)  # noqa: T201

    if os.geteuid() != 0:
        logger.error("the release upgrade must run as root (use sudo)")
        return 1
    if "--list-sources" in argv or "--enable-sources" in argv:
        return _sources_cli(ru, argv)
    if "--check-release" in argv:
        target = ru.target_for(ru.read_codename())
        if target is None:
            print(_("No newer Ubuntu release to upgrade to."))  # noqa: T201
            return 1
        rc, _out = _run_capture(ru.check_available_command())
        print(  # noqa: T201
            _("Ubuntu {version} is available.").format(version=ru.RELEASE_NAMES[target])
            if rc == 0
            else _("Ubuntu {version} is not offered for this system yet.").format(
                version=ru.RELEASE_NAMES[target]
            )
        )
        return 0 if rc == 0 else 1

    def rmdir(path: str) -> None:
        try:
            os.rmdir(path)
        except OSError:
            logger.warning("could not remove %s", path)

    mkdtemp = lambda: tempfile.mkdtemp(prefix="axon-top-")  # noqa: E731
    if "--rollback-upgrade" in argv:
        error = ru.run_rollback(_run_capture, mkdtemp, rmdir, datetime.now())
        message = _("The previous system is back. Restart to use it.")
    else:
        error = ru.run_release_upgrade(
            _run_capture,
            progress,
            _disk_free_mb,
            mkdtemp,
            rmdir,
            datetime.now(),
            allow_no_snapshot="--no-snapshot" in argv,
        )
        message = ""
    if error:
        logger.error("%s", error)
        if report:
            _print_error(error)
        else:
            print(error, file=sys.stderr)  # noqa: T201
        return 1
    if message:
        print(message, flush=True)  # noqa: T201
    return 0


UPDATER_PATH = "/usr/local/bin/axon-update"
PROGRESS_PREFIX = "AXON-UPDATE:"
ERROR_PREFIX = "AXON-UPDATE-ERROR:"


def _print_progress(fraction: float, phase: str, message: str) -> None:
    """Machine-readable progress for the GUI, which runs this pipeline via pkexec."""
    print(f"{PROGRESS_PREFIX}{fraction:.2f}:{phase}:{message}", flush=True)  # noqa: T201


def _print_error(message: str) -> None:
    print(f"{ERROR_PREFIX}{message}", flush=True)  # noqa: T201


def _upgrade_with_nvidia_guard() -> bool:
    """Run the APT upgrade, holding back a kernel whose NVIDIA modules are not published yet.

    Without this, a kernel that reaches the archive before Ubuntu's prebuilt NVIDIA modules
    for it is installed and booted with no driver. See services/nvidia_kernel_guard.py.
    """
    guard = nvidia_kernel_guard
    if guard is None:
        return _run_cmd_logged(APT_UPGRADE_CMD, extra_env={"DEBIAN_FRONTEND": "noninteractive"})
    stale = guard.release()
    if stale:
        logger.info("Released kernel holds left by an earlier run: %s", " ".join(stale))
    packages, reasons = guard.holds_needed()
    for reason in reasons:
        logger.warning("%s", reason)
    held = guard.hold(packages) if packages else []
    try:
        return _run_cmd_logged(APT_UPGRADE_CMD, extra_env={"DEBIAN_FRONTEND": "noninteractive"})
    finally:
        if held:
            guard.release()


def run_headless_update(report_progress: bool = False) -> int:
    """Run the update pipeline as root.

    Used by the axon-update-auto systemd unit (``--auto``) and by the GUI,
    which starts ``pkexec axon-update --auto --progress`` so only this part
    runs as root and the window stays with the user.
    """
    if os.geteuid() != 0:
        logger.error("axon-update --auto must run as root")
        return 1

    def progress(fraction: float, phase: str, message: str) -> None:
        logger.info("Auto-update: %s", message)
        if report_progress:
            _print_progress(fraction, phase, message)

    def error(message: str) -> int:
        logger.error(message)
        if report_progress:
            _print_error(message)
        return 1

    progress(0.10, "Phase 1 / 4", "Creating Self-Healing Snapshot…")
    if not _run_cmd_logged(["timeshift", "--create", "--comments", "Axon OS Auto-Update Snapshot"]):
        logger.warning("Snapshot failed (Timeshift not configured?); proceeding")

    progress(0.35, "Phase 2 / 4", "Updating System Packages (APT)…")
    if not _run_cmd_logged(["apt-get", "update"]):
        return error("Failed to update package lists.")

    progress(0.50, "Phase 2 / 4", "Installing System Upgrades…")
    if not _upgrade_with_nvidia_guard():
        return error("System package update failed.")

    progress(0.75, "Phase 3 / 4", "Updating Sandboxed Apps (Flatpak)…")
    if not _run_cmd_logged(["flatpak", "update", "-y", "--noninteractive"]):
        logger.warning("Flatpak update encountered an issue")

    progress(0.95, "Phase 4 / 4", "Updating Bootloader…")
    if not _run_cmd_logged(["update-grub"]):
        logger.error("update-grub failed — bootloader configuration may be stale")

    progress(1.0, "", "Update complete")
    return 0


# ---------------------------------------------------------------------------
# Window
# ---------------------------------------------------------------------------
class AxonUpdaterWindow(Adw.ApplicationWindow):
    """Main updater window."""

    def __init__(self, **kwargs: object) -> None:
        super().__init__(**kwargs)
        self.set_title(_("Axon OS Updater"))
        self.set_default_size(520, 480)
        self.set_resizable(False)

        # ---- Load external CSS ----
        # Beside the script in the repo; /usr/share/axon when installed
        candidates = [
            Path(__file__).resolve().parent / "axon-updater.css",
            Path("/usr/share/axon/axon-updater.css"),
        ]
        css_path = next((p for p in candidates if p.exists()), candidates[0])
        if css_path.exists():
            css_provider = Gtk.CssProvider()
            css_provider.load_from_path(str(css_path))
            Gtk.StyleContext.add_provider_for_display(
                Gdk.Display.get_default(),
                css_provider,
                Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION,
            )

        # ---- Root layout ----
        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.set_content(root)

        # Header bar
        header = Adw.HeaderBar()
        header.add_css_class("updater-header")
        root.append(header)

        # Content container
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        content.set_spacing(12)
        content.set_margin_start(32)
        content.set_margin_end(32)
        content.set_margin_top(16)
        content.set_margin_bottom(24)
        content.set_vexpand(True)
        root.append(content)

        # Status page — icon + title + description
        status = Adw.StatusPage()
        status.set_icon_name("software-update-available-symbolic")
        status.set_title(_("System Update Available"))
        status.set_description(_("Ready to update core OS and sandboxed apps."))
        status.add_css_class("updater-status-page")
        self._status_page = status
        status.add_css_class("compact")
        status.set_vexpand(True)
        content.append(status)

        # Phase label
        self._phase_label = Gtk.Label(label="")
        self._phase_label.add_css_class("phase-label")
        self._phase_label.set_halign(Gtk.Align.CENTER)
        content.append(self._phase_label)

        # Progress bar
        self._progress = Gtk.ProgressBar()
        self._progress.set_show_text(False)
        self._progress.add_css_class("updater-progress-bar")
        content.append(self._progress)

        # Percentage label below bar
        self._pct_label = Gtk.Label(label="0 %")
        self._pct_label.add_css_class("progress-percent")
        self._pct_label.set_halign(Gtk.Align.END)
        content.append(self._pct_label)

        # Action button
        btn_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        btn_box.set_halign(Gtk.Align.CENTER)
        btn_box.set_margin_top(8)
        content.append(btn_box)

        self._btn = Gtk.Button(label=_("Start Update"))
        self._btn.add_css_class("updater-start-btn")
        self._btn.connect("clicked", self._on_start_clicked)
        btn_box.append(self._btn)

    # ---- helpers --------------------------------------------------------

    def _set_progress(self, fraction: float) -> None:
        """Thread-safe progress update (fraction 0.0 – 1.0)."""
        GLib.idle_add(self._progress.set_fraction, fraction)
        GLib.idle_add(self._pct_label.set_text, f"{int(fraction * 100)} %")

    def _set_status(self, msg: str, fraction: float | None = None) -> None:
        """Thread-safe status text update."""
        GLib.idle_add(self._status_page.set_description, msg)
        if fraction is not None:
            self._set_progress(fraction)

    def _set_phase(self, text: str) -> None:
        GLib.idle_add(self._phase_label.set_text, text)

    # ---- UI callbacks ---------------------------------------------------

    def _on_start_clicked(self, _btn: Gtk.Button) -> None:
        self._btn.set_sensitive(False)
        self._set_progress(0.0)
        threading.Thread(target=self._update_process, daemon=True).start()

    # ---- update pipeline ------------------------------------------------

    def _update_process(self) -> None:
        """Runs the update pipeline as root via pkexec, following its progress."""
        cmd = [UPDATER_PATH, "--auto", "--progress"]
        if os.geteuid() != 0:
            cmd = ["/usr/bin/pkexec", *cmd]
        self._set_phase("")
        self._set_status(_("Waiting for authentication…"), 0.0)
        error = ""
        try:
            proc = subprocess.Popen(
                cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True
            )
            for line in proc.stdout or []:
                line = line.rstrip("\n")
                if line.startswith(PROGRESS_PREFIX):
                    fraction, phase, message = line[len(PROGRESS_PREFIX) :].split(":", 2)
                    self._set_phase(phase)
                    self._set_status(message, float(fraction))
                elif line.startswith(ERROR_PREFIX):
                    error = line[len(ERROR_PREFIX) :]
            returncode = proc.wait()
        except OSError as exc:
            logger.exception("Could not start the update: %s", exc)
            returncode, error = 1, "Could not start the update."

        if returncode in (126, 127):  # pkexec: dialog dismissed / not authorized
            self._set_status(_("Update cancelled. Administrator authentication is required."), 0.0)
            self._set_phase("")
            GLib.idle_add(self._btn.set_sensitive, True)
            return
        if returncode != 0:
            self._set_status(_("Update Failed."), 0.0)
            self._set_phase("")
            self._progress_remove_add("error")
            GLib.idle_add(
                self._show_error_dialog,
                f"{error or 'The update failed.'} See the journal for details.",
            )
            GLib.idle_add(self._btn.set_sensitive, True)
            return

        # Done
        self._set_progress(1.0)
        self._set_phase("")
        self._set_status(_("Update Complete! Your system is fully up to date."))
        self._progress_remove_add("complete")
        GLib.idle_add(self._pct_label.add_css_class, "complete")

        GLib.idle_add(self._status_page.set_icon_name, "emblem-ok-symbolic")
        GLib.idle_add(self._status_page.set_title, _("All Done"))

        # Swap button to "Close"
        def _swap_button():
            self._btn.set_label(_("Close"))
            self._btn.remove_css_class("updater-start-btn")
            self._btn.add_css_class("updater-close-btn")
            self._btn.set_sensitive(True)
            # Reconnect handler
            self._btn.disconnect_by_func(self._on_start_clicked)
            self._btn.connect("clicked", lambda _b: self.close())

        GLib.idle_add(_swap_button)

    # ---- dialogs --------------------------------------------------------

    def _show_error_dialog(self, message: str) -> None:
        dialog = Adw.MessageDialog(
            transient_for=self,
            heading="Update Error",
            body=message,
        )
        dialog.add_response("ok", "OK")
        dialog.set_default_response("ok")
        dialog.present()

    def _progress_remove_add(self, css_class: str) -> None:
        """Remove all state classes then add *css_class*."""

        def _apply():
            for cls in ("complete", "error"):
                self._progress.remove_css_class(cls)
            self._progress.add_css_class(css_class)

        GLib.idle_add(_apply)


# ---------------------------------------------------------------------------
# Application
# ---------------------------------------------------------------------------
class AxonUpdaterApp(Adw.Application):
    def __init__(self) -> None:
        super().__init__(application_id="io.github.axon_os.Updater")
        self._window: AxonUpdaterWindow | None = None

    def do_activate(self) -> None:
        if self._window is None:
            self._window = AxonUpdaterWindow(application=self)
        self._window.present()


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------
def main() -> int:
    # Headless mode for the axon-update-auto.service systemd unit: no display
    # is available there, and GTK would reject the unknown --auto option.
    if "--auto" in sys.argv:
        return run_headless_update(report_progress="--progress" in sys.argv)
    # Ubuntu 24.04 -> 26.04, started on purpose from a terminal or the GUI; never by the timer
    if any(a in sys.argv for a in ("--release-upgrade", "--rollback-upgrade", "--check-release")):
        return run_release_upgrade_cli(sys.argv[1:])
    app = AxonUpdaterApp()
    return app.run(sys.argv)


if __name__ == "__main__":
    sys.exit(main())
