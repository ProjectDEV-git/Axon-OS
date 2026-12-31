#!/usr/bin/env python3
"""Generate the Axon OS wallpapers: a keyboard in each keycap set's desk colour.

Writes axon-keycaps-<set>-light.png and -dark.png for every set in
theme/tokens/axon-tokens.json, and axon-backgrounds.xml, which lists them in
GNOME's Background settings. The keys stay close to the desk colour on
purpose: icons and windows sit on top of them all day.

Needs Pillow. Run after changing a set, and commit the output:

    python3 theme/wallpapers/generate_keycaps.py
"""

from __future__ import annotations

import sys
from pathlib import Path

from PIL import Image, ImageDraw

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent.parent / "scripts"))

from gen_tokens import PAPER, keycap_names, light, load_tokens, mix

W, H = 2560, 1440
SCALE = 2
PITCH, KEY, RADIUS, SHIFT = 200, 184, 22, 60
INSTALLED = "/usr/share/backgrounds/axon"

ENTRY = """  <wallpaper deleted="false">
    <name>{name}</name>
    <filename>{folder}/{file}</filename>{dark}
    <options>zoom</options>
    <shade_type>solid</shade_type>
    <pcolor>{colour}</pcolor>
    <scolor>{colour}</scolor>
  </wallpaper>
"""


def desk_colour(desk: str, dark: bool) -> str:
    """Return the desk colour, darkened in dark style so it doesn't glare."""
    return mix(desk, "#0E0F12", 0.68) if dark and light(desk) > 0.05 else desk


def draw(desk: str) -> Image.Image:
    """Draw staggered rows of blank keycaps on a desk colour."""
    top, edge = mix(desk, PAPER, 0.12), mix(desk, "#000000", 0.07)
    image = Image.new("RGB", (W * SCALE, H * SCALE), desk)
    pen = ImageDraw.Draw(image)

    def block(colour: str, x: float, y: float, w: float, h: float, radius: float) -> None:
        box = [round(v * SCALE) for v in (x, y, x + w, y + h)]
        pen.rounded_rectangle(box, radius * SCALE, fill=colour)

    for line in range(H // PITCH + 1):
        for n in range(-1, W // PITCH + 1):
            x, y = n * PITCH + line * SHIFT % PITCH, line * PITCH + 10
            block(edge, x, y, KEY, KEY, RADIUS)
            block(top, x + KEY * 0.07, y + KEY * 0.04, KEY * 0.86, KEY * 0.8, RADIUS * 0.8)
    # Three flat colours plus their blended edges: a palette keeps each file small.
    return image.resize((W, H), Image.Resampling.LANCZOS).quantize(64, dither=Image.Dither.NONE)


def main() -> int:
    """Write every wallpaper and the list GNOME reads."""
    tokens = load_tokens()
    entries = []
    for name in keycap_names(tokens):
        desk = tokens["keycaps"][name]["desk"]
        for variant in ("light", "dark"):
            path = HERE / f"axon-keycaps-{name}-{variant}.png"
            draw(desk_colour(desk, variant == "dark")).save(path, optimize=True)
        dark = f"{INSTALLED}/axon-keycaps-{name}-dark.png"
        entries.append(
            ENTRY.format(
                name=f"Axon Keycaps {name.title()}",
                folder=INSTALLED,
                file=f"axon-keycaps-{name}-light.png",
                dark=f"\n    <filename-dark>{dark}</filename-dark>",
                colour=desk,
            )
        )
    entries.append(
        ENTRY.format(
            name="Axon Aurora",
            folder=INSTALLED,
            file="axon-aurora.png",
            dark="",
            colour="#07070c",
        )
    )
    (HERE / "axon-backgrounds.xml").write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<!DOCTYPE wallpapers SYSTEM "gnome-wp-list.dtd">\n'
        "<wallpapers>\n" + "".join(entries) + "</wallpapers>\n",
        encoding="utf-8",
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
