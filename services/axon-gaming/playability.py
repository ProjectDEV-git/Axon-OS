"""Curated Windows game playability lookups for Game Center and APEX.

Data lives in ``data/gaming/playability.json`` (shipped with axon-gaming-catalog).
Tiers match ``docs/gaming-masterplan.md``. No anti-cheat bypass logic belongs here.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

PLAYABILITY_PATHS = (
    Path("/usr/share/axon/gaming/playability.json"),
    Path(__file__).resolve().parents[2] / "data" / "gaming" / "playability.json",
)

TIERS = frozenset({"verified", "playable", "untested", "wont_run"})
BADGE_LABELS = {
    "verified": "Verified",
    "playable": "Playable",
    "untested": "Untested",
    "wont_run": "Won't run",
}


@dataclass(frozen=True)
class Playability:
    """One title's curated status."""

    key: str
    name: str
    tier: str
    reason: str | None = None
    anticheat: str | None = None
    fix: str | None = None
    notes: str | None = None
    native: bool = False
    steam_app_id: str | None = None

    @property
    def badge(self) -> str:
        return BADGE_LABELS.get(self.tier, "Untested")

    @property
    def blocks_launch(self) -> bool:
        return self.tier == "wont_run"

    def as_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "name": self.name,
            "tier": self.tier,
            "badge": self.badge,
            "reason": self.reason,
            "anticheat": self.anticheat,
            "fix": self.fix,
            "notes": self.notes,
            "native": self.native,
            "steam_app_id": self.steam_app_id,
            "blocks_launch": self.blocks_launch,
        }


def _load_raw(path: Path | None = None) -> dict[str, Any]:
    paths = (path,) if path is not None else PLAYABILITY_PATHS
    for candidate in paths:
        if candidate is None or not candidate.is_file():
            continue
        data = json.loads(candidate.read_text(encoding="utf-8"))
        if isinstance(data, dict) and "titles" in data:
            return data
    return {
        "version": 1,
        "updated": "",
        "awacy_url": "https://areweanticheatyet.com",
        "protondb_url": "https://www.protondb.com",
        "titles": {},
        "by_exe_name": {},
    }


def _entry(
    key: str,
    raw: dict[str, Any],
    *,
    steam_app_id: str | None = None,
) -> Playability:
    tier = str(raw.get("tier") or "untested")
    if tier not in TIERS:
        tier = "untested"
    return Playability(
        key=key,
        name=str(raw.get("name") or key),
        tier=tier,
        reason=raw.get("reason"),
        anticheat=raw.get("anticheat"),
        fix=raw.get("fix"),
        notes=raw.get("notes"),
        native=bool(raw.get("native")),
        steam_app_id=steam_app_id,
    )


def untested(name: str = "Unknown game", *, key: str = "") -> Playability:
    return Playability(key=key or name, name=name, tier="untested")


class PlayabilityDB:
    """In-memory index over the curated JSON."""

    def __init__(self, path: Path | None = None) -> None:
        self._data = _load_raw(path)
        self.awacy_url = str(self._data.get("awacy_url") or "https://areweanticheatyet.com")
        self.protondb_url = str(self._data.get("protondb_url") or "https://www.protondb.com")

    def by_steam_app_id(self, app_id: str | int) -> Playability:
        key = str(app_id).strip()
        raw = self._data.get("titles", {}).get(key)
        if not isinstance(raw, dict):
            return untested(f"Steam app {key}", key=key)
        return _entry(key, raw, steam_app_id=key)

    def by_exe_name(self, filename: str) -> Playability:
        name = Path(filename).name.lower()
        raw = self._data.get("by_exe_name", {}).get(name)
        if not isinstance(raw, dict):
            return untested(Path(filename).name, key=name)
        return _entry(name, raw)

    def lookup(self, query: str) -> Playability:
        """Resolve a Steam app id, exe basename, or fuzzy title name."""
        q = (query or "").strip()
        if not q:
            return untested()
        if q.isdigit():
            return self.by_steam_app_id(q)
        lower = q.lower()
        if lower.endswith(".exe") or "/" in lower or "\\" in lower:
            return self.by_exe_name(lower)

        # Exact / contained name match against curated titles and exe entries
        candidates: list[Playability] = []
        for app_id, raw in self._data.get("titles", {}).items():
            if not isinstance(raw, dict):
                continue
            name = str(raw.get("name") or "")
            if lower == name.lower() or lower in name.lower():
                candidates.append(_entry(str(app_id), raw, steam_app_id=str(app_id)))
        for exe, raw in self._data.get("by_exe_name", {}).items():
            if not isinstance(raw, dict):
                continue
            name = str(raw.get("name") or "")
            if lower == name.lower() or lower in name.lower() or lower == exe:
                candidates.append(_entry(str(exe), raw))
        if not candidates:
            return untested(q, key=q)
        # Prefer wont_run so we never soft-pedal a blocked title, then verified
        order = {"wont_run": 0, "verified": 1, "playable": 2, "untested": 3}
        candidates.sort(key=lambda p: (order.get(p.tier, 9), len(p.name)))
        return candidates[0]

    def library_badges(self, steam_app_ids: list[str]) -> list[dict[str, Any]]:
        return [self.by_steam_app_id(i).as_dict() for i in steam_app_ids]

    def launch_warning(self, play: Playability) -> str | None:
        """Human message if launch should be blocked or strongly warned."""
        if not play.blocks_launch:
            return None
        parts = [f"{play.name} won't run on Axon OS."]
        if play.anticheat:
            parts.append(f"It needs the {play.anticheat} Windows kernel anti-cheat.")
        parts.append("Axon does not bypass kernel anti-cheat.")
        if play.notes:
            parts.append(play.notes)
        parts.append(f"Status: {self.awacy_url}")
        return " ".join(parts)


def default_db() -> PlayabilityDB:
    return PlayabilityDB()
