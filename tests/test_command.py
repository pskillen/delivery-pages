"""The command from the outside: what it prints, what it writes and what it refuses."""

import re
import subprocess
import sys
import time
from pathlib import Path

import pytest

from delivery_pages import store

BUILDER = ("--agent", "Opus", "--session", "s1")
CHECKER = ("--agent", "Sonnet", "--session", "s2")
ROOT = Path(__file__).parent.parent


def step(record, name="layout"):
    return store.read(record).step(name)


@pytest.fixture
def built(record, delivery):
    delivery.ok("stage", "layout", "build", "start", *BUILDER)
    delivery.ok("stage", "layout", "build", "done")
    return record


@pytest.fixture
def failed(built, delivery):
    delivery.ok("stage", "layout", "check", "fail", *CHECKER)
    return built


# --- The design's rules, by way of the command -------------------------------------------------------------------


def test_status_follows_the_stages(record, delivery):
    seen = [step(record).status]
    for stage, action, who in (
        ("plan", "start", BUILDER),
        ("plan", "done", ()),
        ("build", "start", BUILDER),
        ("build", "done", ()),
        ("check", "start", CHECKER),
        ("check", "pass", CHECKER),
    ):
        delivery.ok("stage", "layout", stage, action, *who)
        seen.append(step(record).status)
    assert seen == ["todo", "active", "active", "active", "active", "active", "done"]


def test_a_build_status_cannot_be_typed(built, delivery):
    before = built.read_bytes()
    assert "worked out from its stages" in delivery.refused("step", "status", "layout", "done")
    assert built.read_bytes() == before


def test_a_check_cannot_pass_before_the_build_is_done(record, delivery):
    for action in ("start", "pass", "fail"):
        assert "layout build start" in delivery.refused("stage", "layout", "check", action, *CHECKER)
    delivery.ok("stage", "layout", "build", "start", *BUILDER)
    for action in ("start", "pass", "fail"):
        assert "layout build done" in delivery.refused("stage", "layout", "check", action, *CHECKER)


def test_a_check_waits_for_the_fix(failed, delivery):
    delivery.ok("stage", "layout", "fix", "start", *BUILDER)
    for action in ("start", "pass", "fail"):
        assert "Run `delivery stage layout fix done`" in delivery.refused("stage", "layout", "check", action, *CHECKER)


def test_the_builder_cannot_check(built, delivery):
    for action in ("start", "pass"):
        assert "can't both build and check" in delivery.refused("stage", "layout", "check", action, *BUILDER)
    delivery.ok("stage", "layout", "check", "pass", *CHECKER)


def test_the_checker_cannot_fix(failed, delivery):
    assert "can't both fix and check" in delivery.refused("stage", "layout", "fix", "start", *CHECKER)


def test_a_fix_is_checked_again_and_the_third_round_warns(failed, delivery):
    said = []
    for number in (1, 2, 3):
        said.append(delivery.ok("stage", "layout", "fix", "start", *BUILDER))
        assert step(failed).stages["check"] == "todo"
        assert step(failed).rounds == number
        delivery.ok("stage", "layout", "fix", "done")
        assert step(failed).status == "active"
        delivery.ok("stage", "layout", "check", "fail", *CHECKER)
    assert ["Stop and ask the owner" in line for line in said] == [False, False, True]


def test_a_failure_is_kept_until_a_check_passes(built, delivery):
    delivery.ok("stage", "layout", "check", "fail", *CHECKER, "--outcome", "Beds in the shade")
    delivery.ok("stage", "layout", "fix", "start", *BUILDER)
    delivery.ok("stage", "layout", "fix", "done")
    assert (step(built).failure, step(built).outcome) == ("Beds in the shade", None)
    assert "failed check: Beds in the shade" in delivery.ok("show", "--all")
    assert "The check found: Beds in the shade" in delivery.ok("show", "--markdown")
    delivery.ok("stage", "layout", "check", "fail", *CHECKER)
    assert step(built).failure is None, "a second failure says nothing about the first"
    delivery.ok("stage", "layout", "check", "start", *CHECKER)
    delivery.ok("stage", "layout", "check", "fail", *CHECKER, "--outcome", "Still in the shade")
    delivery.ok("stage", "layout", "check", "start", *CHECKER)
    delivery.ok("stage", "layout", "check", "pass", *CHECKER)
    assert (step(built).failure, step(built).outcome) == (None, None)
    assert "shade" not in delivery.ok("show", "--all") + delivery.ok("show", "--markdown")


