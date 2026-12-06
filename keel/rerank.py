"""Ask the reranker to score candidates against a question. Off unless KEEL_RERANKER_URL is set. Never raises:
when the reranker is off, slow or down the answer is None and the caller keeps the search's own order."""
from __future__ import annotations

import json
import os
import urllib.request

URL = os.environ.get("KEEL_RERANKER_URL", "").rstrip("/")
TIMEOUT = float(os.environ.get("KEEL_RERANK_TIMEOUT", "30"))


def scores(query: str, texts: list[str]) -> list[float] | None:
    if not URL or not query or not texts:
        return None
    try:
        req = urllib.request.Request(URL + "/rerank", json.dumps({"query": query, "texts": texts}).encode(),
                                     {"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            s = json.loads(r.read()).get("scores")
        return s if isinstance(s, list) and len(s) == len(texts) else None
    except Exception as e:  # noqa: BLE001 - the search's own order stands; the fault is said
        print(f"[rerank] no scores ({type(e).__name__}: {str(e)[:150]}); the search's own order is used", flush=True)
        return None
