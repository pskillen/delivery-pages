# The record

A delivery is one file, `delivery.yaml`, kept beside its notes. The [`delivery` command](commands.md) is the usual way to
change it. You can also edit it by hand: comments, key order and quoting survive later commands, and `delivery check` says
what is wrong. Leave a hand-edited file broken and every command refuses to touch it until it is mended.

```yaml
delivery: herb-garden
repo: allotment
title: Plant a herb garden
updated: 2030-04-01T09:30Z
phases:
  - {id: design, title: Design}
  - {id: beds, title: Raised beds, led-by: builder, milestone: Beds planted}
steps:
  - id: survey
    phase: design
    title: Survey the soil
    kind: research
    status: done
    outcome: Heavy clay, so the beds must be raised.
  - id: soil
    phase: beds
    title: Pick the soil
    kind: owner
    after: [survey]
    status: needs-you
  - id: layout
    phase: beds
    title: Bed layout
    kind: build
    after: [survey]
    stages: {plan: done, build: done, check: todo, fix: active}
    rounds: 1
    runs:
      - {agent: Opus, session: s1, did: [plan, build, fix]}
      - {agent: Sonnet, session: s2, did: [check]}
    prs:
      - https://github.com/example/allotment/pull/12
asks:
  - {id: soil, step: soil, text: Which soil should I order?, recommend: Peat-free, state: open}
docs:
  - {id: beds, step: layout, kind: plan, title: Bed plan, path: plans/beds.md, version: 2, state: draft, approved: 1}
updates:
  - {at: 2030-04-01T09:30Z, text: Digging has begun}
```

## Fields

Fields in **bold** are required. An id is small letters, digits and single hyphens, and is unique within its list. Texts are
a single line, with the longest length in brackets. Times are UTC, `2030-04-01T09:30Z`; a time without `Z` or an offset is
read as local time.

**Delivery:** **`delivery`** (an id), **`repo`** (letters, digits, `.`, `_` and `-`), **`title`** (60), `updated`, `finished`, and the lists `phases`, `steps`,
`asks`, `docs` and `updates`.

**Phase:** **`id`**, **`title`** (48), `led-by`, `milestone` (40).

- `led-by: planner` means one agent plans and others build. `led-by: builder` means the builder also plans.

**Step:**

| Field | Meaning |
|---|---|
| **`id`**, **`phase`**, **`title`** (48) | |
| **`kind`** | `build`, `research`, `design`, `plan`, `owner` (something only a person can do) or `external` (owned by another delivery) |
| `after` | The steps it waits on |
| `stages` | Build steps only, and required there. `build` and `check`, with `plan` unless there is nothing to plan, and `fix` once there has been one. Each is `todo`, `active` or `done`; `check` can also be `failed`; `fix` is never `todo` |
| `rounds` | How many fix rounds there have been |
| `hold` | Build steps only: `blocked`, `parked` or `dropped`. While it is there it is the step's status, and `stages` stay as they were |
| `status` | Every other kind, and required there: `todo`, `active`, `needs-you`, `blocked`, `done`, `parked` or `dropped` |
| `blocked-by` (100) | What a blocked step waits on |
| `external` | `<repo>/<delivery>`, the owner of an external step |
| `runs` | Who worked on it: `agent` (24), `session`, and what they `did` |
| `prs` | Whole addresses of pull requests |
| `outcome` (140) | What came of it |
| `failure` (140) | Build steps only: what the last failed check found. Gone once a check passes |
| `changed` | When its status or a stage last changed |

**Ask:** **`id`**, **`step`**, **`text`** (140), **`state`** (`open`, `answered`, `withdrawn`), `recommend` (100), `why`
(200), `doc`, `answer` (200), `asked`, `closed`.

**Document:** **`id`**, **`step`**, **`kind`**, **`title`** (60), **`path`** (inside the record's folder), **`version`**,
**`state`** (`draft`, `review`, `approved`, `read`), `for` (`owner` or `agents`), `approved` (the last approved version),
`hash` (of the file, without its pictures), `published`. Kinds: `plan`, `design`, `brief`, `report`, `test-plan`, `mock-up`, `screenshots`, `decision-log`,
`note`.

**Update:** **`at`**, **`text`** (140). Newest last.

## Rules

| Rule | Why |
|---|---|
| A build step's status comes from its stages: to do when none has begun, done when Check has passed, active in between. A `hold` covers that while it lasts | It can't disagree with them |
| Build comes after Plan, and Check and Fix after Build. A stage that has begun has a run saying who did it | No step finishes without a passed check |
| One session can't both check a step and build or fix it | The check is independent |
| While Fix is active, Check is to do | Every fix is checked |
| A step is `needs-you` exactly when it is an owner step with an open ask, and only owner steps have open asks | "Needs you" matches the diagram |
| An owner step is never `active` | Active means an agent is working |
| `after` names real steps. Neither steps nor whole phases wait on each other in a loop | The diagram can be drawn |
| The page shows no record over 256 KB, which is about 2,000 updates | Reading junk of that size would hold it up |
| Texts have a longest length | Detail goes in a note |
| A hold can't make a step done, and a step that has passed its check can't be on hold | Only a passed check finishes a step |
| A blocked step says what it waits on | |
| In a finished delivery every step is done, parked or dropped | |
| Anchors, aliases and merges aren't allowed | One change would alter two places |

## Reading it from Python

```python
from pathlib import Path
from delivery_pages import store

delivery = store.read(Path("tmp/herb-garden/delivery.yaml"))
for step in delivery.now:
    print(step.title, step.status, step.stage)
```

`store.read` raises `store.Broken`, whose `problems` say why, when the file isn't a valid record, and `store.Refused` when it
can't be read at all. Statuses, `now`, `next` and `phase_status` are worked out for
you, by the same code the command uses.
