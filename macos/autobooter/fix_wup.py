#!/usr/bin/env python3
"""Replaces the autobooter (the main.dol) inside an installable GameCube WUP made by TeconMoonWiiVCInjector.

A WUP built before release 1.2.35 carries the old autobooter and cannot be fixed by installing a new boot.dol. This tool does what a
new build would, without the game image or any key: the package is encrypted with NUSPacker's public default title key, so it is
decrypted, its files unpacked, hif_000000.nfs turned back into the Wii disc image, sys/main.dol swapped for the patched autobooter
that matches the old one (by sha256, see patch_autobooter.ORIGINALS), the image and the NFS built again with the options the app uses
for GameCube, the files packed with NUSPacker, and the ticket and certificate of the old package put back (same title key). Everything
else in the package is byte for byte what it was; only content 0000000E and its hash in the TMD change.

Needs python3 with pycryptodome, and the app's tools (wit, nfs2iso2nfs, a JRE and NUSPacker.jar). About 3 times the size of the game
in free disk space for the work folder.

Usage:
    fix_wup.py WUP [WUP ...] --work DIR [--out DIR | --replace BACKUP_DIR] [--tools DIR]

``--out`` writes each fixed package to ``DIR/<folder name>``. ``--replace`` moves the old package into ``BACKUP_DIR`` (same volume, so it is
instant), copies the fixed one in its place and checks the copy with sha256. A package whose main.dol is not one of the five known
autobooters (or is already patched) is left alone.
"""

from __future__ import annotations

import argparse
import hashlib
import logging
import shutil
import struct
import subprocess
import sys
from pathlib import Path

from Crypto.Cipher import AES

sys.path.insert(0, str(Path(__file__).resolve().parent))
import patch_autobooter  # noqa: E402

ASSETS = Path(__file__).resolve().parent.parent / "TeconMoonWiiVCInjector" / "Assets" / "autobooter"
DEFAULT_TOOLS = Path("/Applications/TeconMoonWiiVCInjector.app/Contents/Resources/tools")
logger = logging.getLogger("fix_wup")
TITLE_KEY = bytes.fromhex("13371337133713371337133713371337")
WII_COMMON_KEY = bytes.fromhex("EBE42A225E8593E448D9C5457381AAF7")


class Skipped(Exception):
    """The package is left as it is."""


def be32(b: bytes, o: int) -> int:
    return struct.unpack_from(">I", b, o)[0]


def be16(b: bytes, o: int) -> int:
    return struct.unpack_from(">H", b, o)[0]


def iv_for(content_id: int) -> bytes:
    return bytes([(content_id >> 8) & 255, content_id & 255]) + bytes(14)


def read_tmd(path: Path) -> list[dict]:
    tmd = path.read_bytes()
    assert be32(tmd, 0) == 0x00010004, "not a Wii U TMD"
    count = be16(tmd, 0x1DE)
    out = []
    for i in range(count):
        o = 0xB04 + 0x30 * i
        out.append({"id": be32(tmd, o), "index": be16(tmd, o + 4), "type": be16(tmd, o + 6),
                    "size": be32(tmd, o + 8) << 32 | be32(tmd, o + 12)})
    return out


def decrypt_content(src: Path, c: dict, plain: Path) -> None:
    """Writes the decrypted data space of one content to ``plain`` (hashed contents lose their hash tables)."""
    with src.open("rb") as fin, plain.open("wb") as fout:
        if not (c["type"] & 2):
            fout.write(AES.new(TITLE_KEY, AES.MODE_CBC, iv_for(c["id"])).decrypt(fin.read()))
            return
        block = 0
        while True:
            blk = fin.read(0x10000)
            if not blk:
                break
            assert len(blk) == 0x10000
            table = bytearray(AES.new(TITLE_KEY, AES.MODE_CBC, iv_for(c["id"])).decrypt(blk[:0x400]))
            table[1] ^= c["id"] & 255
            iv = bytes(table[(block % 16) * 20:(block % 16) * 20 + 16])
            fout.write(AES.new(TITLE_KEY, AES.MODE_CBC, iv).decrypt(blk[0x400:]))
            block += 1


