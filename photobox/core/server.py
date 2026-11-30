# Photo Box
# Licence: not chosen yet. See docs/DECISIONS.md.
"""The web server: the descriptor, the /pb/1/ calls and the screens.

Standard library only. Every response carries a strict content security policy.
Every change needs the X-PB-Request header, and once signed in, the CSRF token.
Host names are checked so a web page elsewhere cannot reach the Box through
a look-alike name (DNS rebinding).
"""

from __future__ import annotations

import ipaddress
import json
import re
import sys
import threading
import time
import traceback
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlsplit

from .box import Box
from .errors import BoxError, Forbidden, NotFound, NotSetUp, SignInNeeded
from .util import is_id

WEB_DIR = Path(__file__).resolve().parents[2] / "web"
JSON_MAX = 64 * 1024
PIECE_MAX = 8 * 1024 * 1024 + 1024
COOKIE = "pb_session"

CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' blob:; media-src 'self' blob:; "
    "connect-src 'self'; font-src 'self'; manifest-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
)
STATIC_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
    ".webmanifest": "application/manifest+json",
}


class Reply:
    def __init__(self, status=200, body=b"", ctype="application/json; charset=utf-8", headers=None):
        self.status = status
        self.body = body
        self.ctype = ctype
        self.headers = dict(headers or {})
        self.cookies: list[str] = []
        self.path: Path | None = None


def json_reply(obj, status=200) -> Reply:
    return Reply(status, json.dumps(obj, ensure_ascii=False).encode("utf-8"))


def file_reply(path: Path, ctype: str, attachment: str | None = None, cache: str = "private, max-age=86400") -> Reply:
    r = Reply(200, b"", ctype)
    r.path = Path(path)
    r.headers["Cache-Control"] = cache
    if attachment:
        ascii_name = re.sub(r"[^A-Za-z0-9._ -]", "_", attachment) or "file"
        r.headers["Content-Disposition"] = f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(attachment)}"
        r.headers["Content-Security-Policy"] = "sandbox; default-src 'none'"
    return r


class Request:
    def __init__(self, handler: "Handler", method: str, path: str, query: dict):
        self.h = handler
        self.method = method
        self.path = path
        self.query = query
        self.headers = handler.headers
        self.ip = handler.client_address[0]
        self.session = None
        self.account = None
        self.token = None
        self._body = None
        self.body_read = False

    def q(self, name, default=None):
        values = self.query.get(name)
        return values[0] if values else default

    def length(self) -> int:
        try:
            return int(self.headers.get("Content-Length") or 0)
        except ValueError:
            raise BoxError("Bad request length.")

    def body(self, limit: int) -> bytes:
        if self._body is None:
            n = self.length()
            if n > limit:
                raise BoxError("This request is too large.", status=413)
            self._body = self.h.rfile.read(n) if n else b""
            self.body_read = True
        return self._body

    def json(self) -> dict:
        ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if ctype != "application/json":
            raise BoxError("Send JSON.")
        raw = self.body(JSON_MAX)
        try:
            value = json.loads(raw or b"{}")
        except ValueError:
            raise BoxError("That request was not readable.")
        if not isinstance(value, dict):
            raise BoxError("That request was not readable.")
        return value


class Router:
    def __init__(self):
        self.routes = []

    def add(self, method: str, pattern: str, fn, auth: str = "user"):
        self.routes.append((method, re.compile("^" + pattern + "$"), fn, auth))

    def match(self, method: str, path: str):
        allowed = False
        for m, rx, fn, auth in self.routes:
            found = rx.match(path)
            if found:
                if m == method or (method == "HEAD" and m == "GET"):
                    return fn, auth, found.groupdict()
                allowed = True
        return None, ("method" if allowed else None), {}


class BoxHolder:
    """Holds the Box once it is set up. Before that, only setup works."""

    def __init__(self, root: Path, apps, bind: str, port: int):
        self.root = Path(root)
        self.apps = apps
        self.bind = bind
        self.port = port
        self.lock = threading.Lock()
        self.box: Box | None = None
        if Box.is_set_up(self.root):
            self.box = Box(self.root, apps)
            self.box.start_background()


class PhotoBoxServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False

    def __init__(self, holder: BoxHolder, quiet: bool = False):
        self.holder = holder
        self.quiet = quiet
        self.router = Router()
        from . import routes

        routes.register(self.router, holder)
        super().__init__((holder.bind, holder.port), Handler)

    def handle_error(self, request, client_address):
        exc = sys.exc_info()[1]
        if isinstance(exc, (ConnectionResetError, ConnectionAbortedError, BrokenPipeError, TimeoutError)):
            return  # a browser closed a connection it no longer needed
        super().handle_error(request, client_address)


def _host_allowed(host_header: str, holder: BoxHolder) -> bool:
    if not host_header:
        return False
    host = host_header.strip()
    if host.startswith("["):
        name = host[1 : host.find("]")] if "]" in host else host
    else:
        name = host.rsplit(":", 1)[0] if host.count(":") == 1 else host
    name = name.lower().rstrip(".")
    try:
        ipaddress.ip_address(name)
        return True
    except ValueError:
        pass
    allowed = {"localhost"}
    if holder.box:
        allowed |= {h.lower() for h in holder.box.config.get("allowed_hosts", [])}
    return name in allowed


class Handler(BaseHTTPRequestHandler):
    server_version = "PhotoBox"
    sys_version = ""
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):  # quiet: our own log line below
        pass

    def do_GET(self):
        self._handle("GET")

    def do_HEAD(self):
        self._handle("HEAD")

    def do_POST(self):
        self._handle("POST")

    def do_PUT(self):
        self._handle("PUT")

    def do_DELETE(self):
        self._handle("DELETE")

    def _handle(self, method: str):
        started = time.time()
        server: PhotoBoxServer = self.server  # type: ignore[assignment]
        holder = server.holder
        url = urlsplit(self.path)
        path = url.path
        req = Request(self, method, path, parse_qs(url.query))
        status = 500
        try:
            if not _host_allowed(self.headers.get("Host", ""), holder):
                reply = json_reply({"error": "This Box does not answer to that name."}, 421)
            elif path == "/.well-known/photobox.json" or path.startswith("/pb/1/"):
                reply = self._api(req, server, holder)
            else:
                reply = self._static(path)
        except BoxError as exc:
            reply = json_reply({"error": exc.message, **exc.extra}, exc.status)
        except NotSetUp:
            reply = json_reply({"error": "This Box is not set up yet."}, 503)
        except Exception:
            traceback.print_exc()
            if holder.box:
                holder.box.log_error(f"{method} {path} failed")
            reply = json_reply({"error": "Something went wrong on the Box. The host can find the details in log/box.log."}, 500)
        if not req.body_read and req.method in ("POST", "PUT", "DELETE"):
            try:
                n = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                n = 0
            if n:
                self.close_connection = True
        status = reply.status
        self._send(reply, method == "HEAD")
        if not server.quiet:
            sys.stderr.write(f"{time.strftime('%H:%M:%S')} {method} {path} {status} {int((time.time() - started) * 1000)}ms\n")

    # ----- api -------------------------------------------------------------

    def _api(self, req: Request, server: PhotoBoxServer, holder: BoxHolder) -> Reply:
        fn, auth, params = server.router.match(req.method, req.path)
        if fn is None:
            if auth == "method":
                return json_reply({"error": "That method is not allowed here."}, 405)
            return json_reply({"error": "There is nothing here."}, 404)
        if req.method not in ("GET", "HEAD"):
            if self.headers.get("X-PB-Request") != "1":
                raise Forbidden("This request is missing the Photo Box header.")
            origin = self.headers.get("Origin")
            if origin and origin not in (f"http://{self.headers.get('Host')}", f"https://{self.headers.get('Host')}"):
                raise Forbidden("This request came from another site.")
        box = holder.box
        if auth != "none":
            if box is None:
                raise NotSetUp()
            token = self._cookie(COOKIE)
            found = box.session_for(token)
            if not found:
                raise SignInNeeded("Please sign in.")
            req.session, req.account = found
            req.token = token
            if req.method not in ("GET", "HEAD") and self.headers.get("X-PB-CSRF") != req.session["csrf"]:
                raise Forbidden("This request is missing its safety token. Reload the page and try again.")
            if auth == "host" and req.account["role"] != "host":
                raise Forbidden("Only the host can do this.")
        else:
            token = self._cookie(COOKIE)
            if box is not None and token:
                found = box.session_for(token)
                if found:
                    req.session, req.account = found
                    req.token = token
        result = fn(req, box, **params)
        if isinstance(result, Reply):
            return result
        return json_reply(result if result is not None else {"ok": True})

    def _cookie(self, name: str) -> str | None:
        raw = self.headers.get("Cookie")
        if not raw:
            return None
        jar = SimpleCookie()
        try:
            jar.load(raw)
        except Exception:
            return None
        return jar[name].value if name in jar else None

    # ----- static screens ---------------------------------------------------

    def _static(self, path: str) -> Reply:
        rel = unquote(path).lstrip("/") or "index.html"
        if rel in ("join", "signin"):
            rel = "index.html"
        target = (WEB_DIR / rel).resolve()
        if not target.is_relative_to(WEB_DIR.resolve()) or not target.is_file():
            return json_reply({"error": "There is nothing here."}, 404)
        ctype = STATIC_TYPES.get(target.suffix.lower())
        if not ctype:
            return json_reply({"error": "There is nothing here."}, 404)
        return file_reply(target, ctype, cache="no-cache")

    # ----- sending ----------------------------------------------------------

    def _send(self, reply: Reply, head_only: bool) -> None:
        headers = {
            "Content-Security-Policy": CSP,
            "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "no-referrer",
            "X-Frame-Options": "DENY",
            "Cross-Origin-Opener-Policy": "same-origin",
            "Cross-Origin-Resource-Policy": "same-origin",
            "Permissions-Policy": "camera=(), microphone=(), geolocation=(), interest-cohort=()",
        }
        if reply.path is None:
            headers["Cache-Control"] = "no-store"
        headers.update(reply.headers)
        status = reply.status
        body = reply.body
        start = end = None
        size = None
        if reply.path is not None:
            size = reply.path.stat().st_size
            headers["Accept-Ranges"] = "bytes"
            rng = self.headers.get("Range")
            m = re.match(r"^bytes=(\d*)-(\d*)$", rng or "")
            if m and (m.group(1) or m.group(2)):
                if m.group(1):
                    start = int(m.group(1))
                    end = int(m.group(2)) if m.group(2) else size - 1
                else:
                    start = max(0, size - int(m.group(2)))
                    end = size - 1
                end = min(end, size - 1)
                if start > end or start >= size:
                    self.send_response(416)
                    self.send_header("Content-Range", f"bytes */{size}")
                    self.send_header("Content-Length", "0")
                    for k, v in headers.items():
                        self.send_header(k, v)
                    self.end_headers()
                    return
                status = 206
                headers["Content-Range"] = f"bytes {start}-{end}/{size}"
            else:
                start, end = 0, size - 1
        self.send_response(status)
        self.send_header("Content-Type", reply.ctype)
        for k, v in headers.items():
            self.send_header(k, v)
        for c in reply.cookies:
            self.send_header("Set-Cookie", c)
        if reply.path is not None:
            length = (end - start + 1) if size else 0
            self.send_header("Content-Length", str(length))
            self.end_headers()
            if head_only or not size:
                return
            with open(reply.path, "rb") as f:
                f.seek(start)
                remaining = length
                while remaining > 0:
                    block = f.read(min(1 << 20, remaining))
                    if not block:
                        break
                    try:
                        self.wfile.write(block)
                    except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                        return
                    remaining -= len(block)
        else:
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if not head_only:
                try:
                    self.wfile.write(body)
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                    return


def session_cookie(token: str, secure: bool = False) -> str:
    parts = [f"{COOKIE}={token}", "HttpOnly", "SameSite=Strict", "Path=/", "Max-Age=1209600"]
    if secure:
        parts.append("Secure")
    return "; ".join(parts)


def clear_cookie() -> str:
    return f"{COOKIE}=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0"


def check_id(value: str, prefix: str) -> str:
    if not is_id(value, prefix):
        raise NotFound("There is no such item.")
    return value
