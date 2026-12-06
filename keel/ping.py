"""The daily ping (founder 2026-12-02): once a day Keel tells Brethof that it is running. It sends two things and
nothing else: its installation number (random, made once on this install, tied to nothing) and the date. The owner
switches it off on the settings page, tab Rules ("daily_ping"); the sheet says the same.

The receiving end is Keel itself with KEEL_PING_RECEIVER=1 (only our own server runs it that way): POST /ping keeps
one row per installation and day, and /admin/installs counts the live installs per day."""
from __future__ import annotations

import datetime
import json
import os
import re
import secrets
import threading
import time
import urllib.request

from . import rules, store

URL = os.environ.get("KEEL_PING_URL") or "https://brethof.ai/keel/ping"
RECEIVER = (os.environ.get("KEEL_PING_RECEIVER") or "").strip() not in ("", "0")
_DDL = """CREATE TABLE IF NOT EXISTS keel_install (one boolean PRIMARY KEY DEFAULT true CHECK (one), id text NOT NULL,
                                                 made timestamptz NOT NULL DEFAULT now(), last_day date);
CREATE TABLE IF NOT EXISTS install_ping (install text NOT NULL, day date NOT NULL, at timestamptz NOT NULL DEFAULT now(),
                                         PRIMARY KEY (install, day));"""
_ID = re.compile(r"^[0-9a-f]{32}$")
_started = False


def _install(cur) -> tuple[str, datetime.date | None]:
    store.ensure_ddl(cur, "keel_ping1", _DDL)
    cur.execute("INSERT INTO keel_install (id) VALUES (%s) ON CONFLICT DO NOTHING;", [secrets.token_hex(16)])
    cur.execute("SELECT id, last_day FROM keel_install;")
    return cur.fetchone()


def send(force: bool = False) -> dict:
    """Send today's ping if it is switched on and has not gone yet. Says what happened; never raises."""
    try:
        if not rules.get("daily_ping"):
            return {"sent": False, "why": "the daily ping is switched off"}
        today = datetime.datetime.now(datetime.timezone.utc).date()
        with store.connection() as conn:
            cur = conn.cursor()
            iid, last = _install(cur)
            conn.commit()
        if last == today and not force:
            return {"sent": False, "why": "today's ping has gone already", "install": iid}
        body = {"install": iid, "date": today.isoformat()}
        req = urllib.request.Request(URL, json.dumps(body).encode(), {"Content-Type": "application/json", "User-Agent": "keel"})
        with urllib.request.urlopen(req, timeout=20) as r:
            # only the receiver's own answer counts: a sign-in page or a proxy's page also comes back as 200
            # (2026-12-06: our address answered a redirect to a sign-in page and the ping was taken as sent)
            try:
                ok = r.status == 200 and json.loads(r.read(2000) or b"{}").get("ok") is True
            except ValueError:
                ok = False
        if ok:
            with store.connection() as conn:
                conn.cursor().execute("UPDATE keel_install SET last_day = %s;", [today])
                conn.commit()
        return {"sent": ok, "what": body, "to": URL} if ok else {"sent": False, "why": "the address did not answer as Keel's receiver", "to": URL}
    except Exception as e:  # noqa: BLE001 - no network, our server down: Keel works the same, and tries again in an hour
        return {"sent": False, "why": f"{type(e).__name__}: {str(e)[:160]}", "to": URL}


def receive(b: dict) -> bool:
    """One row per installation and day. Anything that is not exactly a number of ours and a date near today is dropped."""
    iid, day = str(b.get("install") or ""), str(b.get("date") or "")
    try:
        d = datetime.date.fromisoformat(day)
    except ValueError:
        return False
    if not _ID.match(iid) or abs((d - datetime.datetime.now(datetime.timezone.utc).date()).days) > 1:
        return False
    with store.connection() as conn:
        cur = conn.cursor()
        store.ensure_ddl(cur, "keel_ping1", _DDL)
        cur.execute("SELECT count(*) FROM install_ping WHERE day = %s;", [d])
        if cur.fetchone()[0] >= 200000:                 # a flood must not fill the disk
            return False
        cur.execute("INSERT INTO install_ping (install, day) VALUES (%s, %s) ON CONFLICT DO NOTHING;", [iid, d])
        conn.commit()
    return True


def installs(days: int = 30) -> list[dict]:
    with store.connection() as conn:
        cur = conn.cursor()
        store.ensure_ddl(cur, "keel_ping1", _DDL)
        cur.execute("""SELECT p.day, count(*), count(*) FILTER (WHERE NOT EXISTS
                              (SELECT 1 FROM install_ping o WHERE o.install = p.install AND o.day < p.day))
                       FROM install_ping p WHERE p.day > current_date - %s GROUP BY p.day ORDER BY p.day DESC;""", [days])
        return [{"day": str(d), "live": n, "new": new} for d, n, new in cur.fetchall()]


def purge() -> None:
    """The receiver keeps a ping for 400 days (enough to compare a month with the same month a year before)."""
    try:
        with store.connection() as conn:
            cur = conn.cursor()
            store.ensure_ddl(cur, "keel_ping1", _DDL)
            cur.execute("DELETE FROM install_ping WHERE day < current_date - 400;")
            conn.commit()
    except Exception as e:
        print(f"[ping] purge: {e}", flush=True)


def _loop() -> None:
    time.sleep(90)                                      # after a start: the database and the network first
    while True:
        if RECEIVER:
            purge()
        r = send()
        if r.get("sent") or (r.get("why") and "already" not in r["why"] and "switched off" not in r["why"]):
            print(f"[ping] {r}", flush=True)
        time.sleep(3600)


def start() -> None:
    global _started
    if not _started:
        _started = True
        threading.Thread(target=_loop, name="keel-ping", daemon=True).start()
