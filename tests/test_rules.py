"""Each rule, broken by hand in an otherwise valid record. The command's own route to each is in test_command."""

import pytest

from delivery_pages import words as w
from delivery_pages.rules import problems


def only_problem(data):
    found = problems(data)
    assert len(found) == 1, found
    return found[0]


def step(data, name):
    return next(s for s in data["steps"] if s["id"] == name)


def test_the_example_is_valid(garden):
    assert problems(garden) == []


# --- The design's rules ------------------------------------------------------------------------------------------


@pytest.mark.parametrize("status", w.STATUSES)
def test_a_build_step_has_no_typed_status(garden, status):
    step(garden, "layout")["status"] = status
    assert any("worked out from its stages" in p for p in problems(garden))


def test_other_steps_need_a_status(garden):
    del step(garden, "survey")["status"]
    assert "step survey: `status` is missing" in only_problem(garden)


def test_a_check_needs_a_finished_build(garden):
    step(garden, "layout")["stages"] |= {"build": "active", "check": "done"}
    assert "Check comes after Build is done" in only_problem(garden)


def test_a_passed_check_needs_a_run(garden):
    step(garden, "layout")["stages"]["check"] = "done"
    del step(garden, "layout")["runs"][1]
    assert "Check is done but no run says who did it" in only_problem(garden)


@pytest.mark.parametrize("made", ["build", "fix"])
def test_the_checker_is_another_session(garden, made):
    step(garden, "layout")["runs"][0]["did"] = ["plan", "build"]
    step(garden, "layout")["runs"][1]["did"] = [made, "check"]
    assert f"session s2 can't both {made} and check" in only_problem(garden)


@pytest.mark.parametrize("check", ["active", "failed", "done"])
def test_an_active_fix_leaves_check_to_do(garden, check):
    layout = step(garden, "layout")
    layout["stages"] |= {"check": check, "fix": "active"}
    layout["rounds"] = 1
    layout["runs"][0]["did"].append("fix")
    assert "while Fix is active, Check must be todo" in only_problem(garden)
    layout["stages"]["check"] = "todo"
    assert problems(garden) == []


def test_needs_you_needs_an_open_ask(garden):
    garden["asks"] = []
    assert "needs-you is only for an owner step with an open ask" in only_problem(garden)


def test_an_open_ask_needs_a_needs_you_step(garden):
    step(garden, "pick")["status"] = "done"
    assert "ask herbs: it is open, so step pick must be needs-you" in only_problem(garden)


def test_only_an_owner_step_can_ask(garden):
    garden["asks"].append({"id": "why", "step": "layout", "text": "Why?", "state": "open"})
    assert "only an owner step can ask" in only_problem(garden)


def test_after_names_real_steps(garden):
    step(garden, "layout")["after"] = ["pick", "weeding"]
    assert "names weeding, which isn't a step. Known: layout, pick, survey" in only_problem(garden)


@pytest.mark.parametrize(
    ("waits", "loop"),
    [({"survey": ["survey"]}, "survey -> survey"), ({"survey": ["layout"]}, "survey -> layout -> pick -> survey")],
)
def test_steps_do_not_loop(garden, waits, loop):
    for name, after in waits.items():
        step(garden, name)["after"] = after
    assert loop in only_problem(garden)


def test_phases_do_not_loop(garden):
    garden["steps"].append(
        {"id": "taste", "phase": "design", "title": "Taste", "kind": "research", "status": "todo", "after": ["layout"]}
    )
    assert "phases wait on each other in a loop" in only_problem(garden)


def test_a_long_chain_is_no_loop(garden):
    garden["steps"] += [
        {"id": f"row-{n}", "phase": "beds", "title": "Row", "kind": "research", "status": "todo", "after": [before]}
        for n, before in enumerate(["layout", *(f"row-{n}" for n in range(1500))])
    ]
    assert problems(garden) == []


