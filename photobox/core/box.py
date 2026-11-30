# Photo Box
# Copyright (C) 2026 Mike Seiler. SPDX-License-Identifier: AGPL-3.0-or-later (see LICENSE).
"""The Box: one install of Photo Box on one machine, with its storage.

Folder layout (the root):

    box.json                  name, id, storage given, settings
    keys/box-ed25519.pem      the Box's private signing key
    people/acct-*.json        each person: name, kind, role, passphrase hash
    invites/inv-*.json        invitations (a hash of the link secret only)
    archives/acct-*/          each account's archive, a BagIt bag
    log/statements.jsonl      the signed, chained statement log
    log/fixity.jsonl          results of every check
    log/box.log               errors, for the host
    cache/acct-*/             viewing copies (can always be made again)
    staging/                  uploads still arriving
    takeout/                  finished take-outs, kept 7 days
    quarantine/               anything set aside, never deleted by the software
    index.sqlite              the index (rebuilt from the folders when missing)
"""

from __future__ import annotations

import shutil
import threading
import traceback
from pathlib import Path

from photobox import PROTOCOL, VERSION

from .archive import ArchiveMixin
from .care import CareMixin
from .db import DB, INDEX_VERSION
from .errors import BoxError, NotSetUp
from .keys import BoxKey
from .people import PeopleMixin, check_new_passphrase, clean_person_name
from .statements import StatementLog
from .terms import PROMISE_PERCENT, TermsMixin
from .util import clean_text, is_date, now, read_json, write_json

HOST_KINDS = ("family", "company", "community", "municipality")
OPEN_HOST_KINDS = ("family",)
FOLDERS = ("keys", "people", "invites", "archives", "log", "cache", "staging", "takeout", "quarantine")
MIN_STORAGE = 50 * 1024 * 1024


