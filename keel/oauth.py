"""CLOUD AGENTS SIGN IN TO KEEL. Ported from the Brain hub (hub/oauth.py, 2026-11-17), where it was proven with
claude.ai and Grok.

A cloud agent reaches Keel as a remote MCP connector and speaks only the MCP authorization spec (OAuth 2.1 + PKCE):
on a 401 it looks for the server's metadata and sends its human to approve. Keel IS the authorization server; nothing
goes through anyone else. Completing the sign-in makes the connector a CONNECTION (kind agent), and the token it receives is that
connection's own key. Removing the connection on the settings page revokes the connector.

  GET  /.well-known/oauth-protected-resource[/<path>]   where to sign in
  GET  /.well-known/oauth-authorization-server          the endpoints
  POST /oauth/register     RFC 7591 dynamic registration (public clients)
  GET  /oauth/authorize    the approve page
  POST /oauth/approve      the owner's answer -> redirect with a code
  POST /oauth/token        code + PKCE verifier -> the connection's key

On the approve page the owner types a key, and that key decides what the connector gets: the install's own key
(KEEL_KEY) gives the whole memory; the key of a knowledge connection gives exactly that connection's access. Codes and requests live in
memory for five minutes: a restart in that window costs one more click, never a stray key. A code is good once.

It needs a PUBLIC https address in front of Keel to be of use (a tunnel or a server); on 127.0.0.1 only local
agents reach it, and they need no sign-in page.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import html
import json
import secrets
import time
import urllib.parse

import httpx
from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response

import os
import re

from . import connections, doorstate as store

router = APIRouter()
TTL_S = 300
_requests: dict[str, dict] = {}
_codes: dict[str, dict] = {}

_DDL = """CREATE TABLE IF NOT EXISTS oauth_client (
    id TEXT PRIMARY KEY, name TEXT NOT NULL, redirect_uris TEXT NOT NULL, created REAL NOT NULL)"""


def _base(request: Request) -> str:
    return str(request.base_url).rstrip("/")


def _sha(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()


def _prune() -> None:
    now = time.time()
    for d in (_requests, _codes):
        for k in [k for k, v in d.items() if now - v["at"] > TTL_S]:
            d.pop(k, None)


def _ensure() -> None:
    store.connect().execute(_DDL)


@router.get("/.well-known/oauth-protected-resource")
@router.get("/.well-known/oauth-protected-resource/{path:path}")
async def protected_resource(request: Request, path: str = "") -> Response:
    base = _base(request)
    return JSONResponse({"resource": base + ("/" + path if path else ""),
                         "authorization_servers": [base], "bearer_methods_supported": ["header"]})


@router.get("/.well-known/oauth-authorization-server")
async def authorization_server(request: Request) -> Response:
    base = _base(request)
    return JSONResponse({"issuer": base, "authorization_endpoint": base + "/oauth/authorize",
                         "token_endpoint": base + "/oauth/token", "registration_endpoint": base + "/oauth/register",
                         "response_types_supported": ["code"], "grant_types_supported": ["authorization_code"],
                         "code_challenge_methods_supported": ["S256"],
                         "token_endpoint_auth_methods_supported": ["none"],
                         "client_id_metadata_document_supported": True})


def _ok_redirect(uri: str) -> bool:
    p = urllib.parse.urlparse(uri)
    if p.scheme == "https" and p.netloc:
        return True
    return p.scheme == "http" and p.hostname in ("localhost", "127.0.0.1", "::1")


_reg_bucket: dict[str, list] = {}
REGISTER_PER_HOUR = 10


def _register_ok(ip: str) -> bool:
    """Ten registrations an hour per address (security test 2026-11-20: the
    door was open with no limit). A real app registers once."""
    now = time.time()
    b = _reg_bucket.setdefault(ip, [float(REGISTER_PER_HOUR), now])
    b[0] = min(float(REGISTER_PER_HOUR), b[0] + (now - b[1]) * REGISTER_PER_HOUR / 3600.0)
    b[1] = now
    if b[0] < 1:
        return False
    b[0] -= 1
    return True


@router.post("/oauth/register")
async def register(request: Request) -> Response:
    _ensure()
    if not _register_ok(request.client.host if request.client else "?"):
        return JSONResponse({"error": "slow_down", "error_description": "too many registrations from this "
                             "address — try again later"}, status_code=429)
    try:
        b = await request.json()
    except ValueError:
        return JSONResponse({"error": "invalid_client_metadata"}, status_code=400)
    if not isinstance(b, dict):
        return JSONResponse({"error": "invalid_client_metadata"}, status_code=400)
    uris = [str(u) for u in (b.get("redirect_uris") or [])][:10]
    if not uris or not all(_ok_redirect(u) for u in uris):
        return JSONResponse({"error": "invalid_redirect_uri"}, status_code=400)
    name = str(b.get("client_name") or "connector")[:80]
    cid = "oc_" + secrets.token_urlsafe(16)
    store.connect().execute("INSERT INTO oauth_client (id, name, redirect_uris, created) VALUES (?,?,?,?)",
                            (cid, name, json.dumps(uris), time.time()))
    return JSONResponse({"client_id": cid, "client_name": name, "redirect_uris": uris,
                         "token_endpoint_auth_method": "none",
                         "grant_types": ["authorization_code"], "response_types": ["code"]}, status_code=201)


CLIENT_DOC_MAX = 64 * 1024


async def _public_host(url: str) -> bool:
    """A client id URL is fetched only when its host is on the public
    internet: anyone can type a client id, and the hub must not be made to
    call the owner's own network (found 2026-11-18). A name that later
    resolves elsewhere (DNS rebinding) is not covered; the fetch is blind —
    nothing it reads goes back unless the document names itself."""
    import asyncio
    import ipaddress
    import socket
    host = urllib.parse.urlparse(url).hostname or ""
    if not host:
        return False
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    except OSError:
        return False
    for info in infos:
        ip = ipaddress.ip_address(info[4][0].split("%")[0])
        if not ip.is_global:
            return False
    return bool(infos)


async def _client(cid: str) -> dict | None:
    """A registered client, or a client id that is an https URL to its own
    metadata document (how claude.ai identifies itself)."""
    _ensure()
    row = store.connect().execute("SELECT name, redirect_uris FROM oauth_client WHERE id = ?", (cid,)).fetchone()
    if row:
        return {"name": row[0], "redirect_uris": json.loads(row[1])}
    if cid.startswith("https://") and await _public_host(cid):
        try:
            async with httpx.AsyncClient(timeout=8, follow_redirects=False) as c:
                async with c.stream("GET", cid) as r:
                    raw = b""
                    async for chunk in r.aiter_bytes():
                        raw += chunk
                        if len(raw) > CLIENT_DOC_MAX:
                            return None
            doc = json.loads(raw)
            if not isinstance(doc, dict):
                return None
            if r.status_code == 200 and doc.get("client_id") == cid:
                return {"name": str(doc.get("client_name") or urllib.parse.urlparse(cid).hostname)[:80],
                        "redirect_uris": [str(u) for u in doc.get("redirect_uris") or []]}
        except (httpx.HTTPError, ValueError):
            return None
    return None


def _page(title: str, body: str) -> HTMLResponse:
    return HTMLResponse(f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>{html.escape(title)}</title><link rel="icon" href="data:image/svg+xml,%3Csvg xmlns=%22http://www.w3.org/2000/svg%22 viewBox=%220 0 64 64%22%3E%3Crect width=%2264%22 height=%2264%22 rx=%2214%22 fill=%22%230f766e%22/%3E%3Cpath d=%22M32 10v30%22 stroke=%22%23fff%22 stroke-width=%226%22 stroke-linecap=%22round%22/%3E%3Cpath d=%22M12 36c4 12 12 18 20 18s16-6 20-18%22 fill=%22none%22 stroke=%22%23fbbf24%22 stroke-width=%226%22 stroke-linecap=%22round%22/%3E%3Ccircle cx=%2232%22 cy=%2212%22 r=%225%22 fill=%22%23fff%22/%3E%3C/svg%3E">
<style>:root{{--bg:#f7f7f5;--card:#fff;--fg:#1c1c1a;--mut:#6b6b66;--line:#e2e2dd;--acc:#2f5bd3;--bad:#b3261e}}
@media (prefers-color-scheme:dark){{:root{{--bg:#141413;--card:#1d1d1b;--fg:#ecece8;--mut:#9a9a94;--line:#33332f;--acc:#7d9cf0;--bad:#f2867e}}}}
body{{margin:0;background:var(--bg);color:var(--fg);font:15px/1.5 system-ui,sans-serif}}main{{max-width:460px;margin:48px auto;padding:0 16px}}
section{{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:20px}}h1{{font-size:20px;margin:0 0 12px}}
label{{display:block;font-size:13px;color:var(--mut);margin:12px 0 4px}}input,select{{font:inherit;width:100%;padding:7px 9px;border:1px solid var(--line);border-radius:7px;background:var(--bg);color:var(--fg);box-sizing:border-box}}
button{{font:inherit;padding:8px 14px;border-radius:7px;border:1px solid var(--line);background:var(--card);color:var(--fg);cursor:pointer;margin:16px 8px 0 0}}
button.p{{background:var(--acc);border-color:var(--acc);color:#fff}}.mut{{color:var(--mut);font-size:13px}}.bad{{color:var(--bad)}}</style></head>
<body><main><section>{body}</section></main></body></html>""",
                        headers={"Cache-Control": "no-store", "X-Frame-Options": "DENY",
                                 "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; form-action 'self' https: http://localhost:* http://127.0.0.1:*; frame-ancestors 'none'"})


