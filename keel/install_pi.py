#!/usr/bin/env python3
"""Connect Pi (earendil-works) on THIS machine to Keel. Served by Keel itself:

    curl -fsS http://127.0.0.1:8700/install/pi | python3 - --key-file <file with the install's key>

Keel sits on Pi's model calls: the door records the turns, adds the matching lines to a prompt and asks for the
TO FILE section when Pi compacts. What it does, each step safe to run again:
  1. makes a connection for this machine's Pi on Keel and keeps its key in ~/.config/keel/pi.key
  2. sends every provider (and model) baseUrl of ~/.pi/agent/models.json through the door (a backup is kept beside
     it); a model address Keel does not know (a local Ollama, your own server) is added to Keel as a service
  3. adds Keel's tools as the MCP server `keel` in ~/.pi/agent/mcp.json
  4. installs the skills project-plan, atlas and sheet into ~/.pi/agent/skills/
  5. puts the section "The plan and the atlas" into ~/.pi/agent/AGENTS.md (between its own marks)
  6. checks: the key reaches Keel's tools, and each model answers through the door
  7. sends this app's rules, its memory and its projects' .keel documents to the settings page's Projects tab, and
     again every 15 minutes when they change (~/.local/share/keel/appsync.py; a user timer or scheduled task)
  8. sends the sessions already on this machine to Keel's history, in the background (--no-history skips it)
The install's key is read from --key-file, or from KEEL_KEY, or asked for at the terminal without showing it."""
import argparse, base64, getpass, json, os, re, shutil, socket, sys, urllib.error, urllib.request

PAYLOAD = "@@PAYLOAD@@"
URL_DEFAULT = "@@URL@@"
HOME = os.path.expanduser("~")
AGENT = os.environ.get("PI_CODING_AGENT_DIR", os.path.join(HOME, ".pi", "agent"))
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


def through_door(api, url, key, name, own, added):
    """The door's address for a model address. Returns (new address, service) or (None, why)."""
    if "/model/" in api and api.startswith(url):
        return api, "already through Keel"
    base = api.rstrip("/")
    suffix = ""
    if base.endswith("/v1"):
        base, suffix = base[:-3], "/v1"
    for known, service in KNOWN:
        if base == known:
            return f"{url}/model/{key}/{service}{suffix}", service
    service = "pi-" + re.sub(r"[^a-z0-9-]", "-", name.lower()).strip("-")[:30]
    # Keel runs in a container: this machine's own 127.0.0.1 is the container's host, host.docker.internal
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


def load_json(path):
    try:
        return json.load(open(path, encoding="utf-8-sig"))
    except FileNotFoundError:
        return {}
    except ValueError:
        sys.exit(f"{path} is not valid JSON; fix or move it, then run this again. Nothing in it was changed.")


def windows_shell_problem():
    """On Windows Pi runs its commands in Git Bash; without one it falls back to bash.exe on the PATH, which is WSL's
    launcher; with Docker Desktop and no Linux of the user's own, that is Docker's internal Linux, which has no
    /bin/bash, so every command fails (measured on the Windows guest, 2026-12-01). The same search as Pi's: its shellPath setting,
    Git in Program Files, the Git on the PATH. Returns the problem, or "" when Pi has a proper bash."""
    if os.name != "nt":
        return ""
    custom = load_json(os.path.join(AGENT, "settings.json")).get("shellPath")
    if custom:
        return "" if os.path.exists(custom) else f"Pi's shellPath ({custom}) does not exist."
    for pf in (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)")):
        if pf and os.path.exists(os.path.join(pf, "Git", "bin", "bash.exe")):
            return ""
    git = shutil.which("git")
    if git:
        try:
            import subprocess
            sh = subprocess.run([git, "var", "GIT_SHELL_PATH"], capture_output=True, text=True, timeout=5).stdout.strip()
            if sh.lower().replace("/", "\\").endswith("\\usr\\bin\\sh.exe"):
                return ""
        except Exception:  # noqa: BLE001
            pass
    return ("Pi has no Git Bash on this machine, so it would run its commands with WSL's bash.exe. With Docker "
            "Desktop and no Linux of your own in WSL, that is Docker's internal Linux, which has no bash: every "
            "command Pi runs would fail (\"execvpe(/bin/bash) failed\"). Install Git "
            "for Windows (https://git-scm.com/download/win; Pi asks for it too), or set shellPath in "
            f"{os.path.join(AGENT, 'settings.json')}, then run this again. Nothing was changed.")


