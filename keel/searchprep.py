"""THE SEARCH MODEL (founder 2026-12-02): one model call per prompt that prepares the search.

Two jobs, each switched on by the owner, done in ONE call when both are on ("running this twice... is paying double"):
  questions  for the new message: one short question per thing the user wants acted on, the previous exchange read
             only to know what "this" and "the second one" point at (the old Brain's v3, chosen 2026-11-17, measured
             on 100 real prompts: prompts helped 66 -> 80);
  pieces     the PREVIOUS exchange cut by subject, each piece standing on its own, kept as extra search entries for
             the history (chat_piece). The turns themselves are never touched (measured 2026-11-26: the right
             exchange found first 92% with subject pieces, 85% with the raw turn).
The answer is streamed: the questions come first and are handed back as soon as the PIECES line arrives (or the
wait runs out); the rest is read in the background and the pieces are saved then. Without a model, or when it is
slow, the search goes on without questions: the previous reply cut by its own headings and bullets (B) still runs.

The table model (keel/model.py, KEEL_MODEL_URL) is a different slot: it matches tables to projects, seldom.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
import urllib.request

from . import store

# The settings are the "search" slot on the settings page (keel/models.py): address, model, key, the two switches and
# the prompt's wording; the environment only seeds them the first time.
def _cfg() -> dict:
    from . import models
    return models.get("search")
# THE WAIT (founder 2026-12-02: "six seconds limit... that's killing everything... this model is slow"; then "I would
# put limit like 30 seconds"): the prompt waits up to 30 s for the questions; past that it goes without them.
WAIT_S = float(os.environ.get("KEEL_SEARCH_WAIT_S", "30"))   # founder 2026-12-02: 30 s

TOPIC_CHARS, MAX_TOPICS, LEAD_CHARS, MAX_QUESTIONS = 700, 8, 300, 5
_CUT = re.compile(r"\n\s*\n|\n(?=#+ |\s*[-*] |\s*\d+\. |\|)")

HEAD = """I prepare a search in a memory of earlier work. The memory holds what was settled and learned: decisions \
and their reasons, how things are set up and how they work, settings and names, rules, problems and their fixes, \
plans.

I get the EARLIER TEXT and then the NEW MESSAGE."""
Q = """QUESTIONS. I write the questions to search the memory with, so that the NEW MESSAGE can be acted on well: one \
for each separate thing in it. The earlier text shows me what short words like "do it" or "the second one" point \
at, and gives me the exact names of the things. Each question is at most twelve words and names its thing by its \
own name (product, file, setting, problem). I ask what the memory holds about the thing: what was decided, how it \
works, what was tried. Up to five questions; one is often enough, and a message that only says yes gets the question \
about the thing it says yes to."""
P = """PIECES. I write the EARLIER TEXT down as notes, one note per subject, so that each subject can be found later \
by a search. A note starts with the subject's own name and a colon, then its facts in one or two short sentences of \
at most forty words, with the numbers, names, paths and settings that matter. Example of a note: "Keel search model \
wait: up to 30 seconds for the questions; Bonsai answers in 6 to 16 seconds." Every fact comes from the earlier \
text; each subject is written once, up to six notes; a text about one subject is one note."""


ARCHIVIST = """I'm the archivist of this team. I read the conversation, write down what I would look up in our archive \
to help with the newest message, and file the conversation so it can be found again. I keep everything short.{stake}

What I look up: one question per thing in the newest message, a few words naming the thing and what I want to know \
about it. Up to five.

What I file: the conversation so far as notes, one per subject, each subject once. A note is the subject's name, a \
colon, and its facts in one sentence, with the numbers, names and paths. Up to six. For example:
Keel search model wait: up to 30 seconds for the questions; Bonsai answers in 6 to 16 seconds."""
STAKE = (" My questions and notes decide how well the team works, and my bonus at the end of the month depends on them, "
         "so I take care with every line.")
GOOD = """

Questions that find what helps:
Bonsai context cache: how many long sessions fit at once?
Keel owner rules: which ones may agents change themselves?
Windows test guest: how is it rebuilt when the evaluation ends?

Notes that are found again:
Hermes cron keel-harness-rig: Sundays 03:00 Europe/Warsaw on GLM; tests every harness on Linux, then Windows.
Keel app database pool: up to 8 connections per database; a ninth request waits in a queue."""
BAD = """

Questions that find nothing, because they name no thing or ask about the talk itself:
What did we discuss before?
How should this be improved?

Notes that are never found, because they hold no facts:
Settings discussion: several options were considered.
Model: it is slow."""
# the wording: archivist (live) | archivist-good | archivist-goodbad | archivist-bonus | plain (measured 2026-12-02)


