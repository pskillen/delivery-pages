"""Every change the command can make. Each function edits the data and returns the line to report.

They refuse only what depends on how things stood before, such as finishing a stage that never started. Whether the
result is valid is for `rules` alone, which `store` runs on it before anything is written.
"""

from collections.abc import Sequence
from typing import Any

from . import words as w
from .guided import Tests, part_of
from .model import Ask, status_of
from .store import Refused, now

Data = dict[str, Any]


def new(slug: str, repo: str, title: str) -> Data:
    head = {"delivery": slug, "repo": repo, "title": title, "updated": now()}
    return head | {name: [] for name in ("phases", "steps", "asks", "docs", "updates")}


# --- Finding things ----------------------------------------------------------------------------------------------


def _find(data: Data, section: str, name: str) -> Data:
    items = data.get(section, [])
    for item in items:
        if item["id"] == name:
            return item
    known = ", ".join(i["id"] for i in items) or "none yet"
    raise Refused(f"there is no {section[:-1]} called {name}. Known: {known}")


def _remove(data: Data, section: str, name: str) -> None:
    data[section].remove(_find(data, section, name))


def _fields(**given: Any) -> Data:
    """A new item. `led_by` becomes `led-by`, `for_` becomes `for`, and None is left out."""
    return {k.rstrip("_").replace("_", "-"): v for k, v in given.items() if v is not None}


def _open(data: Data) -> None:
    if "finished" in data:
        raise Refused("this delivery is finished. Run `delivery reopen` before changing it")


def _set(item: Data, **fields: Any) -> None:
    """Sets the fields that were given. An empty text or list removes the field."""
    for name, value in fields.items():
        key = name.replace("_", "-")
        if value is None:
            continue
        if value == "" or value == []:
            item.pop(key, None)
        else:
            item[key] = value


def _touch(step: Data) -> None:
    step["changed"] = now()


# --- Phases ------------------------------------------------------------------------------------------------------


def phase_add(
    data: Data,
    name: str,
    title: str,
    led_by: str | None = None,
    milestone: str | None = None,
    before: str | None = None,
) -> str:
    _open(data)
    phases = data.setdefault("phases", [])
    place = phases.index(_find(data, "phases", before)) if before else len(phases)
    phases.insert(place, _fields(id=name, title=title, led_by=led_by, milestone=milestone))
    return f"phase {name} added"


def phase_edit(data: Data, name: str, **fields: str | None) -> str:
    _open(data)
    _set(_find(data, "phases", name), **fields)
    return f"phase {name} changed"


def phase_remove(data: Data, name: str) -> str:
    _open(data)
    _find(data, "phases", name)
    if steps := [s["id"] for s in data.get("steps", []) if s["phase"] == name]:
        raise Refused(f"phase {name} still has steps: {', '.join(steps)}. Move or remove them first")
    _remove(data, "phases", name)
    return f"phase {name} removed"


# --- Steps -------------------------------------------------------------------------------------------------------


def step_add(
    data: Data,
    name: str,
    title: str,
    phase: str,
    kind: str,
    after: list[str] | None = None,
    plan_stage: bool = True,
    external: str | None = None,
) -> str:
    _open(data)
    step = _fields(id=name, phase=phase, title=title, kind=kind, after=after or None)
    if external:
        step["external"] = external
    if kind == "build":
        step["stages"] = dict.fromkeys((["plan"] if plan_stage else []) + ["build", "check"], w.TODO)
    else:
        step["status"] = w.TODO
    data.setdefault("steps", []).append(step)
    return f"step {name} added to {phase}"


def step_edit(data: Data, name: str, **fields: Any) -> str:
    _open(data)
    _set(_find(data, "steps", name), **fields)
    return f"step {name} changed"


def step_remove(data: Data, name: str, everything: bool = False) -> str:
    _open(data)
    _find(data, "steps", name)
    if waiting := [s["id"] for s in data["steps"] if name in s.get("after", [])]:
        raise Refused(f"{', '.join(waiting)} wait on step {name}. Change their --after first")
    attached = {s: [i for i in data.get(s, []) if i["step"] == name] for s in ("asks", "docs")}
    names = [f"{section[:-1]} {i['id']}" for section, items in attached.items() for i in items]
    if names and not everything:
        raise Refused(f"step {name} has {', '.join(names)}. Add --all to remove them from the record too")
    gone = {ask["id"] for ask in attached["asks"]}
    if unread := [a.id for a in Tests(part_of(data)).unread() if isinstance(a, Ask) and a.id in gone]:
        raise Refused(f"nobody has read the results of {', '.join(unread)}. Run `delivery results --read` first")
    if any(a.get("ask") in gone and "q" not in a and "read" not in a for a in data.get("answers", [])):
        raise Refused(
            f"nobody has read what was noticed with {', '.join(sorted(gone))}. Run `delivery results --read` first"
        )
    for section, items in attached.items():
        for item in items:
            _remove(data, section, item["id"])
    if any(a.get("ask") in gone for a in data.get("answers", [])):
        data["answers"] = [a for a in data["answers"] if a.get("ask") not in gone]
    _remove(data, "steps", name)
    return f"step {name} removed" + (f", with {', '.join(names)}" if names else "")


