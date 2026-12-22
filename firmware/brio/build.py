"""Builds the custom firmware from Logitech's own 2.0.58.  Every patch names the bytes it expects, so any other input is refused."""
import hashlib
import struct

from . import lz
from .image import CODE, CONTAINER, COPY1, LOAD, NOTES, Refused, crc

STOCK_SHA256 = "0e8b50641bc93a63ac95ed222361559be2d9b7c37a4d0c60ad809acfb139fe28"
STOCK_LENGTH = 0x6CAC8
PROGRAM = COPY1 + CODE  # where the program sits in the image

# The sensor's 2x2 mode as it leaves the image processor: 2088 pixels a line (2610 bytes + 2 of checksum), 1440 lines, 10 bit
WIDTH, HEIGHT = 2088, 1440
RAW_BYTES = WIDTH * HEIGHT * 4 // 3  # three 10-bit words travel in four bytes

# safety-net.asm, assembled for NET_AT. `make test` assembles the source again and compares.
NET_AT = 0x106CAE0
NET = bytes.fromhex(
    "70402de994409fe594509fe50500a0e10410a0e11020a0e388609fe536ff2fe1040094e580109fe5010050e10900000a000094e5010070e30800001a"
    "6c009fe5100084e50500a0e1101084e20420a0e35c609fe536ff2fe17040bde8374dfeea790aa0e34c609fe536ff2fe10e0aa0e30410a0e12020a0e3"
    "3c609fe536ff2fe1142094e50108a0e30114a0e336ff2fe10000a0e3150f07ee7040bde8274dfeea0060100000003f00ecca1000474f4f4454525931"
    "5ccb1000dccb1000ecca1000"
)
NET_SLOT = NET.index(struct.pack("<I", NOTES))  # where the address of the note is stored


def safety_net(slot):
    if not 0 <= slot < 256:
        raise ValueError("slot must be 0 to 255")
    return NET[:NET_SLOT] + struct.pack("<I", NOTES + 16 * slot) + NET[NET_SLOT + 4 :]


def branch(at, to):
    return struct.pack("<I", 0xEA000000 | (to - at - 8 >> 2) & 0xFFFFFF)


def u16(*v):
    return struct.pack(f"<{len(v)}H", *v)


def u32(v):
    return struct.pack("<I", v)


def _low(address):
    """Address in the loaded image of code that the firmware copies to fast memory at 0x104000"""
    return address - 0x104000 + 0x1045020


