"""Keel's hooks for Grok Build (the engine inside the Grok app). Standard library only.

Grok Build 1.0.92 differs from Claude Code in three ways that shape this file (its own hooks guide,
~/.grok/docs/user-guide/10-hooks.md, read 2026-11-29):
  - a UserPromptSubmit hook can only allow or block: what it prints is thrown away. A note for the model can ride
    only a tool call (PostToolUse additionalContext). So the prompt hook works out what matches and leaves it for
    the first tool call of the turn. A turn with no tool call gets nothing.
  - PreCompact and PostCompact are observe-only: nothing they print reaches the summary or the model. So the summary
    cannot be given a TO FILE section. PostCompact leaves a mark, and the next time the agent tries to end its turn
    the Stop hook holds it once with the filing order; the agent files from the summary it now has.
  - the session record is updates.jsonl (streamed chunks), read by the Brain client's reader, copied here.

  python3 grok.py prompt        UserPromptSubmit
  python3 grok.py tool          PostToolUse
  python3 grok.py post-compact  PostCompact
  python3 grok.py stop          Stop (archive the turns, then hold after a compact)
  python3 grok.py stop-hold     Stop, for a Grok whose turns the model door already archives

The project's documents are in the project's own .keel folder, the same files for every harness. A hook never breaks the session: on any error it writes to stderr and exits 0."""
from __future__ import annotations

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from keel import client, hook, transcript  # noqa: E402


def _state(sid: str, kind: str) -> str:
    safe = "".join(c for c in sid if c.isalnum() or c in "-_")[:80] or "none"
    return os.path.join(client.STATE_DIR, f"grok-{safe}.{kind}")


def memory_dir(cwd: str) -> str:
    """The project's .keel folder: the same documents every harness uses."""
    return hook.keel_dir(cwd)


def read_new_grok_turns(path: str, session_id: str):
    """Incremental read of a grok updates.jsonl → (turns, tail_offset, next_index).

    Same contract as brethof_brain_client.transcript.read_new_turns: byte-offset
    state per session, only newline-terminated lines consumed, each turn carries
    ``_offset`` (just past its LAST consumed line) so flushes can commit state
    per confirmed chunk. Consecutive same-role chunks coalesce into one turn; a
    turn closes on role switch or EOF (Stop fires after the turn completed, so
    EOF-close is safe; resends are idempotent server-side anyway)."""
    state = transcript.load_state(session_id)
    offset, idx = state["offset"], state["next_index"]
    turns: list[dict] = []
    if not path or not os.path.exists(path):
        return turns, offset, idx
    cur_role, cur_text, cur_ts = None, [], None

    def close(pos):
        nonlocal cur_role, cur_text, cur_ts, idx
        text = "".join(cur_text).strip()
        if cur_role and text:
            turns.append({"index": idx, "line_type": cur_role,
                          "text": text[:transcript.TEXT_CAP], "timestamp": cur_ts,
                          "embed": True, "_offset": pos})
            idx += 1
        cur_role, cur_text, cur_ts = None, [], None

    try:
        if offset > os.path.getsize(path):
            offset, idx = 0, 0
        pos = offset
        with open(path, "rb") as f:
            f.seek(offset)
            while True:
                raw = f.readline()
                if not raw or not raw.endswith(b"\n"):
                    break
                prev = pos
                pos += len(raw)
                try:
                    d = json.loads(raw.decode("utf-8", "replace"))
                except Exception:                            # noqa: BLE001
                    continue
                upd = (d.get("params") or {}).get("update") or {}
                kind = upd.get("sessionUpdate", "")
                role = {"user_message_chunk": "user",
                        "agent_message_chunk": "assistant"}.get(kind)
                if role is None:
                    # non-conversation line (hook_execution, turn_completed, plan
                    # updates …) closes any open turn at the PREVIOUS boundary.
                    close(prev)
                    continue
                if cur_role is not None and role != cur_role:
                    close(prev)
                cur_role = role
                content = upd.get("content") or {}
                if isinstance(content, dict) and content.get("type") == "text":
                    cur_text.append(content.get("text", ""))
                if cur_ts is None and d.get("timestamp"):
                    try:
                        import datetime
                        cur_ts = datetime.datetime.fromtimestamp(
                            int(d["timestamp"]),
                            datetime.timezone.utc).isoformat()
                    except Exception:                        # noqa: BLE001
                        cur_ts = None
        close(pos)   # EOF closes the trailing turn (Stop == turn complete)
    except Exception:                                        # noqa: BLE001
        return [], state["offset"], state["next_index"]
    return turns, pos, idx


FILE_ORDER = """KEEL: your conversation was compacted a moment ago. Before you finish, file what the compacted \
stretch made true, from the summary you now hold: each decision (with its date and who made it), each change to how \
something works, each finding or measurement, each lesson.

1. The files are in {dir}. Open each file FRESH before changing it (another session may have changed it) and \
change only the lines concerned. Never rewrite a file whole.
2. What we want to do, are doing, or finished -> plan/plan.md: add what is new, reword what changed, REMOVE what \
is finished. Plain lines, no status labels.
3. How a part of the app works now -> that part's atlas/<part>.md; atlas/atlas.md (the root map) only when a part \
or a connection is added, removed or changed.
4. What the product promises -> sheet/sheet.md.
5. A row of facts for an existing knowledge-base table -> save it with the knowledge-base tool.
6. Rules, skills and notes are written by hand: leave them. An item that fits no file: leave it and say so.

Then say in one line what you filed and what you left, and finish. If the stretch made nothing true, just finish."""