LIMITS = [  # As promised in docs/record.md, and written out so that a changed limit fails here.
    ("delivery", "title", 60),
    ("phase", "title", 48),
    ("phase", "milestone", 40),
    ("step", "title", 48),
    ("step", "outcome", 140),
    ("step", "failure", 140),
    ("step", "blocked-by", 100),
    ("run", "agent", 24),
    ("ask", "text", 140),
    ("ask", "recommend", 100),
    ("ask", "why", 200),
    ("ask", "answer", 200),
    ("ask", "setup", 300),
    ("question", "text", 200),
    ("question", "row", 24),
    ("question", "pick", 40),
    ("question", "expect", 60),
    ("question", "suggest", 60),
    ("question", "unit", 12),
    ("revision", "id", 40),
    ("revision", "title", 60),
    ("revision", "on", 40),
    ("revision", "look", 100),
    ("answer", "value", 200),
    ("answer", "note", 500),
    ("answer", "replaced", 720),
    ("doc", "title", 60),
    ("update", "text", 140),
]


def test_no_limit_is_untested():
    assert len(w.LIMITS) == len(LIMITS)


GUIDED = [limit for limit in LIMITS if limit[0] in ("question", "revision", "answer") or limit[1] == "setup"]


@pytest.mark.parametrize(("kind", "field", "limit"), GUIDED)
def test_every_limited_text_of_a_guided_ask(garden, kind, field, limit):
    kinds = {"unit": {"type": "number"}, "pick": {"pick": ["Red", "Green"]}, "row": {"rows": ["Front"]}}
    question = {"id": "q1", "text": "Lit?"} | kinds.get(field, {"type": "text"})
    garden["revisions"] = [{"id": "2.0", "title": "Lights", "on": "The shed", "look": "On the door"}]
    garden["asks"][0] |= {"questions": [question], "setup": "Switch it on", "revision": "2.0"}
    at = {"at": "2030-04-01T09:30:05Z", "by": "page"}
    garden["answers"] = []

    def put(length):
        text = "x" * length
        if field in ("pick", "row"):
            question[{"pick": "pick", "row": "rows"}[field]][0] = text
        elif (kind, field) == ("answer", "value"):
            garden["asks"][0]["questions"].append({"id": "q2", "text": "More?"})
            garden["answers"] = [{"ask": "herbs", "q": "q1", "revision": "2.0", "value": text} | at]
        elif (kind, field) == ("answer", "replaced"):
            garden["asks"][0]["questions"].append({"id": "q2", "text": "More?"})
            answer = {"ask": "herbs", "q": "q1", "revision": "2.0", "value": "Shed", "replaced": ["No", text]}
            garden["answers"] = [answer | at]
        elif kind == "answer":
            garden["answers"] = [{"revision": "2.0", "note": text} | at]
        else:
            {"ask": garden["asks"][0], "question": question, "revision": garden["revisions"][0]}[kind][field] = text
            if (kind, field) == ("revision", "id"):
                garden["asks"][0]["revision"] = text

    put(limit)
    assert problems(garden) == []
    garden["asks"][0]["questions"] = garden["asks"][0]["questions"][:1]
    put(limit + 1)
    assert f"`{field}` is {limit + 1} characters and the limit is {limit}" in only_problem(garden)


@pytest.mark.parametrize(("kind", "field", "limit"), [limit for limit in LIMITS if limit not in GUIDED])
def test_every_limited_text(garden, kind, field, limit):
    step(garden, "survey").update({"status": "blocked", "blocked-by": "Rain", "outcome": "Clay"})
    step(garden, "layout")["failure"] = "Shade"
    garden["asks"].append({"id": "old", "step": "pick", "text": "Old?", "state": "answered", "answer": "Yes"})
    item = {
        "delivery": garden,
        "phase": garden["phases"][1],
        "step": step(garden, "layout" if field == "failure" else "survey"),
        "run": step(garden, "layout")["runs"][0],
        "ask": garden["asks"][1],
        "doc": garden["docs"][0],
        "update": garden["updates"][0],
    }[kind]
    item[field] = "x" * limit
    assert problems(garden) == []
    item[field] = "x" * (limit + 1)
    assert f"`{field}` is {limit + 1} characters and the limit is {limit}" in only_problem(garden)


