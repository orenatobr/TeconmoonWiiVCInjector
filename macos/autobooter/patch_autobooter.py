#!/usr/bin/env python3
"""Keeps the GameCube autobooter DOLs from showing a picture before the Nintendont loader runs.

A GameCube WUP starts with FIX94's Nintendont autoboot forwarder as its ``main.dol``. Before it loads
``sd:/apps/nintendont/boot.dol`` it calls ``VIDEO_Init``, ``VIDEO_Configure`` and ``VIDEO_SetBlack(FALSE)`` and keeps
the picture on while it mounts the card and reads the loader, before the frame buffer is even cleared. On a Wii U that is
the green band, with noise, at the bottom of the screen for about a second before the game (upstream
FIX94/Nintendont issue 1301). It still shows with a 288 byte ``boot.dol`` that only loops, so it does not come from
Nintendont itself.

This tool changes two things in the forwarder's ``main``:

* the first ``VIDEO_SetBlack(FALSE)`` becomes ``VIDEO_SetBlack(TRUE)``: the video is set up as before, but stays black
  (the VI scans no lines) for the whole run, and the blanking before the reset stays as it was, so the loader receives the
  same video state as before;
* each error message call ("boot.dol not found!", "nincfg.bin not found!") is preceded by a call to a new routine, a
  second text section of the DOL at ``CAVE_ADDR``, that switches the picture on so the message can be read.

Everything else, among them the configuration bits each variant sets, stays byte for byte as shipped.

Usage: ``patch_autobooter.py <dir with the original DOLs> <output dir>``.
"""

from __future__ import annotations

import hashlib
import logging
import struct
import sys
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger(__name__)

CAVE_ADDR = 0x80003800  # below the forwarder's own text at 0x80004000, where retail DOLs put their first text section

# sha256 of the DOLs this tool was written for (the ones TeconMoon's WiiVC Injector ships), name -> hash.
ORIGINALS = {
    "nintendont_default_autobooter.dol": "bc234b28e3a79c32751c6d6517f61ea8760604955600221571e79e7f1d11f8f4",
    "nintendont_force_4_by_3_autobooter.dol": "38315d7890684505cb6d25b268799ac659ef76ecf658e7809a5a4df3b740e52c",
    "nintendont_force_43_interlaced_autobooter.dol": "9839c90d2d2a2fbc4d1d5763ddb1297fc52cd1770f48235d7b944745e212f11b",
    "nintendont_force_interlaced_autobooter.dol": "18b69661ac49c326b98f1e0d2f177fbf1c0d33ae08b7f3945b04d74149d74a1c",
    "nintendont_forwarder.dol": "6c7f2d65c2fc3681b3e79021606c820f061f0f45d10e4d6c189b9da34b0ec000",
}


class PatchError(Exception):
    """The DOL is not the forwarder this tool knows how to patch."""


# ---------------------------------------------------------------- PowerPC encoding (only what is needed)


def _s16(value: int) -> int:
    return value & 0xFFFF


def li(rd: int, imm: int) -> int:
    """``li rD,imm``."""
    return 0x38000000 | (rd << 21) | _s16(imm)


def lis(rd: int, imm: int) -> int:
    """``lis rD,imm``."""
    return 0x3C000000 | (rd << 21) | _s16(imm)


def addi(rd: int, ra: int, imm: int) -> int:
    """``addi rD,rA,imm``."""
    return 0x38000000 | (rd << 21) | (ra << 16) | _s16(imm)


def addis(rd: int, ra: int, imm: int) -> int:
    """``addis rD,rA,imm``."""
    return 0x3C000000 | (rd << 21) | (ra << 16) | _s16(imm)


def ori(ra: int, rs: int, imm: int) -> int:
    """``ori rA,rS,imm``."""
    return 0x60000000 | (rs << 21) | (ra << 16) | _s16(imm)


def mr(ra: int, rs: int) -> int:
    """``mr rA,rS`` (``or rA,rS,rS``)."""
    return 0x7C000378 | (rs << 21) | (ra << 16) | (rs << 11)


def andi_dot(ra: int, rs: int, imm: int) -> int:
    """``andi. rA,rS,imm``."""
    return 0x70000000 | (rs << 21) | (ra << 16) | _s16(imm)


def lwz(rd: int, offset: int, ra: int) -> int:
    """``lwz rD,offset(rA)``."""
    return 0x80000000 | (rd << 21) | (ra << 16) | _s16(offset)


def lhz(rd: int, offset: int, ra: int) -> int:
    """``lhz rD,offset(rA)``."""
    return 0xA0000000 | (rd << 21) | (ra << 16) | _s16(offset)


def stw(rs: int, offset: int, ra: int) -> int:
    """``stw rS,offset(rA)``."""
    return 0x90000000 | (rs << 21) | (ra << 16) | _s16(offset)


def stwu(rs: int, offset: int, ra: int) -> int:
    """``stwu rS,offset(rA)``."""
    return 0x94000000 | (rs << 21) | (ra << 16) | _s16(offset)


