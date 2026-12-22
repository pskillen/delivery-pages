"""The changes for guided asks. The page and the command record answers through the same function, `record`."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from . import changes, guided
from . import words as w
from .changes import Data, _fields, _find, _open, _settle, _turn_blue
from .guided import Row, Tests
from .model import Answer, Ask, Question
from .store import Refused, now, now_in_seconds


def _tests(data: Data) -> Tests:
    return Tests(guided.part_of(data))


def _guided(data: Data, name: str) -> tuple[Data, Ask]:
    item = _find(data, "asks", name)
    if not item.get("questions"):
        raise Refused(f"ask {name} has no questions. This is only for an ask made with --questions")
    return item, Ask.load(item)


# --- Asking ------------------------------------------------------------------------------------------------------


def ask(data: Data, name: str, text: str, questions: list[Data], **given: Any) -> str:
    said = changes.ask(data, name, text, **given, questions=questions)
    rows = sum(len(q.get("rows", [None])) for q in questions)
    answers = f" and {rows} answers" if rows != len(questions) else ""
    first, last = questions[0]["id"], questions[-1]["id"]
    names = first if first == last else f"{first} to {last}"
    return f"{said}, with {len(questions)} question{'s' if len(questions) > 1 else ''}{answers} to give ({names})"


def revision(
    data: Data,
    name: str,
    title: str | None = None,
    on: str | None = None,
    look: str | None = None,
    retest: Sequence[str] = (),
    also: Sequence[str] = (),
    everything: bool = False,
) -> str:
    _open(data)
    known = next((r for r in data.get("revisions", []) if r["id"] == name), None)
    if known is None:
        if not title:
            raise Refused(f'revision {name} is new here, so say what is new in it: delivery revision {name} "..."')
        data.setdefault("revisions", []).append(_fields(id=name, title=title, on=on, look=look, added=now()))
        said = [f"revision {name} added"]
    else:
        if not (title or on or look or retest):
            raise Refused(f"revision {name} is already there. Give a title to change it, or --retest <ask>")
        changes._set(known, title=title, on=on, look=look)
        if title:
            known.pop("by", None)  # Someone named it on the page before any agent did.
        said = [f"revision {name} changed" if title or on or look else f"revision {name}"]
    if (also or everything) and not retest:
        raise Refused("--also and --all say what to ask again in the asks given with --retest. Add that")
    if also and everything:
        raise Refused("--all asks everything again, so leave out --also")
    said += _retest(data, name, retest, also, everything)
    if behind := _behind(data, name):
        said.append(f"Still open on another revision: {', '.join(behind)}")
    return ". ".join(said)


def _retest(data: Data, target: str, names: Sequence[str], also: Sequence[str], everything: bool) -> list[str]:
    tests = _tests(data)
    chosen: dict[str, list[Row]] = {}
    for name in dict.fromkeys(names):
        item, asked = _guided(data, name)
        if item["state"] == w.WITHDRAWN:
            raise Refused(f"ask {name} is withdrawn. Use a new ask")
        if asked.revision == target:
            raise Refused(f"ask {name} is already about {target}")
        if all(q.kind == w.OK for q in asked.questions):
            raise Refused(
                f"ask {name} only asks for an OK, which never carries over to another revision. Make a new ask"
            )
        chosen[name] = (
            [r for r in tests.rows(asked) if r.question.kind != w.OK] if everything else tests.again(asked, target)
        )
    for given in also:
        name, _, key = given.partition(".")
        if name not in chosen:
            raise Refused(f"--also {given}: name it as <ask>.<question>, for an ask given with --retest")
        rows = _rows(_guided(data, name)[1], key)
        if rows[0].question.kind == w.OK:
            raise Refused(f"{given} is an (ok), which never carries over to another revision. Make a new ask")
        chosen[name] += [row for row in rows if row not in chosen[name]]

    said = []
    for name, rows in chosen.items():
        if not rows:
            raise Refused(
                f"nothing in {name} needs asking again, because it was all fine. Use --also {name}.<question>, or --all"
            )
        item, asked = _guided(data, name)
        every = tests.rows(asked)
        keys = [row.key for row in every if row in rows]
        item["revision"] = target
        item["asked"] = now()
        item.pop("again", None)
        if len(keys) < len(every):
            item["again"] = keys
        _close_or_open(data, item)
        said.append(f"Asked again in {name}: {' '.join(keys)}")
        if oks := [q.id for q in asked.questions if q.kind == w.OK]:
            said.append(f"Not {' '.join(oks)}: an OK never carries over, so make a new ask if you still need it")
    return said


def _behind(data: Data, target: str) -> list[str]:
    """Open tests of the same thing on another revision. Only the agent knows whether that is meant."""
    revisions = {r["id"]: r for r in data["revisions"]}
    on = revisions[target].get("on")
    return [
        f"{a['id']} ({a['revision']})"
        for a in data.get("asks", [])
        if a["state"] == w.OPEN
        and a.get("revision") not in (None, target)
        and revisions.get(a["revision"], {}).get("on") in (None, on)
    ]


# --- Answers -----------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Outcome:
    """What became of one answer: put in, not needed because what is there is newer (`older`), or refused."""

    why: str | None = None
    older: bool = False


def moment(text: str) -> datetime:
    return datetime.fromisoformat(text).astimezone(UTC)


def record(
    data: Data, answers: Sequence[Answer], seals: Sequence[str | None] = (), ok_in_chat: bool = False
) -> list[Outcome]:
    """Puts each answer that fits in the record, in the place of an earlier one to the same row on the same revision.

    Those from the page come with the seal of the question that was on show there. An agent can give a Yes to an (ok)
    only when the owner said so in chat.
    """
    _open(data)
    outcomes, touched = [], {}
    for answer, seal in zip(answers, seals or [None] * len(answers), strict=True):
        item = next((a for a in data.get("asks", []) if a["id"] == answer.ask and a.get("questions")), None)
        why = _refusal(data, item, answer, seal, ok_in_chat)
        if why:
            outcomes.append(Outcome(why))
            continue
        if answer.revision and all(r["id"] != answer.revision for r in data.get("revisions", [])):
            _name_revision(data, answer.revision, item)
        put = _put(data, answer)
        outcomes.append(Outcome(older=put == "older"))
        if put == "new" and item:
            _seal(item, answer.q)
            touched[item["id"]] = touched.get(item["id"], False) or answer.by == w.PAGE
    for name, from_page in touched.items():
        item = _find(data, "asks", name)
        by = {a["by"] for a in data["answers"] if a.get("ask") == name}
        if from_page:
            item.pop("read", None)
        elif by == {w.AGENT}:
            item["read"] = now()  # Whoever typed them in has read them.
        _close_or_open(data, item)
    return outcomes


def _refusal(data: Data, item: Data | None, answer: Answer, seal: str | None, ok_in_chat: bool) -> str | None:
    if answer.q is None:
        return None if answer.note else "there is nothing in it"
    if item is None:
        return "this isn't asked any more"
    ask = Ask.load(item)
    question = next((q for q in ask.questions if q.id == answer.q), None)
    if question is None:
        return "this isn't asked any more"
    if ask.state == w.WITHDRAWN:
        return "the agent has withdrawn this question"
    if answer.by == w.PAGE and seal != guided.seal(question):
        return "the question has changed since you saw it"
    if wrong := guided.misfit(question, answer):
        return wrong
    if bool(ask.revision) != bool(answer.revision):
        return "say which revision it is about" if ask.revision else "this isn't about a revision"
    if question.kind == w.OK:
        return _ok_refusal(data, ask, question, answer, ok_in_chat)
    return None


def _ok_refusal(data: Data, ask: Ask, question: Question, answer: Answer, ok_in_chat: bool) -> str | None:
    if answer.revision != ask.revision:
        return f"this OK is asked about {ask.revision}, not {answer.revision}"
    if not _tests(data).is_asked(ask, Row(question, None)):
        return "this OK was asked about an earlier revision, and never carries over"
    if answer.by == w.AGENT and answer.value == w.YES and not ok_in_chat:
        return (
            "it asks for an OK, which only the owner can give. Ask them. If they said yes to exactly this in chat, "
            "add --ok-in-chat"
        )
    # A record can lose an ask and get another with the same id, while an answer to the first waits on a phone.
    if answer.by == w.PAGE and ask.asked and moment(answer.at) < moment(ask.asked):
        return "you gave it before this was asked. Please answer again"
    return None


def _name_revision(data: Data, name: str, item: Data | None) -> None:
    """Adds what somebody says they have, though the record had never heard of it."""
    about = next((r for r in data.get("revisions", []) if item and r["id"] == item.get("revision")), {})
    made = _fields(id=name, on=about.get("on"), added=now(), by=w.PAGE)
    data.setdefault("revisions", []).append(made)


def _put(data: Data, answer: Answer) -> str:
    """Says whether it is new, the same as what is there, or older than that, in which case it isn't put in."""
    new = {
        name: value
        for name in ("ask", "q", "row", "revision", "value", "missed", "note", "at", "by")
        if (value := getattr(answer, name)) is not None
    }
    if answer.q is None and answer.by == w.AGENT:
        new["read"] = now()
    places = data.setdefault("answers", [])
    same = ("ask", "q", "row", "revision")
    for place, old in enumerate(places):
        if any(old.get(name) != new.get(name) for name in same):
            continue
        if moment(new["at"]) < moment(old["at"]):
            return "older"
        if all(old.get(name) == new.get(name) for name in ("value", "missed", "note", "by")):
            old["at"] = answer.at  # It was said again, which is no news to anyone who has read it.
            return "same"
        places[place] = new
        return "new"
    places.append(new)
    return "new"


