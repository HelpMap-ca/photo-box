# Photo Box
# Copyright (C) 2026 Mike Seiler. SPDX-License-Identifier: AGPL-3.0-or-later (see LICENSE).
"""HTTPS at home (option A): the home signer, its limits, the encrypted
connection, the phone setup page, and the source download."""

from __future__ import annotations

import datetime as dt
import http.client
import io
import ipaddress
import json
import ssl
import unittest
import zipfile

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509 import verification as v
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

from tests.helpers import Running, temp_root, wipe

from photobox.core.tls import HomeTLS, fingerprint, is_home_address

MB = 1024 * 1024


def leaf_for(tls: HomeTLS, name: x509.GeneralName):
    """A certificate the stolen signer key would make for some other name."""
    key = ec.generate_private_key(ec.SECP256R1())
    now = dt.datetime.now(dt.timezone.utc)
    return (
        x509.CertificateBuilder()
        .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "x")]))
        .issuer_name(tls.signer_cert.subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(hours=1))
        .not_valid_after(now + dt.timedelta(days=30))
        .add_extension(x509.SubjectAlternativeName([name]), critical=False)
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .add_extension(
            x509.AuthorityKeyIdentifier.from_issuer_subject_key_identifier(
                tls.signer_cert.extensions.get_extension_for_class(x509.SubjectKeyIdentifier).value
            ),
            critical=False,
        )
        .sign(tls.signer_key, hashes.SHA256())
    )


def verifier(tls: HomeTLS, subject):
    return v.PolicyBuilder().store(v.Store([tls.signer_cert])).build_server_verifier(subject)


class SignerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = temp_root()
        self.tls = HomeTLS(self.tmp / "keys", "test computer", ["192.168.1.75"])

    def tearDown(self):
        wipe(self.tmp)

    def test_signer_is_limited_to_home_addresses(self):
        c = self.tls.signer_cert
        bc = c.extensions.get_extension_for_class(x509.BasicConstraints)
        self.assertTrue(bc.critical and bc.value.ca and bc.value.path_length == 0)
        nc = c.extensions.get_extension_for_class(x509.NameConstraints)
        self.assertTrue(nc.critical)
        nets = {str(g.value) for g in nc.value.permitted_subtrees if isinstance(g, x509.IPAddress)}
        self.assertIn("192.168.0.0/16", nets)
        self.assertNotIn("0.0.0.0/0", nets)
        self.assertEqual([g.value for g in nc.value.permitted_subtrees if isinstance(g, x509.DNSName)], ["localhost"])

    def test_box_certificate_verifies_for_its_address(self):
        leaf = self.tls.server_cert
        verifier(self.tls, v.IPAddress(ipaddress.ip_address("192.168.1.75"))).verify(leaf, [])
        verifier(self.tls, v.DNSName("localhost")).verify(leaf, [])
        self.assertLessEqual((leaf.not_valid_after_utc - leaf.not_valid_before_utc).days, 398, "Apple refuses longer certificates")

    def test_a_stolen_signer_cannot_vouch_for_a_website(self):
        fake = leaf_for(self.tls, x509.DNSName("bank.example.com"))
        with self.assertRaises(v.VerificationError):
            verifier(self.tls, v.DNSName("bank.example.com")).verify(fake, [])
        public = leaf_for(self.tls, x509.IPAddress(ipaddress.ip_address("8.8.8.8")))
        with self.assertRaises(v.VerificationError):
            verifier(self.tls, v.IPAddress(ipaddress.ip_address("8.8.8.8"))).verify(public, [])

    def test_new_address_new_certificate_same_signer(self):
        before = fingerprint(self.tls.signer_cert)
        again = HomeTLS(self.tmp / "keys", "test computer", ["192.168.1.75"])
        self.assertFalse(again.renewed, "nothing changes on a normal restart")
        moved = HomeTLS(self.tmp / "keys", "test computer", ["192.168.1.80"])
        self.assertTrue(moved.renewed)
        self.assertEqual(fingerprint(moved.signer_cert), before, "phones keep trusting the Box after the router changes its address")
        verifier(moved, v.IPAddress(ipaddress.ip_address("192.168.1.80"))).verify(moved.server_cert, [])

    def test_public_addresses_refused(self):
        self.assertFalse(is_home_address("8.8.8.8"))
        self.assertTrue(is_home_address("100.92.7.32"))
        with self.assertRaises(ValueError):
            HomeTLS(self.tmp / "keys", "x", ["203.0.113.5"])


class HomeNetworkTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = temp_root()
        cls.run_ = Running(cls.tmp / "box", home=True)
        local = cls.run_.client()
        r = local.post("/pb/1/setup", {"box_name": "Home test", "host_name": "Host", "passphrase": "host passphrase one", "storage_bytes": 100 * MB, "host_allotment_bytes": 10 * MB})
        assert r.status == 200, r

    @classmethod
    def tearDownClass(cls):
        cls.run_.stop()
        wipe(cls.tmp)

    def test_encrypted_sign_in_with_a_secure_cookie(self):
        c = self.run_.tls_client()
        r = c.post("/pb/1/session/signin", {"name": "Host", "passphrase": "host passphrase one"})
        self.assertEqual(r.status, 200, r)
        self.assertIn("Secure", c.last_cookie_header)
        s = c.get("/pb/1/session").json
        self.assertTrue(s["secure"])
        self.assertTrue(s["home"]["url"].startswith("https://127.0.0.1:"))
        self.assertEqual(len(s["home"]["code"].split()), 4)
        health = c.get("/pb/1/health").json["health"]
        self.assertEqual(health["home"]["code"], s["home"]["code"])
        self.assertFalse(any("without encryption" in n for n in health["notices"]))

    def test_the_local_side_stays_plain_and_without_secure_cookies(self):
        c = self.run_.client()
        c.post("/pb/1/session/signin", {"name": "Host", "passphrase": "host passphrase one"})
        self.assertNotIn("Secure", c.last_cookie_header)

    def test_untrusting_devices_are_refused_not_downgraded(self):
        plain = http.client.HTTPConnection("127.0.0.1", self.run_.tls_port, timeout=5)
        with self.assertRaises(Exception):
            plain.request("GET", "/pb/1/session")
            res = plain.getresponse()
            res.read()
            if res.status == 200:
                raise AssertionError("plain HTTP worked on the encrypted port")
        strict = ssl.create_default_context()
        conn = http.client.HTTPSConnection("127.0.0.1", self.run_.tls_port, timeout=5, context=strict)
        with self.assertRaises(ssl.SSLCertVerificationError):
            conn.request("GET", "/pb/1/session")

    def test_setup_from_the_home_network_is_refused(self):
        # The encrypted side is the home network side. Set-up there is refused
        # outright (403, before any other check), even though this test reaches
        # it from 127.0.0.1: a Box is set up on its own machine, at http://localhost.
        c = self.run_.tls_client()
        r = c.post("/pb/1/setup", {"box_name": "x", "host_name": "x", "passphrase": "xxxxxxxxxxxx", "storage_bytes": MB * 100, "host_allotment_bytes": MB})
        self.assertEqual(r.status, 403, r)
        self.assertIn("localhost", r.json["error"])

    def test_refusals_arrive_whole(self):
        # A refusal sent before the request body is read must still reach the
        # browser complete (the Box reads and discards the body first).
        padding = "x" * 300_000
        for _ in range(20):
            c = self.run_.tls_client()
            r = c.post("/pb/1/setup", {"box_name": "x", "padding": padding})
            self.assertEqual(r.status, 403)
            self.assertIn("localhost", r.json["error"])

    def setup_get(self, path, host=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.run_.setup_port, timeout=10)
        conn.request("GET", path, headers={"Host": host or f"127.0.0.1:{self.run_.setup_port}"})
        res = conn.getresponse()
        body = res.read()
        hdrs = {k.lower(): v for k, v in res.getheaders()}
        conn.close()
        return res.status, hdrs, body

    def test_phone_setup_page(self):
        status, hdrs, body = self.setup_get("/")
        self.assertEqual(status, 200)
        page = body.decode()
        code = self.run_.holder.home_info()["code"]
        self.assertIn(code, page)
        self.assertIn("Home test", page)
        self.assertNotIn("{{", page)
        self.assertIn("default-src 'none'", hdrs["content-security-policy"])
        status, hdrs, body = self.setup_get("/home-signer.crt")
        self.assertEqual(status, 200)
        self.assertEqual(hdrs["content-type"], "application/x-x509-ca-cert")
        self.assertEqual(x509.load_der_x509_certificate(body), self.run_.tls.signer_cert)

    def test_phone_setup_page_offers_nothing_else(self):
        for path in ("/pb/1/session", "/pb/1/source", "/app.js", "/../keys/home-signer.key", "/home-signer.key"):
            self.assertEqual(self.setup_get(path)[0], 404, path)
        self.assertEqual(self.setup_get("/", host="evil.example")[0], 421)

    def test_source_code_is_offered(self):
        r = self.run_.client().get("/pb/1/source")
        self.assertEqual(r.status, 200)
        self.assertIn("attachment", r.headers["content-disposition"])
        names = zipfile.ZipFile(io.BytesIO(r.body)).namelist()
        self.assertTrue(any(n.endswith("/LICENSE") for n in names))
        self.assertTrue(any(n.endswith("/photobox/core/box.py") for n in names))
        self.assertFalse(any(".git/" in n or "__pycache__" in n or n.endswith(".pem") or n.endswith(".key") for n in names))


if __name__ == "__main__":
    unittest.main()
