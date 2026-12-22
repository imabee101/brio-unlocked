"""Talks to the camera through Linux's own webcam driver: no admin rights, no driver to replace."""
import ctypes as C
import errno
import fcntl
import mmap
import os
import pathlib
import select
import struct
import time

SYS = pathlib.Path("/sys/class/video4linux")
SET, GET, LEN = 0x01, 0x81, 0x85


class NoCamera(Exception):
    pass


def find():
    """(device path, serial number) of the connected Brio"""
    for d in sorted(SYS.glob("video*"), key=lambda p: int(p.name[5:])):

        def read(name, d=d):
            try:
                return (d / name).read_text().strip()
            except OSError:
                return ""

        usb = (read("device/../idVendor"), read("device/../idProduct"))
        if usb == ("046d", "085e") and read("index") == "0" and read("device/bInterfaceNumber") == "00":
            return f"/dev/{d.name}", read("device/../serial")
    raise NoCamera("no Logitech Brio (046d:085e) is connected")


def users(path):
    """Programs that have the camera open right now"""
    found = set()
    for fd in pathlib.Path("/proc").glob("[0-9]*/fd/*"):
        try:
            if os.readlink(fd) == path and fd.parts[2] != str(os.getpid()):
                found.add((fd.parent.parent / "comm").read_text().strip())
        except OSError:
            pass
    return sorted(found)


class _Query(C.Structure):
    _fields_ = [("unit", C.c_uint8), ("sel", C.c_uint8), ("query", C.c_uint8), ("size", C.c_uint16), ("data", C.POINTER(C.c_uint8))]


class Camera:
    """The maker's own extension controls: unit 9 development, unit 6 firmware update, unit 11 device.
    Only controls whose effect is known are used here. Unit 6 has others that write to flash: never try those blindly."""

    def __init__(self, path=None):
        self.path = path or find()[0]
        self.file = open(self.path, "rb+", buffering=0)

    def close(self):
        self.file.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def control(self, unit, sel, query, data):
        b = (C.c_uint8 * len(data))(*data)
        fcntl.ioctl(self.file, 3 << 30 | C.sizeof(_Query) << 16 | ord("u") << 8 | 0x21, _Query(unit, sel, query, len(data), b))
        return bytes(b)

    # --- registers of the image processor (AP1302)
    def register(self, address):
        self.control(9, 5, SET, struct.pack("<H", address))
        return struct.unpack("<H", self.control(9, 6, GET, bytes(2)))[0]

    def set_register(self, address, value):
        self.control(9, 5, SET, struct.pack("<H", address))
        self.control(9, 6, SET, struct.pack("<H", value))

    # --- flash memory, 64 bytes at a time
    def read(self, start, length):
        self.control(9, 7, SET, bytes([0x80, 0, 0, 0, 0]))  # kind of memory: flash. This only sets up the next read
        out = b""
        for a in range(start & ~63, start + length, 64):
            self._window(a)
            out += self.control(9, 9, GET, bytes(64))
        return out[start & 63 :][:length]

    def _window(self, a):
        self.control(9, 8, SET, struct.pack("<BBIH", 0, 0, a, 64))
        if struct.unpack("<H", self.control(9, 9, LEN, bytes(2)))[0] != 64:
            raise OSError("the camera did not accept the address")

    def program_note(self, address, data):
        """Writes a few bytes into blank flash, in the sector for our notes only"""
        base = address & ~63
        if not 0x3F0000 <= base < 0x3F1000 or address + len(data) > base + 64:
            raise ValueError("outside the sector for notes")
        line = (b"\xff" * (address - base) + data).ljust(64, b"\xff")  # writing FF leaves a byte as it is
        self.control(9, 7, SET, bytes([0x80, 0, 0, 0, 0]))
        self._window(base)
        self.control(9, 9, SET, line)

    # --- the camera's own updater: takes a whole image, checks it, writes it to copy 2
    def update_status(self):
        return self.control(6, 5, GET, bytes(8))[0]

    def update_start(self):
        self.control(6, 4, SET, bytes([1, 0, 0, 1, 0, 0, 0, 0]))

    def update_send(self, block):
        self.control(6, 3, SET, block)

    def update_write(self):
        self.control(6, 4, SET, bytes([1, 1, 0, 0, 0, 0, 0, 0]))

    def restart(self):
        try:
            self.control(11, 17, SET, b"\1")
        except OSError as e:  # the link drops while the answer is on its way
            if e.errno not in (errno.EPIPE, errno.EIO, errno.ENODEV, errno.EPROTO, errno.ETIMEDOUT, errno.ESHUTDOWN):
                raise

    def raw(self, on):
        self.control(9, 13, SET, bytes([on]))


# --- video, for the self-test ------------------------------------------------------------------------------------------
class _Format(C.Structure):
    _fields_ = [("type", C.c_uint32), ("_", C.c_uint32), ("v", C.c_uint32 * 50)]


