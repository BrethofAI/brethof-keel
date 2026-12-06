#!/usr/bin/env python3
"""Where every Keel install reports once a day: its installation number (random, made once on that install) and the
date, nothing else. A program of its own on the PUBLIC web server, so that no machine holding our own memory has an
address open to strangers (founder 2026-12-06). It keeps one table, install_ping, in the web server's Postgres (PING_DSN).

    POST /keel/ping   {"install": "<32 hex>", "date": "YYYY-MM-DD"}  ->  {"ok": true}    (public, through the proxy)
    GET  /installs    one line per day: live installs and how many were new            (this machine only: not proxied)

It writes no request line anywhere and never reads the caller's address. A body over 400 bytes is refused unread; a
day takes at most 200,000 rows and the table 2,000,000; rows older than 400 days are deleted."""
import datetime, json, os, re, sqlite3, threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

DSN = os.environ.get("PING_DSN", "")                        # a Postgres on the web server: postgresql://user:pass@host/db
DB = os.environ.get("PING_DB", "/data/ping.sqlite")         # without PING_DSN: one SQLite file (tests)
_ID = re.compile(r"^[0-9a-f]{32}$")
_lock = threading.Lock()
_DDL = "CREATE TABLE IF NOT EXISTS install_ping (install TEXT NOT NULL, day DATE NOT NULL, PRIMARY KEY (install, day))"
_NEW = ("SELECT p.day, count(*), sum(CASE WHEN NOT EXISTS (SELECT 1 FROM install_ping o WHERE o.install = p.install "
        "AND o.day < p.day) THEN 1 ELSE 0 END) FROM install_ping p WHERE p.day > {0} GROUP BY p.day ORDER BY p.day DESC")


def run(sql: str, args: tuple = (), fetch: bool = False):
    """One statement on the store. `?` marks a value in both stores."""
    if DSN:
        import psycopg
        with psycopg.connect(DSN, connect_timeout=10) as c:
            cur = c.execute(sql.replace("?", "%s"), args)
            return cur.fetchall() if fetch else None
    with sqlite3.connect(DB, timeout=10) as c:
        cur = c.execute(sql, args)
        return cur.fetchall() if fetch else None


def receive(b) -> bool:
    if not isinstance(b, dict):
        return False
    iid, day = str(b.get("install") or ""), str(b.get("date") or "")
    try:
        d = datetime.date.fromisoformat(day)
    except ValueError:
        return False
    today = datetime.datetime.now(datetime.timezone.utc).date()
    if not _ID.match(iid) or abs((d - today).days) > 1:
        return False
    with _lock:
        if run("SELECT count(*) FROM install_ping WHERE day = ?", (str(d),), True)[0][0] >= 200000 \
                or run("SELECT count(*) FROM install_ping", (), True)[0][0] >= 2000000:   # a flood must not fill the disk
            return False
        run("INSERT INTO install_ping (install, day) VALUES (?, ?) ON CONFLICT DO NOTHING", (iid, str(d)))
        run("DELETE FROM install_ping WHERE day < ?", (str(today - datetime.timedelta(days=400)),))
    return True


def installs(days: int = 30) -> list:
    since = str(datetime.datetime.now(datetime.timezone.utc).date() - datetime.timedelta(days=days))
    with _lock:
        rows = run(_NEW.format("?"), (since,), True)
    return [{"day": str(d), "live": int(n), "new": int(new)} for d, n, new in rows]


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):                              # no request lines: the caller's address is never written
        pass

    def _send(self, code: int, body: dict):
        raw = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_POST(self):
        if self.path.rstrip("/") not in ("/keel/ping", "/ping"):
            return self._send(404, {"error": "not found"})
        n = self.headers.get("Content-Length") or ""
        if not n.isdigit() or int(n) > 400:
            self.close_connection = True
            return self._send(400, {"ok": False})
        try:
            b = json.loads(self.rfile.read(int(n)) or b"{}")
        except ValueError:
            b = None
        ok = receive(b)
        self._send(200 if ok else 400, {"ok": ok})

    def do_GET(self):
        if self.path.rstrip("/") == "/installs":
            return self._send(200, {"days": installs()})
        if self.path.rstrip("/") == "/health":
            return self._send(200, {"ok": True})
        self._send(404, {"error": "not found"})


if __name__ == "__main__":
    if not DSN:
        os.makedirs(os.path.dirname(DB) or ".", exist_ok=True)
    run(_DDL)
    ThreadingHTTPServer(("0.0.0.0", int(os.environ.get("PING_PORT", "8790"))), H).serve_forever()
