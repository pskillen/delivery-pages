"""Decides whether a whole record is valid, and says how to fix it when it isn't.

`problems` first checks the shape (known fields, right types). Only a well-shaped record is held against `RULES`, so a
rule can rely on the fields it reads. Each message names the item, what is wrong and what to do: the reader is an agent.
"""

import re
import unicodedata
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from difflib import get_close_matches
from pathlib import PurePosixPath
from typing import Any

from . import rules_guided
from . import words as w

Data = dict[str, Any]

ID = re.compile(r"[a-z0-9]+(-[a-z0-9]+)*")
REPO = re.compile(r"(?!\.+(/|$))[A-Za-z0-9._-]+")  # Not only dots, which in an address mean another folder.
SESSION = re.compile(r"[A-Za-z0-9._:/-]+")
EXTERNAL = re.compile(rf"{REPO.pattern}/{ID.pattern}")
# Nothing that could end a Markdown link early and start another.
URL = re.compile(r"""https?://[^\s<>()\[\]"'`\\/]+/[^\s<>()\[\]"'`\\]*""")
HASH = re.compile(r"sha256:[0-9a-f]{64}")
# What a device shows of itself, such as 0a1b2c3d or 2.1.0-rc.3.
REVISION = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+/-]*( [A-Za-z0-9._+/-]+)*")
SEAL = re.compile(r"[0-9a-f]{8}")
LARGEST_NUMBER = 1e12
TIME = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d(:\d\d)?(Z|[+-]\d\d:\d\d)?")


# --- Shape -------------------------------------------------------------------------------------------------------

Check = Callable[[Any], str | None]  # Says what is wrong with a value, or None.


def _text(value: Any) -> str | None:
    if not isinstance(value, str):
        return f"must be text, not {value!r}. Put it in quotes"
    if not value.strip():
        return "is empty. Give it a value or remove the field"
    if any(unicodedata.category(c) in ("Cc", "Cs", "Zl", "Zp") or c in "\ufeff\ufffe\uffff" for c in value):
        return "must be a single line of ordinary characters. Put the detail in a note and publish that"
    return None


def _match(pattern: re.Pattern[str], example: str) -> Check:
    def check(value: Any) -> str | None:
        if wrong := _text(value):
            return wrong
        return None if pattern.fullmatch(value) else f"can't be {value!r}. Write it like {example}"

    return check


def _one_of(choices: tuple[str, ...]) -> Check:
    def check(value: Any) -> str | None:
        return None if value in choices else f"can't be {value!r}. Use one of: {', '.join(choices)}"

    return check


def _count(value: Any) -> str | None:
    whole = isinstance(value, int) and not isinstance(value, bool) and value >= 1
    return None if whole else f"must be a whole number from 1, not {value!r}"


def _number(value: Any) -> str | None:
    if isinstance(value, bool) or not isinstance(value, int | float) or not abs(value) <= LARGEST_NUMBER:
        return f"must be a number, not {value!r}"
    return None


def _text_or_number(value: Any) -> str | None:
    return _text(value) if isinstance(value, str) or _number(value) else None


def _time(value: Any) -> str | None:
    wrong = _match(TIME, "2030-01-31T09:30Z")(value)
    if wrong:
        return wrong
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        return f"can't be {value!r}: there is no such time"
    try:
        moment.astimezone(UTC)
    except (ValueError, OverflowError, OSError):
        return f"can't be {value!r}: it is too near the first or last year there is to put in UTC"
    return None


def _path(value: Any) -> str | None:
    if wrong := _text(value):
        return wrong
    path = PurePosixPath(value)
    if path.is_absolute() or ".." in path.parts or "\\" in value:
        return f"can't be {value!r}. Give a path inside the record's folder, such as plans/01-beds.md"
    return None


def _list_of(check: Check) -> Check:
    def check_all(value: Any) -> str | None:
        if not isinstance(value, list):
            return "must be a list, such as [one, two]"
        for item in value:
            if wrong := check(item):
                return wrong
        if len({str(item) for item in value}) < len(value):
            return "names the same thing twice. Remove the repeat"
        return None

    return check_all


