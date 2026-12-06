"""THE TWO MODEL SLOTS (founder 2026-12-02), kept in Keel's database and set by the owner on the settings page.

  table   matches knowledge tables to projects from their descriptions (keel/assign.py). Few tokens, seldom: a paid
          cloud model is fine.
  search  prepares the search on every prompt in ONE call (keel/searchprep.py): the questions for the new message
          and the previous exchange cut into notes for the history; each of the two switched on by itself. Many
          tokens: a local model is the natural choice.

Each slot is an OpenAI-compatible address, a model name and an optional key. Nothing runs on a model the owner did
not switch on. The environment (KEEL_MODEL_URL..., KEEL_SEARCH_MODEL_URL...) only seeds a slot the first time Keel
meets it, as keel/rules.py does for the rules. The key is kept in Keel's database and never shown again."""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request

from psycopg.types.json import Jsonb

from . import store

_DDL = """CREATE TABLE IF NOT EXISTS keel_model (slot text PRIMARY KEY, value jsonb NOT NULL,
                                               changed_at timestamptz NOT NULL DEFAULT now());
CREATE TABLE IF NOT EXISTS model_log (id bigserial PRIMARY KEY, at timestamptz NOT NULL DEFAULT now(), slot text,
                                      model text, prompt_tokens int, completion_tokens int, ms int, ok boolean);"""
FIELDS = {
    "table": {"on": bool, "url": str, "model": str},
    "search": {"questions": bool, "pieces": bool, "url": str, "model": str, "prompt": str},
}
_cache: dict[str, tuple[float, dict]] = {}


def _seed(slot: str) -> dict:
    e = os.environ.get
    if slot == "table":
        url = e("KEEL_MODEL_URL", "").rstrip("/")
        return {"on": bool(url), "url": url, "model": e("KEEL_MODEL", "") if url else "", "key": e("KEEL_MODEL_KEY", "")}
    url = e("KEEL_SEARCH_MODEL_URL", "").rstrip("/")
    return {"questions": bool(url) and e("KEEL_SEARCH_QUESTIONS", "1") != "0",
            "pieces": bool(url) and e("KEEL_SEARCH_PIECES", "1") != "0", "url": url,
            "model": e("KEEL_SEARCH_MODEL", ""), "key": e("KEEL_SEARCH_MODEL_KEY", ""),
            "prompt": e("KEEL_SEARCH_PROMPT", "archivist")}


def get(slot: str) -> dict:
    """The slot's settings, the key included (for Keel's own calls only)."""
    hit = _cache.get(slot)
    if hit and time.time() - hit[0] < 5:
        return hit[1]
    with store.connection() as conn:
        cur = conn.cursor()
        store.ensure_ddl(cur, "keel_model", _DDL)
        cur.execute("SELECT value FROM keel_model WHERE slot = %s;", [slot])
        r = cur.fetchone()
        if r is None:
            value = _seed(slot)
            cur.execute("INSERT INTO keel_model (slot, value) VALUES (%s, %s) ON CONFLICT DO NOTHING;", [slot, Jsonb(value)])
            conn.commit()
        else:
            value = dict(r[0])
    _cache[slot] = (time.time(), value)
    return value


def public(slot: str) -> dict:
    v = dict(get(slot))
    v["key_set"] = bool(v.pop("key", ""))
    return v


def set_slot(slot: str, patch: dict) -> dict:
    """Change a slot. A key is replaced only when one is given; {"clear_key": true} removes it."""
    if slot not in FIELDS:
        raise ValueError(f"there is no model slot called {slot}; the slots are: {', '.join(FIELDS)}")
    v = dict(get(slot))
    for k, typ in FIELDS[slot].items():
        if k in patch:
            if not isinstance(patch[k], typ):
                raise ValueError(f"{k} is {'true or false' if typ is bool else 'text'}")
            v[k] = patch[k].strip().rstrip("/") if typ is str else patch[k]
    if patch.get("clear_key"):
        v["key"] = ""
    elif isinstance(patch.get("key"), str) and patch["key"].strip():
        v["key"] = patch["key"].strip()
    if slot == "search" and v.get("prompt") not in ("archivist", "archivist-good", "archivist-goodbad",
                                                     "archivist-bonus", "plain"):
        v["prompt"] = "archivist"
    with store.connection() as conn:
        cur = conn.cursor()
        store.ensure_ddl(cur, "keel_model", _DDL)
        cur.execute("INSERT INTO keel_model (slot, value) VALUES (%s, %s) ON CONFLICT (slot) DO UPDATE "
                    "SET value = EXCLUDED.value, changed_at = now();", [slot, Jsonb(v)])
        conn.commit()
    _cache.pop(slot, None)
    return public(slot)