def test_a_passed_step_can_be_reopened_by_a_fix(built, delivery):
    delivery.ok("stage", "layout", "check", "pass", *CHECKER)
    delivery.ok("stage", "layout", "fix", "start", *BUILDER)
    assert (step(built).status, step(built).stage) == ("active", ("fix", "active"))


def test_asking_and_answering_move_the_owner_step(record, delivery):
    delivery.ok("ask", "soil", "Which soil?", "--recommend", "Peat-free", "--phase", "beds")
    delivery.ok("ask", "depth", "How deep?", "--step", "soil")
    assert step(record, "soil").status == "needs-you"
    assert "it is open" in delivery.refused("step", "status", "soil", "done")
    delivery.ok("answer", "soil", "Peat-free")
    assert step(record, "soil").status == "needs-you"
    delivery.ok("answer", "depth", "30 cm")
    assert step(record, "soil").status == "done"
    assert "already answered" in delivery.refused("answer", "depth", "40 cm")


def test_needs_you_cannot_be_typed(record, delivery):
    delivery.ok("step", "add", "taste", "Taste", "--phase", "beds", "--kind", "owner")
    assert "with an open ask" in delivery.refused("step", "status", "taste", "needs-you")


def test_a_withdrawn_ask_leaves_nothing_blue(record, delivery):
    delivery.ok("ask", "soil", "Which soil?")
    delivery.ok("withdraw", "soil")
    assert step(record, "soil").status == "todo"


def test_after_is_checked(record, delivery):
    assert "isn't a step" in delivery.refused("step", "edit", "layout", "--after", "dig")
    delivery.ok("step", "add", "dig", "Dig", "--phase", "beds", "--kind", "research", "--after", "layout")
    assert "in a loop" in delivery.refused("step", "edit", "layout", "--after", "dig")


def test_long_texts_are_refused(record, delivery):
    before = record.read_bytes()
    assert "the limit is 140" in delivery.refused("log", "x" * 141)
    assert "the limit is 48" in delivery.refused("step", "edit", "layout", "--title", "x" * 49)
    assert "Add --title" in delivery.refused("ask", "soil", "Which soil? " * 5)
    assert record.read_bytes() == before


def test_blocked_needs_a_reason_and_forgets_it(record, delivery):
    delivery.ok("step", "add", "dig", "Dig", "--phase", "beds", "--kind", "research")
    assert "what it waits on" in delivery.refused("step", "status", "dig", "blocked")
    delivery.ok("step", "status", "dig", "blocked", "--by", "Frozen ground")
    delivery.ok("step", "status", "dig", "active", *BUILDER)
    assert (step(record, "dig").blocked_by, step(record, "dig").runs[0].did) == (None, ("research",))


# --- Holds -------------------------------------------------------------------------------------------------------


def test_a_hold_hides_the_stages_and_keeps_them(failed, delivery):
    before = step(failed)
    assert "must say what it waits on" in delivery.refused("step", "hold", "layout", "blocked")
    for hold in ("parked", "blocked", "dropped"):
        delivery.ok("step", "hold", "layout", hold, *(("--by", "Frozen ground") if hold == "blocked" else ()))
        held = step(failed)
        assert (held.status, held.stages, held.rounds, held.runs) == (hold, before.stages, 0, before.runs)
        assert held.blocked_by == ("Frozen ground" if hold == "blocked" else None)
    assert delivery.ok("step", "resume", "layout") == "step layout is off hold, and active"
    assert (step(failed).status, step(failed).stages, step(failed).hold) == ("active", before.stages, None)
    assert "isn't on hold" in delivery.refused("step", "resume", "layout")
    delivery.ok("step", "hold", "layout", "blocked", "--by", "Frost")
    delivery.ok("step", "resume", "layout")
    assert step(failed).blocked_by is None


@pytest.mark.parametrize("hold", ["parked", "dropped", "blocked"])
def test_no_stage_moves_during_a_hold(built, delivery, hold):
    delivery.ok("step", "hold", "layout", hold, *(("--by", "Frost") if hold == "blocked" else ()))
    before = built.read_bytes()
    for args in (("check", "start", *CHECKER), ("check", "pass", *CHECKER), ("fix", "start", *BUILDER)):
        assert "`delivery step resume layout`" in delivery.refused("stage", "layout", *args)
    assert built.read_bytes() == before