def _stages(value: Any) -> str | None:
    example = "{plan: todo, build: todo, check: todo}"
    if not isinstance(value, dict):
        return f"must look like {example}"
    for name, state in value.items():
        if name not in w.STAGES:
            return f"has no stage called {name!r}. Use: {', '.join(w.STAGES)}"
        if state not in w.STAGE_STATES[name]:
            return f"can't have {name}: {state}. Use one of: {', '.join(w.STAGE_STATES[name])}"
    if not {"build", "check"} <= value.keys():
        return f"needs both build and check, such as {example}"
    return None


_id = _match(ID, "new-page: small letters, digits and single hyphens")

# Fields of each kind of item: name -> check. Those in REQUIRED must be present.
FIELDS: dict[str, dict[str, Check]] = {
    "delivery": {
        "delivery": _id,
        "repo": _match(REPO, "garden-planner"),
        "title": _text,
        "updated": _time,
        "finished": _time,
    },
    "phase": {"id": _id, "title": _text, "led-by": _one_of(w.LEADS), "milestone": _text},
    "step": {
        "id": _id,
        "phase": _id,
        "title": _text,
        "kind": _one_of(w.STEP_KINDS),
        "after": _list_of(_id),
        "stages": _stages,
        "rounds": _count,
        "status": _one_of(w.STATUSES),
        "hold": _one_of(w.HOLDS),
        "blocked-by": _text,
        "external": _match(EXTERNAL, "other-repo/other-delivery"),
        "prs": _list_of(_match(URL, "https://github.com/example/garden/pull/12, the whole address")),
        "outcome": _text,
        "failure": _text,
        "changed": _time,
    },
    "run": {
        "agent": _text,
        "session": _match(SESSION, "a1b2-c3, without spaces"),
        "did": _list_of(_one_of(w.DID)),
    },
    "ask": {
        "id": _id,
        "step": _id,
        "text": _text,
        "recommend": _text,
        "why": _text,
        "doc": _id,
        "state": _one_of(w.ASK_STATES),
        "answer": _text,
        "asked": _time,
        "closed": _time,
        "setup": _text,
        "revision": _match(REVISION, "0a1b2c3d or 2.1.0"),
        "again": _list_of(_text),
        "read": _time,
    },
    "question": {
        "id": _id,
        "text": _text,
        "type": _one_of(w.QUESTION_TYPES),
        "rows": _list_of(_text),
        "pick": _list_of(_text),
        "expect": _text,
        "suggest": _text,
        "unit": _text,
        "min": _number,
        "max": _number,
        "seal": _match(SEAL, "3f9a12c4. The command and the page work it out"),
    },
    "revision": {
        "id": _match(REVISION, "0a1b2c3d or 2.1.0"),
        "title": _text,
        "on": _text,
        "look": _text,
        "added": _time,
        "by": _one_of((w.PAGE,)),
    },
    "answer": {
        "ask": _id,
        "q": _id,
        "row": _text,
        "revision": _match(REVISION, "0a1b2c3d or 2.1.0"),
        "value": _text_or_number,
        "missed": _one_of(w.MISSED),
        "note": _text,
        "at": _time,
        "by": _one_of(w.ANSWERED_BY),
        "read": _time,
        "replaced": _list_of(_text),
        "taps": _list_of(_match(SEAL, "3f9a12c4. The page works it out")),
        "clock": _time,
    },
    "doc": {
        "id": _id,
        "step": _id,
        "kind": _one_of(w.DOC_KINDS),
        "title": _text,
        "path": _path,
        "version": _count,
        "state": _one_of(w.DOC_STATES),
        "for": _one_of(w.READERS),
        "approved": _count,
        "hash": _match(HASH, "sha256: and 64 hex digits. `delivery doc publish` works it out"),
        "published": _time,
    },
    "update": {"at": _time, "text": _text},
}
REQUIRED = {
    "delivery": ("delivery", "repo", "title"),
    "phase": ("id", "title"),
    "step": ("id", "phase", "title", "kind"),
    "run": ("agent", "session", "did"),
    "ask": ("id", "step", "text", "state"),
    "doc": ("id", "step", "kind", "title", "path", "version", "state"),
    "update": ("at", "text"),
    "question": ("id", "text"),
    "revision": ("id",),
    "answer": ("at", "by"),
}
SECTIONS = {
    "phases": "phase",
    "steps": "step",
    "asks": "ask",
    "docs": "doc",
    "updates": "update",
    "revisions": "revision",
    "answers": "answer",
}
CHILDREN = {"delivery": SECTIONS, "step": {"runs": "run"}, "ask": {"questions": "question"}}