def step_status(
    data: Data,
    name: str,
    status: str,
    by: str | None = None,
    outcome: str | None = None,
    agent: str | None = None,
    session: str | None = None,
) -> str:
    _open(data)
    step = _find(data, "steps", name)
    step["status"] = status
    if status != w.BLOCKED:
        step.pop("blocked-by", None)
    _set(step, blocked_by=by, outcome=outcome)
    if agent or session:
        _credit(step, agent, session, step["kind"])
    _touch(step)
    return f"step {name} is {status}"


def step_hold(data: Data, name: str, hold: str, by: str | None = None) -> str:
    _open(data)
    step = _find(data, "steps", name)
    if "stages" not in step:
        raise Refused(f"step {name} is a {step['kind']} step. Use `delivery step status {name} {hold}`")
    step["hold"] = hold
    if hold != w.BLOCKED:
        step.pop("blocked-by", None)
    _set(step, blocked_by=by)
    _touch(step)
    return f"step {name} is {hold}. Its stages are kept. `delivery step resume {name}` lifts the hold"


def step_resume(data: Data, name: str) -> str:
    _open(data)
    step = _find(data, "steps", name)
    if "hold" not in step:
        raise Refused(f"step {name} isn't on hold")
    del step["hold"]
    step.pop("blocked-by", None)
    _touch(step)
    return f"step {name} is off hold, and {status_of(step)}"


def pr_add(data: Data, name: str, url: str) -> str:
    _open(data)
    step = _find(data, "steps", name)
    step.setdefault("prs", []).append(url)
    return f"pull request added to {name}"


def pr_remove(data: Data, name: str, url: str) -> str:
    _open(data)
    step = _find(data, "steps", name)
    if url not in step.get("prs", []):
        raise Refused(f"step {name} has no pull request {url}")
    step["prs"].remove(url)
    if not step["prs"]:
        step.pop("prs", None)
    return f"pull request removed from {name}"


# --- Stages ------------------------------------------------------------------------------------------------------


def stage(
    data: Data,
    name: str,
    which: str,
    action: str,
    agent: str | None = None,
    session: str | None = None,
    outcome: str | None = None,
) -> str:
    _open(data)
    step = _find(data, "steps", name)
    if "stages" not in step:
        raise Refused(f"step {name} is a {step['kind']} step, without stages. Use `delivery step status {name} ...`")
    if "hold" in step:
        raise Refused(f"step {name} is {step['hold']}. Lift the hold first with `delivery step resume {name}`")
    if (which == "check") != (action in ("pass", "fail")) and action != "start":
        raise Refused(f"{which.title()} can't {action}. Check ends with pass or fail, the other stages with done")
    if action != "done" and not (agent and session):
        raise Refused(f"say who: add --agent <name> --session <id> to `delivery stage {name} {which} {action}`")

    if which == "check":
        _refuse_early_check(step)
    note = ""
    if action == "start":
        note = _start(data, step, which, session)
    else:
        _end(step, which, action)
    if agent or session:
        _credit(step, agent, session, which)
    if action in ("pass", "fail"):
        step.pop("failure", None)
    _set(step, **{"failure" if action == "fail" else "outcome": outcome})
    _touch(step)
    said = {"start": "started", "done": "done", "pass": "passed", "fail": "failed"}[action]
    return f"{name}: {which.title()} {said}. The step is {status_of(step)}{note}"


def _refuse_early_check(step: Data) -> None:
    stages, command = step["stages"], f"`delivery stage {step['id']}"
    if stages["build"] == w.TODO:
        raise Refused(f"there is nothing to check yet. Build comes first: {command} build start ...`")
    for which in ("build", "fix"):
        if stages.get(which) == w.ACTIVE:
            raise Refused(f"{which.title()} is still active. Run {command} {which} done` before the check")


