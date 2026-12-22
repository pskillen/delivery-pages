"""What the record means once read, and how it is shown."""

import pytest

from delivery_pages import show
from delivery_pages.model import Delivery, status_from_stages


@pytest.mark.parametrize(
    ("stages", "status"),
    [
        ({"plan": "todo", "build": "todo", "check": "todo"}, "todo"),
        ({"plan": "active", "build": "todo", "check": "todo"}, "active"),
        ({"plan": "done", "build": "todo", "check": "todo"}, "active"),
        ({"build": "done", "check": "todo"}, "active"),
        ({"build": "done", "check": "failed"}, "active"),
        ({"build": "done", "check": "todo", "fix": "done"}, "active"),
        ({"build": "done", "check": "done", "fix": "done"}, "done"),
    ],
)
def test_status_from_stages(stages, status):
    assert status_from_stages(stages) == status


def test_now_next_and_phases(garden):
    garden["steps"] += [
        {"id": "sow", "phase": "beds", "title": "Sow", "kind": "research", "status": "todo", "after": ["layout"]},
        {"id": "eat", "phase": "beds", "title": "Eat", "kind": "research", "status": "todo", "after": ["sow"]},
    ]
    d = Delivery.load(garden)
    assert [s.id for s in d.now] == ["layout"]
    assert [s.id for s in d.next] == ["sow"], "eat comes later"
    assert [d.phase_status(p) for p in d.phases] == ["needs-you", "active"]


@pytest.mark.parametrize(
    ("statuses", "phase"),
    [
        ([], "todo"),
        (["done", "todo"], "todo"),
        (["done", "dropped"], "done"),
        (["dropped", "dropped"], "dropped"),
        (["parked", "dropped"], "parked"),
        (["active", "blocked"], "blocked"),
    ],
)
def test_phase_status(garden, statuses, phase):
    garden["asks"] = garden["docs"] = []
    garden["steps"] = [
        {"id": f"s{n}", "phase": "beds", "title": "S", "kind": "research", "status": s} for n, s in enumerate(statuses)
    ]
    d = Delivery.load(garden)
    assert d.phase_status(d.phases[1]) == phase


def test_text(garden):
    garden["phases"].insert(0, {"id": "idea", "title": "Idea"})
    garden["steps"].insert(
        0, {"id": "think", "phase": "idea", "title": "Think", "kind": "research", "status": "done", "outcome": "Yes"}
    )
    garden["steps"][3]["stages"] = {"plan": "done", "build": "active", "check": "todo"}
    lines = show.text(Delivery.load(garden)).splitlines()
    assert lines[1:3] == ["NEEDS YOU herbs: Which herbs?", "NOW layout: Bed layout [Build active, Opus]"]
    assert "phase idea: Idea [done, 1/1 done]" in lines
    assert not any("think" in line for line in lines), "finished phases fold"
    assert "    outcome: Yes" in show.text(Delivery.load(garden), everything=True).splitlines()


def test_markdown(garden):
    garden["asks"][0] |= {"recommend": "Mint", "why": "It spreads", "doc": "map"}
    garden["steps"][2] |= {"prs": ["https://github.com/example/allotment/pull/12"], "outcome": "Two <b>beds</b>"}
    garden["asks"].append({"id": "pots", "step": "pick", "text": "Pots?", "state": "answered", "answer": "No"})
    garden["updates"] = [{"at": f"2030-04-{n:02}T09:30Z", "text": f"Day {n}"} for n in range(1, 13)]
    page = show.markdown(Delivery.load(garden))
    for line in (
        "# Plant a herb garden",
        "1. **Which herbs?**",
        "   - Recommended: Mint",
        "   - Read: [Bed map](<plans/map.md>)",
        "- **Now:** Bed layout (Check failed)",
        "### 🔵 Design",
        "  - Pots? **No**",
        "Milestone: Beds planted",
        "  - Two \\<b\\>beds\\</b\\>",
        "  - [PR 12](<https://github.com/example/allotment/pull/12>)",
        "- [Bed map](<plans/map.md>): plan, version 2, draft, version 1 was approved",
        "- 2030-04-12 09:30 UTC: Day 12",
        "- and 2 older",
    ):
        assert line in page.splitlines(), line
    assert "|" not in page, "no tables: they scroll sideways on a phone"


def test_markdown_does_not_repeat_a_question(garden):
    garden["asks"][0] |= {"text": "Pick the herbs", "state": "answered", "answer": "Mint"}
    garden["steps"][1]["status"] = "done"
    page = show.markdown(Delivery.load(garden))
    assert "- ✅ Pick the herbs\n  - **Mint**\n" in page


def test_markdown_to_a_file(record, delivery):
    delivery.ok("show", "--markdown", "--output", "PROGRESS.md")
    assert (record.parent / "PROGRESS.md").read_text().startswith("# Plant a herb garden\n")
    assert "goes with --markdown" in delivery.refused("show", "--output", "x")
