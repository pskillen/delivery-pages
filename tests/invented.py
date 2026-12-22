"""Invented deliveries for trying the page on: one for each thing it must cope with, and any number of random ones."""

import random
from typing import Any

from delivery_pages import guided
from delivery_pages.model import Question

Data = dict[str, Any]


def step(name: str, phase: str, title: str, status: str = "todo", after: str = "", **more: Any) -> Data:
    """A step without stages. `after` is a list of ids with spaces between."""
    data = {"id": name, "phase": phase, "title": title, "kind": "research", "status": status}
    if after:
        data["after"] = after.split()
    if status == "blocked":
        data["blocked-by"] = "The ground is frozen"
    return data | more


def build(name: str, phase: str, title: str, stages: str = "todo todo todo", after: str = "", **more: Any) -> Data:
    """A build step. `stages` gives the states of plan, build, check and perhaps fix."""
    states = dict(zip(("plan", "build", "check", "fix"), stages.split(), strict=False))
    data: Data = {"id": name, "phase": phase, "title": title, "kind": "build", "stages": states}
    if after:
        data["after"] = after.split()
    made = [s for s in ("plan", "build", "fix") if states.get(s) in ("active", "done")]
    data["runs"] = [{"agent": "Opus", "session": f"{name}-a", "did": made}] if made else []
    if states["check"] != "todo" or states.get("fix"):
        data["runs"].append({"agent": "Sonnet", "session": f"{name}-b", "did": ["check"]})
    if "fix" in states:
        data["rounds"] = 1
    return data | more


def record(slug: str, title: str, phases: list[Data], steps: list[Data], **more: Any) -> Data:
    steps = [{k: v for k, v in s.items() if v != []} for s in steps]
    return {"delivery": slug, "repo": "allotment", "title": title, "phases": phases, "steps": steps} | more


def phase(name: str, title: str, milestone: str = "") -> Data:
    return {"id": name, "title": title} | ({"milestone": milestone} if milestone else {})


def owner(name: str, phase: str, title: str, after: str = "") -> tuple[Data, Data]:
    """An owner step and its open ask."""
    ask = {"id": name, "step": name, "text": f"{title}?", "state": "open", "recommend": "Peat-free, from the co-op"}
    return step(name, phase, title, "needs-you", after, kind="owner"), ask


def garden() -> Data:
    """An ordinary delivery half way through, for the picture in the README."""
    soil, ask = owner("soil", "beds", "Which soil should I order", "survey")
    ask |= {"text": "Which soil should I order?", "why": "The beds need two cubic metres by Friday."}
    return record(
        "herb-garden",
        "Plant a herb garden",
        [
            phase("design", "Design"),
            phase("beds", "Raised beds", "Beds planted"),
            phase("water", "Watering", "No more watering cans"),
            phase("signs", "Labels and signs"),
            phase("open", "Open day", "First visitors"),
        ],
        [
            step("survey", "design", "Survey the soil", "done", outcome="Heavy clay, so the beds must be raised."),
            step(
                "drawing", "design", "Draw the plan", "done", "survey", kind="design", outcome="Three beds, one path."
            ),
            build(
                "frames", "beds", "Bed frames", "done done done done", "drawing", outcome="Oak, joined without nails."
            ),
            soil | {"after": ["drawing"]},
            build(
                "layout", "beds", "Bed layout", "done done todo active", "frames", failure="One bed is in the shade."
            ),
            build("butts", "water", "Water butts and hoses", "done active todo", "drawing"),
            step("words", "signs", "Write the labels", "active", "drawing"),
            build("signs", "signs", "Cut the signs", after="words"),
            step("invite", "open", "Invite the street", after="layout butts signs"),
        ],
        asks=[ask],
        docs=[
            doc("plan", "drawing", "design", "Garden plan", "approved", approved=1),
            doc("beds", "layout", "plan", "Bed plan", "draft", version=2, approved=1, reader="agents"),
            doc("checks", "layout", "test-plan", "What to look at in the beds", "review"),
        ],
        updates=[
            {"at": "2030-04-01T08:10Z", "text": "The plan is drawn: three beds and one path."},
            {"at": "2030-04-02T09:30Z", "text": "The bed frames are in."},
            {"at": "2030-04-02T14:05Z", "text": "The check found one bed in the shade. It is being moved."},
            {"at": "2030-04-02T15:20Z", "text": "Digging has begun for the water butts."},
        ],
        updated="2030-04-02T15:20Z",
    )


