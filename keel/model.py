"""The table model's call (OpenAI-compatible chat): background judgement that reads descriptions, never per prompt.
Its address, name and key are the "table" slot on the settings page (keel/models.py); switched off or unset = no
model, and every caller keeps what it had."""
from __future__ import annotations

import json
import re
import time
import urllib.request

from . import models


def ask_json(system: str, user: str, timeout: float = 180, max_tokens: int = 2000) -> dict | None:
    """One question, a JSON object back, or None (off, down, or an answer that is not JSON; said in the log)."""
    v = models.get("table")
    if not (v.get("on") and v.get("url") and v.get("model")):
        return None
    body = {"model": v["model"], "temperature": 0.1, "max_tokens": max_tokens, "reasoning_effort": "low",
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
    t = time.time()
    try:
        d = models.call("table", body, timeout)
        models.log("table", v["model"], d.get("usage"), int((time.time() - t) * 1000), True)
        txt = d["choices"][0]["message"]["content"] or ""
        m = re.search(r"\{.*\}", txt, re.S)
        out = json.loads(m.group(0)) if m else None
        if out is not None:
            out["_tokens"] = (d.get("usage") or {}).get("total_tokens", 0)
        return out
    except Exception as e:  # noqa: BLE001 - the caller keeps what it had; the fault is said
        models.log("table", v.get("model", ""), None, int((time.time() - t) * 1000), False)
        print(f"[model] no answer ({type(e).__name__}: {str(e)[:160]})", flush=True)
        return None
