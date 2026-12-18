#!/usr/bin/env python3
"""Writes pro-controller-layout.svg: the Pro Controller with what each control does as a Wii Remote and Nunchuk (procon.c).

The drawing is original: a plain outline of a Wii U Pro Controller with labels, no artwork of any game or console maker.
When a button changes in procon.c, change BOXES here and run this script again.

Usage:
    layout_svg.py [--out FILE]
"""

from __future__ import annotations

import argparse
import sys
from html import escape
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEFAULT_OUT = HERE / "pro-controller-layout.svg"
WIDTH, HEIGHT = 1600, 920
BUTTON = "#fbbf24"  # what a button does in the game
SYSTEM = "#38bdf8"  # camera view, pause, HOME
STICK = "#4ade80"  # the sticks
# side ("l", "r" or "t", "b" for the top and bottom middle), centre y (or x), title, what it does, colour, where the line ends
BOXES = (
    ("l", 130, "ZL = A", "Jump, select, confirm", BUTTON, (546, 184)),
    ("l", 215, "L = 1", "Wii Remote button 1", BUTTON, (556, 210)),
    ("l", 330, "Left stick = Nunchuk stick", "Move", STICK, (608, 338)),
    ("l", 430, "Hold L3 (left stick click)", "Right stick tilts the remote", STICK, (622, 372)),
    ("l", 535, "D-pad = D-pad", "Change camera view, select options", SYSTEM, (680, 478)),
    ("r", 135, "ZR = B", "Shoot Star Bit, cancel", BUTTON, (1056, 184)),
    ("r", 215, "R = Z (Nunchuk)", "Crouch, dive", BUTTON, (1046, 210)),
    ("r", 300, "X = C (Nunchuk)", "Camera reset", BUTTON, (972, 300)),
    ("r", 380, "A = A", "Jump, select, speak, read, swim", BUTTON, (1012, 344)),
    ("r", 470, "B = B", "Shoot Star Bit, cancel", BUTTON, (968, 393)),
    ("r", 640, "Right stick = pointer", "Pick up Star Bits, point, aim", STICK, (918, 490)),
    ("r", 740, "R3 (right stick click) = 2", "Wii Remote button 2", BUTTON, (916, 514)),
    ("t", 910, "Y = shake", "Spin, attack, activate an object", BUTTON, (910, 318)),
    ("tl", 730, "Minus and plus", "Same buttons: pause menu", SYSTEM, ((760, 322), (840, 322))),
    ("b", 800, "HOME = HOME", "HOME menu", SYSTEM, (800, 362)),
)
BOX_W, BOX_H = 330, 74


def box(side: str, at: int, title: str, text: str, colour: str, target: object) -> str:
    """One label with its line to the control."""
    if side == "l":
        x, y = 40, at - BOX_H // 2
        starts = [(x + BOX_W, at)]
    elif side == "r":
        x, y = WIDTH - 40 - BOX_W, at - BOX_H // 2
        starts = [(x, at)]
    elif side == "t":
        x, y = at - 10, 34
        starts = [(at, y + BOX_H)]
    elif side == "tl":
        x, y = at - 150, 34
        starts = [(at - 40, y + BOX_H), (at + 40, y + BOX_H)]
    else:
        x, y = at - 150, 796
        starts = [(at, y)]
    width = 300 if side in ("t", "tl", "b") else BOX_W
    ends = target if isinstance(target[0], tuple) else (target,)
    lines = "".join(
        f'<line x1="{a[0]}" y1="{a[1]}" x2="{b[0]}" y2="{b[1]}" stroke="{colour}" stroke-width="3"/>'
        f'<circle cx="{b[0]}" cy="{b[1]}" r="6" fill="{colour}"/>'
        for a, b in zip(starts * len(ends) if len(starts) == 1 else starts, ends)
    )
    return (
        f"{lines}"
        f'<rect x="{x}" y="{y}" width="{width}" height="{BOX_H}" rx="14" fill="#0d1733" stroke="{colour}" stroke-width="3"/>'
        f'<text x="{x + 16}" y="{y + 31}" font-size="24" font-weight="700" fill="#ffffff">{escape(title)}</text>'
        f'<text x="{x + 16}" y="{y + 58}" font-size="18" fill="#cbd5e1">{escape(text)}</text>'
    )


