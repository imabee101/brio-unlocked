"""./brio COMMAND

  status              what is connected and which firmware it runs
  fetch [FILE]        get Logitech's original firmware from Logitech and check it (default: stock.bin; needs 7z)
  backup FILE         read the camera's complete flash memory, 4 MB, about 2 minutes. Changes nothing
  install [STOCK]     all in one: build, check, flash, restart, test, confirm (default: stock.bin)
                      --only-raw: the camera offers its raw video and nothing else, so apps show only "Brio Live"
  restore [STOCK]     put Logitech's original firmware back
  test                raw video and every normal mode: frame rates and lost frames

Single steps, for development
  build STOCK OUT N   build an image with note number N (0-255; every flashed build needs a new one).   --only-raw as above
  flash FILE          check, write and read back an image, then restart.   --dry-run checks only
  confirm             keep the running build. A build that is never confirmed is gone after the next restart
"""
import contextlib
import hashlib
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request

from . import camera as cam
from .build import RAW_BYTES, STOCK_SHA256, build
from .flash import confirm, flash, free_slot, running
from .image import Refused

URL = "https://download01.logi.com/web/ftp/pub/techsupport/cameras/Webcams/FWUpdateBRIO_2.9.76.0.exe"
URL_SHA256 = "a31d820436a018184918d5a52d109efcbadc1695afa0176321e10d0056f0f3ba"
MODES = [(1280, 720, "NV12", 60), (1920, 1080, "NV12", 60), (1920, 1080, "YUYV", 30), (1920, 1080, "MJPG", 60), (3840, 2160, "MJPG", 30)]


def fetch(out="stock.bin"):
    seven = shutil.which("7z") or shutil.which("7zz")
    if not seven:
        raise Refused("7z is needed to unpack Logitech's updater (package p7zip or 7zip)")
    print(f"downloading {URL}")
    with urllib.request.urlopen(URL, timeout=60) as r:
        data = r.read()
    if hashlib.sha256(data).hexdigest() != URL_SHA256:
        raise Refused("the download is not the file this project knows")
    with tempfile.TemporaryDirectory() as d:
        exe = pathlib.Path(d, "updater")
        exe.write_bytes(data)
        subprocess.run([seven, "x", f"-o{d}/x", str(exe), "FWUpdateBRIO.exe"], check=True, stdout=subprocess.DEVNULL)
        inner = pathlib.Path(d, "x", "FWUpdateBRIO.exe").read_bytes()
    start = inner.index(b"AIT842SF")
    size = int.from_bytes(inner[start + 14 : start + 18], "little") + 18
    image = inner[start : start + size]
    if hashlib.sha256(image).hexdigest() != STOCK_SHA256:
        raise Refused("the updater holds a different firmware")
    pathlib.Path(out).write_bytes(image)
    print(f"  ok  Logitech firmware 2.0.58 saved as {out}. It belongs to Logitech: do not publish it")


@contextlib.contextmanager
def to_ourselves():
    """Pauses the Brio Live service: the camera has one user at a time"""
    ours = subprocess.run(["systemctl", "--user", "is-active", "-q", "brio-live"], check=False).returncode == 0 if shutil.which("systemctl") else False
    if ours:
        subprocess.run(["systemctl", "--user", "stop", "brio-live"], check=True)
    try:
        path = cam.find()[0]
        if others := cam.users(path):
            raise Refused(f"the camera is in use by {', '.join(others)}: close that first")
        yield path
    finally:
        if ours:
            subprocess.run(["systemctl", "--user", "start", "brio-live"], check=True)


def status():
    path, serial = cam.find()
    with cam.Camera(path) as c:
        kind, slot, good = running(c)
    print(f"camera    Logitech Brio, serial {serial}, at {path}")
    if kind == "unlocked":
        print(f"firmware  Brio Unlocked, build {slot}, {'confirmed' if good else 'NOT confirmed: gone after the next restart (./brio confirm keeps it)'}")
    else:
        print(f"firmware  Logitech ({'update installed' if kind == 'stock' else 'as delivered'}). No raw video at full speed")
    print(f"in use    {', '.join(cam.users(path)) or 'no'}")


def backup(out):
    with to_ourselves() as path, cam.Camera(path) as c:
        data = b""
        for a in range(0, 0x400000, 0x40000):
            data += c.read(a, 0x40000)
            print(f"\r  {len(data) * 100 // 0x400000}%", end="", flush=True)
    pathlib.Path(out).write_bytes(data)
    print(f"\r  ok  saved {out}, sha256 {hashlib.sha256(data).hexdigest()}")


