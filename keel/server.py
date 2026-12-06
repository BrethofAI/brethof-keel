"""Keel's one door. MCP for agents (POST /mcp, JSON-RPC); plain HTTP for the turn archive and the knowledge bases.

  GET  /health                 counts and the embedding backlog
  POST /archive                {project, session_id, turns:[{index, role, text, ts?}]}  -> stored count
  POST /prompt                 {prompt, project, items:[{kind: rule|skill, text}]} -> what matches the prompt
  POST /tool/<name>            a knowledge-base tool (kb_*) by name, its arguments as the JSON body
  ANY  /model/<connection key>/<service>/...   the model door: an app's model calls pass through here (modeldoor.py)
  POST /mcp                    MCP: initialize, tools/list, tools/call; the ONLY way to recall (the chat history
                               is an archive an agent searches when something is missing or wrong, founder 2026-11-29)

Every request carries "Authorization: Bearer <KEEL_KEY>". A caller's mistake comes back as a plain sentence.
"""
from __future__ import annotations

import json
import os
import traceback

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response
from starlette.concurrency import run_in_threadpool

import asyncio
import contextvars
import hashlib
import hmac
import secrets
import threading
import time

import httpx
from psycopg.types.json import Jsonb

from . import ping, rules, models, projdocs, appdb, archive, assign, connections, modeldoor, oauth, drain, kb, kb_tools, prompt as prompt_ctx, recall, settings_page, store

KEY = os.environ.get("KEEL_KEY", "")
app = FastAPI(title="keel", docs_url=None, redoc_url=None, openapi_url=None)


# The model door's address carries the connection key in its path (/model/<key>/<service>/...), so the web server's
# access log printed every app's key in full (found 2026-12-01 in the Windows guest's container log). The key is
# blanked before the line is written; the rest of the line stays.
import logging
import re as _re

_KEY_IN_PATH = _re.compile(r"/model/[^/\s\"]+/")


class _NoKeyInLog(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple):
            record.args = tuple(_KEY_IN_PATH.sub("/model/<key>/", a) if isinstance(a, str) else a for a in record.args)
        if isinstance(record.msg, str):
            record.msg = _KEY_IN_PATH.sub("/model/<key>/", record.msg)
        return True


logging.getLogger("uvicorn.access").addFilter(_NoKeyInLog())
app.include_router(modeldoor.router)
app.include_router(oauth.router)
_STR, _INT = {"type": "string"}, {"type": "integer"}


def tool_recall(query: str = "", project: str = "", scope: str = "all", top_k: int = 8, since: str = "",
                until: str = "", session_id: str = "") -> str:
    if scope == "knowledge":
        return kb_tools.kb_search(query_text=query, top_k=top_k)
    if scope == "chat" or session_id or since or until:
        out = recall.chat(query, project=project, top_k=top_k, since=since, until=until, session_id=session_id)
    else:
        out = recall.everything(query, project=project, top_k=top_k)
    return json.dumps(out, ensure_ascii=False, default=str)


def tool_db_create(name: str = "") -> str:
    try:
        return json.dumps(appdb.create(name, with_key=False))
    except (appdb.AppDbError, connections.ConnError) as e:
        return f"Not done: {e}"


# KEYS OVER MCP (founder 2026-11-29: key making is behind MCP; Estate's two conditions the same day).
# (1) A key never passes through the model. key_create answers with a one-time CLAIM, good for ten minutes; the
#     command keel_key.py --claim redeems it and files the key straight into the secrets store. The key is MADE at
#     redemption, so a claim nobody redeems changes nothing.
# (2) Replacing an app database's key, or removing an app's connection, cuts a live app off. Both need confirm to
#     repeat the name, and a Keel can switch them off for agents altogether (KEEL_MCP_APP_KEYS=0: owner only).
MCP_KEYS = os.environ.get("KEEL_MCP_KEYS", "1") != "0"
# Whether agents may manage keys over MCP is one of Keel's own rules (keel/rules.py), changed with the owner key on the
# settings page; the server's configuration no longer decides it (founder 2026-12-01).


def _is_owner() -> bool:
    return WHO.get().get("kind") == "owner"
CLAIM_TTL_S = 600
_claims: dict[str, dict] = {}


def _claims_prune() -> None:
    now = time.time()
    for k in [k for k, c in _claims.items() if now - c["at"] > CLAIM_TTL_S]:
        _claims.pop(k, None)