def _shape(kind: str, item: Any, where: str) -> Iterator[str]:
    if not isinstance(item, dict):
        yield f"{where}: must be a set of `field: value` lines, not {item!r}"
        return
    fields, children = FIELDS[kind], CHILDREN.get(kind, {})
    for name in REQUIRED[kind]:
        if name not in item:
            yield f"{where}: `{name}` is missing. Add it"
    for name, value in item.items():
        if name in children:
            if not isinstance(value, list):
                yield f"{where}: `{name}` must be a list. Use [] when there are none"
                continue
            for number, child in enumerate(value, 1):
                yield from _shape(children[name], child, _where(children[name], child, number, where))
        elif name not in fields:
            near = get_close_matches(str(name), [*fields, *children], 1)
            hint = f"Did you mean `{near[0]}`?" if near else f"Use: {', '.join([*fields, *children])}"
            yield f"{where}: there is no field called `{name}`. {hint}"
        elif wrong := fields[name](value):
            yield f"{where}: `{name}` {wrong}"


def _where(kind: str, item: Any, number: int, parent: str) -> str:
    if kind == "run":
        return f"{parent}, run {number}"
    name = item.get("id") if isinstance(item, dict) else None
    said = f"{kind} {name if isinstance(name, str) else f'number {number}'}"
    return f"{parent}, {said}" if kind == "question" else said


# --- Rules -------------------------------------------------------------------------------------------------------


def _items(data: Data, section: str) -> list[Data]:
    return data.get(section, [])


def _builds(data: Data) -> Iterator[Data]:
    """Build steps that have stages. `stages_only_on_builds` reports any that don't."""
    return (s for s in _items(data, "steps") if s["kind"] == "build" and "stages" in s)


def unique_ids(data: Data) -> Iterator[str]:
    for section in ("phases", "steps", "asks", "docs"):
        seen = set()
        for item in _items(data, section):
            if item["id"] in seen:
                yield f"{SECTIONS[section]} {item['id']}: this id is already used. Choose another"
            seen.add(item["id"])


def real_references(data: Data) -> Iterator[str]:
    ids = {section: {i["id"] for i in _items(data, section)} for section in ("phases", "steps", "docs")}
    for section, field, target in (
        ("steps", "phase", "phases"),
        ("asks", "step", "steps"),
        ("asks", "doc", "docs"),
        ("docs", "step", "steps"),
    ):
        for item in _items(data, section):
            if field in item and item[field] not in ids[target]:
                yield (
                    f"{SECTIONS[section]} {item['id']}: there is no {field} called {item[field]}. "
                    + _known(ids[target], field)
                )


def _known(ids: set[str], noun: str) -> str:
    return f"Known: {', '.join(sorted(ids))}" if ids else f"Add the {noun} first"


def status_comes_from_stages(data: Data) -> Iterator[str]:
    for step in _items(data, "steps"):
        if step["kind"] == "build" and "status" in step:
            yield (
                f"step {step['id']}: a build step's status is worked out from its stages, so it can't be set. "
                f"Use `delivery stage {step['id']} ...`, or `delivery step hold {step['id']} ...` to block, park or "
                f"drop it, and remove any `status` line written by hand"
            )
        elif step["kind"] != "build" and "status" not in step:
            yield f"step {step['id']}: `status` is missing. Use one of: {', '.join(w.STATUSES)}"


