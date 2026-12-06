"""What goes in front of the agent with a prompt: the rules and skills that match it, and the closest
knowledge-base rows. Nothing from the chat history, ever. When nothing is close enough, nothing is returned:
one wrong line does more harm than a missing one (founder 2026-11-28).

The hook sends the prompt and the candidate rules and skills (it reads them from the CLAUDE.md files and the
skills folders). Their vectors are kept by the text's md5, so a rule is embedded once. Every call is written to
prompt_log with the distances, so the cut-offs can be set from real use; they are first guesses until then."""
from __future__ import annotations

import hashlib
import json
import os

from psycopg.types.json import Jsonb

from . import assign, embed, kb, rerank, searchprep, store
from .textsearch import _vec_lit

RULE_MAX = float(os.environ.get("KEEL_RULE_MAX", "0.60"))      # cosine distance; smaller is closer
SKILL_MAX = float(os.environ.get("KEEL_SKILL_MAX", "0.60"))
TABLE_MAX = float(os.environ.get("KEEL_TABLE_MAX", "0.62"))    # prompt against a table's own description
ASSIGNED_MAX = float(os.environ.get("KEEL_ASSIGNED_MAX", "0.66"))
TABLES = 2
RULES, SKILLS = 1, 1            # one rule and one skill a prompt, as the Brain did (founder 2026-11-29)
MEMORY_MAX = float(os.environ.get("KEEL_MEMORY_MAX", "0.58"))  # one of the agent's own memories (title and description)
SHARED_MAX = float(os.environ.get("KEEL_SHARED_MAX", "0.50"))  # a row of the shared memories table (its vector covers the row's labels too)
MEMORIES = 1                    # one memory a prompt, with its whole text (founder 2026-11-30: "where the thing have value")
QUIET_TURNS = int(os.environ.get("KEEL_QUIET_TURNS", "20"))   # the same line is not shown again within this many turns
_DDL = """CREATE TABLE IF NOT EXISTS item_vec (md5 text PRIMARY KEY, embedding halfvec(768) NOT NULL,
                                              seen timestamptz NOT NULL DEFAULT now());
CREATE TABLE IF NOT EXISTS prompt_turn (session_id text PRIMARY KEY, turn int NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS prompt_shown (session_id text NOT NULL, md5 text NOT NULL, turn int NOT NULL,
                                         PRIMARY KEY (session_id, md5));
CREATE TABLE IF NOT EXISTS prompt_log (id bigserial PRIMARY KEY, ts timestamptz NOT NULL DEFAULT now(),
                                       project text, prompt text, picked jsonb, nearest jsonb);"""


class _Dry(Exception):
    pass


# MEASURED 2026-12-02 (40 real exchanges from ten projects, every candidate judged blind by Bonsai): the previous
# reply's topics add mostly wrong items, so they are off by default; the questions help when a question must come
# closer than the prompt itself by QUESTION_MARGIN: helpful items 7 -> 14, prompts helped 4 -> 10, wrong 20 -> 21
# (0.04 to 0.08 all near the same). Searching from every text with the prompt's own cut-offs gave 31 -> 101 wrong.
TOPICS_ON = os.environ.get("KEEL_SEARCH_TOPICS", "0") != "0"
TOPIC_MARGIN = float(os.environ.get("KEEL_TOPIC_MARGIN", "0.10"))
QUESTION_MARGIN = float(os.environ.get("KEEL_QUESTION_MARGIN", "0.06"))


def _q(margins: list[float]) -> str:
    """WITH q(v, a): every search text's vector and what is added to its distances; a candidate's distance is its
    nearest one after that, so a question has to come closer than the prompt to count."""
    return "WITH q(v, a) AS (VALUES " + ", ".join([f"(%s::halfvec, {m:.4f}::float8)" for m in margins]) + ") "