def tool_key_create(name: str = "", access=None, database: str = "", confirm: str = "") -> str:
    _claims_prune()
    try:
        if database:
            database = database.strip().lower()
            if not (rules.get("agents_manage_keys") or _is_owner()):
                return _closed("makes keys for application databases", "agents_manage_keys")
            label = "db-" + database.replace("_", "-")
            if not any(d["database"] == appdb.dbname(database) for d in appdb.listing()):
                return f"Not done: there is no database app_{database}. Make it with db_create first."
            if any(c["name"] == label for c in connections.listing()) and confirm != appdb.dbname(database):
                return (f"Not done: app_{database} already has a key, and a new one stops the old one at once, which cuts "
                        f"off whatever uses it. To go ahead, call again with confirm=\"app_{database}\".")
            want = {"database": database}
        else:
            if isinstance(access, str):
                access = json.loads(access)
            if not _is_owner() and isinstance(access, dict):
                wild = [k for k, v in access.items() if str(k).strip().endswith("*") and "." not in str(k) and v != "none"]
                if wild:
                    return (f"Not done: {', '.join(sorted(wild))} would reach bases by a wildcard; only the owner key "
                            "gives that. Name the bases, or base.table, or base.prefix*.")
            name = (name or "").strip().lower()
            if not connections.NAME_RE.match(name):
                return "Not done: a name is 2-40 characters: lower-case letters, digits, - and _, starting with a letter."
            if not isinstance(access, dict) or not access or any(x not in ("read", "write", "none") for x in access.values()):
                return 'Not done: access is an object of base (or base.table, base.prefix*, *) to read, write or none, e.g. {"mkt_posts": "write"}.'
            if any(c["name"] == name for c in connections.listing()):
                return f"Not done: a connection named {name} already exists. Remove it first, or pick another name."
            label, want = name, {"name": name, "access": access}
    except ValueError as e:
        return f"Not done: {e}"
    code = "claim_" + secrets.token_urlsafe(24)
    _claims[hashlib.sha256(code.encode()).hexdigest()] = {"at": time.time(), "want": want, "by": WHO.get().get("name", "?")}
    return json.dumps({"connection": label, "claim": code, "good_for_minutes": CLAIM_TTL_S // 60,
                       "say": "The key is not shown here. Redeem the claim now: POST {\"claim\": \"<the claim>\"} as JSON to "
                              "/claim on the address you reach this Keel on (e.g. curl -s -X POST http://127.0.0.1:8700/claim "
                              "-H 'Content-Type: application/json' -d '{\"claim\": \"...\"}'); no key is needed, the claim is "
                              "the pass. The answer is JSON with the key once, in its field \"key\" (a value starting keel_): write that value "
                              "alone straight into the file or secret store the application reads, never into the "
                              "conversation. Until it is redeemed nothing has changed."})


def redeem(code: str) -> dict:
    _claims_prune()
    c = _claims.pop(hashlib.sha256((code or "").encode()).hexdigest(), None)
    if c is None:
        raise connections.ConnError("this claim is unknown, already used, or older than ten minutes: ask for a new one")
    w = c["want"]
    if "database" in w:
        out = appdb.new_key(w["database"])
        return {"connection": out["connection"], "key": out["key"]}
    out = connections.create(w["name"], "knowledge", w["access"], f"made over MCP by {c['by']}")
    return {"connection": out["name"], "key": out["key"]}


def tool_key_list() -> str:
    return json.dumps([{k: c[k] for k in ("name", "kind", "access", "last_seen")} for c in connections.listing()])


def _closed(what: str, rule: str) -> str:
    # says what to switch ON and where: "the rule is off" was read by an agent as "turn it off" (rig, 2026-12-01)
    return (f"Not done: on this Keel only the owner {what}. The owner can allow agents to do it on Keel's settings "
            f"page, tab Rules, by ticking \"{rules.RULES[rule][1]}\".")


def tool_key_remove(name: str = "", confirm: str = "") -> str:
    if not (rules.get("agents_manage_keys") or _is_owner()):
        return _closed("removes connections", "agents_manage_keys")
    c = next((x for x in connections.listing() if x["name"] == (name or "").strip().lower()), None)
    if not c:
        return f"Not done: there is no connection named {name}."
    if c["kind"] == "agent":
        return "Not done: an agent's connection is removed on the settings page, not by another agent."
    if confirm != c["name"]:
        return (f"Not done: removing {c['name']} stops its key at once and cuts off whatever uses it. To go ahead, call "
                f"again with confirm=\"{c['name']}\".")
    return json.dumps({"removed": connections.remove(c["name"])})


