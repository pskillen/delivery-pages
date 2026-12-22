# Commands

`delivery` changes one [record](record.md) at a time. Each command prints one line and exits with 0. When it can't do what
you asked it exits with 1, writes nothing, and says on standard error what is wrong and how to put it right. A mistyped
command exits with 2. `delivery <command> --help` lists every option.

## A delivery from start to finish

```sh walkthrough
# Create the record in tmp/herb-garden/ and work beside it.
delivery new herb-garden --title "Plant a herb garden"
cd tmp/herb-garden

# Phases and steps.
delivery phase add design "Design"
delivery phase add beds "Raised beds" --led-by builder --milestone "Beds planted"
delivery step add survey "Survey the soil" --phase design --kind research
delivery step add layout "Bed layout" --phase beds --kind build --after survey

# A step without stages has a status.
delivery step status survey active --agent Haiku --session s0
delivery step status survey done --outcome "Heavy clay, so the beds must be raised."

# A question makes an owner step, which stays blue until it is answered.
delivery ask soil "Which soil should I order?" --phase beds --recommend "Peat-free"
delivery step edit layout --after survey,soil
delivery answer soil "Peat-free"

# One session plans and builds; another checks.
delivery stage layout build start --agent Opus --session s1
echo "# Bed plan" > plans/beds.md
delivery doc publish plans/beds.md --step layout --kind plan --for agents
delivery pr add layout https://github.com/example/allotment/pull/12
delivery stage layout build done
delivery stage layout check fail --agent Sonnet --session s2 --outcome "One bed is in the shade."

# The builder fixes it, and it is checked again.
delivery stage layout fix start --agent Opus --session s1
delivery stage layout fix done
delivery stage layout check pass --agent Sonnet --session s2 --outcome "Three beds, all in the sun."

delivery log "The beds are planted"
delivery show
delivery finish
```

## Which record

1. `--record <path>`, before or after the command. The path may be the file or its folder.
2. Otherwise the `DELIVERY_RECORD` environment variable.
3. Otherwise the `delivery.yaml` in the current folder or one above it.

If there is more than one above you, the command stops and lists them. Records in folders below are listed, never used.

`delivery new <slug>` creates `tmp/<slug>/delivery.yaml` in the repo's main checkout, even when run from a worktree.
Use `--dir` for another place and `--repo` when the repo's name can't be taken from git.

## Steps with stages

Only `build` steps have stages: Plan, Build, Check, and Fix when a check fails.

| Command | Effect |
|---|---|
| `delivery stage <step> plan start` | Optional. Starting Build also marks Plan done and credits it to the builder, except in a planner-led phase, where a plan must be recorded first |
| `delivery stage <step> build start` | Needs `--agent` and `--session`, like every start |
| `delivery stage <step> build done` | Also for `plan` and `fix` |
| `delivery stage <step> check start` | Optional, but it shows that a checker is at work |
| `delivery stage <step> check pass` | Finishes the step. Needs `--agent` and `--session` |
| `delivery stage <step> check fail` | Needs `--agent` and `--session`. Its `--outcome` says what the check found, and is kept apart from the step's own outcome until a check passes. Then start Fix, or check again if the finding was wrong |
| `delivery stage <step> fix start` | Counts a fix round and sends Check back to to-do. From the third round it prints a warning to stop and ask the owner |

- The session that checks must not have built or fixed the step. Use each agent's real session id, or a name of its own.
- When another agent takes over an active stage, start that stage again with the new `--session`.
- A finished step can be reopened with `fix start`.

### Putting a build step on hold

| Command | Effect |
|---|---|
| `delivery step hold <step> blocked --by "<what it waits on>"` | Shows the step as blocked, with the reason |
| `delivery step hold <step> parked` | Shows it as parked: not now, perhaps later |
| `delivery step hold <step> dropped` | Shows it as dropped: not going to happen |
| `delivery step resume <step>` | Lifts the hold. The step carries on from the stage it had reached |

A hold never changes the stages. Until it is lifted, every `delivery stage` command on that step is refused, so nobody works
on it by mistake. One hold can replace another. A step that has passed its check is done and can't be put on hold.

A dropped step no longer holds up the steps that wait on it: they can come up as next. A blocked step's followers can too,
since it is expected to carry on. A parked step holds them back. Steps without stages behave the same way.

## Other steps

`delivery step status <step> <status>` sets `todo`, `active`, `blocked`, `done`, `parked` or `dropped`. A blocked step needs
`--by "<what it waits on>"`. With `--agent` and `--session`, the page can show who is working. `needs-you` can't be set: it
comes from an open ask.

## Asks

| Command | Effect |
|---|---|
| `delivery ask <id> "<question>"` | Makes an owner step with the same id and turns it blue. `--phase` says where, unless only one phase is active. Add `--title` when the question is too long for a step's name |
| `delivery ask <id> "<question>" --step <step>` | Asks on an owner step that exists |
| `delivery answer <id> "<answer>"` | Closes the ask. When it was the step's last open ask, the step is done |
| `delivery withdraw <id>` | Closes an ask that no longer matters |

Other options: `--recommend`, `--why`, and `--doc` for something to read first.

### Guided asks: having something tried

To have a build tried, ask small questions that take a tap each instead of one long one. The page shows them with the
answers so far, and the answers come back in `test-results.md` beside the record.

