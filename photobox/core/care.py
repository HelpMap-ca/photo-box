# Photo Box
# Licence: not chosen yet. See docs/DECISIONS.md.
"""Looking after the Box: health, readiness, the fixity check, take-out,
rebuilding the index from the folders, and recovery after a crash."""

from __future__ import annotations

import datetime as _dt
import json
import os
import shutil
import threading
import time
import zipfile
from pathlib import Path

from . import bag
from .errors import BoxError, Forbidden, NotFound
from .statements import verify_log
from .util import (
    age_seconds,
    append_line,
    canonical,
    clean_name,
    hash_file,
    is_id,
    new_id,
    now,
    read_json,
)

TOOLS_DIR = Path(__file__).resolve().parents[2] / "tools"
FIXITY_DAYS = 7
KEEP_DAYS = 7
DISK_YEARS = 5

TAKEOUT_README = """Photo Box take-out
==================

This folder is a complete copy of one person's Photo Box archive. You do not
need Photo Box to use it.

What is here
------------
bag/data/                Your original files, exactly as they were uploaded,
                         in folders by year and by year-month.
bag/meta/                Albums, captions and other notes, as plain JSON text.
bag/manifest-sha256.txt  A fingerprint (SHA-256) for every original file.
bag/tagmanifest-sha256.txt and bag/photobox-signature.json
                         Fingerprints of the lists above, signed by the Box.
statements.jsonl         Every signed record the Box wrote about this account:
                         terms, changes, shares, views by the host, take-outs.
box-public-key.txt       The Box's public key, used to check the signatures.
verify.py, verify.mjs    Two small programs that check this take-out.

The bag/ folder follows BagIt (RFC 8493), the format libraries and archives
use, so archive tools can read it too.

How to check it
---------------
With Python 3:   python verify.py bag
With Node:       node verify.mjs bag

Either program reads every file again and compares it with its fingerprint.
It says "All {count} files match" when nothing has changed. The Node program
also checks the Box's signatures. The Python program checks them when the
Python "cryptography" package is installed.

Keep this take-out somewhere other than the Box, for example on a USB drive
at home. Make a new one from time to time.

Made {made} by the Photo Box "{box}" ({box_id}).
"""


