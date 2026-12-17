#!/usr/bin/env python3
"""Adds the Pro Controller patch to Wii WUP packages that are already built (or takes it out again).

``code/fw.img`` sits alone in one content of the package, which has no hash tree, and the patch keeps its size. So only two
files change: that ``.app`` (decrypted with NUSPacker's public default title key, patched, encrypted again) and ``title.tmd``
(the SHA-1 of that content, and the SHA-256 over the content records when the package has them). The game, the ticket and every other file stay as they were. The two originals are copied to the
backup folder first.

Needs python3 with pycryptodome. No keys, no other tools.

Usage:
    patch_wup.py WUP [WUP ...] --backup DIR [--patch FILE]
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

DEFAULT_PATCH = HERE.parent / "TeconMoonWiiVCInjector" / "Assets" / "procon" / "fw-procon.json"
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


def find_fw(wup: Path, work: Path) -> tuple[int, dict, int, int]:
    """Where ``code/fw.img`` is: (record number in the TMD, the content, offset in it, length)."""
    contents = read_tmd(wup / "title.tmd")
    fst_content = next(c for c in contents if c["index"] == 0)
    plain = work / "fst"
    decrypt_content(wup / f"{fst_content['id']:08X}.app", fst_content, plain)
    entries = [e for e in parse_fst(plain.read_bytes()) if e[0] == "code/fw.img"]
    if len(entries) != 1:
        raise ValueError("the package has no code/fw.img")
    _, index, offset, length = entries[0]
    record = next(i for i, c in enumerate(contents) if c["index"] == index)
    if contents[record]["type"] & 2:
        raise ValueError("fw.img is in a content with a hash tree")
    return record, contents[record], offset, length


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


def patched_files(wup: Path, patch: dict) -> dict[str, bytes]:
    """The two files of the package as they must become; the package is only read."""
    with tempfile.TemporaryDirectory() as tmp:
        record, content, offset, length = find_fw(wup, Path(tmp))
    name = f"{content['id']:08X}.app"
    plain = bytearray(AES.new(TITLE_KEY, AES.MODE_CBC, iv_for(content["id"])).decrypt((wup / name).read_bytes()))
    tmd = bytearray((wup / "title.tmd").read_bytes())
    hash_at = 0xB04 + 0x30 * record + 16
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
    """Backs up the two files of one package and writes the patched ones."""
    files = patched_files(wup, patch)
    keep = backup / wup.name
    if keep.exists():
        raise FileExistsError(f"{keep} exists: the backup of an earlier run is kept, nothing changed")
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
    parser.add_argument("--patch", type=Path, default=DEFAULT_PATCH)
    args = parser.parse_args(argv[1:])
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    patch = json.loads(args.patch.read_text())

    failed = 0
    for wup in args.wups:
        try:
            if args.restore:
                restore_one(wup, args.restore)
                logger.info("restored: %s", wup.name)
            else:
                patch_one(wup, patch, args.backup)
                logger.info("patched: %s", wup.name)
        except Skipped as why:
            logger.warning("left alone: %s (%s)", wup.name, why)
        except Exception:
            logger.exception("failed: %s", wup.name)
            failed += 1
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
