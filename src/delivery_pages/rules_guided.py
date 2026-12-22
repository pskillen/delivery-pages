"""The rules for guided asks, their answers and the revisions these are about. `rules` runs them with the others.

The later ones work out what the answers mean, so they wait until the earlier ones have nothing to say.
"""

import re
from collections.abc import Callable, Iterator
from typing import Any

from . import guided
from . import words as w
from .model import Answer, Ask, Question

Data = dict[str, Any]

GUIDED_ONLY = ("setup", "revision", "again", "read")

# An OK is for one of these, and names its target after it.
_ACTION = re.compile(
    r"\W*(?:merg(?:e|ing)|push(?:ing)?|releas(?:e|ing)|deploy(?:ing|ment)?|publish(?:ing)?)\b(.*)", re.IGNORECASE
)
_WORDS_THAT_NAME_NOTHING = (
    "it this that them these those all everything now today please go ahead then and or the a an to into on for of in "
    "with at from by as ok okay yes no so again too here there me you i we us my your our is be can shall should may "
    "merge merging push pushing release releasing deploy deploying deployment publish publishing"
)
_NAMES_NOTHING = frozenset(_WORDS_THAT_NAME_NOTHING.split())
_NEVER_AN_OK = re.compile(
    r"\b(delet(?:e[sd]?|ing|ions?)|eras(?:e[sd]?|ing|ures?)|wip(?:e[sd]?|ing)|destroy(?:s|ed|ing)?|purg(?:e[sd]?|ing)|"
    r"remov(?:e[sd]?|ing|als?)|drop(?:s|ped|ping)?|discard(?:s|ed|ing)?|clear(?:s|ed|ing)?|truncat(?:e[sd]?|ing)|"
    r"overwrit(?:es?|ing|ten)|uninstall(?:s|ed|ing)?|resets?|resetting|(?:re)?format(?:s|ted|ting)?|"
    r"buy(?:s|ing)?|pay(?:s|ing|ments?)?|paid|spend(?:s|ing)?|purchas(?:e[sd]?|ing)|refund(?:s|ed|ing)?)\b",
    re.IGNORECASE,
)


def _guided(data: Data) -> Iterator[tuple[Data, Ask]]:
    return ((a, Ask.load(a)) for a in data.get("asks", []) if a.get("questions"))


def _named(answer: Data) -> str:
    """An answer as a message calls it."""
    if "q" not in answer:
        return f"the note on {answer.get('revision') or 'no revision'}"
    row = f".{guided.row_key(answer['row'])}" if "row" in answer else ""
    on = f" on {answer['revision']}" if "revision" in answer else ""
    return f"the answer to {answer.get('ask', '?')} {answer['q']}{row}{on}"


def ask_is_guided_or_plain(data: Data) -> Iterator[str]:
    for ask in data.get("asks", []):
        if "questions" in ask and not ask["questions"]:
            yield f"ask {ask['id']}: `questions` is empty. Give it some, or remove the field"
        elif "questions" not in ask and (extra := [f for f in GUIDED_ONLY if f in ask]):
            yield f"ask {ask['id']}: `{extra[0]}` is only for an ask with questions. Remove it, or give --questions"
        elif "questions" in ask and "recommend" in ask:
            yield f"ask {ask['id']}: each question says what is expected, so an ask with questions has no `recommend`"


def questions_make_sense(data: Data) -> Iterator[str]:
    for _, ask in _guided(data):
        seen = set()
        for question in ask.questions:
            where = f"ask {ask.id}, question {question.id}"
            if question.id in seen:
                yield f"{where}: this id is already used. Choose another"
            seen.add(question.id)
            for wrong in _wrong_with(question):
                yield f"{where}: {wrong}"


