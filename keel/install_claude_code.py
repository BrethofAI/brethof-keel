#!/usr/bin/env python3
"""Connect Claude Code on THIS machine to Keel. Served by Keel itself, with everything it installs inside it:

    curl -fsS http://127.0.0.1:8700/install/claude-code | python3 - --key-file <file with the install's key>

What it does, each step safe to run again:
  1. puts Keel's hook program in ~/.local/share/keel/hook/
  2. makes a connection for this machine's Claude Code on Keel and keeps its key in ~/.config/keel/key
  3. writes ~/.config/keel/config.json (where Keel is)
  4. wires the four hooks into ~/.claude/settings.json (other hooks there are left alone)
  5. installs the skills project-plan, atlas and sheet into ~/.claude/skills/
  6. puts the section "The plan and the atlas" into ~/.claude/CLAUDE.md (between its own marks)
  7. adds Keel's tools as the MCP server `keel` in ~/.claude.json
  8. checks: Keel answers, and the new key reaches the tools
The install's key is read from --key-file, or from the environment variable KEEL_KEY, or asked for at the
terminal without showing it. It is used once, to make the connection; it is not stored by this program."""
import argparse, base64, shutil, getpass, json, os, re, socket, stat, sys, urllib.error, urllib.request

PAYLOAD = "@@PAYLOAD@@"
URL_DEFAULT = "@@URL@@"
HOME = os.path.expanduser("~")
# the hooks run with the very Python that runs this installer (Windows has no python3; a venv may be first on PATH);
# forward slashes, quoted: Claude Code on Windows runs hooks through Git Bash
PYTHON = '"' + sys.executable.replace("\\", "/") + '"'


def say(msg): print(msg, flush=True)


def write(path, text, mode=0o644):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".keel-tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.chmod(tmp, mode)
    os.replace(tmp, path)


def load_json(path):
    try:
        return json.load(open(path, encoding="utf-8-sig"))
    except FileNotFoundError:
        return {}
    except ValueError:
        sys.exit(f"{path} is not valid JSON; fix or move it, then run this again. Nothing in it was changed.")


def call(url, path, key, body=None, method=None):
    req = urllib.request.Request(url.rstrip("/") + path, json.dumps(body).encode() if body is not None else None,
                                 {"Content-Type": "application/json", "Authorization": "Bearer " + key,
                                  "Accept": "application/json, text/event-stream"}, method=method)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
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