@router.get("/oauth/authorize")
async def authorize(request: Request) -> Response:
    _prune()
    q = request.query_params
    cid, redirect, challenge = q.get("client_id", ""), q.get("redirect_uri", ""), q.get("code_challenge", "")
    client = await _client(cid) if cid else None
    if client is None:
        return _page("Not connected", "<h1>Unknown connector</h1><p>This connector is not registered with this Keel.</p>")
    if redirect not in client["redirect_uris"]:
        return _page("Not connected", "<h1>Wrong return address</h1><p>The connector asked to return somewhere it did not register.</p>")
    if q.get("response_type") != "code" or q.get("code_challenge_method") != "S256" or len(challenge) < 43:
        sep = "&" if "?" in redirect else "?"
        return RedirectResponse(redirect + sep + urllib.parse.urlencode(
            {"error": "invalid_request", "error_description": "PKCE S256 and response_type=code are required",
             **({"state": q["state"]} if q.get("state") else {})}), status_code=302)
    rid = secrets.token_urlsafe(18)
    _requests[_sha(rid)] = {"at": time.time(), "cid": cid, "name": client["name"], "redirect": redirect,
                            "challenge": challenge, "state": q.get("state", "")}
    return _page("Approve connector", f"""<h1>Connect {html.escape(client['name'])} to Keel?</h1>
<p>What it may reach depends on the key you type below. You can remove it at any time on the settings page.</p>
<p class="mut"><b>The key of a knowledge connection:</b> it gets exactly what that key may reach (for example, read on two knowledge bases) and nothing else.<br>
<b>This install's own key:</b> it gets everything: the chat history, every knowledge base, and making databases and keys.</p>
<form method="post" action="/oauth/approve"><input type="hidden" name="request" value="{html.escape(rid)}">
<label>Key</label><input type="password" name="password" autocomplete="off" required>
<button class="p" name="answer" value="approve">Approve</button><button name="answer" value="deny" formnovalidate>Deny</button></form>""")


