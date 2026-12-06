"""Which knowledge-base tables are searched AUTOMATICALLY for which project (founder 2026-11-29).

Knowledge bases are shared and belong to subjects; there will be many, and nobody keeps a list by hand. A model
reads every table's name and description and one project's description, and names the tables whose subject that
project works on. Only those are searched with the project's prompts. An agent that searches by itself (kb_search)
reaches every table, always.

- The model sees descriptions only, never rows.
- Every name it returns is checked against the real catalogue; an unknown name is dropped and said.
- A row set by hand (set_by = 'hand', use true or false) is never changed by a run.
- A table marked for EVERY project (project = '*', set by hand; founder 2026-11-29) is searched for all of them:
  the port registry, the model register. The model is not asked about those.
- No model, or no answer: the last assignment stays."""
from __future__ import annotations

import json

from . import kb, model, store

_DDL = """CREATE TABLE IF NOT EXISTS project_knowledge (
    project text NOT NULL, tbl text NOT NULL, use boolean NOT NULL DEFAULT true, why text NOT NULL DEFAULT '',
    set_by text NOT NULL DEFAULT 'model', updated_at timestamptz NOT NULL DEFAULT now(), PRIMARY KEY (project, tbl));"""

SYSTEM = """I decide which of my team's knowledge-base tables should be searched automatically while an agent works \
on ONE project. I get the project's description and every table's name and description.

I pick a table only when its subject is something this project itself works on or runs on, so that its rows would \
often be the answer to a question asked inside this project. A table that belongs to another project's work is not \
picked, even when a word overlaps. Shared tables about the machines, ports and models are picked only when this \
project builds, runs or measures those things. When I am not sure, I do not pick it: the agent can still search any \
table itself.

JSON only: {"tables": [{"name": "<the table's full name, exactly as given>", "why": "<one short sentence>"}]}
An empty list is a good answer for a project that has no table of its own subject."""


def catalogue() -> list[dict]:
    return [{"name": t["name"], "text": f"{b['base']}: {b.get('description') or ''} | {t['table']}: {t.get('description') or ''}"}
            for b in (kb.catalogue().get("bases") or []) for t in b["tables"]]


def tables_for(project: str) -> list[str] | None:
    """The tables searched automatically for a project; None when it has no assignment at all yet."""
    with store.connection() as conn:
        cur = conn.cursor()
        store.ensure_ddl(cur, "project_knowledge", _DDL)
        cur.execute("SELECT tbl, use FROM project_knowledge WHERE project = %s;", [project])
        rows = cur.fetchall()
        conn.commit()
    return None if not rows else [t for t, use in rows if use]


EVERYONE = "*"


def common() -> list[str]:
    """The tables marked as belonging to every project."""
    with store.connection() as conn:
        cur = conn.cursor()
        store.ensure_ddl(cur, "project_knowledge", _DDL)
        cur.execute("SELECT tbl FROM project_knowledge WHERE project = %s AND use;", [EVERYONE])
        rows = [r[0] for r in cur.fetchall()]
        conn.commit()
    return rows


def overview() -> dict:
    """table -> the projects it is searched for automatically ('*' = every project)."""
    with store.connection() as conn:
        cur = conn.cursor()
        store.ensure_ddl(cur, "project_knowledge", _DDL)
        cur.execute("SELECT tbl, project FROM project_knowledge WHERE use AND tbl <> '' ORDER BY tbl, project;")
        out: dict = {}
        for t, p in cur.fetchall():
            out.setdefault(t, []).append(p)
        conn.commit()
    return out


def set_by_hand(project: str, tbl: str, use: bool, why: str = "") -> None:
    with store.connection() as conn:
        cur = conn.cursor()
        store.ensure_ddl(cur, "project_knowledge", _DDL)
        cur.execute("INSERT INTO project_knowledge (project, tbl, use, why, set_by) VALUES (%s, %s, %s, %s, 'hand') "
                    "ON CONFLICT (project, tbl) DO UPDATE SET use = EXCLUDED.use, why = EXCLUDED.why, set_by = 'hand', "
                    "updated_at = now();", [project, tbl, use, why])
        conn.commit()


def run(project: str = "") -> dict:
    """Assign for one project, or for every project that has a description. Returns what happened per project."""
    shared = set(common())
    cat = [c for c in catalogue() if c["name"] not in shared]      # already everyone's: nothing to decide
    names = {c["name"] for c in cat}
    listing = "\\n".join(f"- {c['name']}: {c['text']}" for c in cat)
    with store.connection() as conn:
        cur = conn.cursor()
        store.ensure_ddl(cur, "project_knowledge", _DDL)
        cur.execute("SELECT name, description FROM project WHERE btrim(description) <> ''" + (" AND name = %s" if project else "")
                    + " ORDER BY name;", [project] if project else [])
        projects = cur.fetchall()
        conn.commit()
    out = {}
    for name, desc in projects:
        # ten minutes: a local model shared with other work can be slow to start (studio 2026-12-05: Qwen 4 answered in
        # 25 to 80 seconds with a free slot and not within 180 when its four slots were taken); the job is seldom and waits
        ans = model.ask_json(SYSTEM, f"THE PROJECT: {name}\\n{desc}\\n\\nTHE TABLES:\\n{listing}", timeout=600)
        if ans is None or not isinstance(ans.get("tables"), list):
            out[name] = "no answer from the model; the last assignment stays"
            continue
        picked, unknown = {}, []
        for t in ans["tables"]:
            n = (t.get("name") or "").strip() if isinstance(t, dict) else ""
            (picked.__setitem__(n, str(t.get("why") or "")[:300]) if n in names else unknown.append(n))
        if unknown:
            print(f"[assign] {name}: the model named tables that do not exist, dropped: {unknown}", flush=True)
        with store.connection() as conn:
            cur = conn.cursor()
            cur.execute("DELETE FROM project_knowledge WHERE project = %s AND set_by = 'model';", [name])
            cur.execute("SELECT tbl FROM project_knowledge WHERE project = %s;", [name])       # the hand-set rows
            hand = {r[0] for r in cur.fetchall()}
            for n, why in picked.items():
                if n not in hand:
                    cur.execute("INSERT INTO project_knowledge (project, tbl, use, why) VALUES (%s, %s, true, %s);", [name, n, why])
            if not picked and not hand:        # "none" is an answer too: remembered, so the fallback does not guess
                cur.execute("INSERT INTO project_knowledge (project, tbl, use, why) VALUES (%s, '', false, 'no table of this project''s subject');", [name])
            conn.commit()
        out[name] = {"tables": sorted(picked), "dropped": unknown, "tokens": ans.get("_tokens", 0)}
    return out
