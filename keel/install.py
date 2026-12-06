"""The install command, served by Keel itself (GET /install/claude-code): one self-contained Python program that
carries the hook program, the three skills and the rules section, so a machine that has only the pack can connect
its Claude Code with one line. Nothing secret is inside it."""
from __future__ import annotations

import base64
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
SKILLS_DIR = os.environ.get("KEEL_SKILLS_DIR", os.path.join(os.path.dirname(HERE), "skills"))
HOOK_FILES = ("__init__.py", "client.py", "transcript.py", "hook_text.py", "hook.py")
SKILLS = ("project-plan", "atlas", "sheet", "onboarding")


def _ascii(text: str) -> str:
    """Windows PowerShell 5 pipes text into python as ASCII: any other character arrives as '?'. Escaped, a dash in a
    comment stays readable and a character inside a string means the same to Python."""
    return text.encode("ascii", "backslashreplace").decode("ascii")


def _read(path: str) -> str:
    with open(path, encoding="utf-8") as f:
        return f.read()


def claude_code(url: str) -> str:
    payload = {"hook": {"keel/" + n: (_read(os.path.join(HERE, n)) if n != "__init__.py" else "") for n in HOOK_FILES},
               "skills": {s: _read(os.path.join(SKILLS_DIR, s, "SKILL.md")) for s in SKILLS},
               "rules": _read(os.path.join(SKILLS_DIR, "rules-section.md")), "appsync": _read(os.path.join(HERE, "appsync.py"))}
    script = _read(os.path.join(HERE, "install_claude_code.py"))
    return _ascii(script.replace('"@@PAYLOAD@@"', json.dumps(base64.b64encode(json.dumps(payload).encode()).decode()))
            .replace("@@URL@@", url.rstrip("/")))


def hermes(url: str) -> str:
    payload = {"skills": {s: _read(os.path.join(SKILLS_DIR, s, "SKILL.md")) for s in SKILLS},
               "rules": _read(os.path.join(SKILLS_DIR, "rules-section.md")), "appsync": _read(os.path.join(HERE, "appsync.py"))}
    script = _read(os.path.join(HERE, "install_hermes.py"))
    return _ascii(script.replace('"@@PAYLOAD@@"', json.dumps(base64.b64encode(json.dumps(payload).encode()).decode()))
            .replace("@@URL@@", url.rstrip("/")))


def grok(url: str) -> str:
    payload = {"hook": {"keel/" + n: (_read(os.path.join(HERE, n)) if n != "__init__.py" else "")
                        for n in HOOK_FILES + ("grok.py",)},
               "skills": {s: _read(os.path.join(SKILLS_DIR, s, "SKILL.md")) for s in SKILLS},
               "rules": _read(os.path.join(SKILLS_DIR, "rules-section.md")), "appsync": _read(os.path.join(HERE, "appsync.py"))}
    script = _read(os.path.join(HERE, "install_grok.py"))
    return _ascii(script.replace('"@@PAYLOAD@@"', json.dumps(base64.b64encode(json.dumps(payload).encode()).decode()))
            .replace("@@URL@@", url.rstrip("/")))


def pi(url: str) -> str:
    payload = {"skills": {s: _read(os.path.join(SKILLS_DIR, s, "SKILL.md")) for s in SKILLS},
               "rules": _read(os.path.join(SKILLS_DIR, "rules-section.md")), "appsync": _read(os.path.join(HERE, "appsync.py"))}
    script = _read(os.path.join(HERE, "install_pi.py"))
    return _ascii(script.replace('"@@PAYLOAD@@"', json.dumps(base64.b64encode(json.dumps(payload).encode()).decode()))
            .replace("@@URL@@", url.rstrip("/")))


def dsh(url: str) -> str:
    payload = {"skills": {s: _read(os.path.join(SKILLS_DIR, s, "SKILL.md")) for s in SKILLS},
               "rules": _read(os.path.join(SKILLS_DIR, "rules-section.md")), "appsync": _read(os.path.join(HERE, "appsync.py"))}
    script = _read(os.path.join(HERE, "install_dsh.py"))
    return _ascii(script.replace('"@@PAYLOAD@@"', json.dumps(base64.b64encode(json.dumps(payload).encode()).decode()))
            .replace("@@URL@@", url.rstrip("/")))
