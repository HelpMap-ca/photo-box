# Photo Box
# Copyright (C) 2026 Mike Seiler. SPDX-License-Identifier: AGPL-3.0-or-later (see LICENSE).
"""The web rules: headers, the request marker, the CSRF token, other sites,
look-alike host names, setup from another computer, cookies."""

from __future__ import annotations

import unittest

from tests.helpers import Running, temp_root, wipe

MB = 1024 * 1024


class HttpSafety(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = temp_root()
        cls.run_ = Running(cls.tmp / "box")
        cls.host = cls.run_.client()
        r = cls.host.post("/pb/1/setup", {"box_name": "Safe", "host_name": "Host", "passphrase": "host passphrase one", "storage_bytes": 100 * MB, "host_allotment_bytes": 10 * MB})
        assert r.status == 200, r

    @classmethod
    def tearDownClass(cls):
        cls.run_.stop()
        wipe(cls.tmp)

    def test_security_headers_on_every_reply(self):
        for path in ("/", "/app.js", "/pb/1/session", "/.well-known/photobox.json"):
            r = self.host.get(path)
            self.assertEqual(r.status, 200, path)
            csp = r.headers["content-security-policy"]
            self.assertIn("default-src 'none'", csp)
            self.assertIn("script-src 'self'", csp)
            self.assertNotIn("unsafe", csp)
            self.assertEqual(r.headers["x-content-type-options"], "nosniff")
            self.assertEqual(r.headers["x-frame-options"], "DENY")

    def test_session_cookie_flags(self):
        c = self.run_.client()
        import http.client

        conn = http.client.HTTPConnection("127.0.0.1", self.run_.port)
        conn.request("POST", "/pb/1/session/signin", body=b'{"name":"Host","passphrase":"host passphrase one"}',
                     headers={"Content-Type": "application/json", "X-PB-Request": "1", "Host": f"127.0.0.1:{self.run_.port}"})
        res = conn.getresponse()
        res.read()
        cookie = res.getheader("Set-Cookie")
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=Strict", cookie)
        conn.close()

    def test_changes_need_the_marker_and_the_token(self):
        self.assertEqual(self.host.post("/pb/1/photos/albums", {"title": "x"}, marker=False).status, 403)
        self.assertEqual(self.host.post("/pb/1/photos/albums", {"title": "x"}, csrf=False).status, 403)
        self.assertEqual(self.host.post("/pb/1/photos/albums", {"title": "x"}).status, 200)

    def test_other_sites_are_refused(self):
        r = self.host.post("/pb/1/photos/albums", {"title": "x"}, headers={"Origin": "https://evil.example"})
        self.assertEqual(r.status, 403)

    def test_look_alike_names_are_refused(self):
        r = self.host.get("/pb/1/session", headers={"Host": "photos.evil.example"})
        self.assertEqual(r.status, 421)
        self.assertEqual(self.host.get("/pb/1/session", headers={"Host": f"localhost:{self.run_.port}"}).status, 200)

    def test_signed_out_calls_need_sign_in(self):
        c = self.run_.client()
        self.assertEqual(c.get("/pb/1/photos/timeline").status, 401)
        self.assertEqual(c.get("/pb/1/host/accounts").status, 401)

    def test_host_calls_need_the_host(self):
        inv = self.host.post("/pb/1/host/invites", {"name": "Guest", "kind": "adult", "allotment_bytes": MB}).json
        g = self.run_.client()
        g.post("/pb/1/session/join", {"token": inv["link"].split("/join/")[1], "name": "Guest", "passphrase": "guest passphrase", "accept": True})
        self.assertEqual(g.get("/pb/1/host/accounts").status, 403)
        self.assertEqual(g.post("/pb/1/host/invites", {"name": "X", "kind": "adult", "allotment_bytes": MB}).status, 403)

    def test_setup_twice_is_refused(self):
        r = self.run_.client().post("/pb/1/setup", {"box_name": "Again", "host_name": "X", "passphrase": "another passphrase", "storage_bytes": 100 * MB, "host_allotment_bytes": MB})
        self.assertEqual(r.status, 400)

    def test_static_files_stay_in_the_web_folder(self):
        self.assertEqual(self.host.get("/..%2f..%2fphotobox.py").status, 404)
        self.assertEqual(self.host.get("/../photobox.py").status, 404)

    def test_unknown_and_wrong_methods(self):
        self.assertEqual(self.host.get("/pb/1/nothing").status, 404)
        self.assertEqual(self.host.call("DELETE", "/pb/1/session").status, 405)


if __name__ == "__main__":
    unittest.main()