def tool_key_access(name: str = "", access=None, confirm: str = "") -> str:
    """Change an existing knowledge key's access in place (same syntax as key_create)."""
    if not (rules.get("agents_set_access") or _is_owner()):
        return _closed("changes a key's access", "agents_set_access")
    if isinstance(access, str):                          # parsed FIRST, so the guard below sees what will be stored
        try:
            access = json.loads(access)
        except ValueError:
            return 'Not done: access is an object, e.g. {"mkt_posts": "write", "mkt_content": "read"}.'
    if not isinstance(access, dict) or not access:
        return 'Not done: access is an object, e.g. {"mkt_posts": "write", "mkt_content": "read"}.'
    if not _is_owner():
        # a base-level wildcard ("*", "a*", "mkt*") reaches bases nobody named: only the owner key gives one (Estate
        # 2026-12-01: "a*".."z*" would add up to everything). Named bases, base.table and base.prefix* stay open.
        wild = [k for k, v in access.items() if str(k).strip().endswith("*") and "." not in str(k) and v != "none"]
        if wild:
            return (f"Not done: {', '.join(sorted(wild))} would reach bases by a wildcard; only the owner key gives that. "
                    "Name the bases, or base.table, or base.prefix*.")
    c = next((x for x in connections.listing() if x["name"] == (name or "").strip().lower()), None)
    if not c:
        return f"Not done: there is no connection named {name}."
    if confirm != c["name"]:
        return (f"Not done: {c['name']} may reach {json.dumps(c.get('access'))} now. The new access replaces it whole "
                f"(write every base it should keep). To go ahead, call again with confirm=\"{c['name']}\".")
    try:
        return json.dumps(connections.set_access(c["name"], access))
    except connections.ConnError as e:
        return f"Not done: {e}"


def tool_db_list() -> str:
    return json.dumps(appdb.listing())


TOOLS = {"recall": tool_recall, **kb_tools.TOOLS, "db_create": tool_db_create, "db_list": tool_db_list,
         "key_create": tool_key_create, "key_list": tool_key_list, "key_remove": tool_key_remove,
         "key_access": tool_key_access}
SPECS = {
    "recall": (
        "Search what was said and what was saved: the full chat history of every session (raw, exactly as said, "
        "never edited) and the knowledge bases, by meaning and by keyword together. Use it when you need what was "
        "decided, tried or said before and the files in front of you do not have it. scope: all (default), chat, "
        "or knowledge. project narrows the chat search to one project; since/until are dates (2026-11-01); "
        "session_id reads one session. Each chat hit comes with the turn before and after it.",
        {"type": "object", "properties": {"query": _STR, "project": _STR, "scope": _STR, "top_k": _INT,
                                          "since": _STR, "until": _STR, "session_id": _STR}, "required": ["query"]}),
    **kb_tools.SPECS,
    "db_create": (
        "Make a Postgres database for an APPLICATION that needs its own storage (not for memory, and not for facts "
        "several projects share: those are knowledge bases). The app gets database app_<name> with vectors enabled and "
        "does what it wants inside: its own tables and data, reached through Keel with its own key (POST /db/query, "
        "POST /db/embed). Then make its key with key_create(database=name). name: 2-31 characters, lower-case "
        "letters, digits and _.",
        {"type": "object", "properties": {"name": _STR}, "required": ["name"]}),
    "key_create": (
        "Make a key for an APPLICATION that has to reach Keel. Two kinds. (1) A knowledge key: give name (2-40 "
        "characters: lower-case letters, digits, - and _) and access, an object saying which knowledge bases it may "
        "reach and how, e.g. {\"mkt_posts\": \"write\", \"divas.episodes\": \"read\"} (a base, base.table, "
        "base.prefix* or *; read, write or none; the most specific wins). Give an app exactly the tables it needs. "
        "(2) A key for an app database: give database (the name used in db_create); it replaces that database's "
        "old key, so when it already has one you must repeat confirm=\"app_<name>\". The answer is NOT the key: it "
        "is a one-time claim, good for ten minutes. Redeem it at once as the answer says (POST the claim to Keel's "
        "/claim; the key comes back once and goes straight where the app reads it, never into the conversation); "
        "nothing changes until then. Keys for agents themselves are not made here.",
        {"type": "object", "properties": {"name": _STR, "access": {"type": "object"}, "database": _STR, "confirm": _STR}, "required": []}),
    "key_list": ("List Keel's connections: name, kind, what each may reach, when it was last seen. No keys.",
                 {"type": "object", "properties": {}, "required": []}),
    "key_remove": ("Remove an application's connection (a knowledge key or an app database's key): its key stops "
                   "working at once, so confirm must repeat the connection's name. An agent's own connection cannot be "
                   "removed here.",
                   {"type": "object", "properties": {"name": _STR, "confirm": _STR}, "required": ["name"]}),
    "key_access": ("Change what an existing knowledge key may reach, in place: the key stays the same and works at once "
                   "with the new access (no new key, no new sign-in). access replaces the old one whole, in key_create's "
                   "syntax ({\"mkt_social.checkins\": \"write\", \"mkt_content\": \"read\"}); confirm must repeat the "
                   "connection's name. key_list shows the access after. An agent's own connection and an app database's key "
                   "are not changed here.",
                   {"type": "object", "properties": {"name": _STR, "access": {"type": "object"}, "confirm": _STR}, "required": ["name", "access"]}),
    "db_list": ("List the application databases in Keel with their sizes.",
                {"type": "object", "properties": {}, "required": []}),
}


