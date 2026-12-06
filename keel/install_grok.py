#!/usr/bin/env python3
"""Connect Grok Build (the `grok` command and the Grok app) on THIS machine to Keel. Served by Keel itself:

    curl -fsS http://127.0.0.1:8700/install/grok | python3 - --key-file <file with the install's key>

Keel sits on Grok's model calls, as it does for the Grok app on studio: the door records the turns, adds the
matching lines to a prompt and asks for the TO FILE section when Grok compacts; two hooks hold the turn after a
compact until the agent has filed. What it does, each step safe to run again:
  1. puts Keel's hook program in ~/.local/share/keel/hook/ and makes a connection for this machine's Grok on Keel
     (its key in ~/.config/keel/grok.key)
  2. sends Grok's calls through the door: the subscription's address ([endpoints] cli_chat_proxy_base_url) and the
     base_url of every [model.*] in ~/.grok/config.toml (a backup is kept beside it); a model address Keel does not
     know (a local Ollama, your own server) is added to Keel as a service
  3. adds Keel's tools as [mcp_servers.keel]
  4. installs the hooks in ~/.grok/hooks/keel.json (after a compact, the turn is held until the agent has filed)
  5. puts the section "The plan and the atlas" into ~/.grok/rules/keel.md and the skills into ~/.grok/skills/
  6. checks: the key reaches Keel's tools, and each custom model answers through the door
  7. sends this app's rules, its memory and its projects' .keel documents to the settings page's Projects tab, and
     again every 15 minutes when they change (~/.local/share/keel/appsync.py; a user timer or scheduled task)
  8. sends the sessions already on this machine to Keel's history, in the background (--no-history skips it)
The install's key is read from --key-file, or from KEEL_KEY, or asked for at the terminal without showing it."""
import argparse, base64, getpass, json, os, re, shutil, socket, sys, urllib.error, urllib.request

PAYLOAD = "@@PAYLOAD@@"
URL_DEFAULT = "@@URL@@"
HOME = os.path.expanduser("~")
# the hooks run with the very Python that runs this installer (Windows has no python3; a venv may be first on PATH);
# forward slashes, quoted: Claude Code on Windows runs hooks through Git Bash
PYTHON = '"' + sys.executable.replace("\\", "/") + '"'
GROK = os.environ.get("GROK_HOME", os.path.join(HOME, ".grok"))
SUBSCRIPTION = "https://cli-chat-proxy.grok.com"
KNOWN = [("https://api.anthropic.com", "anthropic"), ("https://api.openai.com", "openai"),
         ("https://openrouter.ai/api", "openrouter"), ("https://ollama.com", "ollama-cloud"),
         ("https://api.x.ai", "xai")]
LOCAL = re.compile(r"^(https?://)(127\.0\.0\.1|localhost|0\.0\.0\.0|\[::1\])(?=[:/]|$)")


def say(msg): print(msg, flush=True)


def write(path, text, mode=0o644):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".keel-tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.chmod(tmp, mode)
    os.replace(tmp, path)


def past_and_docs(app, label, url, key_path, home, files, no_history):
    """The step after the checks (founder 2026-12-02 and 2026-12-03): this app's sessions from before the install go
    to Keel's history in the background, and its rules, its memory and its projects' .keel documents go to the
    settings page's Projects tab, now and every 15 minutes."""
    import subprocess
    from datetime import datetime, timezone
    prog = os.path.join(HOME, ".local", "share", "keel", "appsync.py")
    write(prog, files["appsync"])
    cfg_path = os.path.join(HOME, ".config", "keel", "appsync.json")
    try:
        cfg = json.load(open(cfg_path, encoding="utf-8"))
    except (OSError, ValueError):
        cfg = {}
    cfg["url"] = url
    me = cfg.setdefault("apps", {}).setdefault(app, {})
    # only what was said BEFORE the connection is "past": after it the door records every turn itself
    me.setdefault("connected", datetime.fromtimestamp(os.path.getmtime(key_path), timezone.utc).isoformat())
    me["key_file"], me["home"] = key_path, home
    write(cfg_path, json.dumps(cfg, indent=1), 0o600)
    quiet = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    r = subprocess.run([sys.executable, prog, "docs"], capture_output=True, text=True, creationflags=quiet)
    t = subprocess.run([sys.executable, prog, "schedule"], capture_output=True, text=True, creationflags=quiet)
    say(f"7. {label}'s rules, its memory and its projects' .keel documents are on Keel's settings page (tab Projects)\n"
        f"   and are sent again when they change: {(t.stdout or t.stderr).strip().replace('keel: ', '')[:300]}"
        + (f"\n   {r.stderr.strip()[:300]}" if r.stderr.strip() else ""))
    if no_history:
        return
    logf = os.path.join(HOME, ".local", "state", "keel", f"history-{app}.log")
    os.makedirs(os.path.dirname(logf), exist_ok=True)
    subprocess.Popen([sys.executable, prog, "history", app], stdin=subprocess.DEVNULL, stdout=open(logf, "w"),
                     stderr=subprocess.STDOUT, start_new_session=True, creationflags=quiet)
    say(f"8. the {label} sessions already on this machine are being sent to Keel's history in the background;\n"
        f"   progress in {logf}. Running this install again sends only what is new (--no-history skips it).")


