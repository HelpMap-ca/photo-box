# Photo Box
# Copyright (C) 2026 Mike Seiler. SPDX-License-Identifier: AGPL-3.0-or-later (see LICENSE).
"""Each account's archive is a BagIt bag (RFC 8493), the folder format libraries use.

    bagit.txt                 version line
    bag-info.txt              who made it, when, size
    manifest-sha256.txt       one line per stored file: fingerprint, two spaces, path
    tagmanifest-sha256.txt    fingerprints of the files above and of meta/
    photobox-signature.json   the Box's signature over tagmanifest-sha256.txt
    data/<year>/<year-month>/<file>
    meta/<application>/<file>.json

photobox-signature.json is a tag file left out of the tag manifest on purpose:
it signs the tag manifest, so it cannot also be listed in it.
"""

from __future__ import annotations

import os
from pathlib import Path

from . import keys
from .util import atomic_write, canonical, hash_file, now, read_json, write_json

BAGIT_TXT = b"BagIt-Version: 1.0\nTag-File-Character-Encoding: UTF-8\n"
MANIFEST = "manifest-sha256.txt"
TAGMANIFEST = "tagmanifest-sha256.txt"
SIGNATURE = "photobox-signature.json"
FIXED_TAGS = ("bagit.txt", "bag-info.txt", MANIFEST)


def encode_path(path: str) -> str:
    return path.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def decode_path(path: str) -> str:
    out = path.replace("%0A", "\n").replace("%0a", "\n").replace("%0D", "\r").replace("%0d", "\r")
    return out.replace("%25", "%")


def init(bag: Path, info: list[tuple[str, str]]) -> None:
    (bag / "data").mkdir(parents=True, exist_ok=True)
    (bag / "meta").mkdir(exist_ok=True)
    if not (bag / "bagit.txt").exists():
        atomic_write(bag / "bagit.txt", BAGIT_TXT)
    if not (bag / MANIFEST).exists():
        atomic_write(bag / MANIFEST, b"")
    write_info(bag, info)


def write_info(bag: Path, info: list[tuple[str, str]]) -> None:
    lines = "".join(f"{label}: {value}\n" for label, value in info)
    atomic_write(bag / "bag-info.txt", lines.encode("utf-8"))


def read_manifest(bag: Path, name: str = MANIFEST) -> list[tuple[str, str]]:
    path = bag / name
    out = []
    if not path.exists():
        return out
    with open(path, "r", encoding="utf-8", newline="\n") as f:
        for line in f:
            line = line.rstrip("\n")
            if not line:
                continue
            digest, _, rel = line.partition("  ")
            out.append((digest.strip().lower(), decode_path(rel)))
    return out


def append_manifest(bag: Path, digest: str, rel: str) -> None:
    with open(bag / MANIFEST, "ab") as f:
        f.write(f"{digest}  {encode_path(rel)}\n".encode("utf-8"))
        f.flush()
        os.fsync(f.fileno())


def tag_files(bag: Path) -> list[str]:
    names = [n for n in FIXED_TAGS if (bag / n).exists()]
    meta = bag / "meta"
    if meta.exists():
        for p in sorted(meta.rglob("*")):
            if p.is_file() and not p.name.startswith("."):
                names.append(p.relative_to(bag).as_posix())
    return names


def refresh_tags(bag: Path, key: keys.BoxKey) -> str:
    """Rewrite the tag manifest and sign it. Returns the tag manifest's fingerprint."""
    lines = []
    for rel in tag_files(bag):
        digest, _ = hash_file(bag / rel)
        lines.append(f"{digest}  {encode_path(rel)}\n")
    data = "".join(lines).encode("utf-8")
    atomic_write(bag / TAGMANIFEST, data)
    digest = hash_file(bag / TAGMANIFEST)[0]
    sig = {
        "v": 1,
        "box": key.box_id,
        "public_key": key.public_b64,
        "file": TAGMANIFEST,
        "sha256": digest,
        "signed_at": now(),
    }
    sig["signature"] = key.sign(canonical(sig))
    write_json(bag / SIGNATURE, sig)
    return digest


def check_signature(bag: Path, public_b64: str | None) -> str:
    sig = read_json(bag / SIGNATURE)
    if not sig:
        return "missing"
    if public_b64 and sig.get("public_key") != public_b64:
        return "bad"
    unsigned = {k: v for k, v in sig.items() if k != "signature"}
    if not keys.verify(sig.get("public_key", ""), canonical(unsigned), sig.get("signature", "")):
        return "bad"
    if not (bag / TAGMANIFEST).exists() or hash_file(bag / TAGMANIFEST)[0] != sig.get("sha256"):
        return "bad"
    return "ok"


def verify(bag: Path, public_b64: str | None = None) -> dict:
    """Read every file again and compare it with the manifests.

    Returns plain findings: changed, missing and extra payload files, tag file
    problems and the signature result.
    """
    report = {"files": 0, "bytes": 0, "changed": [], "missing": [], "extra": [], "tags": [], "signature": ""}
    listed = set()
    for digest, rel in read_manifest(bag):
        listed.add(rel)
        path = bag / rel
        if not path.is_file():
            report["missing"].append(rel)
            continue
        actual, size = hash_file(path)
        report["files"] += 1
        report["bytes"] += size
        if actual != digest:
            report["changed"].append({"path": rel, "expected": digest, "actual": actual})
    data = bag / "data"
    if data.exists():
        for p in data.rglob("*"):
            if p.is_file():
                rel = p.relative_to(bag).as_posix()
                if rel not in listed:
                    report["extra"].append(rel)
    for digest, rel in read_manifest(bag, TAGMANIFEST):
        path = bag / rel
        if not path.is_file():
            report["tags"].append({"path": rel, "problem": "missing"})
        elif hash_file(path)[0] != digest:
            report["tags"].append({"path": rel, "problem": "changed"})
    report["signature"] = check_signature(bag, public_b64)
    report["ok"] = not (
        report["changed"] or report["missing"] or report["extra"] or report["tags"] or report["signature"] != "ok"
    )
    return report