WHO: contextvars.ContextVar[dict] = contextvars.ContextVar("who", default={})


def allowed_tools() -> dict:
    """A knowledge connection sees the knowledge-base tools and nothing else (it cannot make keys or databases)."""
    if WHO.get().get("kind") == "knowledge":
        return dict(kb_tools.TOOLS)
    return TOOLS if MCP_KEYS else {k: f for k, f in TOOLS.items() if not k.startswith("key_")}


def call_tool(name: str, args: dict) -> str:
    fn = allowed_tools().get(name)
    if not fn:
        return f"Not done: there is no tool named {name} for this key. The tools are: {', '.join(allowed_tools())}."
    toks = kb.bind(access=WHO.get().get("access"))         # None = every knowledge base
    try:
        out = fn(**(args or {}))
        if name == "kb_define" and isinstance(out, str) and out.startswith("created"):
            assign_soon("")                                # a NEW table: which projects is it for? (founder 2026-11-29)
        return out
    except TypeError as e:
        return f"Not done: {name} was called with arguments it does not take ({e})."
    except Exception as e:  # noqa: BLE001 - said to the caller AND written to the log, never swallowed
        traceback.print_exc()
        return f"Not done: {name} failed inside Keel ({type(e).__name__}: {str(e)[:200]}). It is in Keel's log."
    finally:
        kb.unbind(toks)


OPEN = {"/health", "/ping", "/settings", "/settings/mermaid.js", "/claim", "/admin/signin", "/admin/signout", "/install/claude-code", "/install/hermes", "/install/grok", "/install/pi", "/install/dsh"}                               # /model/<key>/... carries its key in the path                               # the page is only a form; every call it makes needs the key


@app.middleware("http")
async def gate(request: Request, call_next):
    path = request.url.path
    if path in OPEN or path.startswith(("/model/", "/.well-known/", "/oauth/")):
        return await call_next(request)
    bearer = (request.headers.get("authorization") or "").removeprefix("Bearer ").strip()
    if KEY and bearer and hmac.compare_digest(bearer, KEY):
        who = {"name": "owner", "kind": "owner", "access": None}
    elif KEY and not bearer and path.startswith("/admin") and hmac.compare_digest(request.cookies.get(_admin_cookie(), ""), _admin_token()):
        who = {"name": "owner", "kind": "owner", "access": None}      # the settings page, signed in once in this browser
    else:
        who = connections.check(bearer) if bearer else None
    if not who:
        # a cloud agent finds the sign-in from this header (the MCP authorization spec)
        meta = str(request.base_url).rstrip("/") + "/.well-known/oauth-protected-resource" + (path if path == "/mcp" else "")
        return JSONResponse({"error": "missing or wrong key"}, status_code=401,
                            headers={"WWW-Authenticate": f'Bearer resource_metadata="{meta}"'})
    if path.startswith("/admin") and who["kind"] != "owner":
        return JSONResponse({"error": "only the install's own key manages connections"}, status_code=403)
    if who["kind"] == "knowledge" and path in ("/archive", "/prompt"):
        return JSONResponse({"error": "this key reaches knowledge bases only"}, status_code=403)
    if who["kind"] == "database" and not path.startswith("/db/"):
        return JSONResponse({"error": "this key reaches its own database only (/db/query, /db/embed)"}, status_code=403)
    if path.startswith("/db/") and who["kind"] != "database":
        return JSONResponse({"error": "/db/ answers only an app database's own key"}, status_code=403)
    tok = WHO.set(who)
    try:
        return await call_next(request)
    finally:
        WHO.reset(tok)


def _admin_cookie() -> str:
    """The cookie's name carries a mark of THIS install: a browser keeps cookies per host, not per port, so two Keels
    opened on one host (this PC's and the server's through a local door) would otherwise sign each other out."""
    return "keel_admin_" + hmac.new(KEY.encode(), b"keel settings page name", "sha256").hexdigest()[:8]


def _admin_token() -> str:
    """What the settings page's cookie holds: made from the install's key, never the key itself. A new key ends it."""
    return hmac.new(KEY.encode(), b"keel settings page v1", "sha256").hexdigest() if KEY else "-"


_MERMAID = os.path.join(os.path.dirname(__file__), "static", "mermaid-11.4.1.min.js")


@app.get("/settings/mermaid.js")
def settings_mermaid():
    """The diagram library, served by Keel itself: the owner's page loads no script from anywhere else (Estate
    2026-12-04: a script from an outside origin would run with the owner's sign-in)."""
    with open(_MERMAID, "rb") as f:
        return Response(f.read(), media_type="text/javascript", headers={"Cache-Control": "public, max-age=604800"})


