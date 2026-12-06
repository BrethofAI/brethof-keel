"""THE APP'S OWN RULES AND SKILLS, read from its call (founder 2026-12-02: "rules and skills have to work").

An app on the model door (Hermes, Grok Build and the Grok app, Pi, the DeepSeek harness) sends its model its own rules
files and its skill list with every call; Keel never sees those files, but it sees the call. Each app puts them in
its own place, read here (seen in the first requests of each app on the rig's Linux guest, 2026-12-02):

  Hermes      rules: SOUL.md at the head of the system prompt, and "# Project Context" files
              skills: <available_skills> ... "- name: description" lines
  Grok Build  rules: <user_rule> blocks in the first user message
              skills: "The following skills are available for use:" "- name: description" (+ "Use when:")
  Pi          rules: <project_instructions path=...> in the system prompt
  dsh         rules: "Instructions from: <file>" in a <system-reminder> user message
  any         skills: <skill><name>..</name><description>..</description></skill> (the Agent Skills form)

A rule is a bullet of those files (as for Claude Code's CLAUDE.md); a skill is its name and description. When an app
changes where it puts them, nothing is found and the rig's prompt check fails."""
from __future__ import annotations

import html
import os
import re

_BULLET = re.compile(r"^\s{0,3}([-*]|\d+\.)\s")


def _blocks(text: str) -> list[str]:
    """Text cut into its rules: each bullet with its continuation lines (as keel/hook.py does for CLAUDE.md)."""
    out, cur = [], []
    text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    for line in text.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            if cur:
                out.append(" ".join(cur))
                cur = []
            continue
        if _BULLET.match(line) and cur:
            out.append(" ".join(cur))
            cur = []
        cur.append(line.strip())
    if cur:
        out.append(" ".join(cur))
    return [b for b in out if len(b) >= 40 and _BULLET.match(b)]


_RULE_PLACES = [
    re.compile(r"<user_rule>(.*?)</user_rule>", re.S),                                       # Grok Build
    re.compile(r"<project_instructions[^>]*>(.*?)</project_instructions>", re.S),           # Pi
    re.compile(r"Instructions from: [^\n]+\n(.*?)(?=\nInstructions from: |</system-reminder>|\Z)", re.S),   # dsh
    re.compile(r"# Project Context\n\nThe following project context files have been loaded and should be followed:"
               r"\n\n(.*?)(?=\n## Skills|<available_skills>|\Z)", re.S),                    # Hermes, project files
]
_HERMES_SOUL = re.compile(r"\A(You are Hermes Agent.*?)(?=\nFor help with Hermes Agent itself|\n## Skills|"
                          r"<available_skills>|# Project Context)", re.S)
_SKILL_LISTS = [
    re.compile(r"<available_skills>(.*?)</available_skills>", re.S),                          # Hermes
    re.compile(r"The following skills are available for use:\s*\n(.*?)(?=\n\nThe following |</system-reminder>|\Z)",
               re.S),                                                                         # Grok Build
]
_SKILL_LINE = re.compile(r"^\s*-\s+([A-Za-z0-9][\w.-]*):\s+(.+)$")
_SKILL_XML = re.compile(r"<skill>\s*<name>(.*?)</name>\s*<description>(.*?)</description>", re.S)


def from_messages(msgs: list, text_of) -> list[dict]:
    """The rules and skills an app sent in this call, as the prompt matcher's items. text_of(content) -> str."""
    head = "\n\n".join(text_of(m.get("content")) for m in msgs[:6] if isinstance(m, dict)
                       and m.get("role") in ("system", "developer", "user"))
    items, seen = [], set()

    def add(item: dict) -> None:
        if item["text"] not in seen:
            seen.add(item["text"])
            items.append(item)

    regions = [m.group(1) for rx in _RULE_PLACES for m in rx.finditer(head)]
    soul = _HERMES_SOUL.search(head)
    if soul:
        regions.append(soul.group(1))
    for region in regions:
        for b in _blocks(region):
            add({"kind": "rule", "where": "app", "text": b[:1200]})
    for rx in _SKILL_LISTS:
        for m in rx.finditer(head):
            name, desc = None, ""
            for line in m.group(1).splitlines():
                s = _SKILL_LINE.match(line)
                if s and not line.strip().lower().startswith(("- use when", "- absolute path")):
                    if name:
                        add({"kind": "skill", "name": name, "text": f"{name}: {desc}"[:800]})
                    name, desc = s.group(1), s.group(2).strip()
                elif name and line.strip().lower().startswith("use when:"):
                    desc += " Use when: " + line.split(":", 1)[1].strip()
            if name:
                add({"kind": "skill", "name": name, "text": f"{name}: {desc}"[:800]})
    for m in _SKILL_XML.finditer(head):
        name = m.group(1).strip()      # Pi writes the list as XML: &apos; and &amp; are read back as the characters
        add({"kind": "skill", "name": name, "text": f"{name}: {html.unescape(m.group(2).strip())}"[:800]})
    return items


_KEEL_SKILLS: list[dict] | None = None


def with_keel_skills(items: list[dict]) -> list[dict]:
    """An app that names no skills in its call (the DeepSeek harness in headless mode, rig 2026-12-06) still has
    Keel's own four: the install command put them into its skills folder. They are matched with the prompt like
    any other, and the line says where the text is, so an agent without a skill tool reads the file."""
    global _KEEL_SKILLS
    if any(i.get("kind") == "skill" for i in items):
        return items
    if _KEEL_SKILLS is None:
        from . import install
        found = []
        for name in install.SKILLS:
            m = re.search(r"^description:\s*(.+)$", install._read(os.path.join(install.SKILLS_DIR, name, "SKILL.md")), re.M)
            if m:
                desc = m.group(1).strip().strip("\"'")
                found.append({"kind": "skill", "name": name, "text":
                              f"{name}: {desc} (its text: {name}/SKILL.md in this app's skills folder)"[:800]})
        _KEEL_SKILLS = found
    return items + _KEEL_SKILLS

