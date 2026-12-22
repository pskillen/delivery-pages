"""What the answers to a guided ask mean: which rows are asked, what was as expected, and what counts as permission.

A guided ask is one with questions. A question with rows, such as Front and Back, takes an answer for each. All that
shows, counts or checks answers asks here, so that no two places can disagree.
"""

import hashlib
import json
import math
import re
from collections import Counter
from collections.abc import Iterable, Iterator
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, NamedTuple

from . import words as w
from .model import Answer, Ask, Delivery, Question

# How an answer stands.
EXPECTED, NOT_EXPECTED, GIVEN = "expected", "not-expected", "given"  # Given: nothing was expected.
OK_GIVEN, OK_REFUSED = "ok", "ok-refused"
OK_LAPSED = "ok-lapsed"  # A Yes that doesn't count, or no longer does.
FINE = (EXPECTED, GIVEN)

NUMBER = r"[+-]?\d+(?:\.\d+)?"
_NUMBER = re.compile(NUMBER)
_RANGE = re.compile(rf"({NUMBER})(?: (or more|or less)| to ({NUMBER}))?")


class Row(NamedTuple):
    """One thing to answer: a question, and which of its rows if it has any."""

    question: Question
    name: str | None

    @property
    def key(self) -> str:
        """As people type it: `q7.front`, or `q2` when the question has no rows."""
        return f"{self.question.id}.{row_key(self.name)}" if self.name else self.question.id


def row_key(name: str) -> str:
    return "-".join("".join(c if c.isalnum() else " " for c in name.lower()).split())


def rows_of(question: Question) -> list[Row]:
    return [Row(question, name) for name in question.rows or (None,)]


def number(text: str) -> int | float | None:
    if not _NUMBER.fullmatch(text):
        return None
    return whole(float(text)) if "." in text else int(text)


def whole(value: int | float) -> int | float:
    return int(value) if isinstance(value, float) and value.is_integer() else value


def number_range(text: str) -> tuple[float, float] | None:
    """What "1 or more", "5 or less", "1 to 5" and "5" allow."""
    found = _RANGE.fullmatch(text)
    if not found:
        return None
    first = number(found[1])
    if found[3]:
        return first, number(found[3])
    return first if found[2] != "or less" else -math.inf, first if found[2] != "or more" else math.inf


def seal(question: Question) -> str:
    """Changes when what was asked does. A question gets its seal with its first answer."""
    asked = json.dumps([question.text, question.kind, question.unit], ensure_ascii=False)
    return hashlib.sha256(asked.encode("utf-8", "surrogatepass")).hexdigest()[:8]


def expects(question: Question) -> str | None:
    """What is expected of the answer. A yes-or-no question expects yes unless it says otherwise."""
    return question.expect or (w.YES if question.kind == w.YES_OR_NO else None)


def judged(question: Question, answer: Answer) -> str:
    """How an answer stands on its own. This never says that it is an OK: see `Tests.standing`."""
    if answer.missed:
        return answer.missed
    if question.kind == w.OK:
        return OK_LAPSED if answer.value == w.YES else OK_REFUSED
    wanted = expects(question)
    if wanted is None:
        return GIVEN
    if question.kind == w.NUMBER:
        least, most = number_range(wanted)
        return EXPECTED if least <= answer.value <= most else NOT_EXPECTED
    return EXPECTED if str(answer.value).strip().casefold() == wanted.strip().casefold() else NOT_EXPECTED


def said(question: Question, answer: Answer) -> str:
    """The answer in words."""
    if answer.missed:
        return {w.SKIPPED: "Skipped", w.UNSURE: "Not sure"}[answer.missed]
    if question.kind == w.OK:
        return "Yes, go ahead" if answer.value == w.YES else "No"
    if question.kind == w.YES_OR_NO:
        return str(answer.value).capitalize()
    if question.kind != w.NUMBER:
        return str(answer.value)
    text = format(Decimal(repr(answer.value)), "f")
    if (question.min or 0) < 0 < answer.value:
        text = f"+{text}"
    return f"{text} {question.unit}" if question.unit else text


def misfit(question: Question, answer: Answer) -> str | None:
    """Why this can't be an answer to that question. Whoever answers on the page reads this too."""
    if question.rows and answer.row not in question.rows:
        return f"it needs one of these rows: {', '.join(question.rows)}"
    if not question.rows and answer.row is not None:
        return "the question has no rows"
    if (answer.value is None) == (answer.missed is None):
        return "it needs either a value, or to be marked as skipped or not sure"
    if answer.missed:
        return None
    value = answer.value
    if question.kind in (w.YES_OR_NO, w.OK):
        return None if value in w.YES_NO else "the answer must be yes or no"
    if question.kind == w.NUMBER:
        if isinstance(value, str):
            return "the answer must be a number"
        low, high = question.min, question.max
        if (low is not None and value < low) or (high is not None and value > high):
            return f"the answer must be from {low} to {high}"
        return None
    if not isinstance(value, str):
        return "the answer must be text"
    if question.kind == w.PICK and value not in (*question.pick, w.SOMETHING_ELSE):
        return f"the answer must be one of: {', '.join(question.pick)}, or {w.SOMETHING_ELSE}"
    return None


def moment(text: str) -> datetime:
    return datetime.fromisoformat(text).astimezone(UTC)


