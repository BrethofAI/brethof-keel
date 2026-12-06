"""Connections: every app, agent or script that reaches Keel has its own key, made on the settings page and shown
once. Removing a connection kills its key. Only the key's sha256 is stored.

A connection is one of two kinds:
  agent      the full memory: recall, the turn archive, every knowledge base (or only those in `access`)
  knowledge  knowledge bases only, and only those in `access`: {"base": "read"|"write", "base.table": ..., "*": ...}
  database   an app's own database only (keel/appdb.py); `access` is {"database": "app_<name>"}
The install's own key (KEEL_KEY) is the owner: everything, and the only key that can manage connections."""
from __future__ import annotations

import hashlib
import re
import secrets
import time

from psycopg.types.json import Jsonb

from . import store

_DDL = """CREATE TABLE IF NOT EXISTS connection (
    id serial PRIMARY KEY, name text NOT NULL UNIQUE, kind text NOT NULL CHECK (kind IN ('agent', 'knowledge', 'database')),
    key_sha256 text NOT NULL UNIQUE, access jsonb, note text NOT NULL DEFAULT '',
    created_at timestamptz NOT NULL DEFAULT now(), last_seen timestamptz);"""
NAME_RE = re.compile(r"^[a-z][a-z0-9_-]{1,39}$")
_seen: dict[int, float] = {}


class ConnError(ValueError):
    """The caller's mistake, said as a sentence."""


def _sha(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def create(name: str, kind: str = "agent", access: dict | None = None, note: str = "") -> dict:
    name = (name or "").strip().lower()
    if not NAME_RE.match(name):
        raise ConnError("a connection's name is 2-40 characters: lower-case letters, digits, - and _, starting with a letter")
    if kind not in ("agent", "knowledge", "database"):
        raise ConnError("kind is 'agent', 'knowledge' or 'database'")
    if kind == "knowledge" and not access:
        raise ConnError('a knowledge connection needs access, e.g. {"marketing": "write"}')
    if access is not None:
        if kind == "database":
            pass                                           # {"database": "app_<name>"}: the one database this key reaches
        elif not isinstance(access, dict) or any(v not in ("read", "write", "none") for v in access.values()):
            raise ConnError("access is an object of base (or base.table, or *) to read, write or none")
    key = "keel_" + secrets.token_urlsafe(32)
    with store.connection() as conn:
        cur = conn.cursor()
        store.ensure_ddl(cur, "connection", _DDL)
        cur.execute("ALTER TABLE connection DROP CONSTRAINT IF EXISTS connection_kind_check;")   # kinds grew (database)
        cur.execute("SELECT 1 FROM connection WHERE name = %s;", [name])
        if cur.fetchone():
            raise ConnError(f"a connection named {name} already exists; remove it first to give it a new key")
        cur.execute("INSERT INTO connection (name, kind, key_sha256, access, note) VALUES (%s, %s, %s, %s, %s);",
                    [name, kind, _sha(key), Jsonb(access) if access is not None else None, note or ""])
        conn.commit()
    return {"name": name, "kind": kind, "access": access, "key": key,
            "say": "This key is shown once. Keel keeps only its fingerprint."}


def remove(name: str) -> bool:
    with store.connection() as conn:
        cur = conn.cursor()
        store.ensure_ddl(cur, "connection", _DDL)
        cur.execute("DELETE FROM connection WHERE name = %s;", [(name or "").strip().lower()])
        n = cur.rowcount
        conn.commit()
    return bool(n)


def set_access(name: str, access: dict) -> dict:
    """Change what an existing KNOWLEDGE connection may reach, in place: its key stays the same and works at once with
    the new access (founder 2026-12-01: a project grants table access itself; Estate only makes new connections)."""
    name = (name or "").strip().lower()
    if not isinstance(access, dict) or not access or any(v not in ("read", "write", "none") for v in access.values()):
        raise ConnError('access is an object of base (or base.table, base.prefix*, *) to read, write or none, e.g. {"mkt_posts": "write"}')
    with store.connection() as conn:
        cur = conn.cursor()
        store.ensure_ddl(cur, "connection", _DDL)
        cur.execute("SELECT kind, access FROM connection WHERE name = %s;", [name])
        r = cur.fetchone()
        if not r:
            raise ConnError(f"there is no connection named {name}")
        if r[0] != "knowledge":
            raise ConnError(f"{name} is an {r[0]} connection: only a knowledge key's access is set this way")
        cur.execute("UPDATE connection SET access = %s WHERE name = %s;", [Jsonb(access), name])
        conn.commit()
    return {"name": name, "access_before": r[1], "access": access}


def listing() -> list[dict]:
    with store.connection() as conn:
        cur = conn.cursor()
        store.ensure_ddl(cur, "connection", _DDL)
        cur.execute("SELECT name, kind, access, note, created_at, last_seen FROM connection ORDER BY name;")
        rows = cur.fetchall()
        conn.commit()
    return [{"name": n, "kind": k, "access": a, "note": note, "created": c.isoformat(timespec="minutes"),
             "last_seen": s.isoformat(timespec="minutes") if s else None} for n, k, a, note, c, s in rows]


def check(key: str) -> dict | None:
    """The connection a key belongs to, or None. Notes when it was last seen, at most once a minute."""
    if not key.startswith("keel_"):
        return None
    with store.connection() as conn:
        cur = conn.cursor()
        store.ensure_ddl(cur, "connection", _DDL)
        cur.execute("SELECT id, name, kind, access FROM connection WHERE key_sha256 = %s;", [_sha(key)])
        r = cur.fetchone()
        if r and time.time() - _seen.get(r[0], 0) > 60:
            _seen[r[0]] = time.time()
            cur.execute("UPDATE connection SET last_seen = now() WHERE id = %s;", [r[0]])
        conn.commit()
    return {"name": r[1], "kind": r[2], "access": r[3]} if r else None
