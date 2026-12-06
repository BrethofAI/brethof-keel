"""THE MODEL DOOR, ported from the Brain's hub (hub/modeldoor.py, proven on Grok's subscription route 2026-11-18 and
on Claude Code). Memory for any app that lets you set its model's address, on the app's own subscription sign-in.

An app is a connection (made on the settings page) and uses ONE address as its model's base URL:

    http://<keel>/model/<connection key>/<service>/v1

Every byte goes through to the real model service, the app's own Authorization header included, untouched and
never kept, except that on a chat call the door

  - adds Keel's block to each NEW user message before the model reads it: the rule and skill that match it and
    pointers to the knowledge tables that cover its subject (the same block the Claude Code prompt hook prints,
    with the same 20-turn rotation). Agents call the model many times per message; the same block is re-attached
    on every later call, so the prompt stays stable;
  - archives the turn (the person's own words and the model's final answer) once the model answers without
    asking for a tool;
  - CATCHES COMPACT ON THE WIRE: when the call is the app's own request to summarise the conversation, the
    TO FILE lines are added to it, so the summary carries what must be filed (founder 2026-11-28/29: an app whose
    compact can be caught this way is supported).

This is how an app whose hooks cannot add text to a prompt (Grok Build) gets the block at all.

Formats: OpenAI chat/completions, OpenAI Responses (Grok's subscription route), Anthropic Messages (Claude Code).
The project comes from the working folder the agent names in its prompt; a call that names none passes through
untouched. FAIL-OPEN: Keel slow or down, a body we cannot read: the call goes through untouched.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import time

import httpx
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse
from starlette.background import BackgroundTask

from . import appitems, archive as keel_archive, connections, doorstate as store, hook_text, prompt as prompt_ctx
from . import store as pg

router = APIRouter()

# The services an app's calls go on to. The owner adds others on the
# settings page (settings key "upstream:<name>"). Base URLs WITHOUT /v1: the
# app's own path (/v1/responses, /v1/messages, ...) is kept as it is.
UPSTREAMS = {
    "grok": "https://cli-chat-proxy.grok.com",     # Grok Build / Grok App on a Grok subscription
    "xai": "https://api.x.ai",
    "anthropic": "https://api.anthropic.com",      # Claude Code, on a plan or a key
    "openai": "https://api.openai.com",
    "openrouter": "https://openrouter.ai/api",
    "ollama-cloud": "https://ollama.com",
}
HEADER = ("From Keel, the team's memory, added before this message: the rule and skill that match it and the "
          "knowledge bases that cover its subject. Not part of the user's words.")
MARK = "<memory>\n"
MEMORY_TIMEOUT_S = float(os.environ.get("KEEL_DOOR_MEMORY_TIMEOUT_S", "40"))   # the search model is waited for
UPSTREAM_TIMEOUT_S = float(os.environ.get("KEEL_DOOR_UPSTREAM_TIMEOUT_S", "900"))
QUIET_S = float(os.environ.get("KEEL_DOOR_QUIET_S", "1800"))      # a conversation this quiet is handed over
KEEP_S = float(os.environ.get("KEEL_DOOR_KEEP_S", str(7 * 86400)))
HOP = {"host", "content-length", "connection", "transfer-encoding", "keep-alive", "accept-encoding",
       "cookie", "upgrade", "te", "trailers", "proxy-authorization", "proxy-authenticate"}
HOP_OUT = HOP | {"content-encoding", "set-cookie"}
_client: httpx.AsyncClient | None = None
FOLDERS: dict[str, str] = {}                               # folder -> project, loaded from Keel's table `folder`


def log(msg: str) -> None:
    print(f"[modeldoor] {msg}", flush=True)


DDL = """
CREATE TABLE IF NOT EXISTS modeldoor_conv (
  conv TEXT PRIMARY KEY, device TEXT, project TEXT, next_index INTEGER NOT NULL DEFAULT 0,
  briefed INTEGER NOT NULL DEFAULT 0, handed INTEGER NOT NULL DEFAULT 0, last_seen REAL);
CREATE TABLE IF NOT EXISTS modeldoor_block (
  k TEXT PRIMARY KEY, conv TEXT, block TEXT NOT NULL, archived INTEGER NOT NULL DEFAULT 0, at REAL);
