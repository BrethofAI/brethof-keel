# Brethof Keel

Keel extends your AI agents' memory. With every prompt it hands your agent what it already knows: its own memories,
the memories every project shares, your rules, the skills that fit and the knowledge that covers the work. Around
that it is a complete data backend for agents and the apps they build: shared knowledge bases, the searchable
history of every session, project documents that keep themselves, a ready database for each app, and one door with
keys. One container, on your machine or your server.

## Install

Docker must be running. Linux:

```bash
curl -fsSL https://downloads.brethof.ai/keel/get.sh | bash
```

Windows, with Docker Desktop:

```powershell
irm https://downloads.brethof.ai/keel/get.ps1 | iex
```

The command makes a folder `keel`, downloads Keel's images and the embedding model (2.2 GB, once), makes your key on
your machine, starts Keel and prints the address of the settings page and the one command that connects your agent
app. Every file it downloads is checked against a list signed with Brethof's release key
([`deploy/get/release-signing.pub`](deploy/get/release-signing.pub)). Run it again to upgrade: your data and your
settings stay.

## Why it is different

- **Every prompt arrives pre-searched.** Before your agent reads your prompt, Keel has searched its memory, the
  shared memories, your rules, your skills and your knowledge bases, and put what fits in front of it.
- **It extends the memory your agents already have.** Claude Code keeps its memory, Hermes keeps its own. Keel adds
  what they lack: memory shared across projects and agents, knowledge bases, the full history.
- **One memory across all your agents and apps.** A rule, a memory or a fact saved once reaches every agent in every
  project, whichever agent app it runs in.
- **Projects that document themselves.** Each project keeps its plan, its atlas and its product sheet. When a long
  session compacts, the agent files what was decided, built and found into them by itself.
- **See everything your agents keep.** One page shows every project's plan, map, product sheet, rules and memories.
- **A backend for the apps your agents build.** A database, search by meaning and keys for each app, ready the
  moment the container starts.
- **Everything stays on your machine.** Search by meaning runs on a model inside the pack; your text never leaves it.

## Agent apps

Claude Code, Grok Build, the Grok app, Hermes, Pi and the DeepSeek harness, on Linux and on Windows. One command per
app; the install prints it.

## Licence and prices

- Free for private use, hobby projects, study and research, charities, schools and public bodies, under the
  [PolyForm Noncommercial License 1.0.0](LICENSE.md).
- Business use needs the [commercial licence](COMMERCIAL-LICENSE.md). A company may evaluate Keel free for 30 days.
- Prices are per company, plus tax; a year costs ten months. Buy at <https://brethof.ai/keel/>.

| | Monthly | Yearly |
|---|---|---|
| A one-person business | $9.99 | $99 |
| Up to 5 people | $49.99 | $499 |
| Up to 10 people | $99 | $999 |
| Up to 25 people | $225 | $2,250 |
| Up to 50 people | $425 | $4,250 |
| Up to 100 people | $800 | $8,000 |
| Over 100 people | contact us | contact us |

A person is someone who works with Keel: everyone whose agents or apps connect to it, not each agent.

## What is in this repository

- `keel/`: Keel itself (Python), with the install commands for each agent app.
- `Dockerfile`, `entrypoint.sh`, `reranker/`: how the images are built.
- `deploy/get/`, `deploy/pack/`: the install scripts and the compose file the install uses.
- `deploy/ping-receiver/`: the whole program that receives the daily ping (an installation number and a date;
  it can be switched off on the settings page). See [the privacy text](legal/privacy.md).
- `skills/`: the skills Keel gives your agents.

## Questions and problems

Open an issue here, or write to hello@brethof.ai.