# (address, bytes expected there, new bytes, what it does)
PATCHES = [
    (0x10405B4, u16(1280, 720, 0x3307), u16(1280, 720, 0x2308), "uncompressed 720p: add 60 frames a second"),
    (0x10405C0, u16(1920, 1080, 0x3307), u16(1920, 1080, 0x2308), "uncompressed 1080p: add 60 frames a second"),
    (_low(0x125ECC), u32(5), u32(1), "raw video: send every frame, not one in five"),
    (_low(0x11121C), u32(4208 * 3120 * 4 // 3), u32(RAW_BYTES), "raw video: size of a frame"),
    (0x1006814, u32(4208), u32(WIDTH), "raw video: width that is captured"),
    (0x10065C2, bytes.fromhex("c327"), bytes.fromhex("b427"), "raw video: height that is captured, 180 ..."),
    (0x10065C6, bytes.fromhex("3f01"), bytes.fromhex("ff00"), "raw video: ... times 8"),
    (0x1005F34, u32(4208), u32(WIDTH), "raw video: width in the size table"),
    (0x1005F08, bytes.fromhex("c3200001"), bytes.fromhex("b420c000"), "raw video: height in the size table"),
    (0x1006C8C, bytes.fromhex("514cc32564342d01"), bytes.fromhex("a834b435b435c046"), "raw video: 1920+168 by 1080+360 pixels expected"),
]
# Only raw: the camera describes itself over USB as one raw video mode and nothing else.  The firmware puts that description
# together from 66 pieces listed at PIECES; a piece of length 0 leaves something out.
PIECES, NOTHING = 0x10409F0, 0x10403C2
LEFT_OUT = [
    (range(15, 16), "infrared camera: its output"),
    (range(28, 39), "MJPEG and NV12 video"),
    (range(42, 51), "infrared camera: its video"),
    (range(61, 65), "button interface"),
]
ONLY_RAW = [
    (0x10403BC, u16(640, 480, 0x3307), u16(1920, 1080, 0x3301), "USB 3: the one mode, 30 frames a second"),
    (0x10404A0, u16(640, 480, 0x3307), u16(1920, 1080, 0x9901), "USB 2: the same, as far as it goes"),
    (0x1009494, u16(0x2113), u16(0x2101), "number of modes: 1"),
    (0x100949A, u16(0x83BE), u16(0x83B9), "number of modes at USB 1 speed: 1"),
    (0x104032A, b"YUY2", b"GR16", "called raw (green-red first), so apps do not take it for a finished picture"),
    (0x1009520, u16(0xD053), u16(0xE053), "one kind of video at every speed ..."),
    (0x10095CC, u16(0x2110), u16(0x210E), "... in a shorter list ..."),
    (0x10095D2, u16(0x2103), u16(0x2101), "... of one entry"),
    (0x10090E8, u16(0x7148), u16(0x7348), "Logitech's own layout without the infrared camera"),
    (0x100AA20, u16(0x7005), u16(0x7004), "no microphone"),
    (0x100AD1A, u16(0x2401), u16(0x2400), "no microphone, whatever the settings memory says"),
    (0x10094FC, u16(0x2003), u16(0x2002), "2 interfaces: control and video"),
]
TABLE, TABLE_PACKED, TABLE_SIZE, TABLE_AT = 0x106C0FC, 0x9CC, 0x3088, 0x12D304 - 0x12B0DC  # packed start values; the raw size is in there


def build(stock, slot, say=print, hang=False, only_raw=False):
    """`stock`: Logitech's image file. `slot`: a note in flash that no earlier build used. `hang`: only for tests in an emulator.
    `only_raw`: the camera offers its raw video and nothing else"""
    if hashlib.sha256(stock).hexdigest() != STOCK_SHA256:
        raise Refused("this is not Logitech's firmware 2.0.58 for the Brio (./brio fetch gets it)")
    p = bytearray(stock[CONTAINER:])

    def at(address):
        return PROGRAM + address - LOAD

    def patch(address, old, new, why):
        o = at(address)
        if p[o : o + len(old)] != old or len(new) != len(old):
            raise Refused(f"{address:#x} {why}: unexpected contents")
        p[o : o + len(new)] = new
        say(f"  {address:#09x}  {why}")

    for change in PATCHES + (ONLY_RAW if only_raw else []):
        patch(*change)
    if only_raw:
        if p[at(NOTHING)]:
            raise Refused("the empty piece is not empty")
        for pieces, what in LEFT_OUT:
            for i in pieces:
                o = at(PIECES + 4 * i)
                if not LOAD < struct.unpack_from("<I", p, o)[0] < LOAD + STOCK_LENGTH:
                    raise Refused(f"piece {i}: unexpected contents")
                p[o : o + 4] = u32(NOTHING)
            say(f"  {PIECES + 4 * pieces[0]:#09x}  left out: {what}")

    o = at(TABLE)
    values = bytearray(lz.unpack(p[o : o + TABLE_PACKED], TABLE_SIZE)[0])
    if values[TABLE_AT : TABLE_AT + 4] != u16(4208, 3120):
        raise Refused("raw size not found in the start values")
    values[TABLE_AT : TABLE_AT + 4] = u16(WIDTH, HEIGHT)
    packed = lz.pack(bytes(values))
    if lz.unpack(packed + bytes(4), TABLE_SIZE)[0] != values:
        raise AssertionError("packing went wrong")
    packed += bytes(-len(packed) % 4)
    if at(TABLE) + TABLE_PACKED != PROGRAM + STOCK_LENGTH or any(p[PROGRAM + STOCK_LENGTH : o + len(packed)]):
        raise Refused("the space behind the firmware is not empty")
    p[o : o + len(packed)] = packed
    say(f"  {TABLE:#09x}  raw video: size in the start values")

    if hang:
        patch(LOAD + 0x20, bytes(p[at(LOAD + 0x20) :][:4]), branch(0, 0), "TEST ONLY: hang at start")
    net = safety_net(slot)
    o = at(NET_AT)
    if (NET_AT - LOAD) < (at(TABLE) - PROGRAM + len(packed)) or any(p[o : o + len(net)]):
        raise Refused("no room for the safety net")
    p[o : o + len(net)] = net
    patch(LOAD, branch(LOAD, LOAD + 0x20), branch(LOAD, NET_AT), f"safety net first, note number {slot}")

    # length and checksum: in the header of the firmware, and in both partition tables
    length = NET_AT - LOAD + len(net)
    before = struct.unpack_from("<H", p, COPY1 + 0x1000)[0]
    now = crc(p[PROGRAM : PROGRAM + length])
    struct.pack_into("<H", p, COPY1 + 0x1000, now)
    struct.pack_into("<I", p, COPY1 + 0x14, length)
    for table in (0, COPY1):
        for q in range(table + 0x1F0, table + 0x400, 4):
            v = struct.unpack_from("<I", p, q)[0]
            if v in (STOCK_LENGTH, before):
                struct.pack_into("<I", p, q, length if v == STOCK_LENGTH else now)
    return stock[:CONTAINER] + bytes(p)
