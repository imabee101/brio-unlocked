"""A camera made of memory: answers the same controls as the real one, flash included. No Logitech code involved."""
import errno
import random
import struct

from brio import image
from brio.camera import GET, LEN, SET, Camera
from brio.image import CODE, CONTAINER, COPY1, COPY2, LOAD, MAGIC


class PowerCut(Exception):
    pass


def program_area(flags, blocks, code, load):
    a = bytearray(b"\xff" * (blocks << 12))
    struct.pack_into("<8I", a, 0, MAGIC, flags, 12, blocks, 0, len(code), load, 0)
    struct.pack_into("<I", a, 0x1FC, MAGIC)
    struct.pack_into("<H", a, 0x1000, image.crc(code))
    a[CODE : CODE + len(code)] = code
    return bytes(a)


def make_image(seed=1, blocks=0x20, boot_seed=0):
    """A valid image with random contents"""
    boot = random.Random(boot_seed).randbytes(0xB5BC)
    code = random.Random(seed).randbytes((blocks << 12) - CODE - 100)
    flash = program_area(1, 0xE, boot, 0x108000) + program_area(3, blocks, code, LOAD)
    return b"AIT842SF" + struct.pack("<HI", 1, 8) + struct.pack("<I", len(flash)) + flash


class FakeCamera(Camera):
    def __init__(self, **faults):
        self.path = "/dev/fake"
        self.flash = bytearray(b"\xff" * 0x400000)
        first = make_image(seed=9, blocks=0x60)[CONTAINER:]
        self.flash[: len(first)] = first
        self.register_address, self.window, self.sent, self.armed, self.status, self.busy = 0, 0, b"", False, 0, 0
        self.faults, self.writes = faults, 0

    def close(self):
        pass

    def tick(self):
        self.writes += 1
        if self.writes == self.faults.get("power_cut_at"):
            raise PowerCut

    def erase(self, a):
        self.flash[a : a + 4096] = b"\xff" * 4096
        self.tick()

    def program(self, a, data):
        for i, b in enumerate(data):
            self.flash[a + i] &= b
        self.tick()

    def control(self, unit, sel, query, data):
        match unit, sel, query:
            case 9, 7, 0x01:
                assert data[0] == 0x80
            case 9, 8, 0x01:
                _, _, self.window, n = struct.unpack("<BBIH", data)
                assert n == 64 and self.window % 64 == 0
            case 9, 9, 0x85:
                return struct.pack("<H", 64)
            case 9, 9, 0x81:
                a = self.window % 0x400000
                return bytes(self.flash[a : a + 64])
            case 9, 9, 0x01:
                self.program(self.window, data)
            case 6, 4, 0x01 if data[1] == 0:
                self.armed, self.sent = True, b""
            case 6, 3, 0x01:
                assert self.armed and len(data) == 32
                self.sent += data
            case 6, 4, 0x01:
                self.write_image()
            case 6, 5, 0x81:
                if self.busy:
                    self.busy -= 1
                    raise OSError(errno.EPIPE, "busy")
                return bytes([self.status]) + bytes(7)
            case _:
                raise AssertionError(f"control the tool must never use: unit {unit}, control {sel}, query {query}")
        return data

    def write_image(self):
        """In the order the real one uses: invalidate the header, body, header last"""
        new = self.sent[CONTAINER:][COPY1:]
        if self.faults.get("fails"):
            self.status = 0x82
            return
        self.erase(COPY2)
        for a in [*range(4096, len(new) & ~4095, 4096), 0]:
            self.erase(COPY2 + a)
            self.program(COPY2 + a, new[a : a + 4096])
        if a := self.faults.get("flips"):
            self.flash[a] ^= 1
        self.busy = 3


assert {SET, GET, LEN} == {0x01, 0x81, 0x85}
