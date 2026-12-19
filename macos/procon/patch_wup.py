#!/usr/bin/env python3
"""Adds the Pro Controller patch to Wii WUP packages that are already built (or takes it out again).

``code/fw.img`` sits alone in one content of the package, which has no hash tree, and the patch keeps its size. So only two
files change: that ``.app`` (decrypted with NUSPacker's public default title key, patched, encrypted again) and ``title.tmd``
(the SHA-1 of that content, and the SHA-256 over the content records when the package has them). The game, the ticket and every other file stay as they were. The two originals are copied to the
backup folder first.

Needs python3 with pycryptodome. No keys, no other tools.

Usage:
    patch_wup.py WUP [WUP ...] --backup DIR [--mode auto|nunchuk|nunchuk-noaim|motionplus|otherm|upright|remote|classic]
    patch_wup.py WUP [WUP ...] --restore DIR
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import shutil
import struct
import sys
import tempfile
from pathlib import Path

from Crypto.Cipher import AES

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "autobooter"))
from fix_wup import TITLE_KEY, decrypt_content, iv_for, parse_fst, read_tmd  # noqa: E402

ASSETS = HERE.parent / "TeconMoonWiiVCInjector" / "Assets" / "procon"
# the letter of a disc in the table: what the Pro stands for there ("m", not given by the table any more, has no patch)
PATCHES = {"c": ASSETS / "fw-procon.json", "r": ASSETS / "fw-procon-remote.json", "n": ASSETS / "fw-procon-nunchuk.json",
           "u": ASSETS / "fw-procon-upright.json", "f": ASSETS / "fw-procon-nunchuk-noaim.json",
           "p": ASSETS / "fw-procon-motionplus.json", "o": ASSETS / "fw-procon-otherm.json"}
MODES = {"classic": "c", "remote": "r", "nunchuk": "n", "upright": "u", "nunchuk-noaim": "f", "motionplus": "p", "otherm": "o"}
TABLE = ASSETS / "wii-controls.txt"
logger = logging.getLogger("patch_wup")


class Skipped(Exception):
    """The package is left as it is."""


def apply_patch(fw: bytes, patch: dict) -> bytes:
    """The fw.img with every edit of the patch.

    Raises:
        Skipped: when it is already patched.
        ValueError: when it is not the firmware the patch is for.
    """
    if len(fw) != patch["size"]:
        raise ValueError(f"fw.img is {len(fw)} bytes, the patch is for {patch['size']}")
    out = bytearray(fw)
    for edit in patch["edits"]:
        at, new = edit["offset"], bytes.fromhex(edit["new"])
        old = bytes(out[at:at + len(new)])
        if old == new:
            continue
        if hashlib.sha1(old).hexdigest() != edit["old_sha1"]:
            raise ValueError(f"fw.img differs at {at:#x}: not the firmware the patch is for")
        out[at:at + len(new)] = new
    if bytes(out) == fw:
        raise Skipped("already patched")
    return bytes(out)


def find_file(wup: Path, name: str, work: Path) -> tuple[int, dict, int, int]:
    """Where a file of the package is: (record number in the TMD, the content, offset in it, length)."""
    contents = read_tmd(wup / "title.tmd")
    fst_content = next(c for c in contents if c["index"] == 0)
    plain = work / "fst"
    decrypt_content(wup / f"{fst_content['id']:08X}.app", fst_content, plain)
    entries = [e for e in parse_fst(plain.read_bytes()) if e[0] == name]
    if len(entries) != 1:
        raise ValueError(f"the package has no {name}")
    _, index, offset, length = entries[0]
    record = next(i for i, c in enumerate(contents) if c["index"] == index)
    if contents[record]["type"] & 2:
        raise ValueError(f"{name} is in a content with a hash tree")
    return record, contents[record], offset, length


def decrypted(path: Path, content_id: int) -> bytearray:
    """A content of the package, decrypted."""
    return bytearray(AES.new(TITLE_KEY, AES.MODE_CBC, iv_for(content_id)).decrypt(path.read_bytes()))


def mode_of(wup: Path) -> str:
    """The letter of the package's disc in the table; a disc the table does not know gets the Classic Controller."""
    with tempfile.TemporaryDirectory() as tmp:
        _, content, offset, _ = find_file(wup, "code/rvlt.tmd", Path(tmp))
    plain = decrypted(wup / f"{content['id']:08X}.app", content["id"])
    disc = plain[offset + 0x190:offset + 0x194].decode("latin1")
    known = dict(line.split() for line in TABLE.read_text().splitlines() if line and not line.startswith("#"))
    return known.get(disc, "c")


def rehash_tmd(tmd: bytearray) -> None:
    """Redoes the two SHA-256 an installer checks after a content hash changed.

    The info record at 0x204 holds the hash of the content records, and the header at 0x1E4 the hash of the info records.
    A package built by the app keeps both zero, which installers accept, and zero they stay.
    """
    if not any(tmd[0x1E4:0x204]):
        return
    first, count = struct.unpack_from(">HH", tmd, 0x204)
    tmd[0x208:0x228] = hashlib.sha256(tmd[0xB04 + 0x30 * first:0xB04 + 0x30 * (first + count)]).digest()
    tmd[0x1E4:0x204] = hashlib.sha256(tmd[0x204:0xB04]).digest()


