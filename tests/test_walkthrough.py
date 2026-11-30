# Photo Box
# Copyright (C) 2026 Mike Seiler. SPDX-License-Identifier: AGPL-3.0-or-later (see LICENSE).
"""The full path from the brief, over HTTP against a real server.

Set up a Box, invite 2 holders and 1 child, accept terms, allot space, upload
photos and a video in pieces, refuse an upload past the allotment, share an
album, fail to read an unshared photo, look at the child's archive as host and
see the record appear on the child's side, fail to look at an adult's archive,
take out an archive and check it with the scripts in a folder with no Photo Box
code, damage 1 byte and see the check name it, then rebuild the index from the
folders and get the same state back.
"""

from __future__ import annotations

import io
import shutil
import subprocess
import sys
import time
import unittest
import zipfile
from pathlib import Path

from PIL import Image

from tests.helpers import Running, ensure_samples, temp_root, wipe

MB = 1024 * 1024


class WalkThrough(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        cls.samples = ensure_samples()
        cls.tmp = temp_root()
        cls.root = cls.tmp / "box"
        cls.run_ = Running(cls.root)

    @classmethod
    def tearDownClass(cls):
        try:
            cls.run_.stop()
        finally:
            wipe(cls.tmp)

    def ok(self, reply, status=200):
        self.assertEqual(reply.status, status, reply)
        return reply.json if reply.body else None

    def test_full_path(self):
        run = self.run_
        host = run.client()

        # ----- set up ------------------------------------------------------
        s = self.ok(host.get("/pb/1/session"))
        self.assertTrue(s["setup_needed"])
        self.assertTrue(s["local"])
        bad = host.post("/pb/1/setup", {"box_name": "Test family", "host_name": "Pat", "passphrase": "short", "storage_bytes": 120 * MB, "host_allotment_bytes": 10 * MB})
        self.assertEqual(bad.status, 400)
        self.assertIn("10 characters", bad.json["error"])
        self.ok(host.post("/pb/1/setup", {"box_name": "Test family", "host_name": "Pat", "passphrase": "host passphrase one", "storage_bytes": 120 * MB, "host_allotment_bytes": 10 * MB}))
        me = self.ok(host.get("/pb/1/session"))
        self.assertEqual(me["account"]["role"], "host")
        desc = self.ok(host.get("/.well-known/photobox.json"))
        self.assertEqual(desc["protocol"], 1)
        self.assertEqual(desc["applications"][0]["id"], "photos")

        # ----- invitations and the 85 per cent rule -----------------------
        inv_ann = self.ok(host.post("/pb/1/host/invites", {"name": "Ann", "kind": "adult", "allotment_bytes": 30 * MB}))
        inv_ben = self.ok(host.post("/pb/1/host/invites", {"name": "Ben", "kind": "adult", "allotment_bytes": 20 * MB}))
        too_much = host.post("/pb/1/host/invites", {"name": "Zed", "kind": "adult", "allotment_bytes": 60 * MB})
        self.assertEqual(too_much.status, 400)
        self.assertIn("85 per cent", too_much.json["error"])

        ann = run.client()
        token = inv_ann["link"].split("/join/")[1]
        summary = self.ok(ann.post("/pb/1/session/invite", {"token": token}))
        self.assertEqual(summary["host"], "Pat")
        self.assertFalse(summary["terms"]["host_may_view"])
        no_accept = ann.post("/pb/1/session/join", {"token": token, "name": "Ann", "passphrase": "ann passphrase one"})
        self.assertEqual(no_accept.status, 400)
        self.ok(ann.post("/pb/1/session/join", {"token": token, "name": "Ann", "passphrase": "ann passphrase one", "accept": True}))
        again = run.client().post("/pb/1/session/invite", {"token": token})
        self.assertEqual(again.status, 409, "an invitation works once")
        ann_id = self.ok(ann.get("/pb/1/session"))["account"]["id"]

        ben = run.client()
        self.ok(ben.post("/pb/1/session/join", {"token": inv_ben["link"].split("/join/")[1], "name": "Ben", "passphrase": "ben passphrase one", "accept": True}))
        ben_id = self.ok(ben.get("/pb/1/session"))["account"]["id"]

        inv_cleo = self.ok(host.post("/pb/1/host/invites", {"name": "Cleo", "kind": "child", "allotment_bytes": 10 * MB, "guardian": ann_id, "handover_on": "2040-06-01"}))
        cleo = run.client()
        ctoken = inv_cleo["link"].split("/join/")[1]
        csum = self.ok(cleo.post("/pb/1/session/invite", {"token": ctoken}))
        self.assertTrue(csum["terms"]["host_may_view"], "a child's account defaults to host view on")
        wrong = cleo.post("/pb/1/session/join", {"token": ctoken, "name": "Cleo", "passphrase": "cleo passphrase one", "guardian_passphrase": "not anns", "accept": True})
        self.assertEqual(wrong.status, 401)
        self.ok(cleo.post("/pb/1/session/join", {"token": ctoken, "name": "Cleo", "passphrase": "cleo passphrase one", "guardian_passphrase": "ann passphrase one", "accept": True}))
        cleo_id = self.ok(cleo.get("/pb/1/session"))["account"]["id"]
        cleo_terms = self.ok(cleo.get("/pb/1/terms"))
        self.assertEqual(cleo_terms["terms"]["child"]["guardian"], ann_id)
        terms_rec = [s for s in self.ok(cleo.get("/pb/1/terms/statements"))["statements"] if s["type"] == "terms"][0]
        self.assertEqual(terms_rec["body"]["accepted_by"], ann_id, "the guardian accepts for the child")

        # ----- uploads ------------------------------------------------------
        photos = sorted(p for p in self.samples.iterdir() if p.suffix.lower() in (".jpg", ".png"))
        video = self.samples / "VID_0001.mp4"
        stored = {}
        for i, p in enumerate(photos + [video]):
            r = self.ok(ann.upload(p, piece=100 * 1024, interrupt=(i == 0)))
            self.assertTrue(r["verified"])
            self.assertFalse(r["duplicate"])
            stored[p.name] = r["file"]
        dup = self.ok(ann.upload(photos[0]))
        self.assertTrue(dup["duplicate"], "the same file twice is stored once")
        self.assertTrue(stored["IMG_2000.jpg"]["path"].startswith("data/2019/2019-07/"), "filed by date taken")
        usage = self.ok(ann.get("/pb/1/archive/usage"))
        self.assertEqual(usage["files"], len(photos) + 1)

        traversal = self.ok(ben.upload(self.samples / "IMG_2011.jpg", name="..\\..\\people\\evil.jpg"))
        self.assertTrue(traversal["file"]["path"].startswith("data/"))
        self.assertNotIn("..", traversal["file"]["path"])

        refused = ben.post("/pb/1/archive/uploads", {"name": "huge.mov", "size": 25 * MB})
        self.assertEqual(refused.status, 413)
        self.assertIn("pass your space", refused.json["error"])

        for p in photos[:2]:
            self.ok(cleo.upload(p))

        # ----- timeline, viewing copies, location stripped -------------------
        tl = self.ok(ann.get("/pb/1/photos/timeline"))
        self.assertEqual(len(tl["items"]), len(photos) + 1)
        kinds = {i["kind"] for i in tl["items"]}
        self.assertEqual(kinds, {"image", "video"})
        gps_hash = stored["IMG_2001.jpg"]["hash"]
        copy = ann.get(f"/pb/1/photos/copy/{ann_id}/{gps_hash}/v")
        self.assertEqual(copy.status, 200)
        self.assertEqual(copy.headers["content-type"], "image/jpeg")
        with Image.open(io.BytesIO(copy.body)) as im:
            self.assertFalse(im.getexif().get_ifd(0x8825), "a viewing copy never carries location")
            self.assertLessEqual(max(im.size), 2048)
        original = ann.get(f"/pb/1/archive/files/{gps_hash}/original")
        self.assertEqual(original.status, 200)
        self.assertIn("attachment", original.headers["content-disposition"])
        self.assertEqual(original.headers["x-content-type-options"], "nosniff")
        vid_hash = stored["VID_0001.mp4"]["hash"]
        vcopy = ann.get(f"/pb/1/photos/copy/{ann_id}/{vid_hash}/video", headers={"Range": "bytes=0-99"})
        self.assertEqual(vcopy.status, 206)
        self.assertEqual(len(vcopy.body), 100)

        # ----- albums and sharing --------------------------------------------
        album = self.ok(ann.post("/pb/1/photos/albums", {"title": "Summer at the lake"}))
        shared_hashes = [stored["IMG_2002.jpg"]["hash"], stored["IMG_2008.jpg"]["hash"], gps_hash]
        self.ok(ann.post(f"/pb/1/photos/albums/{album['id']}", {"add": shared_hashes}))
        self.ok(ann.post(f"/pb/1/photos/albums/{album['id']}/share", {"with": [ben_id]}))
        mine = self.ok(ben.get("/pb/1/photos/albums"))
        self.assertEqual(len(mine["shared"]), 1)
        self.assertEqual(ben.get(f"/pb/1/photos/copy/{ann_id}/{shared_hashes[0]}/t").status, 200, "a shared photo can be seen")
        unshared = stored["IMG_2004.jpg"]["hash"]
        self.assertEqual(ben.get(f"/pb/1/photos/copy/{ann_id}/{unshared}/t").status, 403, "an unshared photo cannot")
        self.assertEqual(ben.get(f"/pb/1/photos/item/{ann_id}/{unshared}").status, 403)
        self.assertEqual(ben.get(f"/pb/1/photos/timeline?account={ann_id}").status, 403)
        self.assertEqual(ben.get(f"/pb/1/archive/files/{shared_hashes[0]}/original").status, 404, "originals are the owner's only")
        shared_item = self.ok(ben.get(f"/pb/1/photos/item/{ann_id}/{gps_hash}"))
        self.assertNotIn("has_gps", shared_item)
        self.assertNotIn("name", shared_item)
        self.assertEqual(cleo.get(f"/pb/1/photos/copy/{ann_id}/{shared_hashes[0]}/t").status, 403, "only the people chosen")

        # ----- the host's logged view ------------------------------------------
        cleo_photo = self.ok(cleo.get("/pb/1/photos/timeline"))["items"][0]["hash"]
        self.assertEqual(host.get(f"/pb/1/photos/copy/{cleo_id}/{cleo_photo}/t").status, 403, "no look without opening a recorded view")
        view = self.ok(host.post(f"/pb/1/view/{cleo_id}"))
        self.assertEqual(view["role"], "host")
        self.assertEqual(host.get(f"/pb/1/photos/copy/{cleo_id}/{cleo_photo}/t").status, 200)
        self.assertEqual(host.get(f"/pb/1/photos/copy/{cleo_id}/{cleo_photo}/v").status, 200)
        self.assertEqual(len(self.ok(host.get(f"/pb/1/photos/timeline?account={cleo_id}"))["items"]), 2)
        looked = self.ok(cleo.get("/pb/1/view/looked"))["views"]
        self.assertEqual({v["scope"] for v in looked}, {"archive", "file"}, "the child sees the look and the full-size open")
        self.assertTrue(all(v["viewer"] == me["account"]["id"] for v in looked))
        by_guardian = self.ok(ann.get(f"/pb/1/view/looked?account={cleo_id}"))["views"]
        self.assertEqual(len(by_guardian), len(looked), "the guardian sees the same record")
        self.ok(host.call("DELETE", f"/pb/1/view/{cleo_id}"))
        self.assertEqual(host.get(f"/pb/1/photos/copy/{cleo_id}/{cleo_photo}/t").status, 403, "closed views stop at once")
        self.assertEqual(host.post(f"/pb/1/view/{ann_id}").status, 403, "an adult's terms say no")
        self.assertEqual(host.get(f"/pb/1/photos/copy/{ann_id}/{unshared}/t").status, 403)
        self.assertEqual(ben.post(f"/pb/1/view/{ann_id}").status, 403)
        g = self.ok(ann.post(f"/pb/1/view/{cleo_id}"))
        self.assertEqual(g["role"], "guardian")
        host_table = self.ok(host.get("/pb/1/host/accounts"))
        ann_row = [a for a in host_table["accounts"] if a["account"]["id"] == ann_id][0]
        self.assertEqual(set(ann_row) & {"items", "hash", "name"}, set(), "the host console carries sizes and counts only")
        self.assertFalse(ann_row["can_view"])

        # ----- mutual terms ----------------------------------------------------
        ask = self.ok(ben.post("/pb/1/terms/proposals", {"changes": {"allotment_bytes": 25 * MB}}))
        self.assertEqual(ask["status"], "waiting")
        self.assertEqual(ben.post(f"/pb/1/terms/proposals/{ask['proposal']}/accept").status, 403, "nobody accepts their own proposal")
        self.ok(host.post(f"/pb/1/terms/proposals/{ask['proposal']}/accept"))
        self.assertEqual(self.ok(ben.get("/pb/1/terms"))["terms"]["allotment_bytes"], 25 * MB)
        cut = host.post("/pb/1/terms/proposals", {"account": ann_id, "changes": {"allotment_bytes": 1 * MB}})
        self.assertEqual(cut.status, 400)
        self.assertIn("below what is already in use", cut.json["error"])
        offer = self.ok(host.post("/pb/1/terms/proposals", {"account": ann_id, "changes": {"host_may_view": True}}))
        self.assertEqual(host.post("/pb/1/terms/proposals", {"account": ann_id, "changes": {"allotment_bytes": 31 * MB}}).status, 409)
        self.ok(ann.post(f"/pb/1/terms/proposals/{offer['proposal']}/decline"))
        self.assertFalse(self.ok(ann.get("/pb/1/terms"))["terms"]["host_may_view"])
        sealed = ann.post("/pb/1/terms/proposals", {"changes": {"mode": "sealed"}})
        self.assertEqual(sealed.status, 400)
        self.assertIn("next version", sealed.json["error"])
        own = self.ok(host.post("/pb/1/terms/proposals", {"changes": {"allotment_bytes": 12 * MB}}))
        self.assertEqual(own["status"], "accepted", "the host's own account has both sides")

        # ----- successor, co-host, health ---------------------------------------
        self.assertEqual(ann.post("/pb/1/archive/successor", {"successors": [], "wish": "all"}).status, 400)
        self.ok(ann.post("/pb/1/archive/successor", {"successors": [{"name": "Dana", "reach": "dana at the farm"}], "wish": "albums", "albums": [album["id"]]}))
        self.assertTrue(self.ok(ann.get("/pb/1/terms"))["readiness"]["successor_named"])
        self.assertEqual(cleo.post("/pb/1/archive/successor", {"successors": [{"name": "X"}], "wish": "all"}).status, 403, "a guardian names a child's successor")
        self.ok(ann.post("/pb/1/archive/successor", {"account": cleo_id, "successors": [{"name": "Dana"}], "wish": "all"}))
        self.assertTrue(self.ok(cleo.get("/pb/1/terms"))["readiness"]["successor_named"])
        self.assertEqual(ben.post("/pb/1/takeout", {"account": cleo_id}).status, 403)
        cjob = self.ok(cleo.post("/pb/1/takeout", {}))
        self.assertEqual(cjob["account"], cleo_id, "a child can take out their own photos")
        for _ in range(200):
            if self.ok(cleo.get(f"/pb/1/takeout/{cjob['id']}"))["status"] != "building":
                break
            time.sleep(0.05)
        health =self.ok(ann.get("/pb/1/health"))["health"]
        self.assertEqual(health["copies"], 1)
        self.assertFalse(health["cohost"]["named"])
        self.assertTrue(any("No successor for this Box" in n for n in health["notices"]))
        self.assertEqual(host.post("/pb/1/host/cohost", {"account": cleo_id}).status, 400, "a co-host is an adult")
        self.ok(host.post("/pb/1/host/cohost", {"account": ann_id}))
        self.assertTrue(self.ok(ben.get("/pb/1/health"))["health"]["cohost"]["named"])
        self.assertEqual(ann.post("/pb/1/host/cohost", {"account": ben_id}).status, 403)

        # ----- take-out, checked where there is no Photo Box -----------------------
        job = self.ok(ann.post("/pb/1/takeout", {}))
        self.assertEqual(ben.get(f"/pb/1/takeout/{job['id']}").status, 403)
        for _ in range(200):
            state = self.ok(ann.get(f"/pb/1/takeout/{job['id']}"))
            if state["status"] != "building":
                break
            time.sleep(0.05)
        self.assertEqual(state["status"], "ready", state)
        z = ann.get(f"/pb/1/takeout/{job['id']}/download")
        self.assertEqual(z.status, 200)
        outside = self.tmp / "nowhere-near-photobox"
        outside.mkdir()
        with zipfile.ZipFile(io.BytesIO(z.body)) as zf:
            zf.extractall(outside)
        top = next(outside.iterdir())
        self.assertTrue((top / "README.txt").exists())
        self.assertFalse(any(p.name == "photobox" for p in top.rglob("*")), "no Photo Box code in a take-out")
        py = subprocess.run([sys.executable, "-I", "verify.py", "bag"], cwd=top, capture_output=True, text=True)
        self.assertEqual(py.returncode, 0, py.stdout + py.stderr)
        self.assertIn(f"All {len(photos) + 1} files match", py.stdout)
        node = shutil.which("node")
        if node:
            js = subprocess.run([node, "verify.mjs", "bag"], cwd=top, capture_output=True, text=True)
            self.assertEqual(js.returncode, 0, js.stdout + js.stderr)
            self.assertIn("Signatures: checked", js.stdout)
        receipts = [s for s in self.ok(ann.get("/pb/1/terms/statements"))["statements"] if s["type"] == "takeout-receipt"]
        self.assertEqual(len(receipts), 1)
        victim = next((top / "bag" / "data").rglob("IMG_2003.jpg"))
        data = bytearray(victim.read_bytes())
        data[len(data) // 2] ^= 0x01
        victim.write_bytes(bytes(data))
        py = subprocess.run([sys.executable, "-I", "verify.py", "bag"], cwd=top, capture_output=True, text=True)
        self.assertEqual(py.returncode, 1)
        self.assertIn("CHANGED  data/2020/2020-12/IMG_2003.jpg", py.stdout)
        if node:
            js = subprocess.run([node, "verify.mjs", "bag"], cwd=top, capture_output=True, text=True)
            self.assertEqual(js.returncode, 1, js.stdout)
            statements = top / "statements.jsonl"
            statements.write_text(statements.read_text(encoding="utf-8").replace('"kind":"adult"', '"kind":"child"'), encoding="utf-8")
            data[len(data) // 2] ^= 0x01
            victim.write_bytes(bytes(data))
            js = subprocess.run([node, "verify.mjs", "bag"], cwd=top, capture_output=True, text=True)
            self.assertEqual(js.returncode, 2, "an edited statement fails its signature: " + js.stdout)

        # ----- damage 1 byte in the Box; the check names it ---------------------
        first = self.ok(host.post("/pb/1/host/fixity?wait=1"))["result"]
        self.assertTrue(first["ok"], first)
        stored_file = self.root / "archives" / ann_id / stored["IMG_2005.jpg"]["path"]
        raw = bytearray(stored_file.read_bytes())
        raw[100] ^= 0xFF
        stored_file.write_bytes(bytes(raw))
        result = self.ok(host.post("/pb/1/host/fixity?wait=1"))["result"]
        self.assertFalse(result["ok"])
        self.assertEqual(result["problem_count"], 1)
        problem = result["problems"][0]
        self.assertEqual((problem["kind"], problem["name"], problem["path"]), ("changed", "Ann", stored["IMG_2005.jpg"]["path"]))
        self.assertTrue(any("problem" in n for n in self.ok(ben.get("/pb/1/health"))["health"]["notices"]))
        raw[100] ^= 0xFF
        stored_file.write_bytes(bytes(raw))

        # ----- rebuild the index from the folders ------------------------------
        def snapshot(c_host, c_ann, c_ben):
            accounts = self.ok(c_host.get("/pb/1/host/accounts"))
            rows = sorted(
                (a["account"]["id"], a["account"]["name"], a["account"]["kind"], a["allotment"], a["used"], a["files"], a["host_may_view"], a["readiness"]["successor_named"], a["cohost"])
                for a in accounts["accounts"]
            )
            return {
                "accounts": rows,
                "promised": accounts["promised"],
                "ann_timeline": [(i["hash"], i["taken"], i["kind"]) for i in self.ok(c_ann.get("/pb/1/photos/timeline"))["items"]],
                "ann_albums": self.ok(c_ann.get("/pb/1/photos/albums"))["mine"],
                "ben_shared": self.ok(c_ben.get("/pb/1/photos/albums"))["shared"],
                "log": len(self.ok(c_host.get("/pb/1/host/log?limit=500"))["statements"]),
                "fixity": self.ok(c_host.get("/pb/1/host/fixity"))["last"]["at"],
            }

        before = snapshot(host, ann, ben)
        run.stop()
        for suffix in ("", "-wal", "-shm"):
            Path(str(self.root / "index.sqlite") + suffix).unlink(missing_ok=True)
        self.assertFalse((self.root / "index.sqlite").exists())
        run.start()
        h2, a2, b2 = run.client(), run.client(), run.client()
        self.ok(h2.post("/pb/1/session/signin", {"name": "Pat", "passphrase": "host passphrase one"}))
        self.ok(a2.post("/pb/1/session/signin", {"name": "ann", "passphrase": "ann passphrase one"}))
        self.ok(b2.post("/pb/1/session/signin", {"name": "Ben", "passphrase": "ben passphrase one"}))
        after = snapshot(h2, a2, b2)
        self.assertEqual(before, after)
        verify = self.ok(h2.get("/pb/1/host/log/verify"))
        self.assertTrue(verify["ok"], verify)


if __name__ == "__main__":
    unittest.main()
