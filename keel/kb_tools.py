"""The knowledge-base tools, copied from the Brain (api/kb_tools.py, 2026-11-22). Thin wrappers over core/kb: a caller's mistake comes back as a
plain sentence with the fix, never as "memory backend error"."""
from __future__ import annotations

import json

from . import kb

_STR = {"type": "string"}
_INT = {"type": "integer"}
_ANY = {}                                    # object, list or JSON text


def _schema(props: dict, required: list[str]) -> dict:
    return {"type": "object", "properties": props, "required": required}


def _here(place: str) -> str:
    """A call that names a place: this storage answers only for its own (the
    hub routes calls for other places before they get here)."""
    p = (place or "").strip().lower()
    if p and p != kb.place():
        return (f"Not done: this memory's knowledge bases live in '{kb.place()}', not '{p}', "
                f"and no hub route to '{p}' is set up.")
    return ""


def _run(fn, *a, **kw) -> str:
    try:
        out = fn(*a, **kw)
    except kb.KBError as e:
        return f"Not done: {e}"
    if isinstance(out, (dict, list)):
        return json.dumps(out, ensure_ascii=False, default=str)
    return str(out)


def kb_list(base: str = "", place: str = "") -> str:
    return _here(place) or _run(kb.catalogue, base)


def kb_define(base: str, table: str, fields=None, description: str = "",
              base_description: str = "", place: str = "") -> str:
    return _here(place) or _run(kb.define, base, table, fields, description, base_description)


def kb_save(base: str = "", table: str = "", rows=None, batch: str = "", place: str = "") -> str:
    return _here(place) or _run(kb.save, base, table, rows, batch)


def kb_search(query_text: str = "", base: str = "", table: str = "", top_k: int = 10,
              where=None, place: str = "", like=None) -> str:
    return _here(place) or _run(kb.search, query_text, base, table, top_k, where, like)


def kb_query(base: str = "", table: str = "", where=None, order_by: str = "",
             limit: int = 50, follow=None, place: str = "") -> str:
    return _here(place) or _run(kb.query, base, table, where, order_by, limit, follow)


def kb_delete(base: str = "", table: str = "", keys=None, ids=None,
              batch: str = "", place: str = "") -> str:
    return _here(place) or _run(kb.delete_rows, base, table, keys, ids, batch)


def kb_drop(base: str = "", table: str = "", confirm: str = "", place: str = "") -> str:
    return _here(place) or _run(kb.drop_table, base, table, confirm)


TOOLS = {"kb_list": kb_list, "kb_define": kb_define, "kb_save": kb_save,
         "kb_search": kb_search, "kb_query": kb_query, "kb_delete": kb_delete,
         "kb_drop": kb_drop}

READ_ONLY = {"kb_list", "kb_search", "kb_query"}
ADDITIVE = {"kb_define", "kb_save"}

_NAME = ("Tables are named kb_<place>_<base>_<table> (e.g. kb_local_divas_characters): "
         "a knowledge base, where it lives, which base, which table. Pass base + table, "
         "or the full name as table. Knowledge bases can live in several places (this "
         "computer, a server…): a full name or `place` reaches that place; kb_list and "
         "kb_search with neither ask every place this hub reaches.")

SPECS: dict[str, tuple[str, dict]] = {
    "kb_list": (
        "KNOWLEDGE BASES — see what exists here: every base, its tables, their "
        "fields and row counts. A knowledge base is a plain database of facts saved "
        "by people, agents and apps (research, measurements, characters, episodes, "
        "posts…), searchable by meaning and by field. Nothing rewrites it: what is "
        "saved stays as saved. " + _NAME,
        _schema({"base": _STR}, [])),
    "kb_define": (
        "Create a knowledge-base table, or add fields to one. fields: a list of "
        "{name, type, description?, meaning?, ref?}; type is text, number, integer, "
        "boolean, date, timestamp, json or ref (ref holds the key of a row in another "
        "table of the same base: {\"name\": \"character\", \"type\": \"ref\", \"ref\": "
        "\"characters\"}). Every text field is searchable by meaning unless "
        "meaning is false (for urls, codes, ids). Existing fields keep their type; nothing is ever dropped "
        "here. The base is created with its first table. " + _NAME,
        _schema({"base": _STR, "table": _STR, "fields": _ANY, "description": _STR,
                 "base_description": _STR}, ["base", "table", "fields"])),
    "kb_save": (
        "Save rows into a knowledge-base table. rows: a list of objects (up to 5,000 "
        "a call) using the table's field names; a row with a `key` that already "
        "exists is replaced, so give rows a stable key when they will be updated. "
        "Fields the table does not declare are kept too. Every save is stamped with "
        "a batch id (pass your own to group several calls); kb_delete with it undoes "
        "exactly that save. Searchable by keyword at once, by meaning within seconds "
        "to minutes. " + _NAME,
        _schema({"base": _STR, "table": _STR,
                 "rows": {"type": "array", "items": {"type": "object"}},
                 "batch": _STR}, ["table", "rows"])),
    "kb_search": (
        "Search knowledge bases by meaning and keyword together: one table, one "
        "base, or (with neither) every knowledge base here. where (one table only) "
        "narrows by fields first, e.g. {\"character\": \"vivienne\"}. Each hit carries "
        "_distance (cosine distance to the query by meaning, 0 = same; absent for "
        "keyword-only hits) for thresholds, and _match (the ranking score). For a "
        "near-duplicate check pass like={field: value} (one table) instead of a "
        "question: the candidate is read exactly as a stored row would be, so an "
        "identical row comes back near _distance 0. Long values "
        "are shortened in results; kb_query by key returns a row whole. " + _NAME,
        _schema({"query_text": _STR, "base": _STR, "table": _STR, "top_k": _INT,
                 "where": {"type": "object"}, "like": {"type": "object"}}, [])),
    "kb_query": (
        "Read rows of one knowledge-base table by their fields, exactly and in full. "
        "where: {\"field\": value} or {\"field\": {\">=\": 3, \"<\": 9}}; operators "
        "= != > >= < <= like in. order_by: a field, '-field' for descending. follow: "
        "ref fields to expand into the rows they point at (under _follow). Returns the total count "
        "too. " + _NAME,
        _schema({"base": _STR, "table": _STR, "where": {"type": "object"},
                 "order_by": _STR, "limit": _INT,
                 "follow": {"type": "array", "items": _STR}}, ["table"])),
    "kb_delete": (
        "Delete rows from a knowledge-base table: by keys, by ids, or a whole batch "
        "(the id a save returned). " + _NAME,
        _schema({"base": _STR, "table": _STR,
                 "keys": {"type": "array", "items": _STR},
                 "ids": {"type": "array", "items": _INT},
                 "batch": _STR}, ["table"])),
    "kb_drop": (
        "Delete a whole knowledge-base table and every row in it. confirm must repeat "
        "the table's full name (kb_<place>_<base>_<table>) — ask your human first. "
        + _NAME,
        _schema({"base": _STR, "table": _STR, "confirm": _STR}, ["table", "confirm"])),
}


for _n, (_d, _sch) in SPECS.items():
    _sch["properties"]["place"] = _STR