@router.post("/oauth/approve")
async def approve(request: Request) -> Response:
    _prune()
    form = await request.form()
    req = _requests.pop(_sha(str(form.get("request") or "")), None)
    if req is None:
        return _page("Expired", "<h1>This request expired</h1><p>Start connecting again from the agent.</p>")
    sep = "&" if "?" in req["redirect"] else "?"
    back = {"state": req["state"]} if req["state"] else {}
    if form.get("answer") != "approve":
        return RedirectResponse(req["redirect"] + sep + urllib.parse.urlencode({"error": "access_denied", **back}),
                                status_code=302)
    # WHAT THE CONNECTOR GETS is decided by the key the owner types (2026-11-29, found when the Grok Bot was being
    # connected: the page only offered the whole memory). The install's own key gives the whole memory, as an agent
    # connection. The key of a KNOWLEDGE connection gives exactly what that key may reach and nothing more: the
    # connector becomes a knowledge connection of its own with the same access.
    want = os.environ.get("KEEL_KEY", "")
    pw = str(form.get("password") or "").strip()
    grant = None
    if want and pw and hmac.compare_digest(pw, want):
        grant = {"kind": "agent", "access": None}
    elif pw:
        c = await asyncio.to_thread(connections.check, pw)
        if c and c["kind"] == "knowledge" and c.get("access"):
            grant = {"kind": "knowledge", "access": c["access"]}
    if grant is None:
        await asyncio.sleep(1)
        _requests[_sha(str(form.get("request")))] = req           # let them try again
        return _page("Wrong key", '<h1>Wrong key</h1><p class="bad">That is neither this install\'s key nor the key '
                                  'of a knowledge connection.</p><p>Go back and try again.</p>')
    code = secrets.token_urlsafe(32)
    _codes[_sha(code)] = {"at": time.time(), "cid": req["cid"], "redirect": req["redirect"],
                          "challenge": req["challenge"], "name": req["name"], "grant": grant}
    return RedirectResponse(req["redirect"] + sep + urllib.parse.urlencode({"code": code, **back}), status_code=302)


