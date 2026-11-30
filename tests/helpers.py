# Photo Box
# Copyright (C) 2026 Mike Seiler. SPDX-License-Identifier: AGPL-3.0-or-later (see LICENSE).
"""Test helpers: a real Box server on a free port, and a small HTTP client."""

from __future__ import annotations

import http.client
import json
import os
import shutil
import sys
import tempfile
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from photobox.apps import default_apps  # noqa: E402
from photobox.core.server import BoxHolder, PhoneSetupServer, PhotoBoxServer  # noqa: E402
from photobox.core.tls import HomeTLS  # noqa: E402

SAMPLES = Path(os.environ.get("PHOTOBOX_SAMPLES") or ROOT.parent / "PhotoBox-testdata" / "samples")


def ensure_samples() -> Path:
    if not (SAMPLES / "IMG_2000.jpg").exists():
        from tools.make_test_media import make

        make(SAMPLES, 12, 0)
    return SAMPLES


def temp_root(prefix: str = "pb-test-") -> Path:
    base = os.environ.get("PHOTOBOX_TEST_TMP")
    return Path(tempfile.mkdtemp(prefix=prefix, dir=base))


class Running:
    """A Box server in a background thread."""

    def __init__(self, root: Path, home: bool = False):
        self.root = Path(root)
        self.home = home
        self.start()

    def start(self):
        home = None
        if self.home:
            # 127.0.0.1 stands in for a home network address: the signer allows 127.0.0.0/8 too.
            self.tls = HomeTLS(self.root / "keys", "test computer", ["127.0.0.1"])
            home = {"address": "127.0.0.1", "port": 0, "setup_port": 0, "tls": self.tls}
        self.holder = BoxHolder(self.root, default_apps(), "127.0.0.1", 0, home)
        self.server = PhotoBoxServer(self.holder, quiet=True)
        self.port = self.server.server_address[1]
        self.holder.port = self.port
        self.servers = [self.server]
        if home:
            self.tls_server = PhotoBoxServer(self.holder, quiet=True, address=("127.0.0.1", 0), tls=self.tls.context())
            self.setup_server = PhoneSetupServer(self.holder, ("127.0.0.1", 0))
            self.tls_port = home["port"] = self.tls_server.server_address[1]
            self.setup_port = home["setup_port"] = self.setup_server.server_address[1]
            self.holder.attach_home()
            self.servers += [self.tls_server, self.setup_server]
        for srv in self.servers:
            threading.Thread(target=srv.serve_forever, daemon=True).start()

    def stop(self):
        for srv in self.servers:
            srv.shutdown()
            srv.server_close()
        if self.holder.box:
            self.holder.box.close()

    def client(self) -> "Client":
        return Client(self.port)

    def tls_client(self) -> "Client":
        import ssl

        ctx = ssl.create_default_context(cadata=self.tls.signer_pem().decode())
        return Client(self.tls_port, tls=ctx)


class Reply:
    def __init__(self, status, headers, body):
        self.status = status
        self.headers = headers
        self.body = body

    @property
    def json(self):
        return json.loads(self.body or b"null")

    def __repr__(self):
        return f"<{self.status} {self.body[:200]!r}>"


class Client:
    def __init__(self, port: int, tls=None):
        self.port = port
        self.tls = tls
        self.cookie = None
        self.csrf = None
        self.last_cookie_header = None

    def call(self, method, path, body=None, *, raw: bytes | None = None, headers=None, csrf=True, marker=True) -> Reply:
        if self.tls is not None:
            conn = http.client.HTTPSConnection("127.0.0.1", self.port, timeout=60, context=self.tls)
        else:
            conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=60)
        h = {"Host": f"127.0.0.1:{self.port}"}
        data = None
        if raw is not None:
            data = raw
            h["Content-Type"] = "application/octet-stream"
        elif body is not None:
            data = json.dumps(body).encode()
            h["Content-Type"] = "application/json"
        if method not in ("GET", "HEAD"):
            if marker:
                h["X-PB-Request"] = "1"
            if csrf and self.csrf:
                h["X-PB-CSRF"] = self.csrf
        if self.cookie:
            h["Cookie"] = f"pb_session={self.cookie}"
        h.update(headers or {})
        conn.request(method, path, body=data, headers=h)
        res = conn.getresponse()
        payload = res.read()
        hdrs = {k.lower(): v for k, v in res.getheaders()}
        for k, v in res.getheaders():
            if k.lower() == "set-cookie" and v.startswith("pb_session="):
                self.last_cookie_header = v
                value = v.split(";", 1)[0].split("=", 1)[1]
                self.cookie = value or None
        conn.close()
        reply = Reply(res.status, hdrs, payload)
        if reply.status == 200 and hdrs.get("content-type", "").startswith("application/json"):
            try:
                data = reply.json
                if isinstance(data, dict) and data.get("csrf"):
                    self.csrf = data["csrf"]
            except ValueError:
                pass
        return reply

    def get(self, path, **kw):
        return self.call("GET", path, **kw)

    def post(self, path, body=None, **kw):
        return self.call("POST", path, body if body is not None else {}, **kw)

    def upload(self, path: Path, piece: int = 256 * 1024, name: str | None = None, interrupt: bool = False) -> Reply:
        data = Path(path).read_bytes()
        start = self.post("/pb/1/archive/uploads", {"name": name or Path(path).name, "size": len(data), "modified": 1700000000000})
        if start.status != 200:
            return start
        uid = start.json["upload"]
        off = 0
        first = True
        while off < len(data):
            r = self.call("PUT", f"/pb/1/archive/uploads/{uid}?offset={off}", raw=data[off : off + piece])
            assert r.status == 200, r
            if interrupt and first:
                first = False
                status = self.get(f"/pb/1/archive/uploads/{uid}")
                assert status.status == 200, status
                off = status.json["received"]
                continue
            off = r.json["received"]
        return self.post(f"/pb/1/archive/uploads/{uid}/finish")


def wipe(path: Path) -> None:
    shutil.rmtree(path, ignore_errors=True)
