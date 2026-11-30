# Photo Box
# Copyright (C) 2026 Mike Seiler. SPDX-License-Identifier: AGPL-3.0-or-later (see LICENSE).
"""The application contract. See docs/application-contract.md.

An application sits on the Box core. The core stores files, checks who may
read them, keeps the statement log and makes take-outs. An application adds
meaning: Photos adds dates, viewing copies, albums and captions.

The core never imports an application. Applications are handed to the Box
when it starts (photobox.py does this).
"""

from __future__ import annotations

from pathlib import Path


class Application:
    #: Short id, lower case. Used in URLs (/pb/1/<id>/...) and in meta/<id>/.
    id = "app"
    name = "Application"
    version = "0.0.0"
    #: Plain words: what this application keeps in an archive.
    stores = ""
    #: Plain words: what the host can see of it in an open account when the
    #: terms allow viewing. Sizes and counts are always visible to the host.
    host_pathway = ""
    #: Plain words: what "sealed" will mean for it (sealed accounts arrive in phase 2).
    sealed_meaning = ""

    def describe(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "version": self.version,
            "stores": self.stores,
            "host_pathway": self.host_pathway,
            "sealed_meaning": self.sealed_meaning,
        }

    def init_db(self, db) -> None:
        """Create the application's own index tables (prefixed with its id)."""

    def start(self, box) -> None:
        """Called once the Box is open. Start any background work here."""

    def stop(self) -> None:
        """Called when the Box closes."""

    def routes(self) -> list:
        """(method, pattern, handler, auth) tuples. Patterns are regular
        expressions matched against the path after /pb/1/<id>/. Handlers are
        called as handler(request, box, **named_groups)."""
        return []

    def inspect(self, path: Path, name: str, hint: dict) -> dict | None:
        """Look at a newly uploaded file before it is placed in the archive.

        Return None if this application has no interest in it, or
        {"placed_on": "YYYY-MM-DD", "meta": {...}}. The core files the original
        under data/<year>/<year-month>/ using placed_on.
        """
        return None

    def on_file_added(self, box, account: str, file: dict, meta: dict | None) -> None:
        """A file is stored and verified. meta is what inspect returned."""

    def grants(self, box, viewer: str, owner: str, digest: str) -> bool:
        """True if this application lets viewer see a viewing copy of the file
        (for example through an album the owner shared). Never covers originals."""
        return False

    def rebuild(self, box, account: str) -> None:
        """Rebuild this application's index for one account from its folder."""

    def forget(self, box) -> None:
        """Drop this application's index rows before a full rebuild."""