def test_a_hold_cannot_finish_a_step_or_cover_a_finished_one(built, delivery):
    with pytest.raises(SystemExit):
        delivery.ok("step", "hold", "layout", "done")
    delivery.ok("stage", "layout", "check", "pass", *CHECKER)
    assert "can't be on hold" in delivery.refused("step", "hold", "layout", "parked")


def test_finishing_with_a_held_step(built, delivery):
    delivery.ok("step", "add", "sow", "Sow", "--phase", "beds", "--kind", "research")
    delivery.ok("step", "hold", "layout", "blocked", "--by", "Frost")
    delivery.ok("step", "status", "sow", "blocked", "--by", "Frost")
    said = delivery.refused("finish")
    assert "step layout: a finished delivery can't have" in said
    assert "step sow: a finished delivery can't have" in said
    delivery.ok("step", "hold", "layout", "parked")
    delivery.ok("step", "status", "sow", "parked")
    assert delivery.ok("finish") == "delivery herb-garden is finished. Still parked: layout, sow"
    assert step(built).status == "parked"
    assert "Bed layout (parked, stopped at Check)" in delivery.ok("show", "--markdown")
    delivery.ok("reopen")
    delivery.ok("step", "hold", "layout", "dropped")
    delivery.ok("step", "status", "sow", "dropped")
    assert delivery.ok("finish") == "delivery herb-garden is finished"


@pytest.mark.parametrize("kind", ["build", "research"])
def test_what_waits_on_a_held_step_comes_next_only_if_it_is_dropped(record, delivery, kind):
    """The same for a build step on hold as for any other step with that status."""
    delivery.ok("step", "add", "dig", "Dig", "--phase", "beds", "--kind", kind)
    delivery.ok("step", "add", "sow", "Sow", "--phase", "beds", "--kind", "research", "--after", "dig")
    set_to = "hold" if kind == "build" else "status"
    delivery.ok("step", set_to, "dig", "parked")
    assert "NEXT sow" not in delivery.ok("show")
    delivery.ok("step", set_to, "dig", "blocked", "--by", "Frost")
    assert "NEXT sow" in delivery.ok("show")
    delivery.ok("step", set_to, "dig", "dropped")
    assert "NEXT sow" in delivery.ok("show")


def test_holds_are_for_builds(record, delivery):
    delivery.ok("step", "add", "dig", "Dig", "--phase", "beds", "--kind", "research")
    assert "`delivery step status dig parked`" in delivery.refused("step", "hold", "dig", "parked")
    assert "`delivery step hold layout" in delivery.refused("step", "status", "layout", "parked")


def test_a_hold_shows(built, delivery):
    delivery.ok("step", "hold", "layout", "blocked", "--by", "Frozen ground")
    assert "[blocked, blocked by Frozen ground, stopped at Check]" in delivery.ok("show")
    assert "- 🔴 Bed layout (blocked by Frozen ground, stopped at Check)" in delivery.ok("show", "--markdown")
    delivery.ok("step", "hold", "layout", "dropped")
    said = delivery.ok("show", "--all")
    assert "NOW" not in said
    assert "phase beds: Raised beds [dropped" in said
    assert "stages: plan done, build done, check todo" in said
    assert "- ✖️ Bed layout (dropped, stopped at Check)" in delivery.ok("show", "--markdown")


# --- Stages ------------------------------------------------------------------------------------------------------


def test_starting_build_credits_the_builder_with_the_plan(record, delivery):
    delivery.ok("stage", "layout", "build", "start", *BUILDER)
    assert [(r.agent, r.session, r.did) for r in step(record).runs] == [("Opus", "s1", ("plan", "build"))]


def test_a_planner_led_phase_needs_a_recorded_plan(record, delivery):
    delivery.ok("phase", "edit", "beds", "--led-by", "planner")
    assert "planner-led" in delivery.refused("stage", "layout", "build", "start", *BUILDER)
    delivery.ok("stage", "layout", "plan", "start", "--agent", "Opus", "--session", "p1")
    delivery.ok("stage", "layout", "build", "start", *BUILDER)
    assert step(record).stages == {"plan": "done", "build": "active", "check": "todo"}