def known_as(name: str | None, revisions: Iterable[str]) -> str | None:
    """How the record writes this revision. On a phone the first letter easily becomes a capital."""
    known = list(revisions)
    if name is None or name in known:
        return name
    return next((r for r in known if r.casefold() == name.casefold()), name)


def part_of(data: dict[str, Any]) -> Delivery:
    """The asks and answers of a record whose steps may be wrong."""
    return Delivery.load({name: data.get(name, []) for name in ("asks", "revisions", "answers")} | _NAMELESS)


_NAMELESS = {"delivery": "", "repo": "", "title": ""}


class Tests:
    """The guided asks of a delivery with their answers."""

    __test__ = False  # Not something for pytest to run.

    def __init__(self, d: Delivery):
        self.asks = [a for a in d.asks if a.questions]
        self.noticed = [a for a in d.answers if a.q is None]
        self.revisions = [r.id for r in d.revisions]
        self._answers = {(a.ask, a.q, a.row, a.revision): a for a in d.answers if a.q is not None}
        self._order = {None: -1} | {name: n for n, name in enumerate(self.revisions)}

    def answer(self, ask: Ask, row: Row, revision: str | None) -> Answer | None:
        return self._answers.get((ask.id, row.question.id, row.name, revision))

    def now(self, ask: Ask, row: Row) -> Answer | None:
        """The answer on the revision that the ask is about now."""
        return self.answer(ask, row, ask.revision)

    def others(self, ask: Ask, row: Row) -> list[Answer]:
        """The answers on other revisions, the latest revision first."""
        revisions = sorted(self._order, key=self._order.get, reverse=True)
        found = (self.answer(ask, row, r) for r in revisions if r != ask.revision)
        return [a for a in found if a]

    def rows(self, ask: Ask) -> list[Row]:
        return [row for question in ask.questions for row in rows_of(question)]

    def is_asked(self, ask: Ask, row: Row) -> bool:
        return not ask.again or row.key in ask.again

    def asked(self, ask: Ask) -> list[Row]:
        return [row for row in self.rows(ask) if self.is_asked(ask, row)]

    def is_complete(self, ask: Ask) -> bool:
        return all(self.now(ask, row) for row in self.asked(ask))

    def is_ok(self, ask: Ask, row: Row, answer: Answer | None) -> bool:
        """Whether this is permission. Nothing else is: only a Yes to a question that asks for an OK, while it holds."""
        return (
            answer is not None
            and row.question.kind == w.OK
            and answer.value == w.YES
            and answer.revision == ask.revision
            and row.question.seal == seal(row.question)
            and ask.state != w.WITHDRAWN
            and self.is_asked(ask, row)
        )

    def standing(self, ask: Ask, row: Row, answer: Answer) -> str:
        return OK_GIVEN if self.is_ok(ask, row, answer) else judged(row.question, answer)

    def before(self, ask: Ask, row: Row) -> Answer | None:
        """The last answer on any other revision, for a row that isn't being asked on this one and has no answer."""
        if self.is_asked(ask, row) or self.now(ask, row) or row.question.kind == w.OK:
            return None
        return max(self.others(ask, row), key=lambda a: moment(a.at), default=None)

    def fine_before(self, ask: Ask, row: Row) -> Answer | None:
        """That answer if it was fine."""
        last = self.before(ask, row)
        return last if last and judged(row.question, last) in FINE else None

    def summary(self, ask: Ask, revision: str | None) -> str:
        """Such as "19 as expected, 1 not, 2 skipped", with what has no answer yet if it is being asked."""
        found: Counter[str] = Counter()
        for row in self.rows(ask):
            if answer := self.answer(ask, row, revision):
                found[self.standing(ask, row, answer)] += 1
            elif revision == ask.revision and self.is_asked(ask, row):
                found["left"] += 1
        parts = (
            (EXPECTED, "as expected"),
            (NOT_EXPECTED, "not" if found[EXPECTED] else "not as expected"),
            (GIVEN, "noted"),
            (w.UNSURE, "not sure"),
            (w.SKIPPED, "skipped"),
            ("left", "not answered"),
            (OK_GIVEN, "OK given"),
            (OK_REFUSED, "OK refused"),
            (OK_LAPSED, "OK no longer valid"),
        )
        return ", ".join(f"{found[name]} {words}" for name, words in parts if found[name]) or "no answers"

    def answers_to(self, ask: Ask) -> list[Answer]:
        return [a for a in self._answers.values() if a.ask == ask.id]

    def is_unread(self, ask: Ask) -> bool:
        return ask.read is None and bool(self.answers_to(ask))

    def unread(self) -> Iterator[Ask | Answer]:
        """Asks with answers that no agent has read, and things noticed that none has."""
        yield from (a for a in self.asks if self.is_unread(a))
        yield from (a for a in self.noticed if a.read is None)

    def again(self, ask: Ask, target: str) -> list[Row]:
        """What to ask again on another revision: what wasn't fine, and what never got an answer. Never an OK."""
        found = []
        for row in self.rows(ask):
            if row.question.kind == w.OK:
                continue
            latest = self.answer(ask, row, target) or self.now(ask, row)
            if latest is None:
                latest = self.before(ask, row)
            if latest is None or latest.revision == target or judged(row.question, latest) not in FINE:
                found.append(row)
        return found
