# Photo Box
# Copyright (C) 2026 Mike Seiler. SPDX-License-Identifier: AGPL-3.0-or-later (see LICENSE).
"""Photos: the first application on the Box core.

It adds dates, viewing copies, captions, hiding, and albums that can be shared
with other people in the same Box. Its files in each archive:

    meta/photos/albums.json     {"v":1,"albums":[{id,title,created,items,shared_with}]}
    meta/photos/captions.json   {"v":1,"notes":{hash:{title,caption,hidden,updated}}}
"""

from __future__ import annotations

import json
import queue
import threading
from pathlib import Path

from photobox.core.apps import Application
from photobox.core.errors import BoxError, Forbidden, NotFound
from photobox.core.server import check_id, file_reply
from photobox.core.util import clean_text, inside, is_id, new_id, now

from . import media

ID = r"[a-z2-7]{16}"
ACCT = rf"acct-{ID}"
ALB = rf"alb-{ID}"
HASH = r"[0-9a-f]{64}"
MAX_ALBUMS = 500
MAX_ALBUM_ITEMS = 5000

SCHEMA = """
CREATE TABLE IF NOT EXISTS photos_items(
  account TEXT NOT NULL, hash TEXT NOT NULL, kind TEXT NOT NULL, taken TEXT, width INTEGER, height INTEGER,
  duration_ms INTEGER, has_gps INTEGER, PRIMARY KEY(account, hash));
CREATE INDEX IF NOT EXISTS photos_items_taken ON photos_items(account, taken DESC, hash DESC);
CREATE TABLE IF NOT EXISTS photos_notes(
  account TEXT NOT NULL, hash TEXT NOT NULL, title TEXT, caption TEXT, hidden INTEGER NOT NULL DEFAULT 0, updated TEXT,
  PRIMARY KEY(account, hash));
CREATE TABLE IF NOT EXISTS photos_albums(
  account TEXT NOT NULL, id TEXT NOT NULL, title TEXT NOT NULL, created TEXT NOT NULL, shared TEXT NOT NULL,
  PRIMARY KEY(account, id));
CREATE TABLE IF NOT EXISTS photos_album_items(
  account TEXT NOT NULL, album TEXT NOT NULL, hash TEXT NOT NULL, pos INTEGER NOT NULL, PRIMARY KEY(account, album, hash));
CREATE TABLE IF NOT EXISTS photos_shares(viewer TEXT NOT NULL, account TEXT NOT NULL, album TEXT NOT NULL, PRIMARY KEY(viewer, account, album));
"""


