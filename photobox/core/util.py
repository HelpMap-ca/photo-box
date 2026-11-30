# Photo Box
# Copyright (C) 2026 Mike Seiler. SPDX-License-Identifier: AGPL-3.0-or-later (see LICENSE).
"""Small helpers: canonical JSON, ids, time, safe file writes, safe file names."""

from __future__ import annotations

import base64
import datetime as _dt
import hashlib
import json
import os
import re
import secrets
import unicodedata
from pathlib import Path

ZERO_HASH = "sha256:" + "0" * 64
ID_RE = re.compile(r"^[a-z]{2,8}-[a-z2-7]{16}$")
HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


# ----- canonical JSON -------------------------------------------------------

def canonical(value) -> bytes:
    """The exact bytes a signature covers.

    Object keys sorted, no spaces, UTF-8, no floats that are not whole.
    The same rule as map.ca's Downloadable manifests (ADR 0073): keys sorted,
    arrays kept in order, no insignificant whitespace. Photo Box keeps every
    key in a signed record to plain ASCII, so the Python and JavaScript sort
    orders agree.
    """
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")


# ----- ids and time ---------------------------------------------------------

def new_id(prefix: str) -> str:
    """A random id such as acct-k3j5x2m7q4w6e8r2 (80 bits)."""
    raw = base64.b32encode(secrets.token_bytes(10)).decode("ascii").lower()
    return f"{prefix}-{raw}"


def is_id(value, prefix: str | None = None) -> bool:
    if not isinstance(value, str) or not ID_RE.match(value):
        return False
    return prefix is None or value.startswith(prefix + "-")


def now() -> str:
    return _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_time(value: str) -> _dt.datetime:
    return _dt.datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=_dt.timezone.utc)


def add_seconds(value: str, seconds: float) -> str:
    return (parse_time(value) + _dt.timedelta(seconds=seconds)).strftime("%Y-%m-%dT%H:%M:%SZ")


def age_seconds(value: str) -> float:
    return (_dt.datetime.now(_dt.timezone.utc) - parse_time(value)).total_seconds()


def is_date(value) -> bool:
    if not isinstance(value, str) or not DATE_RE.match(value):
        return False
    try:
        _dt.date.fromisoformat(value)
        return True
    except ValueError:
        return False


# ----- hashing --------------------------------------------------------------

def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def hash_file(path: Path, chunk: int = 1 << 20) -> tuple[str, int]:
    h = hashlib.sha256()
    size = 0
    with open(path, "rb") as f:
        while True:
            block = f.read(chunk)
            if not block:
                break
            h.update(block)
            size += len(block)
    return h.hexdigest(), size


# ----- safe writes ----------------------------------------------------------

def atomic_write(path: Path, data: bytes) -> None:
    """Write to a temporary file, flush it to disk, then rename over the target.

    A crash leaves either the old file or the new one, never half of either.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{secrets.token_hex(4)}.tmp")
    with open(tmp, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def write_json(path: Path, value) -> None:
    text = json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    atomic_write(path, text.encode("utf-8"))


def read_json(path: Path, default=None):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return default


def append_line(path: Path, line: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "ab") as f:
        f.write(line.rstrip(b"\n") + b"\n")
        f.flush()
        os.fsync(f.fileno())


# ----- names and paths ------------------------------------------------------

_WINDOWS_RESERVED = {"con", "prn", "aux", "nul"} | {f"com{i}" for i in range(1, 10)} | {
    f"lpt{i}" for i in range(1, 10)
}
_BAD_CHARS = set('<>:"/\\|?*')


def clean_name(name: str, fallback: str = "file") -> str:
    """Turn a name sent by a browser into a safe file name for any system.

    Keeps the last path part only, removes control and reserved characters,
    leading and trailing dots and spaces, and Windows device names.
    """
    name = unicodedata.normalize("NFC", str(name or ""))
    name = name.replace("\\", "/").split("/")[-1]
    name = "".join("_" if (ord(c) < 32 or ord(c) == 127 or c in _BAD_CHARS) else c for c in name)
    name = name.strip().strip(".").strip()
    if not name:
        name = fallback
    stem, dot, ext = name.rpartition(".")
    if not dot or not stem:
        stem, ext = name, ""
    ext = "".join(c for c in ext if c.isalnum())[:12]
    if stem.split(".")[0].strip().lower() in _WINDOWS_RESERVED:
        stem = "_" + stem
    stem = stem[:100].rstrip(" .") or fallback
    return f"{stem}.{ext}" if ext else stem


def inside(base: Path, candidate: Path) -> bool:
    """True when candidate, fully resolved, sits under base."""
    try:
        return Path(candidate).resolve().is_relative_to(Path(base).resolve())
    except (OSError, ValueError):
        return False


def clean_text(value, limit: int, allow_newlines: bool = False) -> str:
    text = unicodedata.normalize("NFC", str(value or ""))
    keep = []
    for c in text:
        if c == "\n" and allow_newlines:
            keep.append(c)
        elif ord(c) >= 32 and ord(c) != 127:
            keep.append(c)
    return "".join(keep).strip()[:limit]


def b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def unb64(text: str) -> bytes:
    return base64.b64decode(text.encode("ascii"), validate=True)
