"""Keel's Claude Code hooks. Standard library only, so it runs with any python3.

  python3 hook.py pre-compact      PreCompact: stdout is added to the compaction instructions -> the summary gets TO FILE
  python3 hook.py session-start    SessionStart: after a compact, stdout orders the agent to file the TO FILE items
  python3 hook.py stop             Stop: the new turns of the session record go into Keel's chat archive
  python3 hook.py prompt           UserPromptSubmit: the rules and skills that match the prompt, and the closest
                                   knowledge-base rows; prints nothing when nothing matches

The project's documents live in the project's own folder, <project>/.keel/: description.md, plan/plan.md,
atlas/atlas.md (the root map) with one atlas/<part>.md per part, sheet/sheet.md.
Updating them happens on compact and only there (founder 2026-11-28). A hook never fails the session: any error
is printed to stderr and the hook exits 0 with nothing on stdout.
"""
from __future__ import annotations

import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from keel import client, transcript  # noqa: E402
from keel.hook_text import HEADER, PRE, lines_for  # noqa: E402,F401


def keel_dir(cwd: str) -> str:
    """The project's own folder for its documents: <project>/.keel (founder 2026-11-29: in the project, so every
    harness that opens the folder has the same files). The project is the nearest folder upward that already has a
    .keel, else the git root, else the folder itself."""
    cwd = os.path.abspath(cwd or os.getcwd())
    p, git = cwd, ""
    home = os.path.expanduser("~")
    while True:
        # the home folder is never a project: ~/.keel was where the install command put the hook program, so a
        # project under the home folder filed its plan and atlas into the home folder (rig 2026-12-01)
        if p != home and os.path.isdir(os.path.join(p, ".keel")):
            return os.path.join(p, ".keel")
        if not git and os.path.exists(os.path.join(p, ".git")):
            git = p
        up = os.path.dirname(p)
        if up == p:
            break
        p = up
    return os.path.join(git or cwd, ".keel")


def memory_dir(event: dict) -> str:
    return keel_dir(event.get("cwd") or os.environ.get("GROK_WORKSPACE_ROOT") or os.getcwd())


def standing_files(d: str) -> list[str]:
    """The project's documents, as paths inside .keel: plan/..., atlas/..., sheet/... (what a compact may have news for)."""
    out = []
    for sub in ("plan", "atlas", "sheet"):
        try:
            out += [f"{sub}/{n}" for n in sorted(os.listdir(os.path.join(d, sub))) if n.endswith(".md")]
        except OSError:
            pass
    return out


POST = """KEEL: you just compacted. Your summary ends with a TO FILE section. Before any other work, file it:

1. The files are in {dir}. For each item, open its file FRESH (another session may have changed it), then change \
only the lines the item concerns. Never rewrite a file whole.
2. [plan] -> plan/plan.md: add what is new, reword what changed, REMOVE what is finished. The plan is plain lines \
of what the founder decided we want to do: no status labels.
3. [atlas: part] -> that part's document, atlas/<part>.md; atlas/atlas.md (the root map) only when a part or a \
connection is added, removed or changed. A new part gets a new short document and its link on the root map.
4. [sheet] -> sheet/sheet.md.
5. [knowledge base: name] -> save the row into that knowledge base with the knowledge-base tool.
6. An item that fits no file: leave it and say so. Do not invent a place for it.

Then tell the user in one line what you filed and what you left. If the section says "nothing", say nothing."""


MAX_TURNS, MAX_CHARS = 40, 200_000


def purpose(event: dict) -> str:
    """The project's description: .keel/description.md (the lines after any frontmatter)."""
    text = _read(os.path.join(memory_dir(event), "description.md"))
    if text.startswith("---"):
        text = text.split("---", 2)[-1]
    return text.strip()[:4000]


def changed_items(project: str, cwd: str) -> dict:
    """{"items": [...]} when the project's rules and skills differ from what was last sent, else {}. The model door
    runs in the container and cannot read the rules files; it matches against this stored copy."""
    import hashlib
    items = candidates(cwd)
    md5 = hashlib.md5(json.dumps(items, sort_keys=True).encode()).hexdigest()
    mark = os.path.join(client.STATE_DIR, f"items-{project}.md5")
    if _read(mark).strip() == md5:
        return {}
    try:
        os.makedirs(client.STATE_DIR, exist_ok=True)
        open(mark, "w").write(md5)
    except OSError:
        pass
    return {"items": items}