def main():
    ap = argparse.ArgumentParser(description="Connect Pi on this machine to Keel")
    ap.add_argument("--url", default=URL_DEFAULT, help="where Keel answers from this machine")
    ap.add_argument("--key-file", default="", help="a file holding the install's key (KEEL_KEY)")
    ap.add_argument("--name", default="", help="the connection's name on Keel (default: pi-<this machine>)")
    ap.add_argument("--no-history", action="store_true", help="do not send the sessions already on this machine")
    a = ap.parse_args()
    url = a.url.rstrip("/")
    files = json.loads(base64.b64decode(PAYLOAD))
    name = a.name or "pi-" + re.sub(r"[^a-z0-9-]", "-", socket.gethostname().lower()).strip("-")[:30]
    models_path = os.path.join(AGENT, "models.json")

    st, body = call(url, "/health", "")
    if st != 200:
        sys.exit(f"Keel does not answer at {url} ({st or body}). Start the pack first.")
    say(f"Keel answers at {url}")
    problem = windows_shell_problem()
    if problem:
        sys.exit(problem)
    own = owner_key(a)

    # 1. connection
    key_path = os.path.join(HOME, ".config", "keel", "pi.key")
    key = open(key_path).read().strip() if os.path.exists(key_path) else ""
    if key and call(url, "/mcp", key, {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}})[0] == 200:
        say(f"1. this machine's Pi already has a working key ({key_path}); kept")
    else:
        note = "Pi, made by the install command"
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
        say(f"1. connection '{name}' made on Keel; its key is in {key_path}")

    # 2. every model through the door
    models = load_json(models_path)
    if models and not os.path.exists(models_path + ".before-keel"):
        shutil.copy2(models_path, models_path + ".before-keel")
    added, routed, problems, checks = [], [], [], []
    for pname, p in (models.get("providers") or {}).items():
        if not isinstance(p, dict):
            continue
        targets = [(p, pname)] + [(m, f"{pname}-{m.get('id', i)}") for i, m in enumerate(p.get("models") or [])
                                  if isinstance(m, dict) and m.get("baseUrl")]
        for obj, label in targets:
            if not obj.get("baseUrl"):
                continue
            new, how = through_door(obj["baseUrl"], url, key, label, own, added)
            if new is None:
                problems.append(f"{label}: {how}")
                continue
            obj["baseUrl"] = new
            routed.append(f"{label} ({how})")
            checks.append((label, new, p.get("apiKey") or "", "anthropic" in str(obj.get("api") or p.get("api") or "")))
    if models:
        write(models_path, json.dumps(models, indent=2) + "\n", 0o600)
    for s, t in added:
        say(f"   Keel service '{s}' added: {t}")
    say(f"2. models through Keel's door: {', '.join(routed) or 'none found (only built-in providers, which go straight out)'}")
    for p in problems:
        say(f"   NOT ROUTED: {p}")

    # 3. Keel's tools
    mcp_path = os.path.join(AGENT, "mcp.json")
    mcp = load_json(mcp_path)
    mcp.setdefault("mcpServers", {})["keel"] = {"url": url + "/mcp", "headers": {"Authorization": "Bearer " + key},
                                                "description": "Keel: the full chat history (recall) and the knowledge bases"}
    write(mcp_path, json.dumps(mcp, indent=2) + "\n", 0o600)
    say(f"3. MCP server 'keel' in {mcp_path}")

    # 4. skills
    for skill, text in files["skills"].items():
        write(os.path.join(AGENT, "skills", skill, "SKILL.md"), text)
    say("4. skills: " + ", ".join(sorted(files["skills"])))

    # 5. the rules section
    md = os.path.join(AGENT, "AGENTS.md")
    old = open(md, encoding="utf-8-sig").read() if os.path.exists(md) else ""
    block = "<!-- keel -->\n" + files["rules"].strip() + "\n<!-- /keel -->"
    if "<!-- keel" in old and "<!-- /keel -->" in old:
        new_md = re.sub(r"<!-- keel.*?<!-- /keel -->", lambda m: block, old, count=1, flags=re.S)
    else:
        new_md = (old.rstrip("\n") + "\n\n" if old.strip() else "") + block + "\n"
    write(md, new_md)
    say(f"5. the section 'The plan and the atlas' in {md}")

    # 6. the check
    st, body = call(url, "/mcp", key, {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}})
    tools = re.findall(r'"name":\s*"([a-z_]+)"', body) if st == 200 else []
    if "recall" not in tools:
        sys.exit(f"6. CHECK FAILED: the new key does not reach Keel's tools (HTTP {st}).")
    say(f"6. check: the key reaches {len(tools)} tools")
    bad = 0
    for label, addr, pkey, anthropic in checks:
        if anthropic:
            say(f"   {label}: not asked (Anthropic's wire; it answers on the first real turn)")
            continue
        st, body = call(addr, "/models", pkey or "keel", timeout=20)
        bad += st != 200
        say(f"   {label}: {'answers through the door' if st == 200 else f'does NOT answer through the door (HTTP {st}): {body[:160]}'}")
    past_and_docs("pi", "Pi", url, key_path, AGENT, files, a.no_history)
    if bad:
        say("\nA model that does not answer through the door: Keel runs in a container, so a model server on this machine\n"
            "must listen on an address the container can reach (for Ollama: OLLAMA_HOST=0.0.0.0), not only 127.0.0.1.")
        sys.exit(1)
    say("\nDone. Start Pi again (or /reload): its turns are recorded, a prompt gets its matching lines, and its tools include Keel's.")


if __name__ == "__main__":
    main()