class CareMixin:
    # ----- health and readiness -----------------------------------------

    def health(self) -> dict:
        disk = shutil.disk_usage(self.root)
        used = int(self.db.value("SELECT SUM(bytes) FROM files", (), 0))
        last = self.last_fixity()
        cohost = self.cohost()
        storage = int(self.config["storage_bytes"])
        promised = self.promised()
        installed = self.config.get("disk_installed_on")
        replace_by = None
        if installed:
            d = _dt.date.fromisoformat(installed)
            try:
                replace_by = d.replace(year=d.year + DISK_YEARS).isoformat()
            except ValueError:
                replace_by = (d + _dt.timedelta(days=365 * DISK_YEARS)).isoformat()
        notices = []
        notices.append(
            "This Box keeps 1 copy of everything. A failed disk would lose it. Make a take-out and keep it at home. Backup on other computers arrives in a later version."
        )
        if not cohost:
            notices.append("No successor for this Box. The host should name a co-host who can carry on or close the Box.")
        if not last:
            notices.append("No check has run yet. A check reads every file and compares it with its fingerprint.")
        elif not last["ok"]:
            notices.append(f"The last check found {last['problem_count']} problem(s). The host should look at them now.")
        if disk.free < max(0, promised - used):
            notices.append("The disk has less free space than this Box has promised.")
        if replace_by and replace_by <= now()[:10]:
            notices.append("The disk is 5 years old. Plan to replace it.")
        if self.config.get("bind") not in ("127.0.0.1", "localhost", "::1"):
            notices.append("This Box answers on the home network. In this version, passphrases travel there without encryption.")
        return {
            "box": {"name": self.config["name"], "id": self.key.box_id, "host_kind": self.config.get("host_kind", "family")},
            "copies": 1,
            "copies_goal": 3,
            "fixity": {
                "last": last["at"] if last else None,
                "ok": bool(last and last["ok"]),
                "problem_count": last["problem_count"] if last else 0,
                "next_due": self._fixity_next_due(last),
                "interval_days": int(self.config.get("fixity_days", FIXITY_DAYS)),
            },
            "storage": {
                "box_bytes": storage,
                "promised": promised,
                "promise_limit": self.promise_limit(),
                "used": used,
                "disk_total": disk.total,
                "disk_free": disk.free,
            },
            "cohost": {"named": bool(cohost), "name": cohost["name"] if cohost else None},
            "disk": {"installed_on": installed, "replace_by": replace_by},
            "accounts": int(self.db.value("SELECT COUNT(*) FROM accounts", (), 0)),
            "running_check": self._fixity_running,
            "notices": notices,
        }

    def readiness(self, account_id: str) -> dict:
        terms = self.terms_of(account_id)
        successor = self.db.one(
            "SELECT json FROM statements WHERE type='successor' AND account=? ORDER BY seq DESC LIMIT 1", (account_id,)
        )
        takeout = self.db.one(
            "SELECT at FROM statements WHERE type='takeout-receipt' AND account=? ORDER BY seq DESC LIMIT 1", (account_id,)
        )
        return {
            "mode": terms["mode"],
            "host_may_view": terms["host_may_view"],
            "successor_named": bool(successor),
            "last_takeout": takeout["at"] if takeout else None,
        }

    # ----- fixity -------------------------------------------------------------

    def last_fixity(self) -> dict | None:
        row = self.db.one("SELECT json FROM fixity ORDER BY id DESC LIMIT 1")
        return json.loads(row["json"]) if row else None

    def _fixity_next_due(self, last) -> str | None:
        if not last:
            return now()
        days = int(self.config.get("fixity_days", FIXITY_DAYS))
        return (_dt.datetime.strptime(last["at"], "%Y-%m-%dT%H:%M:%SZ") + _dt.timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")

    def fixity_due(self) -> bool:
        due = self._fixity_next_due(self.last_fixity())
        return due is not None and due <= now()

    def run_fixity(self) -> dict:
        """Read every file in every archive and the whole statement log."""
        if not self._fixity_lock.acquire(blocking=False):
            return {"running": True}
        self._fixity_running = True
        try:
            started = time.time()
            problems = []
            files = total = 0
            accounts = self.accounts()
            for acct in accounts:
                bagdir = self.bag_dir(acct["id"])
                with self.account_lock(acct["id"]):
                    rep = bag.verify(bagdir, self.key.public_b64)
                files += rep["files"]
                total += rep["bytes"]
                who = {"account": acct["id"], "name": acct["name"]}
                for c in rep["changed"]:
                    problems.append({**who, "kind": "changed", "path": c["path"], "expected": c["expected"], "actual": c["actual"]})
                for m in rep["missing"]:
                    problems.append({**who, "kind": "missing", "path": m})
                for e in rep["extra"]:
                    problems.append({**who, "kind": "extra", "path": e})
                for t in rep["tags"]:
                    problems.append({**who, "kind": "list " + t["problem"], "path": t["path"]})
                if rep["signature"] != "ok":
                    problems.append({**who, "kind": "signature " + rep["signature"], "path": bag.SIGNATURE})
            with self.log.lock:
                log_report = verify_log(self.log.path, self.key.public_b64)
            for p in log_report["problems"]:
                problems.append({"kind": "log", "path": "log/statements.jsonl", "line": p.get("line"), "detail": p["problem"]})
            result = {
                "at": now(),
                "ok": not problems,
                "accounts": len(accounts),
                "files": files,
                "bytes": total,
                "milliseconds": int((time.time() - started) * 1000),
                "problem_count": len(problems),
                "problems": problems[:500],
                "log": {"ok": log_report["ok"], "count": log_report["count"]},
            }
            append_line(self.root / "log" / "fixity.jsonl", canonical(result))
            self.db.run("INSERT INTO fixity(at,ok,json) VALUES(?,?,?)", (result["at"], int(result["ok"]), json.dumps(result)))
            return result
        finally:
            self._fixity_running = False
            self._fixity_lock.release()

    # ----- take-out -------------------------------------------------------

    def start_takeout(self, by: dict, account_id: str) -> dict:
        target = self.need_account(account_id)
        if not self._may_take_out(by, target):
            raise Forbidden("Only the account holder, or a child's guardian, can make a take-out.")
        with self._jobs_lock:
            for job in self._jobs.values():
                if job["account"] == account_id and job["status"] == "building":
                    return dict(job)
            job = {"id": new_id("out"), "account": account_id, "by": by["id"], "status": "building", "done": 0, "total": 0, "created": now()}
            self._jobs[job["id"]] = job
        threading.Thread(target=self._build_takeout, args=(job,), name="takeout", daemon=True).start()
        return dict(job)

    def takeout_job(self, by: dict, job_id: str) -> dict:
        with self._jobs_lock:
            job = self._jobs.get(job_id)
        if not job:
            raise NotFound("That take-out is not on this Box any more. Make a new one.")
        target = self.need_account(job["account"])
        if not self._may_take_out(by, target):
            raise Forbidden("This take-out belongs to someone else.")
        return dict(job)

    def _may_take_out(self, by: dict, target: dict) -> bool:
        """The holder (a child too: they are the child's own photos) or a child's guardian."""
        return by["id"] == target["id"] or "holder" in self.side_of(by, target)

    def takeout_file(self, by: dict, job_id: str) -> tuple[Path, str]:
        job = self.takeout_job(by, job_id)
        if job["status"] != "ready":
            raise BoxError("This take-out is not ready yet.")
        return self.root / "takeout" / f"{job['id']}.zip", job["filename"]

    def _build_takeout(self, job: dict) -> None:
        try:
            account_id = job["account"]
            acct = self.need_account(account_id)
            stamp = now()[:10]
            slug = clean_name(acct["name"]).replace(" ", "-").lower() or "archive"
            top = f"photobox-takeout-{slug}-{stamp}"
            out_dir = self.root / "takeout"
            out_dir.mkdir(exist_ok=True)
            tmp = out_dir / f"{job['id']}.zip.part"
            final = out_dir / f"{job['id']}.zip"
            bagdir = self.bag_dir(account_id)
            with self.account_lock(account_id):
                self._refresh_bag(account_id)
                tag_digest = hash_file(bagdir / bag.TAGMANIFEST)[0]
                paths = sorted(p for p in bagdir.rglob("*") if p.is_file() and not p.name.startswith("."))
                job["total"] = len(paths)
                lines = []
                with self.log.lock:
                    for rec in self.log.records():
                        if rec.get("account") == account_id:
                            lines.append(canonical(rec).decode("utf-8"))
                readme = TAKEOUT_README.format(
                    count=self.file_count(account_id), made=now(), box=self.config["name"], box_id=self.key.box_id
                )
                total = 0
                with zipfile.ZipFile(tmp, "w", zipfile.ZIP_STORED, allowZip64=True, strict_timestamps=False) as z:
                    z.writestr(f"{top}/README.txt", readme)
                    z.write(TOOLS_DIR / "verify.py", f"{top}/verify.py")
                    z.write(TOOLS_DIR / "verify.mjs", f"{top}/verify.mjs")
                    z.writestr(f"{top}/box-public-key.txt", self.key.public_b64 + "\n")
                    z.writestr(f"{top}/statements.jsonl", "".join(line + "\n" for line in lines))
                    for p in paths:
                        z.write(p, f"{top}/bag/{p.relative_to(bagdir).as_posix()}")
                        total += p.stat().st_size
                        job["done"] += 1
            zip_digest = hash_file(tmp)[0]
            os.replace(tmp, final)
            self.state(
                "takeout-receipt",
                {
                    "job": job["id"],
                    "files": self.file_count(account_id),
                    "bytes": total,
                    "tagmanifest_sha256": tag_digest,
                    "zip_sha256": zip_digest,
                },
                account=account_id,
            )
            job.update(status="ready", filename=f"{top}.zip", bytes=final.stat().st_size, ready=now())
        except Exception as exc:  # report, never crash the Box
            self.log_error(f"take-out failed: {exc!r}")
            job.update(status="failed", error="The take-out could not be made. The Box's log has the details.")

    # ----- rebuild and recovery --------------------------------------------

    def apply_statement(self, rec: dict) -> None:
        """Update the index from one statement. Used live and when rebuilding."""
        t = rec["type"]
        body = rec["body"]
        acct = rec.get("account")
        if t == "terms":
            self.db.run(
                "INSERT INTO terms(account,seq,json) VALUES(?,?,?) ON CONFLICT(account) DO UPDATE SET seq=excluded.seq, json=excluded.json WHERE excluded.seq > terms.seq",
                (acct, rec["seq"], json.dumps(body["terms"])),
            )
            if body.get("proposal"):
                self.db.run(
                    "UPDATE proposals SET status='accepted', answered_by=?, answered=? WHERE id=?",
                    (body.get("accepted_by"), rec["at"], body["proposal"]),
                )
        elif t == "terms-proposal":
            self.db.run(
                "INSERT OR IGNORE INTO proposals(id,account,by,side,changes,created,status) VALUES(?,?,?,?,?,?,'waiting')",
                (body["proposal"], acct, body["by"], body["side"], json.dumps(body["changes"]), rec["at"]),
            )
        elif t in ("terms-declined", "terms-withdrawn"):
            status = "declined" if t == "terms-declined" else "withdrawn"
            self.db.run("UPDATE proposals SET status=?, answered_by=?, answered=? WHERE id=?", (status, body.get("by"), rec["at"], body["proposal"]))
        elif t == "co-host":
            self.db.put("cohost", body.get("account") or "")

    def _index_statement(self, rec: dict) -> None:
        self.db.run(
            "INSERT OR IGNORE INTO statements(seq,type,account,at,json) VALUES(?,?,?,?,?)",
            (rec["seq"], rec["type"], rec.get("account"), rec["at"], json.dumps(rec)),
        )
        self.db.put("log_seq", rec["seq"])

    def rebuild_index(self) -> dict:
        """Throw the index away and build it again from the folders."""
        started = time.time()
        with self.db.lock:
            self.db.script(
                "DELETE FROM accounts; DELETE FROM terms; DELETE FROM proposals; DELETE FROM invites; DELETE FROM files;"
                "DELETE FROM statements; DELETE FROM fixity; DELETE FROM view_grants; DELETE FROM kv;"
            )
            for app in self.apps:
                app.forget(self)
        for path in sorted((self.root / "people").glob("acct-*.json")):
            person = read_json(path)
            if person:
                self._index_person(person)
        for path in sorted((self.root / "invites").glob("inv-*.json")):
            inv = read_json(path)
            if inv:
                self._index_invite(inv)
        for rec in self.log.records():
            self._index_statement(rec)
            self.apply_statement(rec)
        for acct in self.accounts():
            self._index_files(acct["id"])
            for app in self.apps:
                app.rebuild(self, acct["id"])
        fix_log = self.root / "log" / "fixity.jsonl"
        if fix_log.exists():
            for line in fix_log.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    result = json.loads(line)
                    self.db.run("INSERT INTO fixity(at,ok,json) VALUES(?,?,?)", (result["at"], int(result["ok"]), json.dumps(result)))
        from .db import INDEX_VERSION

        self.db.put("index_version", INDEX_VERSION)
        self.db.put("log_seq", self.log.seq)
        return {"seconds": round(time.time() - started, 2), "accounts": len(self.accounts())}

    def _index_files(self, account_id: str) -> None:
        bagdir = self.bag_dir(account_id)
        if not bagdir.exists():
            return
        listed = {rel: digest for digest, rel in bag.read_manifest(bagdir)}
        names = {}
        files_log = bagdir / "meta" / "box" / "files.jsonl"
        if files_log.exists():
            for line in files_log.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    r = json.loads(line)
                    names[r["path"]] = r
        for rel, digest in listed.items():
            r = names.get(rel) or {}
            path = bagdir / rel
            size = r.get("bytes") or (path.stat().st_size if path.exists() else 0)
            self.db.run(
                "INSERT OR IGNORE INTO files(account,hash,path,name,bytes,added) VALUES(?,?,?,?,?,?)",
                (account_id, digest, rel, r.get("name") or Path(rel).name, size, r.get("added") or now()),
            )

    def recover(self) -> list[str]:
        """After a crash: finish what was half done. Never deletes an original."""
        notes = []
        for acct in self.accounts():
            account_id = acct["id"]
            bagdir = self.bag_dir(account_id)
            if not (bagdir / "bagit.txt").exists():
                self.open_archive(account_id)
                notes.append(f"made the archive folder for {account_id}")
                continue
            with self.account_lock(account_id):
                listed = {rel: digest for digest, rel in bag.read_manifest(bagdir)}
                known_hashes = set(listed.values())
                changed = False
                data = bagdir / "data"
                for p in sorted(data.rglob("*")) if data.exists() else []:
                    if not p.is_file():
                        continue
                    rel = p.relative_to(bagdir).as_posix()
                    if rel in listed:
                        continue
                    digest, size = hash_file(p)
                    if digest in known_hashes:
                        aside = self.root / "quarantine" / f"{account_id}-{p.name}"
                        aside.parent.mkdir(parents=True, exist_ok=True)
                        os.replace(p, aside)
                        notes.append(f"set aside a second copy of a file in {account_id}")
                        continue
                    bag.append_manifest(bagdir, digest, rel)
                    listed[rel] = digest
                    known_hashes.add(digest)
                    changed = True
                    notes.append(f"added a stored file missing from the list in {account_id}")
                files_log = bagdir / "meta" / "box" / "files.jsonl"
                logged = set()
                if files_log.exists():
                    for line in files_log.read_text(encoding="utf-8").splitlines():
                        if line.strip():
                            logged.add(json.loads(line)["path"])
                for rel, digest in listed.items():
                    if rel not in logged and (bagdir / rel).exists():
                        stat = (bagdir / rel).stat()
                        added = _dt.datetime.fromtimestamp(stat.st_mtime, _dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                        append_line(
                            files_log,
                            canonical({"hash": digest, "path": rel, "name": Path(rel).name, "bytes": stat.st_size, "added": added}),
                        )
                        changed = True
                if changed:
                    self._index_files(account_id)
                    self._refresh_bag(account_id)
                    for app in self.apps:
                        app.rebuild(self, account_id)
        return notes

    def cleanup(self) -> None:
        stamp = now()
        self.db.run("DELETE FROM sessions WHERE expires < ?", (stamp,))
        self.db.run("DELETE FROM view_grants WHERE expires < ?", (stamp,))
        with self._uploads_lock:
            stale = [u["id"] for u in self._uploads.values() if age_seconds(u["created"]) > KEEP_DAYS * 86400]
        for upload_id in stale:
            self._drop_upload(upload_id)
        out_dir = self.root / "takeout"
        if out_dir.exists():
            for p in out_dir.glob("out-*.zip*"):
                if time.time() - p.stat().st_mtime > KEEP_DAYS * 86400:
                    p.unlink(missing_ok=True)
        with self._jobs_lock:
            for job_id in [j for j, job in self._jobs.items() if age_seconds(job["created"]) > KEEP_DAYS * 86400]:
                self._jobs.pop(job_id, None)

    def _init_care_state(self) -> None:
        self._fixity_lock = threading.Lock()
        self._fixity_running = False
        self._jobs_lock = threading.Lock()
        self._jobs: dict[str, dict] = {}