def settled() -> Data:
    """The garden with nothing left to do, ready to be finished."""
    return record(
        "herb-garden",
        "Plant a herb garden",
        [phase("design", "Design"), phase("beds", "Raised beds", "Beds planted")],
        [
            step("drawing", "design", "Draw the plan", "done", kind="design", outcome="Three beds, one path."),
            build("layout", "beds", "Bed layout", "done done done", "drawing", outcome="All in the sun."),
        ],
        docs=[
            doc("plan", "drawing", "design", "Garden plan", "approved", approved=1),
            doc("beds", "layout", "plan", "Bed plan", "draft", version=2, approved=1, reader="agents"),
        ],
        updated="2030-04-02T15:20Z",
    )


def doc(name: str, at: str, kind: str, title: str, state: str, version: int = 1, **more: Any) -> Data:
    data = {"id": name, "step": at, "kind": kind, "title": title, "path": f"docs/{name}.md"}
    data |= {"version": version, "state": state} | more
    return data | ({"for": data.pop("reader")} if "reader" in data else {})


def statuses() -> Data:
    """Every status, every hold, every stage and what a check found."""
    ask_step, ask = owner("ask", "all", "Pick the herbs")
    return record(
        "every-status",
        "Every status there is",
        [
            phase("all", "Steps in every state", "All of them seen"),
            phase("held", "Builds on hold"),
            phase("one", "One step, blocked"),
        ],
        [
            *(
                step(s, "all", f"A step that is {s}", s)
                for s in ("todo", "active", "blocked", "done", "parked", "dropped")
            ),
            ask_step,
            build("planning", "all", "Being planned", "active todo todo"),
            build("building", "all", "Being built", "done active todo"),
            build("built", "all", "Waiting for a check", "done done todo"),
            build("checking", "all", "Being checked", "done done active"),
            build("found", "all", "Failed its check", "done done failed", failure="One bed is in the shade all day."),
            build("fixing", "all", "Being fixed", "done done todo active", failure="Two gates open the wrong way."),
            build("fixed", "all", "Fixed and passed", "done done done done"),
            build(
                "h1",
                "held",
                "A blocked build",
                "done active todo",
                hold="blocked",
                **{"blocked-by": "Timber, due on Friday"},
            ),
            build("h2", "held", "A parked build", "done active todo", hold="parked"),
            build("h3", "held", "A dropped build", "done active todo", hold="dropped"),
            build("lone", "one", "Alone", "done active todo", hold="blocked", **{"blocked-by": "x" * 100}),
        ],
        asks=[ask],
    )


def side_by_side() -> Data:
    """Phases that can run at the same time: open, folded and single."""
    names = ["beds", "water", "signs", "shed", "paths"]
    return record(
        "side-by-side",
        "Five things at once",
        [phase("start", "Start"), *(phase(n, f"The {n}", f"{n.title()} done") for n in names), phase("end", "End")],
        [
            step("go", "start", "Begin", "done"),
            build("beds-1", "beds", "Frames", "done active todo", "go"),
            build("beds-2", "beds", "Soil", after="go"),
            build("beds-3", "beds", "Planting", after="beds-1 beds-2"),
            build("water-1", "water", "Hoses", "done done active", "go"),
            step("signs-1", "signs", "Words", "done", "go"),
            step("signs-2", "signs", "Letters", "done", "signs-1"),
            step("shed-1", "shed", "Floor", after="go"),
            step("shed-2", "shed", "Roof", after="shed-1"),
            step("paths-1", "paths", "Gravel", after="go"),
            step("end-1", "end", "Tidy", after="beds-3 water-1 signs-2 shed-2 paths-1"),
        ],
    )


def skipping() -> Data:
    """Arrows that pass over rows, among phases and among steps."""
    return record(
        "skipping",
        "Arrows that skip",
        [
            phase("a", "Design"),
            phase("b", "Frames"),
            phase("c", "Soil", "Soil in"),
            phase("d", "Planting"),
            phase("m", "Music"),
            phase("e", "Party"),
        ],
        [
            step("a1", "a", "Sketch", "done"),
            step("a2", "a", "Guest list", "done"),
            step("b1", "b", "Cut", "active", "a1"),
            step("b2", "b", "Nail", "todo", "b1"),
            step("b3", "b", "Paint", "todo", "b2 b4"),
            step("b4", "b", "Buy paint", "active"),
            step("b5", "b", "Varnish", "todo", "b3 b6"),
            step("b6", "b", "Buy varnish", "active"),
            step("c1", "c", "Order", "active", "b2"),
            step("c2", "c", "Spread", "todo", "c1"),
            step("d1", "d", "Plant", "todo", "c2 x1"),
            step("m1", "m", "Find a band", "active"),
            step("m2", "m", "Book it", "todo", "m1"),
            step("e1", "e", "Invite", "todo", "a2 d1 m2"),
            step("x1", "b", "Seeds", "todo"),
            step("e2", "e", "Bake", "todo", "b5"),
        ],
    )


