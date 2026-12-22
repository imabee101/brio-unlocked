#!/usr/bin/env python3
"""Picture quality without a camera: draws a scene, turns it into what this sensor would send (optics, colour filter, measured
noise, 10-bit packing), runs the real engine on it and compares with the noise-free truth.

  simulate.py check            fail if the picture got worse than the limits below (used by the automatic tests)
  simulate.py table            numbers for several light levels
  simulate.py picture DIR      before/after pictures for the README
Needs numpy and pillow. ENGINE=path picks another engine, OPTIONS="--denoise 2" is added to its arguments."""
import math
import os
import pathlib
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = pathlib.Path(__file__).resolve().parent.parent
ENGINE = os.environ.get("ENGINE", str(ROOT / "engine/target/release/brio-live"))
W, H = 2088, 1438
BLACK = np.array([[42.75, 42.55], [42.45, 42.7]])
GAIN, MS = 4.0, 33.0
# linear Rec.709 -> this sensor under daylight: the engine's measured colour matrix and white balance, backwards
MATRIX = np.array([[2.2119, -1.2184, 0.0065], [-0.3539, 1.7135, -0.3596], [-0.1419, -0.9238, 2.0657]])
TO_CAMERA = np.diag([1 / 1.538, 1, 1 / 1.668]) @ np.linalg.inv(MATRIX)
# the 24 patches of the common colour test card, sRGB
CARD = """735244 c29682 627a9d 576c43 8580b1 67bdaa d67e2c 505ba6 c15a63 5e3c6c 9dbc40 e0a32e
383d96 469449 af363c e7c71f bb5695 0885a1 f3f3f2 c8c8c8 a0a0a0 7a7a79 555555 343434""".split()
BOOKS = [("LOW LIGHT", "b3261e", 118, 560), ("RAW 10 BIT", "0f5e9c", 96, 610), ("NOISE", "e8b321", 84, 500), ("COLOUR", "2e7d32", 110, 590), ("MOTION", "6a3fa0", 90, 540), ("SHADOWS", "20242b", 104, 575), ("2088 x 1440", "d9d4c7", 92, 520)]
SWING_AT, SWING_R = (1500, 640), 150


def linear(srgb):
    v = np.asarray(srgb, np.float32) / 255
    return np.where(v <= 0.04045, v / 12.92, ((v + 0.055) / 1.055) ** 2.4).astype(np.float32)


def rgb(h):
    return tuple(int(h[i : i + 2], 16) for i in (0, 2, 4))


