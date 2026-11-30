#!/usr/bin/env python3
# Photo Box
# Copyright (C) 2026 Mike Seiler. SPDX-License-Identifier: AGPL-3.0-or-later (see LICENSE).
"""Check a Photo Box take-out. Needs only Python 3.

    python verify.py [bag folder]        (the default is ./bag next to this file)

Reads every file again and compares it with its fingerprint (SHA-256) in
manifest-sha256.txt, checks the tag manifest, and checks the Box's signatures
when the Python "cryptography" package happens to be installed. Node can check
the signatures with no install: node verify.mjs bag

Exit codes: 0 all good, 1 a file changed, is missing or is extra,
2 a signature does not match, 3 not a readable bag, 64 wrong usage.
"""

import base64
import hashlib
import json
import os
import sys


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def decode(p):
    return p.replace("%0A", "\n").replace("%0a", "\n").replace("%0D", "\r").replace("%0d", "\r").replace("%25", "%")


def read_manifest(path):
    out = []
    with open(path, "r", encoding="utf-8", newline="\n") as f:
        for line in f:
            line = line.rstrip("\n")
            if line:
                digest, _, rel = line.partition("  ")
                out.append((digest.strip().lower(), decode(rel)))
    return out


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def ed25519_check(public_b64, data, sig_b64):
    """True, False, or None when this Python cannot check Ed25519."""
    try:
        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    except ImportError:
        return None
    try:
        Ed25519PublicKey.from_public_bytes(base64.b64decode(public_b64)).verify(base64.b64decode(sig_b64), data)
        return True
    except (InvalidSignature, ValueError):
        return False


def main(argv):
    here = os.path.dirname(os.path.abspath(__file__))
    if len(argv) > 2:
        print("Usage: python verify.py [bag folder]")
        return 64
    bag = os.path.abspath(argv[1]) if len(argv) == 2 else os.path.join(here, "bag")
    if not os.path.isfile(os.path.join(bag, "bagit.txt")) or not os.path.isfile(os.path.join(bag, "manifest-sha256.txt")):
        print(f"This is not a Photo Box take-out folder: {bag}")
        return 3
    problems = 0
    listed = set()
    count = 0
    total = 0
    for digest, rel in read_manifest(os.path.join(bag, "manifest-sha256.txt")):
        listed.add(rel)
        path = os.path.join(bag, *rel.split("/"))
        if not os.path.isfile(path):
            print(f"MISSING  {rel}")
            problems += 1
            continue
        count += 1
        total += os.path.getsize(path)
        if sha256_file(path) != digest:
            print(f"CHANGED  {rel}")
            problems += 1
    data_dir = os.path.join(bag, "data")
    for folder, _, names in os.walk(data_dir):
        for name in names:
            rel = os.path.relpath(os.path.join(folder, name), bag).replace(os.sep, "/")
            if rel not in listed:
                print(f"EXTRA    {rel} (not in the list of fingerprints)")
                problems += 1
    tagm = os.path.join(bag, "tagmanifest-sha256.txt")
    if os.path.isfile(tagm):
        for digest, rel in read_manifest(tagm):
            path = os.path.join(bag, *rel.split("/"))
            if not os.path.isfile(path) or sha256_file(path) != digest:
                print(f"CHANGED  {rel} (a list or note file)")
                problems += 1
    oxum = None
    with open(os.path.join(bag, "bag-info.txt"), "r", encoding="utf-8") as f:
        for line in f:
            if line.startswith("Payload-Oxum:"):
                oxum = line.split(":", 1)[1].strip()
    if oxum and oxum != f"{total}.{count}" and not problems:
        print(f"SIZE     bag-info.txt says {oxum}, the files add up to {total}.{count}")
        problems += 1

    sig_state = "not checked"
    sig_path = os.path.join(bag, "photobox-signature.json")
    bad_sigs = 0
    checked = 0
    if os.path.isfile(sig_path):
        with open(sig_path, "r", encoding="utf-8") as f:
            sig = json.load(f)
        unsigned = {k: v for k, v in sig.items() if k != "signature"}
        result = ed25519_check(sig.get("public_key", ""), canonical(unsigned), sig.get("signature", ""))
        key_file = os.path.join(os.path.dirname(bag), "box-public-key.txt")
        if os.path.isfile(key_file):
            with open(key_file, "r", encoding="utf-8") as f:
                if f.read().strip() != sig.get("public_key"):
                    print("SIGNATURE  the signing key is not the Box key in box-public-key.txt")
                    bad_sigs += 1
        if os.path.isfile(tagm) and sha256_file(tagm) != sig.get("sha256"):
            print("SIGNATURE  the tag manifest does not match what the Box signed")
            bad_sigs += 1
        if result is False:
            print("SIGNATURE  the Box's signature does not match")
            bad_sigs += 1
        if result is not None:
            checked += 1
            statements = os.path.join(os.path.dirname(bag), "statements.jsonl")
            if os.path.isfile(statements):
                with open(statements, "rb") as f:
                    for n, raw in enumerate(f, start=1):
                        raw = raw.rstrip(b"\n")
                        if not raw:
                            continue
                        rec = json.loads(raw)
                        body = {k: v for k, v in rec.items() if k != "sig"}
                        if not ed25519_check(sig.get("public_key", ""), canonical(body), rec.get("sig", "")):
                            print(f"SIGNATURE  statements.jsonl line {n} does not match")
                            bad_sigs += 1
                        checked += 1
            sig_state = "checked" if not bad_sigs else "BAD"
        elif not bad_sigs:
            sig_state = "not checked (this Python has no Ed25519; run: node verify.mjs bag)"
        else:
            sig_state = "BAD"
    else:
        print("SIGNATURE  photobox-signature.json is missing")
        bad_sigs += 1
        sig_state = "missing"

    if problems == 0:
        print(f"All {count} files match their fingerprints ({total:,} bytes).")
    else:
        print(f"{problems} problem(s) found. The files listed above are not as the Box stored them.")
    print(f"Signatures: {sig_state}.")
    if problems:
        return 1
    if bad_sigs:
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