@app.post("/admin/signin")
async def admin_signin(request: Request):
    """The settings page signs in ONCE per browser: the key comes in the body, a cookie the page's scripts cannot
    read goes back (HttpOnly, SameSite=Strict, only for /admin), and it stays until Sign out (founder 2026-12-04)."""
    try:
        j = await request.json()
        k, code = str(j.get("key") or "").strip(), str(j.get("code") or "").strip()
    except Exception:  # noqa: BLE001
        k = code = ""
    by_code = bool(code) and _SIGNIN_CODES.pop(code, 0) > time.time()
    if not (KEY and (by_code or (k and hmac.compare_digest(k, KEY)))):
        return JSONResponse({"error": "that sign-in link was already used or is older than five minutes" if code else "missing or wrong key"}, status_code=401)
    r = JSONResponse({"ok": True})
    https = request.url.scheme == "https" or (request.headers.get("x-forwarded-proto") or "") == "https"
    r.set_cookie(_admin_cookie(), _admin_token(), max_age=400 * 86400, path="/admin", httponly=True, samesite="strict", secure=https)
    return r


_SIGNIN_CODES: dict[str, float] = {}      # one-time sign-in codes -> when each stops working; in memory, one worker


@app.post("/admin/signin-code")
def admin_signin_code():
    """The owner's key (a Bearer call, so an agent or a script on the owner's machine) asks for a sign-in link:
    a code that works ONCE within five minutes. Opened in a browser as /settings#code=<code>, it signs that browser
    in. The key itself never goes into a browser or a link."""
    now = time.time()
    for c in [c for c, t in _SIGNIN_CODES.items() if t < now]:
        _SIGNIN_CODES.pop(c, None)
    code = secrets.token_urlsafe(24)
    _SIGNIN_CODES[code] = now + 300
    return {"code": code, "open": "/settings#code=" + code, "minutes": 5}


@app.post("/admin/signout")
def admin_signout():
    r = JSONResponse({"ok": True})
    r.delete_cookie(_admin_cookie(), path="/admin")
    return r


@app.get("/settings")
def settings():
    return Response(settings_page.HTML, media_type="text/html")


@app.get("/admin/overview")
def admin_overview():
    with store.connection() as conn:
        cur = conn.cursor()
        cur.execute("SELECT project, count(*), max(ts) FROM chat GROUP BY 1 ORDER BY 2 DESC;")
        projects = [{"project": p, "turns": n, "last": t.isoformat(timespec="minutes")} for p, n, t in cur.fetchall()]
        cur.execute("SELECT pg_size_pretty(pg_database_size(current_database()));")
        size = cur.fetchone()[0]
    return {"connections": connections.listing(), "knowledge": kb.catalogue().get("bases", []), "projects": projects,
            "automatic": assign.overview(), "databases": appdb.listing(),
            "database_size": size, "waiting_for_embedding": archive.unembedded_count()}


@app.post("/admin/connections")
async def admin_create(request: Request):
    b = await request.json()
    try:
        return connections.create(b.get("name") or "", b.get("kind") or "agent", b.get("access"), b.get("note") or "")
    except connections.ConnError as e:
        return JSONResponse({"error": str(e)}, status_code=400)


@app.delete("/admin/connections/{name}")
def admin_remove(name: str):
    return {"removed": connections.remove(name)}


@app.get("/admin/rules")
def admin_rules():
    return {"rules": rules.listing()}


@app.post("/admin/rules")
async def admin_rules_set(request: Request):
    """{"name": "agents_set_access", "value": false}: Keel's own rules, the owner key only (all /admin is)."""
    b = await request.json()
    try:
        return rules.set_rule(str(b.get("name") or ""), b.get("value"))
    except ValueError as e:
        return JSONResponse({"error": str(e)}, status_code=400)


@app.put("/admin/connections/{name}/access")
async def admin_connection_access(name: str, request: Request):
    """What a knowledge key reaches, set by the owner: {"access": {"base": "write", "base.table": "read", ...}}."""
    b = await request.json()
    try:
        return connections.set_access(name, b.get("access"))
    except connections.ConnError as e:
        return JSONResponse({"error": str(e)}, status_code=400)


@app.get("/admin/upstreams")
def admin_upstreams():
    return {"services": modeldoor.upstream_list()}


@app.post("/admin/upstreams")
async def admin_upstream_set(request: Request):
    """A model service the door forwards to: {"name": "my-ollama", "url": "http://host.docker.internal:11434"}.
    With "check": true the address is tried first and "models" (names the caller saw there) can find a service
    Keel already has for the same server."""
    b = await request.json()
    try:
        if b.get("check"):      # asked by the install commands for a server on the app's own machine
            return await asyncio.to_thread(modeldoor.upstream_checked, b.get("name") or "", b.get("url") or "",
                                           b.get("models") or [])
        return modeldoor.upstream_set(b.get("name") or "", b.get("url") or "")
    except ValueError as e:
        return JSONResponse({"error": str(e)}, status_code=400)


