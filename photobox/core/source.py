# Photo Box
# Copyright (C) 2026 Mike Seiler. SPDX-License-Identifier: AGPL-3.0-or-later (see LICENSE).
"""The Box serves its own source code (GNU AGPL section 13).

Anyone who uses a Box over a network can download the exact program it runs,
from the Box itself, with no outside service. A host who changes the code
offers their changed version this way without doing anything.
"""

from __future__ import annotations

import tempfile
import threading
import zipfile
from pathlib import Path

from photobox import VERSION

PROGRAM = Path(__file__).resolve().parents[2]
INCLUDE = ("photobox.py", "LICENSE", "README.md", ".gitignore")
FOLDERS = ("photobox", "web", "tools", "tests", "docs")
SKIP_PARTS = {"__pycache__", "screens", ".git"}
SKIP_SUFFIXES = {".pyc", ".tmp"}
_lock = threading.Lock()
_built: Path | None = None


def files() -> list[Path]:
    out = [PROGRAM / n for n in INCLUDE if (PROGRAM / n).is_file()]
    for folder in FOLDERS:
        base = PROGRAM / folder
        if not base.exists():
            continue
        for p in sorted(base.rglob("*")):
            if p.is_file() and not (SKIP_PARTS & set(p.relative_to(PROGRAM).parts)) and p.suffix not in SKIP_SUFFIXES:
                out.append(p)
    return out


def source_zip() -> tuple[Path, str]:
    """Build the zip once per run of the Box (the code does not change while it runs)."""
    global _built
    name = f"photo-box-{VERSION}-source.zip"
    with _lock:
        if _built is None or not _built.exists():
            target = Path(tempfile.gettempdir()) / f"photo-box-{VERSION}-source-{id(_lock)}.zip"
            with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as z:
                for p in files():
                    z.write(p, f"photo-box-{VERSION}/{p.relative_to(PROGRAM).as_posix()}")
            _built = target
        return _built, name