def stop(event: dict) -> None:
    """Send the session's new turns, in bounded chunks. The place in the record moves forward only past what
    Keel confirmed, so a failure is retried from the same point at the next turn."""
    sid, path = event.get("session_id") or "", event.get("transcript_path") or ""
    if not sid:
        return
    cfg = client.config()
    project = client.project_for(event.get("cwd") or "", cfg)
    turns, tail, nxt = transcript.read_new_turns(path, sid)
    if turns and turns[-1].get("line_type") == "user":     # the reply may not be on disk yet: one short second look
        import time
        time.sleep(0.6)
        turns, tail, nxt = transcript.read_new_turns(path, sid)
    i = 0
    while i < len(turns):
        chunk, size = [], 0
        while i < len(turns) and len(chunk) < MAX_TURNS and size < MAX_CHARS:
            chunk.append(turns[i])
            size += len(turns[i]["text"])
            i += 1
        out = client.post("/archive", {"project": project, "session_id": sid, "description": purpose(event),
                                       **changed_items(project, event.get("cwd") or os.getcwd()),
                                       "turns": [{k: v for k, v in t.items() if k != "_offset"} for t in chunk]}, cfg=cfg)
        if "error" in out or "stored" not in out:
            print(f"keel: turns not stored, will retry ({out.get('error') or out})", file=sys.stderr)
            return
        transcript.save_state(sid, chunk[-1]["_offset"], chunk[-1]["index"] + 1)
    transcript.save_state(sid, tail, nxt)
    try:                                                   # the project's documents, when they changed
        send_docs(os.path.dirname(keel_dir(event.get("cwd") or "")), cfg)
        send_docs("~", cfg)
    except Exception as e:  # noqa: BLE001 - never breaks the session
        print(f"keel: documents not sent ({type(e).__name__}: {e})", file=sys.stderr)


def _blocks(text: str) -> list[str]:
    """A CLAUDE.md cut into its rules: each bullet with its continuation lines; paragraphs and headings dropped."""
    out, cur = [], []
    text = re.sub(r"<!--.*?-->", "", text, flags=re.S)        # a marker line is not part of the rule above it
    for line in text.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            if cur:
                out.append(" ".join(cur))
                cur = []
            continue
        if re.match(r"^\s{0,3}([-*]|\d+\.)\s", line) and cur:
            out.append(" ".join(cur))
            cur = []
        cur.append(line.strip())
    if cur:
        out.append(" ".join(cur))
    # Only a bullet is a rule (2026-11-30: a paragraph is description, and "None of its own (...)" under a rules
    # heading was handed to a session as a rule).
    return [b for b in out if len(b) >= 40 and re.match(r"^([-*]|\d+\.)\s", b)]


def _read(path: str) -> str:
    try:
        return open(path, encoding="utf-8", errors="replace").read()
    except OSError:
        return ""


def candidates(cwd: str) -> list[dict]:
    """What a prompt is matched against: every rule in the main and the project CLAUDE.md, and every skill's
    name and description."""
    items = []
    seen = set()                                           # CLAUDE.md and AGENTS.md are the same file under two names
    for where, path in (("main", os.path.expanduser("~/.claude/CLAUDE.md")), ("project", os.path.join(cwd, "CLAUDE.md")),
                        ("project", os.path.join(cwd, "AGENTS.md"))):
        for b in _blocks(_read(path)):
            if b not in seen:
                seen.add(b)
                items.append({"kind": "rule", "where": where, "text": b[:1200]})
    for root in (os.path.expanduser("~/.claude/skills"), os.path.join(cwd, ".claude", "skills")):
        try:
            names = sorted(os.listdir(root))
        except OSError:
            continue
        for n in names:
            head = _read(os.path.join(root, n, "SKILL.md"))[:3000]
            m = re.search(r"^description:\s*(.+)$", head, re.M)
            if m:
                d = m.group(1).strip()
                if len(d) > 1 and d[0] == d[-1] == '"':      # a quoted description (valid YAML when it holds ": ")
                    d = d[1:-1].replace('\\"', '"').replace("\\\\", "\\")
                items.append({"kind": "skill", "name": n, "text": f"{n}: {d}"[:800]})
    return items


def memory_folder(cwd: str) -> str:
    """Claude Code's memory folder for the project: ~/.claude/projects/<the folder's path with every other sign as
    a dash>/memory. The session may sit in a subfolder, so the nearest folder upward that has one is taken."""
    p = os.path.abspath(cwd or os.getcwd())
    while True:
        d = os.path.join(os.path.expanduser("~/.claude/projects"), re.sub(r"[^A-Za-z0-9]", "-", p), "memory")
        if os.path.isdir(d):
            return d
        up = os.path.dirname(p)
        if up == p:
            return ""
        p = up


def memories(cwd: str) -> list[dict]:
    """The agent's own memories for this project: matched by name and description, handed over whole."""
    d, out = memory_folder(cwd), []
    if not d:
        return out
    for n in sorted(os.listdir(d)):
        if not n.endswith(".md") or n == "MEMORY.md":
            continue
        t = _read(os.path.join(d, n))
        m = re.match(r"^---\n(.*?)\n---\n?(.*)$", t, re.S)
        if not m:
            continue
        desc = re.search(r"^description:\s*(.+)$", m.group(1), re.M)
        body = m.group(2).strip()
        if desc and body:
            out.append({"kind": "memory", "name": n[:-3], "text": f"{n[:-3].replace('-', ' ')}: {desc.group(1).strip()}"[:600],
                        "body": body[:2000]})
    return out[:600]


