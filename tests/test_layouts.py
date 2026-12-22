"""Random changes to files laid out in the many ways a person might, with a comment in every place one can go.

Each comment says which item it belongs to, so a test knows which may go when that item is removed.
"""

import random
import re

import pytest

from delivery_pages import changes, store, yamltext
from delivery_pages.store import Refused, read, update


class Layout:
    """Writes a valid record in a random style, the same for the same seed."""

    def __init__(self, seed):
        self.chance = random.Random(seed)
        self.offset = self.chance.choice([0, 2, 2, 4])
        self.lines = []

    def maybe(self, likely=0.4):
        return self.chance.random() < likely

    def text(self):
        self.comment("top", "")
        for line in ("title: 'A garden'", "delivery: garden", 'repo: "allotment"'):
            self.lines.append(line + self.beside("head"))
        self.section("phases", [{"id": f"p{n}", "title": f"P{n}"} for n in range(self.chance.randint(1, 3))])
        self.section("steps", [self.step(n) for n in range(self.chance.randint(0, 3))])
        self.section("asks", [])
        self.section("docs", [])
        self.section(
            "updates", [{"at": "2030-04-01T09:30Z", "text": f"u{n}"} for n in range(self.chance.randint(0, 3))]
        )
        self.comment("bottom", "")
        text = "\n".join(self.lines) + ("\n" if self.maybe(0.8) else "")
        return text.replace("\n", "\r\n") if self.maybe(0.1) else text

    def step(self, n):
        step = {"id": f"s{n}", "phase": "p0", "title": f"S{n}"}
        if n and self.maybe():
            step["after"] = f"[s{n - 1}]"
        if self.maybe():
            return step | {"kind": "build", "stages": "{plan: todo, build: todo, check: todo}"}
        return step | {"kind": "research", "status": "todo"}

    def section(self, name, items):
        self.comment(f"before {name}", "")
        if not items:
            self.lines.append(f"{name}: []{self.beside(name)}")
        elif self.maybe(0.1):
            self.lines.append(f"{name}: [{', '.join(map(self.one_line, items))}]{self.beside(name)}")
        else:
            self.lines.append(f"{name}:{self.beside(name)}")
            margin = " " * self.offset
            for n, item in enumerate(items):
                self.comment(f"above {item.get('id', n)}", margin)
                self.item(item, item.get("id", f"update {n}"), margin)
            self.comment(f"end of {name}", margin)

    def item(self, item, name, margin):
        if self.maybe(0.5):
            self.lines.append(f"{margin}- {self.one_line(item)}{self.beside(name)}")
            return
        dash = "- "
        for field, value in item.items():
            if field == "title" and self.maybe(0.2):
                self.lines += [f"{margin}{dash}{field}: >-", f"{margin}    Two", f"{margin}    words # not a comment"]
            else:
                owner = f"after {name}" if field == "after" else f"in {name}"
                self.lines.append(f"{margin}{dash}{field}: {value}{self.beside(owner)}")
            dash = "  "
            if field != "after":
                self.comment(f"in {name}", margin + "  ", 0.15)

    @staticmethod
    def one_line(item):
        return "{" + ", ".join(f"{k}: {v}" for k, v in item.items()) + "}"

    def beside(self, owner):
        return f"   # beside {owner};" if self.maybe(0.3) else ""

    def comment(self, owner, margin, likely=0.4):
        if self.maybe(0.2):
            self.lines.append("")
        while self.maybe(likely):
            self.lines.append(f"{margin}# {owner};")
            likely = 0.2
        if self.maybe(0.1):
            self.lines.append("")


def comments(text):
    return sorted(re.findall(r"# [^#\r\n]*;", text))


def random_change(chance, record, number):
    """A name for the change, the function that makes it, and whose comments may go with it."""
    step = chance.choice([s.id for s in record.steps] or ["none"])
    ask = chance.choice([a.id for a in record.asks] or ["none"])
    phase = chance.choice([p.id for p in record.phases] or ["none"])
    new, who = f"n{number}", chance.choice("ab")
    after = chance.choice([None, [], [chance.choice([s.id for s in record.steps] or ["none"])]])
    stage, action = chance.choice(["plan", "build", "check", "fix"]), chance.choice(["start", "done", "pass", "fail"])
    before, hold = chance.choice([None, phase]), chance.choice(["blocked", "parked", "dropped"])
    return chance.choice(
        [
            (lambda d: changes.log(d, "It's done: #1, [yes]"), ()),
            (lambda d: changes.phase_add(d, new, "New", before=before), ()),
            (lambda d: changes.phase_edit(d, phase, milestone=chance.choice(["", "2 beds", "true"])), ()),
            (lambda d: changes.phase_remove(d, phase), (phase,)),
            (lambda d: changes.step_add(d, new, "New", phase, chance.choice(["build", "research"]), after), ()),
            (lambda d: changes.step_edit(d, step, title="Other", after=after), (f"after {step}",)),
            (lambda d: changes.step_edit(d, step, outcome=chance.choice(["", "1", "a, b"])), ()),
            (lambda d: changes.step_status(d, step, "blocked", by="Rain"), ()),
            (lambda d: changes.step_status(d, step, "done", agent="A", session=who), ()),
            (lambda d: changes.step_hold(d, step, hold, by="Rain" if hold == "blocked" else None), ()),
            (lambda d: changes.step_resume(d, step), ()),
            (lambda d: changes.step_remove(d, step, everything=True), (step, f"after {step}")),
            (lambda d: changes.stage(d, step, stage, action, agent="A", session=who), ()),
            (lambda d: changes.stage(d, step, stage, action, agent="A", session=who), ()),
            (lambda d: changes.pr_add(d, step, f"https://example.invalid/pull/{number}"), ()),
            (lambda d: changes.ask(d, new, "Why?", phase=phase, after=after), ()),
            (lambda d: changes.answer(d, ask, "Because"), ()),
            (lambda d: changes.doc_publish(d, f"{new}.md", "sha256:" + "0" * 64, step=step, kind="note"), ()),
        ]
    )


