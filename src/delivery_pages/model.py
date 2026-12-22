"""A read-only view of a valid record, with everything that is worked out rather than written down."""

from dataclasses import dataclass, fields
from typing import Any, Self

from . import words as w


class _Item:
    """Builds itself from a record's fields: `led-by` in the file is `led_by` here."""

    @classmethod
    def of(cls, data: dict[str, Any], **extra: Any) -> Self:
        given = {name.replace("-", "_"): value for name, value in data.items()} | extra
        given = {name: tuple(v) if isinstance(v, list) else v for name, v in given.items()}
        return cls(**{f.name: given[f.name] for f in fields(cls) if f.name in given})  # type: ignore[arg-type]


@dataclass(frozen=True)
class Phase(_Item):
    id: str
    title: str
    led_by: str | None = None
    milestone: str | None = None


@dataclass(frozen=True)
class Run(_Item):
    agent: str
    session: str
    did: tuple[str, ...]


@dataclass(frozen=True)
class Step(_Item):
    id: str
    phase: str
    title: str
    kind: str
    status: str
    after: tuple[str, ...] = ()
    stages: dict[str, str] | None = None
    rounds: int = 0
    runs: tuple[Run, ...] = ()
    prs: tuple[str, ...] = ()
    hold: str | None = None
    blocked_by: str | None = None
    external: str | None = None
    outcome: str | None = None
    failure: str | None = None
    changed: str | None = None

    @property
    def stage(self) -> tuple[str, str] | None:
        """The stage under way, failed or up next, with its state. None without stages or when all are done.

        A step on hold keeps its stages, so this is where it stopped.
        """
        stages = self.stages or {}
        return next(
            ((s, state) for wanted in (w.ACTIVE, w.FAILED, w.TODO) for s, state in stages.items() if state == wanted),
            None,
        )


@dataclass(frozen=True)
class Ask(_Item):
    id: str
    step: str
    text: str
    state: str
    recommend: str | None = None
    why: str | None = None
    doc: str | None = None
    answer: str | None = None
    asked: str | None = None
    closed: str | None = None


@dataclass(frozen=True)
class Doc(_Item):
    id: str
    step: str
    kind: str
    title: str
    path: str
    version: int
    state: str
    reader: str | None = None
    approved: int | None = None
    hash: str | None = None
    published: str | None = None


@dataclass(frozen=True)
class Update(_Item):
    at: str
    text: str


def status_of(step: dict[str, Any]) -> str:
    """A step's status from its data: typed, or for a build step its hold while there is one, else from its stages."""
    if "stages" not in step:
        return step["status"]
    return step.get("hold") or status_from_stages(step["stages"])


def status_from_stages(stages: dict[str, str]) -> str:
    if stages["check"] == w.DONE:
        return w.DONE
    return w.TODO if set(stages.values()) == {w.TODO} else w.ACTIVE


@dataclass(frozen=True)
class Delivery(_Item):
    delivery: str
    repo: str
    title: str
    phases: tuple[Phase, ...] = ()
    steps: tuple[Step, ...] = ()
    asks: tuple[Ask, ...] = ()
    docs: tuple[Doc, ...] = ()
    updates: tuple[Update, ...] = ()
    updated: str | None = None
    finished: str | None = None

    @classmethod
    def load(cls, data: dict[str, Any]) -> Self:
        """From plain data that `rules.problems` found nothing wrong with."""
        return cls.of(
            data,
            phases=[Phase.of(p) for p in data.get("phases", [])],
            steps=[_step(s) for s in data.get("steps", [])],
            asks=[Ask.of(a) for a in data.get("asks", [])],
            docs=[Doc.of(d, reader=d.get("for")) for d in data.get("docs", [])],
            updates=[Update.of(u) for u in data.get("updates", [])],
        )

    def step(self, name: str) -> Step:
        return next(s for s in self.steps if s.id == name)

    def steps_in(self, phase: Phase) -> tuple[Step, ...]:
        return tuple(s for s in self.steps if s.phase == phase.id)

    def phase_status(self, phase: Phase) -> str:
        statuses = {s.status for s in self.steps_in(phase)}
        for status in (w.NEEDS_YOU, w.BLOCKED, w.ACTIVE):
            if status in statuses:
                return status
        if not statuses or w.TODO in statuses:
            return w.TODO
        return next(s for s in w.SETTLED if s in statuses)

    @property
    def open_asks(self) -> tuple[Ask, ...]:
        return tuple(a for a in self.asks if a.state == w.OPEN)

    @property
    def now(self) -> tuple[Step, ...]:
        return tuple(s for s in self.steps if s.status == w.ACTIVE)

    @property
    def next(self) -> tuple[Step, ...]:
        """Steps to do whose turn comes as soon as what is already under way finishes."""
        waiting = {s.id for s in self.steps if s.status in (w.TODO, w.PARKED)}
        return tuple(s for s in self.steps if s.status == w.TODO and waiting.isdisjoint(s.after))


def _step(data: dict[str, Any]) -> Step:
    stages = data.get("stages")
    if stages:
        stages = {name: stages[name] for name in w.STAGES if name in stages}
    return Step.of(data, status=status_of(data), stages=stages, runs=[Run.of(r) for r in data.get("runs", [])])
