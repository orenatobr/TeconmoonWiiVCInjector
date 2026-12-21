"""Runs the patched fw.img in an ARM emulator, with a simulated game on one side and a simulated Pro Controller on the other.

The code under test is the shipped patch applied to the real firmware, entered through the two patched instructions, so the
firmware's own cache, key and encryption functions run too. Only the IOS system calls are stubbed. This proves what the patch
does to the bytes of the link; it cannot prove how a console, a real controller or a given game behave.

Needs ``pip install unicorn`` and the unpatched r590 fw.img (the app downloads it on the first build; or set FW_IMG). The
tests are skipped without them.
"""

from __future__ import annotations

import hashlib
import json
import os
import struct
import unittest
from pathlib import Path

import zlib

import build
import gen_mp

try:
    from unicorn import UC_ARCH_ARM, UC_HOOK_CODE, UC_MODE_ARM, UC_MODE_BIG_ENDIAN, Uc
    from unicorn.arm_const import (UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R4,
                                   UC_ARM_REG_R5, UC_ARM_REG_SP)
except ImportError:  # pragma: no cover
    Uc = None

PATCH = build.DEFAULT_OUT
FW = Path(os.environ.get("FW_IMG", build.DEFAULT_FW))
ENCRYPT, DECRYPT, SET_KEY = 0x138B3B84, 0x138B3B18, 0x138B3BF0
STACK, BUFFER, XFER, SCRATCH = 0x13900000, 0x10000000, 0x10001000, 0x10002000
REQUEST, VECTORS = 0x10003000, 0x10003100
PRO_ID = bytes.fromhex("0000a4200120")
CLASSIC_ID = bytes.fromhex("0000a4200101")
CALIBRATION = bytes.fromhex("e11f80e11f80e11f80e11f80000055aa")


REMOTE_PATCH = PATCH.with_name("fw-procon-remote.json")
NUNCHUK_PATCH = PATCH.with_name("fw-procon-nunchuk.json")
NUNCHUK_ID = bytes.fromhex("0000a4200000")
UPRIGHT_PATCH = PATCH.with_name("fw-procon-upright.json")
NOAIM_PATCH = PATCH.with_name("fw-procon-nunchuk-noaim.json")
MOTIONPLUS_PATCH = PATCH.with_name("fw-procon-motionplus.json")
OTHERM_PATCH = PATCH.with_name("fw-procon-otherm.json")
CALIBRATION_NUNCHUK = bytes.fromhex("808080 00 b3b3b3 00 e02080 e02080 ee43".replace(" ", ""))


def patched_firmware(patch: Path = PATCH) -> bytes:
    """The base fw.img with one of the shipped patches applied."""
    fw = bytearray(FW.read_bytes())
    doc = json.loads(patch.read_text())
    assert len(fw) == doc["size"]
    for e in doc["edits"]:
        new = bytes.fromhex(e["new"])
        assert hashlib.sha1(fw[e["offset"]:e["offset"] + len(new)]).hexdigest() == e["old_sha1"]
        fw[e["offset"]:e["offset"] + len(new)] = new
    return bytes(fw)


class Firmware:
    """The OH1 module of a fw.img, loaded in an emulator."""

    def __init__(self, fw: bytes) -> None:
        self.uc = Uc(UC_ARCH_ARM, UC_MODE_ARM | UC_MODE_BIG_ENDIAN)
        elf = fw[build.elf_start(fw):]
        self.uc.mem_map(0x138B0000, 0x10000)
        for p_type, offset, vaddr, filesz, _ in build.elf_segments(elf):
            if p_type == 1 and 0x138B0000 <= vaddr < 0x138C0000:
                self.uc.mem_write(vaddr, elf[offset:offset + filesz])
        for base in (STACK - 0x10000, BUFFER):
            self.uc.mem_map(base, 0x10000)
        self.flushed: list[tuple[int, int]] = []
        self.uc.hook_add(UC_HOOK_CODE, self._syscall, begin=0x138B5E00, end=0x138B6500)

    def _syscall(self, uc: "Uc", address: int, size: int, _: object) -> None:
        word = struct.unpack(">I", uc.mem_read(address, 4))[0]
        if word & 0xFFFF001F == 0xE6000010:
            number = (word >> 5) & 0x7FF
            if number == 0x40:  # os_sync_after_write
                self.flushed.append((uc.reg_read(UC_ARM_REG_R0), uc.reg_read(UC_ARM_REG_R1)))
            uc.reg_write(UC_ARM_REG_R0, 0)
            uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))

    def run(self, start: int, end: int, **regs: int) -> int:
        """Runs Thumb code from ``start`` to ``end``; returns r0."""
        ids = {"r0": UC_ARM_REG_R0, "r1": UC_ARM_REG_R1, "r2": UC_ARM_REG_R2, "r4": UC_ARM_REG_R4, "r5": UC_ARM_REG_R5}
        self.uc.reg_write(UC_ARM_REG_SP, STACK - 0x100)
        for name, value in regs.items():
            self.uc.reg_write(ids[name], value)
        self.uc.emu_start(start | 1, end, count=200000)
        assert self.uc.reg_read(UC_ARM_REG_PC) == end, hex(self.uc.reg_read(UC_ARM_REG_PC))
        return self.uc.reg_read(UC_ARM_REG_R0)

    def call(self, address: int, *args: int) -> int:
        """Calls a Thumb function with up to three arguments."""
        self.uc.reg_write(UC_ARM_REG_LR, SCRATCH | 1)
        return self.run(address, SCRATCH, **{f"r{i}": v for i, v in enumerate(args)})

    def set_key(self, handle: int, key: bytes) -> None:
        self.uc.mem_write(SCRATCH + 0x100, key)
        self.uc.reg_write(UC_ARM_REG_LR, SCRATCH | 1)
        self.uc.reg_write(UC_ARM_REG_SP, STACK - 0x100)
        from unicorn.arm_const import UC_ARM_REG_R3
        self.uc.reg_write(UC_ARM_REG_R3, len(key))
        self.run(SET_KEY, SCRATCH, r0=handle, r1=SCRATCH + 0x100, r2=0)

    def crypt(self, function: int, handle: int, data: bytes, offset: int) -> bytes:
        from unicorn.arm_const import UC_ARM_REG_R3
        self.uc.mem_write(SCRATCH + 0x200, data)
        self.uc.reg_write(UC_ARM_REG_R3, offset)
        self.call(function, handle, SCRATCH + 0x200, len(data))
        return bytes(self.uc.mem_read(SCRATCH + 0x200, len(data)))

    def to_game(self, handle: int, report: bytes) -> bytes:
        """A report arriving from a controller; returns what the game receives."""
        hid = b"\xa1" + report
        packet = struct.pack("<HHHH", handle | 0x2000, len(hid) + 4, len(hid), 0x41) + hid
        return self.event(packet)[9:]

    def event(self, packet: bytes) -> bytes:
        """Any finished USB transfer of the Bluetooth chip, through the patched completion code."""
        self.uc.mem_write(BUFFER, packet.ljust(64, b"\0"))
        self.uc.mem_write(XFER, struct.pack(">IHHI", 0, 0, len(packet), BUFFER).ljust(64, b"\0"))
        self.run(build.HOOK_IN, build.HOOK_IN + 8, r5=XFER)
        length = struct.unpack(">H", self.uc.mem_read(XFER + 6, 2))[0]
        out = bytes(self.uc.mem_read(BUFFER, length))
        if len(out) >= 9 and out[8] == 0xA1:  # the three lengths must agree
            assert struct.unpack_from("<HH", out, 2) == (length - 4, length - 8), out.hex()
        return out

    def to_controller(self, handle: int, report: bytes, emulating: int = 0, endpoint: int = 0x02) -> bytes:
        """A bulk transfer of the game carrying an output report; returns what reaches the controller."""
        hid = b"\xa2" + report
        packet = struct.pack("<HHHH", handle | 0x2000, len(hid) + 4, len(hid), 0x40) + hid
        self.uc.mem_write(BUFFER, packet)
        # the request as the firmware holds it: +0xc points at the ioctlv vectors, the first one is the endpoint
        self.uc.mem_write(REQUEST + 0xC, struct.pack(">I", VECTORS))
        self.uc.mem_write(VECTORS, struct.pack(">I", VECTORS + 0x40))
        self.uc.mem_write(VECTORS + 0x40, bytes([endpoint]))
        self.run(build.HOOK_OUT, build.HOOK_OUT + 4, r0=BUFFER + 9, r1=handle, r2=emulating, r4=REQUEST)
        return bytes(self.uc.mem_read(BUFFER + 9, len(report)))


class Pro:
    """A Pro Controller as the protocol describes it: a remote whose extension is always there, with ID ....0120."""

    def __init__(self, identifier: bytes = PRO_ID) -> None:
        self.registers = bytearray(range(256))  # junk everywhere but the ID
        self.registers[0xFA:] = identifier
        self.mode = 0x30
        self.sticks = [0x800, 0x800, 0x800, 0x800]  # LX, RX, LY, RY
        self.buttons = 0xFFFF  # active low, bytes 8 and 9
        self.clicks = 0xC3  # byte 10: the stick clicks in bits 1 (left) and 0 (right), active low
        self.received: list[bytes] = []

    def answer(self, out: bytes) -> list[bytes]:
        """Input reports the controller sends back for one output report."""
        self.received.append(out)
        kind = out[0]
        if kind == 0x15:
            return [bytes([0x20, 0, 0, 0x12, 0, 0, 0xC0])]
        if kind == 0x16:
            address = int.from_bytes(out[2:5], "big")
            assert address == 0xA400F0 or not self.registers[0xFE] == 0x20, "only the init writes reach a Pro"
            return [bytes([0x22, 0, 0, 0x16, 0])]
        if kind == 0x17:
            assert out[1] & 4 and out[2] == 0xA4, f"the Pro only has registers: {out.hex()}"
            address, size = int.from_bytes(out[2:5], "big") & 0xFF, int.from_bytes(out[5:7], "big")
            chunks = []
            for at in range(address, address + size, 16):
                n = min(16, address + size - at)
                data = bytes(self.registers[at:at + n]).ljust(16, b"\0")
                chunks.append(bytes([0x21, 0, 0, (n - 1) << 4]) + at.to_bytes(2, "big") + data)
            return chunks
        if kind == 0x12:
            self.mode = out[2]
        if kind == 0x11 and out[1] & 2:
            return [bytes([0x22, 0, 0, 0x11, 0])]
        assert kind in (0x11, 0x12), f"the Pro does not know report {kind:#x}"
        return []

    def data(self) -> bytes:
        """One input report in the current mode."""
        ext = struct.pack("<4H", *self.sticks) + self.buttons.to_bytes(2, "big") + bytes([self.clicks])
        if self.mode == 0x3D:
            return bytes([0x3D]) + ext.ljust(21, b"\0")
        return bytes([self.mode, 0, 0]) + b"\0" * 3