@app.delete("/admin/upstreams/{name}")
def admin_upstream_remove(name: str):
    return {"removed": modeldoor.upstream_remove(name)}


@app.on_event("startup")
async def _startup() -> None:
    with store.connection() as conn:
        conn.cursor().execute(open(os.path.join(os.path.dirname(__file__), "schema.sql")).read())
        conn.commit()
    drain.start()
    ping.start()
    modeldoor.boot(httpx.AsyncClient(http2=False, follow_redirects=False, limits=httpx.Limits(max_connections=200)))
    asyncio.get_running_loop().create_task(modeldoor.sweeper())


_health_pool = __import__("concurrent.futures").futures.ThreadPoolExecutor(max_workers=2, thread_name_prefix="keel-health")


def _health_read() -> dict:
    import psycopg
    with psycopg.connect(store.DSN, connect_timeout=3, autocommit=True) as c:     # its own connection: a stuck pool must not hide a dead database
        chat_n, proj_n, waiting = c.execute(
            "SELECT (SELECT count(*) FROM chat), (SELECT count(*) FROM project), "
            "(SELECT count(*) FROM chat WHERE embedding IS NULL AND NOT embed_skip);").fetchone()
    return {"ok": True, "chat_turns": chat_n, "projects": proj_n, "waiting_for_embedding": waiting}


@app.get("/install/claude-code")
def install_claude_code(request: Request):
    """The install command for Claude Code: a program that carries everything it installs. No key: nothing secret."""
    from . import install
    from fastapi.responses import PlainTextResponse
    base = str(request.base_url).rstrip("/")
    return PlainTextResponse(install.claude_code(base), media_type="text/x-python")


@app.get("/install/hermes")
def install_hermes(request: Request):
    """The install command for Hermes Agent: its models through the door, Keel's tools, the skills, the section."""
    from . import install
    from fastapi.responses import PlainTextResponse
    base = str(request.base_url).rstrip("/")
    return PlainTextResponse(install.hermes(base), media_type="text/x-python")


@app.get("/install/grok")
def install_grok(request: Request):
    """The install command for Grok Build and the Grok app: calls through the door, hooks, tools, section, skills."""
    from . import install
    from fastapi.responses import PlainTextResponse
    base = str(request.base_url).rstrip("/")
    return PlainTextResponse(install.grok(base), media_type="text/x-python")


@app.get("/install/pi")
def install_pi(request: Request):
    """The install command for Pi: its models through the door, Keel's tools, the skills, the section."""
    from . import install
    from fastapi.responses import PlainTextResponse
    base = str(request.base_url).rstrip("/")
    return PlainTextResponse(install.pi(base), media_type="text/x-python")


@app.get("/install/dsh")
def install_dsh(request: Request):
    """The install command for the DeepSeek Harness: custom models through the door, Keel's tools, skills, section."""
    from . import install
    from fastapi.responses import PlainTextResponse
    base = str(request.base_url).rstrip("/")
    return PlainTextResponse(install.dsh(base), media_type="text/x-python")


@app.post("/ping")
async def ping_door(request: Request):
    """Where installs report once a day. Only a Keel started as the receiver (ours) has it; elsewhere it is not there."""
    if not ping.RECEIVER:
        return JSONResponse({"error": "not found"}, status_code=404)
    raw = b""                                           # a public address: never more than a ping's worth is read
    if (request.headers.get("content-length") or "0").isdigit() and int(request.headers.get("content-length") or 0) <= 400:
        async for chunk in request.stream():
            raw += chunk
            if len(raw) > 400:
                raw = b""
                break
    try:
        b = json.loads(raw or b"{}")
    except ValueError:
        b = {}
    ok = await run_in_threadpool(ping.receive, b if isinstance(b, dict) else {})
    return JSONResponse({"ok": ok}, status_code=200 if ok else 400)


@app.post("/admin/ping")
def admin_ping():
    """Send the daily ping now and say what was sent and where (the owner sees exactly what leaves)."""
    return ping.send(force=True)


@app.get("/admin/installs")
def admin_installs():
    return {"receiver": ping.RECEIVER, "days": ping.installs()}


@app.get("/health")
def health():
    """ok is true only when Postgres answers within 4 seconds. Otherwise HTTP 503 and ok false: a database that is
    down, refusing, or frozen (watchers rely on this; Estate 2026-11-29)."""
    try:
        return _health_pool.submit(_health_read).result(timeout=4)
    except Exception as e:  # noqa: BLE001 - the answer itself says it
        why = "did not answer in 4 seconds" if type(e).__name__ == "TimeoutError" else f"refused ({type(e).__name__})"
        return JSONResponse({"ok": False, "why": "the database " + why}, status_code=503)