def draw_scene():
    """Everything that stands still, linear light, 1.0 = white paper"""
    im = Image.new("RGB", (W, H), (150, 143, 134))
    d = ImageDraw.Draw(im)
    font = ImageFont.load_default
    d.rectangle((0, 1000, W, H), fill=(150, 104, 70))  # table
    for i in range(14):
        y = 1010 + int(i * i * 2.3)
        d.line((0, y, W, y + 6), fill=(138, 95, 63), width=3)
    x = 120
    for title, colour, w, h in BOOKS:
        c = rgb(colour)
        d.rectangle((x, 1000 - h, x + w, 1000), fill=c)
        d.rectangle((x + w - 5, 1000 - h, x + w, 1000), fill=tuple(int(v * 0.6) for v in c))
        ink = (245, 240, 228) if sum(c) < 420 else (30, 30, 30)
        t = Image.new("L", (h, w), 0)
        td = ImageDraw.Draw(t)
        td.text((h // 2, w // 2 - 6), title, 255, font(52), anchor="mm")
        td.text((h // 2, w - 14), "a field guide, second edition", 200, font(17), anchor="mm")
        t = t.rotate(90, expand=True)
        im.paste(Image.new("RGB", t.size, ink), (x, 1000 - h), t)
        d.line((x + 6, 1000 - h + 24, x + w - 10, 1000 - h + 24), fill=ink, width=3)
        x += w + 4
    x0, y0, s = 930, 700, 66
    d.rounded_rectangle((x0 - 16, y0 - 16, x0 + 6 * s + 8, y0 + 4 * s + 34), 10, fill=(24, 24, 24))
    for i, c in enumerate(CARD):
        x, y = x0 + i % 6 * s, y0 + i // 6 * s
        d.rectangle((x, y, x + s - 9, y + s - 9), fill=rgb(c))
    d.text((x0, y0 + 4 * s + 2), "24 COLOURS", (210, 210, 210), font(20))
    d.rectangle((1690, 760, 2060, 1000), fill=(236, 232, 222))  # printed page: ever smaller text and finer lines
    for i, size in enumerate((34, 28, 22, 18, 14)):
        d.text((1712, 770 + sum((34, 28, 22, 18, 14)[:i]) + i * 8), "Crisp to the edge 0123", (25, 25, 30), font(size))
    for k, step in enumerate((8, 6, 4, 3)):
        for i in range(14):
            d.rectangle((1712 + k * 84 + i * step // 1, 945, 1712 + k * 84 + i * step + step // 2 - 1, 990), fill=(25, 25, 30)) if i * step < 60 else None
    out = linear(im)
    yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
    lamp = np.hypot(xx - 1180, yy - 330)
    out *= (0.30 + 0.9 * np.exp(-((lamp / 700) ** 2)))[..., None]
    out += np.exp(-lamp / 60)[..., None] * np.array([1.6, 1.35, 1.0], np.float32)  # glow
    out[lamp < 46] = np.array([60, 52, 42], np.float32)  # far brighter than the sensor can take
    return out


def draw_card():
    """The thing that moves: a printed round card, linear light and coverage"""
    n = SWING_R * 2 + 20
    im = Image.new("RGB", (n * 2, n * 2), (240, 236, 226))
    d = ImageDraw.Draw(im)
    for i, c in enumerate(("c0392b", "e67e22", "f1c40f", "27ae60", "2980b9", "8e44ad")):
        d.pieslice((60, 60, n * 2 - 60, n * 2 - 60), i * 60, i * 60 + 60, fill=rgb(c))
    d.ellipse((190, 190, n * 2 - 190, n * 2 - 190), fill=(240, 236, 226))
    d.text((n, n - 26), "MOVING", (20, 20, 25), ImageFont.load_default(62), anchor="mm")
    d.text((n, n + 34), "TARGET", (20, 20, 25), ImageFont.load_default(46), anchor="mm")
    a = Image.new("L", im.size, 0)
    ImageDraw.Draw(a).ellipse((20, 20, n * 2 - 20, n * 2 - 20), fill=255)
    return im, a


def pose(frame, speed):
    """A pendulum. speed 1 = 1.1 swings a second over a fifth of the picture"""
    t = 2 * math.pi * 1.1 * frame / 30
    return 210 * speed * math.sin(t), 16 * speed * math.cos(2 * t), 22 * speed * math.sin(t + 0.6)


def render(scene, card, frame, speed, steps=12):
    """One exposure, motion blur included: linear light averaged over the time the shutter is open"""
    if speed == 0:
        steps = 1
    out = np.zeros_like(scene)
    im, a = card
    size = SWING_R * 2 + 20
    for k in range(steps):
        dx, dy, turn = pose(frame + (k / max(steps - 1, 1) - 0.5) * 0.98, speed)
        m = im.rotate(turn, Image.BICUBIC).resize((size, size), Image.LANCZOS)
        c = a.rotate(turn, Image.BICUBIC).resize((size, size), Image.LANCZOS)
        fx, fy = SWING_AT[0] + dx, SWING_AT[1] - 60 + dy
        x, y = int(fx) - size // 2, int(fy) - size // 2
        move = (1, 0, -(fx - int(fx)), 0, 1, -(fy - int(fy)))
        m, c = m.transform(m.size, Image.AFFINE, move, Image.BILINEAR), c.transform(c.size, Image.AFFINE, move, Image.BILINEAR)
        al = np.asarray(c, np.float32)[..., None] / 255
        part = scene.copy()
        part[y : y + size, x : x + size] = part[y : y + size, x : x + size] * (1 - al) + linear(m) * al * 0.75
        out += part
    return out / steps


def expose(light, level):
    """Linear light -> sensor steps without noise. level: steps that white paper in full lamp light gives in green"""
    soft = np.stack([np.asarray(Image.fromarray(light[..., i]).filter(ImageFilter.GaussianBlur(0.6))) if light.dtype == np.uint8 else blur(light[..., i]) for i in range(3)], -1)
    cam = np.maximum(soft @ TO_CAMERA.T.astype(np.float32), 0) * level
    raw = np.empty((H, W), np.float32)
    for (j, i), c in {(0, 0): 1, (0, 1): 0, (1, 0): 2, (1, 1): 1}.items():
        raw[j::2, i::2] = cam[j::2, i::2, c] + BLACK[j, i]
    return raw


def blur(a, s=0.55):
    """The lens: slightly soft"""
    k = np.exp(-np.arange(-2, 3) ** 2 / (2 * s * s))
    k = (k / k.sum()).astype(np.float32)
    for axis in (0, 1):
        p = np.pad(a, [(2, 2) if x == axis else (0, 0) for x in (0, 1)], "edge")
        a = sum(k[i] * np.take(p, range(i, i + a.shape[axis]), axis) for i in range(5))
    return a


def noisy(raw, seed):
    """Measured on the real sensor: shot and read noise per pixel, and a small random offset per row"""
    r = np.random.default_rng(seed)
    signal = np.maximum(raw - 42.6, 0)
    v = np.sqrt(0.118 * GAIN * signal + 0.35 + 0.137 * GAIN**2)
    return raw + r.standard_normal(raw.shape, np.float32) * v + r.normal(0, 0.3, (H, 1)).astype(np.float32)


def pack(raw):
    """10-bit pixels -> the camera's link lines (4 pixels in 5 bytes, 2612 bytes a line) -> USB words (3 x 10 bit in 4 bytes)"""
    x = np.clip(np.round(raw), 0, 1023).astype(np.uint16).reshape(H, -1, 4)
    line = np.zeros((1440, 2612), np.uint8)
    q = np.empty((H, W // 4, 5), np.uint8)
    q[..., :4] = x >> 2
    q[..., 4] = sum((x[..., i] & 3) << 2 * i for i in range(4))
    line[:H, :2610] = q.reshape(H, -1)
    b = line.ravel()
    b = b[: len(b) // 5 * 5].reshape(-1, 5).astype(np.uint16)
    w = np.stack([b[:, i] << 2 | b[:, 4] >> 2 * i & 3 for i in range(4)], -1).ravel()
    w = w[: len(w) // 3 * 3].reshape(-1, 3)
    o = np.empty((len(w), 4), np.uint8)
    o[:, :3] = w >> 2
    o[:, 3] = sum((w[:, i] & 3) << 2 * i for i in range(3))
    out = np.zeros(2088 * 1440 * 4 // 3, np.uint8)
    out[: min(o.size, out.size)] = o.ravel()[: out.size]
    return out


def engine(frames, *options):
    """Runs the engine over the frames and returns the last picture"""
    with tempfile.TemporaryDirectory(dir="/dev/shm" if os.path.isdir("/dev/shm") else None) as d:
        np.save(f"{d}/in.npy", np.stack(frames))
        args = [ENGINE, "--file", f"{d}/in.npy", "--ms", str(MS), "--gain", str(GAIN), "--serial", "none", "--out", f"{d}/out.png", *options, *os.environ.get("OPTIONS", "").split()]
        r = subprocess.run(args, capture_output=True, text=True, check=False)
        if r.returncode:
            sys.exit(f"the engine failed: {r.stderr[-800:]}")
        return np.asarray(Image.open(f"{d}/out.png").convert("RGB")).astype(np.float32)


PLAIN = ("--denoise", "0.01", "--chroma", "0.01", "--merge", "1")  # the same colours and tones, but no noise processing at all


COUNT = int(os.environ.get("FRAMES", 24))


def run(level, speed, count=COUNT):
    """(truth, one plain frame, finished picture)"""
    scene, card = draw_scene(), draw_card()
    with ThreadPoolExecutor(8) as pool:
        clean = list(pool.map(lambda f: expose(render(scene, card, f, speed), level), range(count) if speed else [0]))
        if not speed:
            clean *= count
        seen = list(pool.map(lambda a: pack(noisy(*a)), zip(clean, range(count))))
    # Every run gets the same number of frames, so that exposure and white balance end up in the same place
    return engine([pack(c) for c in clean[-1:]] * count, *PLAIN), engine(seen, *PLAIN), engine(seen)


def parts(frame, speed):
    """Places to compare, in the finished picture: the moving card, and still print, colours and books"""
    dx, dy, _ = pose(frame, speed)
    f = 1920 / W
    x, y = (SWING_AT[0] + dx) * f, (SWING_AT[1] - 60 + dy - 133) * f
    r = SWING_R * f * 0.9
    still = np.zeros((1080, 1920), bool)
    still[int(300 * 1) : 800, 100:1290] = True
    still[int((760 - 133) * f) : int((1000 - 133) * f), int(1720 * f) : int(2010 * f)] = True
    yy, xx = np.mgrid[0:1080, 0:1920]
    return {"still": still, "moving": np.hypot(xx - x, yy - y) < r}


def quality(truth, picture, where):
    """Signal to noise in dB; brighter or darker overall does not count, only what is wrong with the picture"""
    d = (picture - truth)[where]
    d = d - d.mean(0)
    return 20 * math.log10(255 / math.sqrt(float((d**2).mean())))


def table(levels=((160, "lamp-lit room"), (50, "evening"), (16, "one small lamp"))):
    rows = []
    for level, name in levels:
        truth, plain, done = run(level, 1.0)
        where = parts(COUNT - 1, 1.0)
        rows.append((name, *(quality(truth, p, where[k]) for k in ("still", "moving") for p in (plain, done))))
        print("%-15s still %.1f -> %.1f dB   moving %.1f -> %.1f dB" % rows[-1], flush=True)
    return rows


def check():
    limits = {160: (7.0, 6.0), 16: (6.0, 7.0)}  # at least this much better than a plain frame, in dB: still, moving
    ok = True
    for (level, need), row in zip(limits.items(), table([(k, f"level {k}") for k in limits])):
        gains = row[2] - row[1], row[4] - row[3]
        if any(g < n for g, n in zip(gains, need)):
            ok = False
            print(f"level {level}: gained {gains[0]:.1f} and {gains[1]:.1f} dB, expected at least {need}")
    print("picture quality is as expected" if ok else "PICTURE QUALITY GOT WORSE")
    return 0 if ok else 1


def picture(out):
    out = pathlib.Path(out)
    out.mkdir(parents=True, exist_ok=True)
    for name, a in zip(("truth", "plain", "done"), run(24, 1.0)):
        Image.fromarray(a.astype(np.uint8)).save(out / f"{name}.png")


if __name__ == "__main__":
    match sys.argv[1:]:
        case ["check"]:
            sys.exit(check())
        case ["table"]:
            table()
        case ["picture", where]:
            picture(where)
        case _:
            sys.exit(__doc__)