def call(url, path, key, body=None, method=None, timeout=30):
    req = urllib.request.Request(url.rstrip("/") + path, json.dumps(body).encode() if body is not None else None,
                                 {"Content-Type": "application/json", "Authorization": "Bearer " + key,
                                  "Accept": "application/json, text/event-stream"}, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")
    except Exception as e:  # noqa: BLE001
        return 0, f"{type(e).__name__}: {e}"


def owner_key(a):
    if a.key_file:
        return open(os.path.expanduser(a.key_file)).read().strip()
    if os.environ.get("KEEL_KEY"):
        return os.environ["KEEL_KEY"].strip()
    try:
        tty = open("/dev/tty", "r+")
    except OSError:
        sys.exit("give the install's key with --key-file <file> or in the environment variable KEEL_KEY")
    return getpass.getpass("The install's key (KEEL_KEY of the pack; nothing is shown): ", stream=tty).strip()


def local_models(base):
    """The model names a server on this machine lists, so Keel can tell it from the ones it already reaches."""
    try:
        with urllib.request.urlopen(base.rstrip("/") + "/v1/models", timeout=4) as r:
            data = json.loads(r.read().decode("utf-8", "replace"))
        return [m["id"] for m in (data.get("data") or data.get("models") or []) if isinstance(m, dict) and m.get("id")]
    except Exception:  # noqa: BLE001
        return []


def through_door(addr, url, key, name, own, added):
    if "/model/" in addr and addr.startswith(url):
        return addr, "already through Keel"
    base = addr.rstrip("/")
    suffix = ""
    if base.endswith("/v1"):
        base, suffix = base[:-3], "/v1"
    if base == SUBSCRIPTION:
        return f"{url}/model/{key}/grok{suffix}", "grok"
    for known, service in KNOWN:
        if base == known:
            return f"{url}/model/{key}/{service}{suffix}", service
    service = "grok-" + re.sub(r"[^a-z0-9-]", "-", name.lower()).strip("-")[:30]
    target = LOCAL.sub(r"\1host.docker.internal", base)
    ask = {"name": service, "url": target}
    if target != base:      # a server on this machine: Keel tries it from its container before adding it
        ask.update(check=True, models=local_models(base))
    st, body = call(url, "/admin/upstreams", own, ask)
    if st != 200:
        try:
            why = json.loads(body).get("error") or body
        except ValueError:
            why = body
        return None, f"Keel did not add the service (HTTP {st}): {why[:600]}"
    try:
        got = json.loads(body)
    except ValueError:
        got = {}
    if got.get("reused"):   # Keel already reaches this server under another name
        service = got["name"]
    else:
        added.append((service, target))
    return f"{url}/model/{key}/{service}{suffix}", service


def sections(text):
    """[(header, start, end)] of a TOML file, by its [table] lines."""
    heads = [(m.group(1).strip(), m.start()) for m in re.finditer(r"(?m)^\[([^\[\]\n]+)\]\s*$", text)]
    return [(h, s, heads[i + 1][1] if i + 1 < len(heads) else len(text)) for i, (h, s) in enumerate(heads)]


def set_key(text, table, key, value_toml):
    """Set key = value inside [table], adding the table or the key when missing."""
    for h, s, e in sections(text):
        if h == table:
            body = text[s:e]
            if re.search(rf"(?m)^{re.escape(key)}\s*=", body):
                body = re.sub(rf"(?m)^{re.escape(key)}\s*=.*$", lambda m: f"{key} = {value_toml}", body, count=1)
            else:
                first_nl = body.index("\n") + 1 if "\n" in body else len(body)
                body = body[:first_nl] + f"{key} = {value_toml}\n" + body[first_nl:]
            return text[:s] + body + text[e:]
    return text.rstrip("\n") + f"\n\n[{table}]\n{key} = {value_toml}\n"


def main():
    ap = argparse.ArgumentParser(description="Connect Grok Build on this machine to Keel")
    ap.add_argument("--url", default=URL_DEFAULT, help="where Keel answers from this machine")
    ap.add_argument("--key-file", default="", help="a file holding the install's key (KEEL_KEY)")
    ap.add_argument("--name", default="", help="the connection's name on Keel (default: grok-<this machine>)")
    ap.add_argument("--no-history", action="store_true", help="do not send the sessions already on this machine")
    a = ap.parse_args()
    url = a.url.rstrip("/")
    files = json.loads(base64.b64decode(PAYLOAD))
    name = a.name or "grok-" + re.sub(r"[^a-z0-9-]", "-", socket.gethostname().lower()).strip("-")[:30]
    cfg_path = os.path.join(GROK, "config.toml")

    st, body = call(url, "/health", "")
    if st != 200:
        sys.exit(f"Keel does not answer at {url} ({st or body}). Start the pack first.")
    say(f"Keel answers at {url}")
    own = owner_key(a)

    # 1. hook program and connection
    # where the hook program lives: never in a .keel (that marks a project). Windows: %LOCALAPPDATA%\\keel\\hook
    hook_dir = (os.path.join(os.environ.get("LOCALAPPDATA") or os.path.join(HOME, "AppData", "Local"), "keel", "hook")
                if os.name == "nt" else os.path.join(HOME, ".local", "share", "keel", "hook"))
    old_dir = os.path.join(HOME, ".keel", "hook")          # before 0.1.7: it made ~/.keel look like a project
    if os.path.isdir(old_dir):
        shutil.rmtree(old_dir, ignore_errors=True)
        try:
            os.rmdir(os.path.join(HOME, ".keel"))          # only when nothing else is in it
        except OSError:
            pass
    for rel, text in files["hook"].items():
        write(os.path.join(hook_dir, rel), text)
    grok_py = os.path.join(hook_dir, "keel", "grok.py")
    key_path = os.path.join(HOME, ".config", "keel", "grok.key")
    key = open(key_path).read().strip() if os.path.exists(key_path) else ""
    if key and call(url, "/mcp", key, {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}})[0] == 200:
        say(f"1. hook program in {hook_dir}; this machine's Grok already has a working key ({key_path}); kept")
    else:
        note = "Grok Build, made by the install command"
        st, body = call(url, "/admin/connections", own, {"name": name, "kind": "agent", "note": note})
        if st == 400 and "already exists" in body:
            call(url, f"/admin/connections/{name}", own, method="DELETE")
            st, body = call(url, "/admin/connections", own, {"name": name, "kind": "agent", "note": note})
        try:
            key = json.loads(body).get("key", "")
        except ValueError:
            key = ""
        if st != 200 or not key:
            sys.exit(f"the connection was not made (HTTP {st}): {body[:200]}. Is that the install's key? Nothing else was changed.")
        write(key_path, key + "\n", 0o600)
        say(f"1. hook program in {hook_dir}; connection '{name}' made on Keel; its key is in {key_path}")
    # the hooks read where Keel is and which key from ~/.config/keel/config.json (shared with Claude Code)
    kcfg_path = os.path.join(HOME, ".config", "keel", "config.json")
    try:
        kcfg = json.load(open(kcfg_path))
    except (FileNotFoundError, ValueError):
        kcfg = {}
    kcfg.setdefault("url", url)
    kcfg.setdefault("key_file", key_path)
    kcfg.setdefault("projects", {})
    write(kcfg_path, json.dumps(kcfg, indent=2) + "\n", 0o600)

    # 2. Grok's calls through the door
    text = open(cfg_path, encoding="utf-8-sig").read() if os.path.exists(cfg_path) else ""
    backup = cfg_path + ".before-keel"
    if text and not os.path.exists(backup):
        shutil.copy2(cfg_path, backup)
    added, routed, problems, checks = [], [], [], []
    cur = re.search(r'(?m)^cli_chat_proxy_base_url\s*=\s*"([^"]*)"', text)
    new, how = through_door(cur.group(1) if cur else SUBSCRIPTION + "/v1", url, key, "subscription", own, added)
    text = set_key(text, "endpoints", "cli_chat_proxy_base_url", json.dumps(new))
    routed.append(f"the subscription ({how})")
    for h, s, e in sections(text):
        if not h.startswith("model."):
            continue
        m = re.search(r'(?m)^base_url\s*=\s*"([^"]*)"', text[s:e])
        if not m:
            continue
        new, how = through_door(m.group(1), url, key, h[len("model."):], own, added)
        if new is None:
            problems.append(f"[{h}]: {how}")
            continue
        text = set_key(text, h, "base_url", json.dumps(new))
        routed.append(f"{h[len('model.'):]} ({how})")
        body_now = next(text[s2:e2] for h2, s2, e2 in sections(text) if h2 == h)
        ak = re.search(r'(?m)^api_key\s*=\s*"([^"]*)"', body_now)
        checks.append((h[len("model."):], new, ak.group(1) if ak else "", "messages" in body_now))
    # 3. Keel's tools
    text = set_key(text, "mcp_servers.keel", "url", json.dumps(url + "/mcp"))
    text = set_key(text, "mcp_servers.keel", "headers", '{ "Authorization" = ' + json.dumps("Bearer " + key) + " }")
    write(cfg_path, text, 0o600)
    for s, t in added:
        say(f"   Keel service '{s}' added: {t}")
    say(f"2. Grok's calls through Keel's door: {', '.join(routed)} (backup: {backup})")
    for p in problems:
        say(f"   NOT ROUTED: {p}")
    say(f"3. MCP server 'keel' in {cfg_path}")

    # 4. the hooks
    hooks = {"hooks": {
        "PostCompact": [{"hooks": [{"type": "command", "command": f'{PYTHON} "{grok_py.replace(os.sep, "/")}" post-compact', "timeout": 5}]}],
        "Stop": [{"hooks": [{"type": "command", "command": f'{PYTHON} "{grok_py.replace(os.sep, "/")}" stop-hold', "timeout": 10}]}]}}
    write(os.path.join(GROK, "hooks", "keel.json"), json.dumps(hooks, indent=2) + "\n")
    say(f"4. hooks in {os.path.join(GROK, 'hooks', 'keel.json')}")

    # 5. rules section and skills
    write(os.path.join(GROK, "rules", "keel.md"), files["rules"].strip() + "\n")
    for skill, body_text in files["skills"].items():
        write(os.path.join(GROK, "skills", skill, "SKILL.md"), body_text)
    say(f"5. the section in {os.path.join(GROK, 'rules', 'keel.md')}; skills: " + ", ".join(sorted(files["skills"])))

    # 6. the check
    st, body = call(url, "/mcp", key, {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}})
    tools = re.findall(r'"name":\s*"([a-z_]+)"', body) if st == 200 else []
    if "recall" not in tools:
        sys.exit(f"6. CHECK FAILED: the new key does not reach Keel's tools (HTTP {st}).")
    say(f"6. check: the key reaches {len(tools)} tools")
    bad = 0
    for mname, addr, mkey, anthropic in checks:
        if anthropic:
            say(f"   {mname}: not asked (Anthropic's wire; it answers on the first real turn)")
            continue
        st, body = call(addr, "/models", mkey or "keel", timeout=20)
        bad += st != 200
        say(f"   {mname}: {'answers through the door' if st == 200 else f'does NOT answer through the door (HTTP {st}): {body[:160]}'}")
    past_and_docs("grok", "Grok", url, key_path, GROK, files, a.no_history)
    if bad:
        say("\nA model that does not answer through the door: Keel runs in a container, so a model server on this machine\n"
            "must listen on an address the container can reach (for Ollama: OLLAMA_HOST=0.0.0.0), not only 127.0.0.1.")
        sys.exit(1)
    say("\nDone. Start Grok again: its turns are recorded, a prompt gets its matching lines, and its tools include Keel's.")


if __name__ == "__main__":
    main()