def stages_only_on_builds(data: Data) -> Iterator[str]:
    for step in _items(data, "steps"):
        if step["kind"] == "build" and "stages" not in step:
            yield f"step {step['id']}: a build step needs `stages: {{plan: todo, build: todo, check: todo}}`"
        elif step["kind"] != "build" and ("stages" in step or "rounds" in step):
            yield f"step {step['id']}: only build steps have stages. Remove `stages` and `rounds`"


def holds_are_for_unfinished_builds(data: Data) -> Iterator[str]:
    for step in _items(data, "steps"):
        if "hold" in step and step["kind"] != "build":
            yield f"step {step['id']}: only build steps have a `hold`. Set the `status` to {step['hold']} instead"
        elif "hold" in step and "stages" in step and step["stages"]["check"] == w.DONE:
            yield f"step {step['id']}: it has passed its check, so it is done and can't be on hold. Remove `hold`"


def stages_in_order(data: Data) -> Iterator[str]:
    for step in _builds(data):
        stages, name = step["stages"], step["id"]
        if stages["build"] != w.TODO and stages.get("plan", w.DONE) != w.DONE:
            yield f"step {name}: Build can't start before Plan is done. Run `delivery stage {name} plan done`"
        if ("fix" in stages) != ("rounds" in step):
            yield f"step {name}: `rounds` counts the fix rounds, so it goes with a `fix` stage. Have both or neither"


def finish_needs_a_check(data: Data) -> Iterator[str]:
    for step in _builds(data):
        stages, name = step["stages"], step["id"]
        if stages["check"] != w.TODO and stages["build"] != w.DONE:
            yield (f"step {name}: Check comes after Build is done. Set `build: done`, or `check: todo`")
        if "fix" in stages and stages["build"] != w.DONE:
            yield f"step {name}: Fix comes after Build is done. Set `build: done` or remove `fix`"


def a_pass_ends_the_failure(data: Data) -> Iterator[str]:
    for step in _items(data, "steps"):
        if "failure" in step and ("stages" not in step or step["stages"]["check"] == w.DONE):
            yield f"step {step['id']}: `failure` is what the last check found, until one passes. Remove it"


def stages_have_runs(data: Data) -> Iterator[str]:
    for step in _builds(data):
        did = {stage for run in step.get("runs", []) for stage in run["did"]}
        for stage, state in step["stages"].items():
            if state != w.TODO and stage not in did:
                yield (
                    f"step {step['id']}: {stage.title()} is {state} but no run says who did it. "
                    f"Add it to `runs`, such as {{agent: Opus, session: a1, did: [{stage}]}}"
                )


def runs_fit_the_step(data: Data) -> Iterator[str]:
    for step in _items(data, "steps"):
        kind, allowed = step["kind"], w.STAGES if step["kind"] == "build" else (step["kind"],)
        sessions = set()
        for run in step.get("runs", []):
            if kind in ("owner", "external"):
                yield f"step {step['id']}: no agent works on an {kind} step here, so it has no `runs`. Remove them"
                break
            if extra := [did for did in run["did"] if did not in allowed]:
                yield f"step {step['id']}: a run on a {kind} step can't have done {extra[0]}. Use: {', '.join(allowed)}"
            if run["session"] in sessions:
                yield f"step {step['id']}: session {run['session']} has two runs. Join their `did` lists"
            sessions.add(run["session"])


def checker_is_independent(data: Data) -> Iterator[str]:
    for step in _builds(data):
        for run in step.get("runs", []):
            made = [did for did in run["did"] if did in ("build", "fix")]
            if made and "check" in run["did"]:
                yield (
                    f"step {step['id']}: session {run['session']} can't both {made[0]} and check this step. "
                    f"Use a different session for one of them"
                )


def fix_is_checked_again(data: Data) -> Iterator[str]:
    for step in _builds(data):
        if step["stages"].get("fix") == w.ACTIVE and step["stages"]["check"] != w.TODO:
            yield f"step {step['id']}: while Fix is active, Check must be todo. Set `check: todo`, or `fix: done`"