def main():
    ap = argparse.ArgumentParser(description="Connect Claude Code on this machine to Keel")
    ap.add_argument("--url", default=URL_DEFAULT, help="where Keel answers from this machine")
    ap.add_argument("--key-file", default="", help="a file holding the install's key (KEEL_KEY)")
    ap.add_argument("--name", default="", help="the connection's name on Keel (default: claude-code-<this machine>)")
    ap.add_argument("--no-history", action="store_true", help="do not send the Claude Code sessions already on this machine")
    a = ap.parse_args()
    url = a.url.rstrip("/")
    files = json.loads(base64.b64decode(PAYLOAD))
    name = a.name or "claude-code-" + re.sub(r"[^a-z0-9-]", "-", socket.gethostname().lower()).strip("-")[:30]

    st, body = call(url, "/health", "")
    if st != 200:
        sys.exit(f"Keel does not answer at {url} ({st or body}). Start the pack first.")
    say(f"Keel answers at {url}")

    # 1. the hook program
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
    hook = os.path.join(hook_dir, "keel", "hook.py")
    say(f"1. hook program in {hook_dir}")

    # 2. this machine's own connection and key
    key_path = os.path.join(HOME, ".config", "keel", "key")
    key = open(key_path).read().strip() if os.path.exists(key_path) else ""
    if key and call(url, "/mcp", key, {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}})[0] == 200:
        say(f"2. this machine already has a working key ({key_path}); kept")
    else:
        own = owner_key(a)
        st, body = call(url, "/admin/connections", own, {"name": name, "kind": "agent", "note": "Claude Code, made by the install command"})
        if st == 400 and "already exists" in body:
            st, body = call(url, f"/admin/connections/{name}", own, method="DELETE")
            st, body = call(url, "/admin/connections", own, {"name": name, "kind": "agent", "note": "Claude Code, made by the install command"})
        try:
            key = json.loads(body).get("key", "")
        except ValueError:
            key = ""
        if st != 200 or not key:
            sys.exit(f"the connection was not made (HTTP {st}): {body[:200]}. Is that the install's key? Nothing else was changed.")
        write(key_path, key + "\n", 0o600)
        say(f"2. connection '{name}' made on Keel; its key is in {key_path}")

    # 3. where Keel is
    cfg_path = os.path.join(HOME, ".config", "keel", "config.json")
    cfg = load_json(cfg_path)
    cfg.update({"url": url, "key_file": key_path})
    cfg.setdefault("projects", {})
    write(cfg_path, json.dumps(cfg, indent=2) + "\n", 0o600)
    say(f"3. {cfg_path}")

    # 4. the hooks
    sp = os.path.join(HOME, ".claude", "settings.json")
    s = load_json(sp)
    hooks = s.setdefault("hooks", {})
    cmd = f'{PYTHON} "{hook.replace(os.sep, "/")}" '
    want = {"PreCompact": ("", "pre-compact"), "SessionStart": ("compact", "session-start"),
            "UserPromptSubmit": ("", "prompt"), "Stop": ("", "stop")}
    for event, (matcher, arg) in want.items():
        groups = []
        for g in hooks.get(event, []):                       # drop an earlier Keel entry, keep everything else
            hs = [h for h in g.get("hooks", []) if "keel/hook.py" not in str(h.get("command", ""))]
            if hs:
                groups.append(dict(g, hooks=hs))
        h = {"type": "command", "command": cmd + arg}
        if arg == "prompt":
            h["timeout"] = 60                                  # the search model is slow, and it is waited for
        groups.append({"matcher": matcher, "hooks": [h]})
        hooks[event] = groups
    write(sp, json.dumps(s, indent=2) + "\n", stat.S_IMODE(os.stat(sp).st_mode) if os.path.exists(sp) else 0o644)
    say(f"4. four hooks in {sp}")

    # 5. the skills
    for skill, text in files["skills"].items():
        write(os.path.join(HOME, ".claude", "skills", skill, "SKILL.md"), text)
    say("5. skills: " + ", ".join(sorted(files["skills"])))

    # 6. the rules section
    md = os.path.join(HOME, ".claude", "CLAUDE.md")
    old = open(md, encoding="utf-8-sig").read() if os.path.exists(md) else ""
    block = "<!-- keel -->\n" + files["rules"].strip() + "\n<!-- /keel -->"
    if "<!-- keel" in old and "<!-- /keel -->" in old:
        new = re.sub(r"<!-- keel.*?<!-- /keel -->", lambda m: block, old, count=1, flags=re.S)
    else:
        new = (old.rstrip("\n") + "\n\n" if old.strip() else "") + block + "\n"
    write(md, new)
    say(f"6. the section 'The plan and the atlas' in {md}")

    # 7. Keel's tools
    cj = os.path.join(HOME, ".claude.json")
    c = load_json(cj)
    c.setdefault("mcpServers", {})["keel"] = {"type": "http", "url": url + "/mcp", "headers": {"Authorization": "Bearer " + key}}
    write(cj, json.dumps(c, indent=2) + "\n", 0o600)
    say(f"7. MCP server 'keel' in {cj}")

    # 8. the check
    st, body = call(url, "/mcp", key, {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}})
    tools = re.findall(r'"name":\s*"([a-z_]+)"', body) if st == 200 else []
    if "recall" not in tools:
        sys.exit(f"8. CHECK FAILED: the new key does not reach Keel's tools (HTTP {st}).")
    say(f"8. check: the key reaches {len(tools)} tools (recall, kb_search, ...)")

    # 9. the past sessions (founder 2026-12-02: searchable from the first day), in the background
    if not a.no_history:
        import subprocess
        logf = os.path.join(hook_dir, "import-history.log")
        subprocess.Popen([sys.executable, hook, "import-history"], stdin=subprocess.DEVNULL, stdout=open(logf, "w"),
                         stderr=subprocess.STDOUT, start_new_session=True,
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        say(f"9. the Claude Code sessions already on this machine are being sent to Keel's history in the background;\n"
            f"   progress in {logf}. Running this install again sends only what is new (--no-history skips it).")
    say("\nDone. Start a new Claude Code session: its turns are recorded, a prompt gets its matching lines,\n"
        "and a compact files what was decided into the project's .keel folder.")


if __name__ == "__main__":
    main()