class _Buffer(C.Structure):
    _fields_ = [("index", C.c_uint32), ("type", C.c_uint32), ("used", C.c_uint32), ("flags", C.c_uint32), ("field", C.c_uint32), ("sec", C.c_long), ("usec", C.c_long)]
    _fields_ += [("code", C.c_uint8 * 16), ("sequence", C.c_uint32), ("memory", C.c_uint32), ("offset", C.c_ulong), ("length", C.c_uint32), ("_a", C.c_uint32), ("_b", C.c_uint32)]


def _v4l(direction, number, size):
    return direction << 30 | size << 16 | ord("V") << 8 | number


class Video:
    """Plain V4L2 capture. frame() gives (size in bytes, sequence number, time in seconds, and the picture if asked for)"""

    def __init__(self, path, width, height, code, fps, buffers=6):
        self.fd = os.open(path, os.O_RDWR | os.O_NONBLOCK)
        self.maps = []
        f = _Format(type=1)
        f.v[0], f.v[1], f.v[2], f.v[3] = width, height, int.from_bytes(code.encode(), "little"), 1
        fcntl.ioctl(self.fd, _v4l(3, 5, C.sizeof(f)), f)
        rate = (C.c_uint32 * 51)(1, 0, 0, 1, fps)
        fcntl.ioctl(self.fd, _v4l(3, 22, C.sizeof(rate)), rate)
        request = (C.c_uint32 * 5)(buffers, 1, 1, 0, 0)
        fcntl.ioctl(self.fd, _v4l(3, 8, C.sizeof(request)), request)
        for i in range(request[0]):
            b = _Buffer(index=i, type=1, memory=1)
            fcntl.ioctl(self.fd, _v4l(3, 9, C.sizeof(b)), b)
            self.maps.append(mmap.mmap(self.fd, b.length, offset=b.offset & 0xFFFFFFFF))
            fcntl.ioctl(self.fd, _v4l(3, 15, C.sizeof(b)), b)
        fcntl.ioctl(self.fd, _v4l(1, 18, 4), C.c_int(1))

    def frame(self, wait=3, data=False):
        if not select.select([self.fd], [], [], wait)[0]:
            raise TimeoutError("no picture from the camera")
        b = _Buffer(type=1, memory=1)
        fcntl.ioctl(self.fd, _v4l(3, 17, C.sizeof(b)), b)
        got = b.used, b.sequence, b.sec + b.usec * 1e-6  # before the buffer goes back, which clears these
        if data:
            got += (self.maps[b.index][: b.used],)
        fcntl.ioctl(self.fd, _v4l(3, 15, C.sizeof(b)), b)
        return got

    def close(self):
        try:
            fcntl.ioctl(self.fd, _v4l(1, 19, 4), C.c_int(1))
        finally:
            for m in self.maps:
                m.close()
            os.close(self.fd)


def formats(path):
    """The kinds of video that the camera offers, as four-letter codes"""
    found = []
    with open(path, "rb+", buffering=0) as f:
        while True:
            d = (C.c_uint32 * 16)(len(found), 1)
            try:
                fcntl.ioctl(f, _v4l(3, 2, 64), d)
            except OSError:
                return found
            found.append(d[11].to_bytes(4, "little").decode())


def test_raw(path, size, seconds=2.0):
    """Frames per second of raw video, number of frames with a wrong size, errors counted by the image processor"""
    with Camera(path) as c:
        c.raw(True)
        try:
            v = Video(path, 1920, 1080, "GR16" if "GR16" in formats(path) else "YUYV", 30)
            try:
                v.frame(4)
                for address, value in ((0x2000, 1920), (0x2002, 1440), (0x2020, 30 << 8), (0x2014, 1)):
                    c.set_register(address, value)  # the sensor's 2x2 mode at 30 frames a second
                for _ in range(15):
                    v.frame()
                got = [v.frame() for _ in range(int(seconds * 30))]
                errors = c.register(6)
            finally:  # stopping at full speed makes the camera restart, so slow the sensor down first
                c.set_register(0x2014, 0)
                c.set_register(0x2020, 5 << 8)
                time.sleep(0.4)
                v.close()
        finally:
            c.raw(False)
    return (len(got) - 1) / (got[-1][2] - got[0][2]), sum(g[0] != size for g in got), errors


def test_mode(path, width, height, code, fps, seconds=1.5):
    """Frames per second and lost frames of one normal video mode"""
    v = Video(path, width, height, code, fps)
    try:
        for _ in range(20):
            v.frame(4)
        got = [v.frame() for _ in range(int(seconds * fps))]
    finally:
        v.close()
    return (len(got) - 1) / (got[-1][2] - got[0][2]), got[-1][1] - got[0][1] - len(got) + 1


def fixed_rate(path):
    """Without this the camera halves its frame rate in the dark"""
    with open(path, "rb+", buffering=0) as f:
        fcntl.ioctl(f, _v4l(3, 28, 8), (C.c_uint32 * 2)(0x9A0903, 0))
