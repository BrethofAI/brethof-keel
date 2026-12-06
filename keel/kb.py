"""KNOWLEDGE BASES (founder 2026-11-22: "a humongous upgrade to our memory").

A knowledge base is a PLAIN DATABASE that people, agents and apps save into:
declared tables, every field searchable, the text embedded in the
background for search by meaning. Nothing curates it, judges it or rewrites
it. What is saved is trusted as saved. (The automatic fact-curator over chat
is a later, separate writer into the same tables.)

    base      a named knowledge base: 'divas', 'reviews', 'pearlcity'
    table     one declared table inside it: 'characters', 'episodes'
    name      what every agent sees: kb_<place>_<base>_<table>
              (kb_local_divas_characters). The PLACE is where this storage
              lives. It is a setting, never a fixed list (founder: "we can
              have a hundred different places"). Physical Postgres tables are
              kb_<base>_<table>; the place is added when names are shown, so
              renaming a place renames nothing in the database.

One storage holds only its own bases. Each base lives in exactly one place and
is never copied (founder 2026-11-22). Reaching other places is the hub's job.

NO CONTENT FILTERS, deliberately (founder 2026-11-22): no secret scan, no
refusing writes. "Adding more safety is not making the safety, it's making the
hassle." Undeclared fields are kept in `extra`, never refused. Revisit after
months of real data.

THE BATCH STAMP is the only bookkeeping. Every save is stamped with a batch id
(given or minted) so a script that wrote 5,000 wrong rows can be undone
exactly. It is not for blame: it is one person and their agents.
"""
from __future__ import annotations

import contextvars
import datetime as _dt
import json
import os
import re
import secrets as _secrets

from psycopg.types.json import Jsonb

from . import embed, store, textsearch as recall_pg

# Where this storage lives, as agents see it. Set per install; the hub's admin
# page will own it (step 2). A word, never a number (founder 2026-11-22).
PLACE_RE = re.compile(r"^[a-z][a-z0-9]{0,15}$")
_place = (os.environ.get("KEEL_KB_PLACE") or "local").strip().lower()
PLACE = _place if PLACE_RE.match(_place) else "local"

# PER REQUEST (2026-11-22): the hub says which place it is (its settings
# page) and, for a knowledge key, which bases the key may reach. Both arrive
# as headers only the hub can send (it strips any a caller sends) and are
# bound around the tool call. No access bound = a full device.
_PLACE_CV: contextvars.ContextVar[str] = contextvars.ContextVar("kb_place", default="")
_ACCESS_CV: contextvars.ContextVar[dict | None] = contextvars.ContextVar("kb_access", default=None)


def bind(place: str = "", access: dict | None = None) -> tuple:
    return _PLACE_CV.set(place or ""), _ACCESS_CV.set(access)


def unbind(toks: tuple) -> None:
    _PLACE_CV.reset(toks[0])
    _ACCESS_CV.reset(toks[1])


def place() -> str:
    p = (_PLACE_CV.get() or PLACE).strip().lower()
    return p if PLACE_RE.match(p) else PLACE


def _level(base: str, tbl: str = "") -> str:
    """What this caller may do with one TABLE (founder 2026-11-22: "each table
    is a different knowledge base" — key limits reach single tables). The most
    specific limit wins: "base.table", then "base.prefix*", then "base", then
    the longest base pattern ("ms_*"), then "*". "none" is a limit too: it
    shuts one table inside a base a key otherwise reaches."""
    a = _ACCESS_CV.get()
    if a is None:
        return "write"
    if tbl:
        if f"{base}.{tbl}" in a:
            return _lv(a[f"{base}.{tbl}"])
        pats = sorted((k for k in a if k.startswith(base + ".") and k.endswith("*")
                       and tbl.startswith(k[len(base) + 1:-1])), key=len, reverse=True)
        if pats:
            return _lv(a[pats[0]])
    if base in a:
        return _lv(a[base])
    pats = sorted((k for k in a if k.endswith("*") and k != "*" and "." not in k
                   and base.startswith(k[:-1])), key=len, reverse=True)
    if pats:
        return _lv(a[pats[0]])
    return _lv(a.get("*") or "")


def _lv(v: str) -> str:
    return "" if v == "none" else v


def _base_level(base: str) -> str:
    """The best this caller has anywhere in a base (for listing it at all)."""
    a = _ACCESS_CV.get()
    if a is None:
        return "write"
    lv = {_level(base)} | {_lv(v) for k, v in a.items() if k.startswith(base + ".")}
    return "write" if "write" in lv else "read" if "read" in lv else ""


def _require(base: str, need: str, tbl: str = "") -> None:
    lvl = _level(base, tbl)
    if lvl == "write" or (lvl == "read" and need == "read"):
        return
    what = f"'{shown(base, tbl)}'" if tbl else f"the knowledge base '{base}'"
    raise KBError(f"this key may not {need} {what}"
                  + (" (it may only read it)" if lvl == "read" else "")
                  + ". Keel's settings page sets what each key may reach.")