def context(prompt: str, project: str, items: list[dict], session_id: str = "", last_reply: str = "",
            last_user: str = "", dry: bool = False, full: bool = False, variant: str = "") -> dict:
    """dry: a measurement (owner only): nothing is logged, remembered as shown, or cut into pieces."""
    # BY SUBJECT (founder 2026-12-02, the old Brain's B+v3 of 2026-11-17): a long prompt is one point between all its
    # subjects and a short one only points at the previous reply. So the search runs from the prompt, from each topic
    # of the previous reply joined with the prompt's start, and from the search model's questions; a candidate keeps
    # its nearest distance and the cut-offs stay as they were.
    full = full and dry                                            # measuring: every kind of search, every candidate
    prep = (searchprep.prepare(prompt, last_user, last_reply, project, "" if dry else session_id, force_questions=full,
                                variant=variant if dry else "")
            if (searchprep.on() or (full and searchprep.configured())) else {})
    questions = prep.get("questions") or []
    texts = searchprep.queries(prompt, last_reply if (TOPICS_ON or full) else "", questions)
    vecs = embed.embed(texts, timeout=8, kind="query") if texts else None
    if not vecs:
        return {"rules": [], "skills": [], "tables": [], "memories": [], "note": "the embedder did not answer"}
    lits = [_vec_lit(v) for v in vecs]
    n_top = len(texts) - 1 - len(questions)
    margins = [0.0] + [TOPIC_MARGIN] * n_top + [QUESTION_MARGIN] * len(questions)
    qv = vecs[0]
    focus = "\n".join([prompt] + questions)[:4000]                # what the reranker reads the candidates against
    items = [i for i in items if isinstance(i, dict) and i.get("text")][:800]
    for i in items:
        i["md5"] = hashlib.md5(i["text"].encode()).hexdigest()
    dist: dict[str, float] = {}
    with store.connection() as conn:
        cur = conn.cursor()
        store.ensure_ddl(cur, "prompt_tables2", _DDL)
        # ROTATION (founder 2026-11-29, as the Brain does): a line shown to a session is not shown to it again for
        # QUIET_TURNS turns (a turn = one prompt and its reply). Repeated more often, the agent stops reading it.
        turn, quiet = 0, set()
        if session_id:
            cur.execute("INSERT INTO prompt_turn (session_id, turn) VALUES (%s, 1) ON CONFLICT (session_id) DO UPDATE "
                        "SET turn = prompt_turn.turn + 1 RETURNING turn;", [session_id])
            turn = cur.fetchone()[0]
            cur.execute("SELECT md5 FROM prompt_shown WHERE session_id = %s AND turn > %s;", [session_id, turn - QUIET_TURNS])
            quiet = {r[0] for r in cur.fetchall()}
        md5s = list({i["md5"] for i in items})
        cur.execute("SELECT md5 FROM item_vec WHERE md5 = ANY(%s);", [md5s])
        have = {r[0] for r in cur.fetchall()}
        new = {i["md5"]: i["text"] for i in items if i["md5"] not in have}
        if new:
            vecs = embed.embed_batched(list(new.values()), timeout=60, kind="document")
            if vecs:
                for m, v in zip(new, vecs):
                    cur.execute("INSERT INTO item_vec (md5, embedding) VALUES (%s, %s::halfvec) ON CONFLICT DO NOTHING;",
                                [m, _vec_lit(v)])
            else:
                print(f"[prompt] the embedder failed for {len(new)} new rules or skills; matched without them", flush=True)
        if md5s:
            cur.execute(_q(margins) + "SELECT md5, min((embedding <=> q.v) + q.a) FROM item_vec, q WHERE md5 = ANY(%s) GROUP BY md5;",
                        lits + [md5s])
            dist = dict(cur.fetchall())
        conn.commit()
    ranked = sorted((i for i in items if i["md5"] in dist), key=lambda i: dist[i["md5"]])
    pointers, table_near = [], []
    try:
        # BY SUBJECT, NOT BY PROJECT (founder 2026-11-29: knowledge bases are shared and subject-scoped, and a
        # list of bases per project would be a nightmare to keep). Each table says what it holds in its own
        # description; the prompt is matched against those first, and rows are looked for only inside the
        # tables whose subject is close. Searched across every row instead, a brain prompt got marketing's
        # makers and a studio's shot checks.
        cat = kb.catalogue().get("bases") or []
        mine = assign.tables_for(project)                  # None = this project has no assignment yet
        shared = set(assign.common())                      # marked as every project's (the port registry...)
        tabs = [{"name": t["name"], "base": b["base"], "table": t["table"],
                 "assigned": mine is not None or t["name"] in shared,
                 "text": f"{b['base']}: {b.get('description') or ''} | {t['table']}: {t.get('description') or ''}"[:1500]}
                for b in cat for t in b["tables"] if t.get("rows") and (mine is None or t["name"] in mine or t["name"] in shared)]
        with store.connection() as conn:
            cur = conn.cursor()
            for t in tabs:
                t["md5"] = hashlib.md5(t["text"].encode()).hexdigest()
            cur.execute("SELECT md5 FROM item_vec WHERE md5 = ANY(%s);", [[t["md5"] for t in tabs]])
            have = {r[0] for r in cur.fetchall()}
            new = [t for t in tabs if t["md5"] not in have]
            if new:
                vecs = embed.embed_batched([t["text"] for t in new], timeout=60, kind="document") or []
                for t, v in zip(new, vecs):
                    cur.execute("INSERT INTO item_vec (md5, embedding) VALUES (%s, %s::halfvec) ON CONFLICT DO NOTHING;",
                                [t["md5"], _vec_lit(v)])
            cur.execute(_q(margins) + "SELECT md5, min((embedding <=> q.v) + q.a) FROM item_vec, q WHERE md5 = ANY(%s) GROUP BY md5;",
                        lits + [[t["md5"] for t in tabs]])
            td = dict(cur.fetchall())
            conn.commit()
        tabs = sorted((t for t in tabs if t["md5"] in td), key=lambda t: td[t["md5"]])
        table_near = [[t["name"], round(td[t["md5"]], 3)] for t in tabs[:6]]
        # An assigned table has already been judged to be this project's subject, so it only has to be nearer
        # than the loose cut-off; without an assignment the prompt alone must carry the match.
        # POINTERS ONLY (founder 2026-11-29): the agent is told which table covers the subject and searches it
        # itself; rows picked for it were the noisy part.
        for t in [t for t in tabs if t["md5"] not in quiet and
                  td[t["md5"]] <= (ASSIGNED_MAX if mine is not None or t["name"] in shared else TABLE_MAX)][:TABLES]:
            pointers.append({"table": t["name"], "about": t["text"].split(" | ", 1)[1][:300],
                             "distance": round(td[t["md5"]], 3), "md5": t["md5"]})
    except Exception as e:  # noqa: BLE001 - the rules still go out; the fault is said
        print(f"[prompt] knowledge search failed: {type(e).__name__}: {str(e)[:200]}", flush=True)
    # THE GATE IS THE DISTANCE; THE RERANKER ONLY ORDERS (measured 2026-11-29 on 6 prompts: its scores do not
    # separate a match from a non-match on our rows: an unrelated prompt's rows scored 0.75-0.81, real matches
    # 0.80-0.95, while their distances were 0.61-0.85 against 0.46-0.53). So a candidate must be under its
    # distance cut-off to go out at all; among those that are, the reranker's score decides the order.
    good = [i for i in ranked if i["md5"] not in quiet
            and dist[i["md5"]] <= {"rule": RULE_MAX, "memory": MEMORY_MAX}.get(i.get("kind"), SKILL_MAX)][:16]
    rs = rerank.scores(focus, [i["text"] for i in good]) if len(good) > 1 else None   # order only; one needs none
    if rs:
        for i, sc in zip(good, rs):
            i["score"] = round(sc, 3)
        good.sort(key=lambda i: -i["score"])
    rules = [{"where": i.get("where", ""), "text": i["text"], "distance": round(dist[i["md5"]], 3), "score": i.get("score"),
              "md5": i["md5"]} for i in good if i.get("kind") == "rule"][:RULES]
    skills = [{"name": i.get("name", ""), "text": i["text"], "distance": round(dist[i["md5"]], 3), "score": i.get("score"),
               "md5": i["md5"]} for i in good if i.get("kind") == "skill"][:SKILLS]
    # ONE MEMORY, WHOLE (founder 2026-11-30): the agent's own memory for this project when one is close, else a row of
    # the shared memories table. A title alone would leave the agent to decide to open the file, which is the gap.
    memories = [{"name": i.get("name", ""), "text": (i.get("body") or i["text"])[:2000], "from": "this project's memory",
                 "distance": round(dist[i["md5"]], 3), "score": i.get("score"), "md5": i["md5"]}
                for i in good if i.get("kind") == "memory"][:MEMORIES]
    shared_near = []
    try:
        with store.connection() as conn:
            cur = conn.cursor()
            cur.execute("SELECT to_regclass('kb_shared_memories') IS NOT NULL;")
            if cur.fetchone()[0]:
                cur.execute(_q(margins) + "SELECT key, title, memory, why, how_to_apply, min((embedding <=> q.v) + q.a) AS d "
                            "FROM kb_shared_memories, q WHERE embedding IS NOT NULL "
                            "GROUP BY key, title, memory, why, how_to_apply ORDER BY d LIMIT 3;", lits)
                for key, title, mem, why, how, d in cur.fetchall():
                    m5 = hashlib.md5(("shared:" + key).encode()).hexdigest()
                    shared_near.append([key, round(d, 3)])
                    if not memories and d <= SHARED_MAX and m5 not in quiet:
                        body = "\n".join(x for x in (title, mem, ("Why: " + why) if why else "", ("How to apply: " + how) if how else "") if x)
                        memories.append({"name": key, "text": body[:2000], "from": "the shared memories table",
                                         "distance": round(d, 3), "score": None, "md5": m5})
    except Exception as e:  # noqa: BLE001 - the rest still goes out; the fault is said
        print(f"[prompt] shared memories not searched: {type(e).__name__}: {str(e)[:200]}", flush=True)
    if session_id and not dry and (rules or skills or pointers or memories):
        with store.connection() as conn:
            cur = conn.cursor()
            for x in rules + skills + pointers + memories:
                cur.execute("INSERT INTO prompt_shown (session_id, md5, turn) VALUES (%s, %s, %s) ON CONFLICT (session_id, md5) "
                            "DO UPDATE SET turn = EXCLUDED.turn;", [session_id, x["md5"], turn])
            conn.commit()
    try:
        if dry:
            raise _Dry
        with store.connection() as conn:
            conn.cursor().execute(
                "INSERT INTO prompt_log (project, prompt, picked, nearest) VALUES (%s, %s, %s, %s);",
                [project, prompt[:2000], Jsonb({"rules": rules, "skills": skills, "tables": pointers, "memories": memories}),
                 Jsonb({"reranked": bool(rs), "tables": table_near, "shared": shared_near, "queries": len(texts),
                        "questions": questions, "prep_ms": prep.get("waited_ms"), "prep_late": prep.get("late"),
                        "items": [[i.get("kind"), i["text"][:80], round(dist[i["md5"]], 3), i.get("score")] for i in ranked[:8]],
                        })])
            conn.commit()
    except _Dry:
        pass
    except Exception as e:  # noqa: BLE001
        print(f"[prompt] log not written: {type(e).__name__}: {str(e)[:200]}", flush=True)
    out = {"rules": rules, "skills": skills, "tables": pointers, "memories": memories}
    if dry:
        out["questions"] = questions
    if full:
        out["candidates"] = _every_distance(lits, texts, prompt, questions, items, tabs if 'tabs' in dir() else [])
    return out


