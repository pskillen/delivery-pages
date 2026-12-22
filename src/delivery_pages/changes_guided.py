"""The changes for guided asks. The page and the command record answers through the same function, `record`."""

from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import timedelta
from typing import Any

from . import changes, guided
from . import words as w
from .changes import Data, _fields, _find, _open, _settle, _turn_blue
from .guided import Row, Tests, moment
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


def _known_as(data: Data, name: str | None) -> str | None:
    return guided.known_as(name, (r["id"] for r in data.get("revisions", [])))


def ask(data: Data, name: str, text: str, questions: list[Data], **given: Any) -> str:
    given["revision"] = _known_as(data, given.get("revision"))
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
    name = _known_as(data, name)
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


def record(
    data: Data, answers: Sequence[Answer], seals: Sequence[str | None] = (), ok_in_chat: bool = False
) -> list[Outcome]:
    """Puts each answer that fits in the record, in the place of an earlier one to the same row on the same revision.

    Those from the page come with the seal of the question that was on show there. An agent can give a Yes to an (ok)
    only when the owner said so in chat.
    """
    _open(data)
    outcomes: list[Outcome] = [Outcome()] * len(answers)
    touched: dict[str, bool] = {}
    # Chat never makes an ask read that has answers from the page which nobody has seen.
    given = {a["ask"] for a in data.get("answers", []) if "q" in a}
    unread = {a["id"] for a in data.get("asks", []) if a["id"] in given and "read" not in a}
    items = list(enumerate(zip(answers, seals or [None] * len(answers), strict=True)))
    # What was noticed comes last, because it can be about a revision that an answer here is the first to name.
    for place, (answer, seal) in sorted(items, key=lambda item: item[1][0].q is None):
        answer = replace(answer, revision=_known_as(data, answer.revision))
        item = next((a for a in data.get("asks", []) if a["id"] == answer.ask and a.get("questions")), None)
        why = _refusal(data, item, answer, seal, ok_in_chat)
        if why:
            outcomes[place] = Outcome(why)
            continue
        if answer.revision and all(r["id"] != answer.revision for r in data.get("revisions", [])):
            _name_revision(data, answer.revision, item)
        question = next((q for q in item["questions"] if q["id"] == answer.q), None) if item else None
        put = _put(data, answer, bool(question) and question.get("type") == w.OK)
        outcomes[place] = Outcome(older=put in ("older", "kept"))
        if put in ("new", "kept") and question:
            _seal(item, answer.q)
            touched[item["id"]] = touched.get(item["id"], False) or answer.by == w.PAGE
    for name, from_page in touched.items():
        item = _find(data, "asks", name)
        by = {a["by"] for a in data["answers"] if a.get("ask") == name}
        if from_page:
            item.pop("read", None)
        elif by == {w.AGENT} and name not in unread:
            item["read"] = now()  # Whoever typed them in has read them.
        _close_or_open(data, item)
    return outcomes


def _refusal(data: Data, item: Data | None, answer: Answer, seal: str | None, ok_in_chat: bool) -> str | None:
    if answer.q is None:
        return _noticed_refusal(data, item, answer)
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


def _noticed_refusal(data: Data, item: Data | None, answer: Answer) -> str | None:
    if answer.row is not None or answer.value is not None or answer.missed is not None:
        return "it doesn't say which question it answers"
    if not answer.note:
        return "there is nothing in it"
    if answer.ask is not None and item is None:
        return "this isn't asked any more"
    about = {a.get("revision") for a in data.get("asks", []) if a.get("questions")}
    about |= {a.get("revision") for a in data.get("answers", []) if "q" in a}
    if answer.by == w.PAGE and answer.revision not in about:
        return "nothing is being tested on that" if answer.revision else "say which revision it is about"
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