@app.post("/archive")
async def archive_door(request: Request):
    b = await request.json()
    project, session_id, turns = b.get("project") or "", b.get("session_id") or "", b.get("turns") or []
    if not project or not session_id:
        return JSONResponse({"error": "project and session_id are required"}, status_code=400)
    n = await run_in_threadpool(archive.archive_turns, project, session_id, turns)
    if isinstance(b.get("items"), list):
        await run_in_threadpool(keep_items, project, b["items"][:800])
    if (b.get("description") or "").strip():
        await run_in_threadpool(describe, project, b["description"].strip()[:4000])
    return {"received": len(turns), "stored": n}


def keep_items(project: str, items: list) -> None:
    with store.connection() as conn:
        archive.ensure_project(conn, project)
        conn.cursor().execute("INSERT INTO project_items (project, items) VALUES (%s, %s) ON CONFLICT (project) DO UPDATE "
                              "SET items = EXCLUDED.items, updated_at = now();", [project, Jsonb(items)])
        conn.commit()


@app.post("/admin/databases")
async def admin_database(request: Request):
    b = await request.json()
    try:
        return await run_in_threadpool(appdb.create, b.get("name") or "")
    except (appdb.AppDbError, connections.ConnError) as e:
        return JSONResponse({"error": str(e)}, status_code=400)


@app.post("/claim")
async def claim_door(request: Request):
    """Redeem a claim from key_create: the key is made now and returned once. The claim itself is the pass."""
    b = await request.json()
    try:
        return await run_in_threadpool(redeem, str(b.get("claim") or ""))
    except (connections.ConnError, appdb.AppDbError) as e:
        return JSONResponse({"error": str(e)}, status_code=400)


@app.post("/admin/databases/{name}/key")
async def admin_database_key(name: str):
    try:
        return await run_in_threadpool(appdb.new_key, name)
    except (appdb.AppDbError, connections.ConnError) as e:
        return JSONResponse({"error": str(e)}, status_code=400)


@app.delete("/admin/databases/{name}")
async def admin_database_drop(name: str, confirm: str = ""):
    try:
        return await run_in_threadpool(appdb.drop, name, confirm)
    except appdb.AppDbError as e:
        return JSONResponse({"error": str(e)}, status_code=400)


@app.post("/db/query")
async def db_query(request: Request):
    b = await request.json()
    sts = b.get("statements") if isinstance(b.get("statements"), list) else [{"sql": b.get("sql"), "params": b.get("params")}]
    try:
        return await run_in_threadpool(appdb.query, (WHO.get().get("access") or {}).get("database", ""), sts)
    except appdb.AppDbError as e:
        return JSONResponse({"error": str(e)}, status_code=400)


@app.post("/db/embed")
async def db_embed(request: Request):
    b = await request.json()
    try:
        return await run_in_threadpool(appdb.vectors, b.get("texts"), b.get("kind") or "document")
    except appdb.AppDbError as e:
        return JSONResponse({"error": str(e)}, status_code=400)


@app.post("/admin/folders")
async def admin_folders(request: Request):
    """{folder: project, ...}: which project each folder is, for the model door. Replaces the list."""
    b = await request.json()
    if not isinstance(b, dict) or not all(isinstance(k, str) and isinstance(x, str) for k, x in b.items()):
        return JSONResponse({"error": "send an object of folder: project"}, status_code=400)

    def work():
        with store.connection() as conn:
            cur = conn.cursor()
            cur.execute("DELETE FROM folder;")
            for path, proj in b.items():
                cur.execute("INSERT INTO folder (path, project) VALUES (%s, %s);", [path.rstrip("/") or "/", proj])
            conn.commit()
        modeldoor.load_folders()
    await run_in_threadpool(work)
    return {"folders": len(b)}


def assign_soon(project: str) -> None:
    """Run the knowledge-table assignment in the background: for one project, or ('') for all of them."""
    def job():
        try:
            print(f"[assign] {project or 'every project'}: {json.dumps(assign.run(project), ensure_ascii=False)[:600]}", flush=True)
        except Exception:  # noqa: BLE001 - said in the log; the last assignment stays
            traceback.print_exc()
    threading.Thread(target=job, name="keel-assign", daemon=True).start()


def describe(project: str, description: str) -> bool:
    """Keep the project's description; True when it changed."""
    with store.connection() as conn:
        cur = conn.cursor()
        archive.ensure_project(conn, project)
        cur.execute("SELECT btrim(description) = '' FROM project WHERE name = %s;", [project])
        first = cur.fetchone()[0]
        cur.execute("UPDATE project SET description = %s, described_at = now() WHERE name = %s AND description <> %s;",
                    [description, project, description])
        changed = cur.rowcount > 0
        conn.commit()
    if changed and description.strip():
        assign_soon(project)          # a new or changed description: its tables are assigned again (founder 2026-12-02)
    return changed


