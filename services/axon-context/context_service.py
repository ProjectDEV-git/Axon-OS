#!/usr/bin/env python3
import json
import os
import re
import subprocess
import sys
import threading
from pathlib import Path

# services/ must be importable before any local module: systemd runs this file
# as a script, so only its own directory is on sys.path.
_parent = str(Path(__file__).resolve().parent.parent)
if _parent not in sys.path:
    sys.path.insert(0, _parent)

import dbus
import dbus.mainloop.glib
import dbus.service
from _log_helper import resolve_logger as configure_app_logger
from gi.repository import GLib
from service_base import ServiceBase

logger = configure_app_logger("axon-context")

from constants import AXON_DIR, MAX_CLIPBOARD_ENTRY_LEN, MAX_CLIPBOARD_HISTORY
from context_settings import (
    ACTIVE_APP,
    CLIPBOARD,
    OPEN_FILES,
    TERMINAL,
    clip_context,
    format_context,
    load_settings,
    redact_secrets,
)
from service_utils import rate_limited

_this = str(Path(__file__).resolve().parent)
if _this not in sys.path:
    sys.path.insert(0, _this)
from clipboard_store import ClipboardStore
from life_api import LifeMixin

# Clipboard polling slows down by this factor while game mode throttles Context
_THROTTLE_FACTOR = 5


# Open files whose path contains one of these are never reported, so SSH keys,
# credentials, env files and the like cannot leak into a prompt.
_SENSITIVE = frozenset(
    {
        ".ssh",
        ".gnupg",
        ".env",
        "credentials",
        "password",
        ".netrc",
        ".git-credentials",
        "secret",
        "token",
    }
)


def _is_sensitive_path(path: str) -> bool:
    """True when *path* looks like it holds secrets (see ``_SENSITIVE``)."""
    lowered = path.lower()
    return any(part in lowered for part in _SENSITIVE)