def prompt(ev: dict) -> None:
    """Work out what matches the prompt and leave it for the turn's first tool call."""
    text = (ev.get("prompt") or ev.get("userPrompt") or "").strip()
    sid = ev.get("session_id") or ev.get("sessionId") or ""
    pend = _state(sid, "pending")
    try:
        os.remove(pend)                                    # a new turn: last turn's undelivered note is stale
    except OSError:
        pass
    if len(text) < 25 or not sid:
        return
    cwd = ev.get("cwd") or os.environ.get("GROK_WORKSPACE_ROOT") or os.getcwd()
    cfg = client.config()
    out = client.post("/prompt", {"prompt": text[:6000], "project": client.project_for(cwd, cfg),
                                  "items": hook.candidates(cwd), "session_id": sid}, timeout=15.0, cfg=cfg)
    if "error" in out:
        print(f"keel: no prompt context ({out['error']})", file=sys.stderr)
        return
    lines = hook.lines_for(out)
    if lines:
        os.makedirs(client.STATE_DIR, exist_ok=True)
        with open(pend, "w") as f:
            f.write(hook.HEADER + "\n" + "\n".join(lines))


def tool(ev: dict) -> None:
    """The first tool call of the turn carries the note; later ones carry nothing."""
    pend = _state(ev.get("session_id") or ev.get("sessionId") or "", "pending")
    try:
        text = open(pend).read()
        os.remove(pend)
    except OSError:
        return
    if text.strip():
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": text[:9000]}}))


def post_compact(ev: dict) -> None:
    os.makedirs(client.STATE_DIR, exist_ok=True)
    open(_state(ev.get("session_id") or ev.get("sessionId") or "", "compacted"), "w").write("1")


def hold(ev: dict) -> None:
    """After a compact: hold the turn ONCE with the filing order (never on a turn that is already a continuation,
    and never on the extra observe-only Stop Grok fires at session end)."""
    sid = ev.get("session_id") or ev.get("sessionId") or ""
    cwd = ev.get("cwd") or os.environ.get("GROK_WORKSPACE_ROOT") or os.getcwd()
    mark = _state(sid, "compacted")
    active = ev.get("stop_hook_active") or ev.get("stopHookActive")
    if os.path.exists(mark) and not active and (ev.get("reason") in (None, "", "end_turn")):
        os.remove(mark)
        print(json.dumps({"decision": "block", "reason": FILE_ORDER.format(dir=memory_dir(cwd))}))


def stop(ev: dict) -> None:
    """Archive the turns from Grok's own session record, then hold. For a Grok that does NOT go through the model
    door; one that does uses `stop-hold`, because the door already archives its turns."""
    sid = ev.get("session_id") or ev.get("sessionId") or ""
    path = ev.get("transcript_path") or ev.get("transcriptPath") or ""
    if not sid:
        return
    cwd = ev.get("cwd") or os.environ.get("GROK_WORKSPACE_ROOT") or os.getcwd()
    cfg = client.config()
    project = client.project_for(cwd, cfg)
    turns, tail, nxt = read_new_grok_turns(path, sid)
    i, ok = 0, True
    while i < len(turns):
        chunk, size = [], 0
        while i < len(turns) and len(chunk) < hook.MAX_TURNS and size < hook.MAX_CHARS:
            chunk.append(turns[i])
            size += len(turns[i]["text"])
            i += 1
        out = client.post("/archive", {"project": project, "session_id": "grok-" + sid,
                                       **hook.changed_items(project, cwd),
                                       "description": hook.purpose({"cwd": cwd}),
                                       "turns": [{k: v for k, v in t.items() if k != "_offset"} for t in chunk]}, cfg=cfg)
        if "error" in out or "stored" not in out:
            print(f"keel: turns not stored, will retry ({out.get('error') or out})", file=sys.stderr)
            ok = False
            break
        transcript.save_state(sid, chunk[-1]["_offset"], chunk[-1]["index"] + 1)
    if ok:
        transcript.save_state(sid, tail, nxt)
    hold(ev)


def main() -> int:
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    try:
        ev = json.loads(sys.stdin.read() or "{}")
    except ValueError:
        ev = {}
    fn = {"prompt": prompt, "tool": tool, "post-compact": post_compact, "stop": stop, "stop-hold": hold}.get(cmd)
    if not fn:
        print(f"keel grok hook: unknown command {cmd!r}", file=sys.stderr)
        return 0
    fn(ev)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:  # noqa: BLE001 - a hook must never break the session; the fault is said on stderr
        print(f"keel grok hook failed: {type(e).__name__}: {e}", file=sys.stderr)
        sys.exit(0)