def _every_distance(lits: list, texts: list, prompt: str, questions: list, items: list, tabs: list) -> list:
    """For measuring: each candidate's nearest distance from the prompt, from the previous reply's topics and from the
    questions, the 12 nearest of each kind (rule, skill, memory, table, shared memory)."""
    n_topics = len(texts) - 1 - len(questions)
    group = ["prompt"] + ["topics"] * n_topics + ["questions"] * len(questions)
    vals = ", ".join(f"({i}, %s::halfvec)" for i in range(len(lits)))
    out = []
    with store.connection() as conn:
        cur = conn.cursor()
        by = {i["md5"]: i for i in items}
        by.update({t["md5"]: dict(t, kind="table") for t in tabs})
        cur.execute(f"WITH q(i, v) AS (VALUES {vals}) SELECT md5, q.i, embedding <=> q.v FROM item_vec, q WHERE md5 = ANY(%s);",
                    lits + [list(by)])
        d: dict = {}
        for m, i, x in cur.fetchall():
            g = d.setdefault(m, {})
            g[group[i]] = min(g.get(group[i], 9), round(x, 4))
        cur.execute("SELECT to_regclass('kb_shared_memories') IS NOT NULL;")
        if cur.fetchone()[0]:
            cur.execute(f"WITH q(i, v) AS (VALUES {vals}) SELECT key, title || ' ' || memory, q.i, embedding <=> q.v "
                        "FROM kb_shared_memories, q WHERE embedding IS NOT NULL;", lits)
            for key, txt, i, x in cur.fetchall():
                m = "shared:" + key
                by.setdefault(m, {"kind": "shared", "name": key, "text": txt})
                g = d.setdefault(m, {})
                g[group[i]] = min(g.get(group[i], 9), round(x, 4))
    for kind in ("rule", "skill", "memory", "table", "shared"):
        cands = [(m, g) for m, g in d.items() if (by.get(m) or {}).get("kind", "skill") == kind]
        cands.sort(key=lambda mg: min(mg[1].values()))
        for m, g in cands[:12]:
            c = by[m]
            out.append({"kind": kind, "name": c.get("name") or c.get("table") or c.get("where") or "",
                        "text": (c.get("body") or c.get("text") or "")[:1500], "assigned": c.get("assigned"), "d": g})
    return out
