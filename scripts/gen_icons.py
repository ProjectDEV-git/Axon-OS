#!/usr/bin/env python3
"""Generate the Axon app icons from one specification.

Every icon is a flat two-tone keycap on a 128-unit grid with one filled
symbol printed on it. The key colours come from the Classic keycap set in
theme/tokens/axon-tokens.json. The same symbol, alone on a 16-unit grid, is
the symbolic version, which GTK and the taskbar recolour.

Outputs:
  theme/axon-icons/scalable/apps/<name>.svg
  theme/axon-icons/symbolic/apps/<name>-symbolic.svg

Usage:
  python3 scripts/gen_icons.py          write the files
  python3 scripts/gen_icons.py --check  exit 1 if any file is out of date
"""

from __future__ import annotations

import argparse
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import gen_tokens

THEME = ROOT / "theme" / "axon-icons"
COLOUR_DIR = THEME / "scalable" / "apps"
SYMBOLIC_DIR = THEME / "symbolic" / "apps"

SYMBOLIC_FILL = "#2e3436"


def _n(v: float) -> str:
    """Compact number: at most two decimals, no trailing zeros."""
    s = f"{v:.2f}".rstrip("0").rstrip(".")
    return "0" if s == "-0" else s


def hexagon(cx: float, cy: float, r: float) -> list[tuple[float, float]]:
    """Pointy-top hexagon, the Axon mark."""
    return [
        (
            cx + r * math.cos(math.radians(-90 + 60 * k)),
            cy + r * math.sin(math.radians(-90 + 60 * k)),
        )
        for k in range(6)
    ]


def poly_path(points: list[tuple[float, float]]) -> str:
    return "M" + " L".join(f"{_n(x)},{_n(y)}" for x, y in points) + " Z"


def rrect(x: float, y: float, w: float, h: float, r: float, reverse: bool = False) -> str:
    """Rounded rectangle path; *reverse* runs it the other way (for holes)."""
    r = min(r, w / 2, h / 2)
    if not reverse:
        return (
            f"M{_n(x + r)},{_n(y)} H{_n(x + w - r)} A{_n(r)},{_n(r)} 0 0 1 {_n(x + w)},{_n(y + r)} "
            f"V{_n(y + h - r)} A{_n(r)},{_n(r)} 0 0 1 {_n(x + w - r)},{_n(y + h)} H{_n(x + r)} "
            f"A{_n(r)},{_n(r)} 0 0 1 {_n(x)},{_n(y + h - r)} V{_n(y + r)} "
            f"A{_n(r)},{_n(r)} 0 0 1 {_n(x + r)},{_n(y)} Z"
        )
    return (
        f"M{_n(x + r)},{_n(y)} A{_n(r)},{_n(r)} 0 0 0 {_n(x)},{_n(y + r)} V{_n(y + h - r)} "
        f"A{_n(r)},{_n(r)} 0 0 0 {_n(x + r)},{_n(y + h)} H{_n(x + w - r)} "
        f"A{_n(r)},{_n(r)} 0 0 0 {_n(x + w)},{_n(y + h - r)} V{_n(y + r)} "
        f"A{_n(r)},{_n(r)} 0 0 0 {_n(x + w - r)},{_n(y)} Z"
    )


def thick_polyline(points: list[tuple[float, float]], width: float) -> list[tuple[float, float]]:
    """Outline of a polyline stroked at *width*: mitred joins, square ends."""
    h = width / 2
    left, right = [], []
    n = len(points)
    for i, (px, py) in enumerate(points):
        normals = []
        for j in (i - 1, i):
            if 0 <= j < n - 1:
                (ax, ay), (bx, by) = points[j], points[j + 1]
                length = math.hypot(bx - ax, by - ay)
                normals.append((-(by - ay) / length, (bx - ax) / length))
        nx = sum(v[0] for v in normals)
        ny = sum(v[1] for v in normals)
        length = math.hypot(nx, ny)
        nx, ny = nx / length, ny / length
        # Miter length: half width over the cosine of half the turn angle
        cos_half = nx * normals[0][0] + ny * normals[0][1]
        m = h / max(cos_half, 0.3)
        left.append((px + nx * m, py + ny * m))
        right.append((px - nx * m, py - ny * m))
    # Square ends: push the first and last pairs out along the segment by half width
    for idx, (a, b) in ((0, (points[0], points[1])), (-1, (points[-1], points[-2]))):
        dx, dy = a[0] - b[0], a[1] - b[1]
        length = math.hypot(dx, dy)
        ex, ey = dx / length * h, dy / length * h
        left[idx] = (left[idx][0] + ex, left[idx][1] + ey)
        right[idx] = (right[idx][0] + ex, right[idx][1] + ey)
    return left + right[::-1]


