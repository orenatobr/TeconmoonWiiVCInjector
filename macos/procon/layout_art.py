#!/usr/bin/env python3
"""Writes the pictures of the README: the Pro Controller with what each control does, for two holds.

    pro-controller-nunchuk.png   a Wii Remote and a Nunchuk (the pointer, the sticks, the tilt)
    pro-controller-sideways.png  a Wii Remote held sideways, and turned upright (Metroid: Other M)

The photo is art/pro-controller-cutout.png (the product photo of the controller with its background taken off). When a button
changes in procon.c, change BOXES_* here and run this script again; it needs rsvg-convert (librsvg) for the PNG.

Usage:
    layout_art.py [--svg]   (--svg keeps the .svg of each picture, with the photo inside)
"""

from __future__ import annotations

import argparse
import base64
import io
import shutil
import subprocess
import sys
from html import escape
from pathlib import Path

from PIL import Image, ImageFilter

HERE = Path(__file__).resolve().parent
PHOTO = HERE / "art" / "pro-controller-cutout.png"
W, H = 1800, 1190
SCALE = 2.1  # the photo, 474 pixels wide, drawn this many times larger
X0, Y0 = 402, 262  # where its top left corner is
BUTTON, STICK, SYSTEM, MOTION = "#fbbf24", "#4ade80", "#38bdf8", "#f472b6"
BW, BH = 344, 78


def at(px: float, py: float) -> tuple[float, float]:
    """A point of the photo at half size (the numbers read from it, 948 pixels wide) on the canvas."""
    return X0 + px * SCALE / 2, Y0 + py * SCALE / 2


# where each control is on the photo
ZL, L, ZR, R = at(212, 22), at(205, 44), at(735, 22), at(738, 44)
LS, RS = at(195, 215), at(755, 215)
DPAD = at(298, 365)
MINUS, HOME, PLUS = at(396, 257), at(474, 257), at(553, 257)
X, Y, A, B = at(652, 314), at(585, 376), at(718, 376), at(650, 437)
L3, R3 = (LS[0] - 52, LS[1] + 48), (RS[0] + 58, RS[1] + 8)

# side, centre y, title, text, colour, target
NUNCHUK = (
    ("l", 190, "ZL = B", "The trigger of the remote", BUTTON, ZL),
    ("l", 282, "L = 1", "Wii Remote button 1", BUTTON, L),
    ("l", 410, "Left stick = Nunchuk stick", "Move", STICK, LS),
    ("l", 520, "Hold L3 (click left stick)", "Run + L3 rolls, right stick tilts", MOTION, L3),
    ("l", 650, "D-pad = D-pad", "Camera, menus, items", SYSTEM, DPAD),
    ("r", 190, "ZR = A", "Jump, confirm", BUTTON, ZR),
    ("r", 282, "R = Z (Nunchuk)", "Crouch, lock on", BUTTON, R),
    ("r", 410, "Right stick = pointer", "Aim at the screen", STICK, RS),
    ("r", 520, "R3 (click right stick) = 2", "Wii Remote button 2", BUTTON, R3),
    ("r", 640, "X = C (Nunchuk)", "Camera reset, first person", BUTTON, X),
    ("r", 745, "A = A", "Jump, talk, swim", BUTTON, A),
    ("r", 850, "B = B", "Shoot, cancel", BUTTON, B),
    ("b", 1040, "Y = shake", "Spin, attack, shield bash, roll", MOTION, Y),
)
SIDEWAYS = (
    ("l", 190, "ZL = B", "The trigger: lock on, pan the camera", BUTTON, ZL),
    ("l", 282, "L = B", "The same trigger", BUTTON, L),
    ("l", 410, "Left stick = D-pad", "Move (the D-pad is turned a quarter)", STICK, LS),
    ("l", 650, "D-pad = D-pad", "Turned a quarter for the sideways grip", SYSTEM, DPAD),
    ("r", 190, "ZR = A", "Wii Remote button A", BUTTON, ZR),
    ("r", 282, "R = shake", "Shake the remote", MOTION, R),
    ("r", 410, "Right stick = aim", "Push: aimed at the screen, first person", STICK, RS),
    ("r", 520, "R3 (click right stick) = A", "Wii Remote button A", BUTTON, R3),
    ("r", 640, "X = B", "The same trigger", BUTTON, X),
    ("r", 745, "A = 2", "Wii Remote button 2", BUTTON, A),
    ("r", 850, "B = 1", "Wii Remote button 1", BUTTON, B),
    ("b", 1040, "Y = turn it upright", "Pointer end up, no pointer (other games: shake)", MOTION, Y),
)