def bl(here: int, target: int) -> int:
    """``bl target`` encoded at address ``here``."""
    offset = target - here
    if offset % 4 or not -0x2000000 <= offset < 0x2000000:
        raise PatchError(f"bl from {here:#x} to {target:#x} does not fit")
    return 0x48000001 | (offset & 0x03FFFFFC)


MFLR_R0 = 0x7C0802A6
MTLR_R0 = 0x7C0803A6
BLR = 0x4E800020


# ---------------------------------------------------------------- DOL access


@dataclass
class Section:
    """One DOL section: where it sits in the file and in memory."""

    offset: int
    addr: int
    size: int


class Dol:
    """A DOL file: seven text and eleven data sections, a BSS range and an entry point."""

    def __init__(self, raw: bytes) -> None:
        if len(raw) < 0x100:
            raise PatchError("not a DOL: too short")
        words = struct.unpack(">64I", raw[:0x100])
        self.data = bytearray(raw)
        self.sections = [Section(words[i], words[18 + i], words[36 + i]) for i in range(18)]
        self.bss_addr, self.bss_size, self.entry = words[54], words[55], words[56]
        self.tail = words[57:]

    def text(self) -> list[Section]:
        """The used text sections."""
        return [s for s in self.sections[:7] if s.size]

    def find_text(self, addr: int) -> Section:
        """The text section holding ``addr``."""
        for section in self.text():
            if section.addr <= addr < section.addr + section.size:
                return section
        raise PatchError(f"no text section at {addr:#x}")

    def word_at(self, addr: int) -> int:
        """The 32 bit word at a memory address of a text section."""
        section = self.find_text(addr)
        pos = section.offset + (addr - section.addr)
        return struct.unpack(">I", self.data[pos : pos + 4])[0]

    def set_word(self, addr: int, value: int) -> None:
        """Overwrites the word at a memory address of a text section."""
        section = self.find_text(addr)
        pos = section.offset + (addr - section.addr)
        self.data[pos : pos + 4] = struct.pack(">I", value)

    def add_text_first(self, addr: int, payload: bytes) -> None:
        """Adds a text section that sorts before the others and appends its bytes to the file."""
        used = self.text()
        if self.sections[6].size:
            raise PatchError("all seven text slots are used")
        if any(s.addr < addr + len(payload) and addr < s.addr + s.size for s in used):
            raise PatchError("the new text section overlaps a text section")
        end = max([0x100, *[s.offset + s.size for s in self.sections if s.size]])
        offset = (end + 0x1F) & ~0x1F
        padded = payload + b"\0" * (-len(payload) % 0x20)
        del self.data[end:]
        self.data += b"\0" * (offset - end) + padded
        self.sections[1:7] = self.sections[0:6]  # slot 6 is free (checked above), shift the others down
        self.sections[0] = Section(offset, addr, len(padded))

    def to_bytes(self) -> bytes:
        """The file with the header rewritten from the section list."""
        head = struct.pack(
            ">64I",
            *[s.offset for s in self.sections], *[s.addr for s in self.sections], *[s.size for s in self.sections],
            self.bss_addr, self.bss_size, self.entry, *self.tail,
        )
        out = bytearray(self.data)
        out[:0x100] = head
        return bytes(out)


# ---------------------------------------------------------------- finding the video code in main


def _is_bl(word: int) -> bool:
    return word & 0xFC000003 == 0x48000001


def _bl_target(here: int, word: int) -> int:
    offset = word & 0x03FFFFFC
    if offset & 0x02000000:
        offset -= 0x04000000
    return here + offset


def _is_li(word: int, rd: int, imm: int) -> bool:
    return word == li(rd, imm)


def _mr_from(word: int, rs: int) -> int | None:
    """The destination of ``mr rA,rS`` when the source is ``rs``, else None."""
    if word & 0xFFE0FFFF == 0x7C000378 | (rs << 21) | (rs << 11):
        return (word >> 16) & 31
    return None


def _is_mr_to(word: int, ra: int, rs: int) -> bool:
    return word == mr(ra, rs)


@dataclass
class Layout:
    """Where the video start-up is in ``main`` of one forwarder, and the library calls it makes."""

    unblank: int  # address of the `li r3,0` before the first VIDEO_SetBlack call
    error_sites: list[int]  # addresses of the `lis r3` that begin an error message
    lis_value: int  # the immediate of those `lis r3`
    calls: dict[str, int]  # name -> address of the library function


