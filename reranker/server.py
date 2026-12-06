"""Keel's reranker: one small model on the CPU that reads a question and a candidate text TOGETHER and scores how
well the text answers it. Search finds candidates by meaning and keyword; this puts them in order.

Model: Alibaba-NLP/gte-reranker-modernbert-base, the fp32 ONNX file, mounted read-only at /model.
  POST /rerank {"query": "...", "texts": ["...", ...]} -> {"scores": [0..1 per text], "seconds": n}
  GET  /health
No key: it listens only on the compose network Keel is on, and holds nothing."""
from __future__ import annotations

import os
import threading
import time

import numpy as np
import onnxruntime as ort
from fastapi import FastAPI, Request
from tokenizers import Tokenizer

MODEL_DIR = os.environ.get("RERANK_MODEL_DIR", "/model")
MAX_TOKENS = int(os.environ.get("RERANK_MAX_TOKENS", "512"))
BATCH = int(os.environ.get("RERANK_BATCH", "8"))
THREADS = int(os.environ.get("RERANK_THREADS", "8"))

tok = Tokenizer.from_file(os.path.join(MODEL_DIR, "tokenizer.json"))
tok.enable_truncation(max_length=MAX_TOKENS, strategy="only_second")
tok.enable_padding(pad_id=tok.token_to_id("[PAD]") or 0, pad_token="[PAD]")
opts = ort.SessionOptions()
opts.intra_op_num_threads = THREADS
sess = ort.InferenceSession(os.path.join(MODEL_DIR, "onnx", "model.onnx"), opts, providers=["CPUExecutionProvider"])
INPUTS = {i.name for i in sess.get_inputs()}
lock = threading.Lock()                                    # one lookup at a time: the threads are the speed
app = FastAPI(title="keel-reranker", docs_url=None, redoc_url=None, openapi_url=None)


def score(query: str, texts: list[str]) -> list[float]:
    out: list[float] = []
    for i in range(0, len(texts), BATCH):
        enc = tok.encode_batch([(query, t) for t in texts[i:i + BATCH]])
        feed = {"input_ids": np.array([e.ids for e in enc], dtype=np.int64),
                "attention_mask": np.array([e.attention_mask for e in enc], dtype=np.int64)}
        if "token_type_ids" in INPUTS:
            feed["token_type_ids"] = np.array([e.type_ids for e in enc], dtype=np.int64)
        logits = sess.run(None, feed)[0].reshape(len(enc), -1)[:, 0]
        out += [float(1.0 / (1.0 + np.exp(-x))) for x in logits]
    return out


@app.get("/health")
def health():
    return {"ok": True, "max_tokens": MAX_TOKENS, "threads": THREADS}


@app.post("/rerank")
async def rerank(request: Request):
    b = await request.json()
    query, texts = (b.get("query") or "")[:4000], [str(t)[:8000] for t in (b.get("texts") or [])][:100]
    if not query or not texts:
        return {"scores": [], "seconds": 0}
    t0 = time.time()
    with lock:
        scores = score(query, texts)
    return {"scores": scores, "seconds": round(time.time() - t0, 2)}