def annular_sector(cx: float, cy: float, r_out: float, r_in: float, a0: float, a1: float) -> str:
    """Filled arc band from angle a0 to a1 (degrees, clockwise on screen)."""

    def p(r: float, a: float) -> str:
        return f"{_n(cx + r * math.cos(math.radians(a)))},{_n(cy + r * math.sin(math.radians(a)))}"

    large = 1 if (a1 - a0) % 360 > 180 else 0
    return (
        f"M{p(r_out, a0)} A{_n(r_out)},{_n(r_out)} 0 {large} 1 {p(r_out, a1)} "
        f"L{p(r_in, a1)} A{_n(r_in)},{_n(r_in)} 0 {large} 0 {p(r_in, a0)} Z"
    )


def arrowhead(cx: float, cy: float, r: float, a: float, size: float) -> list[tuple[float, float]]:
    """Triangle at angle *a* on a circle, pointing clockwise along the tangent."""
    px, py = cx + r * math.cos(math.radians(a)), cy + r * math.sin(math.radians(a))
    tx, ty = -math.sin(math.radians(a)), math.cos(math.radians(a))
    nx, ny = math.cos(math.radians(a)), math.sin(math.radians(a))
    return [
        (px + tx * size, py + ty * size),
        (px - tx * size * 0.5 + nx * size, py - ty * size * 0.5 + ny * size),
        (px - tx * size * 0.5 - nx * size, py - ty * size * 0.5 - ny * size),
    ]


def circle_path(cx: float, cy: float, r: float, reverse: bool = False) -> str:
    sweep = 0 if reverse else 1
    return (
        f"M{_n(cx - r)},{_n(cy)} A{_n(r)},{_n(r)} 0 1 {sweep} {_n(cx + r)},{_n(cy)} "
        f"A{_n(r)},{_n(r)} 0 1 {sweep} {_n(cx - r)},{_n(cy)} Z"
    )


TITLES = {
    "axon-os": "Axon OS",
    "axon-welcome": "Welcome to Axon OS",
    "axon-ai-panel": "Axon AI Panel",
    "axon-intent-bar": "Axon Intent Bar",
    "axon-files": "Axon Files",
    "axon-terminal": "Axon Terminal",
    "axon-settings": "Axon Settings",
    "axon-installer": "Install Axon OS",
    "axon-updater": "Axon Update",
    "axon-windows-app": "Windows program",
    "axon-shortcuts": "Axon Shortcuts",
    "axon-game-center": "Game Center",
    "axon-today": "Today",
}


def _hex_ring(cx: float, cy: float, r_out: float, r_in: float) -> str:
    return poly_path(hexagon(cx, cy, r_out)) + " " + poly_path(hexagon(cx, cy, r_in)[::-1])


