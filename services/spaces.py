"""The user's Spaces: cleaning the saved list and keeping per-app rules in step.

``clean_spaces`` is the twin of ``cleanSpaces()`` in ``shell/axon-shell/ui-logic.js``.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

Spaces = list[tuple[str, str]]

MAX_SPACES = 9
MAX_NAME = 24
PLAIN_COLOR = "#5189d6"


def clean_spaces(pairs: Iterable[tuple[str, str]]) -> Spaces:
    """Usable (name, colour) pairs: named, unique ignoring case, and at most nine."""
    found: Spaces = []
    for name, color in pairs:
        name = " ".join(name.split())[:MAX_NAME].strip()
        if not name or name.lower() in {taken.lower() for taken, _color in found}:
            continue
        found.append((name, color if re.fullmatch(r"#[0-9a-fA-F]{6}", color) else PLAIN_COLOR))
    return found[:MAX_SPACES]


def free_color(spaces: Spaces, palette: Spaces) -> str:
    """The first colour of *palette* that no Space uses yet."""
    used = {color.lower() for _name, color in spaces}
    return next((c for _name, c in palette if c.lower() not in used), PLAIN_COLOR)


def follow_rename(rules: dict[str, str], old: str, new: str | None) -> dict[str, str]:
    """Per-app rules after the Space *old* became *new*, or was removed if that is None."""
    return {
        app: new if target == old and new else target
        for app, target in rules.items()
        if new or target != old
    }
