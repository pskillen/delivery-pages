"""The record as a few lines for an agent, or as a Markdown page for a person."""

import re
from collections.abc import Iterator
from urllib.parse import quote

from . import guided
from . import words as w
from .guided import Tests
from .model import Ask, Delivery, Doc, Step, status_from_stages

LABELS = {
    w.TODO: "To do",
    w.ACTIVE: "Active",
    w.NEEDS_YOU: "Needs you",
    w.BLOCKED: "Blocked",
    w.DONE: "Done",
    w.PARKED: "Parked",
    w.DROPPED: "Dropped",
}
MARKS = {
    w.TODO: "⚪",
    w.ACTIVE: "🟡",
    w.NEEDS_YOU: "🔵",
    w.BLOCKED: "🔴",
    w.DONE: "✅",
    w.PARKED: "⏸️",
    w.DROPPED: "✖️",
}
RECENT_UPDATES = 10


def _doing(step: Step) -> str:
    """What is happening in a step, such as "Build active, Opus", or what stopped it."""
    parts = [f"blocked by {step.blocked_by}"] if step.status == w.BLOCKED else []
    if step.hold and step.stage and status_from_stages(step.stages) != w.TODO:
        parts.append(f"stopped at {step.stage[0].title()}")
    if step.status == w.ACTIVE and step.stage:
        name, state = step.stage
        round_ = f" round {step.rounds}" if name == "fix" else ""
        who = next((r.agent for r in reversed(step.runs) if name in r.did), None) if state == w.ACTIVE else None
        parts += [f"{name.title()}{round_} {'to do' if state == w.TODO else state}", *([who] if who else [])]
    elif step.status == w.ACTIVE and step.runs:
        parts.append(step.runs[-1].agent)
    return ", ".join(parts)


# --- Text --------------------------------------------------------------------------------------------------------


def text(delivery: Delivery, everything: bool = False) -> str:
    """Finished phases take one line unless `everything` is asked for."""
    return "\n".join(_text_lines(delivery, everything))


def _text_lines(d: Delivery, everything: bool) -> Iterator[str]:
    state = f"finished {d.finished}" if d.finished else f"updated {d.updated or 'unknown'}"
    yield f"{d.repo}/{d.delivery}: {d.title} ({state})"
    tests = Tests(d)
    yield from _unread(tests)
    for ask in d.open_asks:
        extra = f" (recommend: {ask.recommend})" if ask.recommend else ""
        yield f"NEEDS YOU {ask.id}: {ask.text}{extra or _progress(tests, ask)}"
    for step in d.now:
        yield f"NOW {step.id}: {step.title}" + (f" [{doing}]" if (doing := _doing(step)) else "")
    for step in d.next:
        yield f"NEXT {step.id}: {step.title}"
    for phase in d.phases:
        steps, status = d.steps_in(phase), d.phase_status(phase)
        done = sum(s.status == w.DONE for s in steps)
        flag = f", milestone: {phase.milestone}" if phase.milestone else ""
        yield f"phase {phase.id}: {phase.title} [{status}, {done}/{len(steps)} done{flag}]"
        if status == w.DONE and not everything:
            continue
        for step in steps:
            waits = f", after {', '.join(step.after)}" if step.after else ""
            doing = f", {_doing(step)}" if _doing(step) else ""
            yield f"  {step.id} ({step.kind}): {step.title} [{step.status}{doing}{waits}]"
            if everything:
                yield from _details(step)
    if everything:
        for doc in d.docs:
            yield f"doc {doc.id} ({doc.kind}): {doc.path} [version {doc.version}, {doc.state}]"


def _unread(tests: Tests) -> Iterator[str]:
    told = set()
    for item in tests.unread():
        if isinstance(item, Ask):
            what = f"{item.id}: {tests.summary(item, item.revision)}"
        else:
            what = "noticed" + (f" on {item.revision}" if item.revision else "")
        if what in told:
            continue
        told.add(what)
        yield f"RESULTS {what}, not read yet (delivery results)"


def _progress(tests: Tests, ask: Ask) -> str:
    """How far the owner has got with a guided ask."""
    if not ask.questions:
        return ""
    asked = tests.asked(ask)
    done = sum(tests.now(ask, row) is not None for row in asked)
    return f" ({f'on {ask.revision}, ' if ask.revision else ''}{done} of {len(asked)} answered)"


def _details(step: Step) -> Iterator[str]:
    if step.outcome:
        yield f"    outcome: {step.outcome}"
    if step.failure:
        yield f"    failed check: {step.failure}"
    if step.stages:
        yield "    stages: " + ", ".join(f"{name} {state}" for name, state in step.stages.items())
    for run in step.runs:
        yield f"    {run.agent}, session {run.session}: {', '.join(run.did)}"
    for url in step.prs:
        yield f"    {url}"


# --- Markdown ----------------------------------------------------------------------------------------------------


def markdown(delivery: Delivery) -> str:
    """Short lists and no tables, so it reads without sideways scrolling on a phone."""
    return "\n".join(_markdown_lines(delivery)).rstrip() + "\n"


def _safe(value: str) -> str:
    """Text that Markdown shows as it was written."""
    return re.sub(r"([\\`*_\[\]<>~#|&])", r"\\\1", value)


def _when(time: str) -> str:
    day, clock = time[:10], time[11:16]
    return f"{day} {clock}" + (" UTC" if time.endswith("Z") else time[16:].lstrip(":0123456789"))