def on() -> bool:
    c = _cfg()
    return bool(c.get("url") and c.get("model") and (c.get("questions") or c.get("pieces")))


def configured() -> bool:
    c = _cfg()
    return bool(c.get("url") and c.get("model"))


def _system(questions: bool, pieces: bool, variant: str = "") -> str:
    variant = variant or _cfg().get("prompt") or "archivist"
    if variant.startswith("archivist"):
        form = "I write:\n" + ("QUESTIONS\n<question>\n" if questions else "") + \
               ("PIECES\n<subject>: <note>\n---\n<subject>: <note>" if pieces else "")
        ex = (GOOD if variant in ("archivist-good", "archivist-goodbad") else "") + (BAD if variant == "archivist-goodbad" else "")
        return ARCHIVIST.format(stake=STAKE if variant == "archivist-bonus" else "") + ex + "\n\n" + form.strip()
    form = "I answer in exactly this form and nothing else:\n"
    if questions:
        form += "QUESTIONS\n<one question per line>\n"
    if pieces:
        form += "PIECES\n<subject>: <note>\n---\n<subject>: <note>\n"
    return "\n\n".join([HEAD] + ([Q] if questions else []) + ([P] if pieces else []) + [form.strip()])


def topics(reply: str) -> list[str]:
    """B: the previous reply cut where its topics change, small neighbours packed, fragments dropped (no model)."""
    parts = [p.strip() for p in _CUT.split(reply or "") if p.strip()]
    out, cur = [], ""
    for p in parts:
        if cur and len(cur) + len(p) > TOPIC_CHARS:
            out.append(cur)
            cur = ""
        cur = (cur + "\n" + p).strip()
    if cur:
        out.append(cur)
    out = [o for o in out if len(o) > 40]
    return out if len(out) <= MAX_TOPICS else out[:MAX_TOPICS // 2] + out[-(MAX_TOPICS // 2):]


def queries(message: str, reply: str, questions: list[str] | None) -> list[str]:
    """Every search text for one prompt: the message, each topic of the previous reply joined with the message's
    start, and the model's questions."""
    lead = (message or "")[:LEAD_CHARS]
    qs = [message] + [lead + "\n" + t for t in topics(reply)]
    qs += [q for q in (questions or [])][:MAX_QUESTIONS]
    return [q for q in qs if q and q.strip()]


def _parse_questions(text: str) -> list[str]:
    out = []
    for line in text.splitlines():
        q = re.sub(r"^\d+[.)]\s*", "", line.strip().lstrip("-*•").strip()).strip()
        if len(q) > 8 and q.upper() != "QUESTIONS":
            out.append(q[:300])
    return out[:MAX_QUESTIONS]


def _parse_pieces(text: str) -> list[str]:
    blocks = [b.strip() for b in re.split(r"\n\s*-{3,}\s*\n|\n\s*\n", text) if b.strip()]
    if len(blocks) == 1 and blocks[0].count("\n") >= 2:            # one piece a line, no separators
        blocks = [b.strip() for b in blocks[0].splitlines() if b.strip()]
    seen, out = set(), []
    for b in blocks:
        b = re.sub(r"^\d+[.)]\s*|^[-*•]\s*", "", b).strip()
        if len(b) >= 60 and b.lower() not in seen:
            seen.add(b.lower())
            out.append(b[:4000])
    return out[:12]


def _open(url: str, body: dict, headers: dict):
    """The search model's call with thinking switched off. This job is a few short lines, and a model left to think
    spends the whole answer on it: GLM on Ollama used all 900 tokens thinking and returned a cut or empty answer
    (rig 2026-12-06), against about 90 tokens and a full answer with "reasoning_effort": "none". Services disagree
    about these hints, so one that answers 400, 422 or 500 is asked once more without them."""
    import urllib.error
    try:
        return urllib.request.urlopen(urllib.request.Request(url, json.dumps(body).encode(), headers), timeout=180)
    except urllib.error.HTTPError as e:
        if e.code not in (400, 422, 500):
            raise
        plain = {k: v for k, v in body.items() if k not in ("reasoning_effort", "chat_template_kwargs")}
        return urllib.request.urlopen(urllib.request.Request(url, json.dumps(plain).encode(), headers), timeout=180)


def prepare(message: str, prev_user: str, prev_reply: str, project: str = "", session_id: str = "",
            force_questions: bool = False, variant: str = "") -> dict:
    """{"questions": [...], "pieces": "started"|"" , "tokens": n|None, "ms": n}. Never raises; never waits longer
    than WAIT_S for the questions."""
    c = _cfg()
    URL, MODEL = c.get("url") or "", c.get("model") or ""
    variant = variant or c.get("prompt") or "archivist"
    want_q = (bool(c.get("questions")) or force_questions) and bool(prev_reply or message)
    want_p = bool(c.get("pieces")) and bool(prev_reply) and bool(session_id)
    if not (URL and MODEL) or not (want_q or want_p):
        return {"questions": [], "pieces": ""}
    if variant.startswith("archivist"):
        user = (f"THE CONVERSATION SO FAR\n{(prev_user or '')[-3000:]}\n\n{(prev_reply or '')[-9000:]}\n\n"
                f"THE NEWEST MESSAGE\n{(message or '')[:3000]}")
    else:
        user = (f"EARLIER TEXT\n{(prev_user or '')[-3000:]}\n\n{(prev_reply or '')[-9000:]}\n\n"
                f"NEW MESSAGE\n{(message or '')[:3000]}")
    body = {"model": MODEL, "temperature": 0.1, "max_tokens": 900, "repetition_penalty": 1.1, "stream": True,
            "stream_options": {"include_usage": True}, "chat_template_kwargs": {"enable_thinking": False},
            "reasoning_effort": "none",
            "messages": [{"role": "system", "content": _system(want_q, want_p, variant)}, {"role": "user", "content": user}]}
    state = {"text": "", "done": False, "q_ready": not want_q, "usage": None, "error": ""}
    ready = threading.Event()
    if state["q_ready"]:
        ready.set()
    t0 = time.time()

    def read() -> None:
        try:
            from . import models
            h = models.headers("search")
            with _open(URL + "/chat/completions", body, h) as r:
                for raw in r:
                    line = raw.decode("utf-8", "replace").strip()
                    if not line.startswith("data:") or line == "data: [DONE]":
                        continue
                    d = json.loads(line[5:])
                    if d.get("usage"):
                        state["usage"] = d["usage"]
                    for c in d.get("choices") or []:
                        state["text"] += (c.get("delta") or {}).get("content") or ""
                    if not state["q_ready"]:
                        t = state["text"]
                        if "\nPIECES" in t or (not want_p and t.count("\n") > MAX_QUESTIONS + 1):
                            state["q_ready"] = True
                            ready.set()
                        elif sum(1 for x in t.splitlines() if x.strip()) > MAX_QUESTIONS + 6:   # a loop: stop the call
                            state["error"] = "the questions ran on"
                            break
        except Exception as e:  # noqa: BLE001 - the search goes on without; the fault is said
            state["error"] = f"{type(e).__name__}: {str(e)[:160]}"
        state["done"] = True
        ready.set()
        if want_p and project and session_id:
            _save_pieces(project, session_id, state, t0, MODEL)

    threading.Thread(target=read, name="keel-searchprep", daemon=True).start()
    ready.wait(timeout=WAIT_S)
    qtext = state["text"].split("\nPIECES", 1)[0] if (state["q_ready"] or state["done"]) else ""
    questions = _parse_questions(qtext.replace("QUESTIONS", "", 1)) if want_q else []
    if state["error"]:
        print(f"[searchprep] {state['error']}", flush=True)
    return {"questions": questions, "pieces": "started" if want_p else "",
            "waited_ms": int((time.time() - t0) * 1000), "late": want_q and not state["q_ready"] and not state["done"]}


_DDL = """CREATE TABLE IF NOT EXISTS chat_piece (
    id bigserial PRIMARY KEY, project text NOT NULL, session_id text NOT NULL, turn_lo int, turn_hi int,
    text text NOT NULL, embedding halfvec(768), embed_skip boolean NOT NULL DEFAULT false,
    model text NOT NULL DEFAULT '', at timestamptz NOT NULL DEFAULT now());
CREATE INDEX IF NOT EXISTS chat_piece_unembedded ON chat_piece (id) WHERE embedding IS NULL AND NOT embed_skip;
CREATE INDEX IF NOT EXISTS chat_piece_session ON chat_piece (session_id, turn_hi);
CREATE INDEX IF NOT EXISTS chat_piece_hnsw ON chat_piece USING hnsw (embedding halfvec_cosine_ops) WITH (m = 16, ef_construction = 64);
CREATE TABLE IF NOT EXISTS searchprep_log (id bigserial PRIMARY KEY, at timestamptz NOT NULL DEFAULT now(),
    project text, session_id text, model text, prompt_tokens int, completion_tokens int, ms int, questions int,
    pieces int, error text);"""


def ensure(cur) -> None:
    store.ensure_ddl(cur, "chat_piece1", _DDL)


def _save_pieces(project: str, session_id: str, state: dict, t0: float, MODEL: str = "") -> None:
    """The previous exchange's pieces, under the turns they came from: the session's last user turn and what
    follows it in the archive. A piece of a turn not archived yet keeps no turn numbers and is matched later."""
    text = state["text"]
    pieces = _parse_pieces(text.split("\nPIECES", 1)[1]) if "\nPIECES" in text else []
    u = state.get("usage") or {}
    try:
        with store.connection() as conn:
            cur = conn.cursor()
            ensure(cur)
            lo = hi = None
            if pieces:
                cur.execute("SELECT max(turn_index) FROM chat WHERE session_id = %s AND role = 'user';", [session_id])
                lo = cur.fetchone()[0]
                if lo is not None:
                    cur.execute("SELECT max(turn_index) FROM chat WHERE session_id = %s;", [session_id])
                    hi = cur.fetchone()[0]
                    cur.execute("SELECT 1 FROM chat_piece WHERE session_id = %s AND turn_lo = %s LIMIT 1;", [session_id, lo])
                    if cur.fetchone():
                        pieces = []                             # this exchange has its pieces already (a retry)
            for p in pieces:
                cur.execute("INSERT INTO chat_piece (project, session_id, turn_lo, turn_hi, text, model) "
                            "VALUES (%s, %s, %s, %s, %s, %s);", [project, session_id, lo, hi, p, MODEL])
            cur.execute("INSERT INTO searchprep_log (project, session_id, model, prompt_tokens, completion_tokens, ms, "
                        "questions, pieces, error) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s);",
                        [project, session_id, MODEL, u.get("prompt_tokens"), u.get("completion_tokens"),
                         int((time.time() - t0) * 1000), len(_parse_questions(text.split("\nPIECES", 1)[0])),
                         len(pieces), state.get("error") or None])
            conn.commit()
        if pieces:
            from . import drain
            drain.wake()
    except Exception as e:  # noqa: BLE001 - pieces are an extra; the fault is said
        print(f"[searchprep] pieces not saved: {type(e).__name__}: {str(e)[:200]}", flush=True)


def file_exchange(project: str, session_id: str, lo: int, hi: int, user_text: str, reply_text: str) -> int:
    """Notes for one exchange already in the history (a backfill, or a session's last exchange): the search model,
    notes only, saved under the exchange's own turns. Returns how many notes were saved."""
    c = _cfg()
    if not (c.get("url") and c.get("model")):
        return 0
    from . import models
    sysp = _system(False, True, c.get("prompt") or "archivist")
    user = f"THE CONVERSATION SO FAR\n{(user_text or '')[-3000:]}\n\n{(reply_text or '')[-9000:]}"
    body = {"model": c["model"], "temperature": 0.1, "max_tokens": 900, "repetition_penalty": 1.1,
            "chat_template_kwargs": {"enable_thinking": False}, "reasoning_effort": "none",
            "messages": [{"role": "system", "content": sysp}, {"role": "user", "content": user}]}
    t0 = time.time()
    with _open(c["url"] + "/chat/completions", body, models.headers("search")) as r:
        d = json.loads(r.read())
    text = d["choices"][0]["message"].get("content") or ""
    pieces = _parse_pieces(text.split("PIECES", 1)[1] if "PIECES" in text else text)
    u = d.get("usage") or {}
    with store.connection() as conn:
        cur = conn.cursor()
        ensure(cur)
        cur.execute("DELETE FROM chat_piece WHERE session_id = %s AND turn_lo = %s;", [session_id, lo])
        for p in pieces:
            cur.execute("INSERT INTO chat_piece (project, session_id, turn_lo, turn_hi, text, model) VALUES (%s,%s,%s,%s,%s,%s);",
                        [project, session_id, lo, hi, p, c["model"]])
        cur.execute("INSERT INTO searchprep_log (project, session_id, model, prompt_tokens, completion_tokens, ms, questions, "
                    "pieces) VALUES (%s,%s,%s,%s,%s,%s,0,%s);", [project, session_id, c["model"], u.get("prompt_tokens"),
                                                                 u.get("completion_tokens"), int((time.time() - t0) * 1000), len(pieces)])
        conn.commit()
    from . import drain
    drain.wake()
    return len(pieces)