def blue_means_an_open_ask(data: Data) -> Iterator[str]:
    steps = {s["id"]: s for s in _items(data, "steps")}
    asked = {a["step"] for a in _items(data, "asks") if a["state"] == w.OPEN}
    for name, step in steps.items():
        if step.get("status") == w.NEEDS_YOU and name not in asked:
            yield (
                f"step {name}: needs-you is only for an owner step with an open ask. "
                f'Use `delivery ask <id> "<question>" --step {name}`, or set another status'
            )
    for ask in _items(data, "asks"):
        step = steps.get(ask["step"])
        if ask["state"] != w.OPEN or step is None:
            continue
        if step["kind"] != "owner":
            yield (
                f"ask {ask['id']}: step {step['id']} is a {step['kind']} step, and only an owner step can ask. "
                f"Leave out --step to have one made, then make {step['id']} wait on it with --after"
            )
        elif step.get("status") != w.NEEDS_YOU:
            yield (
                f"ask {ask['id']}: it is open, so step {step['id']} must be needs-you. "
                f"Answer it with `delivery answer {ask['id']} ...` or use `delivery withdraw {ask['id']}`"
            )


def owner_steps_have_no_agent(data: Data) -> Iterator[str]:
    for step in _items(data, "steps"):
        if step["kind"] == "owner" and step.get("status") == w.ACTIVE:
            yield (
                f"step {step['id']}: active means an agent is working, so an owner step can't be active. "
                f'Ask for what you need with `delivery ask <id> "<question>" --step {step["id"]}`'
            )


def after_can_be_drawn(data: Data) -> Iterator[str]:
    steps = {s["id"]: s for s in _items(data, "steps")}
    for step in steps.values():
        for name in step.get("after", []):
            if name not in steps:
                yield f"step {step['id']}: `after` names {name}, which isn't a step. {_known(set(steps), 'step')}"
    waits = {name: [a for a in s.get("after", []) if a in steps] for name, s in steps.items()}
    if loop := _loop(waits):
        yield f"steps wait on each other in a loop: {' -> '.join(loop)}. Remove one of these from `after`"
        return
    phases: dict[str, list[str]] = {s["phase"]: [] for s in steps.values()}
    for name, step in steps.items():
        phases[step["phase"]] += [steps[a]["phase"] for a in waits[name] if steps[a]["phase"] != step["phase"]]
    if loop := _loop(phases):
        yield (
            f"phases wait on each other in a loop: {' -> '.join(loop)}. The diagram draws whole phases, "
            f"so move a step to another phase or change its `after`"
        )


def _loop(waits: dict[str, list[str]]) -> list[str] | None:
    """A path that ends where it began, or None. Written without recursion so a long chain can't overflow."""
    finished: set[str] = set()
    for start in waits:
        path, trail = [], [(start, iter(waits[start]))]
        if start in finished:
            continue
        path.append(start)
        while trail:
            name, rest = trail[-1]
            following = next((n for n in rest if n not in finished), None)
            if following is None:
                finished.add(name)
                path.pop()
                trail.pop()
            elif following in path:
                return [*path[path.index(following) :], following]
            else:
                path.append(following)
                trail.append((following, iter(waits[following])))
    return None


def texts_are_short(data: Data) -> Iterator[str]:
    items = [("delivery", data, "record")]
    for section, kind in SECTIONS.items():
        items += [(kind, i, _where(kind, i, n, "")) for n, i in enumerate(_items(data, section), 1)]
    for step in _items(data, "steps"):
        items += [("run", r, f"step {step['id']}, run {n}") for n, r in enumerate(step.get("runs", []), 1)]
    for ask in _items(data, "asks"):
        items += [("question", q, f"ask {ask['id']}, question {q['id']}") for q in ask.get("questions", [])]
        for q in ask.get("questions", []):
            each = [{"row": row} for row in q.get("rows", [])] + [{"pick": choice} for choice in q.get("pick", [])]
            items += [("question", one, f"ask {ask['id']}, question {q['id']}") for one in each]
    for answer in _items(data, "answers"):
        where = f"the answer to {answer.get('ask', '?')} {answer.get('q', '')}"
        items += [("answer", {"replaced": was}, where) for was in answer.get("replaced", [])]
    for (kind, field), limit in w.LIMITS.items():
        for item_kind, item, where in items:
            text = item.get(field, "")
            if item_kind == kind and isinstance(text, str) and len(text) > limit:
                yield (
                    f"{where}: `{field}` is {len(text)} characters and the limit is {limit}. "
                    f"Shorten it, and put the detail in a note"
                )


