"""Read the NEW turns of a session record, incrementally. Copied from the Brain client (transcript.py), which
earned every branch below on a real harness; only the state file moved (one small JSON per session).

Each turn is sent once: a byte offset and a running turn number are kept per session and move forward ONLY after
Keel confirms the write. Only complete lines are read. Tool RESULTS are never sent (they hold file contents and
command output); a tool call is sent as a one-line marker."""
from __future__ import annotations

import json
import os

from .client import STATE_DIR

TEXT_CAP = 50_000


def _state_path(session_id: str) -> str:
    safe = "".join(c for c in session_id if c.isalnum() or c in "-_")[:80] or "none"
    return os.path.join(STATE_DIR, safe + ".json")


BRAIN_STATE_DIR = os.path.expanduser("~/.brethof-brain/state")   # the old Brain client's place per session


def load_state(session_id: str) -> dict:
    """Keel's own place in the session record; when Keel has none yet, the old Brain client's place for the same
    session (the switch-over, 2026-11-30: a session the Brain archived up to turn N goes on in Keel at turn N with
    the same numbering, so nothing is sent twice; the turns before N come over with copy_from_brain.sh --top-up)."""
    for path in (_state_path(session_id),
                 os.path.join(BRAIN_STATE_DIR, "".join(c for c in session_id if c.isalnum() or c in "-_") + ".json")):
        try:
            d = json.load(open(path))
            return {"offset": int(d.get("offset", 0)), "next_index": int(d.get("next_index", 0))}
        except (OSError, ValueError, TypeError, AttributeError):
            continue
    return {"offset": 0, "next_index": 0}


def save_state(session_id: str, offset: int, next_index: int) -> None:
    os.makedirs(STATE_DIR, exist_ok=True)
    tmp = _state_path(session_id) + ".tmp"
    with open(tmp, "w") as f:
        json.dump({"offset": offset, "next_index": next_index}, f)
    os.replace(tmp, _state_path(session_id))


def _parts_text(msg: dict) -> str:
    """Gemini-lineage transcripts (Qwen Code 0.21+, verified 2026-08-17)
    carry `message.parts: [{text: ...}]` instead of Claude's `content`.
    Same JSONL envelope, same type/role fields — only the text moved."""
    parts = msg.get("parts")
    if not isinstance(parts, list):
        return ""
    return "\n".join(p.get("text", "") for p in parts
                     if isinstance(p, dict) and p.get("text"))


# CLAUDE CODE PROJECTS (beta) THREADS (2026-10-22, measured in a cloud
# thread): the platform hands the thread a "<session-context nonce=…>" user
# line (the project's wiring: GitHub login, PR rules — not the user's words),
# wraps every user message in "<wake …><project><thread><message from=
# "human" …>WORDS</message>…<system-note>…</wake>", and the thread answers
# through its hearthbot tools — post_message / edit_message carry the reply
# in "text"; the rest (no_reply_needed, react, update_progress_checklist …)
# are plumbing.
_PROJECTS_REPLY_TOOLS = ("mcp__hearthbot__post_message", "mcp__hearthbot__edit_message")


def _projects_user_text(text: str) -> str | None:
    """The user's own words from a Projects line, "" to drop the line, or
    None when the line is not Projects' framing."""
    import html
    import re
    s = text.lstrip()
    if s.startswith("<session-context"):
        return ""
    if not s.startswith("<wake"):
        return None
    words = [html.unescape(m.group(1)).strip()
             for m in re.finditer(r'<message\b[^>]*\bfrom="human"[^>]*>(.*?)</message>', s, re.S)]
    return "\n\n".join(w for w in words if w)