def box(side: str, y: int, title: str, text: str, colour: str, target: tuple[float, float]) -> str:
    """One label with its line to the control."""
    bw = 470 if side == "b" else BW
    if side == "l":
        x, top, start = 40, y - BH // 2, (40 + BW, y)
    elif side == "r":
        x, top, start = W - 40 - BW, y - BH // 2, (W - 40 - BW, y)
    else:  # below the controller, under the control it points to
        x, top, start = round(target[0]) - 110, y, (round(target[0]), y)
    elbow = (start[0] + (46 if side == "l" else -46 if side == "r" else 0), start[1])
    line = (f'<polyline points="{start[0]},{start[1]} {elbow[0]},{elbow[1]} {target[0]:.0f},{target[1]:.0f}" fill="none" '
            f'stroke="{colour}" stroke-width="3.5" stroke-linejoin="round" filter="url(#glow)"/>'
            f'<circle cx="{target[0]:.0f}" cy="{target[1]:.0f}" r="19" fill="{colour}" fill-opacity="0.12" stroke="{colour}" '
            f'stroke-width="3.5" filter="url(#glow)"/>')
    return (
        f"{line}"
        f'<rect x="{x}" y="{top}" width="{bw}" height="{BH}" rx="16" fill="#101d4a" fill-opacity="0.92" stroke="{colour}" '
        f'stroke-opacity="0.55" stroke-width="2"/>'
        f'<rect x="{x}" y="{top}" width="9" height="{BH}" rx="4" fill="{colour}"/>'
        f'<text x="{x + 26}" y="{top + 33}" font-size="24" font-weight="700" fill="#ffffff">{escape(title)}</text>'
        f'<text x="{x + 26}" y="{top + 59}" font-size="17" fill="#c7d2fe">{escape(text)}</text>'
    )


def system_box() -> str:
    """The minus, HOME and plus: one label over the three, with a bracket."""
    bx, by = W // 2 - 175, 150
    left, right, bar = MINUS[0], PLUS[0], round(MINUS[1] - 26)
    pieces = [
        f'<polyline points="{left:.0f},{by + 78} {left:.0f},{bar} {right:.0f},{bar} {right:.0f},{by + 78}" fill="none" '
        f'stroke="{SYSTEM}" stroke-width="3.5" stroke-linejoin="round" filter="url(#glow)"/>'
    ]
    for p in (MINUS, HOME, PLUS):
        pieces.append(f'<line x1="{p[0]:.0f}" y1="{bar}" x2="{p[0]:.0f}" y2="{p[1] - 22:.0f}" stroke="{SYSTEM}" stroke-width="3.5"/>'
                      f'<circle cx="{p[0]:.0f}" cy="{p[1]:.0f}" r="21" fill="{SYSTEM}" fill-opacity="0.12" stroke="{SYSTEM}" '
                      f'stroke-width="3.5" filter="url(#glow)"/>')
    pieces.append(
        f'<rect x="{bx}" y="{by}" width="350" height="78" rx="16" fill="#101d4a" fill-opacity="0.92" stroke="{SYSTEM}" '
        f'stroke-opacity="0.55" stroke-width="2"/><rect x="{bx}" y="{by}" width="9" height="78" rx="4" fill="{SYSTEM}"/>'
        f'<text x="{bx + 26}" y="{by + 33}" font-size="24" font-weight="700" fill="#ffffff">Minus, HOME, plus</text>'
        f'<text x="{bx + 26}" y="{by + 59}" font-size="17" fill="#c7d2fe">The same buttons: pause, HOME menu</text>'
    )
    return "".join(pieces)