class NoEeprom(Pro):
    """A Pro that refuses every EEPROM read, as the one a Wii Menu drops right after it connects."""

    def answer(self, out: bytes) -> list[bytes]:
        if out[0] == 0x17 and not out[1] & 4:
            return [bytes([0x21, 0, 0, 0x08]) + out[3:5] + bytes(16)]
        return super().answer(out)


class Remote(Pro):
    """An original Wii Remote: an EEPROM below 0x1700, and registers only when an extension is plugged in."""

    def __init__(self, extension: bytes | None) -> None:
        super().__init__(extension or CLASSIC_ID)
        self.extension = extension
        self.eeprom = bytes(range(0x100))

    def answer(self, out: bytes) -> list[bytes]:
        if out[0] != 0x17:
            self.received.append(out)
            return []
        self.received.append(out)
        address, size = int.from_bytes(out[2:5], "big"), int.from_bytes(out[5:7], "big")
        memory = self.registers if out[1] & 4 else self.eeprom
        error = 7 if out[1] & 4 and self.extension is None else 8 if not out[1] & 4 and address >= 0x1700 else 0
        if error:
            return [bytes([0x21, 0, 0, error]) + out[3:5] + bytes(16)]
        start = address & 0xFF
        return [bytes([0x21, 0, 0, (min(16, start + size - at) - 1) << 4]) + at.to_bytes(2, "big")
                + bytes(memory[at:at + min(16, start + size - at)]).ljust(16, b"\0") for at in range(start, start + size, 16)]


class Link:
    """A game talking to one controller through the patched firmware."""

    def __init__(self, fw: Firmware, controller: Pro, handle: int = 0x0B) -> None:
        self.fw, self.pro, self.handle = fw, controller, handle

    def send(self, report: bytes) -> list[bytes]:
        replies = self.pro.answer(self.fw.to_controller(self.handle, report))
        return [self.fw.to_game(self.handle, r) for r in replies]

    def write(self, address: int, data: bytes) -> list[bytes]:
        head = bytes([0x16, 0x04]) + address.to_bytes(3, "big") + bytes([len(data)])
        return self.send(head + data.ljust(16, b"\0"))

    def read(self, address: int, size: int, registers: bool = True) -> tuple[int, int, bytes]:
        """A memory read; returns (error, address of the first reply, data)."""
        replies = self.send(bytes([0x17, 4 if registers else 0]) + address.to_bytes(3, "big") + size.to_bytes(2, "big"))
        data, first = b"", struct.unpack_from(">H", replies[0], 4)[0]
        for i, r in enumerate(replies):
            assert r[0] == 0x21 and struct.unpack_from(">H", r, 4)[0] == (first + 16 * i) & 0xFFFF, r.hex()
            data += r[6:6 + (r[3] >> 4) + 1]
        return replies[0][3] & 0x0F, first, data

    def handshake(self) -> list[tuple[int, int]]:
        """The reads a game makes as soon as a controller connects (SDK WPAD), as (error, bytes received).

        The library drops the controller when any read after the first one fails.
        """
        out = []
        for address, size in ((0x1770, 1), (0x002A, 56), (0x0062, 56), (0x0000, 42)):
            err, first, data = self.read(address, size, registers=False)
            assert first == address, hex(first)
            out.append((err, 0 if err else len(data)))
            if address == 0x1770:
                self.send(bytes([0x12, 0x00, 0x30]))
                self.send(bytes([0x11, 0x10]))
        return out

    def report(self) -> bytes:
        return self.fw.to_game(self.handle, self.pro.data())

    def connect(self, key: bytes | None = None) -> bytes:
        """The start-up of a game's Wii Remote library; returns the identification it read."""
        self.send(bytes([0x11, 0x10]))
        self.send(bytes([0x15, 0x00]))
        if key is None:
            self.write(0xA400F0, b"\x55")
            self.write(0xA400FB, b"\x00")
        else:  # the older way: encryption on, then the 16 byte key in three writes
            self.write(0xA400F0, b"\xaa")
            for at in (0, 6, 12):
                self.write(0xA40040 + at, key[at:at + 6])
        err, address, data = self.read(0xA400FA, 6)
        assert (err, address) == (0, 0x00FA)
        return data