def patched_files(wup: Path, patch: dict, originals: Path) -> dict[str, bytes]:
    """The two files of the package as they must become, made from the unpatched ones in originals; nothing is written.

    Raises:
        ValueError: when the originals belong to another build of the package, or do not match its title key.
    """
    with tempfile.TemporaryDirectory() as tmp:
        record, content, offset, length = find_file(wup, "code/fw.img", Path(tmp))
    name = f"{content['id']:08X}.app"
    plain = decrypted(originals / name, content["id"])
    tmd = bytearray((originals / "title.tmd").read_bytes())
    hash_at = 0xB04 + 0x30 * record + 16
    if originals != wup:  # apart from that hash and the two SHA-256 over it, the package must be the one backed up
        current = bytearray((wup / "title.tmd").read_bytes())
        for field in (slice(0x1E4, 0x204), slice(0x208, 0x228), slice(hash_at, hash_at + 20)):
            current[field] = tmd[field]
        if current != tmd:
            raise ValueError(f"the backup in {originals} is of another build of this package, nothing changed")
    if hashlib.sha1(plain[:content["size"]]).digest() != bytes(tmd[hash_at:hash_at + 20]):
        raise ValueError(f"{name} does not match the hash in title.tmd (another title key, or a damaged package)")
    plain[offset:offset + length] = apply_patch(bytes(plain[offset:offset + length]), patch)
    tmd[hash_at:hash_at + 20] = hashlib.sha1(plain[:content["size"]]).digest()
    rehash_tmd(tmd)
    encrypted = AES.new(TITLE_KEY, AES.MODE_CBC, iv_for(content["id"])).encrypt(bytes(plain))
    return {name: encrypted, "title.tmd": bytes(tmd)}


def write_checked(path: Path, data: bytes) -> None:
    """Replaces a file through a temporary one next to it, then reads it back."""
    temp = path.with_name(path.name + ".new")
    temp.write_bytes(data)
    os.replace(temp, path)
    if path.read_bytes() != data:
        raise OSError(f"{path} does not read back as written")
    path.with_name("._" + path.name).unlink(missing_ok=True)  # macOS adds these on exFAT and FAT volumes


def patch_one(wup: Path, patch: dict, backup: Path) -> None:
    """Writes the patched files of one package, backing its originals up the first time.

    With a backup already there the originals come from it, so a package can be moved from one mode to another.
    """
    keep = backup / wup.name
    files = patched_files(wup, patch, keep if keep.exists() else wup)
    if all((wup / name).read_bytes() == data for name, data in files.items()):
        raise Skipped("already patched")
    if not keep.exists():
        keep.mkdir(parents=True)
        for name in files:
            shutil.copyfile(wup / name, keep / name)
            if (keep / name).read_bytes() != (wup / name).read_bytes():
                raise OSError(f"the backup of {name} does not read back, nothing changed")
    for name, data in files.items():
        write_checked(wup / name, data)


def restore_one(wup: Path, backup: Path) -> None:
    """Puts the backed up files of one package back."""
    keep = backup / wup.name
    names = [f.name for f in keep.glob("*") if not f.name.startswith("._")]
    if "title.tmd" not in names:
        raise Skipped(f"no backup in {keep}")
    for name in names:
        write_checked(wup / name, (keep / name).read_bytes())


def main(argv: list[str]) -> int:
    """Patches or restores each package given; returns 0 when none failed."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("wups", nargs="+", type=Path, help="WUP folders (title.tmd and the .app files)")
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--backup", type=Path, help="patch, keeping the originals of the two changed files in DIR/<name>")
    action.add_argument("--restore", type=Path, metavar="DIR", help="put the originals kept in DIR back")
    parser.add_argument("--mode", choices=("auto", *MODES), default="auto",
                        help="what the Pro stands for; auto (default) looks the disc up in wii-controls.txt")
    parser.add_argument("--patch", type=Path, help="a patch file to apply instead of the mode's")
    args = parser.parse_args(argv[1:])
    logging.basicConfig(level=logging.INFO, format="%(message)s")

    failed = 0
    for wup in args.wups:
        try:
            if args.restore:
                restore_one(wup, args.restore)
                logger.info("restored: %s", wup.name)
            else:
                mode = "" if args.patch else mode_of(wup) if args.mode == "auto" else MODES[args.mode]
                if mode == "m":
                    raise Skipped("the game needs MotionPlus, which a Pro Controller cannot stand in for")
                patch_one(wup, json.loads((args.patch or PATCHES[mode]).read_text()), args.backup)
                logger.info("patched: %s%s", wup.name, "".join(f" ({k})" for k, v in MODES.items() if v == mode))
        except Skipped as why:
            logger.warning("left alone: %s (%s)", wup.name, why)
        except Exception:
            logger.exception("failed: %s", wup.name)
            failed += 1
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
