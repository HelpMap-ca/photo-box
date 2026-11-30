# Photo Box
# Copyright (C) 2026 Mike Seiler. SPDX-License-Identifier: AGPL-3.0-or-later (see LICENSE).
"""Accounts, passphrases, sessions, invitations, the co-host and successors.

People live in people/<account>.json (name, kind, role, passphrase hash).
Invitations live in invites/<id>.json and hold only a hash of the link's secret.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import threading
import time

from .errors import BoxError, Conflict, Forbidden, NotFound, SignInNeeded, Wait
from .util import (
    add_seconds,
    b64,
    canonical,
    clean_text,
    is_date,
    is_id,
    new_id,
    now,
    read_json,
    sha256_hex,
    unb64,
    write_json,
)

SCRYPT_N = 2**15
SCRYPT_R = 8
SCRYPT_P = 1
SCRYPT_MAXMEM = 64 * 1024 * 1024
MIN_PASSPHRASE = 10
SESSION_DAYS = 14
INVITE_DAYS = 7
FAIL_LIMIT = 5
FAIL_WINDOW = 15 * 60

_DUMMY = None


def hash_passphrase(passphrase: str) -> dict:
    salt = os.urandom(16)
    digest = hashlib.scrypt(
        passphrase.encode("utf-8"), salt=salt, n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P, maxmem=SCRYPT_MAXMEM, dklen=32
    )
    return {"alg": "scrypt", "n": SCRYPT_N, "r": SCRYPT_R, "p": SCRYPT_P, "salt": b64(salt), "hash": b64(digest)}


def check_passphrase(passphrase: str, rec: dict) -> bool:
    try:
        digest = hashlib.scrypt(
            passphrase.encode("utf-8"),
            salt=unb64(rec["salt"]),
            n=int(rec["n"]),
            r=int(rec["r"]),
            p=int(rec["p"]),
            maxmem=SCRYPT_MAXMEM,
            dklen=32,
        )
    except (KeyError, ValueError):
        return False
    return hmac.compare_digest(digest, unb64(rec["hash"]))


def name_key(name: str) -> str:
    return " ".join(str(name).casefold().split())


def clean_person_name(name) -> str:
    text = " ".join(clean_text(name, 60).split())
    if not text:
        raise BoxError("Please type a name.")
    return text


def check_new_passphrase(passphrase) -> str:
    if not isinstance(passphrase, str) or len(passphrase) < MIN_PASSPHRASE:
        raise BoxError(f"Use a passphrase of at least {MIN_PASSPHRASE} characters. Three ordinary words work well.")
    if len(passphrase) > 200:
        raise BoxError("That passphrase is too long. Use 200 characters or fewer.")
    return passphrase


class PeopleMixin:
    # ----- accounts --------------------------------------------------------

    def _person_path(self, account_id: str):
        return self.root / "people" / f"{account_id}.json"

    def account(self, account_id: str) -> dict | None:
        if not is_id(account_id, "acct"):
            return None
        return self.db.one("SELECT * FROM accounts WHERE id=?", (account_id,))

    def need_account(self, account_id: str) -> dict:
        acct = self.account(account_id)
        if not acct:
            raise NotFound("There is no account with that id in this Box.")
        return acct

    def accounts(self) -> list[dict]:
        return self.db.all("SELECT * FROM accounts ORDER BY created, name")

    def host_account(self) -> dict | None:
        return self.db.one("SELECT * FROM accounts WHERE role='host'")

    def _index_person(self, person: dict) -> None:
        self.db.run(
            "INSERT OR REPLACE INTO accounts(id,name,name_key,kind,role,guardian,created,last_active) VALUES(?,?,?,?,?,?,?,?)",
            (
                person["id"],
                person["name"],
                name_key(person["name"]),
                person["kind"],
                person["role"],
                person.get("guardian"),
                person["created"],
                person.get("last_active"),
            ),
        )

    def _create_account(self, name: str, passphrase: str, kind: str, role: str, guardian: str | None = None) -> dict:
        name = clean_person_name(name)
        check_new_passphrase(passphrase)
        if kind not in ("adult", "child"):
            raise BoxError("An account is for an adult or a child.")
        with self._people_lock:
            if self.db.one("SELECT id FROM accounts WHERE name_key=?", (name_key(name),)):
                raise Conflict("Someone in this Box already uses that name. Add a last name or an initial.")
            account_id = new_id("acct")
            person = {
                "v": 1,
                "id": account_id,
                "name": name,
                "kind": kind,
                "role": role,
                "guardian": guardian,
                "created": now(),
                "passphrase": hash_passphrase(passphrase),
            }
            write_json(self._person_path(account_id), person)
            self._index_person(person)
        self.state("account-opened", {"kind": kind, "role": role, "guardian": guardian}, account=account_id)
        self.open_archive(account_id)
        return self.account(account_id)

    def public_person(self, acct: dict) -> dict:
        return {"id": acct["id"], "name": acct["name"], "kind": acct["kind"], "role": acct["role"], "guardian": acct.get("guardian")}

    # ----- sign-in and sessions -------------------------------------------

    def _rate_keys(self, ip: str, key: str | None = None) -> list[str]:
        keys = [f"ip:{ip}"]
        if key:
            keys.append(f"name:{key}")
        return keys

    def _check_rate(self, keys: list[str]) -> None:
        cutoff = time.time() - FAIL_WINDOW
        with self._rate_lock:
            for k in keys:
                fails = [t for t in self._fails.get(k, []) if t > cutoff]
                self._fails[k] = fails
                if len(fails) >= FAIL_LIMIT:
                    wait_min = max(1, int((fails[0] + FAIL_WINDOW - time.time()) / 60) + 1)
                    raise Wait(f"Too many tries. Wait {wait_min} minutes and try again.")

    def _note_fail(self, keys: list[str]) -> None:
        with self._rate_lock:
            for k in keys:
                self._fails.setdefault(k, []).append(time.time())

    def _verify_person(self, account_id: str, passphrase: str) -> bool:
        person = read_json(self._person_path(account_id))
        return bool(person) and check_passphrase(passphrase, person["passphrase"])

    def sign_in(self, name, passphrase, ip: str) -> tuple[str, dict]:
        key = name_key(name or "")
        keys = self._rate_keys(ip, key)
        self._check_rate(keys)
        acct = self.db.one("SELECT * FROM accounts WHERE name_key=?", (key,)) if key else None
        ok = False
        if acct:
            ok = self._verify_person(acct["id"], str(passphrase or ""))
        else:
            global _DUMMY
            if _DUMMY is None:
                _DUMMY = hash_passphrase("not-a-real-passphrase")
            check_passphrase(str(passphrase or ""), _DUMMY)
        if not ok:
            self._note_fail(keys)
            raise SignInNeeded("That name and passphrase do not match an account in this Box.")
        token, _ = self._new_session(acct["id"])
        return token, acct

    def _new_session(self, account_id: str) -> tuple[str, str]:
        token = secrets.token_urlsafe(32)
        csrf = secrets.token_urlsafe(24)
        created = now()
        self.db.run(
            "INSERT INTO sessions(token_hash,account,csrf,created,expires) VALUES(?,?,?,?,?)",
            (sha256_hex(token.encode()), account_id, csrf, created, add_seconds(created, SESSION_DAYS * 86400)),
        )
        self.db.run("UPDATE accounts SET last_active=? WHERE id=?", (created, account_id))
        return token, csrf

    def session_for(self, token: str | None) -> tuple[dict, dict] | None:
        if not token or len(token) > 200:
            return None
        row = self.db.one("SELECT * FROM sessions WHERE token_hash=?", (sha256_hex(token.encode()),))
        if not row or row["expires"] < now():
            return None
        acct = self.account(row["account"])
        if not acct:
            return None
        stamp = now()
        if (acct.get("last_active") or "")[:13] != stamp[:13]:
            self.db.run("UPDATE accounts SET last_active=? WHERE id=?", (stamp, acct["id"]))
        return row, acct

    def sign_out(self, token: str | None) -> None:
        if token:
            self.db.run("DELETE FROM sessions WHERE token_hash=?", (sha256_hex(token.encode()),))

    # ----- invitations -------------------------------------------------------

    def _invite_path(self, invite_id: str):
        return self.root / "invites" / f"{invite_id}.json"

    def _index_invite(self, inv: dict) -> None:
        self.db.run(
            "INSERT OR REPLACE INTO invites(id,token_hash,json,expires,used,cancelled) VALUES(?,?,?,?,?,?)",
            (inv["id"], inv["token_hash"], json.dumps(inv), inv["expires"], (inv.get("used") or {}).get("at"), inv.get("cancelled")),
        )

    def create_invite(self, by: dict, *, name, kind, allotment_bytes, host_may_view=None, guardian=None, handover_on=None) -> tuple[dict, str]:
        if by["role"] != "host":
            raise Forbidden("Only the host can invite people.")
        name = clean_person_name(name)
        if kind not in ("adult", "child"):
            raise BoxError("Choose adult or child.")
        allotment = self.check_allotment_value(allotment_bytes)
        if kind == "child":
            if not self.account(guardian or ""):
                raise BoxError("A child's account needs a guardian who already has an account in this Box.")
            if handover_on is not None and handover_on != "" and not is_date(handover_on):
                raise BoxError("Write the hand-over date as year-month-day, for example 2034-06-01.")
        else:
            guardian = None
            handover_on = None
        self.check_promise(allotment)
        terms = self.default_terms(kind, allotment, host_may_view, guardian, handover_on or None)
        token = secrets.token_urlsafe(24)
        created = now()
        inv = {
            "v": 1,
            "id": new_id("inv"),
            "token_hash": sha256_hex(token.encode()),
            "by": by["id"],
            "name": name,
            "kind": kind,
            "terms": terms,
            "created": created,
            "expires": add_seconds(created, INVITE_DAYS * 86400),
            "used": None,
            "cancelled": None,
        }
        write_json(self._invite_path(inv["id"]), inv)
        self._index_invite(inv)
        self.state(
            "invitation",
            {"invite": inv["id"], "kind": kind, "allotment_bytes": allotment, "host_may_view": terms["host_may_view"], "expires": inv["expires"]},
        )
        return inv, token

    def _open_invite(self, token) -> dict:
        if not isinstance(token, str) or not (10 <= len(token) <= 100):
            raise NotFound("This invitation link is not valid.")
        row = self.db.one("SELECT json FROM invites WHERE token_hash=?", (sha256_hex(token.encode()),))
        if not row:
            raise NotFound("This invitation link is not valid. Ask the host for a new one.")
        inv = json.loads(row["json"])
        if inv.get("cancelled"):
            raise NotFound("The host cancelled this invitation. Ask the host for a new one.")
        if inv.get("used"):
            raise Conflict("This invitation has already been used. Sign in instead.")
        if inv["expires"] < now():
            raise NotFound("This invitation has expired. Invitations last 7 days. Ask the host for a new one.")
        return inv

    def invite_summary(self, token, ip: str) -> dict:
        keys = self._rate_keys(ip)
        self._check_rate(keys)
        try:
            inv = self._open_invite(token)
        except NotFound:
            self._note_fail(keys)
            raise
        host = self.account(inv["by"]) or {}
        guardian = self.account(inv["terms"].get("child", {}).get("guardian") or "") if inv["kind"] == "child" else None
        return {
            "box": {"name": self.config["name"], "id": self.key.box_id},
            "host": host.get("name", ""),
            "name": inv["name"],
            "kind": inv["kind"],
            "guardian": {"id": guardian["id"], "name": guardian["name"]} if guardian else None,
            "terms": inv["terms"],
            "expires": inv["expires"],
        }

    def join(self, token, name, passphrase, ip: str, guardian_passphrase=None) -> dict:
        keys = self._rate_keys(ip)
        self._check_rate(keys)
        inv = self._open_invite(token)
        terms = inv["terms"]
        accepted_by_side = None
        if inv["kind"] == "child":
            guardian = self.account(terms["child"]["guardian"] or "")
            if not guardian:
                raise BoxError("The guardian named on this invitation no longer has an account.")
            if not self._verify_person(guardian["id"], str(guardian_passphrase or "")):
                self._note_fail(keys)
                raise SignInNeeded(f"That is not {guardian['name']}'s passphrase. The guardian types their own passphrase to accept for the child.")
            accepted_by_side = guardian["id"]
        with self._people_lock:
            inv = self._open_invite(token)
            self.check_promise(0, exclude_invite=inv["id"], extra_after=terms["allotment_bytes"])
            acct = self._create_account(name, passphrase, inv["kind"], "holder", terms.get("child", {}).get("guardian") if inv["kind"] == "child" else None)
            inv["used"] = {"at": now(), "account": acct["id"]}
            write_json(self._invite_path(inv["id"]), inv)
            self._index_invite(inv)
        self.state(
            "terms",
            {
                "terms": terms,
                "proposed_by": inv["by"],
                "proposed_side": "host",
                "accepted_by": accepted_by_side or acct["id"],
                "accepted_side": "holder",
                "invite": inv["id"],
            },
            account=acct["id"],
        )
        return acct

    def cancel_invite(self, by: dict, invite_id: str) -> None:
        if by["role"] != "host":
            raise Forbidden("Only the host can cancel invitations.")
        inv = read_json(self._invite_path(invite_id)) if is_id(invite_id, "inv") else None
        if not inv:
            raise NotFound("There is no such invitation.")
        if inv.get("used"):
            raise Conflict("That invitation was already used.")
        inv["cancelled"] = now()
        write_json(self._invite_path(invite_id), inv)
        self._index_invite(inv)
        self.state("invitation-cancelled", {"invite": invite_id})

    def invites(self) -> list[dict]:
        out = []
        for row in self.db.all("SELECT json FROM invites ORDER BY expires DESC"):
            inv = json.loads(row["json"])
            status = "waiting"
            if inv.get("cancelled"):
                status = "cancelled"
            elif inv.get("used"):
                status = "used"
            elif inv["expires"] < now():
                status = "expired"
            out.append(
                {
                    "id": inv["id"],
                    "name": inv["name"],
                    "kind": inv["kind"],
                    "allotment_bytes": inv["terms"]["allotment_bytes"],
                    "host_may_view": inv["terms"]["host_may_view"],
                    "created": inv["created"],
                    "expires": inv["expires"],
                    "status": status,
                }
            )
        return out

    # ----- co-host and successors -----------------------------------------

    def cohost(self) -> dict | None:
        acct_id = self.db.get("cohost")
        return self.account(acct_id) if acct_id else None

    def set_cohost(self, by: dict, account_id: str | None) -> None:
        if by["role"] != "host":
            raise Forbidden("Only the host names a co-host.")
        if account_id:
            acct = self.need_account(account_id)
            if acct["role"] == "host":
                raise BoxError("The co-host must be someone other than the host.")
            if acct["kind"] == "child":
                raise BoxError("A co-host must be an adult.")
        self.state("co-host", {"account": account_id or None})

    def successor_of(self, account_id: str) -> dict | None:
        return self.read_meta(account_id, "box", "successor.json")

    def set_successor(self, by: dict, account_id: str, data: dict) -> dict:
        target = self.need_account(account_id)
        if not ("holder" in self.side_of(by, target)):
            raise Forbidden("Only the account holder, or a child's guardian, names a successor.")
        people = data.get("successors") or []
        if not isinstance(people, list) or not (1 <= len(people) <= 2):
            raise BoxError("Name one successor, and a second if you like.")
        clean = []
        for p in people:
            nm = clean_text((p or {}).get("name"), 80)
            if not nm:
                raise BoxError("Each successor needs a name.")
            clean.append({"name": nm, "reach": clean_text((p or {}).get("reach"), 200)})
        wish = data.get("wish")
        if wish not in ("all", "albums", "delete"):
            raise BoxError("Choose what should happen: pass on everything, pass on chosen albums, or delete.")
        albums = [a for a in (data.get("albums") or []) if isinstance(a, str)][:200] if wish == "albums" else []
        record = {"v": 1, "successors": clean, "wish": wish, "albums": albums, "updated": now(), "by": by["id"]}
        self.write_meta(account_id, "box", "successor.json", record)
        digest = sha256_hex(canonical(record))
        self.state("successor", {"named": len(clean), "wish": wish, "record_sha256": digest}, account=account_id)
        return record

    def _init_people_state(self) -> None:
        self._people_lock = threading.RLock()
        self._rate_lock = threading.Lock()
        self._fails: dict[str, list[float]] = {}
