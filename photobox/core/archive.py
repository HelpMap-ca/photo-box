# Photo Box
# Copyright (C) 2026 Mike Seiler. SPDX-License-Identifier: AGPL-3.0-or-later (see LICENSE).
"""Archives: uploads in resumable pieces, placement, fingerprints, meta files,
and the single place that decides who may read a file."""

from __future__ import annotations

import hashlib
import json
import os
import re
import threading
from pathlib import Path

from . import bag
from .errors import BoxError, Conflict, Forbidden, NotFound, TooLarge
from .util import (
    add_seconds,
    append_line,
    canonical,
    clean_name,
    hash_file,
    inside,
    is_date,
    is_id,
    new_id,
    now,
    read_json,
    write_json,
)

PIECE_MAX = 8 * 1024 * 1024
FILE_MAX = 64 * 1024**3
VIEW_MINUTES = 30
_META_NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,40}\.jsonl?$")
_APP_ID = re.compile(r"^[a-z][a-z0-9]{1,20}$")


class ArchiveMixin:
    # ----- places -----------------------------------------------------------

    def bag_dir(self, account_id: str) -> Path:
        if not is_id(account_id, "acct"):
            raise NotFound("There is no such account.")
        return self.root / "archives" / account_id

    def cache_dir(self, account_id: str) -> Path:
        if not is_id(account_id, "acct"):
            raise NotFound("There is no such account.")
        return self.root / "cache" / account_id

    def account_lock(self, account_id: str) -> threading.RLock:
        with self._locks_lock:
            lock = self._account_locks.get(account_id)
            if lock is None:
                lock = self._account_locks[account_id] = threading.RLock()
            return lock

    def _bag_info(self, account_id: str) -> list[tuple[str, str]]:
        from photobox import VERSION

        acct = self.account(account_id) or {"name": ""}
        count = self.db.value("SELECT COUNT(*) FROM files WHERE account=?", (account_id,), 0)
        total = self.db.value("SELECT SUM(bytes) FROM files WHERE account=?", (account_id,), 0)
        return [
            ("Source-Organization", f"Photo Box: {self.config['name']}"),
            ("Contact-Name", acct["name"]),
            ("External-Identifier", account_id),
            ("External-Description", "A Photo Box archive. Original files are under data/, by year and month."),
            ("Bagging-Date", now()[:10]),
            ("Bag-Software-Agent", f"Photo Box {VERSION}"),
            ("Photo-Box-Id", self.key.box_id),
            ("Payload-Oxum", f"{total}.{count}"),
        ]

    def open_archive(self, account_id: str) -> None:
        bagdir = self.bag_dir(account_id)
        with self.account_lock(account_id):
            bag.init(bagdir, self._bag_info(account_id))
            files_log = bagdir / "meta" / "box" / "files.jsonl"
            if not files_log.exists():
                files_log.parent.mkdir(parents=True, exist_ok=True)
                files_log.write_bytes(b"")
            bag.refresh_tags(bagdir, self.key)

    def _refresh_bag(self, account_id: str) -> None:
        bagdir = self.bag_dir(account_id)
        bag.write_info(bagdir, self._bag_info(account_id))
        bag.refresh_tags(bagdir, self.key)

    # ----- sizes -----------------------------------------------------------

    def used_bytes(self, account_id: str) -> int:
        return int(self.db.value("SELECT SUM(bytes) FROM files WHERE account=?", (account_id,), 0))

    def file_count(self, account_id: str) -> int:
        return int(self.db.value("SELECT COUNT(*) FROM files WHERE account=?", (account_id,), 0))

    def reserved_bytes(self, account_id: str) -> int:
        with self._uploads_lock:
            return sum(u["size"] for u in self._uploads.values() if u["account"] == account_id)

    # ----- uploads ---------------------------------------------------------

    def _staging(self, upload_id: str) -> tuple[Path, Path]:
        base = self.root / "staging"
        return base / f"{upload_id}.json", base / f"{upload_id}.part"

    def _load_uploads(self) -> None:
        self._uploads = {}
        for path in (self.root / "staging").glob("up-*.json"):
            rec = read_json(path)
            if rec and is_id(rec.get("id"), "up"):
                part = self._staging(rec["id"])[1]
                rec["received"] = part.stat().st_size if part.exists() else 0
                self._uploads[rec["id"]] = rec

    def start_upload(self, acct: dict, name, size, modified=None) -> dict:
        try:
            size = int(size)
        except (TypeError, ValueError):
            raise BoxError("The file size is missing.")
        if size <= 0:
            raise BoxError("This file is empty.")
        if size > FILE_MAX:
            raise TooLarge("One file can be at most 64 GB.")
        terms = self.terms_of(acct["id"])
        left = terms["allotment_bytes"] - self.used_bytes(acct["id"]) - self.reserved_bytes(acct["id"])
        if size > left:
            raise TooLarge(
                f"This file would pass your space of {terms['allotment_bytes'] / 1e9:.2f} GB. "
                f"You have {max(0, left) / 1e9:.2f} GB left. Ask the host for more space.",
                left=max(0, left),
            )
        upload_id = new_id("up")
        rec = {
            "v": 1,
            "id": upload_id,
            "account": acct["id"],
            "name": clean_name(name),
            "size": size,
            "modified": int(modified) if isinstance(modified, (int, float)) and modified > 0 else None,
            "created": now(),
            "received": 0,
        }
        meta_path, part = self._staging(upload_id)
        write_json(meta_path, rec)
        part.write_bytes(b"")
        with self._uploads_lock:
            self._uploads[upload_id] = rec
        return {"upload": upload_id, "received": 0, "size": size, "piece_max": PIECE_MAX}

    def _upload(self, acct: dict, upload_id: str) -> dict:
        with self._uploads_lock:
            rec = self._uploads.get(upload_id)
        if not rec or rec["account"] != acct["id"]:
            raise NotFound("That upload is not waiting on this Box. Start it again.")
        return rec

    def upload_status(self, acct: dict, upload_id: str) -> dict:
        rec = self._upload(acct, upload_id)
        return {"upload": upload_id, "received": rec["received"], "size": rec["size"], "piece_max": PIECE_MAX}

    def _hasher(self, rec: dict):
        state = self._hashers.get(rec["id"])
        if state and state[1] == rec["received"]:
            return state[0]
        h = hashlib.sha256()
        part = self._staging(rec["id"])[1]
        with open(part, "rb") as f:
            remaining = rec["received"]
            while remaining > 0:
                block = f.read(min(1 << 20, remaining))
                if not block:
                    break
                h.update(block)
                remaining -= len(block)
        self._hashers[rec["id"]] = (h, rec["received"])
        return h

    def put_piece(self, acct: dict, upload_id: str, offset: int, data: bytes) -> dict:
        rec = self._upload(acct, upload_id)
        with self.account_lock("up:" + upload_id):
            if offset != rec["received"]:
                raise Conflict("This piece does not start where the last one ended.", received=rec["received"])
            if len(data) > PIECE_MAX:
                raise TooLarge("A piece can be at most 8 MB.")
            if rec["received"] + len(data) > rec["size"]:
                raise BoxError("This piece goes past the end of the file.")
            h = self._hasher(rec)
            part = self._staging(upload_id)[1]
            with open(part, "ab") as f:
                f.write(data)
                f.flush()
            h.update(data)
            rec["received"] += len(data)
            self._hashers[upload_id] = (h, rec["received"])
            return {"upload": upload_id, "received": rec["received"], "size": rec["size"]}

    def cancel_upload(self, acct: dict, upload_id: str) -> None:
        rec = self._upload(acct, upload_id)
        self._drop_upload(rec["id"])

    def _drop_upload(self, upload_id: str) -> None:
        with self._uploads_lock:
            self._uploads.pop(upload_id, None)
        self._hashers.pop(upload_id, None)
        for p in self._staging(upload_id):
            try:
                p.unlink()
            except FileNotFoundError:
                pass

    def _place(self, account_id: str, placed_on: str, name: str, digest: str) -> str:
        bagdir = self.bag_dir(account_id)
        base = clean_name(name)
        stem, dot, ext = base.rpartition(".")
        if not dot:
            stem, ext = base, ""
        folder = f"data/{placed_on[:4]}/{placed_on[:7]}"
        for suffix in ("", "-" + digest[:8], "-" + digest[:16], "-" + digest):
            candidate = f"{folder}/{stem}{suffix}{'.' + ext if ext else ''}"
            taken = self.db.one("SELECT 1 FROM files WHERE account=? AND lower(path)=lower(?)", (account_id, candidate))
            if not taken and not (bagdir / candidate).exists():
                return candidate
        raise Conflict("Could not find a free name for this file.")

    def finish_upload(self, acct: dict, upload_id: str) -> dict:
        rec = self._upload(acct, upload_id)
        with self.account_lock("up:" + upload_id):
            if rec["received"] != rec["size"]:
                raise Conflict("The upload is not complete yet.", received=rec["received"])
            part = self._staging(upload_id)[1]
            with open(part, "rb+") as f:
                os.fsync(f.fileno())
            if part.stat().st_size != rec["size"]:
                raise Conflict("The stored pieces do not add up to the file size. Start the upload again.")
            digest = self._hasher(rec).hexdigest()
        account_id = acct["id"]
        app_meta: dict = {}
        with self.account_lock(account_id):
            existing = self.db.one("SELECT * FROM files WHERE account=? AND hash=?", (account_id, digest))
            if existing:
                self._drop_upload(upload_id)
                return {"duplicate": True, "verified": True, "file": self.file_info(existing)}
            placed_on = None
            hint = {"name": rec["name"], "modified": rec.get("modified"), "size": rec["size"]}
            for app in self.apps:
                try:
                    found = app.inspect(part, rec["name"], hint)
                except Exception:  # an application must never stop a file being kept
                    self.log_error(f"{app.id} could not inspect an upload")
                    found = None
                if found:
                    app_meta[app.id] = found.get("meta")
                    placed_on = placed_on or found.get("placed_on")
            if not is_date(placed_on):
                placed_on = now()[:10]
            bagdir = self.bag_dir(account_id)
            rel = self._place(account_id, placed_on, rec["name"], digest)
            dest = bagdir / rel
            if not inside(bagdir / "data", dest):
                raise BoxError("That file name is not allowed.")
            dest.parent.mkdir(parents=True, exist_ok=True)
            os.replace(part, dest)
            actual, size = hash_file(dest)
            if actual != digest or size != rec["size"]:
                aside = self.root / "quarantine" / f"{upload_id}-{dest.name}"
                aside.parent.mkdir(parents=True, exist_ok=True)
                os.replace(dest, aside)
                self._drop_upload(upload_id)
                raise BoxError(
                    "The file did not read back the same as it arrived, so it was set aside and not added. Try again, and tell the host if it happens twice.",
                    status=500,
                )
            added = now()
            bag.append_manifest(bagdir, digest, rel)
            append_line(
                bagdir / "meta" / "box" / "files.jsonl",
                canonical({"hash": digest, "path": rel, "name": rec["name"], "bytes": size, "added": added}),
            )
            self.db.run(
                "INSERT INTO files(account,hash,path,name,bytes,added) VALUES(?,?,?,?,?,?)",
                (account_id, digest, rel, rec["name"], size, added),
            )
            row = self.db.one("SELECT * FROM files WHERE account=? AND hash=?", (account_id, digest))
            info = self.file_info(row)
            self._tls.defer_refresh = True  # one signed refresh for the whole upload, below
            try:
                for app in self.apps:
                    try:
                        app.on_file_added(self, account_id, info, app_meta.get(app.id))
                    except Exception:
                        self.log_error(f"{app.id} could not process a new file")
            finally:
                self._tls.defer_refresh = False
            self._refresh_bag(account_id)
            self._drop_upload(upload_id)
        return {"duplicate": False, "verified": True, "file": info}

    def file_info(self, row: dict) -> dict:
        return {"hash": row["hash"], "name": row["name"], "path": row["path"], "bytes": row["bytes"], "added": row["added"]}

    def file_row(self, account_id: str, digest: str) -> dict:
        if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise NotFound("There is no such file.")
        row = self.db.one("SELECT * FROM files WHERE account=? AND hash=?", (account_id, digest))
        if not row:
            raise NotFound("There is no such file.")
        return row

    def files_of(self, account_id: str, after: str | None = None, limit: int = 500) -> list[dict]:
        rows = self.db.all(
            "SELECT * FROM files WHERE account=? AND (? IS NULL OR added < ?) ORDER BY added DESC, hash LIMIT ?",
            (account_id, after, after, max(1, min(limit, 2000))),
        )
        return [self.file_info(r) for r in rows]

    # ----- meta files (owned by applications) ------------------------------

    def _meta_path(self, account_id: str, app_id: str, name: str) -> Path:
        if not _APP_ID.match(app_id) or not _META_NAME.match(name):
            raise BoxError("That meta file name is not allowed.")
        return self.bag_dir(account_id) / "meta" / app_id / name

    def read_meta(self, account_id: str, app_id: str, name: str, default=None):
        return read_json(self._meta_path(account_id, app_id, name), default)

    def write_meta(self, account_id: str, app_id: str, name: str, value) -> None:
        path = self._meta_path(account_id, app_id, name)
        with self.account_lock(account_id):
            write_json(path, value)
            self._refresh_bag(account_id)

    def append_meta(self, account_id: str, app_id: str, name: str, value: dict) -> None:
        """Add one line to an application's .jsonl meta file."""
        path = self._meta_path(account_id, app_id, name)
        with self.account_lock(account_id):
            append_line(path, canonical(value))
            if not getattr(self._tls, "defer_refresh", False):
                self._refresh_bag(account_id)

    def read_meta_lines(self, account_id: str, app_id: str, name: str) -> list[dict]:
        path = self._meta_path(account_id, app_id, name)
        out = []
        if path.exists():
            for line in path.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    try:
                        out.append(json.loads(line))
                    except ValueError:
                        continue
        return out

    # ----- who may read what ------------------------------------------------

    def view_role(self, viewer: dict, owner: dict) -> str | None:
        """Why viewer may open owner's archive in a logged view, if at all."""
        if viewer["id"] == owner["id"]:
            return None
        if owner["kind"] == "child" and viewer["id"] == owner.get("guardian"):
            return "guardian"
        if viewer["role"] == "host" and self.terms_of(owner["id"]).get("host_may_view"):
            return "host"
        return None

    def open_view(self, viewer: dict, owner_id: str) -> dict:
        owner = self.need_account(owner_id)
        if viewer["id"] == owner_id:
            raise BoxError("This is your own archive.")
        role = self.view_role(viewer, owner)
        if not role:
            raise Forbidden("The terms for this account do not let you look at it. You can see sizes and counts only.")
        grant = new_id("view")
        opened = now()
        until = add_seconds(opened, VIEW_MINUTES * 60)
        self.state("host-view", {"viewer": viewer["id"], "role": role, "scope": "archive", "grant": grant, "until": until}, account=owner_id)
        self.db.run(
            "INSERT INTO view_grants(id,viewer,account,role,opened,expires) VALUES(?,?,?,?,?,?)",
            (grant, viewer["id"], owner_id, role, opened, until),
        )
        return {"grant": grant, "account": owner_id, "name": owner["name"], "role": role, "until": until}

    def active_view(self, viewer: dict, owner_id: str) -> dict | None:
        row = self.db.one(
            "SELECT * FROM view_grants WHERE viewer=? AND account=? AND expires>? ORDER BY expires DESC LIMIT 1",
            (viewer["id"], owner_id, now()),
        )
        if not row:
            return None
        owner = self.account(owner_id)
        if not owner or self.view_role(viewer, owner) != row["role"]:
            self.db.run("DELETE FROM view_grants WHERE id=?", (row["id"],))
            return None
        return row

    def close_view(self, viewer: dict, owner_id: str) -> None:
        self.db.run("DELETE FROM view_grants WHERE viewer=? AND account=?", (viewer["id"], owner_id))

    def end_views(self, owner_id: str, role: str | None = None) -> None:
        if role:
            self.db.run("DELETE FROM view_grants WHERE account=? AND role=?", (owner_id, role))
        else:
            self.db.run("DELETE FROM view_grants WHERE account=?", (owner_id,))

    def access(self, viewer: dict, owner_id: str, digest: str | None = None) -> str | None:
        """The one check every read goes through.

        owner: the archive is the viewer's own.
        share: an application (an album) shares this file with the viewer.
        view:  a logged view is open (host under the terms, or a child's guardian).
        None:  no access.
        """
        if viewer["id"] == owner_id:
            return "owner"
        if digest:
            for app in self.apps:
                try:
                    if app.grants(self, viewer["id"], owner_id, digest):
                        return "share"
                except Exception:
                    self.log_error(f"{app.id} failed a share check")
        if self.active_view(viewer, owner_id):
            return "view"
        return None

    def need_access(self, viewer: dict, owner_id: str, digest: str | None = None) -> str:
        how = self.access(viewer, owner_id, digest)
        if not how:
            raise Forbidden("You do not have access to this.")
        return how

    def note_full_view(self, viewer: dict, owner_id: str, digest: str) -> None:
        """A logged view opened one file at full size. Write it down."""
        grant = self.active_view(viewer, owner_id)
        if grant:
            self.state(
                "host-view",
                {"viewer": viewer["id"], "role": grant["role"], "scope": "file", "grant": grant["id"], "file": digest},
                account=owner_id,
            )

    def original_path(self, viewer: dict, owner_id: str, digest: str) -> tuple[Path, dict]:
        if viewer["id"] != owner_id:
            raise Forbidden("Only the owner can download an original. Others see viewing copies.")
        row = self.file_row(owner_id, digest)
        path = self.bag_dir(owner_id) / row["path"]
        if not inside(self.bag_dir(owner_id) / "data", path) or not path.is_file():
            raise NotFound("The original is missing. Ask the host to run a check.")
        return path, row

    def views_of(self, account_id: str, limit: int = 200) -> list[dict]:
        out = []
        for row in self.db.all(
            "SELECT json FROM statements WHERE type='host-view' AND account=? ORDER BY seq DESC LIMIT ?", (account_id, limit)
        ):
            rec = json.loads(row["json"])
            body = rec["body"]
            out.append(
                {
                    "seq": rec["seq"],
                    "at": rec["at"],
                    "viewer": body["viewer"],
                    "viewer_name": (self.account(body["viewer"]) or {}).get("name", "someone who has left"),
                    "role": body["role"],
                    "scope": body["scope"],
                    "file": body.get("file"),
                }
            )
        return out

    def _init_archive_state(self) -> None:
        self._locks_lock = threading.Lock()
        self._account_locks: dict[str, threading.RLock] = {}
        self._uploads_lock = threading.Lock()
        self._uploads: dict[str, dict] = {}
        self._hashers: dict[str, tuple] = {}
        self._tls = threading.local()