CONTROLLER = """
<path d="M 520 300 C 520 250 560 225 620 225 L 980 225 C 1040 225 1080 250 1080 300 L 1130 560 C 1145 640 1120 690 1070 690
 C 1030 690 1005 660 985 620 L 960 560 L 640 560 L 615 620 C 595 660 570 690 530 690 C 480 690 455 640 470 560 Z"
 fill="#e5e7eb" stroke="#94a3b8" stroke-width="4"/>
<rect x="545" y="170" width="115" height="26" rx="12" fill="#cbd5e1" stroke="#94a3b8" stroke-width="3"/>
<rect x="555" y="198" width="95" height="24" rx="11" fill="#cbd5e1" stroke="#94a3b8" stroke-width="3"/>
<rect x="940" y="170" width="115" height="26" rx="12" fill="#cbd5e1" stroke="#94a3b8" stroke-width="3"/>
<rect x="950" y="198" width="95" height="24" rx="11" fill="#cbd5e1" stroke="#94a3b8" stroke-width="3"/>
<circle cx="650" cy="340" r="42" fill="#475569"/><circle cx="650" cy="340" r="28" fill="#1e293b"/>
<circle cx="880" cy="475" r="42" fill="#475569"/><circle cx="880" cy="475" r="28" fill="#1e293b"/>
<path d="M 703 435 h 24 v 22 h 22 v 24 h -22 v 22 h -24 v -22 h -22 v -24 h 22 Z" fill="#475569"/>
<circle cx="950" cy="300" r="20" fill="#94a3b8"/><circle cx="910" cy="340" r="20" fill="#94a3b8"/>
<circle cx="990" cy="340" r="20" fill="#94a3b8"/><circle cx="950" cy="380" r="20" fill="#94a3b8"/>
<circle cx="760" cy="340" r="11" fill="#94a3b8"/><circle cx="800" cy="340" r="13" fill="#94a3b8"/>
<circle cx="840" cy="340" r="11" fill="#94a3b8"/>
<g font-size="17" font-weight="700" fill="#0f172a" text-anchor="middle">
<text x="950" y="306">X</text><text x="910" y="346">Y</text><text x="990" y="346">A</text><text x="950" y="386">B</text>
<text x="600" y="190">ZL</text><text x="602" y="215">L</text><text x="1000" y="190">ZR</text><text x="997" y="215">R</text>
</g>
"""


def svg() -> str:
    """The whole drawing."""
    stars = "".join(
        f'<circle cx="{(i * 389) % WIDTH}" cy="{(i * 197) % HEIGHT}" r="{1 + i % 2}" fill="#ffffff" opacity="0.35"/>' for i in range(90)
    )
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {WIDTH} {HEIGHT}" width="{WIDTH}" height="{HEIGHT}" '
        'font-family="Helvetica, Arial, sans-serif">'
        '<title>Wii U Pro Controller as a Wii Remote and Nunchuk</title>'
        '<defs><linearGradient id="bg" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#0b1230"/>'
        '<stop offset="1" stop-color="#17255a"/></linearGradient></defs>'
        f'<rect width="{WIDTH}" height="{HEIGHT}" fill="url(#bg)"/>{stars}'
        f"{CONTROLLER}{''.join(box(*b) for b in BOXES)}"
        f'<text x="{WIDTH // 2}" y="{HEIGHT - 28}" font-size="17" fill="#94a3b8" text-anchor="middle">'
        "Wii Remote + Nunchuk layout, used when the game takes a Nunchuk (and, without the Nunchuk, for a pointed remote). "
        "The sideways and Classic modes have their own, see the table."
        "</text></svg>\n"
    )


def main(argv: list[str]) -> int:
    """Writes the drawing; returns 0."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args(argv[1:])
    args.out.write_text(svg(), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
