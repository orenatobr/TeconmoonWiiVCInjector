#!/usr/bin/env python3
"""Writes the table the app and patch_wup.py pick the Pro Controller mode from: one Wii disc ID and one letter per line.

The source is GameTDB's database, https://www.gametdb.com/wiitdb.zip (wiitdb.xml inside). The letter is the controller the Pro
has to stand for, the first that applies, so that games rumble wherever they can:

    p  MotionPlus is required: the firmware pretends to have one (the gyroscopes follow the right stick)
    n  Wii Remote and Nunchuk: the game takes a Nunchuk, required or not
    r  Wii Remote alone, held sideways: every other game that takes a Wii Remote
    c  Classic Controller: only a game that takes no Wii Remote
    o  (only from the overrides) Wii Remote held sideways and turned upright: Metroid: Other M

wii-controls-overrides.txt has the last word, for what the database gets wrong or cannot say (a game played with the remote
pointed at the screen is "u", and a Nunchuk game whose pointer must rest in the middle of the camera, because it does not
turn on KPAD's aiming mode, is "f"; a game that needs a MotionPlus and works with an emulated one is "p").

Usage:
    gen_controls.py wiitdb.xml [--out FILE]
"""

from __future__ import annotations

import argparse
import logging
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

logger = logging.getLogger("gen_controls")
HERE = Path(__file__).resolve().parent
DEFAULT_OUT = HERE.parent / "TeconMoonWiiVCInjector" / "Assets" / "procon" / "wii-controls.txt"
OVERRIDES = HERE / "wii-controls-overrides.txt"
DISC_TYPES = ("", "CUSTOM")  # retail Wii discs have no type; custom discs only fill the IDs no retail disc has


def mode_of(controls: dict[str, bool]) -> str:
    """The letter for a game, from its controls as {type: required}."""
    if controls.get("motionplus"):
        return "p"
    if "nunchuk" in controls:
        return "n"
    return "r" if "wiimote" in controls else "c"


def table(root: ET.Element) -> dict[str, str]:
    """Four character disc ID to mode letter, for every disc that lists its controls."""
    modes: dict[str, str] = {}
    games = root.findall("game")
    for kind in DISC_TYPES:
        for game in games:
            disc = (game.findtext("id") or "")[:4]
            controls = {c.get("type", ""): c.get("required") == "true" for c in game.iter("control")}
            if (game.findtext("type") or "") == kind and len(disc) == 4 and controls:
                modes.setdefault(disc, mode_of(controls))
    return modes


def main(argv: list[str]) -> int:
    """Writes the table; returns 0."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("xml", type=Path)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args(argv[1:])
    logging.basicConfig(level=logging.INFO, format="%(message)s")

    data = args.xml.read_bytes()
    if b"<!ENTITY" in data:  # the database declares none; a declared entity could expand without end or read other files
        raise ValueError(f"{args.xml} declares XML entities")
    root = ET.fromstring(data)
    overrides = dict(line.split()[:2] for line in OVERRIDES.read_text().splitlines() if line and not line.startswith("#"))
    modes = table(root) | overrides
    header = f"# Controller each Wii disc needs, from https://www.gametdb.com (version {root[0].get('version')}). See gen_controls.py\n"
    args.out.write_text(header + "".join(f"{disc} {mode}\n" for disc, mode in sorted(modes.items())))
    logger.info("%s: %d discs", args.out, len(modes))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
