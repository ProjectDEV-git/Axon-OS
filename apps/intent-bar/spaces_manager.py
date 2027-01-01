"""Spaces management for Axon OS Intent Bar."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / "services"))
from constants import AXON_DIR

SPACES_FILE: Path = AXON_DIR / "spaces.json"
_CURRENT_SPACE_FILE: Path = AXON_DIR / "current_space"

_DEFAULT_COLOR: str = "#5189d6"
_SHELL_FILE: Path = Path.home() / ".axon" / "spaces.json"


def shell_spaces() -> tuple[list[Space], int]:
    """The Spaces of Axon Shell in Super+1 to Super+9 order, and which one is active."""
    try:
        saved = json.loads(_SHELL_FILE.read_text(encoding="utf-8"))
        found = [Space(str(s["id"]), str(s["name"]), str(s["color"])) for s in saved["spaces"]]
        return found, int(saved["currentIndex"])
    except (OSError, ValueError, KeyError, TypeError):
        return [], 0


@dataclass
class Space:
    """Represents a single Axon OS workspace."""

    id: str
    name: str
    color: str = _DEFAULT_COLOR
    app_ids: list[str] = field(default_factory=list)
    last_active: float = field(default_factory=time.time)

    # ------------------------------------------------------------------
    # Serialisation helpers
    # ------------------------------------------------------------------

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Space:
        """Construct a Space from a plain dictionary."""
        return cls(
            id=data["id"],
            name=data["name"],
            color=data.get("color", _DEFAULT_COLOR),
            app_ids=data.get("app_ids", []),
            last_active=data.get("last_active", time.time()),
        )

    def to_dict(self) -> dict[str, Any]:
        """Serialise this Space to a plain dictionary."""
        return {
            "id": self.id,
            "name": self.name,
            "color": self.color,
            "app_ids": self.app_ids,
            "last_active": self.last_active,
        }


class SpacesManager:
    """Persist and manage Axon OS spaces on disk."""

    def __init__(self) -> None:
        AXON_DIR.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._spaces: dict[str, Space] = {}
        self._load()

    # ------------------------------------------------------------------
    # Persistence
    # ------------------------------------------------------------------

    def _load(self) -> None:
        """Load spaces from disk; create a default space if none exist."""
        with self._lock:
            if SPACES_FILE.exists():
                try:
                    raw: list[dict[str, Any]] = json.loads(SPACES_FILE.read_text())
                    for item in raw:
                        space = Space.from_dict(item)
                        self._spaces[space.id] = space
                except (json.JSONDecodeError, KeyError) as exc:
                    import logging

                    logging.getLogger(__name__).warning(
                        "Corrupted spaces.json, creating default: %s", exc
                    )

            if not self._spaces:
                default = Space(
                    id=str(uuid.uuid4()),
                    name="My Space",
                    color=_DEFAULT_COLOR,
                )
                self._spaces[default.id] = default
                self._save()

    def _save(self) -> None:
        """Persist the current spaces list to disk (atomic write)."""
        data = [s.to_dict() for s in self._spaces.values()]
        SPACES_FILE.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_path = tempfile.mkstemp(dir=str(SPACES_FILE.parent), suffix=".tmp")
        try:
            with os.fdopen(fd, "w") as f:
                json.dump(data, f, indent=2)
            Path(tmp_path).replace(SPACES_FILE)  # atomic on POSIX
        except Exception:
            Path(tmp_path).unlink(missing_ok=True)
            raise

    # ------------------------------------------------------------------
    # Queries
    # ------------------------------------------------------------------

    def get_spaces(self) -> list[Space]:
        """Return the Spaces of Axon Shell, else this file's, most recently used first."""
        if found := shell_spaces()[0]:
            return found
        with self._lock:
            return sorted(self._spaces.values(), key=lambda s: s.last_active, reverse=True)

    def get_current_space(self) -> Space | None:
        """Return the currently active space, or None if unset."""
        found, index = shell_spaces()
        if 0 <= index < len(found):
            return found[index]
        if not _CURRENT_SPACE_FILE.exists():
            with self._lock:
                spaces = sorted(self._spaces.values(), key=lambda s: s.last_active, reverse=True)
            return spaces[0] if spaces else None
        try:
            space_id = _CURRENT_SPACE_FILE.read_text().strip()
            with self._lock:
                return self._spaces.get(space_id)
        except OSError:
            return None

    def set_current_space(self, space_id: str) -> None:
        """Write *space_id* to the current-space tracking file (atomic)."""
        fd, tmp_path = tempfile.mkstemp(dir=str(_CURRENT_SPACE_FILE.parent), suffix=".tmp")
        try:
            with os.fdopen(fd, "w") as f:
                f.write(space_id)
            Path(tmp_path).replace(_CURRENT_SPACE_FILE)
        except Exception:
            Path(tmp_path).unlink(missing_ok=True)
            raise
        with self._lock:
            if space_id in self._spaces:
                self._spaces[space_id].last_active = time.time()
                self._save()

    # ------------------------------------------------------------------
    # Mutations
    # ------------------------------------------------------------------

    def create_space(self, name: str, color: str = _DEFAULT_COLOR) -> Space:
        """Create and persist a new space; return it."""
        space = Space(
            id=str(uuid.uuid4()),
            name=name,
            color=color,
        )
        with self._lock:
            self._spaces[space.id] = space
            self._save()
        return space

    def update_space(self, space_id: str, **kwargs: Any) -> Space | None:
        """Update arbitrary fields of a space by keyword arguments."""
        with self._lock:
            space = self._spaces.get(space_id)
            if space is None:
                return None
            for key, value in kwargs.items():
                if hasattr(space, key):
                    setattr(space, key, value)
            self._save()
        return space

    def delete_space(self, space_id: str) -> bool:
        """Delete a space by id; returns True on success."""
        with self._lock:
            if space_id not in self._spaces:
                return False
            del self._spaces[space_id]
            self._save()
        return True

    def add_app_to_space(self, space_id: str, app: str) -> bool:
        """Append *app* to a space's app list if not already present."""
        with self._lock:
            space = self._spaces.get(space_id)
            if space is None:
                return False
            if app not in space.app_ids:
                space.app_ids.append(app)
                self._save()
        return True