# Postgres names stop at 63 bytes. kb_ + base(20) + _ + table(28) + _chunk
# and the chunk table's <table>_id column stay under it.
# '_' allowed between words since 2026-11-22 (founder's "ms_divas" ownership
# prefix): a full name kb_<place>_<base>_<table> is split against the bases
# that exist, longest first, and two (base, table) pairs that would make the
# same physical name are refused at kb_define.
BASE_RE = re.compile(r"^[a-z][a-z0-9]*(?:_[a-z0-9]+)*$")
BASE_MAX = 20
TABLE_RE = re.compile(r"^[a-z][a-z0-9_]{0,27}$")
FIELD_RE = re.compile(r"^[a-z][a-z0-9_]{0,39}$")
RESERVED = {"id", "key", "extra", "body", "embedding", "embed_skip", "tsv",
            "batch", "created_at", "updated_at"}

# field type -> Postgres type. 'ref' holds the key of a row in another table of
# the same base; kb_query's `follow` expands it.
TYPES = {
    "text": "text", "number": "double precision", "integer": "bigint",
    "boolean": "boolean", "date": "date", "timestamp": "timestamptz",
    "json": "jsonb", "ref": "text",
}
TEXT_TYPES = {"text"}

MAX_ROWS_PER_SAVE = 5_000
MAX_FIELDS = 60
SEARCH_VALUE_CAP = 1_500          # a search result shows this much of a long field
QUERY_LIMIT_MAX = 1_000
RRF_K = 60

_REG_DDL = """
CREATE TABLE IF NOT EXISTS knowledge_base (
    base        text PRIMARY KEY,
    description text NOT NULL DEFAULT '',
    created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS knowledge_table (
    base        text NOT NULL REFERENCES knowledge_base(base) ON DELETE CASCADE,
    tbl         text NOT NULL,
    description text NOT NULL DEFAULT '',
    fields      jsonb NOT NULL DEFAULT '[]',
    created_at  timestamptz NOT NULL DEFAULT now(),
    updated_at  timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (base, tbl)
);
"""


def _q(name: str) -> str:
    """A field name as a quoted identifier: 'table', 'order' and 'user' are
    good field names and reserved SQL words (found 2026-11-22). Names are
    already held to FIELD_RE, so quoting is all that is needed."""
    return f'"{name}"'