def _wrong_with(q: Question) -> Iterator[str]:
    keys = [guided.row_key(row) for row in q.rows]
    if len(keys) > w.MOST_ROWS:
        yield f"it has {len(keys)} rows and the most is {w.MOST_ROWS}. Split the question"
    if q.rows and q.kind not in (w.YES_OR_NO, w.OK):
        yield "only a yes-or-no question takes rows. Ask one question per row"
    if not all(keys) or len(set(keys)) < len(keys):
        yield "each row needs a name of its own, with letters or digits in it"
    if q.pick and q.type:
        yield f"a question with choices to pick from has no `type`. Remove `pick` or `type: {q.type}`"
    fewest, most = w.PICKS
    if q.pick and not fewest <= len(q.pick) <= most:
        yield f"a pick has {fewest} to {most} choices, not {len(q.pick)}"
    if w.SOMETHING_ELSE.casefold() in (choice.casefold() for choice in q.pick):
        yield f"a pick always offers {w.SOMETHING_ELSE!r}, so leave that out"
    if q.kind != w.NUMBER and (q.unit is not None or q.min is not None or q.max is not None):
        yield "only a number has `unit`, `min` and `max`. Remove them, or set `type: number`"
    if q.suggest and q.kind in (w.YES_OR_NO, w.OK):
        yield "only a number, a text or a pick can have a `suggest`. Remove it"
    if q.min is not None and q.max is not None and q.min >= q.max:
        yield f"`min` is {q.min}, so `max` must be more, not {q.max}"
    if q.expect and q.kind != w.OK and (wrong := _expectation(q)):
        yield wrong


def _expectation(q: Question) -> str | None:
    if q.kind == w.YES_OR_NO and q.expect not in w.YES_NO:
        return f"a yes-or-no question can't expect {q.expect!r}. Use yes or no"
    if q.kind == w.PICK and q.expect not in (*q.pick, w.SOMETHING_ELSE):
        return f"it expects {q.expect!r}, which isn't one of the choices"
    if q.kind == w.NUMBER:
        wanted = guided.number_range(q.expect)
        if not wanted or wanted[0] > wanted[1]:
            return f"it can't expect {q.expect!r}. Write it like 5, 1 or more, 5 or less, or 1 to 5"
        if (q.max is not None and wanted[0] > q.max) or (q.min is not None and wanted[1] < q.min):
            return f"it expects {q.expect}, which is outside {q.min} to {q.max}"
    return None


def an_ok_asks_for_one_action(data: Data) -> Iterator[str]:
    for _, ask in _guided(data):
        for q in (q for q in ask.questions if q.kind == w.OK):
            where = f"ask {ask.id}, question {q.id}"
            if q.rows:
                yield f"{where}: an (ok) takes no rows. Ask for each OK in a question of its own"
            if q.expect:
                yield f"{where}: an (ok) expects nothing. The owner decides. Remove `expect`"
            if found := _NEVER_AN_OK.search(q.text):
                yield f"{where}: an (ok) can't be about {found[0].lower()}. Ask that in chat"
            action = _ACTION.match(q.text)
            if not action or not set(re.findall(r"[\w./#-]*\w", action[1].lower())) - _NAMES_NOTHING:
                yield (
                    f"{where}: an (ok) is only for a merge, push, release or deployment. It starts with that and says "
                    f"of what and to where, such as `Merge PR 12 into main and deploy it to the test site? (ok)`. "
                    f"Without (ok) it is an ordinary question, and its Yes is never permission"
                )


def revisions_are_known(data: Data) -> Iterator[str]:
    seen = set()
    for revision in data.get("revisions", []):
        if revision["id"] in seen:
            yield f"revision {revision['id']}: this id is already used"
        seen.add(revision["id"])
        if "title" not in revision and "by" not in revision:
            yield f"revision {revision['id']}: `title` is missing. Say what is new in it"
    known = f"Known: {', '.join(sorted(seen))}. " if seen else ""
    for item, where in (
        *((a, f"ask {a['id']}") for a in data.get("asks", [])),
        *((a, _named(a)) for a in data.get("answers", [])),
    ):
        if "revision" in item and item["revision"] not in seen:
            yield (
                f"{where}: there is no revision called {item['revision']}. {known}"
                f'Add it with `delivery revision {item["revision"]} "<what is new in it>"`'
            )


def again_names_rows(data: Data) -> Iterator[str]:
    for given, ask in _guided(data):
        rows = {row.key: row for q in ask.questions for row in guided.rows_of(q)}
        if given.get("again") == []:
            yield f"ask {ask.id}: `again` names nothing to ask. Remove it to ask everything"
        for key in ask.again:
            if key not in rows:
                yield f"ask {ask.id}: `again` names {key}, which isn't one of its rows: {', '.join(rows)}"
            elif rows[key].question.kind == w.OK:
                yield f"ask {ask.id}: {key} is an (ok), which is never carried to another revision. Make a new ask"