@pytest.mark.parametrize("seeds", [range(n, n + 50) for n in range(0, 150, 50)], ids=lambda r: f"from-{r.start}")
def test_no_change_loses_anything(tmp_path, monkeypatch, seeds):
    monkeypatch.setattr(store.os, "fsync", lambda handle: None)
    path, made = tmp_path / "delivery.yaml", 0
    for seed in seeds:
        layout = Layout(seed)
        path.write_bytes(layout.text().encode())
        for number in range(12):
            before = path.read_bytes().decode()
            change, owners = random_change(layout.chance, read(path), number)
            try:
                update(path, change)
            except Refused as refused:
                assert "laid out" not in str(refused), f"seed {seed}: {refused}\n{before}"
                assert path.read_bytes().decode() == before
                continue
            made += 1
            after = path.read_bytes().decode()
            may_go = tuple(f"# {place} {owner};" for owner in owners for place in ("beside", "in", "beside in"))
            kept = [c for c in comments(before) if c not in may_go]
            assert [c for c in comments(after) if c not in may_go] == kept, f"seed {seed}\n{before}\n---\n{after}"
            assert ("\r\n" in before) == ("\r\n" in after)
    assert made > 150, "most changes must be ones that can be made"


ABOVE_AND_BESIDE = """\
delivery: garden
repo: allotment
title: A garden
phases:
  - {id: p0, title: P0}
steps:
  # above
  - {id: s0, phase: p0, title: S0, kind: research, status: todo}  # beside
updates:
  - {at: 2030-01-01T00:00Z, text: first}
  # explain the second
  - {at: 2030-01-02T00:00Z, text: second}   # why
  - {at: 2030-01-03T00:00Z, text: third}
"""


def test_only_the_new_lines_are_new(tmp_path):
    path = tmp_path / "delivery.yaml"
    path.write_text(ABOVE_AND_BESIDE)
    update(path, lambda d: changes.log(d, "fourth"))
    update(path, lambda d: changes.step_add(d, "s1", "S1", "p0", "research"))
    lines = path.read_text().splitlines()
    new = [line for line in lines if line not in ABOVE_AND_BESIDE.splitlines()]
    assert [line.strip().split(":")[0] for line in new] == [
        "- id",
        "phase",
        "title",
        "kind",
        "status",
        "- {at",
        "updated",
    ]
    assert [line for line in lines if line not in new] == ABOVE_AND_BESIDE.splitlines()


def test_what_cannot_be_kept_is_refused(tmp_path):
    """A comment beside a comma that has to go belongs to nothing that is left."""
    path = tmp_path / "delivery.yaml"
    text = ABOVE_AND_BESIDE.replace("updates:", "asks: []\nupdates:").replace(
        "status: todo}  # beside",
        "status: blocked, # since May\n     blocked-by: Rain}",
    )
    path.write_text(text)
    with pytest.raises(Refused, match=r"laid out in a way .* it would lose the comment `# since May`"):
        update(path, lambda d: changes.step_status(d, "s0", "done"))
    assert path.read_text() == text


def test_a_dash_on_a_line_of_its_own(tmp_path):
    path = tmp_path / "delivery.yaml"
    path.write_text(
        ABOVE_AND_BESIDE.replace("  - {id: p0, title: P0}", "  -   # first\n    # and only\n    id: p0\n    title: P0")
    )
    update(path, lambda d: changes.phase_add(d, "p1", "P1"))
    update(path, lambda d: changes.phase_add(d, "p2", "P2", before="p0"))
    assert [p.id for p in read(path).phases] == ["p2", "p0", "p1"]
    assert "  -   # first\n    # and only\n    id: p0\n" in path.read_text()


@pytest.mark.parametrize(
    "text",
    [
        "true",
        "12",
        "1.5",
        "~",
        "- a",
        "a: b",
        "a #b",
        "it's",
        "'q'",
        "{x}",
        "é: ü",
        "🌱 up",
        "x:",
        "*a",
        "&a",
        "!t",
        "%",
        "@",
        "`",
    ],
)
def test_any_text_reads_back(tmp_path, text):
    path = tmp_path / "delivery.yaml"
    path.write_text(ABOVE_AND_BESIDE)
    update(path, lambda d: changes.log(d, text))
    update(path, lambda d: changes.step_edit(d, "s0", title=text))
    assert (read(path).updates[-1].text, read(path).steps[0].title) == (text, text)


@pytest.mark.parametrize("text", ["2030-01-01 12:00:00", "2030-1-1 9:00:00 Z", "2030-01-01T12:00:00Z", "2030-01-01"])
def test_text_like_a_date_is_quoted(text):
    """This program takes it as text either way, but other readers would make it a date."""
    assert yamltext.dump({"title": text}) == f"title: '{text}'\n"


@pytest.mark.parametrize("text", ["2030-01-01T12:00Z", "3 beds dug", "Beds"])
def test_ordinary_text_is_bare(text):
    assert yamltext.dump({"title": text}) == f"title: {text}\n"


def test_a_wrong_edit_is_caught(monkeypatch):
    """Whatever goes wrong inside, a text that doesn't hold the new data is never handed over."""
    monkeypatch.setattr(yamltext, "_inline", lambda value: "Something else")
    with pytest.raises(yamltext.CannotEdit, match="would not read back the same"):
        yamltext.edit("title: Old\n", {"title": "New"})