def restart(path):
    with cam.Camera(path) as c:
        c.restart()
    print("  ... restarting the camera")
    time.sleep(3)
    for _ in range(40):
        time.sleep(0.5)
        try:
            path = cam.find()[0]
            if os.access(path, os.R_OK | os.W_OK):
                time.sleep(1.5)
                return path
        except cam.NoCamera:
            pass
    raise RuntimeError("the camera did not come back: unplug it and plug it in. It then runs its factory firmware")


def test(path, only_raw=None):
    ok = True
    offered = cam.formats(path)
    print(f"  ... the camera offers {', '.join(offered)}")
    if only_raw is not None and only_raw != (offered == ["GR16"]):
        print("  BAD that is not what this build should offer")
        ok = False
    for _ in range(3):  # starting and stopping matter as much as running
        fps, wrong, errors = cam.test_raw(path, RAW_BYTES, 1.5)
        good = abs(fps - 30) < 0.5 and not wrong and not errors
        ok &= good
        print(f"  {'ok ' if good else 'BAD'} raw 2088x1440, 10 bit: {fps:.1f} fps, {wrong} damaged frames, {errors} errors")
        time.sleep(0.4)
    if offered != ["GR16"]:
        cam.fixed_rate(path)
        for w, h, code, want in MODES:
            fps, lost = cam.test_mode(path, w, h, code, want)
            good = fps > want * 0.93 and lost == 0
            ok &= good
            print(f"  {'ok ' if good else 'BAD'} {code} {w}x{h}: {fps:.1f} of {want} fps, {lost} lost")
            time.sleep(0.3)
    return ok


def only_known(options, *known):
    if unknown := [o for o in options if o not in known]:
        raise Refused(f"unknown option {' '.join(unknown)}")


def install(*args):
    options = [a for a in args if a.startswith("-")]
    only_known(options, "--only-raw")
    stock, *more = [a for a in args if a not in options] or ["stock.bin"]
    only_known(more)
    only_raw = "--only-raw" in options
    data = pathlib.Path(stock).read_bytes()
    with to_ourselves() as path:
        with cam.Camera(path) as c:
            slot = free_slot(c)
            print(f"building, note number {slot}")
            image = build(data, slot, only_raw=only_raw)
            print("checking and flashing")
            flash(c, image)
        path = restart(path)
        print("testing")
        if not test(path, only_raw):
            raise RuntimeError("the tests failed, so this build is not confirmed. Unplug the camera and plug it in: it goes back to its factory firmware by itself")
        with cam.Camera(path) as c:
            confirm(c)
    print("Done. ./install.sh sets up the picture processing.")


def flash_file(file, *options):
    only_known(options, "--dry-run")
    data = pathlib.Path(file).read_bytes()
    with to_ourselves() as path:
        with cam.Camera(path) as c:
            flash(c, data, "--dry-run" in options)
        if "--dry-run" not in options:
            restart(path)


def restore(stock="stock.bin"):
    data = pathlib.Path(stock).read_bytes()
    if hashlib.sha256(data).hexdigest() != STOCK_SHA256:
        raise Refused(f"{stock} is not Logitech's firmware 2.0.58")
    flash_file(stock)
    print("Logitech's firmware is back.")


def main(args=None):
    args = sys.argv[1:] if args is None else args
    name, rest = (args[0], args[1:]) if args else ("help", [])

    def build_file(stock, out, slot, *options):
        only_known(options, "--only-raw")
        pathlib.Path(out).write_bytes(build(pathlib.Path(stock).read_bytes(), int(slot), only_raw=bool(options)))

    def run_test():
        with to_ourselves() as path:
            return test(path)

    def keep():
        with cam.Camera() as c:
            confirm(c)

    commands = {"status": status, "fetch": fetch, "backup": backup, "install": install, "restore": restore, "test": run_test, "build": build_file, "flash": flash_file, "confirm": keep}
    if name == "help" or {"--help", "-h"} & {name, *rest}:
        print(__doc__)
        return 0
    if name not in commands:
        print(__doc__, file=sys.stderr)
        return 2
    try:
        return 1 if commands[name](*rest) is False else 0
    except TypeError as e:
        if "argument" not in str(e):
            raise
        print(f"brio {name}: wrong number of arguments\n\n{__doc__}", file=sys.stderr)
        return 2
    except Refused as e:
        print(f"STOP: {e}\nNothing was changed.", file=sys.stderr)
        return 1
    except FileNotFoundError as e:
        hint = ". ./brio fetch gets it from Logitech" if e.filename == "stock.bin" else ""
        print(f"PROBLEM: there is no file {e.filename}{hint}", file=sys.stderr)
        return 1
    except (cam.NoCamera, RuntimeError, OSError) as e:
        print(f"PROBLEM: {e}", file=sys.stderr)
        return 1