CREATE TABLE IF NOT EXISTS modeldoor_upstream (name TEXT PRIMARY KEY, url TEXT NOT NULL, at REAL);
"""


def ensure() -> None:
    c = store.connect()
    c.executescript(DDL)


# ── reading the request ──────────────────────────────────────────────────
def _text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(str(p.get("text", "")) for p in content
                         if isinstance(p, dict) and p.get("type") in ("text", "input_text"))
    return ""


def _with_block(content, block: str):
    if isinstance(content, str):
        return block + "\n\n" + content
    if isinstance(content, list):
        kind = next((p.get("type") for p in content if isinstance(p, dict)
                     and p.get("type") in ("text", "input_text")), "text")
        return [{"type": kind, "text": block}] + content
    return content


# A folder is a Unix path (/...) or a Windows one (C:\... or C:/...). Windows folders often hold spaces (C:\Users\John
# Smith\...), so a Windows path runs to the end of its line or quote; a Unix one stops at a space as it always has.
# Before 2026-12-01 only /... was seen: on Windows every door-based app's turn passed as a side call (no memory, not
# recorded); found by the Windows gate with Hermes.
_PATH = r"(/[^\s'\"`<>|;,]+|[A-Za-z]:[\\/][^\n\r'\"`<>|;,]*)"
_LABELLED = re.compile(r"(?im)^[\s\-*]*(?:primary\s+)?(?:workspace path|working directory|current working directory|"
                       r"cwd|workspace|project (?:root|path|directory))\s*[:=]\s*[\"'`]?" + _PATH)   # dsh quotes it
_TAGGED = re.compile(r"<(?:cwd|working_directory|workspace)>\s*([^<>\n]+?)\s*</")   # Pi: <cwd>/path</cwd>
_QUERY = re.compile(r"<user_query>\s*(.*?)\s*</user_query>", re.S)
_REMINDER = re.compile(r"<system-reminder>.*?</system-reminder>", re.S)
_PROJECT = re.compile(r"[^a-z0-9_]+")


def said_of(text: str) -> str:
    """The person's own words in a user message: inside Grok's <user_query>
    wrapper when there is one, else the message without the app's reminders."""
    m = _QUERY.search(text or "")
    if m:
        return m.group(1)
    return _REMINDER.sub("", text or "").strip()


def folder_of(messages: list) -> str:
    """The working folder the agent names (labelled lines only: the hub runs
    in a container and cannot look at the app's disk)."""
    for m in messages:
        t = _text(m.get("content"))
        for p in _LABELLED.findall(t) + _TAGGED.findall(t):
            p = _norm(p.strip().rstrip(".)]}/\\ "))
            if len(p) > 1 and p not in ("/tmp",) and (p.startswith("/") or _WIN.match(p)):
                return p
    return ""


_WIN = re.compile(r"^[A-Za-z]:/")


def _norm(p: str) -> str:
    """One spelling per folder: a Windows path with forward slashes and an upper-case drive (C:/Users/x), so the
    folder list and the project key do not depend on which slash the app wrote."""
    if re.match(r"^[A-Za-z]:[\\/]", p):
        return p[0].upper() + ":" + p[2:].replace("\\", "/")
    return p


def project_of(folder: str) -> str:
    """The project a folder files under: Keel's folder list (the longest listed folder that contains it), else
    the folder's last part as a project key."""
    best = ""
    for path, proj in FOLDERS.items():
        path_n = _norm(path)
        if (folder == path_n or folder.startswith(path_n.rstrip("/") + "/")) and len(path) > len(best):
            best = path
    if best:
        return FOLDERS[best]
    name = _PROJECT.sub("_", folder.rstrip("/").rsplit("/", 1)[-1].lower()).strip("_")
    if not name or not name[0].isalpha():
        name = "p" + name
    return name[:16].rstrip("_") or "global"


def conversation(device: str, messages: list) -> str:
    system = "".join(_text(m.get("content")) for m in messages if m.get("role") in ("system", "developer"))[:4000]
    users = [_text(m.get("content")) for m in messages if m.get("role") == "user"]
    first = next((u for u in users if _QUERY.search(u)), users[0] if users else "")
    return "md-" + hashlib.sha256((device + "\x00" + system + "\x00" + first)
                                  .encode("utf-8", "replace")).hexdigest()[:24]


def _key(conv: str, i: int, text: str) -> str:
    return conv + ":" + str(i) + ":" + hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()[:16]


