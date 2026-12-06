#!/usr/bin/env python3
"""Keel's helper on the person's machine for the apps that have no hooks of their own to sit in: Hermes, Grok Build,
Pi and the DeepSeek harness. Standard library only; each app's install command puts this one file in
~/.local/share/keel/appsync.py and lists the app in ~/.config/keel/appsync.json.

    appsync.py history <app>   the app's sessions from BEFORE it was connected go to Keel's history (founder
                               2026-12-02: "past sessions searchable from the first day"). What comes after the
                               install is recorded by Keel's model door, so only earlier turns are sent. Safe to
                               run again: it keeps how far each session was sent.
    appsync.py docs            every listed app's rules files and own memory, and the .keel documents of the
                               folders those apps worked in, go to the settings page's Projects tab (founder
                               2026-12-03). Only what changed is sent.
    appsync.py schedule        `docs` every 15 minutes: a systemd user timer on Linux, a scheduled task on Windows,
                               a LaunchAgent on macOS.
    appsync.py unschedule

Nothing here ever raises into the app: a failure is one line on stderr."""
from __future__ import annotations

import glob
import hashlib
import json
import os
import re
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

HOME = os.path.expanduser("~")
CONFIG = os.path.join(HOME, ".config", "keel", "appsync.json")
STATE_DIR = os.path.join(HOME, ".local", "state", "keel")
TEXT_CAP, MAX_TURNS, MAX_CHARS = 200_000, 40, 400_000
_GENERIC = {"src", "tmp", "temp", "app", "code", "work", "home", "projects", "repo", "build"}


def config() -> dict:
    try:
        c = json.load(open(CONFIG, encoding="utf-8"))
    except (OSError, ValueError):
        c = {}
    c.setdefault("url", "http://127.0.0.1:8700")
    c.setdefault("apps", {})
    return c


