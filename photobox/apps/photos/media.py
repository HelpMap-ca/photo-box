# Photo Box
# Copyright (C) 2026 Mike Seiler. SPDX-License-Identifier: AGPL-3.0-or-later (see LICENSE).
"""Reading photos and videos, and making viewing copies.

Viewing copies never carry the original's metadata (camera, location).
Pillow reads most photos; ffmpeg and ffprobe read video and HEIC.
"""

from __future__ import annotations

import datetime as _dt
import json
import os
import shutil
import subprocess
import time
from pathlib import Path

from PIL import Image, ImageOps, UnidentifiedImageError

SIZES = {"t": 480, "v": 2048}
HEIF_BRANDS = {"heic", "heix", "heim", "heis", "hevc", "mif1", "msf1", "avif"}
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0


def tool(name: str) -> str | None:
    return shutil.which(name)


def _run(args: list, timeout: int) -> subprocess.CompletedProcess:
    return subprocess.run(
        [str(a) for a in args], capture_output=True, timeout=timeout, creationflags=_NO_WINDOW, check=False
    )


def _valid_taken(value: str | None) -> str | None:
    if not value:
        return None
    try:
        when = _dt.datetime.fromisoformat(value)
    except ValueError:
        return None
    if not (1900 <= when.year <= _dt.date.today().year + 1):
        return None
    return when.strftime("%Y-%m-%dT%H:%M:%S")


def _exif_date(raw) -> str | None:
    if not raw:
        return None
    text = str(raw).strip().strip("\x00")
    if len(text) < 19:
        return None
    return _valid_taken(text[:4] + "-" + text[5:7] + "-" + text[8:10] + "T" + text[11:19])


def probe_image(path: Path) -> dict | None:
    try:
        with Image.open(path) as im:
            width, height = im.size
            fmt = im.format
            exif = im.getexif()
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        return None
    taken = None
    has_gps = False
    if exif:
        if exif.get(274, 1) in (5, 6, 7, 8):
            width, height = height, width
        try:
            sub = exif.get_ifd(0x8769)
        except Exception:
            sub = {}
        taken = _exif_date(sub.get(36867) or sub.get(36868) or exif.get(306))
        try:
            gps = exif.get_ifd(0x8825)
            has_gps = bool(gps and (2 in gps or 4 in gps))
        except Exception:
            has_gps = False
    return {"kind": "image", "format": fmt, "width": width, "height": height, "taken": taken, "has_gps": has_gps}


