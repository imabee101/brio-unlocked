#!/usr/bin/env python3
"""docs/before-after.jpg: one simulated scene, left half a single frame, right half the finished picture; details from both below"""
import sys

import simulate
from PIL import Image, ImageDraw, ImageFont

_, plain, done = (Image.fromarray(a.astype("uint8")).crop((90, 60, 1890, 880)) for a in simulate.run(24, 1.0))
w, h = plain.size
out = Image.new("RGB", (w, h + 12 + 420), (15, 23, 42))
out.paste(plain.crop((0, 0, w // 2, h)), (0, 0))
out.paste(done.crop((w // 2, 0, w, h)), (w // 2, 0))
d = ImageDraw.Draw(out)
d.line((w // 2, 0, w // 2, h), fill="white", width=3)
for x, text, anchor in ((34, "One frame from the sensor", "ls"), (w - 34, "Brio Live", "rs")):
    b = d.textbbox((x, h - 34), text, ImageFont.load_default(30), anchor=anchor)
    d.rounded_rectangle((b[0] - 14, b[1] - 12, b[2] + 14, b[3] + 12), 10, fill=(15, 23, 42))
    d.text((x, h - 34), text, (248, 250, 252), ImageFont.load_default(30), anchor=anchor)
for i, (im, x, y) in enumerate(((plain, 20, 330), (done, 20, 330), (plain, 1020, 215), (done, 1020, 215))):
    out.paste(im.crop((x, y, x + 222, y + 210)).resize((444, 420), Image.LANCZOS), (i * 452, h + 12))
out.save(sys.argv[1] if len(sys.argv) > 1 else simulate.ROOT / "docs/before-after.jpg", quality=86, optimize=True)
