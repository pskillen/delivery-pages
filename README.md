# delivery-pages

A live window into how a piece of work is progressing when AI agents are doing most of it.

Each delivery is one YAML file. Agents change it through a small command, `delivery`, which refuses changes that don't add
up. A page draws the diagram, what needs you, what's happening now and next, and the documents. Nobody redraws
diagrams by hand, so they can't go stale.

![An invented delivery on the page: a question for the owner, a diagram of the phases and what is happening now](docs/page.png)

**Status: the record, the command and the page work**, documents included: every published version stays readable, and a
finished delivery stays on the page after its folder is deleted. `delivery show --markdown` writes a plain `PROGRESS.md` for
places the page can't reach, such as GitHub.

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

To see it on a page, install the `page` extra and start the server in the same repo:

```sh
uv tool install "delivery-pages[page] @ git+https://github.com/pskillen/delivery-pages"
delivery serve
```

**The page has no login.** It listens only on your own machine unless you tell it otherwise. Put a proxy with a login in front
of it before exposing it any further.

- [The page](docs/page.md): settings, running it behind a proxy, and [how it looks on a phone](docs/phone.png).
- [Commands](docs/commands.md): everything `delivery` can do, for agents and people.
- [Guided asks](docs/commands.md#guided-asks-having-something-tried): having the owner try a build with small questions, and
  [how a page sends the answers](docs/answering.md).
- [The record](docs/record.md): every field and rule, for editing by hand or reading from another program.

## Working on it

```sh
uv sync --all-extras --group browser
uv run playwright install chromium
uv run ruff check . && uv run ruff format --check . && uv run pytest
```

`pytest -m "not browser"` leaves out the tests that need a browser. `RANDOM_RECORDS=200` measures the diagram on more random
records than the usual 24. `uv run python tests/picture.py` takes the pictures above again.

Built for my own use and shared as is.

[MIT](LICENSE). The page draws diagrams with a bundled copy of [Mermaid](https://mermaid.js.org/), whose licences, and those of
what it contains, are in [LICENSES.txt](src/delivery_pages/page/web/mermaid/LICENSES.txt).