def remote(cx: float, cy: float, angle: int, tip: str = "") -> str:
    """A small Wii Remote, drawn flat, turned by angle degrees."""
    return (
        f'<g transform="translate({cx},{cy}) rotate({angle})"><rect x="-27" y="-95" width="54" height="190" rx="14" fill="#f8fafc"/>'
        '<circle cx="0" cy="-48" r="11" fill="#38bdf8"/><circle cx="0" cy="-8" r="9" fill="#cbd5e1"/>'
        '<rect x="-15" y="12" width="30" height="9" rx="4" fill="#94a3b8"/><rect x="-15" y="30" width="30" height="9" rx="4" fill="#94a3b8"/>'
        f'<rect x="-22" y="-95" width="44" height="12" rx="6" fill="#e2e8f0"/>{tip}</g>'
    )


def sideways_card() -> str:
    """What turning upright is, drawn: the remote sideways, Y held, upright."""
    x, y, w, h = 40, 790, BW + 8, 330
    return (
        f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="20" fill="#101d4a" fill-opacity="0.92" stroke="{MOTION}" '
        f'stroke-opacity="0.55" stroke-width="2"/>'
        f'<text x="{x + 24}" y="{y + 40}" font-size="24" font-weight="700" fill="#ffffff">Sideways, then upright</text>'
        f'{remote(x + 90, y + 160, 90)}'
        f'<path d="M {x + 150} {y + 105} q 55 -45 110 -10" fill="none" stroke="{MOTION}" stroke-width="5" stroke-linecap="round"/>'
        f'<path d="M {x + 252} {y + 90} l 16 3 l -3 -17 z" fill="{MOTION}"/>'
        f'{remote(x + 290, y + 190, 0)}'
        f'<text x="{x + 90}" y="{y + 232}" font-size="16" fill="#c7d2fe" text-anchor="middle">sideways</text>'
        f'<text x="{x + 290}" y="{y + 304}" font-size="16" fill="#c7d2fe" text-anchor="middle">Y held</text>'
        f'<text x="{x + 24}" y="{y + 70}" font-size="16" fill="#c7d2fe">Y + ZR: Concentration (Other M)</text>'
    )


def aim_card() -> str:
    """The right stick as the first person."""
    x, y, w, h = W - 40 - BW - 8, 900, BW + 8, 220
    return (
        f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="20" fill="#101d4a" fill-opacity="0.92" stroke="{STICK}" '
        f'stroke-opacity="0.55" stroke-width="2"/>'
        f'<text x="{x + 24}" y="{y + 40}" font-size="24" font-weight="700" fill="#ffffff">Pointing at the screen</text>'
        f'<text x="{x + 24}" y="{y + 76}" font-size="17" fill="#c7d2fe">Push the right stick: the remote is aimed,</text>'
        f'<text x="{x + 24}" y="{y + 100}" font-size="17" fill="#c7d2fe">first person view. Let go: sideways again.</text>'
        f'<rect x="{x + 24}" y="{y + 130}" width="{w - 48}" height="62" rx="12" fill="#0b1230" stroke="{STICK}" stroke-opacity="0.5"/>'
        f'<circle cx="{x + w // 2}" cy="{y + 161}" r="19" fill="none" stroke="{STICK}" stroke-width="3"/>'
        f'<line x1="{x + w // 2 - 30}" y1="{y + 161}" x2="{x + w // 2 + 30}" y2="{y + 161}" stroke="{STICK}" stroke-width="3"/>'
        f'<line x1="{x + w // 2}" y1="{y + 138}" x2="{x + w // 2}" y2="{y + 186}" stroke="{STICK}" stroke-width="3"/>'
    )