def test_blocked_says_what_it_waits_on(garden):
    step(garden, "survey")["status"] = "blocked"
    assert "must say what it waits on" in only_problem(garden)
    step(garden, "survey")["blocked-by"] = "Frozen ground"
    assert problems(garden) == []
    step(garden, "survey")["status"] = "active"
    assert "only a blocked step has `blocked-by`" in only_problem(garden)


# --- The rest ----------------------------------------------------------------------------------------------------


def change(data, path, value):
    """Sets a field given as "steps.0.kind", or removes it when `value` is None."""
    *way, last = [int(part) if part.isdigit() else part for part in path.split(".")]
    for part in way:
        data = data[part]
    if value is None:
        del data[last]
    else:
        data[last] = value


@pytest.mark.parametrize(
    ("path", "value", "says"),
    [
        ("title", None, "record: `title` is missing"),
        ("title", 2030, "must be text, not 2030. Put it in quotes"),
        ("title", "Two\nlines", "must be a single line"),
        ("title", " ", "is empty"),
        ("delivery", "Herb Garden", "can't be 'Herb Garden'"),
        ("colour", "green", "there is no field called `colour`"),
        ("steps.0.fase", "x", "Did you mean `phase`?"),
        ("steps", {}, "`steps` must be a list"),
        ("steps.0", "dig", "step number 1: must be a set of"),
        ("steps.0.kind", "dig", "Use one of: build, research, design, plan, owner, external"),
        ("steps.0.kind", ["build"], "Use one of: build"),
        ("steps.0.status", "waiting", "Use one of: todo, active, needs-you"),
        ("steps.1.after", "survey", "`after` must be a list"),
        ("steps.1.after", ["survey", "survey"], "names the same thing twice"),
        ("steps.2.stages", {"build": "todo"}, "needs both build and check"),
        ("steps.2.stages", None, "a build step needs `stages:"),
        ("steps.2.stages.dig", "todo", "has no stage called 'dig'"),
        ("steps.2.stages.fix", "todo", "can't have fix: todo"),
        ("steps.2.stages.plan", "todo", "Build can't start before Plan is done"),
        ("steps.2.rounds", 1, "Have both or neither"),
        ("steps.2.rounds", 0, "whole number from 1"),
        ("steps.2.runs.0.session", "s 1", "without spaces"),
        ("steps.2.runs.0.did", ["build", "research"], "a build step can't have done research"),
        ("steps.2.prs", ["#12"], "the whole address"),
        ("steps.2.prs", ["https://example.invalid/a>)[click](https://evil.invalid/x"], "the whole address"),
        ("steps.2.prs", ["https://example.invalid/pull/7)"], "the whole address"),
        ("steps.2.prs", ["https://a)b/pull/7"], "the whole address"),
        ("steps.2.prs", ["https://a]b/pull/7"], "the whole address"),
        ("steps.2.prs", ["https://example.invalid/a>b"], "the whole address"),
        ("steps.2.prs", ["https://example.invalid/a<b"], "the whole address"),
        ("steps.0.stages", {"build": "todo", "check": "todo"}, "only build steps have stages"),
        ("steps.0.failure", "Shade", "what the last check found, until one passes"),
        ("steps.0.external", "shed/roof", "only an external step has `external`"),
        ("steps.0.kind", "external", "say which delivery owns it"),
        ("steps.1.status", "active", "an owner step can't be active"),
        ("steps.1.runs", [{"agent": "A", "session": "s", "did": ["plan"]}], "no agent works on an owner step"),
        ("steps.0.phase", "digging", "there is no phase called digging. Known: beds, design"),
        ("steps.1.id", "survey", "this id is already used"),
        ("steps.0.changed", "yesterday", "2030-01-31T09:30Z"),
        ("steps.0.changed", "2030-02-31T09:30Z", "there is no such time"),
        ("updated", "0001-01-01T00:00+01:00", "to put in UTC"),
        ("updates.0.at", "9999-12-31T23:59-01:00", "to put in UTC"),
        ("asks.0.step", "dig", "there is no step called dig"),
        ("asks.0.doc", "seeds", "there is no doc called seeds"),
        ("asks.0.answer", "Mint", "have `state: answered` and an `answer` together"),
        ("docs.0.path", "/etc/passwd", "a path inside the record's folder"),
        ("docs.0.path", "../map.md", "a path inside the record's folder"),
        ("docs.0.approved", 3, "the latest version is 2"),
        ("docs.0.state", "approved", "the latest version is the approved one"),
        ("docs.0.approved", 2, "the latest version is the approved one"),
        ("docs.0.hash", "abc", "works it out"),
        ("finished", "2030-05-01T10:00Z", "a finished delivery can't have unfinished steps"),
    ],
)
def test_other_problems(garden, path, value, says):
    change(garden, path, value)
    assert any(says in p for p in problems(garden)), problems(garden)


