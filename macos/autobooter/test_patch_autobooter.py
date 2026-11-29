#!/usr/bin/env python3
"""Tests of patch_autobooter.py on a synthetic forwarder, and on the real DOLs when AUTOBOOTER_ORIGINALS points at them."""

from __future__ import annotations

import hashlib
import os
import struct
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import patch_autobooter as pa  # noqa: E402

BASE = 0x80004000
SHIPPED = Path(__file__).resolve().parent.parent / "TeconMoonWiiVCInjector" / "Assets" / "autobooter"


def synthetic_dol() -> tuple[bytes, dict[str, int]]:
    """A small DOL whose main has the video block, the closing block and two error messages of the real forwarder."""
    fn = {n: BASE + 0x400 + 0x10 * i for i, n in enumerate(
        ["init", "preferred", "alloc", "configure", "setnext", "setblack", "flush", "vsync", "console", "clear", "puts", "sleep"])}
    words: list[int | tuple[str, str]] = []

    def emit(*items: int | str) -> None:
        """Appends instruction words; a string is a call to the library function of that name."""
        words.extend(("bl", i) if isinstance(i, str) else i for i in items)

    emit(pa.stwu(1, -64, 1), pa.MFLR_R0)
    emit("init", pa.li(3, 0), "preferred", pa.mr(28, 3))
    emit("alloc", pa.mr(31, 3), pa.mr(3, 28), pa.addis(31, 31, 0x4000))
    emit("configure", pa.mr(3, 31), "setnext")
    emit(pa.li(3, 0), "setblack", "flush", "vsync")
    emit(pa.lwz(9, 0, 28), pa.andi_dot(9, 9, 1), 0x40820000 | 0x40)
    emit(pa.lhz(7, 8, 28), pa.li(5, 32), pa.lhz(6, 4, 28), pa.li(4, 24), pa.addi(7, 7, -48), pa.mr(3, 28), pa.addi(6, 6, -32), pa.lis(27, 0x8003))
    emit("console")
    emit(pa.lis(5, 0x1080), pa.mr(4, 31), pa.ori(5, 5, 0x1080), pa.mr(3, 28), pa.addi(27, 27, -100))
    emit("clear")
    emit(pa.lis(3, 0x8003), pa.addi(3, 3, -200), pa.lis(29, 0x8003))
    emit("puts")
    emit(pa.mr(3, 27), pa.mr(4, 29))  # the rest of main, which must stay
    emit(pa.li(3, 1), "setblack", "flush", "vsync")
    emit(pa.lwz(9, 0, 28), pa.andi_dot(9, 9, 1), 0x40820000 | 0x40)
    emit(pa.lis(3, 0x8003), pa.addi(3, 3, -300), "puts", pa.li(3, 2), "sleep")
    emit(pa.lis(3, 0x8003), pa.addi(3, 3, -400), "puts", pa.li(3, 2), "sleep")
    emit(pa.BLR)
    encoded = []
    for index, item in enumerate(words):
        encoded.append(pa.bl(BASE + 4 * index, fn[item[1]]) if isinstance(item, tuple) else item)
    text = b"".join(struct.pack(">I", w) for w in encoded)
    text += b"\0" * (0x600 - len(text))  # room for the "library" addresses
    header = struct.pack(">64I", 0x100, *[0] * 6, *[0] * 11, BASE, *[0] * 6, *[0] * 11, len(text), *[0] * 6, *[0] * 11, 0x80010000, 0x100, BASE, *[0] * 7)
    return header + text, fn