def _n(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


class KBError(ValueError):
    """A caller mistake, said plainly with the fix. Never a backend fault."""


# ── names ────────────────────────────────────────────────────────────────
def phys(base: str, tbl: str) -> str:
    return f"kb_{base}_{tbl}"


def shown(base: str, tbl: str) -> str:
    return f"kb_{place()}_{base}_{tbl}"


def parse(base: str, table: str) -> tuple[str, str]:
    """Accept base+table, or the full shown name in `table` (with or without
    the place). Returns (base, table) validated."""
    base = (base or "").strip().lower()
    table = (table or "").strip().lower()
    if table.startswith("kb_") and not base:
        rest = table[3:]
        if rest.startswith(place() + "_"):
            rest = rest[len(place()) + 1:]
        base, table = _split(rest)
    if not BASE_RE.match(base) or len(base) > BASE_MAX:
        raise KBError(f"base '{base}': lowercase letters and digits, words joined by single "
                      f"'_', starting with a letter, up to {BASE_MAX}, e.g. 'divas' or 'ms_divas'")
    if not TABLE_RE.match(table):
        raise KBError(f"table '{table}': lowercase letters, digits and '_', starting "
                      f"with a letter, up to 28, e.g. 'characters'")
    return base, table


def _known_bases() -> list[str]:
    try:
        with store.connection() as conn:
            cur = conn.cursor()
            cur.execute("SELECT to_regclass('knowledge_base') IS NOT NULL;")
            if not cur.fetchone()[0]:
                return []
            cur.execute("SELECT base FROM knowledge_base;")
            return [r[0] for r in cur.fetchall()]
    except store.NoTenantBound:
        return []


def _split(rest: str) -> tuple[str, str]:
    """'<base>_<table>' -> (base, table): the longest existing base that fits;
    a name no base fits splits at its first '_' (a new base with '_' in it is
    created by passing base and table separately)."""
    for b in sorted(_known_bases(), key=len, reverse=True):
        if rest.startswith(b + "_") and len(rest) > len(b) + 1:
            return b, rest[len(b) + 1:]
    b, _, t = rest.partition("_")
    return b, t


def _base_of(rest: str) -> str:
    """A base given by full name (kb_<place>_<base>, or with a table after it)."""
    known = sorted(_known_bases(), key=len, reverse=True)
    for b in known:
        if rest == b or rest.startswith(b + "_"):
            return b
    return rest


def _ensure(cur) -> None:
    store.ensure_ddl(cur, "knowledge_registry", _REG_DDL)


def _fields(cur, base: str, tbl: str) -> list[dict] | None:
    cur.execute("SELECT fields FROM knowledge_table WHERE base=%s AND tbl=%s;",
                [base, tbl])
    r = cur.fetchone()
    return list(r[0]) if r else None


def _need(cur, base: str, tbl: str) -> list[dict]:
    f = _fields(cur, base, tbl)
    if f is None:
        raise KBError(f"no knowledge base table {shown(base, tbl)}. kb_list shows "
                      f"what exists; kb_define creates a table.")
    return f


# ── declaring ────────────────────────────────────────────────────────────
def _clean_fields(fields) -> list[dict]:
    if isinstance(fields, str):
        try:
            fields = json.loads(fields)
        except ValueError:
            raise KBError("fields: a list like [{\"name\": \"title\", \"type\": \"text\"}]")
    if isinstance(fields, dict):              # {"title": "text", ...} shorthand
        fields = [{"name": k, "type": v} if isinstance(v, str) else {"name": k, **v}
                  for k, v in fields.items()]
    if not isinstance(fields, list) or not fields:
        raise KBError("fields: at least one, e.g. [{\"name\": \"title\", \"type\": \"text\"}]")
    if len(fields) > MAX_FIELDS:
        raise KBError(f"{len(fields)} fields; up to {MAX_FIELDS} per table")
    out, seen = [], set()
    for f in fields:
        if isinstance(f, str):
            f = {"name": f, "type": "text"}
        name = str(f.get("name", "")).strip().lower()
        typ = str(f.get("type", "text")).strip().lower()
        if not FIELD_RE.match(name) or name in RESERVED:
            raise KBError(f"field '{name}': lowercase letters, digits, '_', up to 40, "
                          f"not one of {sorted(RESERVED)}")
        if name in seen:
            raise KBError(f"field '{name}' is declared twice")
        seen.add(name)
        if typ not in TYPES:
            raise KBError(f"field '{name}': type '{typ}' — one of {sorted(TYPES)}")
        c = {"name": name, "type": typ}
        if typ == "ref":
            ref = str(f.get("ref", "")).strip().lower()
            if not TABLE_RE.match(ref):
                raise KBError(f"field '{name}' is a ref: say which table of the same "
                              f"base it points at, e.g. {{\"ref\": \"characters\"}}")
            c["ref"] = ref
        # every text field is embedded unless told not to (founder: "all the
        # text fields", never just one)
        if typ in TEXT_TYPES:
            c["meaning"] = bool(f.get("meaning", f.get("embed", True)))
        if f.get("description"):
            c["description"] = str(f["description"])[:300]
        out.append(c)
    return out


def _body_expr(fields: list[dict]) -> str:
    """The embedded and keyword-searched text of a row, computed IN SQL so a
    save and a re-declaration produce exactly the same text."""
    parts = [f"CASE WHEN nullif({_q(f['name'])}, '') IS NOT NULL "
             f"THEN '{f['name']}: ' || {_q(f['name'])} END"
             for f in fields if f["type"] in TEXT_TYPES and f.get("meaning", True)]
    return f"concat_ws(E'\\n', {', '.join(parts)})" if parts else "''"


def _table_ddl(base: str, tbl: str, fields: list[dict]) -> str:
    p = phys(base, tbl)
    cols = "".join(f"    {_q(f['name'])} {TYPES[f['type']]},\n" for f in fields)
    return f"""
CREATE TABLE IF NOT EXISTS {p} (
    id          bigserial PRIMARY KEY,
    key         text UNIQUE,
{cols}    extra       jsonb NOT NULL DEFAULT '{{}}',
    body        text NOT NULL DEFAULT '',
    embedding   halfvec(768),
    embed_skip  boolean NOT NULL DEFAULT false,
    tsv         tsvector GENERATED ALWAYS AS
                (to_tsvector('simple', body || ' ' || coalesce(key, '') || ' ' || extra::text)) STORED,
    batch       text NOT NULL DEFAULT '',
    created_at  timestamptz NOT NULL DEFAULT now(),
    updated_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS {p}_tsv ON {p} USING gin (tsv);
CREATE INDEX IF NOT EXISTS {p}_hnsw ON {p}
    USING hnsw (embedding halfvec_cosine_ops) WITH (m = 16, ef_construction = 64);
CREATE INDEX IF NOT EXISTS {p}_unembedded ON {p} (id) WHERE embedding IS NULL;
CREATE INDEX IF NOT EXISTS {p}_batch ON {p} (batch);
CREATE TABLE IF NOT EXISTS {p}_chunk (
    {p}_id      bigint NOT NULL REFERENCES {p}(id) ON DELETE CASCADE,
    chunk_idx   int NOT NULL,
    embedding   halfvec(768) NOT NULL,
    PRIMARY KEY ({p}_id, chunk_idx)
);
CREATE INDEX IF NOT EXISTS {p}_chunk_hnsw ON {p}_chunk
    USING hnsw (embedding halfvec_cosine_ops) WITH (m = 16, ef_construction = 64);
"""


def define(base: str, table: str, fields, description: str = "",
           base_description: str = "") -> str:
    """Create a table, or extend one: new fields are added, existing ones must
    keep their type (a type change would reinterpret stored data — refused,
    with the way out). Fields are never dropped here: data stays."""
    base, tbl = parse(base, table)
    _require(base, "write", tbl)
    new = _clean_fields(fields)
    with store.connection() as conn:
        cur = conn.cursor()
        _ensure(cur)
        cur.execute("SELECT pg_advisory_xact_lock(hashtext(%s));", ["kb:" + phys(base, tbl)])
        cur.execute("INSERT INTO knowledge_base (base, description) VALUES (%s, %s) "
                    "ON CONFLICT (base) DO UPDATE SET description = CASE WHEN "
                    "EXCLUDED.description <> '' THEN EXCLUDED.description "
                    "ELSE knowledge_base.description END;",
                    [base, (base_description or "").strip()[:500]])
        old = _fields(cur, base, tbl)
        if old is None:
            # two different (base, table) pairs may spell the same physical
            # name once bases hold '_' (base ms + table divas_x = base ms_divas
            # + table x): refuse the second
            cur.execute("SELECT base, tbl FROM knowledge_table;")
            clash = [(b, t) for b, t in cur.fetchall() if phys(b, t) == phys(base, tbl)]
            if clash:
                raise KBError(f"the name {shown(base, tbl)} is already taken by base "
                              f"'{clash[0][0]}' table '{clash[0][1]}'; choose another table name")
            merged = new
            cur.execute(_table_ddl(base, tbl, merged))
            verb = "created"
        else:
            byname = {f["name"]: f for f in old}
            merged = list(old)
            added = []
            for f in new:
                o = byname.get(f["name"])
                if o is None:
                    merged.append(f)
                    added.append(f)
                    continue
                if o["type"] != f["type"]:
                    raise KBError(f"field '{f['name']}' is {o['type']} in {shown(base, tbl)}; "
                                  f"it cannot become {f['type']}. Declare a new field "
                                  f"under another name and move the values.")
                # the embed flag, description and ref may change
                o.update({k: v for k, v in f.items() if k != "type"})
            for f in added:
                cur.execute(f"ALTER TABLE {phys(base, tbl)} ADD COLUMN IF NOT EXISTS "
                            f"{_q(f['name'])} {TYPES[f['type']]};")
            verb = "extended" if added else "updated"
        if len(merged) > MAX_FIELDS:
            raise KBError(f"{len(merged)} fields; up to {MAX_FIELDS} per table")
        p = phys(base, tbl)
        # a changed set of embedded fields changes the text: rewrite it, and
        # every row whose text moved goes back on the embedding queue
        if old is not None:
            bx = _body_expr(merged)
            cur.execute(f"UPDATE {p} SET body = {bx}, embed_skip = ({bx} = ''), "
                        f"embedding = NULL WHERE body IS DISTINCT FROM {bx};")
            requeued = cur.rowcount
        else:
            requeued = 0
        cur.execute("INSERT INTO knowledge_table (base, tbl, description, fields) "
                    "VALUES (%s, %s, %s, %s) ON CONFLICT (base, tbl) DO UPDATE SET "
                    "fields = EXCLUDED.fields, updated_at = now(), description = CASE "
                    "WHEN EXCLUDED.description <> '' THEN EXCLUDED.description "
                    "ELSE knowledge_table.description END;",
                    [base, tbl, (description or "").strip()[:500], Jsonb(merged)])
        conn.commit()
    if requeued:
        _poke()
    names = ", ".join(f"{f['name']} ({f['type']})" for f in merged)
    tail = (f" {_n(requeued, 'row')} changed text; they are searchable by meaning "
            f"again within minutes." if requeued else "")
    return f"{verb} {shown(base, tbl)}: {names}.{tail}"


# ── saving ───────────────────────────────────────────────────────────────
def _new_batch() -> str:
    return _dt.datetime.now(_dt.timezone.utc).strftime("%Y%m%d-%H%M%S-") + _secrets.token_hex(3)


def _value(f: dict, v):
    if v is None:
        return None
    t = f["type"]
    if t == "json":
        return Jsonb(v)
    if t in ("text", "ref"):
        return v if isinstance(v, str) else json.dumps(v, ensure_ascii=False) \
            if isinstance(v, (dict, list)) else str(v)
    if t == "boolean" and isinstance(v, str):
        return v.strip().lower() in ("1", "true", "yes", "y", "t")
    return v


def save(base: str, table: str, rows, batch: str = "") -> str:
    """Insert rows; a row with a `key` that exists replaces that row's
    declared fields and extra (an upsert). Returns what landed."""
    base, tbl = parse(base, table)
    _require(base, "write", tbl)
    if isinstance(rows, str):
        try:
            rows = json.loads(rows)
        except ValueError:
            raise KBError("rows: a JSON list of objects, e.g. [{\"key\": \"vivienne\", "
                          "\"name\": \"Vivienne\"}]")
    if isinstance(rows, dict):
        rows = [rows]
    if not isinstance(rows, list) or not rows:
        raise KBError("rows: at least one object")
    if len(rows) > MAX_ROWS_PER_SAVE:
        raise KBError(f"{len(rows)} rows in one call; up to {MAX_ROWS_PER_SAVE}. "
                      f"Send them in parts with the same batch id.")
    batch = (batch or "").strip()[:80] or _new_batch()
    with store.connection() as conn:
        cur = conn.cursor()
        _ensure(cur)
        fields = _need(cur, base, tbl)
        byname = {f["name"]: f for f in fields}
        p = phys(base, tbl)
        cols = [f["name"] for f in fields]
        casts = [f"%s::{TYPES[f['type']]}" for f in fields]
        sets = ", ".join(f"{_q(c)} = EXCLUDED.{_q(c)}" for c in cols)
        sql_key = (f"INSERT INTO {p} (key, {', '.join(_q(c) for c in cols)}, extra, batch) "
                   f"VALUES (%s, {', '.join(casts)}, %s, %s) "
                   f"ON CONFLICT (key) DO UPDATE SET {sets}, extra = EXCLUDED.extra, "
                   f"batch = EXCLUDED.batch, updated_at = now() RETURNING id, (xmax = 0);")
        made = replaced = 0
        ids = []
        for i, r in enumerate(rows):
            if not isinstance(r, dict):
                raise KBError(f"row {i + 1} is not an object")
            key = r.get("key")
            key = None if key in (None, "") else str(key)[:300]
            vals, extra = [], {}
            for c in cols:
                vals.append(_value(byname[c], r.get(c)))
            for k, v in r.items():
                if k not in byname and k != "key":
                    extra[k] = v
            try:
                cur.execute(sql_key, [key, *vals, Jsonb(extra), batch])
            except Exception as e:                       # noqa: BLE001
                # a value that does not fit its type: name the row and field,
                # land nothing of this call (one transaction), say it plainly
                conn.rollback()
                raise KBError(f"row {i + 1}{' (key ' + key + ')' if key else ''}: "
                              f"{str(e).splitlines()[0]} — nothing from this call was "
                              f"saved. Fix the value and send it again.") from None
            rid, fresh = cur.fetchone()
            ids.append(rid)
            if fresh:
                made += 1
            else:
                replaced += 1
        bx = _body_expr(fields)
        cur.execute(f"UPDATE {p} SET body = {bx}, embed_skip = ({bx} = ''), "
                    f"embedding = CASE WHEN body IS DISTINCT FROM {bx} "
                    f"THEN NULL ELSE embedding END WHERE id = ANY(%s);", [ids])
        conn.commit()
    _poke()
    parts = [f"{made} new"] + ([f"{replaced} replaced"] if replaced else [])
    return (f"saved to {shown(base, tbl)}: {', '.join(parts)}. batch {batch} "
            f"(kb_delete with this batch removes exactly these). Searchable by "
            f"keyword now, by meaning within minutes.")


def _poke() -> None:
    from . import drain
    drain.wake()


# ── reading ──────────────────────────────────────────────────────────────
def _row_cols(fields: list[dict]) -> str:
    return ", ".join(["id", "key"] + [_q(f["name"]) for f in fields]
                     + ["extra", "batch", "created_at", "updated_at"])


def _row_dict(fields: list[dict], r, cap: int = 0) -> dict:
    names = ["id", "key"] + [f["name"] for f in fields] + ["extra", "batch",
                                                           "created_at", "updated_at"]
    d = {}
    for n, v in zip(names, r):
        if n == "extra":
            if v:
                d.update({k: x for k, x in v.items() if k not in d})
            continue
        if v is None:
            continue
        if isinstance(v, (_dt.date, _dt.datetime)):
            v = v.isoformat()
        if cap and isinstance(v, str) and len(v) > cap:
            v = v[:cap] + f"… [{len(v)} chars; kb_query by key for all]"
        d[n] = v
    return d


_OPS = {"=": "=", "!=": "<>", ">": ">", ">=": ">=", "<": "<", "<=": "<=",
        "like": "ILIKE", "in": "IN"}


def _where(fields: list[dict], where) -> tuple[str, list]:
    """{"field": value} or {"field": {">=": x, "<": y}}; like is ILIKE with %;
    in takes a list. Undeclared names are looked up in extra (as text)."""
    if not where:
        return "", []
    if isinstance(where, str):
        try:
            where = json.loads(where)
        except ValueError:
            raise KBError("where: an object, e.g. {\"character\": \"vivienne\", "
                          "\"episode\": {\">=\": 3}}")
    if not isinstance(where, dict):
        raise KBError("where: an object of field: value")
    byname = {f["name"]: f for f in fields}
    std = {"id": "bigint", "key": "text", "batch": "text",
           "created_at": "timestamptz", "updated_at": "timestamptz"}
    sql, args = [], []
    for name, cond in where.items():
        name = str(name).strip().lower()
        if name in byname:
            col, typ = _q(name), TYPES[byname[name]["type"]]
        elif name in std:
            col, typ = name, std[name]
        elif FIELD_RE.match(name):
            col, typ = f"(extra ->> '{name}')", "text"
        else:
            raise KBError(f"where: no field '{name}'")
        conds = cond if isinstance(cond, dict) else {"=": cond}
        for op, v in conds.items():
            o = _OPS.get(str(op).strip().lower())
            if not o:
                raise KBError(f"where: operator '{op}' — one of {sorted(_OPS)}")
            if o == "IN":
                if not isinstance(v, list):
                    raise KBError(f"where: '{name}' in needs a list")
                sql.append(f"{col} = ANY(%s::{typ}[])")
                args.append(v)
            elif o == "ILIKE":
                sql.append(f"{col}::text ILIKE %s")
                args.append(v if "%" in str(v) else f"%{v}%")
            elif v is None:
                sql.append(f"{col} IS {'NOT ' if o == '<>' else ''}NULL")
            else:
                sql.append(f"{col} {o} %s::{typ}")
                args.append(v if typ != "jsonb" else json.dumps(v))
    return " AND ".join(sql), args


def query(base: str, table: str, where=None, order_by: str = "",
          limit: int = 50, follow=None) -> dict:
    """Rows by fields — exact, in full. follow: ref fields to expand into
    the row they point at."""
    base, tbl = parse(base, table)
    _require(base, "read", tbl)
    limit = max(1, min(int(limit or 50), QUERY_LIMIT_MAX))
    with store.connection() as conn:
        cur = conn.cursor()
        _ensure(cur)
        fields = _need(cur, base, tbl)
        w, args = _where(fields, where)
        order = "id"
        if order_by:
            ob = order_by.strip().lower()
            desc = ob.startswith("-") or ob.endswith(" desc")
            ob = ob.lstrip("-").removesuffix(" desc").removesuffix(" asc").strip()
            ok = {f["name"] for f in fields} | {"id", "key", "created_at", "updated_at"}
            if ob not in ok:
                raise KBError(f"order_by: no field '{ob}'")
            order = f"{_q(ob)} {'DESC' if desc else 'ASC'} NULLS LAST, id"
        cur.execute(f"SELECT {_row_cols(fields)} FROM {phys(base, tbl)} "
                    f"{'WHERE ' + w if w else ''} ORDER BY {order} LIMIT %s;",
                    args + [limit])
        rows = [_row_dict(fields, r) for r in cur.fetchall()]
        cur.execute(f"SELECT count(*) FROM {phys(base, tbl)} "
                    f"{'WHERE ' + w if w else ''};", args)
        total = cur.fetchone()[0]
        if isinstance(follow, str):
            follow = [x.strip() for x in follow.split(",") if x.strip()]
        for fname in (follow or []):
            f = next((x for x in fields if x["name"] == fname and x["type"] == "ref"), None)
            if not f:
                raise KBError(f"follow: '{fname}' is not a ref field of {shown(base, tbl)}")
            target = _fields(cur, base, f["ref"])
            if target is None or not _level(base, f["ref"]):
                continue                      # a linked table this key may not read stays closed
            keys = sorted({r[fname] for r in rows if r.get(fname)})
            if not keys:
                continue
            cur.execute(f"SELECT {_row_cols(target)} FROM {phys(base, f['ref'])} "
                        f"WHERE key = ANY(%s);", [keys])
            got = {d["key"]: d for d in (_row_dict(target, r) for r in cur.fetchall())}
            for r in rows:
                if r.get(fname) in got:
                    r.setdefault("_follow", {})[fname] = got[r[fname]]
    return {"table": shown(base, tbl), "total": total, "rows": rows}


def _tables(cur, base: str = "", table: str = "") -> list[tuple[str, str, list]]:
    if table:
        b, t = parse(base, table)
        _require(b, "read", t)
        return [(b, t, _need(cur, b, t))]
    if base:
        b = (base or "").strip().lower()
        if b.startswith("kb_"):
            b = _base_of(b[3:].removeprefix(place() + "_"))
        if not _base_level(b):
            _require(b, "read")
        cur.execute("SELECT base, tbl, fields FROM knowledge_table WHERE base=%s "
                    "ORDER BY tbl;", [b])
        got = [(r[0], r[1], list(r[2])) for r in cur.fetchall()]
        if not got:
            raise KBError(f"no knowledge base '{b}'. kb_list shows what exists.")
        # only the tables THIS caller may read
        return [g for g in got if _level(g[0], g[1])]
    cur.execute("SELECT base, tbl, fields FROM knowledge_table ORDER BY base, tbl;")
    # every table THIS caller may read (a knowledge key sees only its own)
    return [(r[0], r[1], list(r[2])) for r in cur.fetchall() if _level(r[0], r[1])]


def _body_of(fields: list[dict], row: dict) -> str:
    """The text a row WOULD be stored and embedded as — the same lines, order
    and labels as _body_expr builds in SQL — so a candidate can be compared
    with stored rows like for like."""
    return "\n".join(f"{f['name']}: {row[f['name']]}" for f in fields
                     if f["type"] in TEXT_TYPES and f.get("meaning", True)
                     and isinstance(row.get(f["name"]), str) and row[f["name"]] != "")


def search(query_text: str = "", base: str = "", table: str = "", top_k: int = 10,
           where=None, like=None) -> dict:
    """By meaning and by keyword, fused (RRF), over one table, one base, or
    every knowledge base here. Keyword-only when the embedder is down — and
    the result says so.

    like (one table): a candidate ROW instead of a question — {field: value}.
    It is turned into the text a stored row would have and embedded the same
    way rows are (as a document), so _distance compares like with like: an
    identical row comes back near 0. For near-duplicate checks (Marketing's
    reply ledger, 2026-11-22); a plain question is embedded as a query, which
    the model places differently, so its distances never reach 0."""
    q = (query_text or "").strip()
    like_text = ""
    if like:
        if isinstance(like, str):
            try:
                like = json.loads(like)
            except ValueError:
                raise KBError("like: an object of field: value, e.g. {\"text\": \"...\"}")
        if not isinstance(like, dict) or not table:
            raise KBError("like needs one table and an object of field: value")
        with store.connection() as conn:
            cur = conn.cursor()
            _ensure(cur)
            lb, lt = parse(base, table)
            _require(lb, "read", lt)
            like_text = _body_of(_need(cur, lb, lt), like)
        if not like_text:
            raise KBError("like: none of its fields is a text field searched by meaning in "
                          "this table, so there is nothing to compare")
        q = q or like_text
    if not q:
        raise KBError("query_text: what to look for (or like: a candidate row)")
    top_k = max(1, min(int(top_k or 10), 100))
    per = max(top_k * 2, 20)
    if like_text:
        qv = embed.embed_one(embed.windows(like_text)[0], kind="document", timeout=20.0,
                             interactive=True)
    else:
        qv = embed.embed_one(q, kind="query", timeout=20.0, interactive=True)
    kws = recall_pg.fts_keywords(q)
    scored: dict[tuple, float] = {}
    meaning: dict[tuple, float] = {}          # (base, table, id) -> best distance
    words: dict[tuple, float] = {}            # (base, table, id) -> keyword share
    rows: dict[tuple, dict] = {}
    with store.connection() as conn:
        cur = conn.cursor()
        _ensure(cur)
        tabs = _tables(cur, base, table)
        if where and len(tabs) != 1:
            raise KBError("where needs one table: pass table too")
        for b, t, fields in tabs:
            p = phys(b, t)
            w, args = _where(fields, where) if where else ("", [])
            if qv is not None:
                lit = recall_pg._vec_lit(qv)
                if w:
                    # pgvector 0.8: keep scanning until enough rows pass
                    cur.execute("SET LOCAL hnsw.iterative_scan = relaxed_order;")
                cur.execute(f"SELECT id, embedding <=> %s::halfvec FROM {p} "
                            f"WHERE embedding IS NOT NULL {'AND ' + w if w else ''} "
                            f"ORDER BY embedding <=> %s::halfvec LIMIT %s;",
                            [lit] + args + [lit, per])
                for rid, d in cur.fetchall():
                    k = (b, t, rid)
                    meaning[k] = min(meaning.get(k, 9.0), float(d))
                if not w:          # a filtered search skips the windows: no fields there
                    # long rows: a later window can be the better match
                    cur.execute(f"SELECT {p}_id, min(embedding <=> %s::halfvec) FROM "
                                f"(SELECT {p}_id, embedding FROM {p}_chunk ORDER BY "
                                f"embedding <=> %s::halfvec LIMIT %s) c GROUP BY {p}_id;",
                                [lit, lit, per])
                    for rid, d in cur.fetchall():
                        k = (b, t, rid)
                        meaning[k] = min(meaning.get(k, 9.0), float(d))
            if kws:
                hits, ev = recall_pg._idf_fts(cur, p, kws, ("AND " + w) if w else "",
                                              args, per, "id")
                for rid, sc in hits:
                    # the share of the query's keyword weight this row matches,
                    # comparable across tables
                    words[(b, t, rid)] = float(sc) / ev
        # ONE ranking across every table searched (fixed 2026-11-22: ranking
        # each table on its own gave every table's best row the same score,
        # however poor). Each stream is sorted globally, then fused (RRF).
        for rank, k in enumerate(sorted(meaning, key=meaning.get)):
            scored[k] = scored.get(k, 0.0) + 1.0 / (RRF_K + rank + 1)
        for rank, k in enumerate(sorted(words, key=lambda x: -words[x])):
            scored[k] = scored.get(k, 0.0) + 1.0 / (RRF_K + rank + 1)
        best = sorted(scored.items(), key=lambda kv: -kv[1])[:top_k]
        bytab: dict[tuple, list] = {}
        for (b, t, rid), _s in best:
            bytab.setdefault((b, t), []).append(rid)
        fmap = {(b, t): f for b, t, f in tabs}
        for (b, t), ids in bytab.items():
            cur.execute(f"SELECT {_row_cols(fmap[(b, t)])} FROM {phys(b, t)} "
                        f"WHERE id = ANY(%s);", [ids])
            for r in cur.fetchall():
                rows[(b, t, r[0])] = _row_dict(fmap[(b, t)], r, cap=SEARCH_VALUE_CAP)
    # the result's own labels start with '_': no declared field can (FIELD_RE)
    # _distance (2026-11-22, Marketing's reply ledger): the row's best cosine
    # distance to the query (0 = same meaning, its long-text windows
    # included), so a caller can apply a threshold. _match is only a rank
    # fusion score and is not comparable across searches. Absent when the row
    # came from keyword search alone or the embedder did not answer.
    out = [{"_table": shown(b, t), "_match": round(s, 4),
            **({"_distance": round(meaning[(b, t, rid)], 4)} if (b, t, rid) in meaning else {}),
            **rows[(b, t, rid)]}
           for (b, t, rid), s in best if (b, t, rid) in rows]
    res = {"query": q, "hits": out}
    if qv is None:
        res["note"] = ("meaning search did not answer, so this is keyword search only; "
                       "meaning search returns when it is back")
    return res


def catalogue(base: str = "") -> dict:
    """Every knowledge base here (that this caller may read), its tables,
    fields and row counts, and what this caller may do with each."""
    base = (base or "").strip().lower()
    if base.startswith("kb_"):
        base = _base_of(base[3:].removeprefix(place() + "_"))
    with store.connection() as conn:
        cur = conn.cursor()
        _ensure(cur)
        cur.execute("SELECT base, description FROM knowledge_base "
                    + ("WHERE base=%s " if base else "") + "ORDER BY base;",
                    [base.strip().lower()] if base else [])
        bases = [r for r in cur.fetchall() if _base_level(r[0])]
        out = []
        for b, bdesc in bases:
            cur.execute("SELECT tbl, description, fields FROM knowledge_table "
                        "WHERE base=%s ORDER BY tbl;", [b])
            tabs = []
            for t, tdesc, fields in cur.fetchall():
                if not _level(b, t):
                    continue                  # a table this key may not read is not shown
                cur.execute(f"SELECT count(*), count(*) FILTER (WHERE embedding IS NULL "
                            f"AND NOT embed_skip) FROM {phys(b, t)};")
                n, waiting = cur.fetchone()
                tabs.append({"name": shown(b, t), "table": t, "description": tdesc,
                             "you_may": _level(b, t),
                             "rows": n, "not_yet_searchable_by_meaning": waiting,
                             "fields": fields})
            out.append({"base": b, "place": place(), "description": bdesc,
                        "you_may": _base_level(b), "tables": tabs})
    return {"place": place(), "bases": out}


# ── deleting ─────────────────────────────────────────────────────────────
def delete_rows(base: str, table: str, keys=None, ids=None, batch: str = "") -> str:
    base, tbl = parse(base, table)
    _require(base, "write", tbl)
    if isinstance(keys, str):
        keys = [k.strip() for k in keys.split(",") if k.strip()]
    if isinstance(ids, str):
        ids = [int(i) for i in ids.split(",") if i.strip()]
    if not (keys or ids or batch):
        raise KBError("say which rows: keys, ids or batch")
    with store.connection() as conn:
        cur = conn.cursor()
        _ensure(cur)
        _need(cur, base, tbl)
        p = phys(base, tbl)
        n = 0
        if keys:
            cur.execute(f"DELETE FROM {p} WHERE key = ANY(%s);", [list(keys)])
            n += cur.rowcount
        if ids:
            cur.execute(f"DELETE FROM {p} WHERE id = ANY(%s);", [list(ids)])
            n += cur.rowcount
        if batch:
            cur.execute(f"DELETE FROM {p} WHERE batch = %s;", [batch.strip()])
            n += cur.rowcount
        conn.commit()
    return f"deleted {_n(n, 'row')} from {shown(base, tbl)}."


def drop_table(base: str, table: str, confirm: str = "") -> str:
    base, tbl = parse(base, table)
    if _ACCESS_CV.get() is not None:
        raise KBError("a knowledge key cannot delete whole tables; a paired device can")
    if (confirm or "").strip().lower() not in (shown(base, tbl), phys(base, tbl)):
        raise KBError(f"this deletes the whole table and every row in it. To do it, "
                      f"call again with confirm='{shown(base, tbl)}'.")
    with store.connection() as conn:
        cur = conn.cursor()
        _ensure(cur)
        _need(cur, base, tbl)
        cur.execute("SELECT pg_advisory_xact_lock(hashtext(%s));", ["kb:" + phys(base, tbl)])
        cur.execute(f"SELECT count(*) FROM {phys(base, tbl)};")
        n = cur.fetchone()[0]
        cur.execute(f"DROP TABLE IF EXISTS {phys(base, tbl)}_chunk;")
        cur.execute(f"DROP TABLE IF EXISTS {phys(base, tbl)};")
        cur.execute("DELETE FROM knowledge_table WHERE base=%s AND tbl=%s;", [base, tbl])
        cur.execute("DELETE FROM knowledge_base b WHERE base=%s AND NOT EXISTS "
                    "(SELECT 1 FROM knowledge_table t WHERE t.base=b.base);", [base])
        conn.commit()
    return f"dropped {shown(base, tbl)} ({_n(n, 'row')})."


# ── the drainer's view ───────────────────────────────────────────────────
def drain_tables(cur) -> list[tuple[str, str]]:
    """(physical table, text expression) for every knowledge table here — the
    drainer embeds them after chat and records."""
    cur.execute("SELECT to_regclass('knowledge_table') IS NOT NULL;")
    if not cur.fetchone()[0]:
        return []
    cur.execute("SELECT base, tbl FROM knowledge_table ORDER BY base, tbl;")
    return [(phys(b, t), "body") for b, t in cur.fetchall()]
