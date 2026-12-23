"""What the browser is given to draw. The facts are worked out here, by the same model the command uses."""

import json
from collections import Counter
from collections.abc import Callable
from dataclasses import asdict, replace
from datetime import datetime
from typing import Any

from .. import words as w
from ..guided import Tests
from ..model import Delivery, Step
from . import asked
from .records import Entry, moment

Lookup = Callable[[str, str], list[Entry]]


def trial(entry: Entry) -> None:
    """Fails if `entry` can't be shown."""

    def alone(repo: str, slug: str) -> list[Entry]:
        return []

    json.dumps([_row(entry, alone), delivery([entry], alone, None, 0)], ensure_ascii=False).encode()


def home(entries: list[Entry], lookup: Lookup, quiet_hours: float) -> dict[str, Any]:
    """Every delivery, by repo and name, and the records that have never been readable."""
    rows, seen = [], set()
    for entry in entries:
        d = entry.delivery
        if d and (d.repo, d.delivery) not in seen:
            seen.add((d.repo, d.delivery))
            rows.append(_row(lookup(d.repo, d.delivery)[0], lookup))
    return {
        "quiet_hours": quiet_hours,
        "deliveries": sorted(rows, key=lambda r: (r["repo"].lower(), r["repo"], r["delivery"])),
        "unreadable": [{"path": str(e.path), "problems": e.problems} for e in entries if not e.delivery],
    }


def _row(entry: Entry, lookup: Lookup) -> dict[str, Any]:
    d = _with_externals(entry.delivery, lookup)
    return {
        "repo": d.repo,
        "delivery": d.delivery,
        "title": d.title,
        "updated": _time(entry.updated),
        "finished": d.finished and _time(moment(d.finished)),
        "asks": len(d.open_asks),
        "now": [_brief(s) for s in d.now],
        "next": [s.title for s in d.next],
        "working": _working(d),
        "on_hold": _on_hold(d),
        "counts": Counter(s.status for s in d.steps),
        "broken": bool(entry.problems),
    }


def _working(d: Delivery) -> list[str]:
    """What this delivery's own agents are doing. A step another delivery owns moves without this record changing."""
    return [s.title for s in d.now if not s.external]


def _on_hold(d: Delivery) -> bool:
    """Whether all that is left is parked, blocked, or waits on such a step. `next` doesn't tell: it also has steps
    that wait on a blocked one."""
    if d.finished or d.open_asks or d.now:
        return False
    waiting = {s.id for s in d.steps if s.status not in (w.DONE, w.DROPPED)}
    ready = any(s.status == w.TODO and waiting.isdisjoint(s.after) for s in d.steps)
    return not ready and any(s.status in (w.BLOCKED, w.PARKED) for s in d.steps)


def _brief(step: Step) -> dict[str, Any]:
    active = step.stage and step.stage[1] == w.ACTIVE
    return {"title": step.title, "stage": step.stage[0] if active else None}


def delivery(
    entries: list[Entry],
    lookup: Lookup,
    looked: str | None,
    quiet_hours: float,
    kept: dict[str, Any] | None = None,
    answering: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """The first of the records that claim one address, in full."""
    entry = entries[0]
    d = _with_externals(entry.delivery, lookup)
    known = {s.external for s in d.steps if s.external and lookup(*s.external.split("/"))}
    data = asdict(d)
    for phase, shown in zip(d.phases, data["phases"], strict=True):
        shown["status"] = d.phase_status(phase)
    for step, shown in zip(d.steps, data["steps"], strict=True):
        shown["stages"] = _in_order(step.stages) if step.stages else None
        shown["external_known"] = step.external in known
    del data["answers"]  # They are in `asks` and `noticed`.
    tests = Tests(d)
    for ask, shown in zip(d.asks, data["asks"], strict=True):
        for name in ("questions", "setup", "revision", "again", "read"):
            del shown[name]
        shown["guided"] = asked.guided_ask(tests, ask) if ask.questions else None
    for doc in data["docs"]:
        doc["said"] = standing(doc["state"], doc["reader"])
        doc["kind"] = w.spoken(doc["kind"])
        del doc["path"], doc["hash"]
    return data | {
        "updated": _time(entry.updated),
        "finished": d.finished and _time(moment(d.finished)),
        "updates": [{"at": _time(moment(u.at)), "text": u.text} for u in reversed(d.updates)],
        "now": [s.id for s in d.now],
        "next": [s.id for s in d.next],
        "working": _working(d),
        "looked": looked,
        "quiet_hours": quiet_hours,
        "problems": entry.problems,
        "others": len(entries) - 1,
        "archived": entry.archived,
        "kept": kept,
        "noticed": asked.noticed(tests),
        "answering": answering or {"may": False, "why_not": "off", "file": None, "store": False},
    }


def standing(state: str, reader: str | None) -> str:
    """How far a document has got, as the owner reads it."""
    if state == w.REVIEW:
        return "waiting for you"
    return "for agents" if state == w.DRAFT and reader == "agents" else state


def _in_order(stages: dict[str, str]) -> list[tuple[str, str]]:
    """As they happen. A fix is always checked again, so Check comes last."""
    return sorted(stages.items(), key=lambda item: ("plan", "build", "fix", "check").index(item[0]))


def _with_externals(d: Delivery, lookup: Lookup) -> Delivery:
    """`d` with the steps another delivery owns showing how that delivery stands, where it has a record."""
    return replace(d, steps=tuple(_external(s, lookup) for s in d.steps))


def _external(step: Step, lookup: Lookup) -> Step:
    if not step.external or step.status in (w.PARKED, w.DROPPED):
        return step
    owner = lookup(*step.external.split("/"))
    if not owner:
        return step
    status = _overall(owner[0].delivery)
    # Its reason for being blocked is in its own record.
    reason = (step.blocked_by or f"{step.external} is blocked") if status == w.BLOCKED else None
    return replace(step, status=status, blocked_by=reason)


def _overall(d: Delivery) -> str:
    """How a whole delivery stands, for a step in another one. Never "needs you": that is about this delivery's asks."""
    statuses = {s.status for s in d.steps}
    if statuses & {w.ACTIVE, w.NEEDS_YOU}:
        return w.ACTIVE
    if w.BLOCKED in statuses:
        return w.BLOCKED
    if w.TODO in statuses:
        return w.TODO if statuses == {w.TODO} else w.ACTIVE
    if not statuses:
        return w.DONE if d.finished else w.TODO
    if w.DONE in statuses and (d.finished or w.PARKED not in statuses):
        return w.DONE
    return w.PARKED if w.PARKED in statuses else w.DROPPED


def _time(at: datetime) -> str:
    return at.replace(tzinfo=None).isoformat(timespec="seconds") + "Z"