def _seal(item: Data, question: str) -> None:
    for q in item["questions"]:
        if q["id"] == question:
            q["seal"] = guided.seal(Question.of(q))


def _close_or_open(data: Data, item: Data) -> None:
    """An ask is answered exactly when every row being asked has its answer."""
    tests = _tests(data)
    ask = next(a for a in tests.asks if a.id == item["id"])
    if tests.is_complete(ask):
        item["answer"] = tests.summary(ask, ask.revision)
        if item["state"] != w.ANSWERED:
            item["state"] = w.ANSWERED
            item["closed"] = now()
            _settle(data, item)
    else:
        item["state"] = w.OPEN
        item.pop("answer", None)
        item.pop("closed", None)
        owner = _find(data, "steps", item["step"])
        if owner["status"] != w.NEEDS_YOU:
            _turn_blue(owner)


# --- Answers from chat -------------------------------------------------------------------------------------------


def answer(
    data: Data,
    name: str,
    given: Sequence[str],
    note: str | None = None,
    noticed: str | None = None,
    revision: str | None = None,
    ok_in_chat: bool = False,
) -> str:
    """For any ask. A plain one takes its answer as one text."""
    if not _find(data, "asks", name).get("questions"):
        if note or noticed or revision or ok_in_chat:
            raise Refused(f"ask {name} has no questions, so it takes one text and no options")
        if len(given) != 1:
            raise Refused(f"ask {name} takes one text as its answer. Put it in quotes")
        return changes.answer(data, name, given[0])

    _open(data)
    item, ask = _guided(data, name)
    if item["state"] == w.WITHDRAWN:
        raise Refused(f"ask {name} is withdrawn. Use a new ask for a new question")
    on = revision or ask.revision
    if revision and all(r["id"] != revision for r in data.get("revisions", [])):
        raise Refused(f'there is no revision called {revision}. Add it with `delivery revision {revision} "..."`')
    found, rest = _parsed(ask, given)
    if not found and rest is None and not noticed:
        raise Refused(f"say what was answered, such as `delivery answer {name} {_rows(ask, None)[0].key}=yes`")
    if note and len(found) != 1:
        raise Refused(
            "--note belongs to one answer, so give exactly one besides `rest`. For anything else use --noticed"
        )

    at = now_in_seconds()
    more = {"ask": ask.id, "revision": on, "at": at, "by": w.AGENT}
    answers = [Answer(q=row.question.id, row=row.name, note=note, **value, **more) for row, value in found]
    waiting = []
    if rest is not None:
        tests, named = _tests(data), [row for row, _ in found]
        for row in tests.asked(ask):
            if row in named or tests.answer(ask, row, on):
                continue
            if row.question.kind == w.OK:
                waiting.append(row.key)
            else:
                answers.append(Answer(q=row.question.id, row=row.name, **_the_rest(row, rest), **more))
    if noticed:
        answers.append(Answer(at=at, by=w.AGENT, revision=on, note=noticed))
    for one, outcome in zip(answers, record(data, answers, ok_in_chat=ok_in_chat), strict=True):
        if outcome.why:
            raise Refused(f"{one.q}{f' {one.row}' if one.row else ''}: {outcome.why}")
    tests = _tests(data)
    said = f"ask {name} is {item['state']}: {tests.summary(_guided(data, name)[1], on)}"
    return said + (f". Not filled in, because only the owner can give an OK: {' '.join(waiting)}" if waiting else "")