# ── the memory side: Keel's own functions, run off the event loop ────────
class Memory:
    def __init__(self, a: dict):
        self.a = a

    async def block(self, conv: str, project: str, said: str, prev_user: str = "", prev_reply: str = "",
                    own: list | None = None) -> str:
        def work() -> str:
            items = []
            with pg.connection() as conn:
                cur = conn.cursor()
                cur.execute("SELECT items FROM project_items WHERE project = %s;", [project])
                r = cur.fetchone()
                if r and isinstance(r[0], list):
                    items = r[0]
            # THE APP'S OWN RULES AND SKILLS (founder 2026-12-02: "rules and skills have to work"): read from the
            # call itself (keel/appitems.py); the stored copy above is only what Claude Code sent for this project.
            known = {i.get("text") for i in items if isinstance(i, dict)}
            items = items + [i for i in (own or []) if i["text"] not in known]
            if len(said.strip()) < 25 and not prev_reply.strip():   # "yes, go on" means something only after a reply
                return ""
            lines = hook_text.lines_for(prompt_ctx.context(said[:6000], project, items, conv, prev_reply[-20000:],
                                                           prev_user[-6000:]))
            return (MARK + HEADER + "\n" + "\n".join(lines) + "\n</memory>") if lines else ""
        return await asyncio.to_thread(work)

    async def archive(self, conv: str, project: str, said: str, answer: str) -> None:
        row = await store.fetchone("SELECT next_index FROM modeldoor_conv WHERE conv = ?", (conv,))
        i = int(row[0]) if row else 0
        turns = []
        if said.strip():
            turns.append({"index": i, "line_type": "user", "text": said, "embed": True}); i += 1
        if answer.strip():
            turns.append({"index": i, "line_type": "assistant", "text": answer, "embed": True}); i += 1
        if not turns:
            return
        # the turn numbers are reserved FIRST: a door that dies mid-call must not have the next turn reuse them
        await store.execute("UPDATE modeldoor_conv SET next_index = ? WHERE conv = ?", (i, conv))
        try:
            await asyncio.to_thread(keel_archive.archive_turns, project, conv, turns)
        except Exception as e:                                       # noqa: BLE001 - said, never fatal
            log(f"archive of {conv} failed: {type(e).__name__}: {str(e)[:160]}")


async def _conv_row(conv: str, device: str, project: str) -> None:
    await store.execute(
        "INSERT INTO modeldoor_conv (conv, device, project, last_seen) VALUES (?,?,?,?) "
        "ON CONFLICT (conv) DO UPDATE SET last_seen = excluded.last_seen, handed = 0",
        (conv, device, project, time.time()))


_SIDE_CALL = re.compile(r"\s*(Write a short session title for the user message below|"
                        r"Generate a (short |concise )?title for (this|the) (conversation|chat|session))", re.I)


def _without_block(text: str) -> str:
    """The text with Keel's own block taken off its front."""
    if text.startswith(MARK):
        end = text.find("</memory>")
        if end >= 0:
            return text[end + len("</memory>"):].lstrip()
    return text


def previous_exchange(msgs: list, users: list, i: int) -> tuple[str, str]:
    """(the person's message before msgs[i], the assistant's text between it and msgs[i]); Keel's block taken off."""
    before = [u for u in users if u < i]
    if not before:
        return "", ""
    j = before[-1]
    reply = "\n\n".join(_text(m.get("content")) for m in msgs[j + 1:i]
                         if isinstance(m, dict) and m.get("role") == "assistant").strip()
    return _without_block(said_of(_text(msgs[j].get("content")))), reply