def post(cfg: dict, app: str, path: str, body: dict, timeout: float = 60.0) -> dict:
    try:
        key = open(os.path.expanduser(cfg["apps"][app]["key_file"])).read().strip()
    except (OSError, KeyError) as e:
        return {"error": f"no key file ({e})"}
    req = urllib.request.Request(cfg["url"].rstrip("/") + path, json.dumps(body).encode(),
                                 {"Content-Type": "application/json", "Authorization": f"Bearer {key}"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        return {"error": f"HTTP {e.code}: {e.read().decode('utf-8', 'replace')[:200]}"}
    except (urllib.error.URLError, OSError, ValueError) as e:
        return {"error": f"{type(e).__name__}: {str(e)[:200]}"}


def norm(folder: str) -> str:
    """One spelling per folder, as Keel's model door writes it: forward slashes, an upper-case Windows drive."""
    f = (folder or "").replace("\\", "/").rstrip("/")
    return f[0].upper() + f[1:] if re.match(r"^[a-zA-Z]:/", f) else f


def project_for(folder: str) -> str:
    """The project a folder files under when Keel's own folder list does not name it: the folder's last part."""
    path = norm(folder)
    while path and path != "/":
        name = re.sub(r"[^a-z0-9_]", "_", path.rsplit("/", 1)[-1].lower()).strip("_")[:32]
        if name and name not in _GENERIC and name[0].isalpha():
            return name
        path = path.rsplit("/", 1)[0] if "/" in path else ""
    return "general"


def iso(t) -> str:
    """A time as the app wrote it (seconds or milliseconds since 1970, or ISO text) as ISO text in UTC; '' if none."""
    if isinstance(t, (int, float)) and t > 0:
        return datetime.fromtimestamp(t / 1000 if t > 1e11 else t, timezone.utc).isoformat()
    if isinstance(t, str) and t.strip():
        s = t.strip()
        if re.fullmatch(r"\d+(\.\d+)?", s):
            return iso(float(s))
        try:
            d = datetime.fromisoformat(s.replace("Z", "+00:00"))
        except ValueError:
            return ""
        return (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).astimezone(timezone.utc).isoformat()
    return ""


def text_of(content) -> str:
    """A message's own words: a string, or the text parts of a list (tool calls, images and thinking are left out)."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        out = []
        for p in content:
            if isinstance(p, str):
                out.append(p)
            elif isinstance(p, dict) and p.get("type") in ("text", "input_text", "output_text") and isinstance(p.get("text"), str):
                out.append(p["text"])
        return "\n".join(x for x in out if x)
    return ""


def _read(path: str, cap: int = 200_000) -> str:
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read(cap)
    except OSError:
        return ""


def _jsonl(path: str):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.strip()
                if line:
                    try:
                        d = json.loads(line)
                    except ValueError:
                        continue
                    if isinstance(d, dict):
                        yield d
    except OSError:
        return


# ---- each app: where it lives, its past sessions, its rules and memory ------------------------------------------------
# A reader yields (session id, working folder or "", [(role, text, time as ISO or ""), ...], the session file's mtime).
def _md_dir(d: str, prefix: str, kind: str, cap: int = 60) -> dict:
    out = {}
    try:
        names = sorted(n for n in os.listdir(d) if n.lower().endswith(".md"))[:cap]
    except OSError:
        return out
    for n in names:
        out[prefix + n] = (kind, _read(os.path.join(d, n), 50_000))
    return out


def _first(root: str, names: tuple, kind: str) -> dict:
    """The first of these files that exists in the folder (an app reads one of them, in this order)."""
    for n in names:
        t = _read(os.path.join(root, n))
        if t.strip():
            return {n: (kind, t)}
    return {}


# Hermes: <home>/state.db (SQLite; tables sessions and messages), SOUL.md, memories/MEMORY.md and USER.md.
def hermes_home() -> str:
    h = (os.environ.get("HERMES_HOME") or "").strip()
    if h:
        return os.path.expanduser(os.path.expandvars(h))
    return os.path.join(os.environ.get("LOCALAPPDATA") or HOME, "hermes") if os.name == "nt" else os.path.join(HOME, ".hermes")


_H_SKIP = {"hidden", "failed_turn", "internal_notification", "process_complete", "async_delegation_complete"}
_H_SYNTH = ("[CONTEXT COMPACTION", "[System:", "[System note:", "[SYSTEM]", "[Runtime note:", "[IMPORTANT: Background process")


def hermes_sessions(home: str, folders_only: bool = False):
    for root in [home] + sorted(glob.glob(os.path.join(home, "profiles", "*"))):
        db = os.path.join(root, "state.db")
        if not os.path.isfile(db):
            continue
        try:
            con = sqlite3.connect("file:" + urllib.parse.quote(db.replace("\\", "/")) + "?mode=ro", uri=True, timeout=5)
            con.row_factory = sqlite3.Row
            cols = {r[1] for r in con.execute("PRAGMA table_info(sessions)")}
            mcols = {r[1] for r in con.execute("PRAGMA table_info(messages)")}
            pick = ", ".join(c if c in cols else f"NULL AS {c}" for c in ("id", "cwd", "git_repo_root", "started_at"))
            mpick = ", ".join(c if c in mcols else f"NULL AS {c}" for c in
                              ("role", "content", "tool_calls", "timestamp", "display_kind", "_compressed_summary", "active", "compacted"))
            for s in con.execute(f"SELECT {pick} FROM sessions ORDER BY started_at").fetchall():
                cwd = s["cwd"] or s["git_repo_root"] or ""
                if folders_only:
                    yield s["id"], cwd, [], s["started_at"] or 0
                    continue
                turns, last = [], s["started_at"] or 0
                for m in con.execute(f"SELECT {mpick} FROM messages WHERE session_id = ? AND role IN ('user','assistant') "
                                     "ORDER BY timestamp, id", (s["id"],)):
                    if m["_compressed_summary"] or m["display_kind"] in _H_SKIP:
                        continue
                    if m["active"] == 0 and not m["compacted"]:          # undone or replaced
                        continue
                    c = m["content"] or ""
                    if c.startswith("\x00json:"):
                        try:
                            c = text_of(json.loads(c[6:]))
                        except ValueError:
                            pass
                    c = c.strip()
                    if not c or c.startswith(_H_SYNTH) or (m["role"] == "assistant" and m["tool_calls"]):
                        continue
                    turns.append((m["role"], c, iso(m["timestamp"])))
                    last = max(last, m["timestamp"] or 0)
                yield s["id"], cwd, turns, last
            con.close()
        except sqlite3.Error as e:
            print(f"keel: hermes: {db} not read ({e})", file=sys.stderr)


def hermes_rules(home: str) -> dict:
    out = {"SOUL.md": ("rules-global", _read(os.path.join(home, "SOUL.md")))}
    for n in ("MEMORY.md", "USER.md"):
        out["memories/" + n] = ("memory-global", _read(os.path.join(home, "memories", n), 50_000))
    return out


def hermes_project(home: str, folder: str) -> dict:
    return _first(folder, (".hermes.md", "HERMES.md"), "rules")


# Grok Build: <home>/sessions/<encoded folder>/<session>/updates.jsonl with summary.json; rules/*.md; memory-v2/.
def grok_home() -> str:
    h = (os.environ.get("GROK_HOME") or "").strip()
    return os.path.expanduser(h) if h else os.path.join(HOME, ".grok")


def grok_sessions(home: str, folders_only: bool = False):
    for sdir in sorted(glob.glob(os.path.join(home, "sessions", "*", "*", ""))):
        upd = os.path.join(sdir, "updates.jsonl")
        if not os.path.isfile(upd):
            continue
        sid, cwd, group = os.path.basename(sdir.rstrip("/\\")), "", os.path.dirname(sdir.rstrip("/\\"))
        try:
            info = json.loads(_read(os.path.join(sdir, "summary.json"), 2_000_000) or "{}").get("info") or {}
            sid, cwd = info.get("id") or sid, info.get("cwd") or ""
        except ValueError:
            pass
        if not cwd:
            cwd = _read(os.path.join(group, ".cwd")).strip() or urllib.parse.unquote(os.path.basename(group))
        mtime = os.path.getmtime(upd)
        if folders_only:
            yield sid, cwd, [], mtime
            continue
        turns, prev, start = [], None, 0
        for o in _jsonl(upd):
            p = o.get("params") or {}
            u = p.get("update") or {}
            kind = u.get("sessionUpdate")
            if kind == "turn_completed":                 # of the agent's messages in a turn, the last is the reply
                replies = [i for i in range(start, len(turns)) if turns[i][0] == "assistant"]
                for i in reversed(replies[:-1]):
                    del turns[i]
                start = len(turns)
            if kind not in ("user_message_chunk", "agent_message_chunk"):
                prev = None
                continue
            c = u.get("content") or {}
            text = c.get("text", "") if isinstance(c, dict) and c.get("type") == "text" else ""
            us = o.get("timestamp_us")
            ts = iso(us / 1e6 if us else o.get("timestamp") or 0)
            role = "user" if kind == "user_message_chunk" else "assistant"
            key = (kind, (p.get("_meta") or {}).get("promptId"))
            if key == prev and turns and turns[-1][0] == role:           # pieces of one message
                turns[-1] = (role, turns[-1][1] + text, turns[-1][2])
            elif text.strip():
                turns.append((role, text, ts))
            prev = key
        yield sid, cwd, [(r, re.sub(r"^<memory>.*?</memory>\s*", "", t, flags=re.S).strip(), i) for r, t, i in turns], mtime


def grok_rules(home: str) -> dict:
    out = _md_dir(os.path.join(home, "rules"), "rules/", "rules-global")
    out.update(_first(home, ("AGENTS.md", "Agents.md", "AGENT.md"), "rules-global"))
    g = os.path.join(home, "memory-v2", "global")
    out.update(_md_dir(os.path.join(g, "topics"), "memory/", "memory-global"))
    return out


def grok_project(home: str, folder: str) -> dict:
    out = _md_dir(os.path.join(folder, ".grok", "rules"), ".grok/rules/", "rules")
    slug = re.sub(r"[^a-z0-9]+", "-", os.path.basename(folder.rstrip("/\\")).lower()).strip("-")
    for d in glob.glob(os.path.join(home, "memory-v2", "workspaces", slug + "-*")):
        if re.fullmatch(re.escape(slug) + r"-[0-9a-f]{8}", os.path.basename(d)):
            out.update(_md_dir(os.path.join(d, "topics"), "memory/", "memory"))
    return out

# Pi: <agent dir>/sessions/--<folder>--/<time>_<id>.jsonl (a header line with id and cwd, then a tree of entries).
def pi_home() -> str:
    a = (os.environ.get("PI_CODING_AGENT_DIR") or "").strip()
    return os.path.expanduser(a) if a else os.path.join(HOME, ".pi", "agent")


def pi_sessions(home: str, folders_only: bool = False):
    root = os.path.expanduser((os.environ.get("PI_CODING_AGENT_SESSION_DIR") or "").strip() or os.path.join(home, "sessions"))
    for path in sorted(glob.glob(os.path.join(root, "**", "*.jsonl"), recursive=True)):
        sid, cwd, entries, order, flat = "", "", {}, [], []
        for e in _jsonl(path):
            if e.get("type") == "session":
                sid, cwd = e.get("id") or "", e.get("cwd") or ""
                if folders_only:
                    break
            elif e.get("id"):
                entries[e["id"]] = e
                order.append(e["id"])
            else:
                flat.append(e)                                  # the first format: one line after another, no tree
        if not sid:
            continue
        mtime = os.path.getmtime(path)
        if folders_only:
            yield sid, cwd, [], mtime
            continue
        chain, cur = [], order[-1] if order else None           # the branch that was live last
        while cur in entries and cur not in chain:
            chain.append(cur)
            cur = entries[cur].get("parentId")
        turns = []
        for e in [entries[i] for i in reversed(chain)] or flat:
            m = e.get("message") or {}
            if e.get("type") != "message" or m.get("role") not in ("user", "assistant"):
                continue
            if m["role"] == "assistant" and m.get("stopReason") == "toolUse":
                continue
            t = text_of(m.get("content")).strip()
            if t:
                turns.append((m["role"], t, iso(e.get("timestamp")) or iso(m.get("timestamp"))))
        yield sid, cwd, turns, mtime


def pi_rules(home: str) -> dict:
    out = _first(home, ("AGENTS.override.md", "AGENTS.md", "AGENTS.MD", "CLAUDE.md"), "rules-global")
    for n in ("SYSTEM.md", "APPEND_SYSTEM.md"):
        out[n] = ("rules-global", _read(os.path.join(home, n)))
    return out


def pi_project(home: str, folder: str) -> dict:
    return {}                                                   # Pi reads the folder's AGENTS.md, which every sender sends


# The DeepSeek harness: <home>/sessions/--<folder>--/<session>/session.v<N>.jsonl.zstd (the highest N is the live one).
def dsh_home() -> str:
    return os.path.expanduser((os.environ.get("DSH_HOME") or "").strip() or os.path.join(HOME, ".dsh"))


_ZSTD_SAID = False


# dsh writes one Zstandard frame per write, and Node 22 opens only the first frame of a file: the frames are opened
# one by one (a frame starts with 28 b5 2f fd; a cut that falls inside a frame fails and is widened to the next start).
_NODE_UNZSTD = """
const z=require('zlib'),b=require('fs').readFileSync(process.argv[1]),M=Buffer.from([0x28,0xb5,0x2f,0xfd]);
let i=0,out=[];
while(i<b.length){let j=b.indexOf(M,i+4);if(j<0)j=b.length;
 for(;;){try{out.push(z.zstdDecompressSync(b.subarray(i,j)));break}catch(e){if(j>=b.length)break;j=b.indexOf(M,j+4);if(j<0)j=b.length}}
 i=j}
process.stdout.write(Buffer.concat(out));
"""


def _unzstd(path: str) -> bytes:
    """Python reads Zstandard itself only from 3.14; before that the `zstd` program, then Node (dsh runs on it)."""
    global _ZSTD_SAID
    try:
        data = open(path, "rb").read()
    except OSError:
        return b""
    if not path.endswith(".zstd"):
        return data
    try:
        from compression import zstd
        out = b""
        while data:                                             # one frame per write; the last may be cut short
            d = zstd.ZstdDecompressor()
            try:
                out += d.decompress(data)
            except zstd.ZstdError:
                break
            if not d.eof:
                break
            data = d.unused_data
        return out
    except ImportError:
        pass
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    for cmd in (["zstd", "-dc", path],
                ["node", "-e", _NODE_UNZSTD, path]):
        try:
            r = subprocess.run(cmd, capture_output=True, timeout=120, creationflags=flags)
        except (OSError, subprocess.SubprocessError):
            continue
        if r.stdout:
            return r.stdout
    if not _ZSTD_SAID:
        _ZSTD_SAID = True
        print("keel: dsh keeps its sessions compressed with Zstandard, and this machine has no way to open them "
              "(Python 3.14, the zstd program, or Node 22.15 or newer); install one and run this again", file=sys.stderr)
    return b""


_DSH_GEN = re.compile(r"^session(?:\.v([1-9]\d*))?\.jsonl(?:\.zstd)?$")


def dsh_sessions(home: str, folders_only: bool = False):
    for sdir in sorted(glob.glob(os.path.join(home, "sessions", "*", "*", ""))):
        try:
            gens = [(int(m.group(1) or 0), n) for n in os.listdir(sdir) for m in [_DSH_GEN.match(n)] if m]
        except OSError:
            continue
        if not gens:
            continue
        path = os.path.join(sdir, max(gens)[1])
        sid, cwd, turns, sub = "", "", [], False
        for line in _unzstd(path).split(b"\n"):
            try:
                e = json.loads(line)
            except ValueError:
                continue
            if not isinstance(e, dict):
                continue
            t, d = e.get("type"), e.get("data") or {}
            if t == "session":
                sid, cwd, sub = e.get("id") or "", e.get("cwd") or "", e.get("origin") == "subagent"
                if folders_only:
                    break
                continue
            if t == "user/message":
                msg = d
                if (msg.get("source") or {}).get("kind") not in ("user", "user-question-reply"):
                    continue
            elif t == "assistant/message":
                msg = d.get("message") or {}
                if any(isinstance(b, dict) and b.get("type") == "tool-call" for b in msg.get("content") or []):
                    continue
            else:
                continue
            text = text_of(msg.get("content")).strip()
            if text:
                turns.append((msg.get("role") or "user", text, iso(e.get("time"))))
        if sid and not sub:
            yield sid, cwd, turns, os.path.getmtime(path)


def dsh_rules(home: str) -> dict:
    return {"AGENTS.md": ("rules-global", _read(os.path.join(home, "AGENTS.md")))}


def dsh_project(home: str, folder: str) -> dict:
    return _first(folder, ("AGENTS.local.md",), "rules")


APPS = {
    "hermes": {"home": hermes_home, "sessions": hermes_sessions, "rules": hermes_rules, "project": hermes_project},
    "grok": {"home": grok_home, "sessions": grok_sessions, "rules": grok_rules, "project": grok_project},
    "pi": {"home": pi_home, "sessions": pi_sessions, "rules": pi_rules, "project": pi_project},
    "dsh": {"home": dsh_home, "sessions": dsh_sessions, "rules": dsh_rules, "project": dsh_project},
}


# ---- history ----------------------------------------------------------------------------------------------------------
def history(app: str) -> int:
    cfg = config()
    me = cfg["apps"].get(app)
    if not me or app not in APPS:
        print(f"keel: {app} is not connected on this machine", file=sys.stderr)
        return 1
    before = me.get("connected") or datetime.now(timezone.utc).isoformat()
    mark = os.path.join(STATE_DIR, f"appsync-history-{app}.json")
    try:
        sent = json.loads(_read(mark) or "{}")
    except ValueError:
        sent = {}
    home = me.get("home") or APPS[app]["home"]()
    sessions = sorted(APPS[app]["sessions"](home), key=lambda s: s[3])
    print(f"keel: {len(sessions)} {app} sessions on this machine", flush=True)
    stored = total = 0
    for n, (sid, cwd, turns, mtime) in enumerate(sessions, 1):
        old = [(r, t, ts) for r, t, ts in turns
               if t.strip() and r in ("user", "assistant") and ((ts and ts < before) or (not ts and iso(mtime) < before))]
        done = int(sent.get(sid, 0))
        if len(old) <= done:
            continue
        project = project_for(cwd) if cwd else "general"
        i = done
        while i < len(old):
            chunk, size = [], 0
            while i < len(old) and len(chunk) < MAX_TURNS and size < MAX_CHARS:
                r, t, ts = old[i]
                chunk.append({"index": i, "line_type": r, "text": t[:TEXT_CAP], "timestamp": ts or iso(mtime), "embed": True})
                size += len(t)
                i += 1
            out = post(cfg, app, "/archive", {"project": project, "session_id": f"{app}-{sid}"[:120], "turns": chunk})
            if "error" in out or "stored" not in out:
                print(f"keel: turns not stored, run this again later ({out.get('error') or out})", file=sys.stderr)
                _save(mark, sent)
                return 1
            stored += out["stored"]
            total += len(chunk)
            sent[sid] = i
        if n % 25 == 0:
            _save(mark, sent)
            print(f"keel: {n} of {len(sessions)} sessions looked at, {total} turns sent", flush=True)
    _save(mark, sent)
    print(f"keel: {total} earlier turns of {app} sent, {stored} new in Keel's history; they become searchable by "
          f"meaning as Keel indexes them", flush=True)
    return 0


def _save(path: str, data) -> None:
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f)
    except OSError:
        pass


# ---- documents --------------------------------------------------------------------------------------------------------
def keel_docs(root: str) -> dict:
    """The folder's .keel documents and its AGENTS.md: the same paths and kinds Claude Code's hook sends."""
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
                out[".keel/" + (sub + "/" if sub else "") + n] = (kind, _read(os.path.join(d, n)))
    t = _read(os.path.join(root, "AGENTS.md"))
    if t.strip():
        out["AGENTS.md"] = ("rules", t)
    return out


def _send(cfg: dict, app: str, folder: str, name: str, project: str, docs: dict) -> int:
    sums = {p: hashlib.md5(t.encode()).hexdigest() for p, (_, t) in docs.items()}
    mark = os.path.join(STATE_DIR, "appsync-docs-" + app + "-" + hashlib.md5(folder.encode()).hexdigest()[:12] + ".json")
    try:
        old = json.loads(_read(mark) or "{}")
    except ValueError:
        old = {}
    changed = [p for p in docs if old.get(p) != sums[p]]
    if not changed and set(old) == set(sums):
        return 0
    out = post(cfg, app, "/docs", {"folder": folder, "name": name, "project": project, "app": app,
                                   "docs": [{"path": p, "kind": docs[p][0], "text": docs[p][1]} for p in changed],
                                   "present": list(docs)})
    if "error" in out:
        print(f"keel: documents not sent ({out['error']})", file=sys.stderr)
        return 0
    _save(mark, sums)
    return len(changed)


def docs() -> int:
    cfg = config()
    n = 0
    for app, me in cfg["apps"].items():
        if app not in APPS:
            continue
        home = me.get("home") or APPS[app]["home"]()
        try:
            own = {f"{app}:{p}": v for p, v in APPS[app]["rules"](home).items() if v[1].strip()}
            n += _send(cfg, app, "~", "global", "", own)
            folders = set(me.get("folders") or [])
            for _sid, cwd, _turns, _m in APPS[app]["sessions"](home, folders_only=True):
                if cwd:
                    folders.add(cwd)
            for folder in sorted(folders):
                if not os.path.isdir(os.path.join(folder, ".keel")):
                    continue
                d = keel_docs(folder)
                if not any(k in ("plan", "atlas") for k, _ in d.values()):
                    continue                               # a folder without plan or atlas is not shown as a project
                d.update({f"{app}:{p}": v for p, v in APPS[app]["project"](home, folder).items() if v[1].strip()})
                n += _send(cfg, app, norm(folder), os.path.basename(folder.rstrip("/\\")), project_for(folder), d)
        except Exception as e:  # noqa: BLE001 - one app's trouble never stops the others
            print(f"keel: {app}: documents not sent ({type(e).__name__}: {e})", file=sys.stderr)
    if n:
        print(f"keel: {n} documents sent", flush=True)
    return 0


# ---- the timer ----------------------------------------------------------------------------------------------------------
def schedule(on: bool = True) -> int:
    me = os.path.abspath(__file__)
    if os.name == "nt":
        if not on:
            subprocess.run(["schtasks", "/delete", "/tn", "KeelDocs", "/f"], capture_output=True)
            return 0
        pyw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
        exe = pyw if os.path.exists(pyw) else sys.executable
        r = subprocess.run(["schtasks", "/create", "/tn", "KeelDocs", "/sc", "minute", "/mo", "15", "/f",
                            "/tr", f'"{exe}" "{me}" docs'], capture_output=True, text=True)
        print("keel: scheduled task KeelDocs, every 15 minutes" if r.returncode == 0
              else f"keel: the scheduled task was not made ({(r.stderr or r.stdout).strip()[:200]})", flush=True)
        return r.returncode
    if sys.platform == "darwin":
        plist = os.path.join(HOME, "Library", "LaunchAgents", "ai.brethof.keel-docs.plist")
        subprocess.run(["launchctl", "unload", plist], capture_output=True)
        if not on:
            try:
                os.remove(plist)
            except OSError:
                pass
            return 0
        os.makedirs(os.path.dirname(plist), exist_ok=True)
        open(plist, "w").write(f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict><key>Label</key><string>ai.brethof.keel-docs</string>
<key>ProgramArguments</key><array><string>{sys.executable}</string><string>{me}</string><string>docs</string></array>
<key>StartInterval</key><integer>900</integer><key>RunAtLoad</key><true/></dict></plist>
""")
        r = subprocess.run(["launchctl", "load", plist], capture_output=True, text=True)
        print("keel: LaunchAgent ai.brethof.keel-docs, every 15 minutes" if r.returncode == 0
              else f"keel: the LaunchAgent was not loaded ({r.stderr.strip()[:200]})", flush=True)
        return r.returncode
    unit = os.path.join(HOME, ".config", "systemd", "user")
    if not on:
        subprocess.run(["systemctl", "--user", "disable", "--now", "keel-docs.timer"], capture_output=True)
        for n in ("keel-docs.timer", "keel-docs.service"):
            try:
                os.remove(os.path.join(unit, n))
            except OSError:
                pass
        return 0
    os.makedirs(unit, exist_ok=True)
    open(os.path.join(unit, "keel-docs.service"), "w").write(
        f"[Unit]\nDescription=Keel: this machine's agent rules, memory and project documents to the settings page\n\n"
        f"[Service]\nType=oneshot\nExecStart={sys.executable} {me} docs\n")
    open(os.path.join(unit, "keel-docs.timer"), "w").write(
        "[Unit]\nDescription=Keel: project documents, every 15 minutes\n\n[Timer]\nOnBootSec=2min\n"
        "OnUnitActiveSec=15min\n\n[Install]\nWantedBy=timers.target\n")
    r = subprocess.run("systemctl --user daemon-reload && systemctl --user enable --now keel-docs.timer",
                       shell=True, capture_output=True, text=True)
    print("keel: timer keel-docs.timer, every 15 minutes" if r.returncode == 0
          else f"keel: no systemd user timer here ({r.stderr.strip()[:160]}); run `{sys.executable} {me} docs` "
               f"from your own scheduler to keep the settings page's Projects tab current", flush=True)
    return 0


def main() -> int:
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "history" and len(sys.argv) > 2:
        return history(sys.argv[2])
    if cmd == "docs":
        return docs()
    if cmd == "schedule":
        return schedule(True)
    if cmd == "unschedule":
        return schedule(False)
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main())