def many() -> Data:
    """Over thirty steps, one of which ten others wait on."""
    steps = [step("hub", "big", "The one they all wait on", "active")]
    steps += [step(f"n{i}", "big", f"Bed number {i}", ("done", "todo", "active")[i % 3], "hub") for i in range(10)]
    steps += [step(f"m{i}", "big", f"Row number {i}", "todo", f"n{i} n{(i * 3 + 1) % 10}") for i in range(10)]
    steps += [step("all", "big", "Everything together", "todo", " ".join(f"m{i}" for i in range(10)))]
    steps += [step(f"z{i}", "last", f"Tidy corner {i}", "todo", "all" if i < 2 else f"z{i - 2}") for i in range(12)]
    return record("many-steps", "Thirty-four steps", [phase("big", "A big phase"), phase("last", "A long tail")], steps)


def long_labels() -> Data:
    """Every text at its longest, with and without places to break it."""
    solid, words = "W" * 48, ("Extraordinarily complicated " * 3)[:47].strip()
    ask_step, ask = owner("q", "p", solid)
    ask |= {"text": "W" * 140, "why": "W" * 200, "recommend": "W" * 100}
    return record(
        "long-labels",
        "W" * 60,
        [phase("p", solid, "W" * 40), phase("r", words, "W" * 40), phase("s", words), phase("t", solid)],
        [
            ask_step,
            build("s1", "p", solid, "done done failed", failure="W" * 140),
            build("s2", "p", words, "done done todo active", failure=("many words " * 13)[:139].strip()),
            step("s3", "p", solid, "blocked", "s1 s2", **{"blocked-by": "W" * 100}),
            step("s4", "r", solid, "active", "s3"),
            step("s5", "r", words, "active", "s3", outcome="W" * 140),
            step("s6", "s", words, "active", "s3"),
            step("s7", "t", words, "todo", "s6 q"),
        ],
        asks=[ask],
        docs=[doc("d", "s1", "decision-log", "W" * 60, "review", version=12, approved=11)],
        updates=[{"at": "2030-04-01T08:10Z", "text": "W" * 140}],
    )


def nothing() -> Data:
    return record("nothing-yet", "Nothing in it yet", [], [])


def empty_phases() -> Data:
    phases = [phase("a", "First"), phase("b", "Not thought about yet", "Someday"), phase("c", "Second")]
    return record(
        "empty-phases",
        "Phases without steps",
        phases,
        [step("a1", "a", "Dig", "active"), step("c1", "c", "Sow", after="a1")],
    )


def tested() -> Data:
    """A guided ask with every type of question, half answered on its second revision, and one that is done."""
    lights, ask = owner("lights", "all", "Try the lights")
    questions = [
        {"id": "q1", "text": "Do the lights come on?", "rows": ["Front", "Back", "By the greenhouse"]},
        {"id": "q2", "text": "Does the gate stick?", "expect": "no"},
        {"id": "q3", "text": "How many lamps are lit?", "type": "number", "min": 0, "max": 60, "expect": "1 or more"},
        {"id": "q4", "text": "What colour is the porch?", "pick": ["Red", "Green"], "expect": "Red"},
        {"id": "q5", "text": "What does the label say?", "type": "text"},
        {"id": "q6", "text": "Merge PR 12 into main and deploy it to the test site?", "type": "ok"},
    ]
    for question in questions[:3]:
        question["seal"] = guided.seal(Question.of(question))
    ask |= {"text": "Try the new lights", "setup": "Wait until dark.", "revision": "2.1", "questions": questions}
    ask |= {"asked": "2030-04-02T09:00Z"}
    del ask["recommend"]

    def given(name: str, revision: str, at: str, **more: Any) -> Data:
        return {"ask": "lights", "q": name, "revision": revision, "at": f"2030-04-{at}:00Z", "by": "page"} | more

    return record(
        "guided-tests",
        "Lights along the path",
        [phase("all", "Lights")],
        [lights],
        asks=[ask],
        updated="2030-04-02T15:20Z",
        revisions=[
            {"id": "2.0", "title": "The first lamps", "on": "The shed", "added": "2030-04-01T08:00Z"},
            {
                "id": "2.1",
                "title": "Brighter lamps",
                "on": "The shed",
                "look": "On the door",
                "added": "2030-04-02T08:00Z",
            },
        ],
        answers=[
            given("q1", "2.0", "01T20:00", row="Front", value="no", note="Only a flicker"),
            given("q1", "2.1", "02T20:00", row="Front", value="yes"),
            given("q1", "2.1", "02T20:01", row="Back", value="no", note="After a minute " * 30 + "it went out"),
            given("q2", "2.1", "02T20:02", missed="unsure", by="agent"),
            given("q3", "2.1", "02T20:03", value=7),
            {"revision": "2.1", "note": "W" * 500, "at": "2030-04-02T20:04:00Z", "by": "page"},
        ],
    )