async def prepare(mem: Memory, device: str, msgs: list) -> tuple | None:
    """Attach the memory to the user messages of a chat (msgs, edited in
    place). Returns what to archive once the answer is final:
    (conv, project, said, key) — or None."""
    if not isinstance(msgs, list) or not msgs:
        return None
    folder = folder_of(msgs)
    if catch_compact(msgs):
        log("a compaction request went through: the TO FILE lines were added")
        return None                       # the app's own summary call: steered, never archived as a turn
    if not folder:
        capture(msgs, "no folder")
        return None                       # NO FOLDER, NO MEMORY: an app's side call
    project = project_of(folder)
    conv = conversation(device, msgs)
    capture_system(conv, msgs)
    await _conv_row(conv, device, project)
    users = [i for i, m in enumerate(msgs) if isinstance(m, dict) and m.get("role") == "user"]
    marked = [i for i in users if _QUERY.search(_text(msgs[i].get("content")))]
    if marked:
        users = marked
    users = [i for i in users if said_of(_text(msgs[i].get("content"))).strip()]
    if users and _SIDE_CALL.match(said_of(_text(msgs[users[-1]].get("content")))):
        capture(msgs, "an app's side call")
        return None                       # e.g. the Grok app asking for a session title: never a turn
    if not users:
        capture(msgs, "no person's words")
        return None
    last = users[-1]
    # only a reply (assistant, tool) after the person's words makes this an old
    # turn; Claude Code 2.1.325 sends its environment as a system message AFTER
    # the question (2026-11-18: read as a tool loop, so no memory was fetched)
    new_turn = all(isinstance(m, dict) and m.get("role") in ("user", "system", "developer")
                   for m in msgs[last + 1:])
    pending = None
    for i in users:
        said = said_of(_text(msgs[i].get("content")))
        if said.startswith(MARK):
            continue
        k = _key(conv, i, said)
        row = await store.fetchone("SELECT block FROM modeldoor_block WHERE k = ?", (k,))
        block = row[0] if row else None
        if i == last and new_turn:
            if block is None:
                try:
                    pu, pr = previous_exchange(msgs, users, i)
                    own = appitems.with_keel_skills(appitems.from_messages(msgs, _text))
                    block = await asyncio.wait_for(mem.block(conv, project, said, pu, pr, own),
                                                   timeout=MEMORY_TIMEOUT_S + 2)
                except asyncio.TimeoutError:
                    block = ""
                    log(f"memory for {conv} ran out of time — the message goes without it")
                await store.execute("INSERT OR REPLACE INTO modeldoor_block (k, conv, block, at) VALUES (?,?,?,?)",
                                    (k, conv, block, time.time()))
            pending = (conv, project, said, k)          # a retry of the same message still archives
        if block:
            msgs[i] = dict(msgs[i], content=_with_block(msgs[i].get("content"), block))
    if pending is None and not new_turn:
        # msgs[last] carries Keel's block by now (attached in the loop above): the person's words are what
        # follows it. Without this the block itself was archived as the start of the person's message
        # (seen 2026-12-01 on the first Hermes turn that used a tool).
        said = _without_block(said_of(_text(msgs[last].get("content"))))
        pending = (conv, project, said, _key(conv, last, said))   # a tool loop: archived when it ends
    return pending


def view_responses(body: dict) -> tuple[list, int]:
    """Responses' `input` as chat messages (a tool item is a non-user turn)."""
    items = body.get("input")
    view = []
    for it in items if isinstance(items, list) else []:
        if isinstance(it, dict) and it.get("type", "message") == "message":
            view.append({"role": it.get("role"), "content": it.get("content")})
        else:
            view.append({"role": "tool", "content": ""})
    shift = 0
    if isinstance(body.get("instructions"), str) and body["instructions"]:
        view.insert(0, {"role": "system", "content": body["instructions"]})
        shift = 1
    return view, shift


def view_anthropic(body: dict) -> list:
    """Anthropic Messages as chat messages: the system prompt first; a user
    message that carries tool results is a tool turn, not the person."""
    view = []
    sysp = body.get("system")
    if sysp:
        view.append({"role": "system", "content": sysp if isinstance(sysp, str) else _text(sysp)})
    for m in body.get("messages") or []:
        if not isinstance(m, dict):
            view.append({"role": "tool", "content": ""})
            continue
        c = m.get("content")
        if m.get("role") == "user" and isinstance(c, list) and any(
                isinstance(p, dict) and p.get("type") == "tool_result" for p in c):
            view.append({"role": "tool", "content": ""})
        else:
            view.append({"role": m.get("role"), "content": c})
    return view


_bodies: dict = {}


def capture_body(device: str, path: str, body: dict) -> None:
    """KEEL_DOOR_CAPTURE_SYSTEM=1: the first three whole requests of each app connection, to /data/door/system/."""
    if not CAPTURE_SYSTEM or _bodies.get(device, 0) >= 3:
        return
    _bodies[device] = _bodies.get(device, 0) + 1
    try:
        os.makedirs("/data/door/system", exist_ok=True)
        with open(f"/data/door/system/body-{device}-{_bodies[device]}.json", "w") as f:
            json.dump({"path": path, "body": body}, f, ensure_ascii=False, indent=1)
    except Exception:                                                # noqa: BLE001 - a diagnostic, never fatal
        pass


