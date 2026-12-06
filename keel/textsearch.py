"""Hybrid recall on Postgres — a DELIBERATELY FAITHFUL port of v1's fusion.

This file exists to answer one question and no other: **does the engine change
cost recall quality?** So every ranking knob below is copied verbatim from
`mindcore/recall.py` — RRF k, stream weights, the distance cap and proximity
ramp, type weights, the recency half-life, the confidence floor, graph
expansion. Nothing is "improved". If the numbers move, the engine moved them,
not a tuning change, and that is the only way the comparison means anything.

THE THREE PLACES PARITY IS IMPERFECT — stated up front, because a comparison
whose caveats surface later is worthless:

1. **FTS scoring maths differs.** v1 sums SurrealDB BM25 `search::score` over up
   to 6 OR'd keywords; here it is one `ts_rank_cd` over the same keywords as an
   OR'd tsquery. RRF consumes *rank*, not score, so only the ordering matters —
   but the orderings are not guaranteed identical.
2. **`simple` vs SurrealDB's analyzer.** Both are unstemmed; the stopword and
   token-splitting rules are not identical.
3. **halfvec is f16.** Vectors were f64 in v1, so distances differ in about the
   4th decimal. Ranking impact should be nil; it is not provably zero.

Everything else — corpus, embeddings, queries — is byte-identical by
construction (v1's own vectors were copied verbatim by the export).
"""
from __future__ import annotations

import math
import re
import time

from . import store
from datetime import datetime, timezone

# ── ranking knobs. Copied from mindcore/recall.py; retuned ONCE from the
# 100-query measured session of 2026-08-31 (retrieval_tuning_session record):
# the floor was cutting only CORRECT vector-only answers (junk scored 62-78,
# far above any floor), so it is 0 — ranking and top_k are the gate now.
_RRF_K = 60
_RECENCY_HALF_LIFE_DAYS = 180.0
_TYPE_WEIGHTS = {
    "feedback": 1.2, "decision": 1.2, "architecture": 1.15,
    "gotcha": 1.1, "runbook": 1.1, "bug": 1.05, "commit": 0.6,
}
_STREAM_WEIGHTS = {"cur_vec": 1.0, "cur_fts": 1.0, "chat_vec": 0.7, "chat_fts": 0.7,
                   "pb_fts": 0.9}
# THE PLAYBOOKS ARE THE WIKI (founder 2026-09-09) — and until 2026-09-10 recall
# could not see them: "which box hosts the hub and how is it deployed" has
# its whole answer in the atlas plate and recall returned state records.
# Keyword lane over name, annotation and content, a few hits; no vectors
# yet (playbooks are not embedded).
_PLAYBOOK_HITS = 3
# A playbook that matches by keyword is scored on its own floor, like a
# graph-linked record: through the fused RRF a one-stream hit ranked 24th
# behind records two streams agreed on (measured 2026-09-10: the atlas plate
# brain-map-hub sat at rank 24 for "which box hosts the hub and how is it
# deployed"). The floor is below a strong record and above the tail.
# 2026-09-10, measured on 30 real prompts after the fence: playbooks still took
# 34 of 46 slots while records took 12 — at 45 a matching playbook outranked
# every record that scored between the bar and 45 ("the canary value" record
# at 42 lost to a playbook at 45). The floor went to 36, one above the bar.
# 2026-09-12, measured on 15 prompts that have NO answer in the memory (a
# cat, a wine stain, the tides): five of them were handed a playbook at 36 —
# a keyword-only match on a 75 KB plate, over the bar, filling a slot that
# should have stayed empty (the founder: "bloated with playbooks"). The floor
# now sits ONE UNDER the bar: a playbook never takes a prompt slot on its
# keywords alone — it stays in the recall tool's results, right under the
# records — and on the 56-question set the numbers did not move at all.
_PLAYBOOK_FLOOR = 34.0
_CONFIDENCE_FLOOR = 0.0
_BOOST_GATE = 8.0
# THE VECTOR ARM'S CONFIDENCE IS RELATIVE TO THE QUERY'S OWN BEST HIT
# (2026-09-12). The July spike set an absolute scale (strong at 0.40, noise
# past 0.62) on a query set that has since rotted; measured on 56 fresh
# paraphrased questions over 5,074 records the right answer sits at a
# median distance of 0.51 (p75 0.58, max 0.63) and the best WRONG answer
# at 0.55 — the two overlap, so no absolute threshold separates them, and
# the old scale scored a rank-one hit at 0.58 as 9 of 100: under every
# playbook (36) and every graph-expanded row (18). Eleven of the twelve
# answers the fusion lost were exactly those. What does separate right
# from wrong is the gap: when the target is first, the runner-up is a
# median 0.08 behind. So the best hit is worth 1, a hit _VEC_SPREAD behind
# it is worth nothing, and only the best hit's own distance carries an
# absolute term — softly, from _VEC_SOFT down to the cap.
_VEC_DIST_CAP = 0.72
_VEC_SPREAD = 0.15
_VEC_SOFT = 0.62
_GRAPH_WEIGHT = 0.6
_GRAPH_SEEDS = 3
_GRAPH_FLOOR = 18.0