def parse_fst(fst: bytes) -> list[tuple[str, int, int, int]]:
    assert fst[:3] == b"FST", "content 0 is not an FST"
    factor, secondary = be32(fst, 4), be32(fst, 8)
    entries = 0x20 + secondary * 0x20
    total = be32(fst, entries + 8)
    names = entries + total * 0x10
    files: list[tuple[str, int, int, int]] = []

    def name(o: int) -> str:
        e = fst.index(b"\0", names + o)
        return fst[names + o:e].decode("utf-8")

    def walk(i: int, path: str, end: int) -> None:
        j = i + 1
        while j < end:
            o = entries + j * 0x10
            is_dir = fst[o] & 1
            n = name((fst[o + 1] << 16) | (fst[o + 2] << 8) | fst[o + 3])
            if is_dir:
                nxt = be32(fst, o + 8)
                walk(j, path + n + "/", nxt)
                j = nxt
            else:
                flags = be16(fst, o + 12)
                off = be32(fst, o + 4) * (1 if flags & 4 else factor)
                files.append((path + n, be16(fst, o + 14), off, be32(fst, o + 8)))
                j += 1

    walk(0, "", total)
    return files


def run(cmd: list[str], cwd: Path | None = None) -> None:
    logger.info("$ %s", " ".join(cmd))
    subprocess.run(cmd, cwd=cwd, check=True, stdout=subprocess.DEVNULL)


def unpack(wup: Path, build: Path, work: Path) -> None:
    contents = read_tmd(wup / "title.tmd")
    plains = {}
    for c in contents:
        plain = work / f"{c['id']:08X}.plain"
        logger.info("decrypting %08X.app", c["id"])
        decrypt_content(wup / f"{c['id']:08X}.app", c, plain)
        plains[c["index"]] = plain
    c0 = next(c for c in contents if c["index"] == 0)
    fst = plains[0].read_bytes()
    logger.info("FST ok (content %08X)", c0["id"])
    base = build.resolve()
    for path, index, off, length in parse_fst(fst):
        dest = (build / path).resolve()
        if not dest.is_relative_to(base) or dest == base:
            raise ValueError(f"FST entry escapes the build folder: {path!r}")
        dest.parent.mkdir(parents=True, exist_ok=True)
        with plains[index].open("rb") as fin, dest.open("wb") as fout:
            fin.seek(off)
            left = length
            while left:
                chunk = fin.read(min(left, 1 << 24))
                assert chunk, f"{path} runs past its content"
                fout.write(chunk)
                left -= len(chunk)
    for p in plains.values():
        p.unlink()




def fix_one(wup: Path, out: Path, tools: Path, work: Path) -> None:
    """Builds the fixed copy of one package into ``out`` (the old package is only read).

    Raises:
        Skipped: when the main.dol of the package is not one of the original autobooters.
    """
    wit, nfs = tools / "bin" / "wit", tools / "nfs" / "nfs2iso2nfs"
    java, packer = tools / "jre" / "bin" / "java", tools / "jar" / "NUSPacker.jar"
    shutil.rmtree(work, ignore_errors=True)
    build = work / "BUILDDIR"
    content = build / "content"
    build.mkdir(parents=True)
    key_file = content / "wii_common_key.bin"
    unpack(wup, build, work)
    key_file.write_bytes(WII_COMMON_KEY)
    # -dec writes game.iso in the working directory and ignores -iso
    run([str(nfs), "-dec", "-nfs", str(content), "-key", str(build / "code" / "htk.bin"), "-wiikey", str(key_file),
         "-fwimg", str(work / "fw-unused.img")], content)
    for old in content.glob("hif_*.nfs"):
        old.unlink()  # the new ones come from the new image
    iso = work / "old.iso"
    shutil.move(str(content / "game.iso"), iso)

    disc = work / "disc"
    run([str(wit), "extract", str(iso), "--dest", str(disc), "-vv1"])
    iso.unlink()
    old_dol = disc / "sys" / "main.dol"
    digest = hashlib.sha256(old_dol.read_bytes()).hexdigest()
    names = [n for n, h in patch_autobooter.ORIGINALS.items() if h == digest]
    if len(names) != 1:
        raise Skipped(f"main.dol is not one of the original autobooters (sha256 {digest})")
    new_dol = ASSETS / names[0]
    logger.info("main.dol: %s (%d bytes) -> patched (%d bytes)", names[0], old_dol.stat().st_size, new_dol.stat().st_size)
    shutil.copyfile(new_dol, old_dol)
    new_iso = work / "new.iso"
    run([str(wit), "copy", str(disc), "--dest", str(new_iso), "--iso", "-ovv", "--links"])
    shutil.rmtree(disc)

    # The app copies the TMD and ticket of the image into code/rvlt.tmd and code/rvlt.tik, and the console checks the disc
    # against them. The new image has a new H3 hash, so the old copies would no longer match it.
    tik = work / "TIKTEMP"
    run([str(wit), "extract", str(new_iso), "--psel", "data", "--psel", "-update", "--files", "+tmd.bin", "--files", "+ticket.bin",
         "--dest", str(tik), "-vv1"])
    for src, dst in (("tmd.bin", "rvlt.tmd"), ("ticket.bin", "rvlt.tik")):
        target = build / "code" / dst
        logger.info("%s %s", dst, "changed" if target.read_bytes() != (tik / src).read_bytes() else "unchanged")
        shutil.copyfile(tik / src, target)
    shutil.rmtree(tik)

    fw_copy = work / "fw-copy.img"
    shutil.copyfile(build / "code" / "fw.img", fw_copy)  # the tool patches fw.img; the package keeps its own, already patched
    run([str(nfs), "-enc", "-homebrew", "-passthrough", "-key", str(build / "code" / "htk.bin"), "-wiikey", str(key_file),
         "-fwimg", str(fw_copy), "-iso", str(new_iso)], content)
    new_iso.unlink()
    key_file.unlink()
    if not (content / "hif_000000.nfs").stat().st_size:
        raise RuntimeError("nfs2iso2nfs produced no hif_000000.nfs")

    shutil.rmtree(out, ignore_errors=True)
    out.mkdir(parents=True)
    run([str(java), "-jar", str(packer), "-in", "BUILDDIR", "-out", str(out), "-encryptKeyWith", "00" * 16], work)
    for name in ("title.tik", "title.cert"):
        shutil.copyfile(wup / name, out / name)  # same title key, so the old ticket still opens the new contents
    tmd = bytearray((out / "title.tmd").read_bytes())
    tmd[0x1E4:0x204] = bytes(0x20)  # the two SHA-256 fields the app leaves zero, as in every package it builds
    tmd[0x208:0x228] = bytes(0x20)
    (out / "title.tmd").write_bytes(tmd)
    shutil.rmtree(work, ignore_errors=True)