@pytest.mark.parametrize("status", w.STATUSES)
def test_a_finished_delivery_has_only_settled_steps(garden, status):
    garden |= {"finished": "2030-05-01T10:00Z", "steps": garden["steps"][:1], "asks": [], "docs": []}
    step(garden, "survey")["status"] = status
    unfinished = any("can't have unfinished steps" in p for p in problems(garden))
    assert unfinished == (status not in ("done", "parked", "dropped"))


@pytest.mark.parametrize("hold", w.HOLDS)
def test_a_hold_goes_with_unfinished_stages(garden, hold):
    layout = step(garden, "layout")
    layout["hold"] = hold
    if hold == "blocked":
        assert "delivery step hold layout blocked --by" in only_problem(garden)
        layout["blocked-by"] = "Frozen ground"
    assert problems(garden) == []
    layout["stages"]["check"] = "done"
    assert "it is done and can't be on hold" in only_problem(garden)


def test_a_hold_is_never_done_and_only_for_builds(garden):
    step(garden, "layout")["hold"] = "done"
    assert "Use one of: blocked, parked, dropped" in only_problem(garden)
    del step(garden, "layout")["hold"]
    step(garden, "survey")["hold"] = "parked"
    assert "only build steps have a `hold`" in only_problem(garden)


@pytest.mark.parametrize(("hold", "settled"), [("dropped", True), ("parked", True), ("blocked", False)])
def test_a_parked_or_dropped_build_is_settled(garden, hold, settled):
    garden |= {"finished": "2030-05-01T10:00Z", "steps": garden["steps"][2:], "asks": []}
    step(garden, "layout").update({"after": [], "hold": hold} | ({"blocked-by": "Frost"} if hold == "blocked" else {}))
    assert any("can't have unfinished steps" in p for p in problems(garden)) != settled


def test_a_passed_step_has_no_failure(garden):
    step(garden, "layout")["failure"] = "Shade"
    assert problems(garden) == []
    step(garden, "layout")["stages"]["check"] = "done"
    assert "until one passes. Remove it" in only_problem(garden)


def test_two_runs_in_one_session(garden):
    step(garden, "layout")["runs"].append({"agent": "Opus", "session": "s1", "did": ["build"]})
    assert "session s1 has two runs" in only_problem(garden)


def test_a_fix_needs_a_finished_build(garden):
    layout = step(garden, "layout")
    layout["stages"] = {"plan": "done", "build": "active", "check": "todo", "fix": "active"}
    layout["rounds"] = 1
    layout["runs"][0]["did"].append("fix")
    assert "Fix comes after Build is done" in only_problem(garden)


@pytest.mark.parametrize("data", [None, [], "text", 3])
def test_not_a_record_at_all(data):
    assert "must be a set of" in only_problem(data)
