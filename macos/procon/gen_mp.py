#!/usr/bin/env python3
"""Writes mp_const.h: the constants of the Wii MotionPlus that procon.c answers with (MODE MOTIONPLUS).

A MotionPlus tells what it is by three things a game reads from its registers:

* the calibration (0xA60020, 32 bytes): the zero and the scale of the three gyroscopes, in a slow and a fast range, and a CRC32;
* the challenge: the game reads a number x, asks for y0 or y1 and checks y0^2 = x or y1^2 = x * v (mod n). The values here
  are the ones of Dolphin's emulation (cert_n and sqrt_v; v is sqrt_v squared), with a small secret m instead of its 30 byte
  one, so that only y1 needs a long constant: x = m^2, y0 = m, y1 = m * sqrt_v mod n;
* the identifier at 0xFA: 00 00 A6 20 00 05 before the game activates it, 00 00 A4 20 <mode> 05 after.

Usage:
    gen_mp.py [--out FILE]
"""

from __future__ import annotations

import argparse
import struct
import sys
import zlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEFAULT_OUT = HERE / "mp_const.h"
CERT_N = int(
    "67614561104116375676885818084175632651294951727285593632649596941616763967271774525888270484"
    "88546653264235848263182009106217734439508352645687684489830161"
)
SQRT_V = int(
    "22331959796794118515742337844101477131884013381589363004659408068948154670914705521646304758"
    "02483462872732436570235909421331424649287229820640697259759264"
)
SECRET = 0x1D1E2F3A4B5C  # m: any number from 2 to n - 1
ZERO, OFFSET = 0x8000, 0x4400  # of the 16 bit calibration; the 14 bit readings have them divided by 4
FAST_DEGREES, SLOW_DEGREES = 0x4B0, 0x10E  # what OFFSET stands for, in degrees a second


def calibration() -> bytes:
    """The 32 bytes at 0xA60020: a fast and a slow block of 13 bytes, a unique byte and half of the CRC32 each."""
    def block(degrees: int) -> bytes:
        # yaw, roll and pitch zero, then their scales (yaw and pitch below the zero, roll above), then degrees / 6
        return struct.pack(">6HB", ZERO, ZERO, ZERO, ZERO - OFFSET, ZERO + OFFSET, ZERO - OFFSET, degrees // 6)
    first, second = block(FAST_DEGREES) + b"\x0b", block(SLOW_DEGREES) + b"\xe9"
    crc = zlib.crc32(first + second)
    return first + struct.pack(">H", crc >> 16) + second + struct.pack(">H", crc & 0xFFFF)


def challenge() -> tuple[bytes, bytes, bytes]:
    """x, y0 and y1 as the little endian numbers of 64 bytes a game reads at 0xA60050."""
    values = (SECRET * SECRET % CERT_N, SECRET, SECRET * SQRT_V % CERT_N)
    return tuple(v.to_bytes(64, "little") for v in values)  # type: ignore[return-value]


def c_array(name: str, data: bytes, comment: str) -> str:
    """One ``static const u8`` array."""
    rows = "".join("    " + ", ".join(f"0x{b:02x}" for b in data[i:i + 12]) + ",\n" for i in range(0, len(data), 12))
    return f"/* {comment} */\nstatic const u8 {name}[{len(data)}] = {{\n{rows}}};\n"


def header() -> str:
    """The text of mp_const.h. x and y0 are short: only their first 12 and 8 bytes are kept, the rest read as zero."""
    x, y0, y1 = challenge()
    assert not any(x[12:]) and not any(y0[8:])
    return (
        "/* Written by gen_mp.py: the constants of the Wii MotionPlus. */\n"
        + c_array("mp_calibration", calibration(), "0xA60020: zero and scale of the gyroscopes, with their CRC32")
        + c_array("mp_x", x[:12], "the number x of the challenge, then zeroes")
        + c_array("mp_y0", y0[:8], "y0, then zeroes")
        + c_array("mp_y1", y1, "y1")
    )


def main(argv: list[str]) -> int:
    """Writes the header; returns 0."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args(argv[1:])
    args.out.write_text(header(), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
