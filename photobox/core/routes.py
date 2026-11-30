# Photo Box
# Copyright (C) 2026 Mike Seiler. SPDX-License-Identifier: AGPL-3.0-or-later (see LICENSE).
"""The core calls, in 6 groups: session, terms, archive, take-out, health, host.
Applications add their own calls under /pb/1/<application id>/."""

from __future__ import annotations

import ipaddress
import shutil
import threading

from .box import Box
from .errors import BoxError, Forbidden, NotFound
from .server import Reply, check_id, clear_cookie, file_reply, json_reply, session_cookie

ID = r"[a-z2-7]{16}"
ACCT = rf"acct-{ID}"


def _child_or_self(box: Box, req, account_id: str | None) -> dict:
    """The account the caller speaks for as holder: themself, or a child they guard."""
    if not account_id or account_id == req.account["id"]:
        return req.account
    target = box.need_account(check_id(account_id, "acct"))
    if "holder" not in box.side_of(req.account, target):
        raise Forbidden("You can only do this for your own account, or for a child you are guardian of.")
    return target


def _is_local(ip: str) -> bool:
    try:
        return ipaddress.ip_address(ip).is_loopback
    except ValueError:
        return False


def register(router, holder) -> None:
    r = router.add

    # ----- descriptor and session ------------------------------------------

    def descriptor(req, box):
        if box is None:
            return {"protocol": 1, "software": "Photo Box", "set_up": False}
        return box.descriptor()

    def session_get(req, box):
        if box is None:
            free = None
            try:
                free = shutil.disk_usage(holder.root if holder.root.exists() else holder.root.parent).free
            except OSError:
                pass
            return {"setup_needed": True, "local": _is_local(req.ip), "disk_free": free, "root": str(holder.root)}
        out = {"setup_needed": False, "box": {"name": box.config["name"], "id": box.key.box_id}, "account": None}
        if req.account:
            out["account"] = box.public_person(req.account)
            out["csrf"] = req.session["csrf"]
            out["guarding"] = [box.public_person(a) for a in box.accounts() if a.get("guardian") == req.account["id"]]
            out["is_cohost"] = bool(box.cohost() and box.cohost()["id"] == req.account["id"])
            out["home"] = holder.home_info()
        out["secure"] = req.secure
        return out

    def setup(req, box):
        if req.secure or not _is_local(req.ip):
            raise Forbidden("Set up a Box on the computer that will hold it, at http://localhost.")
        data = req.json()
        with holder.lock:
            if holder.box is not None:
                raise BoxError("This Box is already set up. Sign in instead.")
            new = Box.create(
                holder.root,
                box_name=data.get("box_name"),
                host_name=data.get("host_name"),
                passphrase=data.get("passphrase"),
                storage_bytes=data.get("storage_bytes"),
                host_allotment_bytes=data.get("host_allotment_bytes"),
                host_kind=data.get("host_kind") or "family",
                disk_installed_on=data.get("disk_installed_on") or None,
                bind=holder.bind,
                port=holder.port,
                apps=holder.apps,
            )
            new.start_background()
            holder.box = new
            holder.attach_home()
        host = new.host_account()
        token, csrf = new._new_session(host["id"])
        reply = json_reply({"account": new.public_person(host), "csrf": csrf, "box": {"name": new.config["name"], "id": new.key.box_id}})
        reply.cookies.append(session_cookie(token, req.secure))
        return reply

    def signin(req, box):
        data = req.json()
        token, acct = box.sign_in(data.get("name"), data.get("passphrase"), req.ip)
        if req.token:
            box.sign_out(req.token)
        found = box.session_for(token)
        reply = json_reply({"account": box.public_person(acct), "csrf": found[0]["csrf"]})
        reply.cookies.append(session_cookie(token, req.secure))
        return reply

    def signout(req, box):
        if box is not None:
            box.sign_out(req.token)
        reply = json_reply({"ok": True})
        reply.cookies.append(clear_cookie(req.secure))
        return reply

    def invite_summary(req, box):
        if box is None:
            raise NotFound("This Box is not set up yet.")
        return box.invite_summary(req.json().get("token"), req.ip)

    def join(req, box):
        if box is None:
            raise NotFound("This Box is not set up yet.")
        data = req.json()
        if data.get("accept") is not True:
            raise BoxError("Read the terms and tick the box to accept them.")
        acct = box.join(data.get("token"), data.get("name"), data.get("passphrase"), req.ip, data.get("guardian_passphrase"))
        token, csrf = box._new_session(acct["id"])
        reply = json_reply({"account": box.public_person(acct), "csrf": csrf})
        reply.cookies.append(session_cookie(token, req.secure))
        return reply

    def source(req, box):
        from .source import source_zip

        path, name = source_zip()
        return file_reply(path, "application/zip", attachment=name, cache="no-cache")

    r("GET", r"/\.well-known/photobox\.json", descriptor, "none")
    r("GET", r"/pb/1/source", source, "none")
    r("GET", r"/pb/1/session", session_get, "none")
    r("POST", r"/pb/1/setup", setup, "none")
    r("POST", r"/pb/1/session/signin", signin, "none")
    r("POST", r"/pb/1/session/signout", signout, "none")
    r("POST", r"/pb/1/session/invite", invite_summary, "none")
    r("POST", r"/pb/1/session/join", join, "none")

    def people(req, box):
        return {"people": [box.public_person(a) for a in box.accounts()]}

    r("GET", r"/pb/1/people", people)

    # ----- terms ---------------------------------------------------------------

    def terms_get(req, box):
        me = req.account
        mine = box.terms_of(me["id"])
        children = []
        for a in box.accounts():
            if a.get("guardian") == me["id"]:
                children.append(
                    {
                        "account": box.public_person(a),
                        "terms": box.terms_of(a["id"]),
                        "used": box.used_bytes(a["id"]),
                        "readiness": box.readiness(a["id"]),
                    }
                )
        host = box.host_account()
        return {
            "terms": mine,
            "used": box.used_bytes(me["id"]),
            "files": box.file_count(me["id"]),
            "readiness": box.readiness(me["id"]),
            "proposals": box.proposals_for(me),
            "children": children,
            "host": box.public_person(host) if host else None,
            "guardian": box.public_person(box.account(me["guardian"])) if me.get("guardian") and box.account(me["guardian"]) else None,
        }

    def propose(req, box):
        data = req.json()
        account_id = data.get("account") or req.account["id"]
        return box.propose(req.account, check_id(account_id, "acct"), data.get("changes"))

    def answer(req, box, pid, action):
        if action == "withdraw":
            return box.withdraw(req.account, pid)
        return box.answer(req.account, pid, action == "accept")

    def my_statements(req, box):
        target = _child_or_self(box, req, req.q("account"))
        return {"statements": box.statements(account=target["id"], limit=200)}

    r("GET", r"/pb/1/terms", terms_get)
    r("POST", r"/pb/1/terms/proposals", propose)
    r("POST", rf"/pb/1/terms/proposals/(?P<pid>prop-{ID})/(?P<action>accept|decline|withdraw)", answer)
    r("GET", r"/pb/1/terms/statements", my_statements)

    # ----- archive ---------------------------------------------------------------

    def usage(req, box):
        me = req.account
        terms = box.terms_of(me["id"])
        used = box.used_bytes(me["id"])
        return {"used": used, "allotment": terms["allotment_bytes"], "left": max(0, terms["allotment_bytes"] - used), "files": box.file_count(me["id"])}

    def files_list(req, box):
        return {"files": box.files_of(req.account["id"], req.q("after"), int(req.q("limit", "500")))}

    def original(req, box, digest):
        path, row = box.original_path(req.account, req.account["id"], digest)
        return file_reply(path, "application/octet-stream", attachment=row["name"], cache="private, no-cache")

    def upload_start(req, box):
        data = req.json()
        return box.start_upload(req.account, data.get("name"), data.get("size"), data.get("modified"))

    def upload_status(req, box, uid):
        return box.upload_status(req.account, uid)

    def upload_piece(req, box, uid):
        try:
            offset = int(req.q("offset", "-1"))
        except ValueError:
            raise BoxError("The piece needs an offset.")
        data = req.body(8 * 1024 * 1024)
        return box.put_piece(req.account, uid, offset, data)

    def upload_finish(req, box, uid):
        return box.finish_upload(req.account, uid)

    def upload_cancel(req, box, uid):
        box.cancel_upload(req.account, uid)
        return {"ok": True}

    def successor_get(req, box):
        target = _child_or_self(box, req, req.q("account"))
        return {"successor": box.successor_of(target["id"])}

    def successor_set(req, box):
        data = req.json()
        target = _child_or_self(box, req, data.get("account"))
        return {"successor": box.set_successor(req.account, target["id"], data)}

    r("GET", r"/pb/1/archive/usage", usage)
    r("GET", r"/pb/1/archive/files", files_list)
    r("GET", r"/pb/1/archive/files/(?P<digest>[0-9a-f]{64})/original", original)
    r("POST", r"/pb/1/archive/uploads", upload_start)
    r("GET", rf"/pb/1/archive/uploads/(?P<uid>up-{ID})", upload_status)
    r("PUT", rf"/pb/1/archive/uploads/(?P<uid>up-{ID})", upload_piece)
    r("POST", rf"/pb/1/archive/uploads/(?P<uid>up-{ID})/finish", upload_finish)
    r("DELETE", rf"/pb/1/archive/uploads/(?P<uid>up-{ID})", upload_cancel)
    r("GET", r"/pb/1/archive/successor", successor_get)
    r("POST", r"/pb/1/archive/successor", successor_set)

    # ----- take-out ---------------------------------------------------------------

    def takeout_start(req, box):
        data = req.json()
        target = _child_or_self(box, req, data.get("account"))
        return box.start_takeout(req.account, target["id"])

    def takeout_status(req, box, job):
        return box.takeout_job(req.account, job)

    def takeout_download(req, box, job):
        path, name = box.takeout_file(req.account, job)
        return file_reply(path, "application/zip", attachment=name, cache="private, no-cache")

    r("POST", r"/pb/1/takeout", takeout_start)
    r("GET", rf"/pb/1/takeout/(?P<job>out-{ID})", takeout_status)
    r("GET", rf"/pb/1/takeout/(?P<job>out-{ID})/download", takeout_download)

    # ----- health -------------------------------------------------------------------

    def health(req, box):
        me = req.account
        return {"health": box.health(), "readiness": box.readiness(me["id"]), "used": box.used_bytes(me["id"]), "allotment": box.terms_of(me["id"])["allotment_bytes"]}

    r("GET", r"/pb/1/health", health)

    # ----- logged views (host under the terms, guardian of a child) ---------------

    def view_open(req, box, account):
        return box.open_view(req.account, account)

    def view_close(req, box, account):
        box.close_view(req.account, account)
        return {"ok": True}

    def looked(req, box):
        target = _child_or_self(box, req, req.q("account"))
        return {"views": box.views_of(target["id"])}

    r("POST", rf"/pb/1/view/(?P<account>{ACCT})", view_open)
    r("DELETE", rf"/pb/1/view/(?P<account>{ACCT})", view_close)
    r("GET", r"/pb/1/view/looked", looked)

    # ----- host (sizes and counts only) -------------------------------------------

    def host_accounts(req, box):
        rows = []
        cohost = box.cohost()
        waiting = {p["account"]: p for p in box.proposals_for(req.account)}
        for a in box.accounts():
            terms = box.terms_of(a["id"])
            guardian = box.account(a["guardian"]) if a.get("guardian") else None
            rows.append(
                {
                    "account": box.public_person(a),
                    "guardian_name": guardian["name"] if guardian else None,
                    "mode": terms["mode"],
                    "host_may_view": terms["host_may_view"],
                    "can_view": bool(box.view_role(req.account, a)),
                    "allotment": terms["allotment_bytes"],
                    "used": box.used_bytes(a["id"]),
                    "files": box.file_count(a["id"]),
                    "readiness": box.readiness(a["id"]),
                    "last_active": a.get("last_active"),
                    "cohost": bool(cohost and cohost["id"] == a["id"]),
                    "proposal": waiting.get(a["id"]),
                    "handover_on": (terms.get("child") or {}).get("handover_on"),
                }
            )
        return {"accounts": rows, "promised": box.promised(), "promise_limit": box.promise_limit(), "storage": box.config["storage_bytes"]}

    def host_invites(req, box):
        return {"invites": box.invites()}

    def host_invite(req, box):
        data = req.json()
        inv, token = box.create_invite(
            req.account,
            name=data.get("name"),
            kind=data.get("kind"),
            allotment_bytes=data.get("allotment_bytes"),
            host_may_view=data.get("host_may_view"),
            guardian=data.get("guardian"),
            handover_on=data.get("handover_on") or None,
        )
        return {"invite": inv["id"], "expires": inv["expires"], "link": f"/#/join/{token}"}

    def host_invite_cancel(req, box, iid):
        box.cancel_invite(req.account, iid)
        return {"ok": True}

    def host_cohost(req, box):
        data = req.json()
        acct = data.get("account")
        box.set_cohost(req.account, check_id(acct, "acct") if acct else None)
        return {"ok": True}

    def host_settings(req, box):
        box.update_settings(req.account, req.json())
        return {"ok": True}

    def host_fixity_get(req, box):
        return {"last": box.last_fixity(), "running": box._fixity_running}

    def host_fixity_run(req, box):
        if box._fixity_running:
            return {"running": True}
        if req.q("wait") == "1":
            return {"result": box.run_fixity()}
        threading.Thread(target=box.run_fixity, name="fixity", daemon=True).start()
        return {"running": True}

    def host_log(req, box):
        before = req.q("before")
        return {"statements": box.statements(before=int(before) if before and before.isdigit() else None, limit=int(req.q("limit", "100")))}

    def host_log_verify(req, box):
        from .statements import verify_log

        with box.log.lock:
            return verify_log(box.log.path, box.key.public_b64)

    r("GET", r"/pb/1/host/accounts", host_accounts, "host")
    r("GET", r"/pb/1/host/invites", host_invites, "host")
    r("POST", r"/pb/1/host/invites", host_invite, "host")
    r("DELETE", rf"/pb/1/host/invites/(?P<iid>inv-{ID})", host_invite_cancel, "host")
    r("POST", r"/pb/1/host/cohost", host_cohost, "host")
    r("POST", r"/pb/1/host/settings", host_settings, "host")
    r("GET", r"/pb/1/host/fixity", host_fixity_get, "host")
    r("POST", r"/pb/1/host/fixity", host_fixity_run, "host")
    r("GET", r"/pb/1/host/log", host_log, "host")
    r("GET", r"/pb/1/host/log/verify", host_log_verify, "host")

    # ----- applications ------------------------------------------------------------

    for app in holder.apps:
        for method, pattern, fn, auth in app.routes():
            r(method, rf"/pb/1/{app.id}/" + pattern, fn, auth)
