"""Layout of a firmware image: an 18-byte container, then the flash contents from address 0 on.

In flash:  0x00000 bootloader | 0x0e000 copy 1 (factory, never touched) | 0x79000 copy 2 (updates go here)
           0x3f0000 our notes, 16 bytes per flashed build: was it started, was it confirmed
"""
import struct
from dataclasses import dataclass

CONTAINER = 18
COPY1, COPY2, NOTES = 0x0E000, 0x79000, 0x3F0000
CODE = 0x2000  # the program starts this far into a copy
LOAD = 0x1000000  # and is loaded to this address
MAGIC = 0x3152434D

_TABLE = []
for _i in range(256):
    for _ in range(8):
        _i = _i >> 1 ^ 0x8408 if _i & 1 else _i >> 1
    _TABLE.append(_i)


def crc(data, value=0xFFFF):
    for b in data:
        value = value >> 8 ^ _TABLE[(value ^ b) & 255]
    return value


class Refused(Exception):
    """A check failed. Nothing was changed."""


def need(ok, what, say=print):
    if not ok:
        raise Refused(what)
    say(f"  ok  {what}")


@dataclass
class Area:
    flags: int
    blocks: int
    length: int
    load: int


def area(flash, at, name, say=print):
    """Checks one program area (bootloader or firmware copy) the way the camera's own bootloader does"""
    h = struct.unpack_from("<8I", flash, at)
    need(h[0] == MAGIC and struct.unpack_from("<I", flash, at + 0x1FC)[0] == MAGIC and h[2] == 12, f"{name}: header", say)
    body = flash[at + CODE : at + CODE + h[5]]
    need(len(body) == h[5] and crc(body) == struct.unpack_from("<H", flash, at + 0x1000)[0], f"{name}: checksum", say)
    return Area(h[1], h[3], h[5], h[6])


def check(image, say=print):
    """Everything that must be true before an image may be sent to a camera. Returns the flash contents and the firmware area."""
    need(image[:8] == b"AIT842SF" and struct.unpack_from("<I", image, 14)[0] == len(image) - CONTAINER, "image: container", say)
    flash = image[CONTAINER:]
    boot = area(flash, 0, "image, bootloader", say)
    need(not boot.flags & 2 and boot.blocks << 12 == COPY1, "image: does not ask to replace the bootloader", say)
    main = area(flash, COPY1, "image, firmware", say)
    fits = COPY1 + (main.blocks << 12) <= len(flash) and CODE + main.length <= main.blocks << 12 and COPY2 + (main.blocks << 12) <= 0x100000
    need(main.flags & 3 == 3 and main.load == LOAD and fits, "image: size and address", say)
    return flash, main
