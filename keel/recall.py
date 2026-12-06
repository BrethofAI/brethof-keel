"""Recall: search the chat archive, by meaning and by keyword, fused. The archive is only ever reached this way:
an agent asks. Nothing from it is put in front of an agent unasked (founder 2026-11-28).
Knowledge bases are searched by kb.search; `everything` runs both."""
from __future__ import annotations

import json

from . import embed, kb, rerank, store
from .textsearch import _idf_fts, _vec_lit, fts_keywords

RRF_K = 60


def chat(query: str, project: str = "", top_k: int = 8, since: str = "", until: str = "",
         session_id: str = "", around: int = 1, cap: int = 1500, use_pieces: bool = True) -> dict:
    """The best-matching turns, each with `around` turns before and after it from the same session."""
    q = (query or "").strip()
    if not q:
        return {"hits": [], "note": "empty query"}
    where, args = "AND NOT embed_skip", []
    for col, op, v in (("project", "=", project), ("session_id", "=", session_id), ("ts", ">=", since), ("ts", "<", until)):
        if v:
            where += f" AND {col} {op} %s"
            args.append(v)
    qv = embed.embed_one(q, kind="query", timeout=20)
    note = "" if qv else "the embedder did not answer: keyword search only"
    per = max(top_k * 4, 30)
    score: dict[int, float] = {}
    with store.connection() as conn:
        cur = conn.cursor()
        if qv:
            lit = _vec_lit(qv)
            cur.execute(f"SELECT id FROM chat WHERE embedding IS NOT NULL {where} ORDER BY embedding <=> %s::halfvec "
                        f"LIMIT %s;", args + [lit, per])
            ids = [r[0] for r in cur.fetchall()]
            cur.execute(f"SELECT c.chat_id FROM chat_chunk c JOIN chat ON chat.id = c.chat_id WHERE true {where} "
                        f"ORDER BY c.embedding <=> %s::halfvec LIMIT %s;", args + [lit, per // 3])
            ids += [r[0] for r in cur.fetchall() if r[0] not in ids]
            # SUBJECT PIECES (founder 2026-12-02): an exchange cut by subject finds its turn better than the whole turn;
            # a piece leads to the turn it came from (the agent's reply when known), and the turn's own text is shown.
            cur.execute("SELECT to_regclass('chat_piece') IS NOT NULL;")
            if cur.fetchone()[0] and use_pieces:
                pw = where.replace("AND NOT embed_skip", "AND NOT chat.embed_skip").replace(" project ", " chat.project ") \
                          .replace(" session_id ", " chat.session_id ").replace(" ts ", " chat.ts ")
                cur.execute(f"SELECT chat.id FROM chat_piece p JOIN chat ON chat.session_id = p.session_id AND "
                            f"chat.turn_index = coalesce(p.turn_hi, p.turn_lo) WHERE p.embedding IS NOT NULL {pw} "
                            f"ORDER BY p.embedding <=> %s::halfvec LIMIT %s;", args + [lit, per])
                pids = list(dict.fromkeys(r[0] for r in cur.fetchall()))
                for r, i in enumerate(pids):                    # its own ranked list, fused like the others
                    score[i] = score.get(i, 0) + 1 / (RRF_K + r + 1)
            for r, i in enumerate(ids):
                score[i] = score.get(i, 0) + 1 / (RRF_K + r + 1)
        kws = fts_keywords(q)
        if kws:
            rows, _ = _idf_fts(cur, "chat", kws, where, args, per, "id")
            for r, row in enumerate(rows):
                score[row[0]] = score.get(row[0], 0) + 1 / (RRF_K + r + 1)
        top = sorted(score, key=lambda i: -score[i])[:max(top_k, 30)]
        if top:                                            # the reranker reads the 30 best with the question
            cur.execute("SELECT id, left(text, 4000) FROM chat WHERE id = ANY(%s);", [top])
            txt = dict(cur.fetchall())
            rs = rerank.scores(q, [txt[i] for i in top])
            if rs:
                score = dict(zip(top, rs))
                top = sorted(top, key=lambda i: -score[i])
                note = (note + "; " if note else "") + "ordered by the reranker"
        top = top[:top_k]
        hits = []
        for i in top:
            cur.execute("SELECT project, session_id, turn_index, ts FROM chat WHERE id = %s;", [i])
            p, s, t, ts = cur.fetchone()
            cur.execute("SELECT turn_index, role, text FROM chat WHERE session_id = %s AND turn_index BETWEEN %s AND %s "
                        "AND NOT embed_skip ORDER BY turn_index;", [s, t - around, t + around])
            hits.append({"project": p, "session_id": s, "turn": t, "said": ts.isoformat(timespec="minutes"),
                         "score": round(score[i], 4),
                         "turns": [{"turn": n, "role": r, "text": x if len(x) <= cap else x[:cap] + " …[cut]",
                                    "match": n == t} for n, r, x in cur.fetchall()]})
    return {"hits": hits, **({"note": note} if note else {})}


def everything(query: str, project: str = "", top_k: int = 8) -> dict:
    out = {"chat": chat(query, project=project, top_k=top_k)}
    try:
        k = kb.search(query, top_k=max(top_k, 20))
        hits = k.get("hits") or []
        rs = rerank.scores(query, [json.dumps({a: b for a, b in h.items() if not a.startswith("_")}, ensure_ascii=False,
                                              default=str)[:4000] for h in hits])
        if rs:
            for h, sc in zip(hits, rs):
                h["_score"] = round(sc, 3)
            hits.sort(key=lambda h: -h["_score"])
        k["hits"] = hits[:top_k]
        out["knowledge"] = k
    except Exception as e:  # noqa: BLE001 - one half failing must not hide the other; the fault is in the answer
        out["knowledge"] = {"error": f"{type(e).__name__}: {str(e)[:200]}"}
    return out