def headers(slot: str) -> dict:
    h = {"Content-Type": "application/json"}
    k = get(slot).get("key")
    if k:
        h["Authorization"] = "Bearer " + k
    return h


def log(slot: str, model: str, usage: dict | None, ms: int, ok: bool) -> None:
    u = usage or {}
    try:
        with store.connection() as conn:
            cur = conn.cursor()
            store.ensure_ddl(cur, "keel_model", _DDL)
            cur.execute("INSERT INTO model_log (slot, model, prompt_tokens, completion_tokens, ms, ok) VALUES (%s,%s,%s,%s,%s,%s);",
                        [slot, model, u.get("prompt_tokens"), u.get("completion_tokens"), ms, ok])
            conn.commit()
    except Exception as e:  # noqa: BLE001 - a count, never fatal
        print(f"[models] not logged: {type(e).__name__}: {str(e)[:160]}", flush=True)


def call(slot: str, body: dict, timeout: float) -> dict:
    """One chat call to the slot's model. Models disagree about the thinking hints (Qwen 4's template refuses
    "reasoning_effort" together with enable_thinking false; another refuses a level it does not know), so when the
    service answers 400 or 500 the call is made once more without them."""
    v = get(slot)
    for attempt in (0, 1):
        try:
            req = urllib.request.Request(v["url"] + "/chat/completions", json.dumps(body).encode(), headers(slot))
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            if attempt or e.code not in (400, 422, 500) or not ({"reasoning_effort", "chat_template_kwargs"} & set(body)):
                raise
            body = {k: x for k, x in body.items() if k not in ("reasoning_effort", "chat_template_kwargs")}
    return {}


def test(slot: str) -> dict:
    """One tiny call to the slot's model: does it answer, how fast."""
    v = get(slot)
    if not (v.get("url") and v.get("model")):
        return {"ok": False, "said": "set the address and the model name first"}
    body = {"model": v["model"], "max_tokens": 400, "temperature": 0, "chat_template_kwargs": {"enable_thinking": False},
            "reasoning_effort": "low",
            "messages": [{"role": "user", "content": "Answer with the single word: ready"}]}
    t = time.time()
    try:
        d = call(slot, body, 60)
        msg = d["choices"][0]["message"]
        said = (msg.get("content") or "").strip() or ("(it only thought: " + (msg.get("reasoning_content") or msg.get("reasoning")
                                                                               or "nothing")[:80] + ")")
        return {"ok": True, "said": said[:200], "ms": int((time.time() - t) * 1000)}
    except Exception as e:  # noqa: BLE001 - the answer says what went wrong
        return {"ok": False, "said": f"{type(e).__name__}: {str(e)[:200]}", "ms": int((time.time() - t) * 1000)}


def usage() -> dict:
    """What each slot has cost: the last 7 days, per call and per day, from Keel's own logs."""
    out = {}
    with store.connection() as conn:
        cur = conn.cursor()
        store.ensure_ddl(cur, "keel_model", _DDL)
        cur.execute("SELECT count(*), coalesce(sum(prompt_tokens),0), coalesce(sum(completion_tokens),0), "
                    "coalesce(avg(ms),0) FROM model_log WHERE slot = 'table' AND at > now() - interval '7 days';")
        n, pi, po, ms = cur.fetchone()
        out["table"] = {"calls": n, "tokens_in": int(pi), "tokens_out": int(po), "per_call": int((pi + po) / n) if n else 0,
                        "per_day": int((pi + po) / 7), "seconds_per_call": round(float(ms) / 1000, 1)}
        cur.execute("SELECT to_regclass('searchprep_log') IS NOT NULL;")
        if cur.fetchone()[0]:
            cur.execute("SELECT count(*), coalesce(sum(prompt_tokens),0), coalesce(sum(completion_tokens),0), "
                        "coalesce(avg(ms),0), coalesce(sum(pieces),0), coalesce(sum(questions),0) FROM searchprep_log "
                        "WHERE at > now() - interval '7 days' AND session_id NOT LIKE 'test-%';")
            n, pi, po, ms, pc, qs = cur.fetchone()
        else:
            n = pi = po = ms = pc = qs = 0
        out["search"] = {"calls": n, "tokens_in": int(pi), "tokens_out": int(po), "per_call": int((pi + po) / n) if n else 0,
                         "per_day": int((pi + po) / 7), "seconds_per_call": round(float(ms) / 1000, 1), "notes": int(pc),
                         "questions": int(qs)}
        conn.commit()
    return out