# (grid size, filled even-odd paths) for each symbol
MARK = (16, [_hex_ring(8, 8, 7.6, 5.6), circle_path(8, 8, 2.1)])
SYMBOLS: dict[str, tuple[int, list[str]]] = {
    "axon-today": (
        24,
        [
            "M3 4h3.5V2h3v2h5V2h3v2H21v4.5H3z M3 10.5h18V22H3z "
            "M7.4 16.3l3.6 3.6 5.9-5.9-1.8-1.8-4.1 4.1-1.8-1.8z"
        ],
    ),
    "axon-os": MARK,
    "axon-welcome": MARK,
    "axon-ai-panel": (24, ["M2 3h20v14H12l-5.5 5v-5H2z M6 7v2h12V7z M6 11v2h7v-2z"]),
    "axon-intent-bar": (
        16,
        [
            rrect(0.5, 3.5, 15, 9, 1.5) + " " + rrect(2, 5, 12, 6, 0.4, reverse=True),
            circle_path(5.3, 7.6, 1.9) + " " + circle_path(5.3, 7.6, 0.9, True),
            poly_path(thick_polyline([(6.6, 8.9), (7.6, 9.9)], 1.1)),
            "M9.6 6h1.4v4H9.6z",
        ],
    ),
    "axon-files": (24, ["M2 4h7.5l2.5 3H22v2.5H2z M2 11.5h20V20H2z"]),
    "axon-terminal": (
        24,
        ["M3 6.5L5.5 4l8 8-8 8L3 17.5 8.5 12z M12.5 17H21v3.5h-8.5z"],
    ),
    "axon-settings": (
        24,
        [
            "M2 5.5h9.5v3H2z M13 3h4v8h-4z M18.5 5.5H22v3h-3.5z "
            "M2 15.5h3.5v3H2z M7 13h4v8H7z M12.5 15.5H22v3h-9.5z"
        ],
    ),
    "axon-installer": (
        16,
        ["M7 1h2v5h3L8 10.4 4 6h3z M1.5 9h2v3.5h9V9h2v5.5h-13z"],
    ),
    "axon-updater": (
        16,
        [
            annular_sector(8, 8, 6.9, 5.1, 200, 318),
            annular_sector(8, 8, 6.9, 5.1, 20, 138),
            poly_path(arrowhead(8, 8, 6, 330, 2.9)),
            poly_path(arrowhead(8, 8, 6, 150, 2.9)),
        ],
    ),
    "axon-windows-app": (16, ["M1 2h14v12H1z M2.6 5.4v7h10.8v-7z", "M6.5 6.6v4.6L10.5 8.9z"]),
    "axon-game-center": (
        24,
        [
            "M7 5h10c3 0 4.3 2 4.9 6l.8 5.3c.4 3.2-3 4.4-4.8 2L15.9 16H8.1l-2 2.3c-1.8 2.4-5.2 "
            "1.2-4.8-2L2.1 11C2.7 7 4 5 7 5z M7 7.5v2H5v2h2v2h2v-2h2v-2H9v-2z "
            "M16.7 7.4h2.2v2.2h-2.2z M14.2 10.6h2.2v2.2h-2.2z"
        ],
    ),
    "axon-shortcuts": (
        16,
        [
            rrect(0.5, 3, 15, 10, 1.5) + " " + rrect(2, 4.5, 12, 7, 0.4, reverse=True),
            "M3.2 5.7h1.6v1.6H3.2z M5.8 5.7h1.6v1.6H5.8z M8.5 5.7h1.6v1.6H8.5z "
            "M11.2 5.7h1.6v1.6h-1.6z M5 8.7h6v1.6H5z",
        ],
    ),
}

# Key colour of each icon, matching keyGroup() in shell/axon-shell/ui-logic.js
KEYS = {
    "axon-os": "accent",
    "axon-welcome": "base",
    "axon-ai-panel": "base",
    "axon-intent-bar": "base",
    "axon-files": "base",
    "axon-terminal": "mod",
    "axon-settings": "mod",
    "axon-installer": "mod",
    "axon-updater": "mod",
    "axon-windows-app": "base",
    "axon-shortcuts": "base",
    "axon-game-center": "extra",
    "axon-today": "base",
}

ICONS = tuple(KEYS)
PALETTE = gen_tokens.load_tokens()["variants"]["light"]


def _paths(name: str, colour: str, scale: float) -> str:
    grid, paths = SYMBOLS[name]
    transform = "" if scale == grid else f' transform="scale({scale / grid:.4f})"'
    return "".join(f'<path d="{d}" fill="{colour}" fill-rule="evenodd"{transform}/>' for d in paths)


def colour_svg(name: str) -> str:
    key = f"key_{KEYS[name]}"
    face, ink, edge = (PALETTE[k] for k in (key, f"{key}_fg", f"{key}_edge"))
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" width="128" height="128" viewBox="0 0 128 128">'
        f"<title>{TITLES[name]}</title>"
        f'<path d="{rrect(10, 8, 108, 112, 22)}" fill="{edge}"/>'
        f'<path d="{rrect(17, 11, 94, 94, 16)}" fill="{face}"/>'
        f'<g transform="translate(30 24)">{_paths(name, ink, 68)}</g></svg>\n'
    )


def symbolic_svg(name: str) -> str:
    """Filled shapes only, so GTK can recolour them."""
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 16 16">'
        f"{_paths(name, SYMBOLIC_FILL, 16)}</svg>\n"
    )


def generate() -> dict[Path, str]:
    out: dict[Path, str] = {}
    for name in ICONS:
        out[COLOUR_DIR / f"{name}.svg"] = colour_svg(name)
        out[SYMBOLIC_DIR / f"{name}-symbolic.svg"] = symbolic_svg(name)
    return out


def stale(files: dict[Path, str]) -> list[Path]:
    return [p for p, t in files.items() if not p.is_file() or p.read_text(encoding="utf-8") != t]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--check", action="store_true", help="fail if outputs are out of date")
    args = parser.parse_args(argv)
    files = generate()
    out_of_date = stale(files)
    if args.check:
        for path in out_of_date:
            sys.stdout.write(f"out of date: {path.relative_to(ROOT)}\n")
        return 1 if out_of_date else 0
    for path in out_of_date:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(files[path], encoding="utf-8")
        sys.stdout.write(f"wrote {path.relative_to(ROOT)}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
