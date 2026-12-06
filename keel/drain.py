"""The embedding drain. Rows land without a vector (the request path never embeds); one background thread fills
them: chat first, then every knowledge table. Long texts get one vector per window (the first on the row, the
rest in <table>_chunk). A failed embed leaves the rows queued and is said in the log; nothing is dropped."""
from __future__ import annotations

import threading
import time

from . import embed, kb, store
from .textsearch import _vec_lit

BATCH = 32
GROUP_CHARS = 24_000
_wake = threading.Event()
_started = False


def wake() -> None:
    _wake.set()


def _drain_table(table: str, text_col: str, chunks: bool) -> int:
    """Embed up to BATCH waiting rows of one table. Returns rows done; -1 when the embedder failed."""
    skip = " AND NOT embed_skip"
    with store.connection() as conn:
        cur = conn.cursor()
        cur.execute(f'SELECT id, {text_col} FROM "{table}" WHERE embedding IS NULL{skip} ORDER BY id LIMIT %s '
                    f"FOR UPDATE SKIP LOCKED;", [BATCH])
        rows = cur.fetchall()
        if not rows:
            return 0
        groups, g, c = [], [], 0
        for r in rows:
            size = len(r[1] or "") or 1
            if g and c + size > GROUP_CHARS:
                groups.append(g)
                g, c = [], 0
            g.append(r)
            c += size
        groups.append(g)
        done = 0
        for group in groups:
            wins = [embed.windows(r[1] or "") if chunks else [(r[1] or "")[:embed.CONTENT_CAP]] for r in group]
            vecs = embed.embed_batched([w for ws in wins for w in ws], timeout=120, kind="document")
            if vecs is None:
                print(f"[drain] the embedder failed for {len(group)} {table} rows; left queued", flush=True)
                conn.commit()
                return -1
            pos = 0
            for (rid, _), ws in zip(group, wins):
                vs = vecs[pos:pos + len(ws)]
                pos += len(ws)
                cur.execute(f'UPDATE "{table}" SET embedding = %s::halfvec WHERE id = %s;', [_vec_lit(vs[0]), rid])
                if chunks:
                    cur.execute(f"DELETE FROM {table}_chunk WHERE {table}_id = %s;", [rid])
                    for i, v in enumerate(vs[1:], 1):
                        cur.execute(f"INSERT INTO {table}_chunk ({table}_id, chunk_idx, embedding) "
                                    f"VALUES (%s, %s, %s::halfvec);", [rid, i, _vec_lit(v)])
            conn.commit()
            done += len(group)
        return done


def _tables() -> list[tuple[str, str, bool]]:
    with store.connection() as conn:
        kbt = kb.drain_tables(conn.cursor())
        cur = conn.cursor()
        cur.execute("SELECT to_regclass('chat_piece') IS NOT NULL;")
        pieces = cur.fetchone()[0]
    return [("chat", "text", True)] + ([("chat_piece", "text", False)] if pieces else []) + [(t, col, False) for t, col in kbt]


def _loop() -> None:
    while True:
        busy = False
        try:
            for table, col, chunks in _tables():
                n = _drain_table(table, col, chunks)
                if n < 0:
                    time.sleep(20)                      # the embedder is down: wait, then try again
                    break
                busy = busy or n > 0
        except Exception as e:  # noqa: BLE001 - the drain must outlive any one fault; the fault is said
            print(f"[drain] {type(e).__name__}: {str(e)[:200]}", flush=True)
            time.sleep(10)
        if not busy:
            _wake.clear()
            _wake.wait(timeout=60)


def start() -> None:
    global _started
    if not _started:
        _started = True
        threading.Thread(target=_loop, name="keel-drain", daemon=True).start()
