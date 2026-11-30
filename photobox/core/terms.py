# Photo Box
# Copyright (C) 2026 Mike Seiler. SPDX-License-Identifier: AGPL-3.0-or-later (see LICENSE).
"""Account terms: the written agreement between the host and one holder.

One side proposes, the other accepts. Neither can change the terms alone.
When the same person sits on both sides (the host's own account, or a host
who is also a child's guardian), a proposal takes effect at once and the
statement says so.
"""

from __future__ import annotations

import json

from .errors import BoxError, Conflict, Forbidden, NotFound
from .util import is_date, new_id, now

PROMISE_PERCENT = 85
MIN_ALLOTMENT = 1024 * 1024
CHANGEABLE = ("allotment_bytes", "host_may_view", "handover_on")
NOTICE_DAYS = {"leaving": 30, "closing": 90, "release_wait": 30}


class TermsMixin:
    def default_terms(self, kind: str, allotment: int, host_may_view=None, guardian=None, handover_on=None) -> dict:
        if host_may_view is None:
            host_may_view = kind == "child"
        return {
            "v": 1,
            "mode": "open",
            "host_may_view": bool(host_may_view),
            "allotment_bytes": int(allotment),
            "notice_days": dict(NOTICE_DAYS),
            "map_delivery_allowed": False,
            "child": {"guardian": guardian, "handover_on": handover_on} if kind == "child" else None,
        }

    def terms_of(self, account_id: str) -> dict:
        row = self.db.one("SELECT json FROM terms WHERE account=?", (account_id,))
        if not row:
            raise NotFound("This account has no terms yet.")
        return json.loads(row["json"])

    # ----- the 85 per cent rule -------------------------------------------

    def promise_limit(self) -> int:
        return int(self.config["storage_bytes"]) * PROMISE_PERCENT // 100

    def promised(self, exclude_account: str | None = None, exclude_invite: str | None = None) -> int:
        total = 0
        for row in self.db.all("SELECT account, json FROM terms"):
            if row["account"] != exclude_account:
                total += int(json.loads(row["json"])["allotment_bytes"])
        stamp = now()
        for row in self.db.all("SELECT id, json FROM invites WHERE used IS NULL AND cancelled IS NULL AND expires > ?", (stamp,)):
            if row["id"] != exclude_invite:
                total += int(json.loads(row["json"])["terms"]["allotment_bytes"])
        return total

    def check_promise(self, extra: int, exclude_account: str | None = None, exclude_invite: str | None = None, extra_after: int = 0) -> None:
        total = self.promised(exclude_account, exclude_invite) + int(extra) + int(extra_after)
        limit = self.promise_limit()
        if total > limit:
            free = max(0, limit - (total - int(extra) - int(extra_after)))
            raise BoxError(
                f"That would promise more space than this Box can keep. The Box promises at most {PROMISE_PERCENT} per cent of its storage. "
                f"There is room to promise {free / 1e9:.2f} GB more.",
                promise_free=free,
            )

    def check_allotment_value(self, value) -> int:
        try:
            allotment = int(value)
        except (TypeError, ValueError):
            raise BoxError("Write the space as a number.")
        if allotment < MIN_ALLOTMENT:
            raise BoxError("Give at least 1 MB of space.")
        return allotment

    # ----- sides ----------------------------------------------------------------

    def side_of(self, person: dict, target: dict) -> set[str]:
        """Which sides of target's terms this person speaks for: host, holder or both."""
        sides = set()
        if person["role"] == "host":
            sides.add("host")
        if target["kind"] == "child":
            if person["id"] == target.get("guardian"):
                sides.add("holder")
        elif person["id"] == target["id"]:
            sides.add("holder")
        return sides

    # ----- proposals -------------------------------------------------------

    def _clean_changes(self, target: dict, changes) -> dict:
        if not isinstance(changes, dict) or not changes:
            raise BoxError("Say what should change.")
        if "mode" in changes:
            if changes["mode"] == "sealed":
                raise BoxError("Sealed accounts arrive in the next version of Photo Box.")
            raise BoxError("An account is open in this version.")
        if "map_delivery_allowed" in changes:
            raise BoxError("Showing photos on the map arrives in a later version.")
        unknown = set(changes) - set(CHANGEABLE)
        if unknown:
            raise BoxError("Only the space, the host's view and a child's hand-over date can change in this version.")
        clean = {}
        if "allotment_bytes" in changes:
            clean["allotment_bytes"] = self.check_allotment_value(changes["allotment_bytes"])
        if "host_may_view" in changes:
            if not isinstance(changes["host_may_view"], bool):
                raise BoxError("The host's view is either allowed or not.")
            clean["host_may_view"] = changes["host_may_view"]
        if "handover_on" in changes:
            if target["kind"] != "child":
                raise BoxError("Only a child's account has a hand-over date.")
            if not is_date(changes["handover_on"]):
                raise BoxError("Write the hand-over date as year-month-day, for example 2034-06-01.")
            clean["handover_on"] = changes["handover_on"]
        return clean

    def _feasible(self, target: dict, terms: dict, changes: dict) -> None:
        if "allotment_bytes" in changes:
            new = changes["allotment_bytes"]
            in_use = self.used_bytes(target["id"]) + self.reserved_bytes(target["id"])
            if new < in_use:
                raise BoxError(
                    f"The space cannot go below what is already in use ({in_use / 1e9:.2f} GB). Nobody can cut an allotment below what is used."
                )
            if new > terms["allotment_bytes"]:
                self.check_promise(new, exclude_account=target["id"])

    def _apply(self, terms: dict, changes: dict) -> dict:
        new = json.loads(json.dumps(terms))
        for key, value in changes.items():
            if key == "handover_on":
                new["child"]["handover_on"] = value
            else:
                new[key] = value
        return new

    def propose(self, by: dict, account_id: str, changes) -> dict:
        target = self.need_account(account_id)
        sides = self.side_of(by, target)
        if not sides:
            raise Forbidden("Only the host, or the account holder (a guardian for a child), can propose a change.")
        clean = self._clean_changes(target, changes)
        with self._terms_lock:
            terms = self.terms_of(account_id)
            self._feasible(target, terms, clean)
            if self.db.one("SELECT id FROM proposals WHERE account=? AND status='waiting'", (account_id,)):
                raise Conflict("A change is already waiting for an answer on this account. Answer or withdraw it first.")
            side = "host" if "host" in sides and "holder" not in sides else ("holder" if "holder" in sides and "host" not in sides else "both")
            pid = new_id("prop")
            self.state("terms-proposal", {"proposal": pid, "changes": clean, "by": by["id"], "side": side}, account=account_id)
            if side == "both":
                return self._accept(by, pid, target, clean, terms, by_side="both")
            return {"proposal": pid, "status": "waiting"}

    def _accept(self, by: dict, pid: str, target: dict, changes: dict, terms: dict, by_side: str) -> dict:
        row = self.db.one("SELECT * FROM proposals WHERE id=?", (pid,))
        new_terms = self._apply(terms, changes)
        self.state(
            "terms",
            {
                "terms": new_terms,
                "proposal": pid,
                "proposed_by": row["by"],
                "proposed_side": row["side"],
                "accepted_by": by["id"],
                "accepted_side": by_side,
            },
            account=target["id"],
        )
        if new_terms.get("host_may_view") is False and terms.get("host_may_view") is True:
            self.end_views(target["id"], role="host")
        return {"proposal": pid, "status": "accepted", "terms": new_terms}

    def answer(self, by: dict, pid: str, accept: bool) -> dict:
        with self._terms_lock:
            row = self.db.one("SELECT * FROM proposals WHERE id=?", (pid,))
            if not row or row["status"] != "waiting":
                raise NotFound("That proposal is not waiting for an answer.")
            target = self.need_account(row["account"])
            sides = self.side_of(by, target)
            needed = "holder" if row["side"] == "host" else "host"
            if needed not in sides:
                raise Forbidden("This change waits for the other side to answer.")
            if not accept:
                self.state("terms-declined", {"proposal": pid, "by": by["id"]}, account=target["id"])
                return {"proposal": pid, "status": "declined"}
            terms = self.terms_of(target["id"])
            changes = json.loads(row["changes"])
            self._feasible(target, terms, changes)
            return self._accept(by, pid, target, changes, terms, by_side=needed)

    def withdraw(self, by: dict, pid: str) -> dict:
        with self._terms_lock:
            row = self.db.one("SELECT * FROM proposals WHERE id=?", (pid,))
            if not row or row["status"] != "waiting":
                raise NotFound("That proposal is not waiting for an answer.")
            target = self.need_account(row["account"])
            if row["side"] not in self.side_of(by, target):
                raise Forbidden("Only the side that proposed a change can withdraw it.")
            self.state("terms-withdrawn", {"proposal": pid, "by": by["id"]}, account=target["id"])
            return {"proposal": pid, "status": "withdrawn"}

    def proposals_for(self, person: dict) -> list[dict]:
        out = []
        for row in self.db.all("SELECT * FROM proposals WHERE status='waiting' ORDER BY created"):
            target = self.account(row["account"])
            if not target:
                continue
            sides = self.side_of(person, target)
            if not sides:
                continue
            needed = "holder" if row["side"] == "host" else "host"
            out.append(
                {
                    "id": row["id"],
                    "account": target["id"],
                    "account_name": target["name"],
                    "changes": json.loads(row["changes"]),
                    "by": row["by"],
                    "by_name": (self.account(row["by"]) or {}).get("name", ""),
                    "side": row["side"],
                    "created": row["created"],
                    "you_answer": needed in sides,
                    "you_proposed": row["side"] in sides,
                }
            )
        return out
