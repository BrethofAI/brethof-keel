"""Keel's one database. One Postgres, one pool; the copied modules (archive, kb, textsearch) call this the same
way they called the Brain's store, so their hard-won fixes came across unchanged.
ensure_ddl, ddl_applied and savepoint are the Brain's (core/store.py), with the tenant taken out."""
from __future__ import annotations

import contextlib
import os
import re
import threading

from psycopg_pool import ConnectionPool

DSN = os.environ.get("KEEL_DSN", "host=127.0.0.1 port=5432 dbname=keel user=keel")
_pool: ConnectionPool | None = None
_lock = threading.Lock()
_ddl_ensured: set = set()


class NoTenantBound(RuntimeError):
    """Kept only because copied code names it; Keel has one memory and never raises it."""


def current_tenant() -> str:
    return "keel"


def pool() -> ConnectionPool:
    global _pool
    with _lock:
        if _pool is None:
            _pool = ConnectionPool(DSN, min_size=1, max_size=int(os.environ.get("KEEL_POOL", "12")),
                                   kwargs={"autocommit": False}, open=True, timeout=5)   # a dead database is said in 5 s
        return _pool


@contextlib.contextmanager
def connection():
    """A connection whose transaction is rolled back if the caller did not commit."""
    with pool().connection() as conn:
        yield conn


def ensure_ddl(cur, key: str, ddl: str) -> None:
    """Run idempotent DDL at most once, and never when the catalog shows it already stands (no lock taken)."""
    if key in _ddl_ensured:
        return
    if ddl_applied(cur, ddl):
        _ddl_ensured.add(key)
        return
    cur.execute("SELECT pg_advisory_xact_lock(hashtext(%s));", ["ddl:" + key])
    cur.execute(ddl)




_DDL_COMMENT = re.compile(r"--[^\n]*")
_DDL_TABLE = re.compile(r"^CREATE\s+TABLE\s+IF\s+NOT\s+EXISTS\s+([\w.]+)", re.I)
_DDL_INDEX = re.compile(r"^CREATE\s+(?:UNIQUE\s+)?INDEX\s+IF\s+NOT\s+EXISTS\s+([\w.]+)", re.I)
_DDL_COLUMN = re.compile(r"^ALTER\s+TABLE\s+([\w.]+)\s+ADD\s+COLUMN\s+IF\s+NOT\s+EXISTS\s+([\w.]+)", re.I)
_DDL_SIDE = re.compile(r"^(UPDATE|INSERT|DELETE)\b", re.I)


@contextlib.contextmanager
def savepoint(cur, name: str = "sp"):
    """A swallowed error must not abort the transaction (2026-09-10): a lane
    that catches an exception and carries on leaves Postgres in
    'current transaction is aborted' and every later statement fails. Wrap
    the risky statements: on error the savepoint is rolled back and the
    transaction continues; the caller still decides what to do."""
    cur.execute(f"SAVEPOINT {name};")
    try:
        yield
    except Exception:
        try:
            cur.execute(f"ROLLBACK TO SAVEPOINT {name};")
        except Exception:                                    # noqa: BLE001
            pass
        raise
    else:
        try:
            cur.execute(f"RELEASE SAVEPOINT {name};")
        except Exception:                                    # noqa: BLE001
            pass



def ddl_statements(ddl: str) -> list[str]:
    """The statements of a DDL string, comments stripped, blanks dropped."""
    text = _DDL_COMMENT.sub("", ddl)
    return [" ".join(st.split()) for st in text.split(";") if st.strip()]


def ddl_applied(cur, ddl: str) -> bool:
    """True when every table, column and index the DDL names already exists
    — read from the catalog, no lock taken. A statement of any other shape
    (a function, a type, a plain CREATE) makes the answer False, so the DDL
    runs as before; an UPDATE/INSERT/DELETE inside a DDL is a one-time
    side effect of the structure and is skipped once the structure stands."""
    for st in ddl_statements(ddl):
        m = _DDL_TABLE.match(st)
        if m:
            cur.execute("SELECT to_regclass(%s) IS NOT NULL;", [m.group(1)])
            if not cur.fetchone()[0]:
                return False
            continue
        m = _DDL_INDEX.match(st)
        if m:
            cur.execute("SELECT to_regclass(%s) IS NOT NULL;", [m.group(1)])
            if not cur.fetchone()[0]:
                return False
            continue
        m = _DDL_COLUMN.match(st)
        if m:
            table, col = m.group(1).split(".")[-1], m.group(2)
            cur.execute("SELECT 1 FROM information_schema.columns WHERE table_name = %s "
                        "AND column_name = %s AND table_schema = current_schema();", [table, col])
            if not cur.fetchone():
                return False
            continue
        if _DDL_SIDE.match(st):
            continue
        return False
    return True

