#!/usr/bin/env python3
"""Builds ``procon.c`` and writes the fw.img patch the app applies (``Assets/procon/fw-procon.json``).

The patch holds only the new bytes; the bytes it replaces are identified by their SHA-1, so no firmware code is stored in the
repository. It is built against the fw.img of Rhythm Heaven Fever (IOS r590), the one every WiiVC package of this app carries.

Needs ``arm-none-eabi-gcc`` (brew install arm-none-eabi-gcc) and Python 3.

Usage:
    build.py [FW_IMG] [--out FILE]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

logger = logging.getLogger("build")
HERE = Path(__file__).resolve().parent
DEFAULT_OUT = HERE.parent / "TeconMoonWiiVCInjector" / "Assets" / "procon" / "fw-procon.json"
DEFAULT_FW = Path.home() / "Library/Caches/TeconMoonWiiVCInjector/downloads/Rhythm Heaven Fever [VAKE01]/code/fw.img"
BASE_MD5 = "3caf52a9a440eee4f125a3ad22e305c8"
CFLAGS = [
    "-mbig-endian", "-mthumb", "-mcpu=arm926ej-s", "-Os", "-ffreestanding", "-fno-builtin", "-ffunction-sections",
    "-fomit-frame-pointer", "-fno-tree-loop-distribute-patterns", "-fno-jump-tables", "-Wall", "-Wextra", "-Werror",
]

OH1_BSS = 0x138BB040  # start of the module's zero-filled memory, grown to hold the state of the translator
# file name suffix, description, MODE of procon.c and extra defines of each patch
MODES = (("", "a Classic Controller", 0, ()), ("-remote", "a Wii Remote held sideways", 1, ()),
         ("-nunchuk", "a Wii Remote and a Nunchuk", 2, ()),
         ("-upright", "a Wii Remote pointed at the screen", 3, ()),
         # a game that does not turn on KPAD's aiming mode has the middle of the screen at the middle of the camera
         ("-nunchuk-noaim", "a Wii Remote and a Nunchuk, pointer centred for a game without aiming mode", 2, ("-DREST_Y=384",)),
         ("-motionplus", "a Wii Remote with a MotionPlus and a Nunchuk", 4, ("-fdata-sections",)),
         # Metroid: Other M: sideways, aimed at the screen with the right stick, and turned upright with Y
         ("-otherm", "a Wii Remote held sideways, for Metroid: Other M", 1, ("-DOTHERM=1",)))
HOOK_IN = 0x138B1736  # in the USB completion: "ldr r2,[r5,#8]; ldrb r3,[r2,#8]; cmp r3,#0xa1; beq"
HOOK_OUT = 0x138B57D6  # in the bulk transfer of the game: "bl output_activity"
STUBS = (0x138B6598, 0x138B6A84)  # printf and snprintf of the module
BX_LR = bytes.fromhex("4770")


def elf_segments(elf: bytes) -> list[tuple[int, int, int, int, int]]:
    """Program headers of a 32 bit big endian ELF as (type, offset in file, vaddr, filesz, offset of the header)."""
    phoff, phnum = struct.unpack_from(">I", elf, 28)[0], struct.unpack_from(">H", elf, 44)[0]
    out = []
    for i in range(phnum):
        at = phoff + 32 * i
        p_type, offset, vaddr, _, filesz = struct.unpack_from(">IIIII", elf, at)
        out.append((p_type, offset, vaddr, filesz, at))
    return out


def elf_start(fw: bytes) -> int:
    """Offset of the IOS ELF inside fw.img (after the header and the loader)."""
    header, loader = struct.unpack_from(">II", fw, 0)
    return header + loader


def file_offset(fw: bytes, vaddr: int) -> int:
    """Offset in fw.img of the byte loaded at ``vaddr``.

    Raises:
        ValueError: when no loaded segment holds that address.
    """
    base = elf_start(fw)
    for p_type, offset, start, filesz, _ in elf_segments(fw[base:]):
        if p_type == 1 and start <= vaddr < start + filesz:
            return base + offset + vaddr - start
    raise ValueError(f"{vaddr:#x} is not in fw.img")


def thumb_bl(at: int, target: int) -> bytes:
    """The two half words of a Thumb ``bl`` placed at ``at``."""
    delta = target - (at + 4)
    assert -(1 << 22) <= delta < 1 << 22 and not delta & 1
    return struct.pack(">HH", 0xF000 | (delta >> 12) & 0x7FF, 0xF800 | (delta >> 1) & 0x7FF)


def compile_translator(work: Path, mode: int = 0, defines: tuple[str, ...] = ()) -> tuple[list[tuple[int, bytes]], dict[str, int], int]:
    """Compiles and links the translator for one mode (see MODE in procon.c).

    Returns:
        The (vaddr, bytes) of each code section, the address of each function and the end of its zero-filled state.
    """
    objects = []
    for source in ("procon.c", "fw.s"):
        obj = work / (source + ".o")
        subprocess.run(["arm-none-eabi-gcc", *CFLAGS, f"-DMODE={mode}", *defines, "-c", str(HERE / source), "-o", str(obj)], check=True)
        objects.append(str(obj))
    linked = work / "procon.elf"
    subprocess.run(["arm-none-eabi-ld", "-EB", "-T", str(HERE / "procon.ld"), *objects, "-o", str(linked)], check=True)
    elf = linked.read_bytes()

    shoff = struct.unpack_from(">I", elf, 32)[0]
    shnum = struct.unpack_from(">H", elf, 48)[0]
    sections, bss_end = [], 0
    for i in range(shnum):
        _, s_type, flags, addr, offset, size = struct.unpack_from(">IIIIII", elf, shoff + 40 * i)
        if not (flags & 2 and size):  # only what is loaded
            continue
        if s_type == 8:  # NOBITS
            bss_end = max(bss_end, addr + size)
        else:
            sections.append((addr, elf[offset:offset + size]))

    names = subprocess.run(["arm-none-eabi-nm", str(linked)], check=True, capture_output=True, text=True).stdout
    symbols = {parts[2]: int(parts[0], 16) & ~1 for parts in (line.split() for line in names.splitlines()) if len(parts) == 3}
    return sections, symbols, bss_end


def patches(fw: bytes, sections: list[tuple[int, bytes]], symbols: dict[str, int], bss_end: int) -> list[tuple[int, bytes]]:
    """Every (offset in fw.img, new bytes) of the patch, in file order."""
    edits = [(file_offset(fw, vaddr), code) for vaddr, code in sections]
    edits += [(file_offset(fw, at), BX_LR) for at in STUBS]
    # mov r0, r5; bl procon_in; nop: the firmware's own report hook moves into procon_in
    edits.append((file_offset(fw, HOOK_IN), bytes.fromhex("1c28") + thumb_bl(HOOK_IN + 2, symbols["procon_in"]) + bytes.fromhex("46c0")))
    edits.append((file_offset(fw, HOOK_OUT), thumb_bl(HOOK_OUT, symbols["procon_out_entry"])))

    base = elf_start(fw)
    bss = [header for p_type, _, vaddr, _, header in elf_segments(fw[base:]) if p_type == 1 and vaddr == OH1_BSS]
    assert len(bss) == 1
    memsz_at = base + bss[0] + 20
    size = max(struct.unpack_from(">I", fw, memsz_at)[0], (bss_end - OH1_BSS + 0xF) & ~0xF)
    edits.append((memsz_at, struct.pack(">I", size)))
    edits.sort()
    for (a, x), (b, _) in zip(edits, edits[1:]):
        assert a + len(x) <= b, f"patches overlap at {b:#x}"
    return edits


def main(argv: list[str]) -> int:
    """Writes the patch file; returns 0 on success."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("fw", nargs="?", type=Path, default=DEFAULT_FW, help="the unpatched r590 fw.img")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args(argv[1:])
    logging.basicConfig(level=logging.INFO, format="%(message)s")

    fw = args.fw.read_bytes()
    if hashlib.md5(fw).hexdigest() != BASE_MD5:
        logger.error("%s is not the r590 fw.img this patch is made for", args.fw)
        return 1
    for suffix, what, mode, defines in MODES:
        with tempfile.TemporaryDirectory() as tmp:
            sections, symbols, bss_end = compile_translator(Path(tmp), mode, defines)
        doc = {
            "what": f"Wii U Pro Controller as {what} (macos/procon)",
            "size": len(fw),
            "edits": [
                {"offset": at, "old_sha1": hashlib.sha1(fw[at:at + len(new)]).hexdigest(), "new": new.hex()}
                for at, new in patches(fw, sections, symbols, bss_end)
            ],
        }
        out = args.out.with_name(args.out.stem + suffix + args.out.suffix)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(doc, indent=1) + "\n")
        logger.info("%s: %d edits, %d new bytes", out, len(doc["edits"]), sum(len(e["new"]) // 2 for e in doc["edits"]))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
