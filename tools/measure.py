#!/usr/bin/env python3
# Photo Box
# Copyright (C) 2026 Mike Seiler. SPDX-License-Identifier: AGPL-3.0-or-later (see LICENSE).
"""Measure a Box on this machine, for docs/hardware-spec.md.

    python tools/measure.py --photos 100 [--keep]

Makes N 12-megapixel sample photos, starts a Box in its own process, uploads
them over HTTP in 4 MB pieces, waits for viewing copies, runs a check, and
reports: upload speed, space used by viewing copies and the index per 1,000
photos, the server's memory, check speed, and raw SHA-256 speed.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tests.helpers import Client, temp_root, wipe  # noqa: E402
from tools.make_test_media import make  # noqa: E402

MB = 1024 * 1024


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def memory(pid: int) -> dict:
    if os.name != "nt":
        return {}
    out = subprocess.run(
        ["powershell", "-NoProfile", "-Command", f"$p=Get-Process -Id {pid}; \"$($p.WorkingSet64) $($p.PeakWorkingSet64)\""],
        capture_output=True, text=True,
    ).stdout.split()
    return {"working_set_mb": round(int(out[0]) / MB, 1), "peak_mb": round(int(out[1]) / MB, 1)} if len(out) == 2 else {}


def folder_bytes(p: Path) -> int:
    return sum(f.stat().st_size for f in p.rglob("*") if f.is_file())


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--photos", type=int, default=100)
    ap.add_argument("--keep", action="store_true")
    args = ap.parse_args()
    tmp = temp_root("pb-measure-")
    media = tmp / "media"
    t0 = time.time()
    made = [p for p in make(media, 0, args.photos) if p.name.startswith("BIG_")]
    gen_s = time.time() - t0
    originals = sum(p.stat().st_size for p in made)
    port = free_port()
    box_root = tmp / "box"
    proc = subprocess.Popen([sys.executable, str(ROOT / "photobox.py"), "serve", "--root", str(box_root), "--port", str(port), "--quiet"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(100):
            try:
                socket.create_connection(("127.0.0.1", port), timeout=0.2).close()
                break
            except OSError:
                time.sleep(0.1)
        c = Client(port)
        r = c.post("/pb/1/setup", {"box_name": "Measure", "host_name": "Host", "passphrase": "measure passphrase",
                                   "storage_bytes": originals * 3 + 500 * MB, "host_allotment_bytes": originals * 2 + 100 * MB})
        assert r.status == 200, r
        mem_idle = memory(proc.pid)
        t0 = time.time()
        for p in made:
            res = c.upload(p, piece=4 * MB)
            assert res.status == 200, res
        upload_s = time.time() - t0
        mem_after_upload = memory(proc.pid)
        me = c.get("/pb/1/session").json["account"]["id"]
        cache = box_root / "cache" / me
        t0 = time.time()
        while time.time() - t0 < 900:
            if len(list(cache.glob("*.v.jpg"))) >= len(made):
                break
            time.sleep(0.5)
        copies_s = time.time() - t0
        mem_peak = memory(proc.pid)
        t0 = time.time()
        check = c.post("/pb/1/host/fixity?wait=1").json["result"]
        check_s = time.time() - t0
        cache_b = folder_bytes(box_root / "cache")
        index_b = sum(f.stat().st_size for f in box_root.glob("index.sqlite*"))
        meta_b = folder_bytes(box_root / "archives" / me / "meta") + sum(
            (box_root / "archives" / me / n).stat().st_size for n in ("manifest-sha256.txt", "tagmanifest-sha256.txt", "bag-info.txt")
        )
    finally:
        proc.terminate()
        proc.wait(10)
    buf = os.urandom(256 * MB)
    t0 = time.time()
    for _ in range(4):
        hashlib.sha256(buf).digest()
    sha_mb_s = (4 * 256) / (time.time() - t0)
    n = len(made)
    per_k = lambda b: round(b / n * 1000 / 1e9, 2)  # noqa: E731
    report = {
        "photos": n,
        "original_mb_each": round(originals / n / 1e6, 2),
        "generate_seconds": round(gen_s, 1),
        "upload_mb_per_s": round(originals / 1e6 / upload_s, 1),
        "viewing_copies_seconds_each": round(copies_s / n, 3) if copies_s < 900 else None,
        "viewing_copies_gb_per_1000_photos": per_k(cache_b),
        "index_and_lists_gb_per_1000_photos": per_k(index_b + meta_b),
        "check_mb_per_s": round(check["bytes"] / 1e6 / max(check_s, 0.001), 1),
        "check_ok": check["ok"],
        "sha256_mb_per_s_cpu": round(sha_mb_s),
        "server_memory": {"idle": mem_idle, "after_upload": mem_after_upload, "after_copies": mem_peak},
        "cpu": os.environ.get("PROCESSOR_IDENTIFIER", ""),
        "cores": os.cpu_count(),
    }
    print(json.dumps(report, indent=2))
    if not args.keep:
        wipe(tmp)
    return 0


if __name__ == "__main__":
    sys.exit(main())
