"""The project documents shown on the settings page, tab Projects (founder 2026-12-03): each project folder's .keel
documents, rules files and the agent's memory files, and the global rules file, as the hooks on this machine sent
them (keel/hook.py send_docs). Keel cannot read the folders itself; it shows the last copy it was sent."""
from __future__ import annotations

from . import store

_DDL = """CREATE TABLE IF NOT EXISTS project_doc (folder text NOT NULL, path text NOT NULL, name text NOT NULL,
    project text NOT NULL DEFAULT '', kind text NOT NULL, text text NOT NULL, updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (folder, path));"""


def put(folder: str, name: str, project: str, docs: list, present: list, app: str = "") -> dict:
    """`app` names the sender when it is not Claude Code's hook (keel/appsync.py: hermes, grok, pi, dsh). Its own
    files carry its name before a colon (hermes:SOUL.md), and a sender removes only what is its own to remove: an
    app its own files and the shared ones (.keel documents, AGENTS.md), Claude Code's hook everything without a colon."""
    with store.connection() as conn:
        cur = conn.cursor()
        store.ensure_ddl(cur, "project_doc", _DDL)
        for d in docs:
            if not isinstance(d, dict) or not d.get("path"):
                continue
            cur.execute("INSERT INTO project_doc (folder, path, name, project, kind, text) VALUES (%s,%s,%s,%s,%s,%s) "
                        "ON CONFLICT (folder, path) DO UPDATE SET name = EXCLUDED.name, project = EXCLUDED.project, "
                        "kind = EXCLUDED.kind, text = EXCLUDED.text, updated_at = now();",
                        [folder, str(d["path"])[:500], name[:200], project[:200], str(d.get("kind") or "")[:40],
                         str(d.get("text") or "")])
        if app:
            cur.execute("DELETE FROM project_doc WHERE folder = %s AND NOT (path = ANY(%s)) AND "
                        "(path LIKE %s OR path LIKE '.keel/%%' OR path = 'AGENTS.md');",
                        [folder, list(present or []), app.replace("%", "") + ":%"])
        else:
            cur.execute("DELETE FROM project_doc WHERE folder = %s AND NOT (path = ANY(%s)) AND path NOT LIKE '%%:%%';",
                        [folder, list(present or [])])
        gone = cur.rowcount
        conn.commit()
    return {"stored": len(docs), "removed": gone}


def listing() -> list[dict]:
    with store.connection() as conn:
        cur = conn.cursor()
        store.ensure_ddl(cur, "project_doc", _DDL)
        cur.execute("SELECT folder, max(name), max(project), max(updated_at), "
                    "max(CASE WHEN path = '.keel/description.md' THEN text END), "
                    "count(*) FILTER (WHERE kind = 'memory') FROM project_doc GROUP BY folder ORDER BY max(name);")
        rows = cur.fetchall()
        conn.commit()
    def line(t):                                           # the one line, without a heading above it
        return next((x.strip() for x in (t or "").splitlines() if x.strip() and not x.lstrip().startswith("#")), "")
    return [{"folder": f, "name": n, "project": p, "updated": u.isoformat(timespec="minutes") if u else "",
             "description": line(d), "memories": m} for f, n, p, u, d, m in rows]


def docs(folder: str) -> list[dict]:
    with store.connection() as conn:
        cur = conn.cursor()
        store.ensure_ddl(cur, "project_doc", _DDL)
        cur.execute("SELECT path, kind, text, updated_at FROM project_doc WHERE folder = %s ORDER BY kind, path;", [folder])
        rows = cur.fetchall()
        conn.commit()
    return [{"path": p, "kind": k, "text": t, "updated": u.isoformat(timespec="minutes")} for p, k, t, u in rows]


def shared_memories() -> list[dict]:
    with store.connection() as conn:
        cur = conn.cursor()
        cur.execute("SELECT to_regclass('kb_shared_memories') IS NOT NULL;")
        if not cur.fetchone()[0]:
            return []
        cur.execute("SELECT column_name FROM information_schema.columns WHERE table_name = 'kb_shared_memories';")
        have = {r[0] for r in cur.fetchall()}
        cols = [c for c in ("key", "title", "memory", "why", "how_to_apply", "kind", "from_project") if c in have]
        cur.execute("SELECT " + ", ".join(cols) + " FROM kb_shared_memories ORDER BY key;")
        rows = [dict(zip(cols, r)) for r in cur.fetchall()]
        conn.commit()
    return rows