class Box(PeopleMixin, TermsMixin, ArchiveMixin, CareMixin):
    def __init__(self, root: Path, apps=()):
        self.root = Path(root).resolve()
        config = read_json(self.root / "box.json")
        if not config:
            raise NotSetUp(str(self.root))
        self.config = config
        self.key = BoxKey.load(self.root / "keys" / "box-ed25519.pem")
        if self.key.box_id != config["box_id"]:
            raise RuntimeError("The key file does not belong to this Box (the ids differ).")
        for name in FOLDERS:
            (self.root / name).mkdir(exist_ok=True)
        self.apps = list(apps)
        self.home = None  # set by the server when the Box answers on the home network
        self._init_people_state()
        self._init_archive_state()
        self._init_care_state()
        self._terms_lock = threading.RLock()
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []
        index_path = self.root / "index.sqlite"
        fresh = not index_path.exists()
        self.db = DB(index_path)
        for app in self.apps:
            app.init_db(self.db)
        self.log = StatementLog(self.root / "log" / "statements.jsonl", self.key)
        stale = (
            fresh
            or self.db.get("index_version") != INDEX_VERSION
            or str(self.db.get("log_seq", "0")) != str(self.log.seq)
        )
        if stale:
            self.rebuild_index()
        self._load_uploads()
        self.recover()
        for app in self.apps:
            app.start(self)

    # ----- creation --------------------------------------------------------

    @staticmethod
    def is_set_up(root: Path) -> bool:
        return (Path(root) / "box.json").exists()

    @classmethod
    def create(
        cls,
        root: Path,
        *,
        box_name: str,
        host_name: str,
        passphrase: str,
        storage_bytes: int,
        host_allotment_bytes: int,
        host_kind: str = "family",
        disk_installed_on: str | None = None,
        bind: str = "127.0.0.1",
        port: int = 8791,
        apps=(),
    ) -> "Box":
        root = Path(root).resolve()
        if cls.is_set_up(root):
            raise BoxError("This folder already holds a Box.")
        box_name = clean_text(box_name, 60)
        if not box_name:
            raise BoxError("Give the Box a name, for example The Martin family photos.")
        host_name = clean_person_name(host_name)
        check_new_passphrase(passphrase)
        if host_kind not in HOST_KINDS:
            raise BoxError("Choose what kind of host you are.")
        if host_kind not in OPEN_HOST_KINDS:
            raise BoxError("Company, community and municipal hosts come after a legal review. Choose family for now.")
        if disk_installed_on and not is_date(disk_installed_on):
            raise BoxError("Write the date the disk was bought as year-month-day.")
        try:
            storage_bytes = int(storage_bytes)
            host_allotment_bytes = int(host_allotment_bytes)
        except (TypeError, ValueError):
            raise BoxError("Write the storage as a number.")
        root.mkdir(parents=True, exist_ok=True)
        free = shutil.disk_usage(root).free
        if storage_bytes < MIN_STORAGE:
            raise BoxError("Give the Box at least 0.05 GB.")
        if storage_bytes > free:
            raise BoxError(f"This disk has {free / 1e9:.1f} GB free. Give the Box no more than that.")
        if host_allotment_bytes > storage_bytes * PROMISE_PERCENT // 100:
            raise BoxError(f"Your own space must fit inside {PROMISE_PERCENT} per cent of the storage you give the Box.")
        for name in FOLDERS:
            (root / name).mkdir(exist_ok=True)
        key = BoxKey.create(root / "keys" / "box-ed25519.pem")
        config = {
            "v": 1,
            "protocol": PROTOCOL,
            "name": box_name,
            "box_id": key.box_id,
            "public_key": key.public_b64,
            "host_kind": host_kind,
            "created": now(),
            "storage_bytes": storage_bytes,
            "disk_installed_on": disk_installed_on or None,
            "fixity_days": 7,
            "bind": bind,
            "port": int(port),
            "allowed_hosts": [],
            "software": f"Photo Box {VERSION}",
        }
        write_json(root / "box.json", config)
        box = cls(root, apps)
        box.state("box-created", {"name": box_name, "host_kind": host_kind, "storage_bytes": storage_bytes, "public_key": key.public_b64})
        host = box._create_account(host_name, passphrase, "adult", "host")
        terms = box.default_terms("adult", box.check_allotment_value(host_allotment_bytes), host_may_view=False)
        box.state(
            "terms",
            {"terms": terms, "proposed_by": host["id"], "proposed_side": "both", "accepted_by": host["id"], "accepted_side": "both"},
            account=host["id"],
        )
        return box

    # ----- statements ---------------------------------------------------------

    def state(self, type_: str, body: dict, account: str | None = None) -> dict:
        rec = self.log.append(type_, body, account)
        self._index_statement(rec)
        self.apply_statement(rec)
        return rec

    def statements(self, account: str | None = None, before: int | None = None, limit: int = 100) -> list[dict]:
        import json

        sql = "SELECT json FROM statements WHERE (? IS NULL OR account=?) AND (? IS NULL OR seq < ?) ORDER BY seq DESC LIMIT ?"
        rows = self.db.all(sql, (account, account, before, before, max(1, min(limit, 500))))
        return [json.loads(r["json"]) for r in rows]

    # ----- settings ---------------------------------------------------------

    def update_settings(self, by: dict, changes: dict) -> dict:
        if by["role"] != "host":
            raise BoxError("Only the host changes the Box's settings.", status=403)
        body = {}
        if "storage_bytes" in changes:
            try:
                value = int(changes["storage_bytes"])
            except (TypeError, ValueError):
                raise BoxError("Write the storage as a number.")
            in_box = int(self.db.value("SELECT SUM(bytes) FROM files", (), 0))
            free = shutil.disk_usage(self.root).free
            if value > free + in_box:
                raise BoxError(f"This disk can give the Box at most {(free + in_box) / 1e9:.1f} GB.")
            if value * PROMISE_PERCENT // 100 < self.promised():
                raise BoxError("The Box has already promised more than that. Lower an allotment first, with the holder's agreement.")
            if value < MIN_STORAGE:
                raise BoxError("Give the Box at least 0.05 GB.")
            self.config["storage_bytes"] = value
            body["storage_bytes"] = value
        if "disk_installed_on" in changes:
            value = changes["disk_installed_on"] or None
            if value and not is_date(value):
                raise BoxError("Write the date the disk was bought as year-month-day.")
            self.config["disk_installed_on"] = value
            body["disk_installed_on"] = value
        if "fixity_days" in changes:
            try:
                days = int(changes["fixity_days"])
            except (TypeError, ValueError):
                raise BoxError("Write the number of days between checks.")
            if not 1 <= days <= 90:
                raise BoxError("Run a check at least every 90 days, and at most every day.")
            self.config["fixity_days"] = days
            body["fixity_days"] = days
        if not body:
            raise BoxError("Nothing to change.")
        write_json(self.root / "box.json", self.config)
        self.state("box-settings", body)
        return self.config

    def descriptor(self) -> dict:
        return {
            "protocol": PROTOCOL,
            "software": f"Photo Box {VERSION}",
            "box": self.key.box_id,
            "public_key": self.key.public_b64,
            "name": self.config["name"],
            "applications": [app.describe() for app in self.apps],
            "supports": {
                "modes": ["open"],
                "uploads": "pieces",
                "takeout": "bagit",
                "keepers": False,
                "map": False,
            },
        }

    def app(self, app_id: str):
        for app in self.apps:
            if app.id == app_id:
                return app
        return None

    # ----- running ----------------------------------------------------------

    def log_error(self, message: str) -> None:
        detail = traceback.format_exc()
        if detail.strip() == "NoneType: None":
            detail = ""
        try:
            with open(self.root / "log" / "box.log", "a", encoding="utf-8") as f:
                f.write(f"{now()} {message}\n{detail}")
        except OSError:
            pass

    def start_background(self) -> None:
        t = threading.Thread(target=self._background, name="box-care", daemon=True)
        t.start()
        self._threads.append(t)

    def _background(self) -> None:
        ticks = 0
        while not self._stop.wait(60):
            ticks += 1
            try:
                self.cleanup()
                if ticks % 10 == 1 and self.fixity_due():
                    self.run_fixity()
            except Exception:
                self.log_error("background care failed")

    def close(self) -> None:
        self._stop.set()
        for app in self.apps:
            try:
                app.stop()
            except Exception:
                pass
        self.db.close()
