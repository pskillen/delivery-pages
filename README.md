# delivery-pages

A live window into how a piece of work is progressing when AI agents are doing most of it.

Each delivery is one YAML file. Agents change it through a small command, `delivery`, which refuses changes that don't add
up. A read-only page draws the diagram, what needs you, what's happening now and next, and the documents. Nobody redraws
diagrams by hand, so they can't go stale.

**Status: the record and the command work. The page is next.** Until then, `delivery show --markdown` writes a plain
`PROGRESS.md` that reads well on GitHub.

## Install

Needs Python 3.11 or later, on Linux or macOS, and [uv](https://docs.astral.sh/uv/).

```sh
uv tool install git+https://github.com/pskillen/delivery-pages
```

## Try it

```sh walkthrough
delivery new herb-garden --title "Plant a herb garden"
cd tmp/herb-garden

delivery phase add beds "Raised beds" --led-by builder --milestone "Beds planted"
delivery step add layout "Bed layout" --phase beds --kind build
delivery stage layout build start --agent Opus --session s1
delivery ask soil "Which soil should I order?" --recommend "Peat-free"
delivery show
```

The last command prints:

```text
allotment/herb-garden: Plant a herb garden (updated 2030-04-01T09:30Z)
NEEDS YOU soil: Which soil should I order? (recommend: Peat-free)
NOW layout: Bed layout [Build active, Opus]
phase beds: Raised beds [needs-you, 0/2 done, milestone: Beds planted]
  layout (build): Bed layout [active, Build active, Opus]
  soil (owner): Which soil should I order? [needs-you]
```

- [Commands](docs/commands.md): everything `delivery` can do, for agents and people.
- [The record](docs/record.md): every field and rule, for editing by hand or reading from another program.

## Working on it

```sh
uv sync
uv run ruff check . && uv run ruff format --check . && uv run pytest
```

Built for my own use and shared as is. The page will have no login of its own: put one in front of it before exposing it
beyond your own machine.

[MIT](LICENSE)
