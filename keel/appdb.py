"""APP DATABASES (founder 2026-11-29): an app that needs Postgres gets its own database in Keel's Postgres and does
whatever it wants inside it: its own tables, its own data. It reaches the database through Keel's door, with its
own key, like everything else. Nothing in Keel reads, judges or shows what an app keeps there.

  POST /admin/databases {"name": "aurora"}   (owner key) makes database app_<name>, a Postgres role of the same name
                                             that owns it and can reach nothing else, the vector extension, and a
                                             connection of kind "database". The connection's key is shown once.
  POST /admin/databases/<name>/key           (owner key) a fresh key for it; the old one stops working
  MCP  db_create, db_list, key_create        an agent makes and lists app databases and makes their keys (founder
                                             2026-11-29: key making is behind MCP)
  POST /db/query  {"sql": "...", "params": [...]}                      one statement
                  {"statements": [{"sql": "...", "params": [...]}, ...]}  several, in ONE transaction
                  -> {"results": [{"columns": [...], "rows": [[...]], "rowcount": n}]}
  POST /db/embed  {"texts": [...], "kind": "document" | "query"} -> {"vectors": [[...]]}   the shared embedder

The wall is Postgres itself: the app's statements run as its own role, which owns one database and may not connect
to any other. A statement is stopped after 30 seconds; a result is cut at 5,000 rows and says so."""
from __future__ import annotations

import datetime
import decimal
import re
import threading
import uuid

import psycopg
from psycopg_pool import ConnectionPool

from . import connections, embed, store

NAME_RE = re.compile(r"^[a-z][a-z0-9_]{1,30}$")
MAX_ROWS = 5000
_pools: dict[str, ConnectionPool] = {}
_lock = threading.Lock()


class AppDbError(ValueError):
    """The caller's mistake, said as a sentence."""


def dbname(name: str) -> str:
    return "app_" + name


def create(name: str, with_key: bool = True) -> dict:
    name = (name or "").strip().lower()
    if not NAME_RE.match(name):
        raise AppDbError("a database name is 2-31 characters: lower-case letters, digits and _, starting with a letter")
    db = dbname(name)
    with psycopg.connect(store.DSN, autocommit=True) as c:          # CREATE DATABASE cannot run in a transaction
        if c.execute("SELECT 1 FROM pg_database WHERE datname = %s", [db]).fetchone():
            raise AppDbError(f"the database {db} already exists")
        c.execute(f'CREATE ROLE "{db}" LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE CONNECTION LIMIT 12')
        c.execute(f"ALTER ROLE \"{db}\" SET statement_timeout = '30s'")
        c.execute(f'CREATE DATABASE "{db}" OWNER "{db}"')
        c.execute(f'REVOKE CONNECT ON DATABASE "{db}" FROM PUBLIC')
        c.execute(f'GRANT CONNECT ON DATABASE "{db}" TO "{db}"')
        c.execute("REVOKE CONNECT ON DATABASE keel FROM PUBLIC")        # no app role may open Keel's own database
    with psycopg.connect(_dsn(db, as_owner=True), autocommit=True) as c:
        c.execute("CREATE EXTENSION IF NOT EXISTS vector")          # vectors ready from the start
    if not with_key:                                        # made by an agent over MCP: a key never rides a tool answer
        return {"database": db, "say": "Made. Give it a key with key_create(database=...)."}
    return {"database": db, **new_key(name)}


def new_key(name: str) -> dict:
    """Give the app's database a fresh key (the old one, if any, stops working). Shown once."""
    name = (name or "").strip().lower()
    db = dbname(name)
    with psycopg.connect(store.DSN, autocommit=True) as c:
        if not c.execute("SELECT 1 FROM pg_database WHERE datname = %s", [db]).fetchone():
            raise AppDbError(f"there is no database {db}")
    cname = f"db-{name.replace('_', '-')}"
    connections.remove(cname)
    conn = connections.create(cname, "database", {"database": db}, f"app database {db}")
    return {"connection": conn["name"], "key": conn["key"],
            "say": "This key is shown once. The app sends it as a Bearer key to /db/query and /db/embed."}


def drop(name: str, confirm: str) -> dict:
    """Delete an app's database with everything in it, its role and its connection. confirm must repeat app_<name>."""
    db = dbname((name or "").strip().lower())
    if confirm != db:
        raise AppDbError(f"to delete it, confirm must be exactly {db}")
    with _lock:
        p = _pools.pop(db, None)
    if p:
        p.close()
    with psycopg.connect(store.DSN, autocommit=True) as c:
        if not c.execute("SELECT 1 FROM pg_database WHERE datname = %s", [db]).fetchone():
            raise AppDbError(f"there is no database {db}")
        c.execute(f'DROP DATABASE "{db}" WITH (FORCE)')
        c.execute(f'DROP ROLE IF EXISTS "{db}"')
    connections.remove(f"db-{name.strip().lower().replace('_', '-')}")
    return {"dropped": db}


def _dsn(db: str, as_owner: bool = False) -> str:
    base = re.sub(r"dbname=\S+", f"dbname={db}", store.DSN)
    return base if as_owner else re.sub(r"user=\S+", f"user={db}", base)


def _pool(db: str) -> ConnectionPool:
    with _lock:
        if db not in _pools:
            _pools[db] = ConnectionPool(_dsn(db), min_size=0, max_size=8, kwargs={"autocommit": False}, open=True)
        return _pools[db]


def _plain(v):
    if isinstance(v, (datetime.datetime, datetime.date, datetime.time)):
        return v.isoformat()
    if isinstance(v, (decimal.Decimal, uuid.UUID)):
        return str(v)
    if isinstance(v, (bytes, memoryview)):
        return bytes(v).hex()
    return v


def query(db: str, statements: list[dict]) -> dict:
    """Run the statements in one transaction as the app's own role. Any error rolls all of them back."""
    if not statements or len(statements) > 200:
        raise AppDbError("send between 1 and 200 statements")
    out = []
    with _pool(db).connection() as conn:
        try:
            for st in statements:
                sql, params = st.get("sql"), st.get("params")
                if not isinstance(sql, str) or not sql.strip():
                    raise AppDbError("every statement needs sql")
                cur = conn.execute(sql, params if params else None)
                if cur.description:
                    rows = cur.fetchmany(MAX_ROWS + 1)
                    out.append({"columns": [d.name for d in cur.description],
                                "rows": [[_plain(v) for v in r] for r in rows[:MAX_ROWS]], "rowcount": cur.rowcount,
                                **({"cut_at": MAX_ROWS} if len(rows) > MAX_ROWS else {})})
                else:
                    out.append({"columns": [], "rows": [], "rowcount": cur.rowcount})
            conn.commit()
        except psycopg.Error as e:
            conn.rollback()
            raise AppDbError(f"Postgres refused it: {str(e).strip()[:400]}") from None
    return {"results": out}


def vectors(texts: list[str], kind: str) -> dict:
    if not isinstance(texts, list) or not texts or len(texts) > 200:
        raise AppDbError("send between 1 and 200 texts")
    v = embed.embed_batched([str(t) for t in texts], timeout=60, kind="query" if kind == "query" else "document")
    if v is None:
        raise AppDbError("the embedder did not answer; try again")
    return {"vectors": v}


def listing() -> list[dict]:
    with psycopg.connect(store.DSN, autocommit=True) as c:
        return [{"database": d, "size": s} for d, s in c.execute(
            "SELECT datname, pg_size_pretty(pg_database_size(datname)) FROM pg_database WHERE datname LIKE 'app\\_%' ORDER BY 1").fetchall()]