def _extract_text(d: dict):
    """Return (text, embed_flag). embed_flag True only for genuine dialogue."""
    t = d.get("type")
    msg = d.get("message") if isinstance(d.get("message"), dict) else None
    if t in ("user", "assistant") and msg and "parts" in msg \
            and "content" not in msg:
        text = _parts_text(msg)
        return text, bool(text)
    if t == "user" and msg:
        c = msg.get("content")
        if isinstance(c, str):
            p = _projects_user_text(c)
            if p is not None:
                return p, bool(p)
            return c, True
        if isinstance(c, list):
            # List-form user content mixes genuine typed text blocks with
            # tool_result blocks. Keep the dialogue; DROP tool results — they
            # carry file contents and command output that must not leave the
            # machine (the README's "What leaves your machine" contract).
            out = [b.get("text", "") for b in c
                   if isinstance(b, dict) and b.get("type") == "text"]
            text = "\n".join(s for s in out if s)
            p = _projects_user_text(text)
            if p is not None:
                return p, bool(p)
            return text, bool(text)
    if t == "assistant" and msg:
        c = msg.get("content")
        # String-form assistant content is what `claude -p` (SDK query path)
        # writes — verified 2026-08-17 when the rig's role-aware oracle found
        # print-mode archives holding user turns ONLY. Interactive sessions
        # use the list form below and were never affected.
        if isinstance(c, str):
            return c, True
        if isinstance(c, list):
            out = []
            for b in c:
                if not isinstance(b, dict):
                    continue
                bt = b.get("type")
                if bt == "text":
                    out.append(b.get("text", ""))
                elif bt == "thinking":
                    out.append(b.get("thinking", ""))
                elif bt == "tool_use":
                    name = str(b.get("name", "?"))
                    if name in _PROJECTS_REPLY_TOOLS:
                        said = (b.get("input") or {}).get("text")
                        if isinstance(said, str) and said.strip():
                            out.append(said)
                    elif not name.startswith("mcp__hearthbot__"):
                        out.append(f"[tool_use: {name}]")
            return "\n".join(s for s in out if s), True
    return "", False


def read_new_turns(transcript_path: str, session_id: str):
    """Return ``(turns, tail_offset, next_index)`` for COMPLETE lines added
    since the last committed offset.

    ``tail_offset`` is the byte offset just past the last newline-terminated
    line scanned (conversation or not); each turn's ``_offset`` is the offset
    just past its own line. Does not persist anything — the caller commits
    state only after the server confirms a flush."""
    state = load_state(session_id)
    offset, idx = state["offset"], state["next_index"]
    turns = []
    if not transcript_path or not os.path.exists(transcript_path):
        return turns, offset, idx
    try:
        if offset > os.path.getsize(transcript_path):
            # Transcript replaced/rewritten shorter: reset and re-read from 0.
            # The server's idempotent row ids turn the resend into a no-op.
            offset, idx = 0, 0
        pos = offset
        with open(transcript_path, "rb") as f:
            f.seek(offset)
            while True:
                raw = f.readline()
                if not raw or not raw.endswith(b"\n"):
                    # EOF, or a half-written final line: leave it for the next
                    # pass rather than committing the offset past it.
                    break
                pos += len(raw)
                line = raw.strip()
                if not line:
                    continue
                try:
                    d = json.loads(line.decode("utf-8", "replace"))
                except Exception:
                    continue
                if not isinstance(d, dict):
                    continue
                t = d.get("type")
                if t in ("user.message", "assistant.message"):
                    # GitHub Copilot CLI's events.jsonl (1.0.91, 2026-10-03):
                    # {"type": "user.message" | "assistant.message",
                    #  "data": {"content": "<the words>", ...}} — the user's
                    # own words, never transformedContent (Copilot's wrapper)
                    t = t.split(".", 1)[0]
                    c = (d.get("data") or {}).get("content")
                    text, embed = (c, True) if isinstance(c, str) else ("", False)
                elif t == "message" and d.get("role") in ("user", "assistant"):
                    # Tencent CodeBuddy Code (2.161, 2026-10-03): OpenAI Agents
                    # SDK items — {"type": "message", "role", "content":
                    # [{"type": "input_text" | "output_text", "text"}]}
                    t = d["role"]
                    c = d.get("content")
                    if isinstance(c, str):
                        text = c
                    elif isinstance(c, list):
                        text = "\n".join(p.get("text", "") for p in c if isinstance(p, dict)
                                         and p.get("type") in ("input_text", "output_text", "text") and p.get("text"))
                    else:
                        text = ""
                    embed = bool(text)
                elif t not in ("user", "assistant"):
                    continue
                else:
                    text, embed = _extract_text(d)
                if not text.strip():
                    continue
                turns.append({
                    "index": idx,
                    "line_type": t,
                    "text": text[:TEXT_CAP],
                    "timestamp": d.get("timestamp"),
                    "embed": embed,
                    "_offset": pos,
                })
                idx += 1
    except Exception:
        return [], state["offset"], state["next_index"]
    return turns, pos, idx
