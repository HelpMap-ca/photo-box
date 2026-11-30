# Photo Box
# Copyright (C) 2026 Mike Seiler. SPDX-License-Identifier: AGPL-3.0-or-later (see LICENSE).
"""The index. Everything in it can be rebuilt from the Box's folders, except
open sessions, which simply end (people sign in again)."""

from __future__ import annotations

import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path

INDEX_VERSION = "1"

SCHEMA = """
CREATE TABLE IF NOT EXISTS kv(k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS accounts(
  id TEXT PRIMARY KEY, name TEXT NOT NULL, name_key TEXT NOT NULL UNIQUE,
  kind TEXT NOT NULL, role TEXT NOT NULL, guardian TEXT, created TEXT NOT NULL, last_active TEXT);
CREATE TABLE IF NOT EXISTS terms(account TEXT PRIMARY KEY, seq INTEGER NOT NULL, json TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS proposals(
  id TEXT PRIMARY KEY, account TEXT NOT NULL, by TEXT NOT NULL, side TEXT NOT NULL,
  changes TEXT NOT NULL, created TEXT NOT NULL, status TEXT NOT NULL, answered_by TEXT, answered TEXT);
CREATE TABLE IF NOT EXISTS invites(
  id TEXT PRIMARY KEY, token_hash TEXT NOT NULL UNIQUE, json TEXT NOT NULL,
  expires TEXT NOT NULL, used TEXT, cancelled TEXT);
CREATE TABLE IF NOT EXISTS sessions(
  token_hash TEXT PRIMARY KEY, account TEXT NOT NULL, csrf TEXT NOT NULL, created TEXT NOT NULL, expires TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS files(
  account TEXT NOT NULL, hash TEXT NOT NULL, path TEXT NOT NULL, name TEXT NOT NULL,
  bytes INTEGER NOT NULL, added TEXT NOT NULL, PRIMARY KEY(account, hash));
CREATE TABLE IF NOT EXISTS statements(seq INTEGER PRIMARY KEY, type TEXT NOT NULL, account TEXT, at TEXT NOT NULL, json TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS statements_account ON statements(account, seq);
CREATE INDEX IF NOT EXISTS statements_type ON statements(type, seq);
CREATE TABLE IF NOT EXISTS fixity(id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL, ok INTEGER NOT NULL, json TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS view_grants(
  id TEXT PRIMARY KEY, viewer TEXT NOT NULL, account TEXT NOT NULL, role TEXT NOT NULL, opened TEXT NOT NULL, expires TEXT NOT NULL);
"""


class DB:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.lock = threading.RLock()
        self.conn = sqlite3.connect(str(self.path), check_same_thread=False, isolation_level=None, timeout=30)
        self.conn.row_factory = sqlite3.Row
        with self.lock:
            self.conn.execute("PRAGMA journal_mode=WAL")
            self.conn.execute("PRAGMA synchronous=NORMAL")
            self.conn.executescript(SCHEMA)

    def all(self, sql: str, args=()) -> list[dict]:
        with self.lock:
            return [dict(r) for r in self.conn.execute(sql, args).fetchall()]

    def one(self, sql: str, args=()) -> dict | None:
        with self.lock:
            row = self.conn.execute(sql, args).fetchone()
            return dict(row) if row else None

    def value(self, sql: str, args=(), default=None):
        with self.lock:
            row = self.conn.execute(sql, args).fetchone()
            return row[0] if row and row[0] is not None else default

    def run(self, sql: str, args=()) -> int:
        with self.lock:
            return self.conn.execute(sql, args).rowcount

    def script(self, sql: str) -> None:
        with self.lock:
            self.conn.executescript(sql)

    @contextmanager
    def tx(self):
        with self.lock:
            self.conn.execute("BEGIN IMMEDIATE")
            try:
                yield self
            except BaseException:
                self.conn.execute("ROLLBACK")
                raise
            else:
                self.conn.execute("COMMIT")

    def get(self, key: str, default=None):
        return self.value("SELECT v FROM kv WHERE k=?", (key,), default)

    def put(self, key: str, value) -> None:
        self.run("INSERT INTO kv(k,v) VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", (key, None if value is None else str(value)))

    def close(self) -> None:
        with self.lock:
            try:
                self.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            except sqlite3.Error:
                pass
            self.conn.close()
