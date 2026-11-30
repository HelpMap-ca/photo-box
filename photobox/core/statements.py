# Photo Box
# Copyright (C) 2026 Mike Seiler. SPDX-License-Identifier: AGPL-3.0-or-later (see LICENSE).
"""The statement log: one append-only file of signed records, each carrying the
hash of the record before it, so a changed or removed line shows.

A record, written as one line of canonical JSON:

    {"v":1,"seq":7,"type":"terms","at":"2026-11-30T15:00:00Z","box":"box-...",
     "account":"acct-...","body":{...},"prev":"sha256:...","sig":"..."}

`sig` is Ed25519 over the canonical JSON of the record without `sig`.
`prev` is "sha256:" + SHA-256 of the previous line (without its newline).
The first record's `prev` is "sha256:" followed by 64 zeros.
Bodies never hold photo names, captions or album titles.
"""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path

from . import keys
from .util import ZERO_HASH, append_line, canonical, now, sha256_hex

TYPES = {
    "box-created",
    "box-settings",
    "account-opened",
    "invitation",
    "invitation-cancelled",
    "terms",
    "terms-proposal",
    "terms-declined",
    "terms-withdrawn",
    "co-host",
    "successor",
    "album-share",
    "host-view",
    "takeout-receipt",
}


class StatementLog:
    def __init__(self, path: Path, key: keys.BoxKey):
        self.path = Path(path)
        self.key = key
        self.lock = threading.Lock()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._repair_torn_tail()
        self.seq, self.last_hash = self._tail()

    def _repair_torn_tail(self) -> None:
        """A power cut can leave half a line at the end. Move it aside, never delete it."""
        if not self.path.exists():
            return
        data = self.path.read_bytes()
        if not data or data.endswith(b"\n"):
            return
        cut = data.rfind(b"\n") + 1
        torn = data[cut:]
        aside = self.path.with_name(f"statements.torn-{now().replace(':', '')}.txt")
        aside.write_bytes(torn)
        with open(self.path, "r+b") as f:
            f.truncate(cut)
            f.flush()
            os.fsync(f.fileno())

    def _tail(self) -> tuple[int, str]:
        if not self.path.exists():
            return 0, ZERO_HASH
        last = None
        with open(self.path, "rb") as f:
            for line in f:
                line = line.rstrip(b"\n")
                if line:
                    last = line
        if last is None:
            return 0, ZERO_HASH
        rec = json.loads(last)
        return int(rec["seq"]), "sha256:" + sha256_hex(last)

    def append(self, type_: str, body: dict, account: str | None = None) -> dict:
        if type_ not in TYPES:
            raise ValueError(f"unknown statement type {type_}")
        with self.lock:
            rec = {
                "v": 1,
                "seq": self.seq + 1,
                "type": type_,
                "at": now(),
                "box": self.key.box_id,
                "prev": self.last_hash,
                "body": body,
            }
            if account:
                rec["account"] = account
            rec["sig"] = self.key.sign(canonical(rec))
            line = canonical(rec)
            append_line(self.path, line)
            self.seq = rec["seq"]
            self.last_hash = "sha256:" + sha256_hex(line)
            return rec

    def records(self):
        if not self.path.exists():
            return
        with open(self.path, "rb") as f:
            for line in f:
                line = line.rstrip(b"\n")
                if line:
                    yield json.loads(line)


def verify_record(rec: dict, public_b64: str) -> bool:
    unsigned = {k: v for k, v in rec.items() if k != "sig"}
    sig = rec.get("sig")
    return isinstance(sig, str) and keys.verify(public_b64, canonical(unsigned), sig)


def verify_log(path: Path, public_b64: str) -> dict:
    """Walk the whole log. Report every broken signature, gap or broken link."""
    problems = []
    count = 0
    prev_hash = ZERO_HASH
    expected_seq = 1
    path = Path(path)
    if not path.exists():
        return {"ok": True, "count": 0, "problems": []}
    with open(path, "rb") as f:
        for number, raw in enumerate(f, start=1):
            line = raw.rstrip(b"\n")
            if not line:
                continue
            count += 1
            try:
                rec = json.loads(line)
            except ValueError:
                problems.append({"line": number, "problem": "This line is not readable."})
                prev_hash = "sha256:" + sha256_hex(line)
                continue
            if canonical(rec) != line:
                problems.append({"line": number, "seq": rec.get("seq"), "problem": "This line was rewritten."})
            if rec.get("seq") != expected_seq:
                problems.append(
                    {"line": number, "seq": rec.get("seq"), "problem": f"Expected record {expected_seq} here. A record is missing or out of order."}
                )
            if rec.get("prev") != prev_hash:
                problems.append({"line": number, "seq": rec.get("seq"), "problem": "The link to the record before it is broken."})
            if not verify_record(rec, public_b64):
                problems.append({"line": number, "seq": rec.get("seq"), "problem": "The signature does not match."})
            prev_hash = "sha256:" + sha256_hex(line)
            expected_seq = (rec.get("seq") or expected_seq) + 1
    return {"ok": not problems, "count": count, "problems": problems}
