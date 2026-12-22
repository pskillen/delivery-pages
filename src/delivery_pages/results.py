"""The answers to guided asks as text for an agent, and the file that holds it beside the record.

`store` writes the file after every change, while it still holds the lock, so the file always matches the record. It is
never read back. Every line starts with a word of its own and no text of anybody's can start one, so that a note can't
pass for an OK.
"""

import os
import tempfile
from collections.abc import Iterator
from pathlib import Path

from . import guided
from . import words as w
from .guided import Row, Tests
from .model import Answer, Ask, Delivery

HEAD = "# Test results: "
ABOUT = "Written by the delivery page. Only lines marked OK are permission, and only for exactly what they name."
LINES = {
    guided.OK_GIVEN: "OK",
    guided.OK_REFUSED: "REFUSED",
    guided.OK_LAPSED: "NOT PERMISSION",
    guided.NOT_EXPECTED: "NOT EXPECTED",
    guided.EXPECTED: "AS EXPECTED",
    guided.GIVEN: "ANSWER",
    w.UNSURE: "NOT SURE",
    w.SKIPPED: "SKIPPED",
}
FIRST = (guided.NOT_EXPECTED, w.UNSURE, guided.GIVEN, w.SKIPPED, guided.EXPECTED)


class NotKept(Exception):
    """The file couldn't be written. The record is as it should be."""


def text(delivery: Delivery, revision: str | None = None) -> str:
    """Every guided ask on the revision it is about now, or all that was answered on `revision`."""
    tests = Tests(delivery)
    blocks = []
    for ask in tests.asks:
        if ask.state == w.WITHDRAWN and not revision and not tests.is_unread(ask):
            continue
        on = revision or ask.revision
        if any(tests.answer(ask, row, on) for row in tests.rows(ask)) or (ask.state == w.OPEN and on == ask.revision):
            blocks.append("\n".join(_about_ask(tests, ask, on)).replace("\n\n\n", "\n\n"))
        elif not revision and tests.is_unread(ask):
            blocks.append("\n".join((_heading(ask, on, "no answers"), *_elsewhere(tests, ask))))
    recent = {ask.revision for ask in tests.asks}
    if noticed := [
        _noticed(a)
        for a in tests.noticed
        if a.revision == revision or (not revision and (a.revision in recent or a.read is None))
    ]:
        blocks.append("\n".join(noticed))
    if not blocks:
        blocks = [f"No answers on {revision}." if revision else "There are no guided asks."]
    elif any(tests.unread()):
        blocks.append("When you have read this, run: delivery results --read")
    return "\n\n".join([f"{HEAD}{delivery.delivery}", ABOUT, *blocks]) + "\n"


def _heading(ask: Ask, on: str | None, summary: str) -> str:
    withdrawn = ", withdrawn" if ask.state == w.WITHDRAWN else ""
    return f"## {ask.id}{f' on {on}' if on else ''} ({ask.text}){withdrawn}: {summary}"


def _about_ask(tests: Tests, ask: Ask, on: str | None) -> Iterator[str]:
    now = on == ask.revision
    before = [row for row in tests.rows(ask) if now and tests.fine_before(ask, row)]
    not_fine = [row for row in tests.rows(ask) if now and tests.before(ask, row) and row not in before]
    summary = tests.summary(ask, on) + (f", {len(before)} fine before" if before else "")
    yield _heading(ask, on, summary)
    yield ""

    told: dict[str, dict[tuple, list[Row]]] = {}
    plain = []
    for row in tests.rows(ask):
        if not (answer := tests.answer(ask, row, on)):
            continue
        standing = tests.standing(ask, row, answer)
        if standing == guided.EXPECTED and not answer.note and not answer.replaced:
            plain.append((row, answer))
        else:
            same = (row.question.id, answer.value, answer.note, answer.by, answer.replaced)
            told.setdefault(standing, {}).setdefault(same, []).append(row)
    for standing in FIRST:
        for rows in told.get(standing, {}).values():
            yield _line(standing, rows, tests.answer(ask, rows[0], on))
    if plain:
        yield f"as expected: {_keys(ask, [row for row, _ in plain])}" + _from_chat(*(a for _, a in plain))
    if now:
        if left := [row for row in tests.asked(ask) if not tests.now(ask, row)]:
            yield f"NO ANSWER YET {_keys(ask, left)}"
        if before:
            yield f"fine before, not asked again: {_keys(ask, before)}"
        for row in not_fine:
            last = tests.before(ask, row)
            on_last = f" on {last.revision}" if last.revision else ""
            yield f"NOT ASKED AGAIN {row.key}, though its last answer{on_last} was: {guided.said(row.question, last)}"
        yield from _elsewhere(tests, ask)
    for standing in (guided.OK_GIVEN, guided.OK_REFUSED, guided.OK_LAPSED):
        for rows in told.get(standing, {}).values():
            yield ""
            yield _line(standing, rows, tests.answer(ask, rows[0], on))