class PhotosApp(Application):
    id = "photos"
    name = "Photos"
    version = "0.1.0"
    stores = "Photos and videos, the date each was taken, captions, and albums."
    host_pathway = (
        "Sizes and counts always. When the terms allow it, a logged view of the timeline and albums made of viewing copies. "
        "Opening the view, and each photo opened at full size, is written to the log the holder reads under Who has looked. "
        "Originals, file names and location data are never shown to the host."
    )
    sealed_meaning = (
        "Photos, videos, captions and albums will be sealed on the holder's own device before upload. "
        "The host will see how many files there are and how much space they use, nothing more."
    )

    def __init__(self):
        self.box = None
        self._queue: queue.Queue = queue.Queue()
        self._stop = threading.Event()
        self._copy_locks: dict[str, threading.Lock] = {}
        self._copy_locks_lock = threading.Lock()

    # ----- life cycle -------------------------------------------------------

    def init_db(self, db) -> None:
        db.script(SCHEMA)

    def forget(self, box) -> None:
        box.db.script(
            "DELETE FROM photos_items; DELETE FROM photos_notes; DELETE FROM photos_albums; DELETE FROM photos_album_items; DELETE FROM photos_shares;"
        )

    def start(self, box) -> None:
        self.box = box
        threading.Thread(target=self._worker, name="photos-copies", daemon=True).start()

    def stop(self) -> None:
        self._stop.set()
        self._queue.put(None)

    # ----- new files ----------------------------------------------------------

    def inspect(self, path: Path, name: str, hint: dict) -> dict | None:
        return media.inspect(path, hint)

    def on_file_added(self, box, account: str, file: dict, meta: dict | None) -> None:
        meta = dict(meta or {"kind": "other"})
        if not meta.get("taken"):
            meta["taken"] = file["added"].replace("Z", "")
        self._index_item(box, account, file["hash"], meta)
        box.append_meta(account, "photos", "items.jsonl", {"hash": file["hash"], **meta})
        if meta.get("kind") in ("image", "video"):
            self._queue.put((account, file["hash"]))

    def _index_item(self, box, account: str, digest: str, meta: dict) -> None:
        box.db.run(
            "INSERT OR REPLACE INTO photos_items(account,hash,kind,taken,width,height,duration_ms,has_gps) VALUES(?,?,?,?,?,?,?,?)",
            (
                account,
                digest,
                meta.get("kind") or "other",
                meta.get("taken"),
                meta.get("width"),
                meta.get("height"),
                meta.get("duration_ms"),
                int(bool(meta.get("has_gps"))),
            ),
        )

    def rebuild(self, box, account: str) -> None:
        box.db.run("DELETE FROM photos_items WHERE account=?", (account,))
        bagdir = box.bag_dir(account)
        known = {r["hash"]: r for r in box.read_meta_lines(account, "photos", "items.jsonl") if "hash" in r}
        for row in box.db.all("SELECT hash, path, name, added FROM files WHERE account=?", (account,)):
            meta = known.get(row["hash"])
            if meta is None:
                path = bagdir / row["path"]
                meta = media.inspect(path, {})["meta"] if path.is_file() else {"kind": "other"}
            if not meta.get("taken"):
                meta["taken"] = row["added"].replace("Z", "")
            self._index_item(box, account, row["hash"], meta)
        self._load_meta(box, account)

    def _load_meta(self, box, account: str) -> None:
        box.db.run("DELETE FROM photos_notes WHERE account=?", (account,))
        box.db.run("DELETE FROM photos_albums WHERE account=?", (account,))
        box.db.run("DELETE FROM photos_album_items WHERE account=?", (account,))
        box.db.run("DELETE FROM photos_shares WHERE account=?", (account,))
        notes = (box.read_meta(account, "photos", "captions.json") or {}).get("notes", {})
        for digest, n in notes.items():
            box.db.run(
                "INSERT INTO photos_notes(account,hash,title,caption,hidden,updated) VALUES(?,?,?,?,?,?)",
                (account, digest, n.get("title", ""), n.get("caption", ""), int(bool(n.get("hidden"))), n.get("updated")),
            )
        for alb in (box.read_meta(account, "photos", "albums.json") or {}).get("albums", []):
            self._index_album(box, account, alb)

    def _index_album(self, box, account: str, alb: dict) -> None:
        box.db.run(
            "INSERT OR REPLACE INTO photos_albums(account,id,title,created,shared) VALUES(?,?,?,?,?)",
            (account, alb["id"], alb["title"], alb["created"], json.dumps(alb.get("shared_with", []))),
        )
        box.db.run("DELETE FROM photos_album_items WHERE account=? AND album=?", (account, alb["id"]))
        for pos, digest in enumerate(alb.get("items", [])):
            box.db.run("INSERT OR IGNORE INTO photos_album_items(account,album,hash,pos) VALUES(?,?,?,?)", (account, alb["id"], digest, pos))
        box.db.run("DELETE FROM photos_shares WHERE account=? AND album=?", (account, alb["id"]))
        for viewer in alb.get("shared_with", []):
            box.db.run("INSERT OR IGNORE INTO photos_shares(viewer,account,album) VALUES(?,?,?)", (viewer, account, alb["id"]))

    # ----- viewing copies ---------------------------------------------------

    def _copy_path(self, box, account: str, digest: str, size: str) -> Path:
        suffix = "mp4" if size == "video" else "jpg"
        return box.cache_dir(account) / f"{digest}.{size}.{suffix}"

    def _lock_for(self, key: str) -> threading.Lock:
        with self._copy_locks_lock:
            lock = self._copy_locks.get(key)
            if lock is None:
                lock = self._copy_locks[key] = threading.Lock()
            return lock

    def ensure_copy(self, box, account: str, digest: str, size: str) -> Path | None:
        target = self._copy_path(box, account, digest, size)
        if target.exists():
            return target
        item = box.db.one("SELECT * FROM photos_items WHERE account=? AND hash=?", (account, digest))
        row = box.db.one("SELECT path FROM files WHERE account=? AND hash=?", (account, digest))
        if not item or not row or item["kind"] not in ("image", "video"):
            return None
        src = box.bag_dir(account) / row["path"]
        if not inside(box.bag_dir(account) / "data", src) or not src.is_file():
            return None
        with self._lock_for(f"{account}/{digest}/{size}"):
            if target.exists():
                return target
            if size == "video":
                ok = item["kind"] == "video" and media.make_playable(src, target)
            else:
                ok = media.make_still(src, target, size, item["kind"], item["duration_ms"])
            return target if ok else None

    def _worker(self) -> None:
        while not self._stop.is_set():
            job = self._queue.get()
            if job is None:
                return
            account, digest = job
            try:
                item = self.box.db.one("SELECT kind FROM photos_items WHERE account=? AND hash=?", (account, digest))
                for size in ("t", "v") + (("video",) if item and item["kind"] == "video" else ()):
                    self.ensure_copy(self.box, account, digest, size)
            except Exception:
                self.box.log_error("a viewing copy could not be made")

    # ----- sharing ----------------------------------------------------------

    def grants(self, box, viewer: str, owner: str, digest: str) -> bool:
        return bool(
            box.db.one(
                "SELECT 1 FROM photos_shares s JOIN photos_album_items i ON i.account=s.account AND i.album=s.album "
                "WHERE s.viewer=? AND s.account=? AND i.hash=? LIMIT 1",
                (viewer, owner, digest),
            )
        )

    # ----- reading ------------------------------------------------------------

    def _item_out(self, box, row: dict, how: str) -> dict:
        out = {
            "owner": row["account"],
            "hash": row["hash"],
            "kind": row["kind"],
            "taken": row["taken"],
            "width": row["width"],
            "height": row["height"],
            "duration_ms": row["duration_ms"],
            "title": row.get("title") or "",
            "caption": row.get("caption") or "",
        }
        if how == "owner":
            out["hidden"] = bool(row.get("hidden"))
            out["name"] = row.get("name")
            out["bytes"] = row.get("bytes")
            out["has_gps"] = bool(row.get("has_gps"))
        return out

    ITEM_SQL = (
        "SELECT i.*, n.title, n.caption, COALESCE(n.hidden,0) AS hidden, f.name, f.bytes FROM photos_items i "
        "JOIN files f ON f.account=i.account AND f.hash=i.hash "
        "LEFT JOIN photos_notes n ON n.account=i.account AND n.hash=i.hash "
    )

    def timeline(self, req, box):
        owner = req.q("account") or req.account["id"]
        owner = check_id(owner, "acct")
        how = box.need_access(req.account, owner)
        if how == "share":
            raise Forbidden("You can see this person's shared albums, not their whole timeline.")
        limit = max(1, min(int(req.q("limit", "300")), 1000))
        before = req.q("before")
        show_hidden = how == "owner" and req.q("hidden") == "1"
        args = [owner]
        where = "WHERE i.account=?"
        if show_hidden:
            where += " AND COALESCE(n.hidden,0)=1"
        else:
            where += " AND COALESCE(n.hidden,0)=0"
        if before and "|" in before:
            taken, digest = before.split("|", 1)
            where += " AND (COALESCE(i.taken,'') < ? OR (COALESCE(i.taken,'') = ? AND i.hash < ?))"
            args += [taken, taken, digest]
        rows = box.db.all(self.ITEM_SQL + where + " ORDER BY COALESCE(i.taken,'') DESC, i.hash DESC LIMIT ?", tuple(args + [limit]))
        items = [self._item_out(box, r, how) for r in rows]
        more = len(rows) == limit
        cursor = f"{rows[-1]['taken'] or ''}|{rows[-1]['hash']}" if rows and more else None
        return {"owner": owner, "access": how, "items": items, "next": cursor, "total": box.file_count(owner) if how == "owner" else None}

    def item(self, req, box, owner, digest):
        how = box.need_access(req.account, owner, digest)
        row = box.db.one(self.ITEM_SQL + "WHERE i.account=? AND i.hash=?", (owner, digest))
        if not row:
            raise NotFound("There is no such photo.")
        out = self._item_out(box, row, how)
        if how == "owner":
            out["albums"] = [
                r["album"] for r in box.db.all("SELECT album FROM photos_album_items WHERE account=? AND hash=?", (owner, digest))
            ]
        return out

    def copy(self, req, box, owner, digest, size):
        how = box.need_access(req.account, owner, digest)
        path = self.ensure_copy(box, owner, digest, size)
        if not path:
            raise NotFound("There is no viewing copy for this file.")
        if how == "view" and size in ("v", "video"):
            box.note_full_view(req.account, owner, digest)
        ctype = "video/mp4" if size == "video" else "image/jpeg"
        return file_reply(path, ctype, cache="private, max-age=86400" if how == "owner" else "no-store")

    # ----- captions and hiding ----------------------------------------------

    def notes(self, req, box):
        data = req.json()
        me = req.account["id"]
        digest = data.get("hash")
        box.file_row(me, digest)
        with box.account_lock(me):
            doc = box.read_meta(me, "photos", "captions.json") or {"v": 1, "notes": {}}
            note = doc["notes"].get(digest, {"title": "", "caption": "", "hidden": False})
            if "title" in data:
                note["title"] = clean_text(data["title"], 120)
            if "caption" in data:
                note["caption"] = clean_text(data["caption"], 2000, allow_newlines=True)
            if "hidden" in data:
                note["hidden"] = bool(data["hidden"])
            note["updated"] = now()
            doc["notes"][digest] = note
            box.write_meta(me, "photos", "captions.json", doc)
            box.db.run(
                "INSERT OR REPLACE INTO photos_notes(account,hash,title,caption,hidden,updated) VALUES(?,?,?,?,?,?)",
                (me, digest, note["title"], note["caption"], int(note["hidden"]), note["updated"]),
            )
        return {"note": note}

    # ----- albums -----------------------------------------------------------

    def _album_summary(self, box, account: str, row: dict, how: str) -> dict:
        count = box.db.value("SELECT COUNT(*) FROM photos_album_items WHERE account=? AND album=?", (account, row["id"]), 0)
        cover = box.db.one(
            "SELECT i.hash FROM photos_album_items i JOIN photos_items p ON p.account=i.account AND p.hash=i.hash "
            "WHERE i.account=? AND i.album=? AND p.kind IN ('image','video') ORDER BY i.pos LIMIT 1",
            (account, row["id"]),
        )
        out = {"owner": account, "id": row["id"], "title": row["title"], "created": row["created"], "count": count, "cover": cover["hash"] if cover else None}
        if how == "owner":
            out["shared_with"] = json.loads(row["shared"])
        else:
            owner = box.account(account)
            out["owner_name"] = owner["name"] if owner else ""
        return out

    def albums(self, req, box):
        me = req.account["id"]
        owner = req.q("account")
        if owner and owner != me:
            owner = check_id(owner, "acct")
            if box.need_access(req.account, owner) != "view":
                raise Forbidden("You do not have access to this.")
            rows = box.db.all("SELECT * FROM photos_albums WHERE account=? ORDER BY created DESC", (owner,))
            return {"mine": [], "shared": [], "albums": [self._album_summary(box, owner, r, "view") for r in rows]}
        mine = [self._album_summary(box, me, r, "owner") for r in box.db.all("SELECT * FROM photos_albums WHERE account=? ORDER BY created DESC", (me,))]
        shared = []
        for s in box.db.all("SELECT * FROM photos_shares WHERE viewer=?", (me,)):
            row = box.db.one("SELECT * FROM photos_albums WHERE account=? AND id=?", (s["account"], s["album"]))
            if row:
                shared.append(self._album_summary(box, s["account"], row, "share"))
        return {"mine": mine, "shared": shared}

    def _albums_doc(self, box, account: str) -> dict:
        return box.read_meta(account, "photos", "albums.json") or {"v": 1, "albums": []}

    def _save_album(self, box, account: str, doc: dict, alb: dict | None, removed: str | None = None) -> None:
        box.write_meta(account, "photos", "albums.json", doc)
        if alb:
            self._index_album(box, account, alb)
        if removed:
            for table in ("photos_albums", "photos_album_items", "photos_shares"):
                col = "id" if table == "photos_albums" else "album"
                box.db.run(f"DELETE FROM {table} WHERE account=? AND {col}=?", (account, removed))

    def album_create(self, req, box):
        me = req.account["id"]
        title = clean_text(req.json().get("title"), 80)
        if not title:
            raise BoxError("Give the album a name.")
        with box.account_lock(me):
            doc = self._albums_doc(box, me)
            if len(doc["albums"]) >= MAX_ALBUMS:
                raise BoxError(f"An archive can hold {MAX_ALBUMS} albums.")
            alb = {"id": new_id("alb"), "title": title, "created": now(), "items": [], "shared_with": []}
            doc["albums"].append(alb)
            self._save_album(box, me, doc, alb)
        return self._album_summary(box, me, box.db.one("SELECT * FROM photos_albums WHERE account=? AND id=?", (me, alb["id"])), "owner")

    def _find(self, doc: dict, album: str) -> dict:
        for alb in doc["albums"]:
            if alb["id"] == album:
                return alb
        raise NotFound("There is no such album.")

    def album_change(self, req, box, album):
        me = req.account["id"]
        data = req.json()
        with box.account_lock(me):
            doc = self._albums_doc(box, me)
            alb = self._find(doc, album)
            if "title" in data:
                title = clean_text(data["title"], 80)
                if not title:
                    raise BoxError("Give the album a name.")
                alb["title"] = title
            for digest in data.get("add") or []:
                box.file_row(me, digest)
                if digest not in alb["items"]:
                    if len(alb["items"]) >= MAX_ALBUM_ITEMS:
                        raise BoxError(f"An album can hold {MAX_ALBUM_ITEMS} items.")
                    alb["items"].append(digest)
            remove = set(data.get("remove") or [])
            if remove:
                alb["items"] = [d for d in alb["items"] if d not in remove]
            self._save_album(box, me, doc, alb)
        return {"ok": True, "count": len(alb["items"])}

    def album_share(self, req, box, album):
        me = req.account["id"]
        people = req.json().get("with")
        if not isinstance(people, list):
            raise BoxError("Choose who to share with.")
        clean = []
        for pid in people:
            if not is_id(pid, "acct") or not box.account(pid):
                raise BoxError("Albums can be shared only with people in this Box.")
            if pid != me and pid not in clean:
                clean.append(pid)
        with box.account_lock(me):
            doc = self._albums_doc(box, me)
            alb = self._find(doc, album)
            alb["shared_with"] = clean
            self._save_album(box, me, doc, alb)
        box.state("album-share", {"album": album, "with": clean}, account=me)
        return {"ok": True, "shared_with": clean}

    def album_delete(self, req, box, album):
        me = req.account["id"]
        with box.account_lock(me):
            doc = self._albums_doc(box, me)
            alb = self._find(doc, album)
            doc["albums"] = [a for a in doc["albums"] if a["id"] != album]
            self._save_album(box, me, doc, None, removed=album)
        if alb.get("shared_with"):
            box.state("album-share", {"album": album, "with": []}, account=me)
        return {"ok": True}

    def album_get(self, req, box, owner, album):
        me = req.account
        row = box.db.one("SELECT * FROM photos_albums WHERE account=? AND id=?", (owner, album))
        if not row:
            raise NotFound("There is no such album.")
        if me["id"] == owner:
            how = "owner"
        elif box.db.one("SELECT 1 FROM photos_shares WHERE viewer=? AND account=? AND album=?", (me["id"], owner, album)):
            how = "share"
        elif box.active_view(me, owner):
            how = "view"
        else:
            raise Forbidden("You do not have access to this album.")
        rows = box.db.all(
            self.ITEM_SQL.replace("FROM photos_items i", "FROM photos_album_items a JOIN photos_items i ON i.account=a.account AND i.hash=a.hash")
            + "WHERE a.account=? AND a.album=? ORDER BY a.pos",
            (owner, album),
        )
        return {"album": self._album_summary(box, owner, row, how), "access": how, "items": [self._item_out(box, r, how) for r in rows]}

    # ----- routes -------------------------------------------------------------

    def routes(self) -> list:
        return [
            ("GET", r"timeline", self.timeline, "user"),
            ("GET", rf"item/(?P<owner>{ACCT})/(?P<digest>{HASH})", self.item, "user"),
            ("GET", rf"copy/(?P<owner>{ACCT})/(?P<digest>{HASH})/(?P<size>t|v|video)", self.copy, "user"),
            ("POST", r"notes", self.notes, "user"),
            ("GET", r"albums", self.albums, "user"),
            ("POST", r"albums", self.album_create, "user"),
            ("GET", rf"albums/(?P<owner>{ACCT})/(?P<album>{ALB})", self.album_get, "user"),
            ("POST", rf"albums/(?P<album>{ALB})", self.album_change, "user"),
            ("POST", rf"albums/(?P<album>{ALB})/share", self.album_share, "user"),
            ("DELETE", rf"albums/(?P<album>{ALB})", self.album_delete, "user"),
        ]