def _start(data: Data, step: Data, which: str, session: str | None) -> str:
    stages, name = step["stages"], step["id"]
    state = stages.get(which)
    if state == w.ACTIVE:
        if any(r["session"] == session and which in r["did"] for r in step.get("runs", [])):
            raise Refused(f"{which.title()} is already active in session {session}")
        return ", now with a new session"

    if which == "fix":
        if stages["check"] not in (w.FAILED, w.DONE):
            raise Refused(f"Fix follows a check. Record its result first: `delivery stage {name} check fail ...`")
        step["rounds"] = step.get("rounds", 0) + 1
        stages["check"] = w.TODO
        stages["fix"] = w.ACTIVE
        if step["rounds"] >= w.WARN_FROM_ROUND:
            return (
                f". WARNING: this is fix round {step['rounds']}. Stop and ask the owner before going on: "
                f"the brief or the approach may be wrong, not just the code"
            )
        return f", fix round {step['rounds']}"

    if state is None:
        raise Refused(f"step {name} has no Plan stage. Start with `delivery stage {name} build start ...`")
    if state == w.DONE:
        hint = "" if which == "plan" else f". To change the work, use `delivery stage {name} fix start ...`"
        raise Refused(f"{which.title()} is already done{hint}")
    if which == "build":
        _finish_plan(data, step, session)
    stages[which] = w.ACTIVE
    return ""


def _finish_plan(data: Data, step: Data, session: str | None) -> None:
    """Whoever starts Build has finished planning. In a planner-led phase the plan must exist already."""
    if step["stages"].get("plan") == w.TODO:
        phase = _find(data, "phases", step["phase"])
        if phase.get("led-by") == "planner":
            raise Refused(f"phase {phase['id']} is planner-led, so record the plan before Build starts")
        step["stages"]["plan"] = w.DONE
        # `_credit` adds the name.
        step.setdefault("runs", []).append({"agent": "", "session": session, "did": ["plan"]})
    elif step["stages"].get("plan") == w.ACTIVE:
        step["stages"]["plan"] = w.DONE


def _end(step: Data, which: str, action: str) -> None:
    stages, name = step["stages"], step["id"]
    state = stages.get(which)
    can_end = (w.ACTIVE, w.TODO) if which == "check" else (w.ACTIVE,)
    if which == "check" and state == w.DONE:
        raise Refused(f"the check has already passed. To change the work, use `delivery stage {name} fix start ...`")
    if state not in can_end:
        raise Refused(
            f"{which.title()} is {state or 'not started'}. Run `delivery stage {name} {which} start ...` first"
        )
    stages[which] = w.FAILED if action == "fail" else w.DONE


def _credit(step: Data, agent: str | None, session: str | None, did: str) -> None:
    if not (agent and session):
        raise Refused("give --agent and --session together")
    runs = step.setdefault("runs", [])
    for run in runs:
        if run["session"] == session:
            if run["agent"] not in ("", agent):
                raise Refused(
                    f"session {session} is already recorded as {run['agent']}. "
                    f"Give --agent {run['agent']}, or {agent}'s own --session"
                )
            run["agent"] = agent
            if did not in run["did"]:
                run["did"].append(did)
            return
    runs.append({"agent": agent, "session": session, "did": [did]})


# --- Asks --------------------------------------------------------------------------------------------------------


def ask(
    data: Data,
    name: str,
    text: str,
    step: str | None = None,
    phase: str | None = None,
    title: str | None = None,
    after: list[str] | None = None,
    recommend: str | None = None,
    why: str | None = None,
    doc: str | None = None,
    **guided: Any,
) -> str:
    """`guided` holds the other fields of an ask with questions."""
    _open(data)
    if step is None:
        step = name
        if all(s["id"] != name for s in data.get("steps", [])):
            limit = w.LIMITS["step", "title"]
            if not title and len(text) > limit:
                raise Refused(f"the question is too long to name its step. Add --title, up to {limit} characters")
            step_add(data, name, title or text, phase or _only_phase(data), "owner", after)
        elif phase or title or after:
            raise Refused(f"step {name} exists, so leave out --phase, --title and --after, or edit the step")
    elif phase or title or after:
        raise Refused("--phase, --title and --after describe a new owner step, so they don't go with --step")
    owner = _find(data, "steps", step)
    made = _fields(id=name, step=step, text=text, recommend=recommend, why=why, doc=doc, state=w.OPEN, asked=now())
    data.setdefault("asks", []).append(made | _fields(**guided))
    if owner["kind"] == "owner":
        _turn_blue(owner)
    return f"ask {name} is open on step {step}"


def _turn_blue(owner: Data) -> None:
    owner["status"] = w.NEEDS_YOU
    owner.pop("blocked-by", None)
    _touch(owner)


def _only_phase(data: Data) -> str:
    phases = [p["id"] for p in data.get("phases", [])]
    active = {s["phase"] for s in data.get("steps", []) if status_of(s) == w.ACTIVE}
    for choice in (list(active), phases):
        if len(choice) == 1:
            return choice[0]
    raise Refused(f"say which phase the question belongs to with --phase. Known: {', '.join(phases) or 'none yet'}")


def answer(data: Data, name: str, text: str) -> str:
    return _close(data, name, w.ANSWERED, text)


def withdraw(data: Data, name: str) -> str:
    return _close(data, name, w.WITHDRAWN, None)


