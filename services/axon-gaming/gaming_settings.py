"""User settings for game mode, stored as JSON in ``~/.config/axon/gaming.json``."""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any

DEFAULTS: dict[str, bool] = {
    # Unload AI models and refuse GPU work while a game runs
    "pause_ai": True,
    # Answer AI requests with the user's cloud provider instead of pausing them
    "use_cloud": False,
    # Stop the file indexer while a game runs
    "pause_indexing": True,
    # Start game mode for Steam games on their own, whether or not they use GameMode
    "steam_games": True,
    # Opt-in GameMode GPU performance level (experimental until benchmarks land)
    "gpu_optimisations": False,
}

# Written to ~/.config/gamemode.ini when gpu_optimisations is on (overrides /etc).
_GPU_INI = """\
; Written by Axon OS when "GPU performance tweaks" is enabled in Game Center.
; Remove this file or turn the setting off to undo. Experimental until
; docs/benchmarks/ results beat stock Ubuntu (see docs/benchmarks/GATE.md).
[gpu]
apply_gpu_optimisations=accept-responsibility
amd_performance_level=high
"""


def load(path: Path) -> dict[str, bool]:
    """Read the settings, falling back to defaults for anything missing or invalid."""
    settings = dict(DEFAULTS)
    try:
        data: Any = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return settings
    if isinstance(data, dict):
        for key in DEFAULTS:
            if isinstance(data.get(key), bool):
                settings[key] = data[key]
    return settings


def save(path: Path, settings: dict[str, bool]) -> None:
    """Write the settings atomically."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".gaming-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({k: bool(settings.get(k, d)) for k, d in DEFAULTS.items()}, f, indent=2)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def gamemode_user_ini(config_home: Path | None = None) -> Path:
    """Path to the per-user GameMode override file."""
    base = config_home or Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    return Path(base) / "gamemode.ini"


def apply_gpu_optimisations(enabled: bool, config_home: Path | None = None) -> Path:
    """Create or remove ``~/.config/gamemode.ini`` GPU section for GameMode.

    Off by default and labeled experimental until benchmark results exist.

    Raises:
        FileExistsError: turning it on when the user has their own ``gamemode.ini``.
    """
    path = gamemode_user_ini(config_home)
    if enabled:
        if path.exists() and "Written by Axon OS" not in path.read_text(
            encoding="utf-8", errors="replace"
        ):
            raise FileExistsError(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(_GPU_INI, encoding="utf-8")
    elif path.is_file():
        text = path.read_text(encoding="utf-8", errors="replace")
        if "Written by Axon OS" in text:
            path.unlink(missing_ok=True)
    return path