def probe_av(path: Path) -> dict | None:
    ffprobe = tool("ffprobe")
    if not ffprobe:
        return None
    try:
        done = _run([ffprobe, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", path], timeout=30)
        data = json.loads(done.stdout or b"{}")
    except (subprocess.TimeoutExpired, ValueError, OSError):
        return None
    fmt = data.get("format") or {}
    streams = [s for s in data.get("streams") or [] if s.get("codec_type") == "video"]
    if not streams:
        return None
    tags = {k.lower(): v for k, v in (fmt.get("tags") or {}).items()}
    brand = str(tags.get("major_brand", "")).strip().lower()
    name = str(fmt.get("format_name", ""))
    stream = max(streams, key=lambda s: (s.get("width") or 0) * (s.get("height") or 0))
    width, height = stream.get("width"), stream.get("height")
    rotation = 0
    for side in stream.get("side_data_list") or []:
        if "rotation" in side:
            rotation = abs(int(side["rotation"])) % 360
    if (stream.get("tags") or {}).get("rotate"):
        rotation = abs(int(stream["tags"]["rotate"])) % 360
    if rotation in (90, 270) and width and height:
        width, height = height, width
    try:
        duration = float(fmt.get("duration") or 0)
    except ValueError:
        duration = 0.0
    is_still = brand in HEIF_BRANDS or "heif" in name or name in ("image2", "png_pipe", "jpeg_pipe") or duration < 0.05
    created = tags.get("creation_time") or (stream.get("tags") or {}).get("creation_time")
    taken = _valid_taken(str(created).replace("Z", "")[:19]) if created else None
    has_gps = any("location" in k for k in tags)
    return {
        "kind": "image" if is_still else "video",
        "format": name,
        "width": width,
        "height": height,
        "taken": taken,
        "duration_ms": int(duration * 1000) if not is_still else None,
        "has_gps": has_gps,
    }


def inspect(path: Path, hint: dict) -> dict:
    info = probe_image(path) or probe_av(path) or {"kind": "other"}
    taken = info.get("taken")
    if not taken and hint.get("modified"):
        try:
            taken = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(int(hint["modified"]) / 1000))
            taken = _valid_taken(taken)
        except (OverflowError, OSError, ValueError):
            taken = None
    meta = {
        "kind": info.get("kind", "other"),
        "taken": taken,
        "width": info.get("width"),
        "height": info.get("height"),
        "duration_ms": info.get("duration_ms"),
        "has_gps": bool(info.get("has_gps")),
    }
    return {"placed_on": taken[:10] if taken else None, "meta": meta}


def _open_still(src: Path, kind: str, duration_ms: int | None, scratch: Path):
    if kind == "image":
        try:
            im = Image.open(src)
            im.load()
            return im
        except (UnidentifiedImageError, OSError, ValueError, SyntaxError, Image.DecompressionBombError):
            pass
    ffmpeg = tool("ffmpeg")
    if not ffmpeg:
        return None
    args = [ffmpeg, "-y", "-v", "error"]
    if kind == "video" and (duration_ms or 0) > 1500:
        args += ["-ss", "1"]
    args += ["-i", src, "-frames:v", "1", "-update", "1", scratch]
    try:
        _run(args, timeout=120)
    except subprocess.TimeoutExpired:
        return None
    if not scratch.exists():
        return None
    try:
        im = Image.open(scratch)
        im.load()
        return im
    except (UnidentifiedImageError, OSError):
        return None


def make_still(src: Path, dest: Path, size: str, kind: str, duration_ms: int | None = None) -> bool:
    """A JPEG copy with the long edge at most SIZES[size], turned the right way up,
    with no metadata."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    scratch = dest.with_name(dest.name + ".src.png")
    tmp = dest.with_name(dest.name + ".tmp.jpg")
    im = None
    try:
        im = _open_still(src, kind, duration_ms, scratch)
        if im is None:
            return False
        im = ImageOps.exif_transpose(im)
        if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
            im = im.convert("RGBA")
            back = Image.new("RGB", im.size, (255, 255, 255))
            back.paste(im, mask=im.split()[-1])
            im = back
        elif im.mode != "RGB":
            im = im.convert("RGB")
        edge = SIZES[size]
        im.thumbnail((edge, edge), Image.LANCZOS)
        im.save(tmp, "JPEG", quality=82, optimize=True, progressive=True)
        os.replace(tmp, dest)
        return True
    except Exception:
        return False
    finally:
        if im is not None:
            try:
                im.close()
            except Exception:
                pass
        for p in (scratch, tmp):
            try:
                p.unlink()
            except FileNotFoundError:
                pass


def make_playable(src: Path, dest: Path) -> bool:
    """Repackage a video as MP4 without its metadata (including any location).
    The picture and sound are copied as they are; nothing is converted."""
    ffmpeg = tool("ffmpeg")
    if not ffmpeg:
        return False
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.stem + ".tmp.mp4")
    args = [
        ffmpeg, "-y", "-v", "error", "-i", src,
        "-map", "0:v:0", "-map", "0:a:0?", "-c", "copy",
        "-map_metadata", "-1", "-map_chapters", "-1",
        "-movflags", "+faststart", "-f", "mp4", tmp,
    ]
    try:
        done = _run(args, timeout=1800)
    except subprocess.TimeoutExpired:
        tmp.unlink(missing_ok=True)
        return False
    if done.returncode != 0 or not tmp.exists() or tmp.stat().st_size == 0:
        tmp.unlink(missing_ok=True)
        return False
    os.replace(tmp, dest)
    return True