async def prepare_body(mem: Memory, device: str, path: str, body: dict) -> tuple | None:
    capture_body(device, path, body)
    if path.endswith("/chat/completions"):
        return await prepare(mem, device, body.get("messages"))
    if path.endswith("/responses"):
        view, shift = view_responses(body)
        before = [v.get("content") for v in view]
        pending = await prepare(mem, device, view)
        for i, it in enumerate(body.get("input") or []):
            v = view[i + shift]
            if isinstance(it, dict) and it.get("type", "message") == "message" and v.get("content") is not before[i + shift]:
                it["content"] = v["content"]
        return pending
    if path.endswith("/messages"):
        view = view_anthropic(body)
        shift = 1 if body.get("system") else 0
        before = [v.get("content") for v in view]
        pending = await prepare(mem, device, view)
        for i, m in enumerate(body.get("messages") or []):
            v = view[i + shift]
            if isinstance(m, dict) and v.get("content") is not before[i + shift]:
                m["content"] = v["content"]
        return pending
    return None


# ── compact, caught on the wire ──────────────────────────────────────────
# The app asks its model to summarise the conversation; that request passes here. What it looks like differs per
# app, so it is recognised by text: KEEL_COMPACT_RE, a regular expression tried on the LAST message and on the
# system prompt. The default knows Claude Code's request; an app's own wording is added once it has been seen
# (KEEL_DOOR_CAPTURE=1 writes the head of every call that is not a person's turn to /data/door/door_capture.log).
COMPACT_RE = re.compile(os.environ.get(
    "KEEL_COMPACT_RE",
    r"(create a detailed summary of the conversation so far|summar(y|ize|ise) (of )?(the|this) conversation"
    r"|compact(ing|ion)? (the|this) conversation|conversation (history )?summary"
    r"|turns to summari[sz]e|creating a context checkpoint"                       # Hermes Agent
    r"|a conversation to summari[sz]e|context checkpoint summary|incorporate into the existing summary"   # Pi
    r"|acting as a compaction engine|condense the conversation)"), re.I)                               # DeepSeek dsh
CAPTURE = os.environ.get("KEEL_DOOR_CAPTURE", "") == "1"


def capture(msgs: list, why: str) -> None:
    if not CAPTURE:
        return
    try:
        last = next((m for m in reversed(msgs) if isinstance(m, dict)), {})
        sysm = next((m for m in msgs if isinstance(m, dict) and m.get("role") in ("system", "developer")), {})
        with open("/data/door/door_capture.log", "a") as f:
            f.write(json.dumps({"at": time.strftime("%F %T"), "why": why, "messages": len(msgs),
                                "system_head": _text(sysm.get("content"))[:300], "last_role": last.get("role"),
                                "last_head": _text(last.get("content"))[:600], "last_tail": _text(last.get("content"))[-300:]},
                               ensure_ascii=False) + "\n")
    except Exception:                                                # noqa: BLE001 - a diagnostic, never fatal
        pass


CAPTURE_SYSTEM = os.environ.get("KEEL_DOOR_CAPTURE_SYSTEM", "") == "1"
_captured: set = set()


def capture_system(conv: str, msgs: list) -> None:
    """KEEL_DOOR_CAPTURE_SYSTEM=1: the whole system prompt of each conversation's first turn, to
    /data/door/system/<conv>.txt, for building the readers that take an app's own rules and skills from it."""
    if not CAPTURE_SYSTEM or conv in _captured:
        return
    _captured.add(conv)
    try:
        os.makedirs("/data/door/system", exist_ok=True)
        text = "\n\n=====\n\n".join(_text(m.get("content")) for m in msgs
                                    if isinstance(m, dict) and m.get("role") in ("system", "developer"))
        with open(f"/data/door/system/{conv}.txt", "w") as f:
            f.write(text)
    except Exception:                                                # noqa: BLE001 - a diagnostic, never fatal
        pass