def _put(data: Data, answer: Answer, is_ok: bool = False) -> str:
    """Says whether it is new, the same as what is there, or older than that, in which case it isn't put in.

    One from the page that is older than what came from chat is "kept": beside that, for whoever reads the results.
    """
    new = {
        name: value
        for name in ("ask", "q", "row", "revision", "value", "missed", "note", "at", "by")
        if (value := getattr(answer, name)) is not None
    }
    if answer.q is None and answer.by == w.AGENT:
        new["read"] = now()
    if answer.taps:
        new["taps"] = list(answer.taps)
    if is_ok and answer.clock and answer.clock != answer.at:
        new["clock"] = answer.clock
    places = data.setdefault("answers", [])
    same = ("ask", "q", "row", "revision")
    if answer.q is None:  # What one says never takes the place of what another says.
        same += ("by",) if answer.by == w.PAGE else ("by", "note")
    place = next((n for n, old in enumerate(places) if all(old.get(name) == new.get(name) for name in same)), None)
    if place is None:
        places.append(new)
        return "new"

    old = places[place]
    says_the_same = all(old.get(name) == new.get(name) for name in ("value", "missed", "note"))
    taps = old.get("taps", [])
    if set(new.get("taps", [])) & set(taps):  # It came before, so what is there has taken it into account.
        return "same" if says_the_same else "older"
    if taps := [*taps, *new.get("taps", [])]:
        old["taps"] = new["taps"] = taps
    if _stays(old, new, is_ok):
        if says_the_same or old["by"] == new["by"] or "q" not in new:
            return "older"
        old.setdefault("replaced", []).append(_in_words(new, is_ok))
        return "kept"
    if says_the_same and old["by"] == new["by"]:
        # It was said again, which is no news to anyone who has read it.
        clock = max(_clock(old), _clock(new), key=moment)
        old["at"] = new["at"]
        old.pop("clock", None)
        if is_ok and clock != old["at"]:
            old["clock"] = clock
        return "same"
    if new["by"] == w.AGENT and "q" in new and not _is_read(data, new["ask"]):
        was = list(old.get("replaced", []))
        if old["by"] == w.PAGE and not says_the_same:
            was.append(_in_words(old, is_ok))
        if was:
            new["replaced"] = was
    places[place] = new
    return "new"


def _clock(answer: Data) -> str:
    return answer.get("clock", answer["at"])


def _stays(old: Data, new: Data, is_ok: bool) -> bool:
    """Whether what is there is the later one.

    A Yes to an OK takes the place of anything else only if it is later beyond doubt: by the server's reckoning, which
    counts the time a request was under way as if the answer came later, and by the page's own clock too. Anything else
    takes the place of a Yes if it is later by either.
    """
    by_us = moment(new["at"]) - moment(old["at"])
    if not is_ok or (old.get("value") == w.YES) == (new.get("value") == w.YES) or old["by"] == new["by"] == w.AGENT:
        return by_us < timedelta()
    # What chat says has the server's time, and no clock of its own.
    by_page = moment(_clock(new)) - moment(_clock(old)) if new["by"] == w.PAGE else by_us
    if new.get("value") == w.YES:
        return min(by_us, by_page) <= timedelta()
    return max(by_us, by_page) < timedelta()


def _is_read(data: Data, name: str) -> bool:
    return "read" in _find(data, "asks", name)


def _in_words(answer: Data, is_ok: bool) -> str:
    """What the owner said on the page. A Yes to an OK is in plain words, so that nobody takes it for the OK."""
    said = answer.get("missed") or str(answer["value"])
    said = {w.SKIPPED: "Skipped", w.UNSURE: "Not sure", w.YES: "Yes", w.NO: "No"}.get(said, said)
    said += " (this no longer counts)" if is_ok and answer.get("value") == w.YES else ""
    return said + (f". Note: {answer['note']}" if "note" in answer else "")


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
    revision = _known_as(data, revision)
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
        answers.append(Answer(at=at, by=w.AGENT, ask=ask.id, revision=on, note=noticed))
    for one, outcome in zip(answers, record(data, answers, ok_in_chat=ok_in_chat), strict=True):
        if outcome.why:
            raise Refused(f"{one.q or 'noticed'}{f' {one.row}' if one.row else ''}: {outcome.why}")
        if outcome.older:
            raise Refused(f"{one.q}: a later answer from the page is there. See `delivery results`")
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