_STOPWORDS = frozenset("""
a an and any are as at be been being but by can could did do does else for
from get had has have how i if in into is it its just like may might my new
no not now of on one or our over please shall should so some than that the
their them then there these they this those to too under use very was we
were what when where which who why will with would yes you your
jak czy co gdzie kiedy dlaczego czemu ktory ktora ktore moj moja moje nasz
nasza nasze ten ta te tam jest sa byc byl byla bylo nie tak oraz albo lub
ze na dla przez przy sie zeby aby moze mozna teraz prosze chce chcemy
""".split())


def fts_keywords(text: str, cap: int = 6) -> list[str]:
    """Identical tokenisation to v1 — same regex, same cap, same stopwords."""
    out: list[str] = []
    for tok in re.findall(r"[\w\-\.]{3,}", (text or "").lower()):
        t = tok.strip("-._")
        if len(t) < 3 or t in _STOPWORDS or t in out:
            continue
        out.append(t)
        if len(out) >= cap:
            break
    return out


def _recency_factor(ts) -> float:
    if not ts:
        return 1.0
    try:
        if isinstance(ts, datetime):
            t = ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc)
        else:
            t = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
        age = max(0.0, (datetime.now(timezone.utc) - t).total_seconds() / 86400)
    except Exception:
        return 1.0
    return 0.75 + 0.5 * (0.5 ** (age / _RECENCY_HALF_LIFE_DAYS))


def _vec_prox(dist: float, best: float) -> float:
    """The vector arm's confidence in one hit: relative to the query's best
    hit, times a soft absolute term on the best hit itself (a query whose
    nearest record is far away has no strong answer at all)."""
    if dist > _VEC_DIST_CAP:
        return 0.0
    rel = max(0.0, 1.0 - (dist - best) / _VEC_SPREAD)
    span = _VEC_DIST_CAP - _VEC_SOFT
    soft = 1.0 if best <= _VEC_SOFT or span <= 0 else max(0.0, (_VEC_DIST_CAP - best) / span)
    return rel * soft


def _vec_lit(vec: list[float]) -> str:
    return "[" + ",".join(f"{float(x):.6f}" for x in vec) + "]"


def _idf_fts(cur, table: str, kws: list[str], where: str, args: list,
             per: int, cols: str):
    """BM25's missing half, added back.

    MEASURED 2026-07-25: `ts_rank_cd` has NO inverse-document-frequency term.
    On the query "openclaw security architecture two layer no tailscale" it
    ranked a long document that repeats the common words above the one
    containing the two RARE words that actually identify the target — v1's BM25
    put the target first. Postgres has no built-in BM25, so score each document
    by the summed IDF of the query terms it matches. That restores the property
    that carried v1: rare terms decide, common terms barely move the needle.

    Document frequency comes from N cheap GIN probes (N <= 6 keywords).

    Returns (rows, evidence) where `evidence` is the summed IDF weight of
    EVERY query term — terms absent from the corpus count at maximum weight,
    matched at zero. rows' score / evidence is the FRACTION of the query's
    keyword evidence a document actually matches: the keyword stream's
    proximity. Measured 2026-08-31 (retrieval_tuning_session): without it a
    single shared word ('winter') carried full-confidence credit and junk
    outscored correct answers 62 to 0.9.
    """
    idfs = []
    cur.execute(f"SELECT count(*) FROM {table};")
    total = max(1, cur.fetchone()[0])
    for k in kws:
        cur.execute(f"SELECT count(*) FROM {table} WHERE tsv @@ to_tsquery('simple', %s);", [k])
        df = cur.fetchone()[0]
        idfs.append((k, df, math.log(1.0 + total / max(1, df))))
    live = [(k, w) for k, df, w in idfs if df > 0]
    evidence = sum(w for _, _, w in idfs) or 1.0
    if not live:
        return [], evidence
    score = " + ".join(
        f"(CASE WHEN tsv @@ to_tsquery('simple', %s) THEN {w:.6f} ELSE 0 END)"
        for _, w in live)
    terms = [k for k, _ in live]
    tsq = " | ".join(terms)
    cur.execute(
        f"SELECT {cols}, ({score}) AS score "
        f"FROM {table} WHERE tsv @@ to_tsquery('simple', %s) {where} "
        f"ORDER BY score DESC, ts_rank_cd(tsv, to_tsquery('simple', %s)) DESC "
        f"LIMIT %s;",
        terms + [tsq] + args + [tsq, per])
    return cur.fetchall(), evidence