def catch_compact(msgs: list) -> bool:
    """If this call is the app's request to summarise the conversation, add the TO FILE lines to it."""
    idx = [i for i, m in enumerate(msgs) if isinstance(m, dict) and m.get("role") in ("user", "system", "developer")]
    if not idx:
        return False
    last = idx[-1]
    sysi = next((i for i in idx if msgs[i].get("role") in ("system", "developer")), None)
    hit = last if COMPACT_RE.search(_text(msgs[last].get("content"))[-6000:]) else (
        sysi if sysi is not None and len(msgs) > 4 and COMPACT_RE.search(_text(msgs[sysi].get("content"))[:3000])
        and "TO FILE" not in _text(msgs[sysi].get("content")) else None)
    if hit is None or "TO FILE" in _text(msgs[hit].get("content")):
        return False
    c = msgs[hit].get("content")
    add = "\n\n" + hook_text.PRE.format(files="\n")
    if isinstance(c, str):
        msgs[hit] = dict(msgs[hit], content=c + add)
    elif isinstance(c, list):
        kind = next((p.get("type") for p in c if isinstance(p, dict) and p.get("type") in ("text", "input_text")), "text")
        msgs[hit] = dict(msgs[hit], content=c + [{"type": kind, "text": add}])
    else:
        return False
    return True


# ── reading the answer ───────────────────────────────────────────────────
def read_piece(line: str, stream: bool, answer: list, final):
    """Collect the answer's text and whether the turn is over, from one line
    of the model's reply (an SSE line when streaming, else the whole body)."""
    s = line.strip()
    if stream:
        if not s.startswith("data:") or s == "data: [DONE]":
            return final
        s = s[5:].strip()
    if not s.startswith("{"):
        return final
    try:
        d = json.loads(s)
    except ValueError:
        return final
    t = d.get("type")
    # Anthropic Messages
    if t == "content_block_delta":
        dl = d.get("delta") or {}
        if dl.get("type") == "text_delta":
            answer.append(str(dl.get("text") or ""))
        return final
    if t == "message_delta":
        sr = (d.get("delta") or {}).get("stop_reason")
        return {"tool_use": "tool_calls", None: final}.get(sr, "stop") if sr else final
    if t == "message" or (d.get("stop_reason") is not None and "content" in d):
        if not stream:
            for c in d.get("content") or []:
                if isinstance(c, dict) and c.get("type") == "text":
                    answer.append(str(c.get("text") or ""))
        sr = d.get("stop_reason")
        return "tool_calls" if sr == "tool_use" else ("stop" if sr else final)
    # OpenAI Responses
    if t == "response.output_text.delta" and isinstance(d.get("delta"), str):
        answer.append(d["delta"])
        return final
    r = d.get("response") if t in ("response.completed", "response.done") else (d if "output" in d else None)
    if isinstance(r, dict):
        out = r.get("output") or []
        if not stream and not answer:
            for it in out:
                for c in (it.get("content") or []) if isinstance(it, dict) else []:
                    if isinstance(c, dict) and c.get("type") == "output_text":
                        answer.append(str(c.get("text") or ""))
        calls = any(isinstance(it, dict) and it.get("type") in ("function_call", "custom_tool_call",
                                                                "local_shell_call") for it in out)
        return "tool_calls" if calls else "stop"
    # OpenAI chat
    for c in d.get("choices") or []:
        part = c.get("delta") if stream else c.get("message")
        if isinstance(part, dict) and isinstance(part.get("content"), str):
            answer.append(part["content"])
        if c.get("finish_reason"):
            final = c["finish_reason"]
    return final


async def _archive_once(mem: Memory, pending: tuple, answer: str) -> None:
    conv, project, said, k = pending
    n = await store.execute("UPDATE modeldoor_block SET archived = 1 WHERE k = ? AND archived = 0", (k,))
    if not n:
        row = await store.fetchone("SELECT archived FROM modeldoor_block WHERE k = ?", (k,))
        if row:
            return                        # already archived
        await store.execute("INSERT OR IGNORE INTO modeldoor_block (k, conv, block, archived, at) VALUES (?,?,?,1,?)",
                            (k, conv, "", time.time()))
    await mem.archive(conv, project, said, answer)


# ── the door ─────────────────────────────────────────────────────────────
OWNER_KEY = os.environ.get("KEEL_KEY", "")


UPSTREAM_NAME_RE = re.compile(r"^[a-z][a-z0-9-]{1,39}$")


