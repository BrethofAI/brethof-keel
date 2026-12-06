---
name: atlas
description: "Write or change a project's atlas (.keel/atlas/): the map of what exists, which part does what and how the parts are connected, with one short document per part. Use when a project has no atlas, before changing how parts are connected, when a part is added or removed, and when filing [atlas] items after a compact."
---

# atlas

The atlas is the project's map of itself: the parts that exist, which part does what, and how they are connected.
With many services or many agents it is the only way to see who hands what to whom. It lives in the project's own
folder, `.keel/atlas/`:

- `atlas.md`: the root map. One page.
- `<part>.md`: one short document for every part on the map.

## The root map, in this order

1. **Header.** What the project is, in two sentences (from `.keel/description.md`), and the line
   `verified <date> against <what was checked>`. A reader trusts the map exactly as far as that line.
2. **The diagram.** A `mermaid` block of boxes and arrows. One box per part, named as its document is named. One
   arrow per connection, labelled with what travels on it. Direction matters more than anything else on the page.
3. **The connections, listed.** For each arrow: who starts it, what travels, and what never travels. This is the
   section that catches the lies ("the door never keeps the app's sign-in" is a connection fact).
4. **The stores.** Every place data lives: what it holds and what it never holds.
5. **The parts.** One line per part saying what it does, each a link to its document: `[hooks](hooks.md)`.
   A part with no document is not on the map yet.

## A part's document

- First line: what the part is and which box on the root map it is.
- What it holds, what it talks to and in which direction, what it never does, and roughly what happens when it
  runs. Described, not measured.
- Where its changing values live (a file, a table, a setting), never the values themselves.
- Its procedures, each as its own section: when it is used, the exact commands (one per block, full paths), what to
  read back to know it worked, and what has actually gone wrong doing it, with the date. Only observed failures.
- Short. When a part's document grows long, the part is really two parts: split it and draw both on the map.

## The rules

1. **Connections are drawn once, in the root.** A part's document does not restate the map.
2. **Changing values live nowhere in the atlas.** No ports, prices, limits, counts, keys. Say where the value lives.
3. **It describes; it gives no advice.** No "never do X", no to-do list, no history. What must be done is the plan;
   a law is a rule in the rules file; what something used to be is in the chat history.
4. **It is written from the code and the running system, never from memory** and never from old notes.

## Writing it

1. List the parts that exist. Draw the arrows with what travels on each. If an arrow cannot be labelled, the
   connection is not understood yet: go and read the code.
2. Check every connection live before saving the root: call the health address, list what is running, read a real
   log line for each flow. Only then write the `verified` line, saying what was checked.
3. Write each part's document, running its procedures' read-backs.
4. Write the root's list of parts last: it links what exists.

## When it changes

- After a compact: the summary's TO FILE section lists [atlas: part] items. Open the document fresh and change only
  the lines concerned. Change the root map only when a part or a connection was added, removed or changed, and then
  refresh its `verified` line with what you checked.
- A new part gets its document, its box, its arrows and its line in the list of parts, all in the same pass.
- When a procedure is run and the page turns out wrong, the page is corrected at the next filing.