class ContextService(LifeMixin, ServiceBase):
    BUS_NAME = "org.axonos.Context"
    OBJECT_PATH = "/org/axonos/Context"
    SERVICE_NAME = "axon-context"

    def _setup(self):
        # State tracking (updated dynamically by shell extension or helpers)
        self.active_window_title = "None"
        self.active_window_app = "None"
        self.active_space = "Default"

        self.track_clipboard = True
        self.track_terminal_history = True
        self.track_open_files = True
        self.track_app_time = True
        self.remind_due = True

        # Clipboard history with SQLite persistence
        self._clipboard_store = ClipboardStore(
            max_entries=MAX_CLIPBOARD_HISTORY, max_entry_len=MAX_CLIPBOARD_ENTRY_LEN
        )
        self._clipboard_lock = threading.Lock()
        self._clipboard_history = self._clipboard_store.to_deque()
        self._clipboard_watcher = None
        self._clipboard_watch_id = None
        self._config_mtime = 0.0
        self._terminal_cache = None
        self._terminal_cache_mtime = {}
        # Game mode: poll the clipboard every _THROTTLE_FACTOR-th tick instead of every one
        self._throttled = False
        self._poll_ticks = 0
        self._start_clipboard_watcher()
        self._start_app_time()

    def _load_config(self):
        config_path = Path.home() / ".config" / "axon-os" / "context.json"
        if not config_path.exists():
            return
        try:
            mtime = config_path.stat().st_mtime
            if mtime == self._config_mtime:
                return
            self._config_mtime = mtime
            with open(config_path) as f:
                cfg = json.load(f)
                self.track_clipboard = cfg.get("track_clipboard", True)
                self.track_terminal_history = cfg.get("track_terminal_history", True)
                self.track_open_files = cfg.get("track_open_files", True)
                self.track_app_time = cfg.get("track_app_time", True)
                self.remind_due = cfg.get("remind_due", True)
        except Exception as e:
            logger.warning("Failed to load context config: %s", e)

    # ------------------------------------------------------------------
    # D-Bus Mutation Methods (Called by Shell Extension / Hooks)
    # ------------------------------------------------------------------

    @dbus.service.method("org.axonos.Context", in_signature="ss", out_signature="b")
    def SetActiveWindow(self, title, app_id):
        """Called by GNOME shell extension when focus changes."""
        self.active_window_title = str(title)
        self.active_window_app = str(app_id)
        self.ContextChanged(self._change_summary())
        return True

    @dbus.service.method("org.axonos.Context", in_signature="s", out_signature="b")
    def SetActiveSpace(self, space_name):
        """Called by GNOME shell extension when space changes."""
        self.active_space = str(space_name)
        self.ContextChanged(self._change_summary())
        return True

    # ------------------------------------------------------------------
    # D-Bus Query Methods
    # ------------------------------------------------------------------

    def _change_summary(self) -> str:
        """Payload for the ContextChanged broadcast.

        Signals reach every client on the session bus, so they carry only the
        focused app and space. Clipboard history, shell history, stderr and
        open files stay behind GetActiveContext().
        """
        return json.dumps({"active_app": self.active_window_app, "active_space": self.active_space})

    def _get_clipboard_snapshot(self) -> list[str]:
        """Return a thread-safe snapshot of the clipboard history."""
        with self._clipboard_lock:
            return list(self._clipboard_history)

    @rate_limited(rate=60, window_seconds=60)
    @dbus.service.method("org.axonos.Context", in_signature="", out_signature="s")
    def GetActiveContext(self):
        """Aggregates all current session context into a JSON string."""
        context = {
            "active_window": {"title": self.active_window_title, "app": self.active_window_app},
            "active_space": self.active_space,
            "open_files": self._get_open_files(),
            "terminal_commands": self._get_terminal_commands(),
            "last_stderr": self._get_last_stderr(),
            "clipboard_history": self._get_clipboard_snapshot(),
        }
        return json.dumps(context)

    @rate_limited(rate=30, window_seconds=60)
    @dbus.service.method("org.axonos.Context", in_signature="", out_signature="s")
    def GetContextString(self):
        """Formats context for injection into LLM system prompts.

        Honours the share_* settings in ~/.config/axon-os/context.json
        (see services/context_settings.py): items the user turned off are
        neither collected nor sent, and the master switch returns "".
        """
        settings = load_settings()
        if not settings.share_context:
            return ""
        snapshot: dict = {}
        if settings.allows(ACTIVE_APP):
            snapshot["active_window"] = {
                "title": self.active_window_title,
                "app": self.active_window_app,
            }
            snapshot["active_space"] = self.active_space
        if settings.allows(OPEN_FILES):
            snapshot["open_files"] = self._get_open_files()
        if settings.allows(TERMINAL):
            snapshot["terminal_commands"] = self._get_terminal_commands()
            snapshot["last_stderr"] = self._get_last_stderr()
        if settings.allows(CLIPBOARD):
            snapshot["clipboard_history"] = self._get_clipboard_snapshot()
        return format_context(snapshot, settings) or "No desktop context available."

    @rate_limited(rate=60, window_seconds=60)
    @dbus.service.method("org.axonos.Context", in_signature="i", out_signature="s")
    def GetContextForPrompt(self, max_chars):
        """Context for automatic prompt injection: secrets redacted, size-capped.

        Same items and share_* settings as GetContextString; the clipboard is
        left out while a password manager marks it as sensitive.
        """
        settings = load_settings()
        if not settings.share_context:
            return ""
        snapshot: dict = {}
        if settings.allows(ACTIVE_APP):
            snapshot["active_window"] = {
                "title": self.active_window_title,
                "app": self.active_window_app,
            }
            snapshot["active_space"] = self.active_space
        if settings.allows(TERMINAL):
            snapshot["terminal_commands"] = self._get_terminal_commands(5)
            snapshot["last_stderr"] = self._get_last_stderr()
        if settings.allows(OPEN_FILES):
            snapshot["open_files"] = self._get_open_files()
        if settings.allows(CLIPBOARD) and not self._clipboard_is_secret():
            snapshot["clipboard_history"] = self._get_clipboard_snapshot()[:2]
        text = redact_secrets(format_context(snapshot, settings))
        limit = max(200, min(int(max_chars) or 1500, 8000))
        return clip_context(text, limit)

    @rate_limited(rate=20, window_seconds=60)
    @dbus.service.method("org.axonos.Context", in_signature="s", out_signature="s")
    def SemanticSearch(self, query_text):
        """Performs vector search in the indexed documents using sqlite-vec."""
        conn = None
        try:
            import sqlite3
            from array import array

            import sqlite_vec

            # 1. Fetch embedding of query_text via Brain service
            brain_obj = self.session_bus.get_object("org.axonos.Brain", "/org/axonos/Brain")
            brain_interface = dbus.Interface(brain_obj, "org.axonos.Brain")
            emb_json = brain_interface.GetEmbeddings(query_text, "")
            emb = json.loads(emb_json)
            if not emb or not isinstance(emb, list) or not isinstance(emb[0], (int, float)):
                return "[]"

            # The whole-file index written by file_indexer.py (files + vec_items);
            # the Search service's chunk index is a different database.
            from constants import CONTEXT_INDEX_DB

            db_path = str(CONTEXT_INDEX_DB)
            if not os.path.exists(db_path):
                return "[]"

            conn = sqlite3.connect(db_path)
            conn.enable_load_extension(True)
            sqlite_vec.load(conn)

            cursor = conn.cursor()
            emb_bytes = array("f", emb).tobytes()

            cursor.execute(
                """
                SELECT f.path, f.content, vec.distance
                FROM vec_items vec
                JOIN files f ON f.id = vec.rowid
                WHERE vec.embedding MATCH ? AND k = 5
                ORDER BY distance
            """,
                (emb_bytes,),
            )

            results = []
            for row in cursor.fetchall():
                results.append({"path": row[0], "content": row[1], "distance": row[2]})
            return json.dumps(results)
        except Exception as e:
            return json.dumps({"error": str(e)})
        finally:
            if conn is not None:
                conn.close()

    # ------------------------------------------------------------------
    # D-Bus Signals
    # ------------------------------------------------------------------

    @dbus.service.signal("org.axonos.Context", signature="s")
    def ContextChanged(self, context_json):
        """Fires when any critical context parameter changes."""
        pass

    # ------------------------------------------------------------------
    # Clipboard Watcher
    # ------------------------------------------------------------------

    def _start_clipboard_watcher(self):
        """Starts a background clipboard watcher using wl-paste (Wayland) or xclip (X11)."""
        self._load_config()
        if not self.track_clipboard:
            logger.info("Clipboard tracking is disabled by privacy settings.")
            return

        # Try Wayland first (wl-paste --watch), fall back to polling xclip
        try:
            self._clipboard_watcher = subprocess.Popen(
                ["wl-paste", "--watch", "cat"],
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
            )
            # Read clipboard changes in a GLib IO watch
            if self._clipboard_watcher.stdout is not None:
                self._stdout_ref = self._clipboard_watcher.stdout  # prevent GC
                self._clipboard_watch_id = GLib.unix_fd_add_full(
                    GLib.PRIORITY_DEFAULT,
                    self._stdout_ref.fileno(),
                    GLib.IOCondition.IN | GLib.IOCondition.HUP,
                    self._on_clipboard_data,
                )
            logger.info("Clipboard watcher started (Wayland/wl-paste)")
            return
        except FileNotFoundError:
            logger.debug("wl-paste not found, trying X11 fallback")
        except Exception as e:
            logger.debug("wl-paste failed: %s", e)

        self._start_xclip_polling()

    def _start_xclip_polling(self):
        """X11 fallback: poll xclip every 2 seconds."""
        self._last_xclip_content = ""
        GLib.timeout_add_seconds(2, self._poll_xclip)
        logger.info("Clipboard watcher started (X11/xclip polling)")

    def _cleanup(self):
        """Terminate the clipboard watcher subprocess and close DB connections on shutdown."""
        if self._clipboard_store is not None:
            try:
                self._clipboard_store.close_all()
            except Exception:
                pass
        if self._clipboard_watcher is not None:
            try:
                self._clipboard_watcher.terminate()
                self._clipboard_watcher.wait(timeout=2)
            except Exception:
                try:
                    self._clipboard_watcher.kill()
                except Exception:
                    pass
            self._clipboard_watcher = None
        if self._clipboard_watch_id is not None:
            try:
                GLib.source_remove(self._clipboard_watch_id)
            except Exception:
                pass
            self._clipboard_watch_id = None

    def _on_clipboard_data(self, fd, condition):
        """GLib IO callback for wl-paste --watch output."""
        data = b""
        if condition & GLib.IO_IN:
            try:
                data = os.read(fd, 4096)
            except OSError as e:
                logger.debug("Clipboard data read error: %s", e)
        if not data:
            # Hang-up or end of file: wl-paste exited. On an X11 session it is
            # installed but cannot reach a compositor and quits at once, so
            # fall back to xclip instead of silently tracking nothing.
            self._clipboard_watch_id = None  # returning False removes the source
            watcher, self._clipboard_watcher = self._clipboard_watcher, None
            if watcher is not None:
                try:
                    watcher.wait(timeout=1)
                except Exception:
                    watcher.kill()
            logger.info("wl-paste watcher exited; using xclip polling")
            self._start_xclip_polling()
            return False
        self._load_config()
        if not self.track_clipboard:
            return True
        try:
            text = data.decode("utf-8", errors="replace").strip()
            if text and not self._clipboard_is_secret():
                added = self._clipboard_store.add(text)
                if added:
                    with self._clipboard_lock:
                        self._clipboard_history = self._clipboard_store.to_deque()
                    self.ContextChanged(self._change_summary())
        except Exception as e:
            logger.debug("Clipboard data error: %s", e)
        return True  # keep watching

    @staticmethod
    def _clipboard_is_secret() -> bool:
        """True when a password manager marked the clipboard as sensitive."""
        try:
            result = subprocess.run(
                ["wl-paste", "--list-types"], capture_output=True, text=True, timeout=1
            )
        except (OSError, subprocess.SubprocessError):
            return False
        return "x-kde-passwordManagerHint" in result.stdout

    @dbus.service.method("org.axonos.Context", in_signature="b", out_signature="")
    def Throttle(self, enabled):
        """Poll less often (game mode). The Wayland clipboard watcher is event driven."""
        self._throttled = bool(enabled)
        logger.info("Context polling %s", "throttled" if self._throttled else "normal")

    def _poll_xclip(self):
        """Polls xclip for clipboard changes (X11 fallback)."""
        if self._throttled:
            self._poll_ticks += 1
            if self._poll_ticks % _THROTTLE_FACTOR:
                return True  # every 2 s normally, every 10 s while throttled
        self._load_config()
        if not self.track_clipboard:
            return True
        try:
            result = subprocess.run(
                ["xclip", "-selection", "clipboard", "-o"],
                capture_output=True,
                text=True,
                timeout=1,
            )
            text = result.stdout.strip()
            if text:
                added = self._clipboard_store.add(text)
                if added:
                    with self._clipboard_lock:
                        self._clipboard_history = self._clipboard_store.to_deque()
                    self.ContextChanged(self._change_summary())
        except Exception as e:
            logger.debug("xclip poll error: %s", e)
        return True  # keep polling

    # ------------------------------------------------------------------
    # Context Fetching Helpers
    # ------------------------------------------------------------------

    def _get_open_files(self):
        self._load_config()
        if not self.track_open_files:
            return []
        editor_names = {"gedit", "code", "vim", "nvim", "nano"}
        found_pids = []
        try:
            for entry in Path("/proc").iterdir():
                if not entry.name.isdigit():
                    continue
                comm_file = entry / "comm"
                try:
                    comm = comm_file.read_text().strip()
                except OSError:
                    continue
                if comm in editor_names:
                    found_pids.append(int(entry.name))
        except Exception as e:
            logger.debug("Failed to scan /proc for open files: %s", e)
            return []

        unique_paths = []
        seen = set()
        for pid in found_pids:
            fd_dir = Path(f"/proc/{pid}/fd")
            try:
                for fd_entry in fd_dir.iterdir():
                    try:
                        target = os.readlink(str(fd_entry))
                    except OSError:
                        continue
                    if not target.startswith("/"):
                        continue
                    p = Path(target)
                    try:
                        if not p.is_file():
                            continue
                    except OSError:
                        continue
                    if target not in seen and not _is_sensitive_path(target):
                        seen.add(target)
                        unique_paths.append(target)
                    if len(unique_paths) >= 10:
                        break
            except (PermissionError, OSError):
                continue
            if len(unique_paths) >= 10:
                break
        return unique_paths

    def _get_terminal_commands(self, n=10):
        self._load_config()
        if not self.track_terminal_history:
            return []

        # Check all candidate history files
        candidates = [
            Path.home() / ".bash_history",
            Path.home() / ".zsh_history",
            Path.home() / ".local" / "share" / "fish" / "fish_history",
        ]

        # Find the most recently modified history file
        active_path = None
        active_mtime = 0.0
        for p in candidates:
            try:
                mtime = p.stat().st_mtime
                if mtime > active_mtime:
                    active_mtime = mtime
                    active_path = p
            except OSError:
                continue

        if active_path is None:
            return []

        # Return cached results if file hasn't changed
        cache_key = str(active_path)
        if (
            self._terminal_cache is not None
            and self._terminal_cache_mtime.get(cache_key) == active_mtime
        ):
            return self._terminal_cache[-n:]

        # Read and parse the history file
        commands = self._read_history_file(active_path)
        self._terminal_cache = commands
        self._terminal_cache_mtime[cache_key] = active_mtime
        # Prune: keep only the 5 most recently accessed entries
        if len(self._terminal_cache_mtime) > 5:
            mtimes = self._terminal_cache_mtime
            oldest = sorted(mtimes, key=lambda k: mtimes[k])
            for k in oldest[:-5]:
                self._terminal_cache_mtime.pop(k, None)
        return commands[-n:]

    def _read_history_file(self, path, max_lines=50):
        """Read and parse a shell history file, returning the last max_lines commands."""
        commands = []
        try:
            with open(path, errors="replace") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    # Bash: skip timestamp lines
                    if path.name == ".bash_history" and line.startswith("#"):
                        continue
                    # Zsh extended format: `: <timestamp>:<duration>;command`
                    match = re.match(r"^:\s*\d+:\d+(?::\d+)?;(.+)$", line)
                    if match:
                        commands.append(match.group(1))
                    # Fish format: `- cmd: command`
                    elif path.name == "fish_history":
                        fish_match = re.match(r"^- cmd: (.+)$", line)
                        if fish_match:
                            commands.append(fish_match.group(1))
                    else:
                        commands.append(line)
                    if len(commands) > max_lines * 2:
                        commands = commands[-max_lines:]
        except Exception as e:
            logger.debug("Failed to read history file %s: %s", path, e)
        return commands[-max_lines:]

    def _get_last_stderr(self):
        stderr_file = AXON_DIR / "last_stderr"
        try:
            if stderr_file.exists():
                content = stderr_file.read_text(errors="replace").strip()
                return content if content else None
        except Exception as e:
            logger.debug("Failed to read last_stderr: %s", e)
        return None


if __name__ == "__main__":
    ContextService.main()
