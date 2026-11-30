# Photo Box
# Copyright (C) 2026 Mike Seiler. SPDX-License-Identifier: AGPL-3.0-or-later (see LICENSE).
"""HTTPS at home, option A from docs/https-at-home.md: the Box makes its own
certificates.

The Box creates a small certificate authority of its own (the "home signer")
once, and from it a certificate for the addresses it answers on. Each phone or
computer installs the home signer once. After that, the Box's address shows as
secure, passphrases and photos are encrypted on the home network, and phones
can seal photos (phase 2), which browsers only allow on a secure address.

The signer is limited by name constraints: it can only ever vouch for private
and home network addresses (10/8, 172.16/12, 192.168/16, 100.64/10, 169.254/16,
127/8, fc00::/7, fe80::/10, ::1) and the name "localhost". Even if its key were
stolen, it could not be used to pretend to be a bank or any public website.

Files, all in keys/:
    home-signer.key, home-signer.crt   the signer (EC P-256), 10 years
    home-server.key, home-server.crt   the Box's certificate, 397 days,
                                       renewed on start when 30 days are left
                                       or when the Box's address changes
"""

from __future__ import annotations

import datetime as _dt
import hashlib
import ipaddress
import ssl
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

from .util import atomic_write

PERMITTED_NETWORKS = (
    "10.0.0.0/8",
    "172.16.0.0/12",
    "192.168.0.0/16",
    "100.64.0.0/10",
    "169.254.0.0/16",
    "127.0.0.0/8",
    "fc00::/7",
    "fe80::/10",
    "::1/128",
)
SIGNER_YEARS = 10
SERVER_DAYS = 397
RENEW_DAYS = 30


def _now() -> _dt.datetime:
    return _dt.datetime.now(_dt.timezone.utc)


def _write_key(path: Path, key) -> None:
    atomic_write(
        path,
        key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()),
    )


def _read_key(path: Path):
    return serialization.load_pem_private_key(path.read_bytes(), password=None)


def is_home_address(address: str) -> bool:
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return False
    return any(ip in ipaddress.ip_network(n) for n in PERMITTED_NETWORKS)


def make_signer(label: str) -> tuple:
    """label names the computer, so a person can tell signers apart in a phone's list."""
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name(
        [
            x509.NameAttribute(NameOID.COMMON_NAME, f"Photo Box home signer, {label}"[:64]),
            x509.NameAttribute(NameOID.ORGANIZATION_NAME, "Photo Box"),
            x509.NameAttribute(NameOID.ORGANIZATIONAL_UNIT_NAME, "Home network addresses only"),
        ]
    )
    now = _now()
    permitted = [x509.IPAddress(ipaddress.ip_network(n)) for n in PERMITTED_NETWORKS] + [x509.DNSName("localhost")]
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - _dt.timedelta(hours=1))
        .not_valid_after(now + _dt.timedelta(days=365 * SIGNER_YEARS))
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=False, content_commitment=False, key_encipherment=False, data_encipherment=False,
                key_agreement=False, key_cert_sign=True, crl_sign=True, encipher_only=False, decipher_only=False,
            ),
            critical=True,
        )
        .add_extension(x509.NameConstraints(permitted_subtrees=permitted, excluded_subtrees=None), critical=True)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
        .sign(key, hashes.SHA256())
    )
    return key, cert


def make_server_cert(signer_key, signer_cert, addresses: list[str]) -> tuple:
    key = ec.generate_private_key(ec.SECP256R1())
    sans: list[x509.GeneralName] = [x509.DNSName("localhost")]
    seen = set()
    for a in list(addresses) + ["127.0.0.1"]:
        ip = ipaddress.ip_address(a)
        if ip not in seen:
            seen.add(ip)
            sans.append(x509.IPAddress(ip))
    now = _now()
    first = str(addresses[0]) if addresses else "localhost"
    cert = (
        x509.CertificateBuilder()
        .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, first)]))
        .issuer_name(signer_cert.subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - _dt.timedelta(hours=1))
        .not_valid_after(now + _dt.timedelta(days=SERVER_DAYS))
        .add_extension(x509.SubjectAlternativeName(sans), critical=False)
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=True, content_commitment=False, key_encipherment=False, data_encipherment=False,
                key_agreement=False, key_cert_sign=False, crl_sign=False, encipher_only=False, decipher_only=False,
            ),
            critical=True,
        )
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
        .add_extension(
            x509.AuthorityKeyIdentifier.from_issuer_subject_key_identifier(
                signer_cert.extensions.get_extension_for_class(x509.SubjectKeyIdentifier).value
            ),
            critical=False,
        )
        .sign(signer_key, hashes.SHA256())
    )
    return key, cert


