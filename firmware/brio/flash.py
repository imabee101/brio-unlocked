"""Puts an image into copy 2 of the firmware and proves it. The bootloader and the factory firmware (copy 1) are never written."""
import signal
import struct
import time

from . import image
from .build import NET, NET_AT, NET_SLOT
from .image import CODE, COPY1, COPY2, LOAD, NOTES, Refused, area, need

BLANK = b"\xff" * 16


def notes(camera):
    """The 256 notes about earlier builds"""
    data = camera.read(NOTES, 4096)
    return [data[i : i + 16] for i in range(0, 4096, 16)]


def free_slot(camera):
    all_notes = notes(camera)
    for n in all_notes:
        if n[:8] not in (b"\xff" * 8, b"TRY1" + b"\xff" * 4, b"TRY1GOOD") or n[8:] != BLANK[8:]:
            raise Refused(f"the flash sector for notes holds something unknown ({n.hex()}): not touching this camera")
    for i, n in enumerate(all_notes):
        if n == BLANK:
            return i
    raise Refused("all 256 notes are used up")


def running(camera):
    """What copy 2 holds: ("empty" | "stock" | "unlocked", slot, confirmed)"""
    if camera.read(COPY2, 4) != struct.pack("<I", image.MAGIC):
        return "empty", None, None
    net = camera.read(COPY2 + CODE + NET_AT - LOAD, len(NET))
    if net[:NET_SLOT] != NET[:NET_SLOT] or net[NET_SLOT + 4 :] != NET[NET_SLOT + 4 :]:
        return "stock", None, None
    slot = (struct.unpack_from("<I", net, NET_SLOT)[0] - NOTES) // 16
    return "unlocked", slot, camera.read(NOTES + 16 * slot, 8) == b"TRY1GOOD"


def flash(camera, data, dry_run=False, say=print, sleep=time.sleep):
    """Returns when copy 2 reads back exactly as sent. The camera still runs the old firmware until restart()"""
    new, main = image.check(data, say)
    need(camera.read(0, 64) == camera.read(0x400000, 64) != camera.read(0x200000, 64), "camera: 4 MB flash, so its updater leaves copy 1 alone", say)
    say("  ... reading the bootloader and the factory firmware (15 s)")
    before = camera.read(0, COPY2)
    area(before, COPY1, "camera, factory copy to fall back on", say)
    need(before[CODE:0xD5BC] == new[CODE:0xD5BC], "camera: has the bootloader this image was made for", say)
    if dry_run:
        say("Everything checked, nothing written.")
        return
    camera.update_start()
    if camera.update_status() != 0:
        raise Refused("the camera does not accept updates right now: unplug it, plug it in, try again")
    # The camera collects the image in memory and starts writing only when told to, so a break in here is harmless ...
    padded = data + bytes(-len(data) % 32)
    for i in range(0, len(padded), 32):
        camera.update_send(padded[i : i + 32])
    say(f"  ok  sent {len(data)} bytes, the camera is writing. Do not unplug it")
    # ... and from here on it works alone. Ctrl-C would only lose the result
    old = signal.signal(signal.SIGINT, signal.SIG_IGN)
    try:
        camera.update_write()
        for _ in range(120):
            sleep(1)
            try:
                status = camera.update_status()
            except OSError:
                continue  # too busy to answer
            if status == 0:
                break
            if status == 0x82:
                raise RuntimeError("the camera reports that writing failed. It still has its factory firmware: unplug it, plug it in, try again")
        else:
            raise RuntimeError("the camera did not finish within two minutes. It still has its factory firmware")
        want = new[COPY1 : COPY1 + CODE + main.length]
        got = camera.read(COPY2, len(want))
        if got != want:
            bad = [hex(i) for i in range(0, len(want), 4096) if got[i : i + 4096] != want[i : i + 4096]]
            raise RuntimeError(f"copy 2 differs from what was sent, at {', '.join(bad[:8])}. Do not restart the camera, flash again")
        say("  ok  copy 2 reads back exactly as sent")
        if camera.read(0, COPY2) != before:
            raise RuntimeError("bootloader or factory firmware changed! Do not unplug the camera, and report this")
        say("  ok  bootloader and factory firmware are untouched")
    finally:
        signal.signal(signal.SIGINT, old)


def confirm(camera, say=print):
    """Marks the running build as good. Without this the next start goes back to the factory firmware"""
    kind, slot, good = running(camera)
    if kind != "unlocked":
        raise Refused(f"the camera has no Brio Unlocked firmware ({kind})")
    address = NOTES + 16 * slot
    if not good:
        note = camera.read(address, 16)
        if note != b"TRY1" + BLANK[4:]:
            raise Refused(f"build {slot} was never started")
        camera.program_note(address + 4, b"GOOD")
        if camera.read(address, 16) != b"TRY1GOOD" + BLANK[8:]:
            raise RuntimeError("the note did not arrive")
    say(f"  ok  build {slot} is confirmed and stays")