def answers_fit_their_questions(data: Data) -> Iterator[str]:
    asks = {ask.id: ask for _, ask in _guided(data)}
    seen = set()
    for given in data.get("answers", []):
        answer, where = Answer.of(given), _named(given)
        key = (answer.ask, answer.q, answer.row, answer.revision)
        if answer.q is None:  # What one says never takes the place of what another says.
            key += (answer.by, answer.note if answer.by == w.AGENT else None)
        if key in seen:
            yield f"{where}: it is there twice. Keep the latest"
        seen.add(key)
        if answer.q is None:
            if any(name in given for name in ("row", "value", "missed")):
                yield f"{where}: `row`, `value` and `missed` go with a question. Add `q` or remove them"
            elif answer.ask is not None and answer.ask not in asks:
                yield f"{where}: no ask with questions is called {answer.ask}. Put the id right or remove `ask`"
            elif "note" not in given:
                yield f"{where}: it says nothing. Add a `note` or remove it"
            continue
        if "read" in given:
            yield f"{where}: whether it has been read is kept on the ask. Remove `read`"
        ask = asks.get(answer.ask)
        question = next((q for q in ask.questions if q.id == answer.q), None) if ask else None
        if question is None:
            of = (
                f"ask {answer.ask} has no question {answer.q}"
                if ask
                else f"no ask with questions is called {answer.ask}"
            )
            yield f"{where}: {of}. Put the id right or remove the answer"
        elif wrong := guided.misfit(question, answer):
            yield f"{where}: {wrong}"
        elif answer.revision and not ask.revision:
            yield f"{where}: ask {ask.id} isn't about a revision, so its answers have none"


def answered_questions_stay_as_they_were(data: Data) -> Iterator[str]:
    """Only an OK must have a seal. Elsewhere a record written by hand may lack it."""
    given = data.get("answers", [])
    answered = {(a["ask"], a["q"]) for a in given if "q" in a and "ask" in a}
    allowed = {(a["ask"], a["q"]) for a in given if "q" in a and "ask" in a and a.get("value") == w.YES}
    for _, ask in _guided(data):
        for q in ask.questions:
            missing = q.seal is None and q.kind == w.OK and (ask.id, q.id) in allowed
            changed = q.seal is not None and q.seal != guided.seal(q)
            if (ask.id, q.id) in answered and (missing or changed):
                yield (
                    f"ask {ask.id}, question {q.id}: it has answers, so its text, type and unit can't change. "
                    f"Put them back as they were, and ask the new question in a new ask"
                )


BASICS: tuple[Callable[[Data], Iterator[str]], ...] = (
    ask_is_guided_or_plain,
    questions_make_sense,
    an_ok_asks_for_one_action,
    revisions_are_known,
    again_names_rows,
    answers_fit_their_questions,
    answered_questions_stay_as_they_were,
)


def _is_sound(data: Data) -> bool:
    return not any(wrong for rule in BASICS for wrong in rule(data))


def answered_means_every_row(data: Data) -> Iterator[str]:
    if not _is_sound(data):
        return
    tests = guided.Tests(guided.part_of(data))
    for ask in tests.asks:
        if ask.state == w.WITHDRAWN:
            continue
        if ask.state == w.OPEN and tests.is_complete(ask):
            yield f"ask {ask.id}: every question has its answer, so it is answered. Set `state: answered`"
        elif ask.state == w.ANSWERED and not tests.is_complete(ask):
            left = ", ".join(row.key for row in tests.asked(ask) if not tests.now(ask, row))
            yield f"ask {ask.id}: it is open until every question has an answer. Still to come: {left}"
        elif ask.answer is not None and ask.answer != (right := tests.summary(ask, ask.revision)):
            yield f"ask {ask.id}: its `answer` is worked out from the answers to its questions. Write: {right}"


def results_are_read_before_the_end(data: Data) -> Iterator[str]:
    if "finished" not in data:
        return
    tests = guided.Tests(guided.part_of(data))
    if unread := [f"ask {x.id}" if isinstance(x, Ask) else "something noticed" for x in tests.unread()]:
        yield (
            f"record: a finished delivery can't have results nobody has read: {', '.join(unread)}. "
            f"Run `delivery results`, act on them, then run `delivery results --read`"
        )


RULES = (*BASICS, answered_means_every_row, results_are_read_before_the_end)
