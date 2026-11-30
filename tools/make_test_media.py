#!/usr/bin/env python3
# Photo Box
# Copyright (C) 2026 Mike Seiler. SPDX-License-Identifier: AGPL-3.0-or-later (see LICENSE).
"""Make sample photos and a short video for tests and screenshots.

    python tools/make_test_media.py OUT_FOLDER [--count 12] [--big N]

Every image is drawn here: skies, hills, water, a sun. Each carries a made-up
date taken (EXIF) so the timeline has several years. One carries made-up GPS
so tests can prove viewing copies drop it. Nothing here comes from a real photo.
"""

from __future__ import annotations

import argparse
import random
import shutil
import subprocess
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

SCENES = [
    ("Lake at dawn", (255, 190, 140), (120, 170, 220), (40, 90, 70), "2019:07:14 06:12:00"),
    ("Back field", (170, 210, 255), (230, 240, 255), (90, 140, 60), "2019:08:02 14:40:10"),
    ("Cottage dock", (120, 180, 240), (200, 230, 255), (70, 110, 150), "2020:06:21 18:05:44"),
    ("First snow", (200, 210, 225), (240, 244, 250), (235, 238, 242), "2020:12:03 10:01:02"),
    ("Sugar shack", (150, 190, 230), (225, 235, 250), (120, 90, 60), "2021:03:28 12:30:00"),
    ("Harbour lights", (30, 40, 80), (90, 80, 140), (20, 30, 50), "2021:09:11 20:45:00"),
    ("Orchard", (160, 205, 250), (235, 245, 255), (60, 120, 50), "2022:09:30 16:20:00"),
    ("Grandma's garden", (180, 215, 250), (240, 248, 255), (80, 150, 80), "2023:05:19 11:11:11"),
    ("Bay at noon", (90, 160, 230), (190, 225, 255), (30, 110, 160), "2024:07:01 12:00:00"),
    ("Autumn trail", (240, 180, 120), (250, 220, 180), (150, 80, 30), "2025:10:12 15:00:00"),
    ("Skating rink", (150, 170, 200), (220, 230, 240), (230, 240, 250), "2026:01:24 13:30:00"),
    ("Spring rain", (120, 130, 150), (180, 190, 205), (70, 110, 80), "2026:04:18 09:45:00"),
]


def _font(size: int):
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def draw(title, sky_top, sky_bottom, ground, w=1600, h=1200, seed=0) -> Image.Image:
    rnd = random.Random(seed)
    im = Image.new("RGB", (w, h))
    d = ImageDraw.Draw(im)
    horizon = int(h * rnd.uniform(0.55, 0.68))
    for y in range(horizon):
        t = y / max(1, horizon)
        c = tuple(int(sky_top[i] * (1 - t) + sky_bottom[i] * t) for i in range(3))
        d.line([(0, y), (w, y)], fill=c)
    sx, sy, r = rnd.randint(w // 5, 4 * w // 5), rnd.randint(h // 10, horizon // 2), rnd.randint(50, 110)
    d.ellipse([sx - r, sy - r, sx + r, sy + r], fill=(255, 236, 170))
    for layer in range(3):
        shade = tuple(max(0, min(255, int(ground[i] * (0.75 + 0.15 * layer)))) for i in range(3))
        pts = [(0, h)]
        base = horizon + layer * 60
        for x in range(0, w + 80, 80):
            pts.append((x, base - rnd.randint(0, 120 - layer * 30)))
        pts.append((w, h))
        d.polygon(pts, fill=shade)
    font = _font(max(36, w // 28))
    d.text((48, h - 120), title, fill=(255, 255, 255), font=font, stroke_width=3, stroke_fill=(0, 0, 0))
    return im


def exif_for(when: str, gps: bool = False):
    exif = Image.Exif()
    exif[0x0110] = "Sample camera"
    sub = exif.get_ifd(0x8769)
    sub[36867] = when
    sub[36868] = when
    if gps:
        g = exif.get_ifd(0x8825)
        g[1] = "N"
        g[2] = (44.0, 34.0, 12.0)
        g[3] = "W"
        g[4] = (80.0, 56.0, 30.0)
    return exif


def make(out: Path, count: int, big: int) -> list[Path]:
    out.mkdir(parents=True, exist_ok=True)
    made = []
    for i in range(count):
        title, top, bottom, ground, when = SCENES[i % len(SCENES)]
        if i >= len(SCENES):
            when = f"20{10 + i % 15}:0{1 + i % 9}:1{i % 9} 1{i % 9}:00:00"
            title = f"{title} {i}"
        im = draw(title, top, bottom, ground, seed=i)
        name = f"IMG_{2000 + i:04d}.jpg"
        im.save(out / name, "JPEG", quality=88, exif=exif_for(when, gps=(i == 1)))
        made.append(out / name)
    png = draw("Map sketch", (210, 230, 250), (240, 248, 255), (120, 160, 120), w=1200, h=900, seed=99)
    png.save(out / "drawing.png")
    made.append(out / "drawing.png")
    for i in range(big):
        im = draw(f"Large sample {i}", (100, 150, 220), (220, 235, 250), (60, 120, 60), w=4032, h=3024, seed=1000 + i)
        grain = Image.effect_noise((4032, 3024), 40).convert("RGB")
        im = Image.blend(im, grain, 0.18)  # grain, so the file size is close to a real phone photo
        name = f"BIG_{i:05d}.jpg"
        im.save(out / name, "JPEG", quality=92, exif=exif_for(f"2024:0{1 + i % 9}:1{i % 9} 12:00:00"))
        made.append(out / name)
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg:
        clip = out / "VID_0001.mp4"
        subprocess.run(
            [
                ffmpeg, "-y", "-v", "error",
                "-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=30:duration=3",
                "-f", "lavfi", "-i", "sine=frequency=440:duration=3",
                "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest",
                "-metadata", "creation_time=2025-08-16T19:30:00Z",
                "-metadata", "location=+44.5700-080.9400/",
                str(clip),
            ],
            check=True,
        )
        made.append(clip)
    return made


def main(argv=None) -> int:
    p = argparse.ArgumentParser()
    p.add_argument("out")
    p.add_argument("--count", type=int, default=12)
    p.add_argument("--big", type=int, default=0, help="also make N large 12-megapixel photos")
    args = p.parse_args(argv)
    made = make(Path(args.out), args.count, args.big)
    print(f"Made {len(made)} sample files in {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
