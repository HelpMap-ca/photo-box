# Photo Box
# Copyright (C) 2026 Mike Seiler. SPDX-License-Identifier: AGPL-3.0-or-later (see LICENSE).
"""Unit tests for the Box core: canonical JSON, the log, bags, names, recovery,
and the rule that the core never imports an application."""

from __future__ import annotations

import ast
import json
import shutil
import subprocess
import unittest
from pathlib import Path

from tests.helpers import ROOT, ensure_samples, temp_root, wipe

from photobox.apps import default_apps
from photobox.core import bag
from photobox.core.box import Box
from photobox.core.errors import BoxError, Conflict, Forbidden, TooLarge
from photobox.core.keys import BoxKey
from photobox.core.statements import StatementLog, verify_log
from photobox.core.util import canonical, clean_name, inside

MB = 1024 * 1024


class CanonicalTests(unittest.TestCase):
    def test_sorted_compact_utf8(self):
        self.assertEqual(canonical({"b": 1, "a": [3, {"d": None, "c": "é"}]}), '{"a":[3,{"c":"é","d":null}],"b":1}'.encode("utf-8"))

    def test_same_bytes_as_javascript(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("Node is not installed")
        value = {"v": 1, "body": {"name": "Famille Côté", "n": 42, "list": ["x", None, True]}, "at": "2026-11-30T00:00:00Z", "z": "\u00e9\n\"q\""}
        js = (
            "const c=(v)=>v===null||typeof v!=='object'?JSON.stringify(v):Array.isArray(v)?'['+v.map(c).join(',')+']':"
            "'{'+Object.keys(v).sort().map(k=>JSON.stringify(k)+':'+c(v[k])).join(',')+'}';"
            "process.stdout.write(c(JSON.parse(require('fs').readFileSync(0,'utf8'))))"
        )
        out = subprocess.run([node, "-e", js], input=json.dumps(value).encode(), capture_output=True, check=True)
        self.assertEqual(out.stdout, canonical(value))


class LogTests(unittest.TestCase):
    def setUp(self):
        self.tmp = temp_root()
        self.key = BoxKey.create(self.tmp / "k.pem")
        self.path = self.tmp / "statements.jsonl"
        log = StatementLog(self.path, self.key)
        for i in range(5):
            log.append("co-host", {"account": None, "i": i})

    def tearDown(self):
        wipe(self.tmp)

    def test_intact(self):
        rep = verify_log(self.path, self.key.public_b64)
        self.assertTrue(rep["ok"], rep)
        self.assertEqual(rep["count"], 5)

    def test_changed_line(self):
        lines = self.path.read_bytes().splitlines()
        lines[2] = lines[2].replace(b'"i":2', b'"i":9')
        self.path.write_bytes(b"\n".join(lines) + b"\n")
        rep = verify_log(self.path, self.key.public_b64)
        self.assertFalse(rep["ok"])
        problems = {p["problem"] for p in rep["problems"]}
        self.assertIn("The signature does not match.", problems)
        self.assertIn("The link to the record before it is broken.", problems)

    def test_removed_line(self):
        lines = self.path.read_bytes().splitlines()
        del lines[1]
        self.path.write_bytes(b"\n".join(lines) + b"\n")
        rep = verify_log(self.path, self.key.public_b64)
        self.assertFalse(rep["ok"])
        self.assertTrue(any("missing or out of order" in p["problem"] for p in rep["problems"]))

    def test_other_key(self):
        other = BoxKey.create(self.tmp / "other.pem")
        self.assertFalse(verify_log(self.path, other.public_b64)["ok"])

    def test_torn_tail_set_aside(self):
        with open(self.path, "ab") as f:
            f.write(b'{"v":1,"seq":6,"ty')
        log = StatementLog(self.path, self.key)
        self.assertEqual(log.seq, 5)
        self.assertTrue(list(self.tmp.glob("statements.torn-*.txt")))
        log.append("co-host", {"account": None})
        self.assertTrue(verify_log(self.path, self.key.public_b64)["ok"])


class NameTests(unittest.TestCase):
    def test_clean_names(self):
        cases = {
            "..\\..\\people\\evil.jpg": "evil.jpg",
            "../../etc/passwd": "passwd",
            "CON.jpg": "_CON.jpg",
            "lpt1": "_lpt1",
            "  .hidden.  ": "hidden",
            "a<b>c:d|e?.JPG": "a_b_c_d_e_.JPG",
            "": "file",
            "..": "file",
            "photo.j\x00pg": "photo.jpg",
            "Été à Québec.heic": "Été à Québec.heic",
        }
        for raw, want in cases.items():
            self.assertEqual(clean_name(raw), want, raw)

    def test_inside(self):
        base = Path("C:/box/archives/acct-x/data") if Path("C:/").exists() else Path("/box/data")
        self.assertTrue(inside(base, base / "2020" / "a.jpg"))
        self.assertFalse(inside(base, base / ".." / ".." / "people" / "a.json"))


class BagTests(unittest.TestCase):
    def setUp(self):
        self.tmp = temp_root()
        self.key = BoxKey.create(self.tmp / "k.pem")
        self.bag = self.tmp / "bag"
        bag.init(self.bag, [("Contact-Name", "Test")])
        f = self.bag / "data" / "2020" / "2020-01" / "a 100%.txt"
        f.parent.mkdir(parents=True)
        f.write_bytes(b"hello")
        import hashlib

        bag.append_manifest(self.bag, hashlib.sha256(b"hello").hexdigest(), "data/2020/2020-01/a 100%.txt")
        (self.bag / "meta" / "photos").mkdir(parents=True)
        (self.bag / "meta" / "photos" / "albums.json").write_text("{}")
        bag.refresh_tags(self.bag, self.key)

    def tearDown(self):
        wipe(self.tmp)

    def test_valid_and_percent_encoded(self):
        rep = bag.verify(self.bag, self.key.public_b64)
        self.assertTrue(rep["ok"], rep)
        self.assertIn("a 100%25.txt", (self.bag / "manifest-sha256.txt").read_text())

    def test_problems_named(self):
        (self.bag / "data" / "2020" / "2020-01" / "a 100%.txt").write_bytes(b"hellp")
        (self.bag / "data" / "extra.bin").write_bytes(b"x")
        (self.bag / "meta" / "photos" / "albums.json").write_text("{ }")
        rep = bag.verify(self.bag, self.key.public_b64)
        self.assertEqual([c["path"] for c in rep["changed"]], ["data/2020/2020-01/a 100%.txt"])
        self.assertEqual(rep["extra"], ["data/extra.bin"])
        self.assertEqual(rep["tags"], [{"path": "meta/photos/albums.json", "problem": "changed"}])

    def test_signature_must_match_key(self):
        other = BoxKey.create(self.tmp / "o.pem")
        self.assertEqual(bag.verify(self.bag, other.public_b64)["signature"], "bad")
        (self.bag / "tagmanifest-sha256.txt").write_text("")
        self.assertEqual(bag.check_signature(self.bag, self.key.public_b64), "bad")


class CoreRulesTests(unittest.TestCase):
    def test_core_never_imports_an_application(self):
        core = ROOT / "photobox" / "core"
        for path in core.glob("*.py"):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                names = []
                if isinstance(node, ast.Import):
                    names = [a.name for a in node.names]
                elif isinstance(node, ast.ImportFrom):
                    names = [node.module or ""]
                    if node.level and node.module and node.module.startswith("apps"):
                        names.append("photobox.apps")
                for n in names:
                    self.assertFalse(n.startswith("photobox.apps") or n == "apps", f"{path.name} imports {n}")
            self.assertNotIn("photos", "".join(l for l in path.read_text(encoding="utf-8").splitlines() if l.lstrip().startswith(("import", "from"))))


class BoxTests(unittest.TestCase):
    def setUp(self):
        self.samples = ensure_samples()
        self.tmp = temp_root()
        self.box = Box.create(self.tmp / "box", box_name="Unit family", host_name="Host", passphrase="host passphrase one",
                              storage_bytes=100 * MB, host_allotment_bytes=10 * MB, apps=default_apps())
        self.host = self.box.host_account()
        inv, token = self.box.create_invite(self.host, name="Ann", kind="adult", allotment_bytes=20 * MB)
        self.ann = self.box.join(token, "Ann", "ann passphrase one", "127.0.0.1")

    def tearDown(self):
        self.box.close()
        wipe(self.tmp)

    def put(self, acct, path):
        data = Path(path).read_bytes()
        up = self.box.start_upload(acct, Path(path).name, len(data))
        self.box.put_piece(acct, up["upload"], 0, data)
        return self.box.finish_upload(acct, up["upload"])

    def test_pieces_must_follow_each_other(self):
        data = (self.samples / "IMG_2000.jpg").read_bytes()
        up = self.box.start_upload(self.ann, "x.jpg", len(data))
        with self.assertRaises(Conflict):
            self.box.put_piece(self.ann, up["upload"], 10, data[10:20])
        self.box.put_piece(self.ann, up["upload"], 0, data[:1000])
        with self.assertRaises(Conflict):
            self.box.finish_upload(self.ann, up["upload"])
        with self.assertRaises(BoxError):
            self.box.put_piece(self.ann, up["upload"], 1000, data[1000:] + b"more")

    def test_reserved_space_counts(self):
        self.box.start_upload(self.ann, "a.mov", 15 * MB)
        with self.assertRaises(TooLarge):
            self.box.start_upload(self.ann, "b.mov", 6 * MB)

    def test_upload_survives_a_restart(self):
        data = (self.samples / "IMG_2001.jpg").read_bytes()
        up = self.box.start_upload(self.ann, "IMG_2001.jpg", len(data))
        self.box.put_piece(self.ann, up["upload"], 0, data[:20000])
        root = self.box.root
        self.box.close()
        self.box = Box(root, default_apps())
        status = self.box.upload_status(self.ann, up["upload"])
        self.assertEqual(status["received"], 20000)
        self.box.put_piece(self.ann, up["upload"], 20000, data[20000:])
        res = self.box.finish_upload(self.ann, up["upload"])
        self.assertTrue(res["verified"])

    def test_recovery_adds_a_complete_file_left_off_the_list(self):
        self.put(self.ann, self.samples / "IMG_2002.jpg")
        bagdir = self.box.bag_dir(self.ann["id"])
        orphan = bagdir / "data" / "2021" / "2021-01" / "IMG_2003.jpg"
        orphan.parent.mkdir(parents=True)
        shutil.copy(self.samples / "IMG_2003.jpg", orphan)
        notes = self.box.recover()
        self.assertTrue(any("missing from the list" in n for n in notes))
        self.assertEqual(self.box.file_count(self.ann["id"]), 2)
        self.assertTrue(bag.verify(bagdir, self.box.key.public_b64)["ok"])

    def test_host_may_not_change_terms_alone_and_others_may_not_propose(self):
        inv, token = self.box.create_invite(self.host, name="Ben", kind="adult", allotment_bytes=10 * MB)
        ben = self.box.join(token, "Ben", "ben passphrase one", "127.0.0.1")
        with self.assertRaises(Forbidden):
            self.box.propose(ben, self.ann["id"], {"allotment_bytes": 30 * MB})
        p = self.box.propose(self.host, self.ann["id"], {"allotment_bytes": 25 * MB})
        self.assertEqual(self.box.terms_of(self.ann["id"])["allotment_bytes"], 20 * MB, "nothing changes until the holder accepts")
        with self.assertRaises(Forbidden):
            self.box.answer(self.host, p["proposal"], True)
        self.box.answer(self.ann, p["proposal"], True)
        self.assertEqual(self.box.terms_of(self.ann["id"])["allotment_bytes"], 25 * MB)

    def test_view_ends_when_terms_change(self):
        p = self.box.propose(self.host, self.ann["id"], {"host_may_view": True})
        self.box.answer(self.ann, p["proposal"], True)
        self.box.open_view(self.host, self.ann["id"])
        self.assertEqual(self.box.access(self.host, self.ann["id"]), "view")
        p = self.box.propose(self.ann, self.ann["id"], {"host_may_view": False})
        self.box.answer(self.host, p["proposal"], True)
        self.assertIsNone(self.box.access(self.host, self.ann["id"]))

    def test_sign_in_is_rate_limited(self):
        from photobox.core.errors import SignInNeeded, Wait

        for _ in range(5):
            with self.assertRaises(SignInNeeded):
                self.box.sign_in("Ann", "wrong passphrase", "10.0.0.9")
        with self.assertRaises(Wait):
            self.box.sign_in("Ann", "ann passphrase one", "10.0.0.9")

    def test_names_are_unique_whatever_the_case(self):
        inv, token = self.box.create_invite(self.host, name="ANN", kind="adult", allotment_bytes=MB)
        with self.assertRaises(Conflict):
            self.box.join(token, "  ann ", "another passphrase", "127.0.0.1")

    def test_setup_refuses_other_host_kinds_for_now(self):
        with self.assertRaises(BoxError):
            Box.create(self.tmp / "b2", box_name="Co", host_name="X", passphrase="host passphrase one", storage_bytes=100 * MB,
                       host_allotment_bytes=MB, host_kind="company", apps=default_apps())


if __name__ == "__main__":
    unittest.main()