@unittest.skipUnless(Uc and FW.is_file(), "needs unicorn and the r590 fw.img")
class ProController(unittest.TestCase):
    def setUp(self) -> None:
        self.fw = Firmware(patched_firmware())

    def link(self, **kwargs: object) -> Link:
        return Link(self.fw, Pro(), **kwargs)

    def test_the_game_sees_a_classic_controller(self) -> None:
        link = self.link()
        self.assertEqual(link.connect(), CLASSIC_ID)

    def test_a_pro_survives_the_reads_a_game_makes_when_it_connects(self) -> None:
        for name, controller in (("refuses EEPROM reads", NoEeprom()), ("answers them", Pro())):
            with self.subTest(name):
                if name == "answers them":
                    self.fw = Firmware(patched_firmware())
                link = Link(self.fw, controller)
                # the first read fails on a Wii Remote too; the three the game cannot do without succeed
                self.assertEqual(link.handshake(), [(8, 0), (0, 56), (0, 56), (0, 42)])
                self.assertEqual(link.connect(), CLASSIC_ID)

    def test_an_original_wii_remote_keeps_its_own_answers(self) -> None:
        for patch, extension in ((p, e) for p in (PATCH, REMOTE_PATCH, NUNCHUK_PATCH, UPRIGHT_PATCH, NOAIM_PATCH, MOTIONPLUS_PATCH) for e in (None, CLASSIC_ID)):
            with self.subTest(patch=patch.name, extension=extension):
                self.fw = Firmware(patched_firmware(patch))
                link = Link(self.fw, Remote(extension))
                self.assertEqual(link.handshake(), [(8, 0), (0, 56), (0, 56), (0, 42)])
                self.assertEqual(link.read(0x002A, 56, registers=False)[2], bytes(range(0x2A, 0x62)))

    def test_an_original_wii_remote_is_left_alone_by_every_patch_and_the_pro_works_next_to_it(self) -> None:
        """Both ways of the game's reports to a real remote are untouched, its MotionPlus and extensions included, and a Pro
        next to it still gets its own."""
        outgoing = [bytes([0x12, 0x04, 0x37]), bytes([0x12, 0x00, 0x31]), bytes([0x11, 0x10]), bytes([0x13, 0x04]),
                    bytes([0x1A, 0x04]), bytes([0x15, 0x00]), bytes([0x10, 0x01]),
                    bytes([0x16, 0x04, 0xA6, 0x00, 0xFE, 0x01, 0x04]) + bytes(15), bytes([0x16, 0x04, 0xA6, 0x00, 0xF0, 0x01, 0x55]) + bytes(15),
                    bytes([0x17, 0x04, 0xA6, 0x00, 0xFA, 0x00, 0x06]), bytes([0x16, 0x04, 0xA4, 0x00, 0xF0, 0x01, 0x55]) + bytes(15)]
        incoming = [bytes([0x37]) + bytes(range(21)), bytes([0x31, 0x00, 0x00, 0x80, 0x80, 0x9A]), bytes([0x35]) + bytes(range(21)),
                    bytes([0x20, 0, 0, 0x02, 0, 0, 0xC0]), bytes([0x21, 0, 0, 0x50, 0x00, 0xFA]) + bytes(16)]
        for patch in (PATCH, REMOTE_PATCH, NUNCHUK_PATCH, UPRIGHT_PATCH, NOAIM_PATCH, MOTIONPLUS_PATCH, OTHERM_PATCH):
            for extension in (None, NUNCHUK_ID, CLASSIC_ID):
                with self.subTest(patch=patch.name, extension=extension):
                    fw = Firmware(patched_firmware(patch))
                    real, pro = Link(fw, Remote(extension), handle=0x0B), Link(fw, Pro(), handle=0x0C)
                    real.handshake()
                    pro.connect()
                    for report in outgoing:
                        self.assertEqual(fw.to_controller(0x0B, report), report, report.hex())
                    for report in incoming:
                        self.assertEqual(fw.to_game(0x0B, report), report, report.hex())
                    self.assertEqual(fw.to_controller(0x0C, bytes([0x12, 0x04, 0x37]))[2], 0x3D, "the Pro is asked for all its bytes")

    def test_calibration_is_that_of_a_classic_controller(self) -> None:
        link = self.link()
        link.connect()
        err, address, data = link.read(0xA40020, 16)
        self.assertEqual((err, address, data), (0, 0x0020, CALIBRATION))
        self.assertEqual(sum(data[:14]) + 0x55 & 0xFF, data[14])
        self.assertEqual(link.read(0xA40020, 32)[2], CALIBRATION * 2)

    def test_report_mode_with_accelerometer_and_infrared(self) -> None:
        link = self.link()
        link.connect()
        link.send(bytes([0x12, 0x04, 0x37]))
        self.assertEqual(link.pro.mode, 0x3D, "the Pro must be asked for all its bytes")
        idle = link.report()
        # mode, no buttons, flat accelerometer, no infrared dot, centred classic controller, nothing pressed
        self.assertEqual(idle.hex(), "370000" "80809a" + "ff" * 10 + "a0201000ffff")

    def test_sticks_and_buttons(self) -> None:
        link = self.link()
        link.connect()
        link.send(bytes([0x12, 0x04, 0x32]))
        link.report()  # first report: the resting position of the sticks
        link.pro.sticks = [0x800 + 1100, 0x800 - 1100, 0x800 - 1100, 0x800 + 1100]
        link.pro.buttons = 0xFFFF & ~0x0010 & ~0x2000 & ~0x0004  # A, L and ZR (bytes 8 and 9, active low)
        r = link.report()
        self.assertEqual((r[0], len(r)), (0x32, 11))
        lx, ly = r[3] & 0x3F, r[4] & 0x3F
        rx = (r[3] >> 6) << 3 | (r[4] >> 6) << 1 | r[5] >> 7
        ry = r[5] & 0x1F
        lt, rt = (r[5] >> 2) & 0x18 | r[6] >> 5, r[6] & 0x1F
        self.assertEqual((lx, ly, rx, ry), (57, 6, 3, 28))  # calibrated range is 7..56 and 4..28
        self.assertEqual((lt, rt), (31, 0))
        self.assertEqual(r[7:9], bytes([0xDF, 0xEB]))  # the same bits as the Classic Controller: L, then A and ZR

    def test_every_report_mode_keeps_its_length(self) -> None:
        link = self.link()
        link.connect()
        lengths = {0x30: 3, 0x31: 6, 0x32: 11, 0x33: 18, 0x34: 22, 0x35: 22, 0x36: 22, 0x37: 22, 0x3D: 22}
        for mode, length in lengths.items():
            with self.subTest(mode=hex(mode)):
                link.send(bytes([0x12, 0x04, mode]))
                r = link.report()
                self.assertEqual((r[0], len(r)), (mode, length))

    def test_data_formats_2_and_3(self) -> None:
        link = self.link()
        link.connect()
        link.send(bytes([0x12, 0x04, 0x35]))
        link.write(0xA400FE, b"\x03")
        self.assertEqual(link.read(0xA400FE, 2)[2], b"\x03\x01")
        self.assertEqual(link.report()[6:14], bytes([128, 128, 128, 128, 0, 0, 0xFF, 0xFF]))
        link.write(0xA400FE, b"\x02")
        self.assertEqual(link.report()[6:15], bytes([128, 128, 128, 128, 0, 0, 0, 0xFF, 0xFF]))

    def test_encrypted_link(self) -> None:
        key = bytes(range(0x10, 0x20))
        link = self.link()
        data = link.connect(key)
        self.fw.set_key(0x55, key)  # the same tables under another handle, to read what the game reads
        self.assertEqual(self.fw.crypt(DECRYPT, 0x55, data, 0xFA), CLASSIC_ID)
        self.assertNotIn(b"\xaa", [w[6:7] for w in link.pro.received if w[0] == 0x16][1:])
        link.send(bytes([0x12, 0x04, 0x34]))
        r = link.report()
        self.assertEqual(self.fw.crypt(DECRYPT, 0x55, r[3:], 0)[:6], bytes.fromhex("a0201000ffff"))
        err, _, calibration = link.read(0xA40020, 16)
        self.assertEqual(self.fw.crypt(DECRYPT, 0x55, calibration, 0x20), CALIBRATION)

    def test_a_pro_that_encrypts_before_it_is_recognised(self) -> None:
        key = bytes(range(0x20, 0x30))
        self.fw.set_key(0x55, key)

        class Encrypting(Pro):
            def answer(pro, out: bytes) -> list[bytes]:
                replies = super().answer(out)
                for i, r in enumerate(replies):
                    if r[0] == 0x21 and r[4:6] == b"\x00\xfa":
                        replies[i] = r[:6] + self.fw.crypt(ENCRYPT, 0x55, r[6:12], 0xFA) + r[12:]
                return replies

            def data(pro) -> bytes:
                plain = super().data()
                return plain[:1] + self.fw.crypt(ENCRYPT, 0x55, plain[1:], 0)

        link = Link(self.fw, Encrypting())
        self.assertEqual(self.fw.crypt(DECRYPT, 0x55, link.connect(key), 0xFA), CLASSIC_ID)
        link.send(bytes([0x12, 0x04, 0x32]))
        self.assertEqual(self.fw.crypt(DECRYPT, 0x55, link.report()[3:], 0), bytes.fromhex("a0201000ffff0000"))

    def test_a_pro_that_refuses_the_calibration_read_is_answered_for_it(self) -> None:
        """The game reads the Wii Remote calibration before it asks what the extension is."""

        class NoEeprom(Pro):
            def answer(pro, out: bytes) -> list[bytes]:
                if out[0] == 0x17 and not out[1] & 4:
                    return [bytes([0x21, 0, 0, 0xF8]) + out[3:5] + bytes(16)]
                return super().answer(out)

        link = Link(self.fw, NoEeprom())
        err, address, data = link.read(0x16, 10, registers=False)
        self.assertEqual((err, address, data), (0, 0x16, bytes.fromhex("808080009a9a9a00" "00a3")))
        self.assertEqual(link.connect(), CLASSIC_ID)
        link = Link(self.fw, NoEeprom(), handle=0x0C)
        self.assertEqual(link.read(0x00, 0x2A, registers=False)[0], 8, "too long for one reply: left as it came")
        self.assertEqual(link.read(0x00, 0x2A, registers=False)[0], 0, "the retry is answered")
        self.assertEqual(link.connect(), CLASSIC_ID)

    def test_what_the_pro_lacks_is_answered_for_it(self) -> None:
        link = self.link()
        link.connect()
        for report, ack in ((bytes([0x13, 0x06]), 0x13), (bytes([0x1A, 0x06]), 0x1A), (bytes([0x19, 0x06]), 0x19),
                            (bytes([0x14, 0x06]), 0x14), (bytes([0x11, 0x12]), 0x11)):
            with self.subTest(report=report.hex()):
                self.assertEqual(link.send(report), [bytes([0x22, 0, 0, ack, 0])])
        self.assertEqual(link.write(0xB00030, b"\x08"), [bytes([0x22, 0, 0, 0x16, 0])])
        status = link.send(bytes([0x15, 0x00]))[0]
        self.assertEqual(status[3], 0x10 | 0x02 | 0x04 | 0x08)  # LED 1, extension, speaker, camera
        self.assertEqual(link.read(0xA600FA, 6)[:2], (7, 0x00FA))  # no motion plus
        self.assertEqual(link.read(0x0FCA, 0x2F0, registers=False)[0], 8)  # no Mii memory
        err, address, eeprom = link.read(0x16, 20, registers=False)
        self.assertEqual((err, address), (0, 0x16))
        for copy in (eeprom[:10], eeprom[10:]):
            self.assertEqual((sum(copy[:9]) + 0x55) & 0xFF, copy[9])
        self.assertTrue(all(w[1] & 4 for w in link.pro.received if w[0] in (0x16, 0x17)))

    def test_rumble_stays(self) -> None:
        link = self.link()
        link.connect()
        link.send(bytes([0x13, 0x05]))
        self.assertEqual(link.pro.received[-1], bytes([0x11, 0x11]))

    def test_the_game_gets_the_flushed_bytes(self) -> None:
        link = self.link()
        link.connect()
        link.send(bytes([0x12, 0x04, 0x37]))
        self.fw.flushed.clear()
        link.report()
        self.assertIn((BUFFER, 31), self.fw.flushed)

    def test_a_classic_controller_on_a_wii_remote_is_left_alone(self) -> None:
        link = Link(self.fw, Pro(CLASSIC_ID))
        self.assertEqual(link.connect(), CLASSIC_ID)
        for out in (bytes([0x12, 0x04, 0x37]), bytes([0x13, 0x06]), bytes.fromhex("170400a400200010")):
            self.assertEqual(self.fw.to_controller(0x0B, out), out)
        for report in (bytes([0x37]) + bytes(range(21)), bytes([0x20, 0, 0, 0x12, 0, 0, 0x50]), bytes([0x22, 0, 0, 0x16, 3])):
            self.assertEqual(self.fw.to_game(0x0B, report), report)

    def test_nothing_changes_while_the_gamepad_is_emulated(self) -> None:
        out = bytes([0x12, 0x04, 0x37])
        link = self.link()
        link.connect()
        self.assertEqual(self.fw.to_controller(0x0B, out, emulating=1), out)

    def test_a_truncated_report_is_passed_on_as_it_came(self) -> None:
        link = self.link()
        link.connect()
        link.send(bytes([0x12, 0x04, 0x37]))
        for report in (bytes([0x3D]) + bytes(8), bytes([0x21]) + bytes(20), bytes([0x20, 0, 0]), bytes([0x22, 0, 0])):
            with self.subTest(report=report.hex()):
                self.assertEqual(self.fw.to_game(0x0B, report), report)
        short = bytes([0x17, 0x00, 0x00])
        self.assertEqual(self.fw.to_controller(0x0B, short), short)

    def test_an_old_report_in_a_read_buffer_is_not_taken_for_a_new_one(self) -> None:
        link = self.link()
        link.connect()
        link.send(bytes([0x12, 0x04, 0x37]))
        stale = bytes([0x12, 0x04, 0x31])
        self.assertEqual(self.fw.to_controller(0x0B, stale, endpoint=0x82), stale)
        self.assertEqual(link.report()[0], 0x37)

    def test_a_reused_connection_handle_starts_clean(self) -> None:
        link = self.link()
        link.connect()
        self.fw.event(bytes([0x05, 0x04, 0x00, 0x0B, 0x00, 0x13]))  # disconnection complete
        report = bytes([0x20, 0, 0, 0x00, 0, 0, 0x50])
        self.assertEqual(self.fw.to_game(0x0B, report), report)
        link = self.link()
        link.connect()
        self.fw.event(bytes([0x03, 0x0B, 0x00, 0x0B, 0x00]) + bytes(8))  # connection complete
        self.assertEqual(self.fw.to_game(0x0B, report), report)

    def test_reconnections_do_not_push_out_a_connected_pro(self) -> None:
        link = self.link(handle=0x0B)
        link.connect()
        link.send(bytes([0x12, 0x04, 0x37]))
        for handle in range(0x20, 0x30):  # other controllers come and go, each time under a new handle
            self.fw.event(bytes([0x03, 0x0B, 0x00, handle, 0x00]) + bytes(8))
            Link(self.fw, Pro(CLASSIC_ID), handle=handle).connect()
            self.fw.event(bytes([0x05, 0x04, 0x00, handle, 0x00, 0x13]))
        self.assertEqual(link.report()[0], 0x37)

    def test_four_remotes_a_board_and_a_pro_all_keep_their_place(self) -> None:
        link = self.link(handle=0x0B)
        link.connect()
        link.send(bytes([0x12, 0x04, 0x37]))
        for handle in range(0x0C, 0x11):
            Link(self.fw, Pro(CLASSIC_ID), handle=handle).connect()
        self.assertEqual(link.report()[0], 0x37)

    def test_two_pros_and_a_wii_remote_at_once(self) -> None:
        a, b, c = self.link(handle=0x0B), self.link(handle=0x0C), Link(self.fw, Pro(CLASSIC_ID), handle=0x0D)
        for link in (a, b, c):
            link.connect()
        a.send(bytes([0x12, 0x04, 0x37]))
        b.send(bytes([0x12, 0x04, 0x32]))
        self.assertEqual((a.report()[0], b.report()[0]), (0x37, 0x32))
        report = bytes([0x37]) + bytes(range(21))
        self.assertEqual(self.fw.to_game(0x0D, report), report)