def last_exchange(path: str, now: str = "") -> tuple[str, str]:
    """(the person's previous message, the agent's reply to it) from the end of a Claude Code transcript: the text
    the agent wrote, without its thinking or tool calls. Only the last 3 MB are read."""
    try:
        with open(path, "rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - 3_000_000))
            raw = f.read().decode("utf-8", "replace").splitlines()
    except OSError:
        return "", ""
    ex: list[list[str]] = []
    for line in raw:
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if d.get("isSidechain") or d.get("isMeta") or not isinstance(d.get("message"), dict):
            continue
        c = d["message"].get("content")
        if d.get("type") == "user":
            t = c if isinstance(c, str) else "\n".join(b.get("text", "") for b in c if isinstance(b, dict)
                                                       and b.get("type") == "text") if isinstance(c, list) else ""
            t = t.strip()
            if t and not t.startswith(("<", "Caveat:", "[Request interrupted")):
                ex.append([t, ""])
        elif d.get("type") == "assistant" and ex and isinstance(c, list):
            said = "\n".join(b.get("text", "") for b in c if isinstance(b, dict) and b.get("type") == "text").strip()
            if said:
                ex[-1][1] = (ex[-1][1] + "\n\n" + said).strip()
    if ex and now and ex[-1][0].strip() == now.strip():
        ex.pop()                                                   # the new prompt is already written: skip it
    return (ex[-1][0], ex[-1][1]) if ex else ("", "")


def prompt(event: dict) -> None:
    text = (event.get("prompt") or "").strip()
    if text.startswith("<task-notification>"):                     # the app's own notice that a background job ended
        return
    last_user, last_reply = last_exchange(event.get("transcript_path") or "", text)
    if len(text) < 25 and not last_reply:                          # "yes, go on" means something only after a reply
        return
    cwd = event.get("cwd") or os.getcwd()
    cfg = client.config()
    project = client.project_for(cwd, cfg)
    out = client.post("/prompt", {"prompt": text[:6000], "project": project, "items": candidates(cwd) + memories(cwd),
                                  "session_id": event.get("session_id") or "",
                                  "last_reply": last_reply[-20000:], "last_user": last_user[-6000:]},
                      timeout=45.0, cfg=cfg)                       # the search model is slow; it is waited for
    if "error" in out:
        print(f"keel: no prompt context ({out['error']})", file=sys.stderr)
        return
    lines = lines_for(out)
    if lines:
        print(HEADER + "\n" + "\n".join(lines))


def project_docs(root: str) -> dict:
    """THE PROJECT'S DOCUMENTS FOR THE SETTINGS PAGE (founder 2026-12-03, through Marketing: "here I could read
    everything, so I would exactly know what's going on everywhere"): {relative path: (kind, text)} for the .keel
    documents, the project's rules files and the agent's memory files of this folder."""
    out = {}
    k = os.path.join(root, ".keel")
    for sub, kind in (("", "description"), ("plan", "plan"), ("atlas", "atlas"), ("sheet", "sheet")):
        d = os.path.join(k, sub)
        try:
            names = sorted(os.listdir(d))
        except OSError:
            continue
        for n in names:
            if n.endswith(".md") and (sub or n == "description.md"):
                out[os.path.join(".keel", sub, n) if sub else ".keel/description.md"] = (kind, _read(os.path.join(d, n))[:200_000])
    for n in ("CLAUDE.md", "AGENTS.md"):
        t = _read(os.path.join(root, n))
        if t.strip():
            out[n] = ("rules", t[:200_000])
    m = memory_folder(root)
    if m:
        for n in sorted(os.listdir(m)):
            if n.endswith(".md"):
                out["memory/" + n] = ("memory", _read(os.path.join(m, n))[:50_000])
    return out


def send_docs(root: str, cfg: dict | None = None, force: bool = False) -> int:
    """Send what changed since the last time (a list of hashes is kept per folder). Returns documents sent."""
    import hashlib
    cfg = cfg or client.config()
    glob_ = root == "~"
    docs = ({"CLAUDE.md": ("rules-global", _read(os.path.expanduser("~/.claude/CLAUDE.md"))[:200_000])} if glob_
            else project_docs(root))
    if not glob_ and not any(k == "plan" or k == "atlas" for k, _ in docs.values()):
        return 0                                           # a folder without plan or atlas is not shown as a project
    sums = {p: hashlib.md5(t.encode()).hexdigest() for p, (_, t) in docs.items()}
    mark = os.path.join(client.STATE_DIR, "docs-" + hashlib.md5(root.encode()).hexdigest()[:12] + ".json")
    try:
        old = {} if force else json.loads(_read(mark) or "{}")
    except ValueError:
        old = {}
    changed = [p for p in docs if old.get(p) != sums[p]]
    if not changed and set(old) == set(sums):
        return 0
    name = "global" if glob_ else os.path.basename(root.rstrip("/"))
    out = client.post("/docs", {"folder": root, "name": name, "project": "" if glob_ else client.project_for(root, cfg),
                                "docs": [{"path": p, "kind": docs[p][0], "text": docs[p][1]} for p in changed],
                                "present": list(docs)}, cfg=cfg, timeout=60.0)
    if "error" in out:
        print(f"keel: documents not sent ({out['error']})", file=sys.stderr)
        return 0
    try:
        os.makedirs(client.STATE_DIR, exist_ok=True)
        open(mark, "w").write(json.dumps(sums))
    except OSError:
        pass
    return len(changed)


def sync_docs() -> None:
    """Every project folder this machine knows (the folder list in ~/.config/keel/config.json, and the folders that
    hold a .keel), plus the global rules file."""
    cfg = client.config()
    roots = {os.path.dirname(keel_dir(f)) for f in (cfg.get("projects") or {})}
    for parent in {os.path.dirname(r) for r in roots}:     # their neighbours that keep .keel documents too
        try:
            roots |= {os.path.join(parent, n) for n in os.listdir(parent) if os.path.isdir(os.path.join(parent, n, ".keel"))}
        except OSError:
            pass
    n = send_docs("~", cfg)
    for r in sorted(roots):
        n += send_docs(r, cfg)
    print(f"keel: {n} documents sent from {len(roots)} folders", flush=True)


def import_history() -> None:
    """PAST SESSIONS SEARCHABLE FROM THE FIRST DAY (founder 2026-12-02): every Claude Code session already on this
    machine (~/.claude/projects/<folder>/<session>.jsonl) is sent to Keel's history the way the stop hook sends a
    live one, oldest first, each under the project of the folder it ran in. Its place is kept per session, so running
    it again sends only what is new, and Keel itself skips a turn it already holds."""
    import glob
    import time
    files = sorted(glob.glob(os.path.expanduser("~/.claude/projects/*/*.jsonl")), key=os.path.getmtime)
    print(f"keel: {len(files)} Claude Code sessions on this machine", flush=True)
    t0 = time.time()
    for n, path in enumerate(files, 1):
        cwd = ""
        try:
            with open(path, encoding="utf-8", errors="replace") as f:
                for line in f:
                    if '"cwd"' in line:
                        cwd = (json.loads(line).get("cwd") or "")
                        if cwd:
                            break
        except (OSError, ValueError):
            continue
        if not cwd:
            continue
        stop({"session_id": os.path.basename(path)[:-6], "transcript_path": path, "cwd": cwd})
        if n % 25 == 0 or n == len(files):
            print(f"keel: {n} of {len(files)} sessions sent ({int(time.time() - t0)} s)", flush=True)
    print("keel: the past sessions are in Keel's history; they become searchable by meaning as Keel indexes them",
          flush=True)


def main() -> int:
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "import-history":
        import_history()
        return 0
    if cmd == "sync-docs":
        sync_docs()
        return 0
    try:
        event = json.loads(sys.stdin.read() or "{}")
    except ValueError:
        event = {}
    d = memory_dir(event)
    if cmd == "pre-compact":
        f = standing_files(d)
        files = ("\nThe files that exist now: " + ", ".join(f) + ". Name the part or product as these files do.\n") if f else "\n"
        print(PRE.format(files=files))
    elif cmd == "session-start":
        if event.get("source") == "compact":
            print(POST.format(dir=d))
    elif cmd == "stop":
        stop(event)
        # THE LAST REPLY (2026-12-01): when Stop fires, the turn's final reply is often not in the session record
        # yet, so it was stored only at the NEXT turn's stop, and the last reply of a session that then sat idle
        # was missing from Keel (seen on five sessions, the same under the old Brain client). A second look a few
        # seconds later, in a process of its own so the session is not held up, stores it.
        import subprocess
        subprocess.Popen([sys.executable, os.path.abspath(__file__), "stop-late"], stdin=subprocess.PIPE,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True
                         ).stdin.write(json.dumps(event).encode())
    elif cmd == "stop-late":
        import time
        time.sleep(5)
        stop(event)
    elif cmd == "prompt":
        prompt(event)
    else:
        print(f"keel hook: unknown command {cmd!r}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:  # noqa: BLE001 - a hook must never break the session; the fault is said on stderr
        print(f"keel hook failed: {type(e).__name__}: {e}", file=sys.stderr)
        sys.exit(0)
