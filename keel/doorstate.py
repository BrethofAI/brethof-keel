"""The model door's own small state (which conversation, which block went onto which message): a SQLite file beside
the database. It offers what the Brain hub's store offered the door, so the door's code came across unchanged."""
from __future__ import annotations

import asyncio
import os
import sqlite3
import threading

PATH = os.environ.get("KEEL_DOOR_STATE", "/data/door/door.sqlite")
_conn: sqlite3.Connection | None = None
_lock = threading.Lock()


def connect() -> sqlite3.Connection:
    global _conn
    if _conn is None:
        _conn = sqlite3.connect(PATH, check_same_thread=False, isolation_level=None)
        _conn.execute("PRAGMA journal_mode=WAL;")
    return _conn


def _run(sql: str, args: tuple, mode: str):
    with _lock:
        cur = connect().execute(sql, args)
        return cur.fetchone() if mode == "one" else cur.fetchall() if mode == "all" else cur.rowcount


async def fetchone(sql: str, args: tuple = ()) -> tuple | None:
    return await asyncio.to_thread(_run, sql, args, "one")


async def fetchall(sql: str, args: tuple = ()) -> list:
    return await asyncio.to_thread(_run, sql, args, "all")


async def execute(sql: str, args: tuple = ()) -> int:
    return await asyncio.to_thread(_run, sql, args, "n")