def _markdown_lines(d: Delivery) -> Iterator[str]:
    yield f"# {_safe(d.title)}"
    yield ""
    state = f"finished {_when(d.finished)}" if d.finished else f"updated {_when(d.updated)}" if d.updated else ""
    yield f"**{_safe(d.repo)}** / {_safe(d.delivery)}" + (f" · {state}" if state else "")
    yield ""
    yield "<!-- Written by `delivery show --markdown`. Change the record, not this file. -->"
    yield ""

    yield "## Needs you"
    yield ""
    for number, ask in enumerate(d.open_asks, 1):
        yield from _markdown_ask(d, ask, number)
    if not d.open_asks:
        yield "Nothing."
    yield ""

    yield "## Now and next"
    yield ""
    for step in d.now:
        yield f"- **Now:** {_safe(step.title)}" + (f" ({_safe(doing)})" if (doing := _doing(step)) else "")
    for step in d.next:
        yield f"- **Next:** {_safe(step.title)}"
    if not d.now and not d.next:
        yield "Nothing is under way."
    yield ""

    yield "## Progress"
    yield ""
    for phase in d.phases:
        status = d.phase_status(phase)
        yield f"### {MARKS[status]} {_safe(phase.title)}"
        yield ""
        if phase.milestone:
            yield f"Milestone: {_safe(phase.milestone)}"
            yield ""
        for step in d.steps_in(phase):
            yield from _markdown_step(d, step)
        if not d.steps_in(phase):
            yield "No steps yet."
        yield ""

    if d.docs:
        yield "## Documents"
        yield ""
        yield from (_markdown_doc(doc) for doc in d.docs)
        yield ""
    if d.updates:
        yield "## Updates"
        yield ""
        for update in list(reversed(d.updates))[:RECENT_UPDATES]:
            yield f"- {_when(update.at)}: {_safe(update.text)}"
        if (older := len(d.updates) - RECENT_UPDATES) > 0:
            yield f"- and {older} older"


def _markdown_ask(d: Delivery, ask: Ask, number: int) -> Iterator[str]:
    yield f"{number}. **{_safe(ask.text)}**"
    if ask.recommend:
        yield f"   - Recommended: {_safe(ask.recommend)}"
    if ask.why:
        yield f"   - Why: {_safe(ask.why)}"
    if ask.doc:
        yield f"   - Read: {_link(next(doc for doc in d.docs if doc.id == ask.doc))}"
    if ask.questions:
        tests = Tests(d)
        yield f"   - Questions{_safe(_progress(tests, ask))}"
        if ask.setup:
            yield f"   - First: {_safe(ask.setup)}"
        for question in ask.questions:
            rows = [row for row in guided.rows_of(question) if tests.is_asked(ask, row)]
            if rows:
                yield f"   - {_safe(question.text)}" + "".join(_markdown_row(tests, ask, row) for row in rows)


def _markdown_row(tests: Tests, ask: Ask, row: guided.Row) -> str:
    name = f" {_safe(row.name)}:" if row.name else ""
    answer = tests.now(ask, row)
    if not answer:
        return f"{name} no answer yet." if name else ""
    standing = {guided.NOT_EXPECTED: "not expected", guided.OK_LAPSED: "no longer an OK"}
    about = ", ".join(
        filter(None, (standing.get(tests.standing(ask, row, answer)), answer.by == w.AGENT and "from chat"))
    )
    more = "; ".join(filter(None, (about, answer.note)))
    return f"{name} **{_safe(guided.said(row.question, answer))}**" + (f" ({_safe(more)})." if more else ".")


def _markdown_step(d: Delivery, step: Step) -> Iterator[str]:
    notes = [_doing(step)]
    if step.status != w.DONE and (not notes[0] or step.status in (w.PARKED, w.DROPPED)):
        notes.insert(0, LABELS[step.status].lower())
    if step.status == w.DONE and step.rounds:
        notes.append(f"{step.rounds} fix round{'s' if step.rounds > 1 else ''}")
    if step.external:
        notes.append(f"owned by {step.external}")
    note = ", ".join(n for n in notes if n)
    yield f"- {MARKS[step.status]} {_safe(step.title)}" + (f" ({_safe(note)})" if note else "")
    if step.outcome:
        yield f"  - {_safe(step.outcome)}"
    if step.failure:
        yield f"  - The check found: {_safe(step.failure)}"
    for ask in d.asks:
        if ask.step == step.id and ask.answer:
            question = "" if ask.text == step.title else f"{_safe(ask.text)} "
            yield f"  - {question}**{_safe(ask.answer)}**"
    if step.prs:
        yield "  - " + ", ".join(f"[{_pr_name(url)}](<{url}>)" for url in step.prs)


def _pr_name(url: str) -> str:
    number = re.search(r"/(?:pull|merge_requests)/(\d+)", url)
    return f"PR {number[1]}" if number else "Pull request"


def _link(doc: Doc) -> str:
    return f"[{_safe(doc.title)}](<{quote(doc.path)}>)"


def _markdown_doc(doc: Doc) -> str:
    seen = f", version {doc.approved} was approved" if doc.approved and doc.approved != doc.version else ""
    return f"- {_link(doc)}: {w.spoken(doc.kind)}, version {doc.version}, {doc.state}{seen}"
