#!/usr/bin/env python3
"""
Generate the Axon OS Plymouth splash images.

axon.png — 400x400: the shared flat Axon mark (theme/axon_mark.py) on the
    Classic dark ground #24262D, so it matches the app icon and GRUB.
progress-track.png / progress-fill.png — 1x1 solid colours that axon.script
    scales into the progress bar (Plymouth's script API can only draw images):
    track #383A40 (surface_raised), fill #C9452A (the Classic accent).
"""

import os
import sys

from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "theme"))
from axon_mark import GROUND, draw_mark  # noqa: E402

SIZE = 400


def main() -> None:
    logo = draw_mark(SIZE, background=GROUND, fill=0.16)
    logo.convert("RGB").save(os.path.join(HERE, "axon.png"))
    for name, colour in (
        ("progress-track.png", (56, 58, 64)),
        ("progress-fill.png", (201, 69, 42)),
    ):
        Image.new("RGB", (1, 1), colour).save(os.path.join(HERE, name))
    print(f"Written to {HERE}")


if __name__ == "__main__":
    main()