def _line(standing: str, rows: list[Row], answer: Answer) -> str:
    question = rows[0].question
    line = f"{LINES[standing]} {' '.join(row.key for row in rows)} {question.text}"
    if not answer.missed:
        words = guided.said(question, answer)
        line += f" {words.lower() if question.kind == w.YES_OR_NO else words}"
    if standing == guided.NOT_EXPECTED:
        line += f" (expected {guided.expects(question)})"
    if standing == guided.OK_LAPSED:
        line += " (this no longer counts: ask again)"
    line += _from_chat(answer) + (f". Note: {answer.note}" if answer.note else "")
    return line + "".join(f". Not read until now, from the page: {was}" for was in answer.replaced)


def _from_chat(*answers: Answer) -> str:
    chat = sum(a.by == w.AGENT for a in answers)
    return "" if not chat else " (from chat)" if chat == len(answers) else f" ({chat} from chat)"


def _keys(ask: Ask, rows: list[Row]) -> str:
    """The rows by name, or just the question when all of its rows are there."""
    found = []
    for question in ask.questions:
        mine = [row.key for row in rows if row.question.id == question.id]
        found += [question.id] if len(mine) == len(guided.rows_of(question)) else mine
    return " ".join(found)


def _elsewhere(tests: Tests, ask: Ask) -> Iterator[str]:
    """Answers on another revision, which the lines above leave out."""
    if not tests.is_unread(ask):
        return
    answers = [a for a in tests.answers_to(ask) if a.revision != ask.revision]
    for revision in dict.fromkeys(a.revision for a in answers if a.revision):
        count = sum(a.revision == revision for a in answers)
        yield f"ALSO {count} answered on {revision}. See them with: delivery results --revision {_quoted(revision)}"


def _quoted(revision: str) -> str:
    return f"'{revision}'" if " " in revision else revision


def _noticed(answer: Answer) -> str:
    on = f" on {answer.revision}" if answer.revision else ""
    return f"NOTICED{on}{_from_chat(answer)}: {answer.note}"


def compared(delivery: Delivery) -> str:
    """Each row with its answers on every revision, the earliest first. An OK is no result, so it isn't here."""
    tests = Tests(delivery)
    lines = []
    for ask in tests.asks:
        for row in tests.rows(ask):
            if row.question.kind == w.OK:
                continue
            found = [
                f"{revision or 'no revision'}: {guided.said(row.question, a)}"
                + (" (not expected)" if guided.judged(row.question, a) == guided.NOT_EXPECTED else "")
                for revision in (None, *tests.revisions)
                if (a := tests.answer(ask, row, revision))
            ]
            if found:
                name = f" [{row.name}]" if row.name else ""
                lines.append(f"{ask.id} {row.key} {row.question.text}{name} {' | '.join(found)}")
    return "\n".join(lines) or "There are no answers yet."


# --- The file ----------------------------------------------------------------------------------------------------


def path_for(record: Path) -> Path:
    return record.with_name(w.RESULTS_NAME)


def is_current(record: Path, delivery: Delivery) -> bool:
    try:
        return _held(path_for(record)) == text(delivery)
    except (NotKept, OSError):
        return False


def _held(path: Path) -> str | None:
    """What a file that this program wrote holds. None if there is no file, and it fails if somebody else wrote it."""
    if not os.path.lexists(path):
        return None
    if path.is_file():
        with path.open("rb") as file:
            start = file.read(len(HEAD))
            if start == HEAD.encode():
                held = (start + file.read()).decode("utf-8", "replace")
                if ABOUT in held:
                    return held
    raise NotKept(f"another file is called {path.name}. Move it out of {path.parent}, then make any change")


def keep(record: Path, delivery: Delivery) -> None:
    """Brings the file up to date. A record that never had a guided ask gets none."""
    path = path_for(record)
    if not any(ask.questions for ask in delivery.asks) and not _is_ours(path):
        return
    try:
        new = text(delivery)
        if _held(path) == new:
            return
        # Named like the record's own, so that the next change clears away one left by a process that was killed.
        handle, name = tempfile.mkstemp(prefix=f".{record.name}.", suffix=".tmp", dir=path.parent)
        try:
            with os.fdopen(handle, "w", encoding="utf-8") as file:
                os.fchmod(file.fileno(), record.stat().st_mode & 0o777)
                file.write(new)
            os.replace(name, path)
        except BaseException:
            Path(name).unlink(missing_ok=True)
            raise
    except OSError as error:
        raise NotKept(f"{path} couldn't be written: {error.strerror or error}") from error


def _is_ours(path: Path) -> bool:
    try:
        return _held(path) is not None
    except (NotKept, OSError):
        return False