def _rows(ask: Ask, key: str | None) -> list[Row]:
    """The rows that `q7.front` or `q7` stands for. None stands for them all."""
    rows = [row for question in ask.questions for row in guided.rows_of(question)]
    if key is None:
        return rows
    key = key.lower()
    if found := [row for row in rows if key in (row.key, row.question.id)]:
        return found
    raise Refused(
        f"ask {ask.id} has no {key or 'question without a name'}. It has: {', '.join(row.key for row in rows)}"
    )


def _parsed(ask: Ask, given: Sequence[str]) -> tuple[list[tuple[Row, Data]], str | None]:
    found: list[tuple[Row, Data]] = []
    rest = None
    for part in given:
        key, equals, value = (p.strip() for p in part.partition("="))
        if not equals or not value:
            raise Refused(f"`{part}` isn't clear. Write each answer as <question>=<answer>, such as q7.front=yes")
        if key == "rest":
            if rest is not None:
                raise Refused("`rest` is there twice")
            rest = value
            continue
        for row in _rows(ask, key):
            if row in [r for r, _ in found]:
                raise Refused(f"{row.key} is there twice")
            found.append((row, _value(row.question, value)))
    return found, rest


def _value(question: Question, text: str) -> Data:
    if question.kind == w.PICK:
        for choice in (*question.pick, w.SOMETHING_ELSE):
            if choice.casefold() == text.casefold():
                return {"value": choice}
    if text.lower() in w.MISSED:
        return {"missed": text.lower()}
    if question.kind == w.NUMBER:
        value = guided.number(text)
        return {"value": text if value is None else value}
    return {"value": text.lower() if question.kind in (w.YES_OR_NO, w.OK) else text}


def _the_rest(row: Row, rest: str) -> Data:
    if rest in w.MISSED:
        return {"missed": rest}
    if rest != "expected":
        raise Refused(f"rest={rest} isn't clear. Use rest=expected, rest=skipped or rest=unsure")
    wanted = guided.expects(row.question)
    if wanted is None or (row.question.kind == w.NUMBER and guided.number(wanted) is None):
        raise Refused(f"rest=expected can't tell the answer to {row.key}. Give it as {row.key}=<answer>")
    return _value(row.question, wanted)


# --- Reading -----------------------------------------------------------------------------------------------------


def read_results(data: Data) -> str:
    tests = _tests(data)
    said = []
    for ask in tests.asks:
        if tests.is_unread(ask):
            _find(data, "asks", ask.id)["read"] = now()
            said.append(f"{ask.id} ({tests.summary(ask, ask.revision)})")
    if unread := [a for a in data.get("answers", []) if "q" not in a and "read" not in a]:
        for note in unread:
            note["read"] = now()
        said.append(f"{len(unread)} noticed")
    return f"marked as read: {', '.join(said)}" if said else "there is nothing new to read"
