"""patch_wup.py on a made-up package (no Nintendo data). Needs pycryptodome; skipped without it."""

from __future__ import annotations

import hashlib
import json
import struct
import sys
import tempfile
import unittest
from pathlib import Path

try:
    from Crypto.Cipher import AES

    import patch_wup
except ImportError:  # pragma: no cover
    patch_wup = None

FW = bytes(range(256)) * 4  # stands in for fw.img
FW_AT = 0x40  # where it sits inside its content


def fst() -> bytes:
    """A file system table with one file, code/fw.img, in content index 1."""
    names = b"\0code\0fw.img\0"

    def entry(is_dir: int, name_at: int, offset: int, length: int, content: int) -> bytes:
        return struct.pack(">IIIHH", is_dir << 24 | name_at, offset, length, 0, content)

    head = b"FST\0" + struct.pack(">II", 0x20, 0) + bytes(0x14)
    root = entry(1, 0, 0, 3, 0)
    code = entry(1, names.index(b"code"), 0, 3, 0)
    file = entry(0, names.index(b"fw.img"), FW_AT // 0x20, len(FW), 1)
    return (head + root + code + file + names).ljust(0x800, b"\0")


@unittest.skipUnless(patch_wup, "needs pycryptodome")
class PatchWup(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.wup, self.backup = self.root / "[WUP][WII] Game", self.root / "backup"
        self.wup.mkdir()
        contents = {0: fst(), 9: (bytes(FW_AT) + FW).ljust(0x800, b"\x5a")}
        tmd = bytearray(0xB04 + 0x30 * len(contents))
        struct.pack_into(">I", tmd, 0, 0x00010004)
        struct.pack_into(">H", tmd, 0x1DE, len(contents))
        for record, (cid, plain) in enumerate(contents.items()):
            at = 0xB04 + 0x30 * record
            struct.pack_into(">IHHQ", tmd, at, cid, record, 0x2001, len(plain))
            tmd[at + 16:at + 36] = hashlib.sha1(plain).digest()
            (self.wup / f"{cid:08X}.app").write_bytes(self.crypt(cid, plain))
        (self.wup / "title.tmd").write_bytes(tmd)
        self.patch_file = self.root / "patch.json"
        new = b"\xaa\xbb\xcc"
        self.patch_file.write_text(json.dumps({"size": len(FW), "edits": [
            {"offset": 100, "old_sha1": hashlib.sha1(FW[100:103]).hexdigest(), "new": new.hex()}]}))
        self.original = {f.name: f.read_bytes() for f in self.wup.iterdir()}

    @staticmethod
    def crypt(cid: int, data: bytes, decrypt: bool = False) -> bytes:
        cipher = AES.new(patch_wup.TITLE_KEY, AES.MODE_CBC, patch_wup.iv_for(cid))
        return cipher.decrypt(data) if decrypt else cipher.encrypt(data)

    def run_tool(self, *extra: str) -> int:
        return patch_wup.main(["patch_wup.py", str(self.wup), "--patch", str(self.patch_file), *extra])

    def test_only_the_content_with_fw_img_and_the_tmd_change(self) -> None:
        self.assertEqual(self.run_tool("--backup", str(self.backup)), 0)
        now = {f.name: f.read_bytes() for f in self.wup.iterdir()}
        self.assertEqual(set(now), set(self.original))
        self.assertEqual(sorted(n for n in now if now[n] != self.original[n]), ["00000009.app", "title.tmd"])
        plain = self.crypt(9, now["00000009.app"], decrypt=True)
        fw = plain[FW_AT:FW_AT + len(FW)]
        self.assertEqual(fw, FW[:100] + b"\xaa\xbb\xcc" + FW[103:])
        self.assertEqual(plain[FW_AT + len(FW):], self.crypt(9, self.original["00000009.app"], decrypt=True)[FW_AT + len(FW):])
        self.assertEqual(now["title.tmd"][0xB04 + 0x30 + 16:0xB04 + 0x30 + 36], hashlib.sha1(plain).digest())
        self.assertEqual((self.backup / self.wup.name / "title.tmd").read_bytes(), self.original["title.tmd"])

    def test_the_tmd_hashes_an_installer_checks_follow_the_new_content_hash(self) -> None:
        tmd = bytearray(self.original["title.tmd"])
        struct.pack_into(">HH", tmd, 0x204, 0, 2)  # one info record: both contents
        tmd[0x208:0x228] = hashlib.sha256(tmd[0xB04:]).digest()
        tmd[0x1E4:0x204] = hashlib.sha256(tmd[0x204:0xB04]).digest()
        (self.wup / "title.tmd").write_bytes(tmd)
        self.assertEqual(self.run_tool("--backup", str(self.backup)), 0)
        now = (self.wup / "title.tmd").read_bytes()
        self.assertEqual(now[0x208:0x228], hashlib.sha256(now[0xB04:]).digest())
        self.assertEqual(now[0x1E4:0x204], hashlib.sha256(now[0x204:0xB04]).digest())

    def test_tmd_hashes_the_app_left_zero_stay_zero(self) -> None:
        self.run_tool("--backup", str(self.backup))
        now = (self.wup / "title.tmd").read_bytes()
        self.assertEqual(now[0x1E4:0x204] + now[0x208:0x228], bytes(0x40))

    def test_restore(self) -> None:
        self.run_tool("--backup", str(self.backup))
        self.assertEqual(self.run_tool("--restore", str(self.backup)), 0)
        self.assertEqual({f.name: f.read_bytes() for f in self.wup.iterdir()}, self.original)

    def test_a_patched_package_is_left_alone(self) -> None:
        self.run_tool("--backup", str(self.backup))
        once = {f.name: f.read_bytes() for f in self.wup.iterdir()}
        self.assertEqual(self.run_tool("--backup", str(self.root / "second")), 0)
        self.assertEqual({f.name: f.read_bytes() for f in self.wup.iterdir()}, once)
        self.assertFalse((self.root / "second").exists())

    def test_another_firmware_or_a_damaged_package_is_refused_untouched(self) -> None:
        self.patch_file.write_text(json.dumps({"size": len(FW), "edits": [{"offset": 100, "old_sha1": "0" * 40, "new": "aa"}]}))
        self.assertEqual(self.run_tool("--backup", str(self.backup)), 1)
        tmd = bytearray(self.original["title.tmd"])
        tmd[0xB04 + 0x30 + 16] ^= 1
        (self.wup / "title.tmd").write_bytes(tmd)
        self.assertEqual(self.run_tool("--backup", str(self.backup)), 1)
        self.assertEqual((self.wup / "00000009.app").read_bytes(), self.original["00000009.app"])
        self.assertFalse(self.backup.exists())


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).parent))
    unittest.main()
