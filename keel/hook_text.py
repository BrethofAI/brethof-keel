"""The words Keel puts in front of an agent, in one place: the hooks print them and the model door adds them on the
wire. Standard library only."""
from __future__ import annotations

PRE = """Add one more section at the END of the summary, titled exactly "TO FILE".

It lists what this stretch of the conversation made true that must outlive the session: each decision, each change \
to how something works, each finding or measurement, each lesson. Only what was decided, changed or found in THIS \
stretch (since the previous summary, if there was one); nothing that an earlier TO FILE already carried.

One line per item, in the exact words used, with its date and, for a decision, who made it. Start each line with \
where it belongs:
  [plan]   something we now want to do, are doing, changed our mind on, or finished (finished items are named so \
they can be removed);
  [atlas: <part>]   how a part of the app works now, or a part that was added or removed;
  [sheet]   what the product promises to its users: a feature, a price, a limit, a platform;
  [knowledge base: <name>]   a row of facts for a table that already exists.
{files}
Do not list small steps, things tried and dropped on the way, or what only matters inside this conversation. \
Do not list rules, skills or notes: those are written by hand. If there is nothing, write "TO FILE: nothing"."""


HEADER = ("KEEL, for this prompt (from your own rules, skills, memories and knowledge bases; search a knowledge base with "
          "kb_search, the chat history with recall):")


def lines_for(out: dict) -> list[str]:
    lines = []
    for r in out.get("rules") or []:
        lines.append(f"- RULE ({r['where']} rules file): {r['text']}")
    for s in out.get("skills") or []:
        lines.append(f"- SKILL that may cover this: {s['text']}")
    for m in out.get("memories") or []:
        lines.append(f"- MEMORY ({m['from']}, {m['name']}), as it stood when written (if it is no longer true, correct or delete it):\n" + "\n".join("    " + x for x in m["text"].splitlines()))
    for t in out.get("tables") or []:
        lines.append(f"- KNOWLEDGE BASE that covers this subject (search it with kb_search): {t['table']}: {t['about']}")
    return lines