@router.post("/oauth/token")
async def token(request: Request) -> Response:
    _prune()
    form = await request.form()
    if form.get("grant_type") != "authorization_code":
        return JSONResponse({"error": "unsupported_grant_type"}, status_code=400)
    c = _codes.pop(_sha(str(form.get("code") or "")), None)
    verifier = str(form.get("code_verifier") or "")
    if c is None or c["cid"] != form.get("client_id") or c["redirect"] != form.get("redirect_uri"):
        return JSONResponse({"error": "invalid_grant"}, status_code=400)
    calc = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    if not hmac.compare_digest(calc, c["challenge"]):
        return JSONResponse({"error": "invalid_grant", "error_description": "PKCE check failed"}, status_code=400)
    # THE CONNECTION IS MADE HERE, not at approval: a sign-in that never completes (a wrong verifier, a closed tab)
    # must not leave a connection nobody holds the key of (found in the first test, 2026-11-29).
    def _make():
        base = re.sub(r"[^a-z0-9_-]+", "-", c["name"].lower()).strip("-")[:28] or "connector"
        if not base[0].isalpha():
            base = "c-" + base
        taken = {x["name"] for x in connections.listing()}
        name, n = base, 2
        while name in taken:
            name, n = f"{base}-{n}", n + 1
        g = c.get("grant") or {"kind": "agent", "access": None}
        return connections.create(name, g["kind"], g["access"], "signed in as a cloud connector: " + c["cid"][:120])
    try:
        got = await asyncio.to_thread(_make)
    except Exception as e:                                          # noqa: BLE001
        return JSONResponse({"error": "server_error", "error_description": str(e)[:200]}, status_code=500)
    return JSONResponse({"access_token": got["key"], "token_type": "Bearer"},
                        headers={"Cache-Control": "no-store", "Pragma": "no-cache"})
