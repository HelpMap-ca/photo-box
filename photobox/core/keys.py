# Photo Box
# Copyright (C) 2026 Mike Seiler. SPDX-License-Identifier: AGPL-3.0-or-later (see LICENSE).
"""The Box's signing key (Ed25519). The Box id is the fingerprint of its public key."""

from __future__ import annotations

import base64
import hashlib
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

from .util import atomic_write, b64, unb64


def box_id_for(public_raw: bytes) -> str:
    """box- followed by the first 20 bytes of SHA-256(public key), in lower-case base32."""
    digest = hashlib.sha256(public_raw).digest()[:20]
    return "box-" + base64.b32encode(digest).decode("ascii").lower()


class BoxKey:
    def __init__(self, private: Ed25519PrivateKey):
        self._private = private
        self.public_raw = private.public_key().public_bytes(
            serialization.Encoding.Raw, serialization.PublicFormat.Raw
        )
        self.public_b64 = b64(self.public_raw)
        self.box_id = box_id_for(self.public_raw)

    @classmethod
    def create(cls, path: Path) -> "BoxKey":
        key = Ed25519PrivateKey.generate()
        pem = key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
        atomic_write(path, pem)
        return cls(key)

    @classmethod
    def load(cls, path: Path) -> "BoxKey":
        with open(path, "rb") as f:
            key = serialization.load_pem_private_key(f.read(), password=None)
        if not isinstance(key, Ed25519PrivateKey):
            raise ValueError("The Box key file does not hold an Ed25519 key.")
        return cls(key)

    def sign(self, data: bytes) -> str:
        return b64(self._private.sign(data))


def verify(public_b64: str, data: bytes, signature_b64: str) -> bool:
    try:
        Ed25519PublicKey.from_public_bytes(unb64(public_b64)).verify(unb64(signature_b64), data)
        return True
    except (InvalidSignature, ValueError):
        return False
