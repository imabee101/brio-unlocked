#!/usr/bin/env python3
"""Colour calibration with a phone as the light source, step 1: record.

The phone's screen shows 82 known Display P3 colours in front of the lens, one after another; this program decides which, waits
until the phone has really drawn each one, and records what the raw sensor sees. White comes back every 12 colours to catch drift.

  record.py OUT.npz [--address IP] [--port 8099]      then open http://IP:8099 on the phone and hold it one finger away from the lens

On the phone: full brightness; True Tone, Night Shift and automatic brightness off. Takes about a minute and a half.
Needs numpy. Pauses the Brio Live service while it runs."""
import argparse
import json
import pathlib
import socket
import sys
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import numpy as np

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent.parent / "firmware"))
from brio import camera as cam  # noqa: E402
from brio.build import RAW_BYTES  # noqa: E402
from brio.cli import to_ourselves  # noqa: E402

W, H = 2088, 1438


def decode(raw):
    """USB words (3 x 10 bit in 4 bytes) -> link bytes (4 pixels in 5 bytes, 2612 a line) -> 10-bit pixels"""
    b = np.frombuffer(raw, np.uint8).reshape(-1, 4).astype(np.uint16)
    w = np.stack([b[:, i] << 2 | b[:, 3] >> 2 * i & 3 for i in range(3)], -1).ravel()
    w = w[: len(w) // 4 * 4].reshape(-1, 4)
    line = np.empty((len(w), 5), np.uint8)
    line[:, :4] = w >> 2
    line[:, 4] = sum((w[:, i] & 3) << 2 * i for i in range(4))
    q = line.ravel()[: H * 2612].reshape(H, 2612)[:, :2610].reshape(H, -1, 5).astype(np.uint16)
    return np.stack([q[..., i] << 2 | q[..., 4] >> 2 * i & 3 for i in range(4)], -1).reshape(H, W)


def grid(x):
    """12 x 16 areas, four colour sites (green, red, blue, green)"""
    return np.stack([x[j:1432:2, i::2][:708, :1040].reshape(12, 59, 16, 65).mean((1, 3)) for j in (0, 1) for i in (0, 1)], -1)


def middle(x):
    return grid(x)[4:8, 6:10].mean((0, 1))


def patches():
    p = [(i / 16,) * 3 for i in range(17)]
    for i in range(3):
        for v in (0.25, 0.5, 0.75, 1):
            p.append(tuple(v if k == i else 0 for k in range(3)))
    p += [(0, 1, 1), (1, 0, 1), (1, 1, 0), (0, 0.5, 0.5), (0.5, 0, 0.5), (0.5, 0.5, 0), (0.6, 0.2, 0.2), (0.2, 0.6, 0.2), (0.2, 0.2, 0.6)]
    p += [(0.2, 0.6, 0.6), (0.6, 0.2, 0.6), (0.6, 0.6, 0.2), (0.9, 0.7, 0.6), (0.75, 0.52, 0.42), (0.4, 0.25, 0.19), (0.95, 0.82, 0.74)]
    p += [(0.6, 0.4, 0.3), (0.25, 0.16, 0.12), (0.3, 0.45, 0.2), (0.4, 0.55, 0.8), (0.95, 0.55, 0.15), (0.3, 0.3, 0.65), (0.75, 0.35, 0.38)]
    p += [(0.35, 0.23, 0.4), (0.65, 0.74, 0.28), (0.2, 0.22, 0.57), (0.33, 0.57, 0.3), (0.65, 0.22, 0.23), (0.9, 0.78, 0.25), (0.7, 0.34, 0.57)]
    p += [(0.2, 0.51, 0.62), (1, 0.5, 0.5), (0.5, 1, 0.5), (0.5, 0.5, 1)]
    r = np.random.default_rng(7)
    p += [tuple(np.round(r.random(3), 3)) for _ in range(16)]
    return p, r.permutation(len(p))


class Phone:
    """Serves the page and says what it shows. show() returns True once the phone has drawn it"""

    def __init__(self, address, port):
        self.change, self.number, self.now = threading.Condition(), int(time.time()) % 1000000, ((0.0, 0.0, 0.0), "Connected")
        self.drawn, self.seen = -1, 0.0
        page, phone = (HERE / "phone.html").read_bytes(), self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *_):
                pass

            def reply(self, code, body=b"", kind="text/plain"):
                self.send_response(code)
                for k, v in (("Content-Length", len(body)), ("Content-Type", kind), ("Cache-Control", "no-store")):
                    self.send_header(k, str(v))
                self.end_headers()
                self.wfile.write(body)

            def number(self, key):
                try:
                    return int(urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)[key][0])
                except (KeyError, ValueError):
                    return -1

            def do_GET(self):
                path = urllib.parse.urlparse(self.path).path
                if path == "/":
                    return self.reply(200, page, "text/html; charset=utf-8")
                if path != "/next":
                    return self.reply(404)
                after, phone.seen = self.number("after"), time.monotonic()
                with phone.change:
                    new = phone.change.wait_for(lambda: phone.number != after, 8)
                    n, (colour, text) = phone.number, phone.now
                if new:
                    return self.reply(200, json.dumps({"n": n, "rgb": colour, "text": text}).encode(), "application/json")
                return self.reply(204)

            def do_POST(self):
                phone.seen = time.monotonic()
                with phone.change:
                    phone.drawn = self.number("n")
                    phone.change.notify_all()
                self.reply(204)

        self.server = ThreadingHTTPServer((address, port), Handler)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def here(self):
        return time.monotonic() - self.seen < 12

    def show(self, colour, text=""):
        with self.change:
            self.number += 1
            self.now = tuple(float(v) for v in colour), text
            self.change.notify_all()
            n = self.number
            return self.change.wait_for(lambda: self.drawn == n, 6)


