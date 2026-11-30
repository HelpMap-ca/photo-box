#!/usr/bin/env python3
# Photo Box
# Copyright (C) 2026 Mike Seiler. SPDX-License-Identifier: AGPL-3.0-or-later (see LICENSE).
"""Start a fresh Box and walk the real screens in a phone-sized browser.

    python tests/run_browser_walk.py [--out docs/screens]

Needs Node and Edge or Chrome. Writes a screenshot of every screen at phone
and desktop width.
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tests.helpers import ROOT, Running, ensure_samples, temp_root, wipe  # noqa: E402


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--out", default=str(ROOT / "docs" / "screens"))
    args = p.parse_args()
    node = shutil.which("node")
    if not node:
        print("SKIP Node is not installed")
        return 0
    samples = ensure_samples()
    tmp = temp_root("pb-walk-")
    run = Running(tmp / "box", home=True)
    try:
        done = subprocess.run(
            [node, str(ROOT / "tests" / "browser" / "walk.mjs"), "--base", f"http://127.0.0.1:{run.port}", "--setup", f"http://127.0.0.1:{run.setup_port}/",
             "--samples", str(samples), "--out", args.out],
            timeout=600,
        )
        return done.returncode
    finally:
        run.stop()
        wipe(tmp)


if __name__ == "__main__":
    sys.exit(main())
