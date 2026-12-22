#!/usr/bin/env python3
"""Colour calibration, step 2: from recordings to the numbers in the engine.   fit.py RUN1.npz [RUN2.npz ...]

Prints the colour matrix (engine/src/main.rs, COLOUR), the daylight white (engine/src/auto.rs, DAY) and how much red the lens loses
towards the corners (engine/shaders/colour.comp). Two runs show how far the result can be trusted. Needs numpy."""
import sys

import numpy as np

P3 = np.array([[0.4865709, 0.2656677, 0.1982173], [0.2289746, 0.6917385, 0.0792869], [0, 0.0451134, 1.0439444]])  # to XYZ
REC709 = np.array([[3.2404542, -1.5371385, -0.4985314], [-0.969266, 1.8760108, 0.041556], [0.0556434, -0.2040259, 1.0572252]])  # from XYZ


def linear(v):
    return np.where(v <= 0.04045, v / 12.92, ((v + 0.055) / 1.055) ** 2.4)


def load(path):
    """(camera colours with white = 1, true colours, white in sensor steps, white frames)"""
    z = np.load(path)
    colours, index, g = z["P"], z["idx"], z["g"].mean(1)
    g = g - np.mean([g[i] for i, q in enumerate(index) if q >= 0 and colours[q].max() == 0], 0)  # what the camera sees when the phone shows black
    g = np.stack([g[..., 1], (g[..., 0] + g[..., 3]) / 2, g[..., 2]], -1)[:, 4:8, 6:10].mean((1, 2))
    white = g[index < 0].mean(0)
    use = [i for i, q in enumerate(index) if q >= 0 and colours[q].max() > 0]
    return g[use] / white, np.array([linear(colours[index[i]]) @ (REC709 @ P3).T for i in use]), white, z["full"]


def lab(rgb):
    x = rgb @ np.linalg.inv(REC709).T / np.array([0.95047, 1, 1.08883])
    f = np.where(x > 0.008856, np.cbrt(np.maximum(x, 1e-9)), 7.787 * x + 16 / 116)
    return np.stack([116 * f[:, 1] - 16, 500 * (f[:, 0] - f[:, 1]), 200 * (f[:, 1] - f[:, 2])], -1)


def error(camera, true, m):
    return np.sqrt(((lab(camera @ m.T) - lab(true)) ** 2).sum(1))


def solve(camera, true):
    """Rows sum to 1, so white stays white; relative weights, so dark colours count too"""
    w = 1 / (0.05 + true.max(1))
    a = np.stack([camera[:, 0] - camera[:, 1], camera[:, 2] - camera[:, 1]], -1) * w[:, None]
    m = np.zeros((3, 3))
    for k in range(3):
        r, b = np.linalg.lstsq(a, (true[:, k] - camera[:, 1]) * w, rcond=None)[0]
        m[k] = r, 1 - r - b, b
    return m


def main(paths):
    np.set_printoptions(suppress=True, linewidth=160)
    runs = [load(p) for p in paths]
    for p, (_, _, white, _) in zip(paths, runs):
        print(f"{p}: white is ln(red/green) {np.log(white[0] / white[1]):.3f}, ln(blue/green) {np.log(white[2] / white[1]):.3f}")
    if len(runs) > 1 and len(runs[0][0]) == len(runs[1][0]):
        d = abs(runs[0][0] - runs[1][0])
        print(f"run 1 against run 2: typically {100 * np.median(d):.2f}% of white apart, {100 * d.max():.2f}% at worst")
    camera, true = (np.concatenate([r[i] for r in runs]) for i in (0, 1))
    keep = camera[:, 1] > 0.004
    camera, true = camera[keep], true[keep]
    m = solve(camera, true)
    print(f"colour error (CIE 1976) with all patches as shown: mean {error(camera, true, m).mean():.2f}")
    # A phone's dark steps are not exact: let every patch have its own brightness and fit the colour alone
    for _ in range(30):
        seen = camera @ m.T
        s = np.clip((seen * true).sum(1) / np.maximum((true * true).sum(1), 1e-9), 0.2, 1.6)[:, None]
        m = solve(camera, true * s)
    e = error(camera, true * s, m)
    print(f"with free patch brightness: mean {e.mean():.2f}, median {np.median(e):.2f}, worst {e.max():.1f}\nCOLOUR\n{m.round(4)}")
    full = np.concatenate([r[3] for r in runs]).astype(np.float32).mean(0) - 42.4
    area = lambda j, i: full[j:1432:2, i::2][:708, :1040].reshape(12, 59, 16, 65).mean((1, 3))  # noqa: E731
    ratio = area(0, 1) / (area(0, 0) + area(1, 1))
    print(f"red against green, change from the middle in % (true only where the phone covered the view)\n{(100 * ratio / ratio[5:7, 7:9].mean() - 100).round(1)}")


if __name__ == "__main__":
    main(sys.argv[1:]) if len(sys.argv) > 1 else sys.exit(__doc__)