```sh walkthrough-guided
# Say what there is to try, and where it shows which one it is.
delivery revision 2.0.0 "The first lamps" --on "The shed" --look "On the inside of the door"

# One line for each question.
delivery ask try-lights "Try the new lights" --revision 2.0.0 --setup "Wait until dark." --questions - <<'Q'
Do the lights come on? [Front, Back]
Does the gate stick? (expect no)
How many lamps are lit? (number 0 to 60, expect 1 or more)
What colour is the porch? (pick: Red, Green; expect Red)
What does the label say? (text)
Q

# The owner may also answer in chat. `rest` stands for what has no answer yet, if one answer is expected of it.
delivery answer try-lights q1.back=no --note "Only a flicker"
delivery answer try-lights q3=7 q5="Shed, 12 V" rest=expected --noticed "The door squeaks"
delivery results
delivery results --read

# Mended. Ask again about what wasn't fine, and nothing else.
delivery revision 2.1.0 "A new fuse" --on "The shed" --retest try-lights --also try-lights.q2
delivery answer try-lights rest=expected
delivery results --compare
```

| Command | Effect |
|---|---|
| `delivery revision <id> "<what is new>"` | Adds something to try. With the id of one that exists, it changes that one |
| `delivery revision <id> "<what is new>" --retest <ask>` | Also asks again, on this revision, whatever wasn't as expected, was skipped or unsure, or had no answer. `--also <ask>.<question>` adds more and `--all` asks everything. It names the rows it asks |
| `delivery ask <id> "<what to try>" --questions <file>` | Makes a guided ask. `-` reads the questions from standard input. `delivery ask --help` shows every way to write one. Only a yes-or-no question takes rows, such as `[Front, Back]`: for a number, a choice or a text, ask one question per row |
| `delivery answer <ask> <question>=<answer> ...` | Records what the owner said in chat. `skipped` and `unsure` are answers too. The last answer closes the ask, and an answer can be changed later. If it replaces one from the page that nobody has read, the results show both |
| `delivery answer <ask> --noticed "<what>"` | Records something the owner noticed that no question asked, alone or with answers. Each is added to what is there |
| `delivery results` | Prints the results. `--compare` shows every revision side by side |
| `delivery results --read` | Says that you have read them, which the page tells the owner. A delivery can't be finished before that |

**Asking for permission.** A line that ends in `(ok)` asks to go ahead with one merge, push, release or deployment. It starts
with that and names the target: `Merge PR 12 into main? (ok)`. One that also names a deletion, a reset, formatting or a
payment is refused. In the results, only a line that starts with `OK` is permission, and only
for what it names. Everything else is an answer to a test, whatever its words. An OK never carries over to another revision:
make a new ask. When the owner said yes in chat to exactly that question, record it with `--ok-in-chat`.

**Before the first guided ask**, upgrade both this command, wherever agents use it, and the page's server. Older ones can't
read a record that has one.

Every change also writes `test-results.md`. If that fails, the change still stands and the command says so with a
`WARNING`. The next change writes it again.

## Documents

`delivery doc publish <file>` registers a file from the record's folder. The first time it needs `--step` and `--kind`.
Publishing the same file later makes a new version if its content or one of its pictures has changed, and does nothing if
neither has. A new version starts as a `draft`, and the record remembers which version was approved.

Each version is copied, with the pictures it shows, to `.versions/<id>/<version>/` beside the record, so that the page can
still show it later. Pictures that are missing, over 20 MB or outside the folder are left out, and the command says which.
Hidden files, data files named like secrets, and files in clones or folders of code can't be published.

It is the command that makes the copies, so upgrade it together with the page's server.

The title comes from the first Markdown heading and the id from the file's name; `--title` and `--id` override them. To
move a document, publish the new path with the old `--id`.

`delivery doc mark <id> <state>` sets `draft`, `review`, `approved` or `read`. `delivery doc remove <id>` takes a document
out of the record and leaves the file and the copies alone. If another document gets the same id later, it starts at version
1 and the old copies move to `.versions/<id>.1/`.

## Reading

| Command | Prints |
|---|---|
| `delivery show` | A short summary with every id you need. Finished phases take one line |
| `delivery show --all` | The same with every step, session, link and document |
| `delivery show --markdown` | A page for people. `--output PROGRESS.md` writes it to a file |
| `delivery check` | `ok`, or every problem in the record. Run it after editing by hand |

`delivery serve` shows every delivery on [a web page](page.md).

## Editing, removing, finishing

- `phase edit` and `step edit` change only the options you give. An empty text, such as `--outcome ""`, clears a field, and
  `--after` replaces the whole list.
- `phase remove` needs an empty phase. `step remove` needs a step that nothing waits on; add `--all` if it has asks or
  documents, which are removed from the record with it.
- `finish` needs every step to be done, parked or dropped. It names the steps still parked, so they aren't forgotten. A
  finished record refuses changes until `delivery reopen`.
- To undo a stage recorded by mistake, edit the file by hand and run `delivery check`.

## Settings

| Setting | Variable | Default | Meaning |
|---|---|---|---|
| `folder` | `DELIVERY_FOLDER` | `tmp` | Where `new` puts deliveries, inside the repo |

The page has [settings of its own](page.md#settings) in the same places.

Settings live in `~/.config/delivery/config.toml` (or under `XDG_CONFIG_HOME`), such as `folder = "notes"`.
`DELIVERY_CONFIG` names another file. A variable beats the file.

## Sandboxes and many agents

Any number of agents can change one record at once: each change waits its turn, for up to 20 seconds. The command writes
only in the record's own folder, where it leaves an empty `.delivery.yaml.lock`. A command killed half way can also leave a
`.delivery.yaml.<letters>.tmp`, which the next change removes. Where the folder is in git, ignore
`.delivery.yaml.*`, and `.versions/` unless you want the old versions there too.

A sandboxed agent needs that folder to be writable. In Codex, a session started in a worktree can't write to the main
checkout, so start it with `--add-dir <the record's folder>`. Such a session can change a record but not create one.