# the bit of each Pro button in bytes 8 and 9 of its report (pressed = 0), and of each Wii Remote button in bytes 1 and 2
PRO = {name: 1 << i for i, name in enumerate("up left zr x a y b zl - r plus home minus l down right".split()) if name != "-"}
WII = {"left": 0x0001, "right": 0x0002, "down": 0x0004, "up": 0x0008, "plus": 0x0010, "two": 0x0100, "one": 0x0200,
       "b": 0x0400, "a": 0x0800, "minus": 0x1000, "home": 0x8000}


@unittest.skipUnless(Uc and FW.is_file(), "needs unicorn and the r590 fw.img")
class SidewaysRemote(unittest.TestCase):
    """The patch for games that are played with the Wii Remote alone, held sideways."""

    def setUp(self) -> None:
        self.link = Link(Firmware(patched_firmware(REMOTE_PATCH)), Pro())
        self.assertEqual(self.link.handshake(), [(8, 0), (0, 56), (0, 56), (0, 42)])
        self.link.send(bytes([0x12, 0x00, 0x31]))  # buttons and accelerometer
        self.link.report()  # the resting position of the sticks

    def state(self, buttons: int = 0, sticks: tuple[int, int, int, int] = (0, 0, 0, 0)) -> tuple[int, tuple[int, ...]]:
        """What the game reads (Wii Remote buttons, accelerometer) while the Pro holds these buttons and stick offsets."""
        self.link.pro.buttons = 0xFFFF & ~buttons
        self.link.pro.sticks = [0x800 + d for d in sticks]  # LX, RX, LY, RY
        r = self.link.report()
        self.assertEqual((r[0], len(r)), (0x31, 6))
        return r[1] | r[2] << 8, tuple(r[3:6])

    def test_idle_is_a_remote_lying_flat_with_nothing_pressed(self) -> None:
        self.assertEqual(self.state(), (0, (0x80, 0x80, 0x9A)))

    def test_the_game_sees_no_extension(self) -> None:
        status = self.link.send(bytes([0x15, 0x00]))[0]
        self.assertEqual((status[0], status[3] & 0x02), (0x20, 0))
        self.assertEqual(self.link.read(0xA400FA, 6)[0], 7)

    def test_the_d_pad_is_turned_for_the_sideways_hold(self) -> None:
        for pro, wii in (("up", "right"), ("down", "left"), ("left", "up"), ("right", "down")):
            with self.subTest(pro):
                self.assertEqual(self.state(PRO[pro])[0], WII[wii])
        for sticks, wii in (((0, 0, 900, 0), "right"), ((0, 0, -900, 0), "left"), ((-900, 0, 0, 0), "up"),
                            ((900, 0, 0, 0), "down")):
            with self.subTest(left_stick=wii):
                self.assertEqual(self.state(sticks=sticks)[0], WII[wii])

    def test_the_buttons(self) -> None:
        for pro, wii in (("a", "two"), ("b", "one"), ("zr", "a"), ("zl", "b"), ("x", "b"), ("l", "b"),
                         ("plus", "plus"), ("minus", "minus"), ("home", "home")):
            with self.subTest(pro):
                self.assertEqual(self.state(PRO[pro])[0], WII[wii])
        self.assertEqual(self.state(PRO["a"] | PRO["b"] | PRO["up"])[0], WII["two"] | WII["one"] | WII["right"])

    def held(self, buttons: int, reports: int = 200) -> list[tuple[int, int, int]]:
        """The accelerometer readings of consecutive reports while these buttons are held."""
        return [self.state(buttons)[1] for _ in range(reports)]

    def test_y_and_r_shake_as_the_game_detects_it_and_the_triggers_do_not(self) -> None:
        for name in ("y", "r"):
            seen = self.held(PRO[name])
            for hz in (60, 100, 150, 200):  # however often the Pro reports
                with self.subTest(name, hz=hz):
                    self.assertGreaterEqual(game_shakes(seen, hz), 3 * len(seen) // hz)
        for name in ("zl", "zr"):
            self.assertEqual(game_shakes(self.held(PRO[name]), 100), 0, name)
        self.assertEqual(game_shakes(self.held(0), 100), 0)
        self.assertEqual(self.state()[1], (0x80, 0x80, 0x9A))

    def test_the_right_stick_tilts_without_changing_the_pull_of_gravity(self) -> None:
        self.assertEqual(self.state(sticks=(0, 1100, 0, 0))[1], (0x80, 0x99, 0x87))  # y is the long axis, held sideways
        self.assertEqual(self.state(sticks=(0, -1100, 0, 0))[1], (0x80, 0x67, 0x87))
        self.assertEqual(self.state(sticks=(0, 0, 0, 1100))[1], (0x67, 0x80, 0x87))
        for rx, ry in ((0, 0), (550, 0), (0, -550), (778, 778), (-778, 300), (1100, 0), (1500, 1500)):
            with self.subTest(rx=rx, ry=ry):
                g = [(v - 0x80) / 26 for v in self.state(sticks=(0, rx, 0, ry))[1]]
                self.assertAlmostEqual(sum(v * v for v in g) ** 0.5, 1.0 if rx != 1500 else 1.41, delta=0.07)

    def test_the_pro_is_asked_to_report_all_the_time(self) -> None:
        self.link.send(bytes([0x12, 0x00, 0x31]))
        self.assertEqual(self.link.pro.received[-1], bytes([0x12, 0x04, 0x3D]))

    def test_the_other_reports_keep_the_buttons_held(self) -> None:
        self.state(PRO["b"])
        status = self.link.send(bytes([0x15, 0x00]))[0]
        ack = self.link.send(bytes([0x11, 0x12]))[0]
        for r in (status, ack):
            self.assertEqual(r[1] | r[2] << 8, WII["one"])

    def test_tilting_opens_the_remote_controlled_door(self) -> None:
        """d_a_remo_door.cpp opens it at 0x2000 (45 degrees) and closes it again at 0x1000."""
        self.assertEqual(tilt_angle(self.state()[1]), 0)
        self.assertGreaterEqual(tilt_angle(self.state(sticks=(0, -1100, 0, 0))[1]), 0x2000)
        self.assertLessEqual(tilt_angle(self.state(sticks=(0, 1100, 0, 0))[1]), -0x2000)
        self.assertTrue(0x1000 < tilt_angle(self.state(sticks=(0, -800, 0, 0))[1]) < 0x4000)

    def test_the_pointer_shows_only_while_the_right_stick_is_pushed(self) -> None:
        for command in (0x13, 0x1A):
            self.link.send(bytes([command, 0x06]))
        self.link.send(bytes([0x12, 0x00, 0x33]))
        self.assertEqual(self.link.report()[6:18], b"\xff" * 12, "a resting stick is a remote held sideways, not aimed")
        self.link.pro.sticks = [0x800, 0x800, 0x800, 0x800 + 500]
        self.assertEqual(extended_dots(self.link.report()[6:18]), [(445, 156), (579, 156)])

    def test_the_right_stick_click_is_a(self) -> None:
        self.link.pro.clicks = 0xC3 & ~1
        r = self.link.report()
        self.assertEqual(r[1] | r[2] << 8, WII["a"])

    def test_the_right_stick_also_aims_once_the_game_switches_the_camera_on(self) -> None:
        self.link.send(bytes([0x12, 0x00, 0x33]))
        self.assertEqual(self.link.report()[6:18], b"\xff" * 12)
        for command in (0x13, 0x1A):
            self.link.send(bytes([command, 0x06]))
        self.link.pro.sticks = [0x800, 0x800 + 1100, 0x800, 0x800]
        r = self.link.report()
        self.assertEqual(extended_dots(r[6:18]), [(170, 281), (304, 281)])
        self.assertEqual(r[3:6], bytes([0x80, 0x99, 0x87]), "the stick keeps tilting")

    def test_every_report_mode_keeps_its_length(self) -> None:
        for mode, length in {0x30: 3, 0x31: 6, 0x32: 11, 0x33: 18, 0x34: 22, 0x35: 22, 0x36: 22, 0x37: 22, 0x3D: 22}.items():
            with self.subTest(mode=hex(mode)):
                self.link.send(bytes([0x12, 0x00, mode]))
                r = self.link.report()
                self.assertEqual((r[0], len(r)), (mode, length))


def kpad(reading: tuple[int, int, int], one_g: int = 26) -> tuple[float, float, float]:
    """A raw accelerometer reading as the SDK hands it to a game, in g: its x, y and z are the remote's -x, -z and y."""
    x, y, z = ((v - 0x80) / one_g for v in reading)
    return -x, -z, y


def tilt_angle(reading: tuple[int, int, int]) -> int:
    """The angle New Super Mario Bros. Wii takes from a steady reading (65536 to a turn): 16384 times KPAD's acc_vertical.y."""
    x, y, z = kpad(reading)
    return int(16384 * -z / (x * x + y * y + z * z) ** 0.5)


def game_shakes(accel: list[tuple[int, int, int]], report_hz: int) -> int:
    """How often New Super Mario Bros. Wii would see a shake in these accelerometer readings arriving at report_hz.

    A port of the routine at 0x800B62A0 of its main.dol (PAL): sixty times a second it compares the newest reading with the one
    of the frame before; four frames with the y axis moving at least 0.28 g, before three that do not, are a shake, after which
    it looks away for five frames.
    """
    shakes = cool = moving = still = 0
    before = None
    for frame in range(len(accel) * 60 // report_hz):
        g = kpad(accel[frame * report_hz // 60])
        dx, dy, dz = (abs(a - b) for a, b in zip(g, before or g))
        before = g
        if cool:
            cool -= 1
        elif dy < 0.28:
            if moving:
                still += 1
                if still >= 3:
                    moving = still = 0
        else:
            moving += 1
            if moving >= 4 and (dz <= dy or dz <= dx):
                shakes, cool, moving = shakes + 1, 5, 0
    return shakes


def cursor(dots: list[tuple[int, int]]) -> tuple[float, float]:
    """Where the SDK puts the cursor for two dots of a level remote, right and up positive: WPAD turns the y of the wire into
    767 - y, then KPAD (calc_dpd_variable, aiming mode, sensor bar at the bottom as the SYSCONF of the console says) takes the
    middle of the dots from 0.2 of the picture height down, scaled by 1.25 / 0.55. A first version left out the turn of y and a
    console showed the cursor going down when the stick went up, and below the middle at rest."""
    x, y = (sum(axis) / 2 for axis in zip(*dots))
    scale = 1.25 / 0.55
    return -(x * 2 / 1024 - 1023 / 1024) * scale, (y_kpad(y) * 2 / 1024 - 767 / 1024 - 0.2) * scale


def y_kpad(wire_y: float) -> float:
    """The y KPAD gets for the y of the wire (WPADHIDParser.c, __parse_dpd_data)."""
    return 767 - wire_y


def galaxy_spins(accel: list[tuple[int, int, int]], report_hz: int, one_g: int = 26) -> list[int]:
    """The frames on which Super Mario Galaxy sees a swing, for these readings arriving at report_hz.

    A port of WPadHVSwing::update (Petari): it keeps every reading, and sixty times a second compares the newest with the one
    20 readings back (1 g apart latches a swing) and follows the y axis over the last 15.
    """
    history: list[tuple[float, float, float]] = []
    latched = turning = False
    below = latched_frames = still = held = 0
    spins = []
    for frame in range(1, len(accel) * 60 // report_hz + 1):
        history += [kpad(v, one_g) for v in accel[len(history):frame * report_hz // 60]]
        if len(history) > 20:
            swing = sum((a - b) ** 2 for a, b in zip(history[-1], history[-21])) ** 0.5 >= 1.0
            below = 0 if swing else below + 1
            latched = below <= 6 if latched else swing
            latched_frames = latched_frames + 1 if latched else 0
        rise = peak = 0.0
        for i in range(1, 15 if len(history) >= 15 else 1):
            rise += history[-i][2] - history[-i - 1][2]  # its y is the SDK's z
            peak = max(peak, rise)
        moving = peak > 0.4
        still = 0 if moving else still + 1
        turning = still <= 8 if turning else moving
        held = held + 1 if turning else 0
        if latched_frames == 1 or (held >= 30 and (held - 30) % 15 == 0 and still < 15):
            spins.append(frame)
    return spins


def basic_dots(ir: bytes) -> list[tuple[int, int]]:
    """The two dots of a 10 byte infrared report."""
    hi = ir[2]
    return [(ir[0] | (hi >> 4 & 3) << 8, ir[1] | (hi >> 6) << 8), (ir[3] | (hi & 3) << 8, ir[4] | (hi >> 2 & 3) << 8)]


def extended_dots(ir: bytes) -> list[tuple[int, int]]:
    """The first two dots of a 12 byte infrared report."""
    return [(ir[i] | (ir[i + 2] >> 4 & 3) << 8, ir[i + 1] | (ir[i + 2] >> 6) << 8) for i in (0, 3)]


@unittest.skipUnless(Uc and FW.is_file(), "needs unicorn and the r590 fw.img")
class OtherM(unittest.TestCase):
    """Metroid: Other M: the remote is held sideways, pointed at the screen (first person) and turned upright (Concentration)."""

    def setUp(self) -> None:
        self.link = Link(Firmware(patched_firmware(OTHERM_PATCH)), Pro())
        self.link.handshake()
        self.link.send(bytes([0x12, 0x00, 0x31]))
        self.link.report()

    def state(self, buttons: int = 0, sticks: tuple[int, int, int, int] = (0, 0, 0, 0)) -> tuple[int, tuple[int, ...]]:
        self.link.pro.buttons = 0xFFFF & ~buttons
        self.link.pro.sticks = [0x800 + d for d in sticks]
        r = self.link.report()
        return r[1] | r[2] << 8, tuple(r[3:6])

    def test_the_remote_is_level_whatever_the_right_stick_does(self) -> None:
        """Pointing is not tilting: the right stick leaned the remote in the sideways patch, and a remote leaned upright is not
        aimed at the screen for this game."""
        self.assertEqual(self.state()[1], (0x80, 0x80, 0x9A))
        for sticks in ((0, 1100, 0, 0), (0, -1100, 0, 0), (0, 0, 0, 1100), (0, 0, 0, -1100)):
            self.assertEqual(self.state(sticks=sticks)[1], (0x80, 0x80, 0x9A), sticks)

    def test_y_turns_the_remote_upright_pointer_end_up_and_back(self) -> None:
        """The game's "held vertically" wants the long axis to read -1 g with the face axis near 0 (the pointer end up)."""
        buttons, acc = self.state(PRO["y"])
        self.assertEqual((buttons, acc), (0, (0x80, 0x80 - 26, 0x80)))
        self.assertEqual({self.state(PRO["y"])[1] for _ in range(20)}, {(0x80, 0x80 - 26, 0x80)}, "and it is not a shake")
        self.assertEqual(self.state()[1], (0x80, 0x80, 0x9A), "let go, it is level again")

    def test_r_still_shakes(self) -> None:
        seen = {self.state(PRO["r"])[1] for _ in range(20)}
        self.assertGreater(len(seen), 4)

    def test_the_pointer_shows_while_aiming_and_goes_when_the_remote_is_upright(self) -> None:
        for command in (0x13, 0x1A):
            self.link.send(bytes([command, 0x06]))
        self.link.send(bytes([0x12, 0x00, 0x33]))
        self.assertEqual(self.link.report()[6:18], b"\xff" * 12, "a resting stick: held sideways, not aimed")
        self.link.pro.sticks = [0x800, 0x800, 0x800, 0x800 + 500]
        self.assertEqual(extended_dots(self.link.report()[6:18]), [(445, 156), (579, 156)])
        self.link.pro.buttons = 0xFFFF & ~PRO["y"]
        self.assertEqual(self.link.report()[6:18], b"\xff" * 12, "turned upright it cannot see the sensor bar")
        self.link.pro.buttons = 0xFFFF
        self.assertEqual(extended_dots(self.link.report()[6:18]), [(445, 156), (579, 156)], "and it sees it again")

    def test_the_d_pad_is_turned_as_for_a_sideways_hold(self) -> None:
        for pro, wii in (("up", "right"), ("down", "left"), ("left", "up"), ("right", "down")):
            with self.subTest(pro):
                self.assertEqual(self.state(PRO[pro])[0], WII[wii])


@unittest.skipUnless(Uc and FW.is_file(), "needs unicorn and the r590 fw.img")
class RemoteAndNunchuk(unittest.TestCase):
    """The patch for games that are played with the Wii Remote and the Nunchuk."""

    def setUp(self) -> None:
        self.fw = Firmware(patched_firmware(NUNCHUK_PATCH))
        self.link = Link(self.fw, Pro())
        self.assertEqual(self.link.handshake(), [(8, 0), (0, 56), (0, 56), (0, 42)])
        self.identification = self.link.connect()
        self.link.send(bytes([0x12, 0x00, 0x37]))  # buttons, accelerometer, pointer and extension
        self.link.report()  # the resting position of the sticks

    def state(self, buttons: int = 0, sticks: tuple[int, int, int, int] = (0, 0, 0, 0), clicks: int = 0) -> bytes:
        """The 0x37 report the game reads while the Pro holds these buttons, stick offsets and stick clicks."""
        self.link.pro.buttons = 0xFFFF & ~buttons
        self.link.pro.clicks = 0xC3 & ~clicks
        self.link.pro.sticks = [0x800 + d for d in sticks]  # LX, RX, LY, RY
        r = self.link.report()
        self.assertEqual((r[0], len(r)), (0x37, 22))
        return r

    def test_the_game_finds_a_nunchuk_with_its_calibration(self) -> None:
        self.assertEqual(self.identification, NUNCHUK_ID)
        self.assertEqual(self.link.send(bytes([0x15, 0x00]))[0][3] & 0x02, 0x02)
        err, _, data = self.link.read(0xA40020, 32)
        self.assertEqual((err, data[:16]), (0, data[16:]))
        self.assertEqual(data[14], sum(data[:14]) + 0x55 & 0xFF)
        self.assertEqual(data[15], data[14] + 0x55 & 0xFF)
        self.assertEqual((data[4], data[8], data[9], data[10]), (0xB3, 0xE0, 0x20, 0x80))

    def test_idle(self) -> None:
        r = self.state()
        self.assertEqual(r[1:6].hex(), "000080809a")
        self.assertEqual(r[6:16], b"\xff" * 10, "no dot while the game has not switched the camera on")
        self.assertEqual(r[16:22].hex(), "80808080b303")

    def test_the_left_stick_is_the_nunchuk_stick(self) -> None:
        self.assertEqual(tuple(self.state(sticks=(1100, 0, -1100, 0))[16:18]), (231, 24))

    def test_the_buttons(self) -> None:
        for pro, wii in (("a", "a"), ("b", "b"), ("zl", "b"), ("zr", "a"), ("l", "one"), ("plus", "plus"),
                         ("minus", "minus"), ("home", "home"), ("up", "up"), ("down", "down"), ("left", "left"),
                         ("right", "right")):
            with self.subTest(pro):
                r = self.state(PRO[pro])
                self.assertEqual((r[1] | r[2] << 8, r[21]), (WII[wii], 0x03))
        for name, c5 in (("r", 0x02), ("x", 0x01)):  # Z and C of the Nunchuk, pressed = 0
            with self.subTest(name):
                r = self.state(PRO[name])
                self.assertEqual((r[1] | r[2] << 8, r[21]), (0, c5))
        self.assertEqual(self.state(clicks=1)[1] | self.state(clicks=1)[2] << 8, WII["two"], "the right stick click is 2")
        self.assertEqual(self.state(clicks=2)[1:3], b"\x00\x00", "the left stick click holds the remote upright, no button")
        self.assertEqual(self.state(PRO["y"])[1:3], b"\x00\x00", "Y only shakes")
        self.assertEqual(self.state(PRO["x"])[1:3], b"\x00\x00", "X is only the C of the Nunchuk")

    def test_y_shakes_both_remote_and_nunchuk(self) -> None:
        reports = [self.state(PRO["y"]) for _ in range(120)]
        for start in (3, 18):  # the accelerometer of the remote, then of the Nunchuk
            self.assertGreaterEqual(game_shakes([tuple(r[start:start + 3]) for r in reports], 100), 3)

    def test_y_spins_in_super_mario_galaxy(self) -> None:
        """With the remote or the Nunchuk (1 g is 51 counts there), at once and again while the button stays down."""
        reports = [self.state(PRO["y"]) for _ in range(500)]
        for start, one_g in ((3, 26), (18, 51)):
            readings = [tuple(r[start:start + 3]) for r in reports]
            for hz in (60, 100, 150, 200):
                with self.subTest(start=start, hz=hz):
                    spins = galaxy_spins(readings, hz, one_g)
                    self.assertTrue(spins and spins[0] <= 30, spins[:3])
                    self.assertGreaterEqual(len(spins), 2)
        idle = [tuple(self.state()[3:6]) for _ in range(200)]
        self.assertEqual(galaxy_spins(idle, 100), [])

    def test_the_right_stick_tilts_only_while_the_left_click_is_held(self) -> None:
        for sticks in ((0, 1100, 0, 0), (0, 0, 0, 1100), (0, -1100, 0, -1100)):
            self.assertEqual(self.state(sticks=sticks)[3:6], bytes([0x80, 0x80, 0x9A]), "the pointer does not tilt the remote")
        r = self.state(clicks=2)
        self.assertEqual((r[1] | r[2] << 8, r[3:6]), (0, bytes([0x80, 0x80, 0x9A])), "still flat, the click presses no button")
        self.assertEqual(self.state(sticks=(0, 1100, 0, 0), clicks=2)[3:6], bytes([0x67, 0x80, 0x87]))  # roll on x, lying flat
        self.assertEqual(self.state(sticks=(0, 0, 0, 1100), clicks=2)[3:6], bytes([0x80, 0x67, 0x87]))  # pitch on y

    def test_moving_the_pointer_fast_is_no_swing_for_super_mario_galaxy(self) -> None:
        for hz in (60, 100, 200):
            reports = [self.state(sticks=(0, 1100 * (-1) ** (i // 3), 0, 1100 * (-1) ** (i // 5))) for i in range(600)]
            with self.subTest(hz=hz):
                self.assertEqual(galaxy_spins([tuple(r[3:6]) for r in reports], hz), [])

    def test_the_right_stick_aims(self) -> None:
        for command in (0x13, 0x1A):
            self.link.send(bytes([command, 0x06]))
        rest = basic_dots(self.state()[6:16])
        self.assertEqual(rest, [(445, 281), (579, 281)])
        self.assertAlmostEqual(cursor(rest)[1], 0, delta=0.01)
        self.assertAlmostEqual(cursor(rest)[0], 0, delta=0.01)
        right = basic_dots(self.state(sticks=(0, 1100, 0, 0))[6:16])
        self.assertEqual(right, [(170, 281), (304, 281)], "aiming right makes the camera's x smaller")
        up = basic_dots(self.state(sticks=(0, 0, 0, 1100))[6:16])
        self.assertEqual(up, [(445, 6), (579, 6)])
        self.assertGreater(cursor(right)[0], 0.5)
        self.assertGreater(cursor(up)[1], 0.5, "the cursor goes up: the camera's y gets smaller")
        self.assertLess(cursor(basic_dots(self.state(sticks=(0, -1100, 0, -1100))[6:16]))[1], -0.5)
        far = basic_dots(self.state(sticks=(0, -2000, 0, -2000))[6:16])
        self.assertEqual(far, [(720, 556), (854, 556)], "clamped inside the picture")
        self.link.send(bytes([0x12, 0x00, 0x33]))
        self.link.pro.sticks = [0x800] * 4
        r = self.link.report()
        self.assertEqual((r[0], len(r), extended_dots(r[6:18]), r[18:]), (0x33, 18, [(445, 281), (579, 281)], b""))
        self.assertEqual(r[12:18], b"\xff" * 6)

    def test_an_encrypted_link(self) -> None:
        key = bytes(range(0x30, 0x40))
        link = Link(Firmware(patched_firmware(NUNCHUK_PATCH)), Pro())
        link.handshake()
        data = link.connect(key)
        link.fw.set_key(0x55, key)
        self.assertEqual(link.fw.crypt(DECRYPT, 0x55, data, 0xFA), NUNCHUK_ID)
        link.send(bytes([0x12, 0x00, 0x32]))
        r = link.report()
        self.assertEqual(link.fw.crypt(DECRYPT, 0x55, r[3:], 0)[:6].hex(), "80808080b303")


@unittest.skipUnless(Uc and FW.is_file(), "needs unicorn and the r590 fw.img")
class PointedRemote(unittest.TestCase):
    """The patch for games played with the Wii Remote alone, pointed at the screen."""

    def setUp(self) -> None:
        self.link = Link(Firmware(patched_firmware(UPRIGHT_PATCH)), Pro())
        self.assertEqual(self.link.handshake(), [(8, 0), (0, 56), (0, 56), (0, 42)])
        self.link.send(bytes([0x12, 0x00, 0x33]))
        self.link.report()

    def read(self, buttons: int = 0, sticks: tuple[int, int, int, int] = (0, 0, 0, 0)) -> bytes:
        self.link.pro.buttons = 0xFFFF & ~buttons
        self.link.pro.sticks = [0x800 + d for d in sticks]
        return self.link.report()

    def test_no_extension_and_the_d_pad_as_it_is(self) -> None:
        self.assertEqual(self.link.send(bytes([0x15, 0x00]))[0][3] & 0x02, 0)
        self.assertEqual(self.link.read(0xA400FA, 6)[0], 7)
        for pro, wii in (("up", "up"), ("left", "left"), ("a", "a"), ("b", "b"), ("zl", "b"), ("l", "one"), ("zr", "a"),
                         ("plus", "plus")):
            with self.subTest(pro):
                r = self.read(PRO[pro])
                self.assertEqual(r[1] | r[2] << 8, WII[wii])

    def test_the_pointer_is_on_the_screen_at_rest_and_follows_the_stick(self) -> None:
        for command in (0x13, 0x1A):
            self.link.send(bytes([command, 0x06]))
        self.assertEqual(extended_dots(self.read()[6:18]), [(445, 281), (579, 281)])
        self.assertGreater(cursor(extended_dots(self.read(sticks=(0, 1100, 0, 0))[6:18]))[0], 0.5)
        self.assertGreater(cursor(extended_dots(self.read(sticks=(0, 0, 0, 1100))[6:18]))[1], 0.5)


@unittest.skipUnless(Uc and FW.is_file(), "needs unicorn and the r590 fw.img")
class NunchukWithoutAiming(unittest.TestCase):
    """The Nunchuk patch for a game that does not turn on the aiming mode of KPAD: the middle of the screen is the camera's."""

    def test_the_pointer_rests_in_the_middle_of_the_camera_and_aims_up_with_a_smaller_y(self) -> None:
        link = Link(Firmware(patched_firmware(NOAIM_PATCH)), Pro())
        link.handshake()
        link.connect()
        link.send(bytes([0x12, 0x00, 0x37]))
        for command in (0x13, 0x1A):
            link.send(bytes([command, 0x06]))
        link.report()
        link.pro.sticks = [0x800] * 4
        self.assertEqual(basic_dots(link.report()[6:16]), [(445, 384), (579, 384)])
        link.pro.sticks = [0x800, 0x800, 0x800, 0x800 + 1100]
        self.assertEqual(basic_dots(link.report()[6:16]), [(445, 109), (579, 109)])
        link.pro.buttons = 0xFFFF & ~PRO["a"]
        self.assertEqual(link.report()[1:3], b"\x00\x08", "the buttons are those of the Nunchuk patch")


@unittest.skipUnless(Uc and FW.is_file(), "needs unicorn and the r590 fw.img")
class MotionPlus(unittest.TestCase):
    """The patch for a game that needs a Wii MotionPlus (Skyward Sword): a Nunchuk, and gyroscopes that follow the right stick."""

    def setUp(self) -> None:
        self.link = Link(Firmware(patched_firmware(MOTIONPLUS_PATCH)), Pro())
        self.assertEqual(self.link.handshake(), [(8, 0), (0, 56), (0, 56), (0, 42)])
        self.assertEqual(self.link.connect(), NUNCHUK_ID, "the Nunchuk is passed through while the MotionPlus is off")
        self.link.send(bytes([0x12, 0x00, 0x37]))
        self.link.report()  # the resting position of the sticks

    def state(self, sticks: tuple[int, int, int, int] = (0, 0, 0, 0), buttons: int = 0) -> bytes:
        self.link.pro.buttons = 0xFFFF & ~buttons
        self.link.pro.sticks = [0x800 + d for d in sticks]
        return self.link.report()

    def activate(self, mode: int = 5) -> list[bytes]:
        """What a game does, then the reports until the extension is back; returns the two status reports."""
        self.link.write(0xA600F0, b"\x55")
        self.link.write(0xA600FE, bytes([mode]))
        status = []
        for _ in range(30):
            r = self.state()
            if r[0] == 0x20:
                status.append(r)
            if len(status) == 2:
                break
        return status

    def ext(self, report: bytes) -> bytes:
        self.assertEqual((report[0], len(report)), (0x37, 22))
        return report[16:22]

    def test_it_is_found_before_it_is_turned_on(self) -> None:
        self.assertEqual(self.link.read(0xA600FA, 6)[2], bytes.fromhex("0000a6200005"))
        calibration = self.link.read(0xA60020, 32)[2]
        self.assertEqual(calibration, gen_mp.calibration())
        crc = zlib.crc32(calibration[:14] + calibration[16:30])
        self.assertEqual((calibration[14:16], calibration[30:32]), (struct.pack(">H", crc >> 16), struct.pack(">H", crc & 0xFFFF)))
        self.assertEqual(self.link.read(0xA400FA, 6)[2], NUNCHUK_ID, "the Nunchuk answers through it")

    def test_it_drops_out_and_comes_back_when_it_is_turned_on(self) -> None:
        first, second = self.activate()
        self.assertEqual((first[0], first[3] & 0x02, second[0], second[3] & 0x02), (0x20, 0, 0x20, 0x02))
        self.assertEqual(len(first), 7)
        self.assertEqual(self.link.read(0xA400FA, 6)[2], bytes.fromhex("0000a4200505"))
        self.assertEqual(self.link.read(0xA600FA, 6)[0], 7, "it no longer answers at 0xA6")
        self.activate  # noqa: B018 (the game can turn it off again)
        self.link.write(0xA400F0, b"\x55")
        status = [self.state() for _ in range(12)]
        self.assertEqual([r[0] for r in status].count(0x20), 2)
        self.assertEqual(self.link.read(0xA600FA, 6)[2], bytes.fromhex("0000a6200005"))
        self.assertEqual(self.link.read(0xA400FA, 6)[2], NUNCHUK_ID)

    def test_an_encrypted_nunchuk_does_not_hide_it(self) -> None:
        """The SDK gives the Nunchuk a key first; the MotionPlus, before and after it is on, answers plain."""
        key = bytes(range(0x30, 0x40))
        link = Link(Firmware(patched_firmware(MOTIONPLUS_PATCH)), Pro())
        link.handshake()
        link.connect(key)
        link.send(bytes([0x12, 0x00, 0x37]))
        link.report()
        self.assertEqual(link.read(0xA600FA, 6)[2], bytes.fromhex("0000a6200005"))
        self.assertEqual(link.read(0xA600FE, 2)[2], b"\x00\x05", "what the SDK reads to find it")
        self.assertEqual(link.read(0xA60020, 32)[2], gen_mp.calibration())
        link.write(0xA600F0, b"\x55")
        link.write(0xA600FE, b"\x05")
        status = [r for r in (link.report() for _ in range(30)) if r[0] == 0x20]
        self.assertEqual(len(status), 2)
        self.assertEqual(link.read(0xA400F0, 16)[2][14:], b"\x05\x05", "plain, mode and type")
        r = link.report()
        self.assertEqual((r[0], bool(r[21] & 2) or bool(r[20] & 1)), (0x37, True), "the frames are plain too")
        self.assertEqual(sorted({link.report()[21] & 2 for _ in range(6)}), [0, 2], "gyroscope and Nunchuk frames alternate")

    def test_the_game_can_check_it_with_the_challenge(self) -> None:
        self.activate()
        n, v = gen_mp.CERT_N, gen_mp.SQRT_V ** 2 % gen_mp.CERT_N
        self.assertEqual(self.link.read(0xA400F7, 1)[2], b"\x02", "preparing x")
        for _ in range(40):
            self.state()
        self.assertEqual(self.link.read(0xA400F7, 1)[2], b"\x0e", "x is ready")
        x = int.from_bytes(self.link.read(0xA40050, 64)[2], "little")
        for kind in (0, 1):
            self.link.write(0xA400F1, bytes([kind]))
            self.assertEqual(self.link.read(0xA400F7, 1)[2], b"\x14", "preparing y")
            for _ in range(40):
                self.state()
            self.assertEqual(self.link.read(0xA400F7, 1)[2], b"\x1a", "y is ready")
            y = int.from_bytes(self.link.read(0xA40050, 64)[2], "little")
            self.assertEqual(y * y % n, x if kind == 0 else x * v % n, f"y{kind}")

    def test_it_sends_the_gyroscopes_and_the_nunchuk_in_turn(self) -> None:
        self.activate(5)
        frames = [self.ext(self.state()) for _ in range(6)]
        is_mp = [bool(f[5] & 2) for f in frames]
        self.assertIn(is_mp, ([True, False] * 3, [False, True] * 3))
        for f in frames:
            self.assertEqual(f[4] & 1, 1, "the extension is connected")
            if f[5] & 2:
                self.assertEqual((f[0], f[1], f[2], f[3] & 0xFC, f[4] & 0xFC, f[5] & 0xFC), (0, 0, 0, 0x80, 0x80, 0x80), "still")
            else:  # the Nunchuk, its stick in the middle and no button: C and Z are bits 3 and 2 of byte 5, active low
                self.assertEqual((f[0], f[1], f[5] & 0x0C), (0x80, 0x80, 0x0C))
        self.assertEqual(self.link.read(0xA40040, 16)[2], CALIBRATION_NUNCHUK, "its calibration is still there")

    def test_the_nunchuk_buttons_and_stick_pass_through(self) -> None:
        self.activate(5)
        for buttons, bits in ((PRO["r"], 0x08), (PRO["x"], 0x04), (PRO["r"] | PRO["x"], 0x00), (0, 0x0C)):
            self.link.pro.sticks = [0x800 + 1100, 0x800, 0x800 - 1100, 0x800]
            frames = [self.ext(self.state((1100, 0, -1100, 0), buttons)) for _ in range(4)]
            nunchuk = next(f for f in frames if not f[5] & 2)
            self.assertEqual((nunchuk[0], nunchuk[1], nunchuk[5] & 0x0C), (231, 24, bits), buttons)

    def test_without_passthrough_every_report_is_the_gyroscopes(self) -> None:
        self.activate(4)
        self.assertEqual(self.link.read(0xA400FA, 6)[2], bytes.fromhex("0000a4200405"))
        self.assertTrue(all(self.ext(self.state())[5] & 2 for _ in range(6)))

    def sweep(self, sticks: tuple[int, int, int, int], reports: int) -> list[tuple[int, int, int, int]]:
        """Reports in the gyroscope mode with the camera on: (yaw, pitch, x of the first dot, y of the first dot) of each."""
        out = []
        for _ in range(reports):
            r = self.state(sticks)
            f = self.ext(r)
            dots = basic_dots(r[6:16])
            out.append((f[0] | (f[3] >> 2) << 8, f[2] | (f[5] >> 2) << 8, dots[0][0], dots[0][1]))
        return out

    def start(self) -> None:
        self.activate(4)
        for command in (0x13, 0x1A):
            self.link.send(bytes([command, 0x06]))
        self.sweep((0, 0, 0, 0), 3)

    NO_DOTS = 1023  # what a basic report with no dot decodes to

    def test_the_gyroscopes_agree_with_the_dots_and_go_on_where_the_dots_end(self) -> None:
        """Inside the frame of the SDK the gyroscopes integrate to the camera; beyond it they go on alone, as far as the stick."""
        self.start()
        turned = 0.0
        for yaw, _, x, _ in self.sweep((0, 600, 0, 0), 60) + self.sweep((0, 0, 0, 0), 100):
            turned += (0x2000 - yaw) / 32  # pixels the remote has turned to the right, from the gyroscope
            self.assertAlmostEqual(turned, 445 - x, delta=1.5, msg="the dots are where the gyroscope says")
        self.assertEqual(turned, 0, "and everything comes back")
        out = self.sweep((0, 1100, 0, 0), 80)
        self.assertEqual(out[-1][2], self.NO_DOTS, "all the way to the right there is no dot: the SDK would drop it")
        turned = sum((0x2000 - yaw) / 32 for yaw, *_ in out)
        self.assertAlmostEqual(turned, 600, delta=2, msg="but the gyroscopes went on, to 25 degrees")
        self.assertTrue(all(yaw < 0x2000 for yaw, *_ in out[:5]), "turning right lowers the yaw reading")
        back = self.sweep((0, 0, 0, 0), 120)
        self.assertEqual(back[-1][2], 445, "and back in the middle")
        self.assertLess(max(abs(yaw - 0x2000) for yaw, *_ in back) * 3, max(abs(yaw - 0x2000) for yaw, *_ in out),
                        "coming back is slower than going out")

    def test_the_pitch_gyroscope_and_gravity_agree_on_the_direction(self) -> None:
        """KMPLS turns a pitch reading above its zero into the same turn as an accelerometer long axis (KPAD's z) that reads more
        (its revision to gravity makes the pitch follow the accelerometer, so the two must not fight, as they did: a pointer that
        did not go up, shook, then went up slowly and came back slowly). The pointer goes up when the long axis reads less."""
        for stick, up in (((0, 0, 0, 300), True), ((0, 0, 0, -300), False)):
            self.start()
            moved = self.sweep(stick, 60)
            pitch = sum(p - 0x2000 for _, p, _, _ in moved)
            long_axis = self.state(stick)[4] - 0x80
            self.assertEqual(moved[-1][3] < 281, up, "the dots say which way the pointer goes")
            self.assertEqual(pitch > 0, long_axis > 0, "gyroscope and gravity turn it the same way")
            self.assertEqual(long_axis < 0, up, "up reads less on the long axis")
            self.sweep((0, 0, 0, 0), 200)

    def test_up_is_a_pitch_up_that_gravity_sees_by_the_same_angle(self) -> None:
        self.start()
        self.sweep((0, 0, 0, 300), 80)
        seen = [self.state((0, 0, 0, 300)) for _ in range(8)]
        self.assertEqual({r[3:6] for r in seen}, {bytes([0x80, 0x7D, 0x99])}, "159 pixels are 6.8 degrees, 3 counts of gravity")
        self.assertEqual(basic_dots(seen[0][6:16])[0][1], 281 - 159, "and the pointer goes up")
        back = [self.state() for _ in range(30)]
        self.assertEqual(basic_dots(back[-1][6:16])[0][1], 281, "and it comes back to the middle as fast as it went, in 30 reports")
        self.sweep((0, 0, 0, 300), 80)
        self.sweep((0, 0, 0, 1100), 80)
        seen = [self.state((0, 0, 0, 1100)) for _ in range(8)]
        self.assertEqual({r[3] for r in seen}, {0x80}, "the long axis reads less: positive is backwards, in quarters of a count")
        self.assertEqual({r[4] for r in seen}, {0x80 - 11}, "to the nearest count, and steady: a flicker would be noise")
        self.assertEqual(basic_dots(seen[0][6:16])[0][1], self.NO_DOTS, "beyond the frame there is no dot")
        # let go: gravity is level at once (the SDK filters it, and the revision to gravity must not pull the pitch back), the
        # gyroscopes bring the remote back more slowly
        released = [self.state() for _ in range(6)]
        self.assertEqual({r[3:6] for r in released[1:]}, {bytes([0x80, 0x80, 0x9A])}, "gravity does not wait for the filter")
        for _ in range(120):
            self.state()
        self.assertEqual(self.state()[3:6], bytes([0x80, 0x80, 0x9A]))
        for _ in range(80):
            report = self.state((0, 1100, 0, 0))
        self.assertEqual(report[3:6], bytes([0x80, 0x80, 0x9A]), "turning sideways does not tilt it")

    def test_with_the_left_click_held_the_stick_rolls_the_remote_and_the_pointer_stays(self) -> None:
        """For the Loftwing and the dive of Skyward Sword, which are steered by tilting: roll about the pointing axis, with the
        accelerometer and the gyroscope agreeing (KMPLS reads a roll reading above its zero as the long axis x reading less)."""
        for stick, right in (((0, 1100, 0, 0), True), ((0, -1100, 0, 0), False)):
            self.start()
            self.link.pro.clicks = 0xC3 & ~2
            rolled = []
            for _ in range(60):
                r = self.state(stick)
                f = self.ext(r)
                rolled.append((f[1] | (f[4] >> 2) << 8, f[0] | (f[3] >> 2) << 8, basic_dots(r[6:16])[0][0], r[3]))
            self.assertEqual(rolled[-1][2], 445, "the camera sees the pointer where it was: it stays")
            self.assertEqual({yaw for _, yaw, _, _ in rolled}, {0x2000}, "and the yaw does not turn")
            self.assertEqual(sum(roll - 0x2000 for roll, *_ in rolled) > 0, right, "to the right the roll reading goes up")
            self.assertEqual(rolled[-1][3] < 0x80, right, "and the long axis x reads less (it rolls to the right)")
            self.assertAlmostEqual(abs(rolled[-1][3] - 0x80), 18, delta=1)  # 40 degrees: 26 counts of 1 g are at most 17
            self.link.pro.clicks = 0xC3
            for _ in range(100):
                r = self.state()
            self.assertEqual((self.ext(r)[1], r[3]), (0, 0x80), "let go, it is level again")
        self.start()
        self.assertEqual({self.ext(self.state((0, 1100, 0, 0)))[1] for _ in range(20)}, {0, 0}, "no roll without the click: the pointer turns")

    def test_the_leap_is_both_sticks_the_same_way_and_the_roll_is_the_click_while_running(self) -> None:
        """Skyward Sword hops from a ledge to the next when the Nunchuk stick leans to a side and the remote shakes, in the same
        frame (the ledge state, 0x801f4cc8 of the game); the shake flag is an acceleration above 3 g. So both sticks leaned more than
        half way the same way (left, right, up or down) shake the remote as Y does. With the left click held, Link's roll is the left stick
        pushed (running) alone, which shakes the same; the right stick then only rolls the remote and does not shake. Nothing else does."""
        self.activate(5)
        for command in (0x13, 0x1A):
            self.link.send(bytes([command, 0x06]))
        left_click, free = 0xC3 & ~2, 0xC3

        def shaken(sticks: tuple[int, int, int, int], clicks: int) -> bool:
            self.link.pro.clicks = clicks
            seen = {self.state(sticks)[3] for _ in range(40)}
            return max(seen) > 0x80 + 40
        for sign in (1, -1):
            self.assertTrue(shaken((sign * 1100, 0, 0, 0), left_click), "the click held and the left stick pushed (running): Link's roll")
            self.assertTrue(shaken((0, 0, sign * 1100, 0), left_click), "in any direction")
            self.assertFalse(shaken((sign * 400, 0, 0, 0), left_click), "a walk is not a roll")
            self.assertFalse(shaken((0, 0, 0, 0), left_click), "the click alone does not shake: the Loftwing's roll holds it")
            self.assertFalse(shaken((sign * 1100, 0, 0, 0), free), "the left stick alone is only Link's")
            self.assertTrue(shaken((sign * 1100, sign * 1100, 0, 0), free), "both sticks to the same side, no click: the remote shakes")
            self.assertTrue(shaken((sign * 700, sign * 700, 0, 0), free), "even a lean of two thirds")
            self.assertFalse(shaken((sign * 1100, -sign * 1100, 0, 0), free), "the sticks to opposite sides do not")
            self.assertFalse(shaken((sign * 1100, sign * 400, 0, 0), free), "the right stick only touched does not")
            self.assertFalse(shaken((0, sign * 1100, 0, 0), free), "the right stick alone does not")
            self.assertFalse(shaken((0, sign * 1100, 0, 0), left_click), "the right stick rolls the remote and does not shake it")
            self.assertTrue(shaken((0, 0, sign * 1100, sign * 1100), free), "both sticks up (or down): the remote shakes")
            self.assertTrue(shaken((0, 0, sign * 700, sign * 700), free), "even a lean of two thirds")
            self.assertFalse(shaken((0, 0, sign * 1100, -sign * 1100), free), "up with down does not")
            self.assertFalse(shaken((0, 0, sign * 1100, sign * 400), free), "the right stick only touched does not")
            self.assertFalse(shaken((0, 0, sign * 1100, 0), free), "the left stick alone up or down does not")
            self.assertFalse(shaken((0, 0, 0, sign * 1100), free), "the right stick alone up or down does not")
            self.assertFalse(shaken((sign * 1100, -sign * 1100, sign * 1100, -sign * 1100), free), "nor a mix of opposites")
        self.assertEqual(self.state()[3], 0x80, "and it stops")
        self.link.pro.clicks = free

    def test_y_shakes_the_nunchuk_and_the_remote(self) -> None:
        """The game finds a shake of the Nunchuk (bash, roll) from its accelerometer, which the passed through frames carry."""
        self.activate(5)
        for command in (0x13, 0x1A):
            self.link.send(bytes([command, 0x06]))
        seen = set()
        for _ in range(40):
            r = self.state(buttons=PRO["y"])
            seen.add(r[3])
        self.assertGreater(max(seen), 0x80 + 40, "the remote shakes")
        self.assertEqual(self.state()[3], 0x80, "and stops")

    def test_the_noise_of_a_resting_stick_is_not_a_swing(self) -> None:
        self.start()
        readings = self.sweep((0, 30, 0, -30), 20) + self.sweep((0, -30, 0, 30), 20) + self.sweep((0, 20, 0, 10), 20)
        self.assertEqual({(yaw, pitch) for yaw, pitch, *_ in readings}, {(0x2000, 0x2000)})
        self.assertEqual({(x, y) for *_, x, y in readings}, {(445, 281)})

    def test_before_it_is_turned_on_the_patch_is_the_nunchuk_mode(self) -> None:
        other = Link(Firmware(patched_firmware(NUNCHUK_PATCH)), Pro())
        other.handshake()
        other.connect()
        other.send(bytes([0x12, 0x00, 0x37]))
        other.report()
        for buttons, sticks, clicks in ((0, (0, 0, 0, 0), 0xC3), (PRO["a"] | PRO["x"], (900, -300, 1100, 700), 0xC3),
                                         (PRO["zr"], (0, 1100, 0, 1100), 0xC3 & ~2), (0, (0, 0, 0, 1100), 0xC3 & ~1)):
            for link in (self.link, other):
                link.pro.buttons, link.pro.sticks, link.pro.clicks = 0xFFFF & ~buttons, [0x800 + d for d in sticks], clicks
            self.assertEqual(self.link.report(), other.report(), (buttons, sticks, clicks))


@unittest.skipUnless(Uc and FW.is_file(), "needs unicorn and the r590 fw.img")
class Rumble(unittest.TestCase):
    """The motor bit of every output report must reach the Pro, whatever the report is rewritten into."""

    def test_the_motor_bit_survives_in_every_mode(self) -> None:
        reports = (bytes([0x10, 1]), bytes([0x11, 0x11]), bytes([0x12, 1, 0x34]), bytes([0x13, 5]), bytes([0x14, 5]),
                   bytes([0x15, 1]), bytes([0x16, 5, 0xA4, 0, 0xF0, 1, 0x55]) + bytes(15), bytes([0x17, 5, 0xA4, 0, 0xFA, 0, 6]))
        for patch in (PATCH, REMOTE_PATCH, NUNCHUK_PATCH, UPRIGHT_PATCH, NOAIM_PATCH, MOTIONPLUS_PATCH):
            fw = Firmware(patched_firmware(patch))
            Link(fw, Pro()).handshake()
            for r in reports:
                with self.subTest(patch=patch.name, report=hex(r[0])):
                    self.assertEqual(fw.to_controller(0x0B, r)[1] & 1, 1)
                    self.assertEqual(fw.to_controller(0x0B, bytes([r[0], r[1] & ~1]) + r[2:])[1] & 1, 0)


if __name__ == "__main__":
    unittest.main()