@app.post("/admin/assign")
async def admin_assign(request: Request):
    b = await request.json()
    if b.get("table") is not None:                          # a correction by hand: {project, table, use, why?}
        await run_in_threadpool(assign.set_by_hand, b.get("project") or "", b["table"], bool(b.get("use", True)), b.get("why") or "")
        return {"set": True}
    return await run_in_threadpool(assign.run, b.get("project") or "")


@app.post("/docs")
async def docs_in(request: Request):
    """A hook on this machine sends a project folder's documents (keel/hook.py send_docs); an agent or the owner key."""
    if WHO.get().get("kind") not in ("agent", "owner"):
        return JSONResponse({"error": "only an agent connection or the owner sends project documents"}, status_code=403)
    b = await request.json()
    if not b.get("folder"):
        return JSONResponse({"error": "folder is missing"}, status_code=400)
    return await run_in_threadpool(projdocs.put, b["folder"], b.get("name") or "", b.get("project") or "",
                                   b.get("docs") or [], b.get("present") or [],
                                   _re.sub(r"[^a-z0-9-]", "", str(b.get("app") or "").lower())[:20])


@app.get("/admin/projects")
async def admin_projects():
    return {"projects": await run_in_threadpool(projdocs.listing)}


@app.get("/admin/projects/docs")
async def admin_project_docs(folder: str = ""):
    return {"docs": await run_in_threadpool(projdocs.docs, folder)}


@app.get("/admin/projects/shared")
async def admin_project_shared():
    return {"memories": await run_in_threadpool(projdocs.shared_memories)}


@app.get("/admin/models")
async def admin_models():
    """The two model slots (keys never shown) and what each cost over the last 7 days."""
    def work():
        u = models.usage()
        return {"slots": {s: dict(models.public(s), usage=u.get(s, {})) for s in models.FIELDS}}
    return await run_in_threadpool(work)


@app.put("/admin/models/{slot}")
async def admin_model_set(slot: str, request: Request):
    try:
        out = await run_in_threadpool(models.set_slot, slot, await request.json())
    except ValueError as e:
        return JSONResponse({"error": str(e)}, status_code=400)
    if slot == "table" and out.get("on") and out.get("url") and out.get("model"):
        assign_soon("")                                    # switched on: every project gets its tables now
    return out


@app.post("/admin/models/{slot}/test")
async def admin_model_test(slot: str):
    if slot not in models.FIELDS:
        return JSONResponse({"error": f"there is no model slot called {slot}"}, status_code=400)
    return await run_in_threadpool(models.test, slot)


@app.post("/admin/describe")
async def admin_describe(request: Request):
    b = await request.json()
    return {"changed": await run_in_threadpool(describe, b.get("project") or "", (b.get("description") or "").strip()[:4000])}


@app.post("/prompt")
async def prompt_door(request: Request):
    b = await request.json()
    return await run_in_threadpool(prompt_ctx.context, b.get("prompt") or "", b.get("project") or "", b.get("items") or [],
                                   b.get("session_id") or "", str(b.get("last_reply") or "")[:20000],
                                   str(b.get("last_user") or "")[:6000], bool(b.get("dry")) and WHO.get().get("kind") == "owner",
                                   bool(b.get("full")), str(b.get("variant") or ""))


@app.post("/tool/{name}")
async def tool_door(name: str, request: Request):
    if name not in kb_tools.TOOLS:                         # the chat history is an archive: MCP only (founder 2026-11-29)
        return JSONResponse({"error": f"{name} is not a knowledge-base tool. Over plain HTTP only the knowledge-base "
                                      f"tools answer ({', '.join(kb_tools.TOOLS)}); recall is reached over MCP."},
                            status_code=404)
    return {"result": await run_in_threadpool(call_tool, name, await request.json())}


@app.post("/mcp")
async def mcp(request: Request):
    m = await request.json()
    mid, method, params = m.get("id"), m.get("method") or "", m.get("params") or {}
    if mid is None:                                        # a notification: nothing to answer
        return Response(status_code=202)
    if method == "initialize":
        res = {"protocolVersion": params.get("protocolVersion") or "2025-06-18", "capabilities": {"tools": {}},
               "serverInfo": {"name": "keel", "version": "0.1"},
               "instructions": "Keel: recall searches the full chat history and the knowledge bases; kb_* tools "
                               "read and write the knowledge bases."}
    elif method == "ping":
        res = {}
    elif method == "tools/list":
        res = {"tools": [{"name": n, "description": d, "inputSchema": s} for n, (d, s) in SPECS.items()
                         if n in allowed_tools()]}
    elif method == "tools/call":
        res = {"content": [{"type": "text", "text": await run_in_threadpool(
            call_tool, params.get("name") or "", params.get("arguments") or {})}]}
    else:
        return JSONResponse({"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"unknown method {method}"}})
    return JSONResponse({"jsonrpc": "2.0", "id": mid, "result": res})