def photo_uri() -> str:
    """The photo, enlarged and sharpened, as a data URI."""
    im = Image.open(PHOTO).convert("RGBA")
    big = im.resize((round(im.width * SCALE), round(im.height * SCALE)), Image.LANCZOS).filter(
        ImageFilter.UnsharpMask(radius=2, percent=60, threshold=2))
    buf = io.BytesIO()
    big.save(buf, "PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


def svg(title: str, subtitle: str, boxes: tuple, extras: str, footer: str) -> str:
    """One picture."""
    stars = "".join(f'<circle cx="{(i * 389) % W}" cy="{(i * 197) % H}" r="{1 + i % 2}" fill="#fff" opacity="0.28"/>' for i in range(120))
    cutout = Image.open(PHOTO)
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" viewBox="0 0 {W} {H}" width="{W}" '
        f'height="{H}" font-family="Helvetica Neue, Helvetica, Arial, sans-serif"><title>{escape(title)}</title>'
        '<defs><linearGradient id="bg" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#0a1030"/>'
        '<stop offset="0.55" stop-color="#16225a"/><stop offset="1" stop-color="#2a1a5e"/></linearGradient>'
        '<radialGradient id="halo" cx="0.5" cy="0.5" r="0.5"><stop offset="0" stop-color="#5b8cff" stop-opacity="0.55"/>'
        '<stop offset="1" stop-color="#5b8cff" stop-opacity="0"/></radialGradient>'
        '<filter id="glow" filterUnits="userSpaceOnUse" x="0" y="0" width="1800" height="1190"><feGaussianBlur stdDeviation="2" result="b"/>'
        '<feMerge><feMergeNode in="b"/><feMergeNode in="SourceGraphic"/></feMerge></filter>'
        '<filter id="soft"><feGaussianBlur stdDeviation="14"/></filter></defs>'
        f'<rect width="{W}" height="{H}" fill="url(#bg)"/>{stars}'
        f'<ellipse cx="{X0 + cutout.width * SCALE / 2:.0f}" cy="{Y0 + cutout.height * SCALE / 2:.0f}" rx="720" ry="520" fill="url(#halo)"/>'
        f'<image x="{X0}" y="{Y0}" width="{cutout.width * SCALE:.0f}" height="{cutout.height * SCALE:.0f}" href="{photo_uri()}"/>'
        f'<text x="{W // 2}" y="70" font-size="50" font-weight="800" fill="#ffffff" text-anchor="middle">{escape(title)}</text>'
        f'<text x="{W // 2}" y="108" font-size="22" fill="#a5b4fc" text-anchor="middle">{escape(subtitle)}</text>'
        f"{system_box()}{''.join(box(*b) for b in boxes)}{extras}"
        f'<text x="{W // 2}" y="{H - 26}" font-size="17" fill="#8b9bd1" text-anchor="middle">{escape(footer)}</text></svg>\n'
    )


PICTURES = {
    "pro-controller-nunchuk": (
        "Wii Remote + Nunchuk", "Wii U Pro Controller: the layout for every game that takes a Nunchuk", NUNCHUK, "",
        "Skyward Sword: run and press L3 to roll, L3 + right stick tilts the remote (Loftwing), both sticks the same way (left, right, up, down) is the leap. Y shakes. "
        "Plug in the real Wii Remote and it works as ever."),
    "pro-controller-sideways": (
        "Wii Remote sideways, then upright", "Wii U Pro Controller: the NES-style grip, with the switch to pointing and upright",
        SIDEWAYS, sideways_card() + aim_card(),
        "The switch is made for Metroid: Other M; other sideways games shake with Y and tilt with the right stick. "
        "A real Wii Remote works too."),
}


def main(argv: list[str]) -> int:
    """Writes the pictures; returns 0."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--svg", action="store_true", help="keep the svg of each picture")
    args = parser.parse_args(argv[1:])
    tool = shutil.which("rsvg-convert")
    for name, (title, subtitle, boxes, extras, footer) in PICTURES.items():
        source = HERE / f"{name}.svg"
        source.write_text(svg(title, subtitle, boxes, extras, footer), encoding="utf-8")
        if tool:
            subprocess.run([tool, "-w", str(W), str(source), "-o", str(HERE / f"{name}.png")], check=True)
        if tool and not args.svg:
            source.unlink()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