def tree_hashes(folder: Path) -> dict[str, str]:
    """sha256 of every file of a package."""
    out = {}
    for f in sorted(folder.iterdir()):
        if f.name.startswith("._"):
            continue  # AppleDouble files that macOS adds on exFAT and FAT volumes; not part of the package
        h = hashlib.sha256()
        with f.open("rb") as fin:
            for chunk in iter(lambda: fin.read(1 << 24), b""):
                h.update(chunk)
        out[f.name] = h.hexdigest()
    return out


def replace(wup: Path, fixed: Path, backup: Path) -> None:
    """Moves ``wup`` into ``backup``, copies ``fixed`` in its place and checks the copy."""
    backup.mkdir(parents=True, exist_ok=True)
    kept = backup / wup.name
    if kept.exists():
        raise FileExistsError(f"{kept} exists: the backup of an earlier run is kept, nothing replaced")
    expected = tree_hashes(fixed)
    wup.rename(kept)
    shutil.copytree(fixed, wup)
    for junk in wup.glob("._*"):
        junk.unlink()
    if tree_hashes(wup) != expected:
        raise RuntimeError(f"the copy in {wup} differs from the fixed package; the original is in {kept}")


def main(argv: list[str]) -> int:
    """Fixes each package given; returns 0 when none failed."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("wups", nargs="+", type=Path, help="WUP folders (title.tmd and the .app files)")
    parser.add_argument("--work", type=Path, required=True, help="scratch folder, about 3 times the size of a game")
    dest = parser.add_mutually_exclusive_group(required=True)
    dest.add_argument("--out", type=Path, help="write each fixed package to OUT/<folder name>")
    dest.add_argument("--replace", type=Path, metavar="BACKUP_DIR", help="move the old package into BACKUP_DIR and put the fixed one in its place")
    parser.add_argument("--tools", type=Path, default=DEFAULT_TOOLS, help="the app's tools folder (default: the installed app)")
    args = parser.parse_args(argv[1:])
    logging.basicConfig(level=logging.INFO, format="%(message)s")

    failed = 0
    for wup in args.wups:
        logger.info("== %s", wup.name)
        built = (args.out / wup.name) if args.out else args.work / "fixed" / wup.name
        try:
            fix_one(wup, built, args.tools, args.work / "tmp")
            if args.replace:
                replace(wup, built, args.replace)
                shutil.rmtree(built)
            logger.info("fixed: %s", args.out / wup.name if args.out else wup)
        except Skipped as why:
            logger.warning("left alone: %s", why)
        except Exception:
            logger.exception("failed: %s", wup.name)
            failed += 1
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