def _close(data: Data, name: str, state: str, text: str | None) -> str:
    _open(data)
    item = _find(data, "asks", name)
    if item["state"] != w.OPEN:
        raise Refused(f"ask {name} is already {item['state']}. Use a new ask for a new question")
    item["state"] = state
    if text is not None:
        item["answer"] = text
    item["closed"] = now()
    owner = _settle(data, item)
    return f"ask {name} {state}. Step {owner['id']} is {owner['status']}"


def _settle(data: Data, item: Data) -> Data:
    """The step of an ask that has just closed. It is no longer blue, unless it has another open ask."""
    owner = _find(data, "steps", item["step"])
    states = [a["state"] for a in data["asks"] if a["step"] == owner["id"]]
    if w.OPEN not in states:
        owner["status"] = w.DONE if w.ANSWERED in states else w.TODO
        _touch(owner)
    return owner


# --- Documents and updates ---------------------------------------------------------------------------------------


def doc_for(data: Data, path: str, name: str | None) -> Data | None:
    """The document that publishing `path` would change. It is recognised by its id, or else by its path."""
    return next((d for d in data.get("docs", []) if (d["id"] == name if name else d["path"] == path)), None)


def doc_publish(
    data: Data,
    path: str,
    content_hash: str,
    name: str | None = None,
    default_title: str | None = None,
    same_parts: bool = True,
    **fields: str | None,
) -> str:
    """`path` is from the record's folder. `same_parts` says whether its pictures are those of the last version."""
    _open(data)
    docs: Sequence[Data] = data.get("docs", [])
    doc = doc_for(data, path, name)
    if doc is None:
        if missing := [f"--{f}" for f in ("step", "kind") if not fields.get(f)]:
            raise Refused(f"{path} is new here, so add {' and '.join(missing)}")
        name = name or _slug(path)
        if any(d["id"] == name for d in docs):
            raise Refused(f"another document is already called {name}. Choose an id with --id")
        title = fields.get("title") or default_title or name
        if len(title) > w.LIMITS["doc", "title"] and not fields.get("title"):
            raise Refused(f"the heading of {path} is too long for a title. Give a short one with --title")
        doc = _fields(
            id=name,
            step=fields["step"],
            kind=fields["kind"],
            title=title,
            path=path,
            version=1,
            state=fields.get("state") or w.DRAFT,
            for_=fields.get("for"),
        )
        if doc["state"] == w.APPROVED:
            doc["approved"] = 1
        doc["hash"] = content_hash
        doc["published"] = now()
        data.setdefault("docs", []).append(doc)
        return f"doc {name} published, version 1"

    same = doc.get("hash") == content_hash and same_parts
    if not same:
        doc["version"] += 1
        doc["state"] = w.DRAFT
        doc["hash"] = content_hash
        doc["published"] = now()
    doc["path"] = path
    _set(doc, **{k: v for k, v in fields.items() if k != "state"})
    if state := fields.get("state"):
        _mark(doc, state)
    if same:
        return f"doc {doc['id']} is unchanged, still version {doc['version']}"
    approved = f". Version {doc['approved']} was approved" if doc.get("approved", 0) not in (0, doc["version"]) else ""
    return f"doc {doc['id']} published, version {doc['version']}{approved}"


def _slug(path: str) -> str:
    stem = path.rsplit("/", 1)[-1].rsplit(".", 1)[0].lower()
    return "-".join("".join(c if c.isascii() and c.isalnum() else " " for c in stem).split())


def doc_mark(data: Data, name: str, state: str) -> str:
    _open(data)
    doc = _find(data, "docs", name)
    _mark(doc, state)
    return f"doc {name} version {doc['version']} is {state}"


def _mark(doc: Data, state: str) -> None:
    doc["state"] = state
    if state == w.APPROVED:
        doc["approved"] = doc["version"]
    elif doc.get("approved") == doc["version"]:
        doc.pop("approved", None)


def doc_remove(data: Data, name: str) -> str:
    _open(data)
    _remove(data, "docs", name)
    return f"doc {name} removed from the record. The file and the copies of its versions are still there"


def log(data: Data, text: str) -> str:
    _open(data)
    data.setdefault("updates", []).append({"at": now(), "text": text})
    return "update added"


# --- Finishing ---------------------------------------------------------------------------------------------------


def finish(data: Data) -> str:
    _open(data)
    data["finished"] = now()
    parked = [s["id"] for s in data.get("steps", []) if status_of(s) == w.PARKED]
    return f"delivery {data['delivery']} is finished" + (f". Still parked: {', '.join(parked)}" if parked else "")


def reopen(data: Data) -> str:
    if "finished" not in data:
        raise Refused("this delivery isn't finished")
    data.pop("finished", None)
    return f"delivery {data['delivery']} is open again"
