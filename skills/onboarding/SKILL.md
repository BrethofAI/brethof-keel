---
name: onboarding
description: Move a person's project from whatever they used before (notes, Obsidian, another memory tool, scattered rules files, documents, spreadsheets, old chats) into Keel's way of working, once. Use when a project is new to Keel, when the person asks to onboard, set up or tidy a project for Keel, or when a project has no .keel folder.
---

# onboarding

Every person keeps their work differently: notes apps, Obsidian vaults, another memory system, rules files in three
places, documents that are half plan and half log, spreadsheets, scripts with settings in them. This skill does not
say where to find things; that is different every time, and finding it is your job. It says what the project must
look like when you are done, and where each kind of thing belongs. Look everywhere the person's work lives, decide
what each piece is, and put it in its place.

## The end result

| What it is | Where it ends up | How it looks |
|---|---|---|
| What the project is | `.keel/description.md` | One line. |
| What the person decided to do | `.keel/plan/plan.md` (skill `project-plan`) | Ordered items, each with "Finished when". Only decisions, never ideas or status. |
| What exists and how it connects | `.keel/atlas/` (skill `atlas`) | A root map with a diagram and its connections; one short document per part. |
| The product, if it is sold | `.keel/sheet/sheet.md` (skill `sheet`) | The finished product as on release day; the person approves it. |
| How agents must behave, everywhere | the agent app's global rules file (see "The rules files") | Short bullets, each one a rule an agent would get wrong without it. Keel's section "The plan and the atlas" is in it. |
| How agents must behave in this project | the project's rules file | The same, only this project's own rules. |
| A procedure done again and again | a skill in the agent app's skills folder, made with its skill creator when it has one | A name, a description that says what it does and when to use it, then the steps. |
| A fact about this project an agent should remember | the agent app's own memory | One fact a memory, with why it matters and how to apply it. |
| A lesson that holds for every project | Keel's shared memories: base `shared`, table `memories` (fields key, title, memory, why, how_to_apply, kind) | One row a lesson. Keel hands it to every project's prompts when it fits. |
| Facts that are rows (registers, lists, prices, contacts, measurements, settings) | a Keel knowledge table | See below. |
| An application's own data | a Keel application database | See below. |
| Earlier conversations | Keel's history | Imported by the install for the app it was run for; searchable with `recall`. |
| Passwords, keys, tokens | the person's secret store, never Keel | Point to where they are; never copy a value. |

## How to work

1. **Look first, change nothing.** Go through everything the project uses: the folder, its notes and documents,
   the person's notes tools and vaults, other memory tools, rules files, the agent app's own memory, and Keel's
   history (`recall`) for what was decided in earlier sessions.
2. **Sort.** Decide for each piece which row of the table it belongs to. A document can hold several kinds: a plan
   item, a rule and a list of prices go to three places. Notes that are only a record of what happened are history:
   take out the decisions and facts, and leave the rest where it is.
3. **Show the person the map before moving anything**: what goes where, what you would drop as stale or doubled,
   and the questions only they can answer: what they have decided to do next (the plan), whether a rule still holds,
   what the product promises.
4. **Build the end result.** Write the documents with their skills, the rules and skills in the agent app, the
   memories, the knowledge tables and the databases. Join twins into one; keep the newest where two disagree, and
   ask when you cannot tell.
5. **Leave the old places as they are.** Nothing is deleted or emptied; the person removes the old system when
   they trust the new one. The one exception is the rules files: they are rewritten in place, after the person has
   approved them line by line, with a copy of the old file kept beside each.
6. **Report**: each file, table, database, rule, skill and memory made, what was left out and why, and what waits
   for the person.

## The rules files

Every agent app has a global rules file, loaded in every project, and a project rules file in the project's folder:

| App | Global | Project |
|---|---|---|
| Claude Code | `~/.claude/CLAUDE.md` | `CLAUDE.md` in the project |
| Grok Build, the Grok app | `~/.grok/rules/*.md` | `AGENTS.md` in the project |
| Hermes | `~/.hermes/SOUL.md` | `AGENTS.md` or `.hermes.md` in the project |
| Pi | `~/.pi/agent/AGENTS.md` | `AGENTS.md` in the project |
| DeepSeek harness | `~/.dsh/AGENTS.md` | `AGENTS.md` in the project |

People's rules files grow wild: rules from a year ago, notes, facts, whole procedures, copies of the same rule in
three files, things that contradict each other. Keel's install only added its own section between its marks and
touched nothing else; tidying the rest is this skill's work, and the most delicate part of it.

The end result:
- **The global file holds only the rules that hold in every project**: how this person wants agents to work. The
  project file holds only this project's own rules. A rule sits in one of them, once.
- **A rule is a short bullet an agent would get wrong without it.** Each line loads into every session, so every
  line earns its place.
- **What is not a rule moves out**: a fact goes to memory or a knowledge table, a procedure becomes a skill, a
  description of the project goes to `.keel/description.md`, a plan item to the plan. What no longer holds is dropped.
- **Keel's section "The plan and the atlas" stays as it is**, between its marks.

How:
1. Read both files of every agent app the person uses and sort every line as above.
2. Write the new files beside the old ones and show the person the result: each rule kept, joined, rewritten,
   moved (and where to) or dropped, with the reason in a few words. Go through it with them; they approve, change or
   remove each line. Their words decide.
3. Only then replace the files, with a copy of each old file kept beside it (`CLAUDE.md.before-keel`).

## Knowledge tables

- One table per kind of row: `kb_define(base, table, fields, description)`. The base is the subject (`pricing`,
  `contacts`, `lab`), the table one kind of thing inside it. The description says what one row is and when an agent
  needs it: Keel matches prompts against it, so it decides whether the table is ever pointed to.
- Fields: plain names and types (text, number, date, boolean, json); a field is added later as needed and never lost.
- Rows: `kb_save` with a stable `key` per row, so the same thing saved again replaces itself instead of doubling.
  `kb_search` first, to find a table that already holds this subject.
- A spreadsheet becomes a table: its columns are the fields, its rows the rows, its sheet name the table.

## Application databases

For a person's app or script that keeps its own data (a SQLite file, a CSV it rewrites, a local Postgres), and only
with the person's yes:

- `db_create(name)` makes the database `app_<name>` in Keel, walled off from everything else. Its key comes as a
  one-time claim (`key_create` with `database`): the app collects it and keeps it in its own settings or secret store.
- The app talks plain HTTP with its key: `POST /db/query` with `{"statements": [{"sql": "...", "params": [...]}]}`
  (one transaction, Postgres SQL, its own tables), and `POST /db/embed` with `{"texts": [...]}` for vectors when it
  needs search by meaning (the `vector` extension is on).
- Move the data with the app's own tables made by `CREATE TABLE`, then `INSERT`; change the app's code to call Keel
  instead of its old file; run it and read the data back before saying it works.

## When you are done

The project has its `.keel` documents, the agent app's global and project rules files hold only rules, each once
and approved by the person, the app has its skills, the facts sit in memories and
knowledge tables, the apps use their Keel databases, and nothing of the old system was destroyed. The next session
in this project reads the plan and the atlas and starts working without asking where things are.