def upstream_of(name: str) -> str:
    """A service's address: KEEL_UPSTREAM_<NAME> when set (e.g. KEEL_UPSTREAM_GROK), else one the owner added
    (an install command adds the app's own model address, e.g. a local Ollama), else the built-in list."""
    own = os.environ.get("KEEL_UPSTREAM_" + re.sub(r"[^A-Za-z0-9]", "_", name).upper(), "")
    if not own:
        row = store._run("SELECT url FROM modeldoor_upstream WHERE name = ?;", (name,), "one")
        own = row[0] if row else ""
    return (own or UPSTREAMS.get(name, "")).rstrip("/")


def upstream_set(name: str, url: str) -> dict:
    """Add or change a model service the door forwards to. The URL is the base, WITHOUT /v1."""
    name = (name or "").strip().lower()
    url = (url or "").strip().rstrip("/")
    if not UPSTREAM_NAME_RE.match(name):
        raise ValueError("a service's name is 2-40 characters: lower-case letters, digits and -, starting with a letter")
    if name in UPSTREAMS:
        raise ValueError(f"'{name}' is a built-in service; pick another name")
    if not re.match(r"^https?://[^/\s]+", url):
        raise ValueError("the address starts with http:// or https://")
    if url.endswith("/v1"):
        url = url[:-3]
    store._run("INSERT INTO modeldoor_upstream (name, url, at) VALUES (?, ?, ?) ON CONFLICT (name) DO UPDATE "
               "SET url = excluded.url, at = excluded.at;", (name, url, time.time()), "n")
    return {"name": name, "url": url}


def _model_ids(url: str, timeout: float = 4.0) -> list[str] | None:
    """The model names a service lists at /v1/models; [] when it answers something else; None when it cannot be reached."""
    try:
        r = httpx.get(url.rstrip("/") + "/v1/models", timeout=timeout)
    except Exception:  # noqa: BLE001
        return None
    try:
        data = r.json()
        return [str(m.get("id")) for m in (data.get("data") or data.get("models") or []) if isinstance(m, dict) and m.get("id")]
    except Exception:  # noqa: BLE001
        return []


def upstream_checked(name: str, url: str, models: list[str] | None = None) -> dict:
    """Add a service only if Keel reaches it FROM HERE (an install command asks this way for a model server on its
    own machine). A server that listens only on its machine's 127.0.0.1 is out of a container's reach; before
    this check the service was added anyway and every call through it failed (studio, 2026-12-05, Pi with a
    llama.cpp server published on loopback). When it is not reached: a service Keel already has that lists one of
    the same models is the same server by another road, and is given back; else nothing is added and the reason
    is said."""
    target = (url or "").strip().rstrip("/")
    if target.endswith("/v1"):
        target = target[:-3]
    if _model_ids(target) is not None:
        return upstream_set(name, url)
    want = {str(m) for m in (models or []) if m}
    if want:
        for n, u in store._run("SELECT name, url FROM modeldoor_upstream ORDER BY name;", (), "all"):
            if want & set(_model_ids(u) or []):
                return {"name": n, "url": u, "reused": True}
    raise ValueError(
        f"Keel cannot reach {target} from inside its container, so no service was added. A model server on this "
        "machine must listen on an address the container reaches (0.0.0.0, not only 127.0.0.1; for a container, "
        "publish the port on all addresses or put it on Keel's network), or be given to Keel by hand with an "
        "address that works: POST /admin/upstreams {\"name\": ..., \"url\": ...}.")


def upstream_list() -> list[dict]:
    rows = store._run("SELECT name, url FROM modeldoor_upstream ORDER BY name;", (), "all")
    return ([{"name": n, "url": u, "built_in": True} for n, u in UPSTREAMS.items()]
            + [{"name": n, "url": u, "built_in": False} for n, u in rows])


def upstream_remove(name: str) -> bool:
    return store._run("DELETE FROM modeldoor_upstream WHERE name = ?;", (name,), "n") > 0


def _unpacked(raw: bytes, encoding: str) -> bytes:
    """A request body as plain bytes, whatever Content-Encoding it came in."""
    enc = encoding.strip().lower()
    if enc in ("", "identity"):
        return raw
    if enc == "zstd":
        import zstandard
        return zstandard.ZstdDecompressor().decompressobj().decompress(raw)
    if enc in ("gzip", "x-gzip"):
        import gzip
        return gzip.decompress(raw)
    if enc == "deflate":
        import zlib
        return zlib.decompress(raw)
    raise ValueError(f"a body packed as {enc!r}, which the door cannot unpack")