def test_a_new_session_can_take_over(record, delivery):
    delivery.ok("stage", "layout", "build", "start", *BUILDER)
    assert "already active" in delivery.refused("stage", "layout", "build", "start", *BUILDER)
    delivery.ok("stage", "layout", "build", "start", "--agent", "Opus", "--session", "s9")
    assert [r.session for r in step(record).runs] == ["s1", "s9"]


@pytest.mark.parametrize(
    ("args", "says"),
    [
        (("plan", "done"), "Plan is todo"),
        (("fix", "done"), "Fix is not started"),
        (("fix", "start", *BUILDER), "Record its result first"),
        (("build", "pass", *BUILDER), "Build can't pass"),
        (("check", "done"), "Check can't done"),
        (("build", "start"), "say who"),
        (("build", "start", "--agent", "Opus"), "say who"),
    ],
)
def test_stages_out_of_turn(record, delivery, args, says):
    assert says in delivery.refused("stage", "layout", *args)


def test_finished_stages_stay_finished(built, delivery):
    assert "use `delivery stage layout fix start" in delivery.refused("stage", "layout", "build", "start", *BUILDER)
    delivery.ok("stage", "layout", "check", "fail", *CHECKER)
    assert "Check is failed" in delivery.refused("stage", "layout", "check", "pass", *CHECKER)


def test_passing_twice_points_to_a_fix(built, delivery):
    delivery.ok("stage", "layout", "check", "pass", *CHECKER)
    said = delivery.refused("stage", "layout", "check", "pass", *CHECKER)
    assert "already passed" in said
    assert "layout fix start" in said


def test_a_session_keeps_its_agent(built, delivery):
    said = delivery.refused("stage", "layout", "check", "pass", "--agent", "Sonnet", "--session", "s1")
    assert said.endswith("already recorded as Opus. Give --agent Opus, or Sonnet's own --session")


def test_a_step_without_a_plan_stage(record, delivery):
    delivery.ok("step", "add", "path", "Path", "--phase", "beds", "--kind", "build", "--no-plan")
    delivery.ok("stage", "path", "build", "start", *BUILDER)
    assert "no Plan stage" in delivery.refused("stage", "path", "plan", "start", *BUILDER)


def test_other_steps_have_no_stages(record, delivery):
    delivery.ok("step", "add", "dig", "Dig", "--phase", "beds", "--kind", "research")
    assert "without stages" in delivery.refused("stage", "dig", "build", "start", *BUILDER)


# --- Phases, steps, pull requests --------------------------------------------------------------------------------


def test_phases_can_be_placed_edited_and_removed(record, delivery):
    delivery.ok("phase", "add", "design", "Design", "--before", "beds")
    assert [p.id for p in store.read(record).phases] == ["design", "beds"]
    delivery.ok("phase", "edit", "design", "--title", "Draw it", "--milestone", "Drawn")
    delivery.ok("phase", "edit", "design", "--milestone", "")
    assert store.read(record).phases[0].title == "Draw it"
    assert store.read(record).phases[0].milestone is None
    assert "still has steps: layout" in delivery.refused("phase", "remove", "beds")
    delivery.ok("phase", "remove", "design")
    assert "say what to change" in delivery.refused("phase", "edit", "beds")


def test_removing_a_step_takes_care_of_what_hangs_on_it(record, delivery):
    delivery.ok("ask", "soil", "Which soil?")
    delivery.ok("step", "edit", "layout", "--after", "soil")
    assert "layout wait on step soil" in delivery.refused("step", "remove", "soil")
    delivery.ok("step", "edit", "layout", "--after", "")
    assert "has ask soil" in delivery.refused("step", "remove", "soil")
    delivery.ok("step", "remove", "soil", "--all")
    assert store.read(record).asks == ()
    assert "Known: layout" in delivery.refused("step", "remove", "soil")


def test_pull_requests(record, delivery):
    url = "https://github.com/example/allotment/pull/12"
    delivery.ok("pr", "add", "layout", url)
    assert "twice" in delivery.refused("pr", "add", "layout", url)
    assert step(record).prs == (url,)
    delivery.ok("pr", "remove", "layout", url)
    assert step(record).prs == ()
    assert "has no pull request" in delivery.refused("pr", "remove", "layout", url)


def test_an_external_step(record, delivery):
    add = ("step", "add", "shed", "The shed", "--phase", "beds", "--kind", "external")
    assert "--external" in delivery.refused(*add)
    delivery.ok(*add, "--external", "buildings/new-shed")
    assert step(record, "shed").external == "buildings/new-shed"


