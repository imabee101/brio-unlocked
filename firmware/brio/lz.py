"""The compression that the firmware's start-up code uses for its tables (the ARM linker's LZ format)."""
from collections import defaultdict


def unpack(data, size):
    """Unpacks `size` bytes. Returns them and the number of packed bytes used."""
    out = bytearray()
    i = 0

    def byte():
        nonlocal i
        i += 1
        return data[i - 1]

    while len(out) < size:
        token = byte()
        literals = token & 3 or byte()
        length = token >> 4 or byte()
        for _ in range(literals - 1):
            out.append(byte())
        if length:
            offset = byte()
            high = token >> 2 & 3
            if high == 3:
                high = byte()
            start = len(out) - offset - high * 256
            for k in range(length + 2):  # may overlap itself, so byte by byte
                out.append(out[start + k])
    if len(out) != size:
        raise ValueError("packed data does not end where it should")
    return bytes(out), i


def pack(data):
    """Longest match first. Reads back with unpack()."""
    seen = defaultdict(list)
    out = bytearray()
    literals = bytearray()

    def emit(raw, length, offset):
        while len(raw) > 254:
            emit(raw[:254], 0, 0)
            raw = raw[254:]
        token, extra, tail = 0, b"", b""
        if len(raw) + 1 <= 3:
            token |= len(raw) + 1
        else:
            extra += bytes([len(raw) + 1])
        if 0 < length <= 15:
            token |= length << 4
        else:
            extra += bytes([length])
        if length:
            high = offset >> 8
            tail = bytes([offset & 255])
            if high < 3:
                token |= high << 2
            else:
                token |= 12
                tail += bytes([high])
        out.extend(bytes([token]) + extra + bytes(raw) + tail)

    i = 0
    while i < len(data):
        best, offset = 0, 0
        for p in reversed(seen[data[i : i + 3]][-400:]):
            n = 0
            while n < 257 and i + n < len(data) and data[p + n] == data[i + n]:
                n += 1
            if n > best:
                best, offset = n, i - p
            if n >= 257:
                break
        step = best if best >= 3 else 1
        if best >= 3:
            emit(literals, best - 2, offset)
            literals = bytearray()
        else:
            literals.append(data[i])
        for k in range(i, i + step):
            seen[data[k : k + 3]].append(k)
        i += step
    if literals:
        emit(literals, 0, 0)
    return bytes(out)
