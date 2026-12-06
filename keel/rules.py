"""Keel's own rules, kept in Keel's database and changed only with the owner key: on the settings page, or over MCP
by the owner (founder 2026-12-01: "It should work from admin webpage... the ones who don't want to give agent access
through MCP to set permissions, they can turn it off"). The server's configuration decides nothing here; an old
environment value (KEEL_MCP_KEY_ACCESS, KEEL_MCP_APP_KEYS) only seeds a rule the first time Keel meets it.

  agents_set_access   an agent connection may change a knowledge key's access over MCP (key_access)
  agents_manage_keys  an agent connection may remove connections and make app-database keys over MCP
  daily_ping          once a day Keel sends Brethof its installation number and the date (keel/ping.py)
"""
from __future__ import annotations

import os
import time

from psycopg.types.json import Jsonb

from . import store

_DDL = """CREATE TABLE IF NOT EXISTS keel_rule (name text PRIMARY KEY, value jsonb NOT NULL,
                                              changed_at timestamptz NOT NULL DEFAULT now());"""
RULES = {
    "agents_set_access": ("KEEL_MCP_KEY_ACCESS", "Agents may set what a key reaches (key_access over MCP)"),
    "agents_manage_keys": ("KEEL_MCP_APP_KEYS", "Agents may remove keys and make keys for application databases over MCP"),
    "daily_ping": ("KEEL_PING", "Once a day Keel tells Brethof that it is running. It sends its installation number (random, made once on this install) and the date, and nothing else"),
}
_cache: dict[str, tuple[float, bool]] = {}


# A rule Keel meets for the first time (a fresh database, or one restored from a dump made before the rule existed)
# starts from the environment if it says something, else from this default. Closed where a mistake would cut
# something off: agents removing keys or re-keying an app database stays off until the owner turns it on (Estate
# 2026-12-01). Agents setting access is on: the founder's decision of 2026-12-01.
DEFAULTS = {"agents_set_access": True, "agents_manage_keys": False, "daily_ping": True}


def _seed(name: str) -> bool:
    env = os.environ.get(RULES[name][0])
    if env is not None and env.strip() != "":
        return env.strip() != "0"
    return DEFAULTS[name]


def get(name: str) -> bool:
    hit = _cache.get(name)
    if hit and time.time() - hit[0] < 5:
        return hit[1]
    with store.connection() as conn:
        cur = conn.cursor()
        store.ensure_ddl(cur, "keel_rule", _DDL)
        cur.execute("SELECT value FROM keel_rule WHERE name = %s;", [name])
        r = cur.fetchone()
        if r is None:
            value = _seed(name)
            cur.execute("INSERT INTO keel_rule (name, value) VALUES (%s, %s) ON CONFLICT DO NOTHING;", [name, Jsonb(value)])
            conn.commit()
        else:
            value = bool(r[0])
    _cache[name] = (time.time(), value)
    return value


def set_rule(name: str, value) -> dict:
    if not isinstance(value, bool):                     # {"value": "false"} must not turn a rule ON
        raise ValueError("value is true or false (a JSON boolean, not text)")
    if name not in RULES:
        raise ValueError(f"there is no rule called {name}; the rules are: {', '.join(RULES)}")
    with store.connection() as conn:
        cur = conn.cursor()
        store.ensure_ddl(cur, "keel_rule", _DDL)
        cur.execute("INSERT INTO keel_rule (name, value) VALUES (%s, %s) ON CONFLICT (name) DO UPDATE "
                    "SET value = EXCLUDED.value, changed_at = now();", [name, Jsonb(value)])
        conn.commit()
    _cache.pop(name, None)
    return {"name": name, "value": value}


def listing() -> list[dict]:
    return [{"name": n, "value": get(n), "about": about} for n, (_, about) in RULES.items()]