# --- Documents ---------------------------------------------------------------------------------------------------


def test_publishing_counts_versions_by_content(record, delivery):
    folder = record.parent / "plans"
    folder.mkdir()
    (folder / "Bed Map.md").write_text("# Bed map\n")
    publish = ("doc", "publish", "plans/Bed Map.md")
    assert "add --step and --kind" in delivery.refused(*publish)
    delivery.ok(*publish, "--step", "layout", "--kind", "plan", "--for", "owner", "--state", "review")
    delivery.ok("doc", "mark", "bed-map", "approved")
    before = record.read_bytes()
    assert "unchanged, still version 1" in delivery.ok(*publish)
    assert record.read_bytes() == before

    (folder / "Bed Map.md").write_text("# Bed map\n\nWider.\n")
    assert delivery.ok(*publish) == "doc bed-map published, version 2. Version 1 was approved"
    doc = store.read(record).docs[0]
    assert (doc.title, doc.path, doc.version, doc.approved, doc.state, doc.reader) == (
        "Bed map",
        "plans/Bed Map.md",
        2,
        1,
        "draft",
        "owner",
    )
    delivery.ok("doc", "mark", "bed-map", "approved")
    delivery.ok("doc", "mark", "bed-map", "draft")
    assert store.read(record).docs[0].approved is None
    delivery.ok("doc", "remove", "bed-map")
    assert (folder / "Bed Map.md").exists()


@pytest.mark.parametrize(
    ("line", "title"),
    [
        ("# Bed map", "Bed map"),
        ("#   Bed # map ## ", "Bed # map"),
        ("# Bed map\r", "Bed map"),
        ("# ##", "map"),
        ("# Bed" + " #" * 50_000 + "x", None),
    ],
)
def test_a_document_is_called_by_its_heading(record, delivery, line, title):
    (record.parent / "map.md").write_bytes(f"Words\n{line}\n# Not this\n".encode())
    start = time.process_time()
    publish = ("doc", "publish", "map.md", "--step", "layout", "--kind", "plan")
    if title:
        delivery.ok(*publish)
        assert store.read(record).docs[0].title == title
    else:
        assert "too long for a title" in delivery.refused(*publish)
    assert time.process_time() - start < 2


def test_a_document_must_be_one_file_inside_the_folder(record, delivery, repo, monkeypatch):
    rest = ("--step", "layout", "--kind", "note")
    assert "there is no file" in delivery.refused("doc", "publish", "a.md", *rest)
    (repo / "a.md").write_text("outside")
    assert "is outside the record's folder" in delivery.refused("doc", "publish", repo / "a.md", *rest)
    (record.parent / "link.md").symlink_to(repo / "a.md")
    assert "is outside the record's folder" in delivery.refused("doc", "publish", "link.md", *rest)
    (record.parent / "notes").mkdir()
    (record.parent / "notes" / "b.md").write_text("one")
    (record.parent / "b.md").write_text("two")
    monkeypatch.chdir(record.parent / "notes")
    assert "Give the full path" in delivery.refused("doc", "publish", "b.md", *rest)


@pytest.mark.parametrize("name", ["delivery.yaml", ".delivery.yaml.lock"])
def test_the_record_is_not_a_document(record, delivery, name):
    assert "not a document" in delivery.refused("doc", "publish", name, "--step", "layout", "--kind", "note")


def test_two_files_with_one_name_need_an_id(record, delivery):
    for folder in ("one", "two"):
        (record.parent / folder).mkdir()
        (record.parent / folder / "map.md").write_text(folder)
    rest = ("--step", "layout", "--kind", "note")
    delivery.ok("doc", "publish", "one/map.md", *rest)
    assert "Choose an id" in delivery.refused("doc", "publish", "two/map.md", *rest)
    delivery.ok("doc", "publish", "two/map.md", *rest, "--id", "map-two")


# --- The whole record --------------------------------------------------------------------------------------------


def test_finishing_needs_everything_settled(built, delivery):
    assert "unfinished steps" in delivery.refused("finish")
    delivery.ok("stage", "layout", "check", "pass", *CHECKER)
    delivery.ok("finish")
    assert "delivery reopen" in delivery.refused("log", "One more thing")
    delivery.ok("reopen")
    delivery.ok("log", "One more thing")
    assert "isn't finished" in delivery.refused("reopen")


