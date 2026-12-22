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
`asks`, `docs` and `updates`. `revisions` and `answers` belong to [guided asks](#guided-asks).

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
(200), `doc`, `answer` (200), `asked`, `closed`. One with `questions` is a [guided ask](#guided-asks).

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

## Guided asks

An ask with `questions` is guided: the owner tries something and answers a few small questions about it. The answers stay
in the record, by question, row and revision. They are also in `test-results.md` beside it, which the command and the page
write again with every change, for agents to read. Don't edit that file.

```yaml guided
delivery: garden-lights
repo: allotment
title: Lights along the path
phases:
  - {id: lights, title: Lights}
steps:
  - {id: try-lights, phase: lights, title: Try the new lights, kind: owner, status: needs-you}
revisions:
  - {id: 2.0.0, title: The first lamps, on: The shed, look: On the inside of the door}
  - {id: 2.1.0, title: Brighter lamps, on: The shed, look: On the inside of the door}
asks:
  - id: try-lights
    step: try-lights
    text: Try the new lights
    state: open
    setup: Wait until dark.
    revision: 2.1.0
    again: [q1.back, q2]
    questions:
      - {id: q1, text: Do the lights come on?, rows: [Front, Back], seal: 0cd99d5b}
      - {id: q2, text: How many lamps are lit?, type: number, min: 0, max: 60, expect: 1 or more}
      - {id: q3, text: What colour is the porch?, pick: [Red, Green]}
answers:
  - {ask: try-lights, q: q1, row: Front, revision: 2.0.0, value: 'yes', at: 2030-04-01T20:00:05Z, by: page}
  - {ask: try-lights, q: q1, row: Back, revision: 2.0.0, value: 'no', note: Only a flicker, at: 2030-04-01T20:00:09Z, by: page}
  - {ask: try-lights, q: q1, row: Back, revision: 2.1.0, value: 'yes', at: 2030-04-02T20:00:00Z, by: page}
  - {revision: 2.1.0, note: The door squeaks, at: 2030-04-02T20:01:00Z, by: agent, read: 2030-04-02T20:01Z}
```

**A guided ask** also has **`questions`**, `setup` (300: what to do before starting), `revision` (what it is about), `again`
(the rows asked again on this revision; without it, all are asked), and `read` (when an agent read the answers). It has no
`recommend`. The commands work out its `answer`, such as `2 as expected, 1 not`.

**Question:** **`id`** (`q1`, or any id), **`text`** (200), and:

| Field | Meaning |
|---|---|
| `type` | `number`, `text` or `ok`. Without one it is yes or no, or a choice if there is a `pick` |
| `pick` | 2 to 6 choices (40). "Something else" is always possible as well |
| `rows` | Only for yes or no: up to 6 names (24), each of which gets an answer. For any other type, ask one question per row. In a command a row is its name in small letters with hyphens, such as `q1.by-the-door` |
| `expect` (60) | The answer if all is well. Yes-or-no questions expect `yes` unless this says `no`. For a number: `5`, `1 or more`, `5 or less` or `1 to 5` |
| `suggest` (60) | Where a number or text will probably be. Nothing is judged by it |
| `unit` (12), `min`, `max` | For a number |
| `seal` | A sum of the text, type and unit, put there with the first answer |

**Revision:** **`id`** (40: what the thing shows of itself, such as a version or a commit), **`title`** (60: what is new in
it), `on` (40: what it runs on), `look` (100: where to see its id), `added`, and `by: page` when the owner named it on the
page before any agent did. Such a one needs no title.

**Answer:** **`at`** and **`by`** (`page` or `agent`), with `ask`, `q`, `row`, `revision`, and either a `value` or `missed`
(`skipped` or `unsure`). `note` (500) is for more. An answer without a `q` is something noticed that
no question asked: a `note`, with the `ask` it came with and the `revision` if there are any, and a `read` of its own.

The page and the commands also keep, and you needn't write: `replaced` (what the owner had answered on the page, if chat
replaced it before anyone had read it), `taps` (a sum of each time the page sent an answer to this row, to know one that is
sent again) and `clock` (for an `ok`, when it was given by the page's own clock, if that isn't `at`).

| Rule | Why |
|---|---|
| Only a Yes to a question of type `ok` is permission. It counts only on the revision it was asked about, while the question is as it was and the ask isn't withdrawn | "Yes, that works" must never pass for "yes, merge it" |
| An `ok` has no rows, expects nothing, isn't asked `again`, and starts with one merge, push, release or deployment and names its target. It can't name a deletion, a reset, formatting or a payment as well | What was allowed is never in doubt |
| A question with answers keeps its text, type and unit | An answer to other words would mean something else |
| One answer for each row and revision. A later one takes its place, but an answer from the page that nobody has read stays beside one from chat | Nothing the owner wrote is lost unread |
| Of what was noticed, one from the page for each ask and revision, and any number from chat | The same |
| A guided ask is `answered` exactly when every row being asked has an answer. "Skipped" and "not sure" are answers | |
| Its `answer` is what the commands work out | Nobody can write in an OK that wasn't given |
| A delivery can't be finished while answers are unread | |

**Upgrade the command and the page's server together, before anyone writes a guided ask.** To an older one a record with a
guided ask is broken: the command refuses to touch it, and the page shows the last good version it remembers. Plain records
work with either.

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
