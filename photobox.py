#!/usr/bin/env python3
# Photo Box
# Copyright (C) 2026 Mike Seiler. SPDX-License-Identifier: AGPL-3.0-or-later (see LICENSE).
"""Start a Photo Box, or look after one.

    python photobox.py serve   [--root FOLDER] [--port 8791] [--home]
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


def home_address() -> str | None:
    """This computer's address on the home network (the one its default route uses).
    A UDP connect sends nothing; it only asks the system which address it would use."""
    from photobox.core.tls import is_home_address

    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.0.2.1", 9))
            ip = s.getsockname()[0]
    except OSError:
        return None
    return ip if is_home_address(ip) and not ip.startswith("127.") else None


def serve(args) -> int:
    import threading

    from photobox.core.server import BoxHolder, PhoneSetupServer, PhotoBoxServer
    from photobox.core.tls import HomeTLS, is_home_address

    root = Path(args.root).resolve()
    local = "127.0.0.1"
    address = None
    if args.home:
        address = home_address()
        if not address:
            print("Could not find this computer's home network address. Start it with --bind and the address instead.")
            return 2
    elif args.bind not in ("127.0.0.1", "localhost", "::1"):
        address = args.bind
        if not is_home_address(address):
            print(f"{address} is not a home network address. A Box answers only on this computer or the home network.")
            return 2
    wanted = [(local, args.port)] + ([(address, args.port), (address, args.setup_port)] if address else [])
    for host, port in wanted:
        if not _port_free(host, port):
            print(f"Port {port} is already in use on {host}. Close the other program or choose another port with --port or --setup-port.")
            return 2
    home = None
    if address:
        tls = HomeTLS(root / "keys", socket.gethostname(), [address])
        home = {"address": address, "port": args.port, "setup_port": args.setup_port, "tls": tls}
    holder = BoxHolder(root, default_apps(), local, args.port, home)
    servers = [PhotoBoxServer(holder, quiet=args.quiet)]
    if home:
        servers.append(PhotoBoxServer(holder, quiet=args.quiet, address=(address, args.port), tls=home["tls"].context()))
        servers.append(PhoneSetupServer(holder, (address, args.setup_port)))
    print(f"Photo Box {VERSION}")
    print(f"Storage folder: {root}")
    if holder.box is None:
        print("This folder has no Box yet. Open the address below on this computer to set one up.")
    else:
        print(f"Box: {holder.box.config['name']} ({holder.box.key.box_id})")
    print(f"On this computer: http://localhost:{args.port}/")
    if home:
        info = holder.home_info()
        print("On the home network, encrypted:")
        print(f"  1. Set up each phone or computer once at {info['setup_url']}")
        print(f"     It must show this code: {info['code']}")
        print(f"  2. Then open {info['url']}/")
        print("Windows may ask whether Python may use networks. Allow private networks only.")
    else:
        print("Only this computer can reach the Box. To let phones on the home network in, start it with --home.")
    print("Press Ctrl+C to stop.")
    for extra in servers[1:]:
        threading.Thread(target=extra.serve_forever, daemon=True).start()
    try:
        servers[0].serve_forever()
    except KeyboardInterrupt:
        print("Stopping.")
    finally:
        for srv in servers:
            srv.server_close()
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
            p.add_argument("--home", action="store_true", help="also answer on the home network, encrypted, with the Box's own certificate")
            p.add_argument("--setup-port", type=int, default=8790, help="the plain page where phones set themselves up (with --home)")
            p.add_argument("--quiet", action="store_true")
    args = parser.parse_args(argv)
    if args.command is None:
        args = parser.parse_args(["serve", *(argv or sys.argv[1:])])
    return {"serve": serve, "check": check, "rebuild": rebuild}[args.command](args)


if __name__ == "__main__":
    sys.exit(main())
