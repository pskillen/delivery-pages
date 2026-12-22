"""What the browser is given of guided asks. `docs/answering.md` describes it."""

from typing import Any

from .. import guided
from .. import words as w
from ..guided import Row, Tests
from ..model import Answer, Ask, Question
from .records import moment


def guided_ask(tests: Tests, ask: Ask) -> dict[str, Any]:
    asked = tests.asked(ask)
    return {
        "setup": ask.setup,
        "revision": ask.revision,
        "asked": len(asked),
        "answered": sum(tests.now(ask, row) is not None for row in asked),
        "summary": tests.summary(ask, ask.revision),
        "read": ask.read and _time(ask.read),
        "unread": tests.is_unread(ask),
        "questions": [_question(tests, ask, question) for question in ask.questions],
    }


def _question(tests: Tests, ask: Ask, question: Question) -> dict[str, Any]:
    return {
        "id": question.id,
        "text": question.text,
        "kind": question.kind,
        "pick": question.pick,
        "expect": guided.expects(question),
        "suggest": question.suggest,
        "unit": question.unit,
        "min": question.min,
        "max": question.max,
        "seal": guided.seal(question),
        "rows": [_row(tests, ask, row) for row in guided.rows_of(question)],
    }


def _row(tests: Tests, ask: Ask, row: Row) -> dict[str, Any]:
    now, fine = tests.now(ask, row), tests.fine_before(ask, row)
    # Neither a test nor an OK that belongs to an earlier revision is up for an answer on this one.
    return {
        "name": row.name,
        "key": row.key,
        "asked": tests.is_asked(ask, row),
        "answer": now and _answer(tests, ask, row, now),
        "others": [_answer(tests, ask, row, a) for a in tests.others(ask, row)],
        "fine_before": fine is not None,
        "fine_on": fine and fine.revision,
    }


def _answer(tests: Tests, ask: Ask, row: Row, answer: Answer) -> dict[str, Any]:
    return {
        "revision": answer.revision,
        "value": answer.value,
        "missed": answer.missed,
        "said": guided.said(row.question, answer),
        "standing": tests.standing(ask, row, answer),
        "note": answer.note,
        "at": _time(answer.at),
        "from_chat": answer.by == w.AGENT,
        "replaced": answer.replaced,
    }


def noticed(tests: Tests) -> list[dict[str, Any]]:
    """What the owner noticed that nobody asked."""
    return [
        {
            "ask": a.ask,
            "revision": a.revision,
            "note": a.note,
            "at": _time(a.at),
            "from_chat": a.by == w.AGENT,
            "unread": a.read is None,
        }
        for a in tests.noticed
    ]


def _time(text: str) -> str:
    return moment(text).replace(tzinfo=None).isoformat(timespec="seconds") + "Z"