def blocked_says_why(data: Data) -> Iterator[str]:
    for step in _items(data, "steps"):
        blocked = w.BLOCKED in (step.get("status"), step.get("hold"))
        command = "hold" if step["kind"] == "build" else "status"
        if blocked and "blocked-by" not in step:
            yield (
                f"step {step['id']}: a blocked step must say what it waits on. "
                f'Use `delivery step {command} {step["id"]} blocked --by "..."`'
            )
        elif not blocked and "blocked-by" in step:
            yield f"step {step['id']}: only a blocked step has `blocked-by`. Remove it"


def external_names_its_delivery(data: Data) -> Iterator[str]:
    for step in _items(data, "steps"):
        if step["kind"] == "external" and "external" not in step:
            yield f"step {step['id']}: say which delivery owns it with --external <repo>/<delivery>"
        elif step["kind"] != "external" and "external" in step:
            yield f"step {step['id']}: only an external step has `external`. Remove it"


def answers_match_asks(data: Data) -> Iterator[str]:
    for ask in _items(data, "asks"):
        if (ask["state"] == w.ANSWERED) != ("answer" in ask):
            yield f"ask {ask['id']}: have `state: answered` and an `answer` together, or neither"


def approval_matches_version(data: Data) -> Iterator[str]:
    for doc in _items(data, "docs"):
        approved = doc.get("approved", 0)
        if approved > doc["version"]:
            yield f"doc {doc['id']}: `approved` is {approved} but the latest version is {doc['version']}"
        elif (doc["state"] == w.APPROVED) != (approved == doc["version"]):
            yield (
                f"doc {doc['id']}: `state: approved` means the latest version is the approved one. "
                f"Use `delivery doc mark {doc['id']} approved`"
            )


def finished_means_settled(data: Data) -> Iterator[str]:
    if "finished" not in data:
        return
    for step in _items(data, "steps"):
        if "stages" in step:
            settled = step["stages"]["check"] == w.DONE or step.get("hold") in w.SETTLED
        else:
            settled = step.get("status") in w.SETTLED
        if not settled:
            yield (
                f"step {step['id']}: a finished delivery can't have unfinished steps. Finish, park, drop or remove "
                f"it before `delivery finish`, or use `delivery reopen`"
            )


RULES: tuple[Callable[[Data], Iterator[str]], ...] = (
    unique_ids,
    real_references,
    status_comes_from_stages,
    stages_only_on_builds,
    holds_are_for_unfinished_builds,
    stages_in_order,
    finish_needs_a_check,
    a_pass_ends_the_failure,
    stages_have_runs,
    runs_fit_the_step,
    checker_is_independent,
    fix_is_checked_again,
    blue_means_an_open_ask,
    owner_steps_have_no_agent,
    after_can_be_drawn,
    texts_are_short,
    blocked_says_why,
    external_names_its_delivery,
    answers_match_asks,
    approval_matches_version,
    finished_means_settled,
    *rules_guided.RULES,
)


def answer_problem(answer: Any) -> str | None:
    """What is wrong with one answer by itself, whatever it answers."""
    if wrong := next(_shape("answer", answer, "answer"), None):
        return wrong.removeprefix("answer: ")
    for (kind, field), limit in w.LIMITS.items():
        name = "revision" if (kind, field) == ("revision", "id") else field if kind == "answer" else None
        if name and isinstance(text := answer.get(name), str) and len(text) > limit:
            return f"`{name}` is {len(text)} characters and the limit is {limit}"
    return None


def problems(data: Any) -> list[str]:
    """Everything wrong with a record, as plain data. Empty when it is valid."""
    return list(_shape("delivery", data, "record")) or [p for rule in RULES for p in rule(data)]
