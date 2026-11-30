#!/usr/bin/env python3
# Photo Box
# Licence: not chosen yet. See docs/DECISIONS.md.
"""Start a Photo Box, or look after one.

    python photobox.py serve   [--root FOLDER] [--port 8791] [--bind 127.0.0.1]
    python photobox.py check   [--root FOLDER]     read every file and the log now
    python photobox.py rebuild [--root FOLDER]     build the index again from the folders
"""

from __future__ import annotations

import argparse
import json
import os
import socket
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from photobox import VERSION  # noqa: E402
from photobox.apps import default_apps  # noqa: E402
from photobox.core.box import Box  # noqa: E402
from photobox.core.errors import NotSetUp  # noqa: E402

DEFAULT_ROOT = Path(os.environ.get("PHOTOBOX_ROOT") or Path.home() / "PhotoBox")


def _port_free(bind: str, port: int) -> bool:
    with socket.socket(socket.AF_INET6 if ":" in bind else socket.AF_INET) as s:
        try:
            s.bind((bind, port))
            return True
        except OSError:
            return False


def serve(args) -> int:
    from photobox.core.server import BoxHolder, PhotoBoxServer

    root = Path(args.root).resolve()
    if not _port_free(args.bind, args.port):
        print(f"Port {args.port} is already in use on {args.bind}. Close the other program or choose another port with --port.")
        return 2
    holder = BoxHolder(root, default_apps(), args.bind, args.port)
    server = PhotoBoxServer(holder, quiet=args.quiet)
    shown = "localhost" if args.bind in ("127.0.0.1", "::1") else args.bind
    print(f"Photo Box {VERSION}")
    print(f"Storage folder: {root}")
    if holder.box is None:
        print("This folder has no Box yet. Open the address below on this computer to set one up.")
    else:
        print(f"Box: {holder.box.config['name']} ({holder.box.key.box_id})")
    print(f"Open: http://{shown}:{args.port}/")
    if args.bind in ("127.0.0.1", "::1"):
        print("Only this computer can reach the Box. To let phones on the home network in, start it with --bind and this computer's home network address.")
    else:
        print("Warning: on the home network, passphrases travel without encryption in this version.")
    print("Press Ctrl+C to stop.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("Stopping.")
    finally:
        server.server_close()
        if holder.box:
            holder.box.close()
    return 0


def check(args) -> int:
    box = _open(args.root)
    result = box.run_fixity()
    box.close()
    print(json.dumps({k: v for k, v in result.items() if k != "problems"}, indent=2))
    for p in result.get("problems", []):
        print(f"PROBLEM {p.get('kind')}: {p.get('name', '')} {p.get('path')}")
    return 0 if result.get("ok") else 1


def rebuild(args) -> int:
    root = Path(args.root).resolve()
    if not Box.is_set_up(root):
        print("No Box in that folder.")
        return 2
    index = root / "index.sqlite"
    for suffix in ("", "-wal", "-shm"):
        Path(str(index) + suffix).unlink(missing_ok=True)
    box = Box(root, default_apps())
    print(f"Index rebuilt from the folders: {len(box.accounts())} accounts, {box.db.value('SELECT COUNT(*) FROM files', (), 0)} files.")
    box.close()
    return 0


def _open(root) -> Box:
    try:
        return Box(Path(root).resolve(), default_apps())
    except NotSetUp:
        print("No Box in that folder.")
        sys.exit(2)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="photobox", description="Photo Box: private photo storage on hardware you own.")
    sub = parser.add_subparsers(dest="command")
    for name in ("serve", "check", "rebuild"):
        p = sub.add_parser(name)
        p.add_argument("--root", default=str(DEFAULT_ROOT), help="the folder that holds the Box")
        if name == "serve":
            p.add_argument("--port", type=int, default=8791)
            p.add_argument("--bind", default="127.0.0.1", help="127.0.0.1 for this computer only, or this computer's home network address")
            p.add_argument("--quiet", action="store_true")
    args = parser.parse_args(argv)
    if args.command is None:
        args = parser.parse_args(["serve", *(argv or sys.argv[1:])])
    return {"serve": serve, "check": check, "rebuild": rebuild}[args.command](args)


if __name__ == "__main__":
    sys.exit(main())
