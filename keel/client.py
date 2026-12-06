"""The hooks' side of Keel: where Keel is, which project a folder is, and one POST. Standard library only.

Config: ~/.config/keel/config.json  {"url": "http://127.0.0.1:8700", "key_file": "~/.secrets/keel-key",
                                     "projects": {"/abs/folder": "project_name"}}
A folder not listed takes its own name (lower case, letters, digits and underscores)."""
from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request

CONFIG = os.path.expanduser("~/.config/keel/config.json")
STATE_DIR = os.path.expanduser("~/.local/state/keel")
_GENERIC = {"src", "tmp", "temp", "app", "code", "work", "home", "projects", "repo", "build"}


def config() -> dict:
    try:
        c = json.load(open(CONFIG))
    except (OSError, ValueError):
        c = {}
    c.setdefault("url", "http://127.0.0.1:8700")
    c.setdefault("key_file", "~/.secrets/keel-key")
    c.setdefault("projects", {})
    return c


def project_for(cwd: str, cfg: dict | None = None) -> str:
    """The project of a folder: the longest listed folder that contains it, else the folder's own name."""
    cfg = cfg or config()
    cwd = os.path.abspath(cwd or os.getcwd())
    best = ""
    for folder in cfg["projects"]:
        f = os.path.abspath(os.path.expanduser(folder))
        if (cwd == f or cwd.startswith(f + os.sep)) and len(f) > len(best):
            best = f
    if best:
        return cfg["projects"][best] if best in cfg["projects"] else next(
            v for k, v in cfg["projects"].items() if os.path.abspath(os.path.expanduser(k)) == best)
    path = cwd
    while path and path != os.sep:
        name = re.sub(r"[^a-z0-9_]", "_", os.path.basename(path).lower()).strip("_")[:32]
        if name and name not in _GENERIC and name[0].isalpha():
            return name
        path = os.path.dirname(path)
    return "general"


def post(path: str, body: dict, timeout: float = 20.0, cfg: dict | None = None) -> dict:
    """POST to Keel. Never raises: a failure comes back as {"error": "..."} for the caller to say on stderr."""
    cfg = cfg or config()
    try:
        key = open(os.path.expanduser(cfg["key_file"])).read().strip()
    except OSError as e:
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