def test_check_lists_every_problem(record, delivery):
    assert delivery.ok("check").startswith("ok: ")
    record.write_text(record.read_text().replace("kind: build", "kind: owner").replace("id: beds", "id: bed"))
    said = delivery.refused("check")
    assert "there is no phase called beds" in said
    assert "only build steps have stages" in said
    assert all(line.startswith("  - ") for line in said.splitlines()[1:])


def test_two_problems_make_a_list(record, delivery):
    said = delivery.refused("step", "add", "dig", "x" * 49, "--phase", "none", "--kind", "external").splitlines()
    assert said[0] == "delivery: 3 problems:"
    assert all(line.startswith("  - step dig: ") for line in said[1:])


def test_a_broken_record_is_left_alone(record, delivery):
    record.write_text("delivery: [\n")
    assert "line " in delivery.refused("log", "Hello")
    assert record.read_text() == "delivery: [\n"


def test_no_failure_is_a_traceback(record, delivery, monkeypatch):
    before = record.read_bytes()
    record.write_bytes(before.replace(b"asks: []", b"asks: " + b"[" * 3000 + b"]" * 3000))
    assert "nested too deeply" in delivery.refused("check")
    for value in (b"!!bool maybe", b"!!int soon", b"!!float x", b"!!timestamp soon", b"!!set 3", b"!!null 3"):
        record.write_bytes(before + b"finished: " + value + b"\n")
        assert "Please report it" not in delivery.refused("check"), value
    record.write_bytes(before + b"finished: !!bool maybe\n")
    assert "a value doesn't fit the `!!` tag in front of it. Remove the tag" in delivery.refused("check")
    record.write_bytes(before)
    for text in ("\udcff", "bell\a", "two\u2028lines"):
        assert "ordinary characters" in delivery.refused("log", text)
    assert record.read_bytes() == before
    monkeypatch.setattr(store, "read", lambda path: {}["gone"])
    assert delivery.refused("check") == "delivery: that didn't work (KeyError: 'gone'). Please report it"


def test_success_is_one_line(record, delivery):
    assert "\n" not in delivery.ok("log", "Digging: #1, {deep} 'yes'")
    assert store.read(record).updates[0].text == "Digging: #1, {deep} 'yes'"


# --- The documentation -------------------------------------------------------------------------------------------


@pytest.mark.parametrize("page", ["docs/commands.md", "README.md"])
def test_the_documented_session_works(repo, delivery, monkeypatch, page):
    """Runs the first shell block of the page as written."""
    import shlex

    block = re.search(r"```sh walkthrough\n(.*?)```", (ROOT / page).read_text(), re.DOTALL)[1]
    for line in block.replace("\\\n", " ").splitlines():
        words = shlex.split(line, comments=True)
        if not words:
            continue
        if words[0] == "cd":
            monkeypatch.chdir(words[1])
        elif words[0] == "echo":
            target = Path(words[-1])
            target.parent.mkdir(exist_ok=True)
            target.write_text(words[1] + "\n")
        else:
            assert words[0] == "delivery"
            delivery.ok(*words[1:])


@pytest.mark.parametrize("kind", ["yaml", "yaml guided"])
def test_the_documented_record_is_valid(tmp_path, kind):
    text = (ROOT / "docs/record.md").read_text()
    (tmp_path / "delivery.yaml").write_text(re.search(rf"```{kind}\n(delivery:.*?)```", text, re.DOTALL)[1])
    assert store.read(tmp_path / "delivery.yaml").steps


def test_the_documented_guided_ask_works(record, tmp_path):
    """In a real shell, because the questions come on standard input."""
    block = re.search(r"```sh walkthrough-guided\n(.*?)```", (ROOT / "docs/commands.md").read_text(), re.DOTALL)[1]
    run = "import sys; from delivery_pages import cli; sys.exit(cli.main(sys.argv[1:]))"
    stand_in = f"delivery() {{ '{sys.executable}' -c '{run}' \"$@\"; }}\n"
    done = subprocess.run(["bash", "-ec", stand_in + block], cwd=record.parent, capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    assert "Asked again in try-lights: q1.back q2\n" in done.stdout
    assert "try-lights q1.back Do the lights come on? [Back] 2.0.0: No (not expected)" in done.stdout