class PatchTest(unittest.TestCase):
    def setUp(self) -> None:
        self.raw, self.fn = synthetic_dol()
        self.out = pa.patch(self.raw)
        self.dol = pa.Dol(self.out)

    def words(self) -> list[int]:
        section = self.dol.sections[1]
        return [self.dol.word_at(section.addr + 4 * i) for i in range(section.size // 4)]

    def original_words(self) -> list[int]:
        return [struct.unpack(">I", self.raw[0x100 + 4 * i : 0x104 + 4 * i])[0] for i in range(len(self.words()))]

    def test_encoders_match_the_assembler(self) -> None:
        self.assertEqual(pa.li(3, 0), 0x38600000)
        self.assertEqual(pa.mr(28, 3), 0x7C7C1B78)
        self.assertEqual(pa.addis(31, 31, 0x4000), 0x3FFF4000)
        self.assertEqual(pa.stwu(1, -16, 1), 0x9421FFF0)
        self.assertEqual(pa.stw(0, 20, 1), 0x90010014)
        self.assertEqual(pa.lis(3, 0x8003), 0x3C608003)
        self.assertEqual(pa.bl(BASE, BASE + 8), 0x48000009)
        self.assertEqual(pa.bl(BASE + 8, BASE), 0x4BFFFFF9)

    def test_adds_the_routine_as_the_first_text_section(self) -> None:
        self.assertEqual((self.dol.sections[0].addr, self.dol.sections[1].addr), (pa.CAVE_ADDR, BASE))
        self.assertEqual(self.dol.entry, BASE)
        self.assertEqual(self.dol.sections[0].offset % 0x20, 0)
        self.assertEqual(len(self.out), self.dol.sections[0].offset + self.dol.sections[0].size)

    def test_the_first_picture_on_becomes_black(self) -> None:
        before, after = self.original_words(), self.words()
        changed = [i for i, (a, b) in enumerate(zip(before, after)) if a != b]
        black = [i for i in changed if after[i] == pa.li(3, 1)]
        self.assertEqual(len(black), 1)
        self.assertEqual(before[black[0]], pa.li(3, 0))
        # the next call is the first SetBlack, and the start-up around it is untouched
        self.assertEqual(pa._bl_target(BASE + 4 * (black[0] + 1), after[black[0] + 1]), self.fn["setblack"])

    def test_the_video_start_up_and_the_closing_blank_stay(self) -> None:
        before, after = self.original_words(), self.words()
        calls = [pa._bl_target(BASE + 4 * i, w) for i, w in enumerate(after) if pa._is_bl(w) and pa._bl_target(BASE + 4 * i, w) != pa.CAVE_ADDR]
        self.assertEqual(calls, [pa._bl_target(BASE + 4 * i, w) for i, w in enumerate(before) if pa._is_bl(w)])

    def test_each_error_message_switches_the_picture_on_first(self) -> None:
        words = self.words()
        sites = [i for i, w in enumerate(words) if w == pa.bl(BASE + 4 * i, pa.CAVE_ADDR)]
        self.assertEqual(len(sites), 2)
        for i in sites:
            self.assertEqual(words[i + 1] >> 16, 0x3863)  # addi r3,r3,K, which needs the lis the routine ends with

    def test_the_routine_switches_the_picture_on_and_ends_with_the_lis_it_replaced(self) -> None:
        section = self.dol.sections[0]
        cave = [self.dol.word_at(pa.CAVE_ADDR + 4 * i) for i in range(section.size // 4)]
        used = cave[: cave.index(pa.BLR) + 1]
        targets = [pa._bl_target(pa.CAVE_ADDR + 4 * i, w) for i, w in enumerate(used) if pa._is_bl(w)]
        self.assertEqual(targets, [self.fn["setblack"], self.fn["flush"]])
        self.assertIn(pa.li(3, 0), used)
        self.assertEqual(used[-2], pa.lis(3, 0x8003))
        self.assertEqual(used[0], pa.stwu(1, -16, 1))
        self.assertEqual(section.size % 0x20, 0)

    def test_nothing_else_changes(self) -> None:
        changed = [i for i, (a, b) in enumerate(zip(self.original_words(), self.words())) if a != b]
        self.assertEqual(len(changed), 1 + 2)  # the SetBlack argument and the two call sites

    def test_patching_twice_is_refused(self) -> None:
        with self.assertRaises(pa.PatchError):
            pa.patch(self.out)

    def test_something_else_is_refused(self) -> None:
        with self.assertRaises(pa.PatchError):
            pa.patch(self.raw[:0x100] + b"\0" * 0x600)


try:
    import fix_wup
except ImportError:  # pycryptodome is not installed
    fix_wup = None


@unittest.skipIf(fix_wup is None, "fix_wup needs pycryptodome")
class FixWupTest(unittest.TestCase):
    def test_the_fst_walk_gives_paths_offsets_and_lengths(self) -> None:
        names = b"code\0app.xml\0"
        root = struct.pack(">BBBBII", 1, 0, 0, 0, 0, 3) + struct.pack(">HH", 0, 0)
        directory = struct.pack(">BBBBII", 1, 0, 0, 0, 0, 3) + struct.pack(">HH", 0, 0)
        file = struct.pack(">BBBBII", 0, 0, 0, 5, 2, 5) + struct.pack(">HH", 0, 0)
        fst = b"FST\0" + struct.pack(">II", 0x20, 0) + bytes(0x14) + root + directory + file + names
        self.assertEqual(fix_wup.parse_fst(fst), [("code/app.xml", 0, 0x40, 5)])

    def test_an_fst_entry_that_leaves_the_build_folder_is_refused(self) -> None:
        import tempfile
        from pathlib import Path as P

        names = b"..\0evil\0"
        root = struct.pack(">BBBBII", 1, 0, 0, 0, 0, 3) + struct.pack(">HH", 0, 0)
        directory = struct.pack(">BBBBII", 1, 0, 0, 0, 0, 3) + struct.pack(">HH", 0, 0)
        file = struct.pack(">BBBBII", 0, 0, 0, 3, 0, 1) + struct.pack(">HH", 0, 0)
        fst = b"FST\0" + struct.pack(">II", 0x20, 0) + bytes(0x14) + root + directory + file + names
        with tempfile.TemporaryDirectory() as tmp:
            work = P(tmp) / "w"
            build = work / "B"
            build.mkdir(parents=True)
            (work / "00000000.app").write_bytes(b"")
            real_read = fix_wup.read_tmd
            real_decrypt = fix_wup.decrypt_content
            fix_wup.read_tmd = lambda _p: [{"id": 0, "index": 0, "type": 0, "size": 0}]
            fix_wup.decrypt_content = lambda _s, _c, plain: plain.write_bytes(fst)
            try:
                with self.assertRaises(ValueError):
                    fix_wup.unpack(P(tmp), build, work)
            finally:
                fix_wup.read_tmd, fix_wup.decrypt_content = real_read, real_decrypt
            self.assertFalse((P(tmp) / "evil").exists())

    def test_replace_keeps_the_old_package_and_ignores_appledouble_files(self) -> None:
        import tempfile
        from pathlib import Path as P

        with tempfile.TemporaryDirectory() as tmp:
            old, fixed, backup = P(tmp) / "old" / "pkg", P(tmp) / "fixed", P(tmp) / "backup"
            old.mkdir(parents=True)
            fixed.mkdir()
            (old / "a").write_bytes(b"old")
            (fixed / "a").write_bytes(b"new")
            (fixed / "._a").write_bytes(b"macOS metadata")
            fix_wup.replace(old, fixed, backup)
            self.assertEqual((old / "a").read_bytes(), b"new")
            self.assertEqual((backup / "pkg" / "a").read_bytes(), b"old")
            self.assertEqual(sorted(f.name for f in old.iterdir()), ["a"])

    def test_a_hashed_content_loses_its_hash_tables(self) -> None:
        import tempfile
        from pathlib import Path as P

        from Crypto.Cipher import AES

        data = bytes(range(256)) * 0xFC
        data = data[:0xFC00]
        table = bytearray(0x400)
        iv = bytes(table[0:16])
        enc_data = AES.new(fix_wup.TITLE_KEY, AES.MODE_CBC, iv).encrypt(data)
        table[1] ^= 0x0E
        enc_table = AES.new(fix_wup.TITLE_KEY, AES.MODE_CBC, fix_wup.iv_for(0x0E)).encrypt(bytes(table))
        with tempfile.TemporaryDirectory() as tmp:
            src, dst = P(tmp) / "e.app", P(tmp) / "e.plain"
            src.write_bytes(enc_table + enc_data)
            fix_wup.decrypt_content(src, {"id": 0x0E, "type": 0x2}, dst)
            self.assertEqual(dst.read_bytes(), data)


@unittest.skipUnless(os.environ.get("AUTOBOOTER_ORIGINALS"), "set AUTOBOOTER_ORIGINALS to the folder with the original DOLs")
class RealFilesTest(unittest.TestCase):
    def test_the_originals_patch_to_the_shipped_files(self) -> None:
        src = Path(os.environ["AUTOBOOTER_ORIGINALS"])
        for name, expected in pa.ORIGINALS.items():
            raw = (src / name).read_bytes()
            self.assertEqual(hashlib.sha256(raw).hexdigest(), expected, name)
            self.assertEqual(pa.patch(raw), (SHIPPED / name).read_bytes(), name)


if __name__ == "__main__":
    unittest.main()