def locate(dol: Dol) -> Layout:
    """Finds the video start-up and the error messages in the forwarder's main, or raises PatchError."""
    section = dol.find_text(dol.entry)
    base = section.addr
    count = section.size // 4
    words = [dol.word_at(base + 4 * i) for i in range(count)]

    def addr(i: int) -> int:
        return base + 4 * i

    # bl Init ; li r3,0 ; bl GetPreferredMode ; mr R,r3 ; bl Alloc ; mr X,r3 ; mr r3,R ; addis X,X,0x4000 ; bl Configure
    # mr r3,X ; bl SetNextFramebuffer ; li r3,0 ; bl SetBlack ; bl Flush ; bl WaitVSync ; lwz T,0(R) ; andi. ; bne
    matches = []
    for i in range(count - 18):
        w = words[i : i + 18]
        if not (_is_bl(w[0]) and _is_li(w[1], 3, 0) and _is_bl(w[2]) and _is_bl(w[4]) and _is_bl(w[8])):
            continue
        rmode = _mr_from(w[3], 3)
        xfb = _mr_from(w[5], 3)
        if rmode is None or xfb is None or not _is_mr_to(w[6], 3, rmode) or w[7] != addis(xfb, xfb, 0x4000):
            continue
        if not (_is_mr_to(w[9], 3, xfb) and _is_bl(w[10]) and _is_li(w[11], 3, 0) and _is_bl(w[12])):
            continue
        if not (_is_bl(w[13]) and _is_bl(w[14]) and w[15] >> 16 == (0x8000 | ((w[15] >> 21 & 31) << 5) | rmode)):
            continue
        if w[16] >> 26 != 28 or w[17] >> 26 != 16:  # andi. , bne
            continue
        matches.append(i)
    if len(matches) != 1:
        raise PatchError(f"expected one video start-up in main, found {len(matches)}")
    i = matches[0]
    calls = {
        name: _bl_target(addr(i + off), words[i + off])
        for name, off in (("setblack", 12), ("flush", 13))
    }

    # the printf(" \n") that ends the console set-up: lis r3 ; addi r3,r3 ; anything ; bl puts
    j = None
    for k in range(i + 18, min(count, i + 80)):
        if _is_bl(words[k]) and words[k - 3] >> 16 == 0x3C60 and words[k - 2] >> 16 == 0x3863:  # lis r3 ; addi r3,r3
            j = k
            break
    if j is None:
        raise PatchError("the end of the video set-up was not found")
    puts = _bl_target(addr(j), words[j])

    # error messages: lis r3,H ; addi r3,r3,K ; bl puts ; li r3,2 ; bl sleep
    sites = [
        addr(k) for k in range(j + 1, count - 5)
        if words[k] >> 16 == 0x3C60 and words[k + 1] >> 16 == 0x3863
        and _is_bl(words[k + 2]) and _bl_target(addr(k + 2), words[k + 2]) == puts
        and _is_li(words[k + 3], 3, 2) and _is_bl(words[k + 4])
    ]
    if not sites:
        raise PatchError("no error message was found")
    values = {words[(s - base) // 4] & 0xFFFF for s in sites}
    if len(values) != 1:
        raise PatchError("the error messages do not share one `lis r3`")
    return Layout(addr(i + 11), sites, values.pop(), calls)


def build_cave(layout: Layout, cave_addr: int) -> list[int]:
    """The routine run before an error message: it switches the picture on, then does the ``lis r3`` it replaced."""
    code: list[int | tuple[str, int]] = [
        stwu(1, -16, 1), MFLR_R0, stw(0, 20, 1),
        li(3, 0), ("bl", layout.calls["setblack"]), ("bl", layout.calls["flush"]),
        lwz(0, 20, 1), addi(1, 1, 16), MTLR_R0,
        lis(3, layout.lis_value),  # the instruction the call replaced
        BLR,
    ]
    return [bl(cave_addr + 4 * n, item[1]) if isinstance(item, tuple) else item for n, item in enumerate(code)]


def patch(raw: bytes) -> bytes:
    """Returns the patched DOL, or raises PatchError when ``raw`` is not a forwarder this tool understands."""
    dol = Dol(raw)
    if any(s.addr == CAVE_ADDR for s in dol.text()):
        raise PatchError("already patched")
    layout = locate(dol)
    cave = build_cave(layout, CAVE_ADDR)

    dol.set_word(layout.unblank, li(3, 1))  # VIDEO_SetBlack(TRUE) instead of FALSE
    for site in layout.error_sites:
        dol.set_word(site, bl(site, CAVE_ADDR))
    dol.add_text_first(CAVE_ADDR, b"".join(struct.pack(">I", w) for w in cave))
    return dol.to_bytes()


def main(argv: list[str]) -> int:
    """Patches the five DOLs of a directory into another directory."""
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    if len(argv) != 3:
        logger.error("usage: patch_autobooter.py <dir with the original DOLs> <output dir>")
        return 2
    src, dst = Path(argv[1]), Path(argv[2])
    dst.mkdir(parents=True, exist_ok=True)
    for name, expected in ORIGINALS.items():
        raw = (src / name).read_bytes()
        digest = hashlib.sha256(raw).hexdigest()
        if digest != expected:
            logger.error("%s: unexpected original (sha256 %s)", name, digest)
            return 1
        out = patch(raw)
        (dst / name).write_bytes(out)
        logger.info("%s  %s", hashlib.sha256(out).hexdigest(), name)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