class Raw:
    """Raw frames under manual exposure; the newest ones are kept"""

    def __init__(self, path):
        self.c = cam.Camera(path)
        self.c.raw(True)
        self.v = cam.Video(path, 1920, 1080, "YUYV", 30)
        self.kept, self.error, self.stop = [], None, False
        self.v.frame(4)
        for address, value in ((0x2000, 1920), (0x2002, 1440), (0x2020, 30 << 8), (0x2014, 1)):
            self.c.set_register(address, value)
        self.thread = threading.Thread(target=self.read, daemon=True)
        self.thread.start()

    def read(self):
        while not self.stop:
            try:
                size, number, _, data = self.v.frame(data=True)
            except OSError as e:
                self.error = e
                return
            if size == RAW_BYTES:
                self.kept = [*self.kept[-11:], (number, data)]

    def expose(self, ms, gain):
        """gain: the sensor's real gain, 0.5 to 4"""
        us = int(ms * 1000)
        for address, value in ((0x5002, self.c.register(0x5002) & ~15), (0x500C, us >> 16), (0x500E, us & 65535), (0x5006, int(gain * 512))):
            self.c.set_register(address, value)

    def frames(self, n, settle=0.22):
        """n new frames, taken after the picture has settled"""
        time.sleep(settle)
        out, last, t = [], self.kept[-1][0] if self.kept else -1, time.time()
        while len(out) < n:
            if self.error or time.time() - t > 4:
                raise RuntimeError(f"no frames: {self.error}")
            for number, data in list(self.kept):
                if number > last and len(out) < n:
                    last = number
                    out.append(decode(data))
            time.sleep(0.004)
        return out

    def close(self):
        self.c.set_register(0x2014, 0)
        self.c.set_register(0x2020, 5 << 8)
        time.sleep(0.4)
        self.stop = True
        self.thread.join(4)
        self.v.close()
        self.c.raw(False)
        self.c.close()


def wait_for_phone(phone, raw, patience):
    """Finds an exposure and makes sure that it really is the phone that covers the view. Returns (ms, gain)"""
    ms, gain, start, said = 16.6667, 1.0, time.time(), ""
    raw.expose(ms, gain)
    while time.time() - start < patience:
        why = "waiting for the phone to open the page"
        if phone.here() and phone.show((1, 1, 1), "Place the screen in front of the camera, one finger away"):
            white = middle(raw.frames(1)[0])
            if white.max() > 880 and (ms > 0.5 or gain > 0.5):
                ms, gain, why = (ms, max(gain / 1.25, 0.5), "too bright") if gain > 0.5 else (ms / 2, gain, "too bright")
                raw.expose(ms, gain)
            elif white.max() < 52:
                why = "the middle of the view is dark"
            elif phone.show((0, 0, 0)):
                black = middle(raw.frames(1)[0])
                phone.show((1, 1, 1), "Hold still…")
                again = middle(raw.frames(1, 0.5)[0])
                if (black - 42).max() > 0.1 * (white - 42).max():
                    why = "the phone does not cover the middle of the view"
                elif abs(again / white - 1).max() > 0.04:
                    why = "still moving"
                elif again.max() < 620 and (ms < 33 or gain < 4):
                    ms, gain, why = (ms * 2, gain, "too dark") if ms < 16 or (again.max() < 330 and ms < 33) else (ms, min(gain * 1.25, 4), "too dark")
                    raw.expose(ms, gain)
                else:
                    return ms, gain
        if why != said:
            said = why
            print(" ", why, flush=True)
        time.sleep(0.25)
    raise SystemExit(f"gave up: {said}")


def main():
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument("out")
    a.add_argument("--address", default=None, help="this computer's address in the network of the phone")
    a.add_argument("--port", type=int, default=8099)
    a.add_argument("--patience", type=float, default=900, help="seconds to wait for the phone")
    a = a.parse_args()
    if a.address is None:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.0.2.1", 9))  # sends nothing; only asks which of our addresses would be used
            a.address = s.getsockname()[0]
    colours, order = patches()
    with to_ourselves() as path:
        phone = Phone(a.address, a.port)
        print(f"open http://{a.address}:{a.port} on the phone", flush=True)
        raw = Raw(path)
        try:
            ms, gain = wait_for_phone(phone, raw, a.patience)
            print(f"  recording at {ms:.2f} ms, gain {gain:.2f}", flush=True)
            index, seen, full = [], [], []
            for i, k in enumerate([*order, -1]):
                for q in ([-1] if i % 12 == 0 and k >= 0 else []) + [k]:
                    if not phone.show((1, 1, 1) if q < 0 else colours[q]):
                        print(f"  the phone missed colour {q}")
                        continue
                    x = raw.frames(5)
                    index.append(q)
                    seen.append([grid(f) for f in x])
                    if q < 0:
                        full.append(x[0])
            np.savez(a.out, P=np.array(colours), idx=np.array(index), g=np.array(seen, np.float32), ms=ms, gain=gain, full=np.stack(full))
            phone.show((0, 0.35, 0), "Done. You can take the phone away.")
            white = np.array([np.mean(s, 0)[4:8, 6:10].mean((0, 1)) for q, s in zip(index, seen) if q < 0]) - 42
            print(f"saved {a.out}: {len(index)} colours, white drifted by {100 * abs(white / white[0] - 1).max():.1f}% at most")
            time.sleep(1)
        finally:
            raw.close()


if __name__ == "__main__":
    main()