def trying() -> Data:
    """Guided asks for somebody to answer: each type of question on a revision, and an OK about none."""
    lights, lights_ask = owner("lights", "all", "Try the lights")
    merge, merge_ask = owner("merge", "all", "Merge the new lamps")
    del lights_ask["recommend"], merge_ask["recommend"]
    counted = {"id": "q3", "text": "How many lamps are lit?", "type": "number", "min": 0, "max": 60}
    counted |= {"expect": "1 or more"}
    counted["seal"] = guided.seal(Question.of(counted))
    questions = [
        {"id": "q1", "text": "Do the lights come on?", "rows": ["Front", "Back"]},
        {"id": "q2", "text": "Does the gate stick?", "expect": "no"},
        counted,
        {"id": "q4", "text": "What colour is the porch?", "pick": ["Red", "Green"], "expect": "Red"},
        {"id": "q5", "text": "What does the label say?", "type": "text"},
        {"id": "q6", "text": "How far off is the timer?", "type": "number", "min": -30, "max": 30, "unit": "min"},
    ]
    lights_ask |= {"text": "Try the new lights", "setup": "Wait until dark.", "revision": "2.1", "questions": questions}
    request = {"id": "q1", "text": "Merge PR 12 into main and deploy it to the test site?", "type": "ok"}
    merge_ask |= {"why": "The lamps are ready.", "questions": [request]}
    old = {"ask": "lights", "q": "q3", "revision": "2.0", "value": 0, "note": "All dark", "by": "agent"}
    return record(
        "path-lights",
        "Lights along the path",
        [phase("all", "Lights")],
        [lights, merge],
        asks=[lights_ask, merge_ask],
        updated="2025-04-02T15:20Z",
        revisions=[
            {"id": "2.0", "title": "The first lamps", "on": "the shed", "added": "2025-04-01T08:00Z"},
            {
                "id": "2.1",
                "title": "Brighter lamps",
                "on": "the shed",
                "look": "On the inside of the door",
                "added": "2025-04-02T08:00Z",
            },
        ],
        answers=[old | {"at": "2025-04-01T20:00:00Z"}],
    )


ALL = (garden, statuses, side_by_side, skipping, many, long_labels, nothing, empty_phases, tested)


def random_record(seed: int) -> Data:
    """A valid record of any shape: phases and steps wait only on earlier ones, in any pattern."""
    r = random.Random(seed)
    phases = [phase(f"p{n}", _words(r, 48), _words(r, 40) if r.random() < 0.4 else "") for n in range(r.randint(1, 7))]
    dense = r.choice((0.5, 1.2, 2.5))
    steps: list[Data] = []
    for at in phases:
        for _ in range(r.choice((0, 1, 1, 2, 3, 5, 8, 13))):
            inside = [s["id"] for s in steps if s["phase"] == at["id"]]
            outside = [s["id"] for s in steps if s["phase"] != at["id"]]
            after = set(r.sample(inside, min(len(inside), int(r.expovariate(1 / dense)))))
            after |= set(r.sample(outside, min(len(outside), int(r.random() * 1.7))))
            name, waits, title = f"s{len(steps)}", " ".join(sorted(after)), _words(r, 48)
            if r.random() < 0.5:
                stages = r.choice(
                    (
                        "todo todo todo",
                        "done active todo",
                        "done done failed",
                        "done done todo active",
                        "done done done",
                    )
                )
                steps.append(build(name, at["id"], title, stages, waits))
                if "failed" in stages or "todo active" in stages:
                    steps[-1]["failure"] = _words(r, 140)
            else:
                steps.append(
                    step(
                        name,
                        at["id"],
                        title,
                        r.choice(("todo", "todo", "active", "done", "done", "blocked", "parked", "dropped")),
                        waits,
                    )
                )
    r.shuffle(steps)
    return record(f"random-{seed}", _words(r, 60), phases, steps)


def _words(r: random.Random, most: int) -> str:
    text = " ".join("m" * r.choice((2, 3, 4, 5, 7, 9, 14)) for _ in range(r.randint(1, 6)))
    return text[: r.randint(3, most)].strip()