def fingerprint(cert) -> str:
    """SHA-256 of the certificate, as 16 groups of 4 hex characters."""
    digest = hashlib.sha256(cert.public_bytes(serialization.Encoding.DER)).hexdigest().upper()
    return " ".join(digest[i : i + 4] for i in range(0, 64, 4))


def short_code(cert) -> str:
    """The first 4 groups of the fingerprint: what a person compares by eye."""
    return " ".join(fingerprint(cert).split()[:4])


class HomeTLS:
    """The Box's home signer and its server certificate."""

    def __init__(self, keys_dir: Path, label: str, addresses: list[str]):
        for a in addresses:
            if not is_home_address(a):
                raise ValueError(f"{a} is not a home network address. A Box answers only on this computer or the home network.")
        self.dir = Path(keys_dir)
        self.addresses = list(addresses)
        sk, sc = self.dir / "home-signer.key", self.dir / "home-signer.crt"
        if sk.exists() and sc.exists():
            self.signer_key = _read_key(sk)
            self.signer_cert = x509.load_pem_x509_certificate(sc.read_bytes())
        else:
            self.dir.mkdir(parents=True, exist_ok=True)
            self.signer_key, self.signer_cert = make_signer(label)
            _write_key(sk, self.signer_key)
            atomic_write(sc, self.signer_cert.public_bytes(serialization.Encoding.PEM))
        self.renewed = self._ensure_server()

    @property
    def server_cert_path(self) -> Path:
        return self.dir / "home-server.crt"

    @property
    def server_key_path(self) -> Path:
        return self.dir / "home-server.key"

    def _ensure_server(self) -> bool:
        path = self.server_cert_path
        if path.exists() and self.server_key_path.exists():
            cert = x509.load_pem_x509_certificate(path.read_bytes())
            have = {str(ip) for ip in cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value.get_values_for_type(x509.IPAddress)}
            want = {str(ipaddress.ip_address(a)) for a in self.addresses} | {"127.0.0.1"}
            fresh = cert.not_valid_after_utc - _now() > _dt.timedelta(days=RENEW_DAYS)
            same_signer = cert.issuer == self.signer_cert.subject
            if fresh and want <= have and same_signer:
                self.server_cert = cert
                return False
        key, cert = make_server_cert(self.signer_key, self.signer_cert, self.addresses)
        _write_key(self.server_key_path, key)
        chain = cert.public_bytes(serialization.Encoding.PEM) + self.signer_cert.public_bytes(serialization.Encoding.PEM)
        atomic_write(path, chain)
        self.server_cert = cert
        return True

    def context(self) -> ssl.SSLContext:
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        ctx.load_cert_chain(str(self.server_cert_path), str(self.server_key_path))
        return ctx

    def signer_pem(self) -> bytes:
        return self.signer_cert.public_bytes(serialization.Encoding.PEM)

    def signer_der(self) -> bytes:
        return self.signer_cert.public_bytes(serialization.Encoding.DER)

    def describe(self) -> dict:
        return {
            "fingerprint": fingerprint(self.signer_cert),
            "code": short_code(self.signer_cert),
            "signer_expires": self.signer_cert.not_valid_after_utc.strftime("%Y-%m-%d"),
            "certificate_expires": self.server_cert.not_valid_after_utc.strftime("%Y-%m-%d"),
            "addresses": self.addresses,
        }