@router.api_route("/model/{key}/{service}/{path:path}", methods=["GET", "POST"])
async def door(key: str, service: str, path: str, request: Request) -> Response:
    who = connections.check(key) or ({"name": "owner", "kind": "owner"} if OWNER_KEY and key == OWNER_KEY else None)
    if who is None:
        return JSONResponse({"error": {"message": "this app is not connected to Keel: make it a connection on "
                                                  "Keel's settings page"}}, status_code=401)
    if who["kind"] == "knowledge":
        return JSONResponse({"error": {"message": "this key reaches knowledge bases only, not the model door"}},
                            status_code=403)
    a = {"device": who["name"]}
    base = upstream_of(service)
    if not base:
        return JSONResponse({"error": {"message": f"no model service called '{service}' on this hub"}}, status_code=404)
    raw = await request.body()
    pending, stream, replain = None, False, False
    mem = Memory(a)
    if request.method == "POST" and raw and path.rstrip("/").endswith(("/chat/completions", "/responses", "/messages")):
        try:
            # THE BODY MAY BE PACKED (2026-12-01): the Grok app 1.0.96 sends its chat calls zstd-compressed
            # (Content-Encoding: zstd). Read as plain JSON they failed on the first byte, so every turn of the
            # app passed through unread: no block, no archive, no compact capture. Unpacked here, and sent on
            # plain (the header is dropped below), since the body is rewritten anyway.
            body = json.loads(_unpacked(raw, request.headers.get("content-encoding") or ""))
            if isinstance(body, dict):
                stream = bool(body.get("stream"))
                pending = await prepare_body(mem, a["device"], "/" + path.rstrip("/"), body)
                raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
                replain = True
        except Exception as e:                                       # noqa: BLE001 — fail open
            log(f"a chat body passed through unread ({type(e).__name__}: {str(e)[:120]})")
    headers = {k: v for k, v in request.headers.items()
               if k.lower() not in HOP and not (replain and k.lower() == "content-encoding")}
    url = base + "/" + path + (("?" + request.url.query) if request.url.query else "")
    assert _client is not None
    try:
        r = await _client.send(_client.build_request(request.method, url, headers=headers, content=raw,
                                                     timeout=UPSTREAM_TIMEOUT_S), stream=True)
    except httpx.HTTPError as e:
        return JSONResponse({"error": {"message": f"the model service did not answer: {type(e).__name__}"}},
                            status_code=502)
    out_headers = {k: v for k, v in r.headers.items() if k.lower() not in HOP_OUT}

    async def relay():
        answer: list[str] = []
        final = None
        buf = ""
        try:
            # aiter_bytes, not aiter_raw: content-encoding is dropped on the way
            # out, so what we pass on must be decoded (2026-11-18: Anthropic
            # gzips its answers; raw bytes reached Claude Code unreadable)
            async for chunk in r.aiter_bytes():
                yield chunk
                if pending:
                    buf += chunk.decode("utf-8", "replace")
                    if stream:
                        *lines, buf = buf.split("\n")
                        for line in lines:
                            final = read_piece(line, True, answer, final)
            if pending and not stream:
                final = read_piece(buf, False, answer, final)
            elif pending and buf:
                final = read_piece(buf, True, answer, final)
        finally:
            await r.aclose()
            if pending and final == "stop" and r.status_code < 400:
                text = "".join(answer).strip()
                if text:
                    asyncio.get_running_loop().create_task(_archive_once(mem, pending, text))
    return StreamingResponse(relay(), status_code=r.status_code, headers=out_headers)


# ── keeping the tables small ─────────────────────────────────────────────
async def sweeper() -> None:
    while True:
        await asyncio.sleep(60)
        try:
            now = time.time()
            await store.execute("DELETE FROM modeldoor_block WHERE at < ?", (now - KEEP_S,))
            await store.execute("DELETE FROM modeldoor_conv WHERE last_seen < ?", (now - KEEP_S,))
        except Exception as e:                                       # noqa: BLE001 — logged, never fatal
            log(f"sweep failed: {type(e).__name__}: {str(e)[:160]}")


def load_folders() -> None:
    with pg.connection() as conn:
        cur = conn.cursor()
        cur.execute("SELECT path, project FROM folder;")
        FOLDERS.clear()
        FOLDERS.update(dict(cur.fetchall()))


def boot(client: httpx.AsyncClient) -> None:
    global _client
    _client = client
    ensure()
    load_folders()
