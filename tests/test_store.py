"""Writing safely: many at once, killed half way, and without disturbing what a person wrote."""

import os
import random
import signal
import subprocess
import sys
import time

import pytest

from delivery_pages import changes, store, yamltext
from delivery_pages.store import Refused, read, update

HAND_WRITTEN = """\
# The herb garden. Ask before digging.
title: "Plant a herb garden"   # short on purpose
delivery: herb-garden
repo: allotment

phases:
# Phases run in order.
- id: design   # finished early
  title: 'Design'

# Beds come next.
- {id: beds, title: Raised beds, led-by: builder}
steps:

- title: Survey
  id: survey
  phase: design
  # Not a build: nothing to check.
  kind: research
  status: todo

# This one matters most.
- id: layout
  phase: beds
  title: Bed layout
  kind: build
  after: [survey]   # needs the soil report
  stages: {plan: todo, build: todo, check: todo}

# Questions
asks: []
docs: []   # none yet
# Newest last.
updates:
- {at: 2030-04-01T09:30:00Z, text: Begun}
# The end.
"""


@pytest.fixture
def path(tmp_path):
    file = tmp_path / "delivery.yaml"
    file.write_text(HAND_WRITTEN)
    return file


def comments(text):
    return sorted(line.partition("#")[2].strip() for line in text.splitlines() if "#" in line)


# --- What a person wrote -----------------------------------------------------------------------------------------


def test_one_change_touches_only_its_own_lines(path):
    update(path, lambda d: changes.step_status(d, "survey", "done", outcome="Clay, mostly"))
    old, new = HAND_WRITTEN.splitlines(), path.read_text().splitlines()
    added = [line for line in new if line not in old]
    assert [line.split(":")[0].strip() for line in added] == ["status", "outcome", "changed", "updated"]
    assert [line for line in old if line not in new] == ["  status: todo"]
    assert len(new) == len(old) + 3, "no blank lines come or go"
    assert new.index("# This one matters most.") > new.index(added[2]), "the comment stays with the next step"


def test_new_items_go_before_the_comment_that_follows_the_list(path):
    update(path, lambda d: changes.step_add(d, "dig", "Dig", "beds", "research"))
    update(path, lambda d: changes.ask(d, "soil", "Which soil?", phase="beds"))
    lines = path.read_text().splitlines()
    assert lines.index("- id: dig") < lines.index("# Questions") < lines.index("asks:")
    assert lines.index("asks:") < lines.index("  text: Which soil?") < lines.index("docs: []   # none yet")


def test_comments_and_order_survive_a_whole_delivery(path):
    who = {"agent": "Opus", "session": "s1"}
    for change in (
        lambda d: changes.phase_add(d, "eat", "Eat", before="design"),
        lambda d: changes.phase_remove(d, "eat"),
        lambda d: changes.step_status(d, "survey", "blocked", by="Rain"),
        lambda d: changes.step_status(d, "survey", "done"),
        lambda d: changes.stage(d, "layout", "build", "start", **who),
        lambda d: changes.stage(d, "layout", "build", "done"),
        lambda d: changes.ask(d, "soil", "Which soil?", phase="beds"),
        lambda d: changes.answer(d, "soil", "Loam"),
        lambda d: changes.step_edit(d, "layout", outcome="Three beds", after=["survey", "soil"]),
        lambda d: changes.step_edit(d, "layout", outcome="", after=["survey"]),
        lambda d: changes.step_remove(d, "soil", everything=True),
        lambda d: changes.log(d, "Beds drawn"),
        lambda d: changes.stage(d, "layout", "check", "pass", agent="Sonnet", session="s2"),
        changes.finish,
        changes.reopen,
    ):
        update(path, change)
        assert comments(path.read_text()) == comments(HAND_WRITTEN)
    data = yamltext.parse(path.read_text())
    assert list(data)[:4] == ["title", "delivery", "repo", "phases"]
    assert list(data["steps"][0])[:4] == ["title", "id", "phase", "kind"]
    assert data["updates"][0]["at"] == "2030-04-01T09:30:00Z"


def test_a_removed_items_following_comment_stays(path):
    update(path, lambda d: changes.step_edit(d, "layout", after=[]))
    update(path, lambda d: changes.step_remove(d, "survey"))
    assert "# This one matters most." in path.read_text()
    update(path, lambda d: changes.step_remove(d, "layout"))
    assert "# Questions" in path.read_text()


@pytest.mark.parametrize("indent", ["", "  ", "    "])
def test_list_indent_is_kept(tmp_path, indent):
    file = tmp_path / "delivery.yaml"
    text = f"delivery: a\nrepo: b\ntitle: C\nphases:\n{indent}- id: one\n{indent}  title: One\n"
    file.write_text(text)
    update(file, lambda d: changes.phase_add(d, "two", "Two"))
    assert file.read_text().startswith(f"{text}{indent}- id: two\n{indent}  title: Two\n")


def test_shared_parts_are_refused(path):
    path.write_text(HAND_WRITTEN.replace("[survey]", "&a [survey]").replace("docs: []", "docs: *a"))
    with pytest.raises(Refused, match="aliases"):
        read(path)


def test_the_file_keeps_its_permissions_and_its_link(path, tmp_path):
    path.chmod(0o640)
    link = tmp_path / "elsewhere"
    link.mkdir()
    (link / "delivery.yaml").symlink_to(path)
    update(link / "delivery.yaml", lambda d: changes.log(d, "Hello"))
    assert (link / "delivery.yaml").is_symlink()
    assert path.stat().st_mode & 0o777 == 0o640
    assert read(path).updates[-1].text == "Hello"


# --- Failing -----------------------------------------------------------------------------------------------------


def test_a_hand_edit_during_a_change_wins(path):
    def change(data):
        path.write_text(HAND_WRITTEN + "# Edited just now\n")
        return changes.log(data, "Hello")

    with pytest.raises(Refused, match="edited by hand just now"):
        update(path, change)
    assert path.read_text().endswith("# Edited just now\n")
    assert not list(path.parent.glob("*.tmp"))


def test_a_held_lock_is_reported(path, monkeypatch):
    monkeypatch.setattr(store, "LOCK_WAIT_SECONDS", 0.1)

    def change(data):
        with pytest.raises(Refused, match="another process has held"):
            update(path, lambda d: changes.log(d, "Second"))
        return changes.log(data, "First")

    update(path, change)
    assert [u.text for u in read(path).updates] == ["Begun", "First"]


@pytest.mark.skipif(os.geteuid() == 0, reason="root can write anywhere")
def test_a_read_only_folder_is_explained(path):
    path.parent.chmod(0o555)
    try:
        with pytest.raises(Refused, match="--add-dir"):
            update(path, lambda d: changes.log(d, "Hello"))
    finally:
        path.parent.chmod(0o755)


# --- Many processes ----------------------------------------------------------------------------------------------

LOGGER = """
import sys
from pathlib import Path
from delivery_pages import changes, store
path, name, count = Path(sys.argv[1]), sys.argv[2], int(sys.argv[3])
for n in range(count):
    store.update(path, lambda d: changes.log(d, f"{name}-{n}"))
"""


def start(code, *args):
    return subprocess.Popen([sys.executable, "-c", code, *map(str, args)], stderr=subprocess.PIPE)


def test_many_writers_lose_nothing(path):
    writers = [start(LOGGER, path, f"w{n}", 10) for n in range(12)]
    while any(w.poll() is None for w in writers):
        read(path)  # A reader never sees a broken file either.
    assert [(w.returncode, w.stderr.read()) for w in writers] == [(0, b"")] * 12
    texts = [u.text for u in read(path).updates[1:]]
    assert sorted(texts) == sorted(f"w{w}-{n}" for w in range(12) for n in range(10))


@pytest.mark.parametrize("moment", ["fsync", "replace"])
def test_killed_just_before_the_swap(path, moment):
    """The worst moments: the temporary file is written, but the record isn't replaced."""
    killer = f"import os, signal\nos.{moment} = lambda *a: os.kill(os.getpid(), signal.SIGKILL)\n"
    process = start(killer + LOGGER, path, "lost", 1)
    process.communicate()
    assert process.returncode == -signal.SIGKILL
    assert path.read_text() == HAND_WRITTEN
    assert len(list(path.parent.glob(".delivery.yaml.*.tmp"))) == 1
    update(path, lambda d: changes.log(d, "Next"))
    assert [u.text for u in read(path).updates] == ["Begun", "Next"]
    assert not list(path.parent.glob(".delivery.yaml.*.tmp"))


def test_killed_at_any_moment(path):
    chance = random.Random(7)
    for round_ in range(12):
        process = start(LOGGER, path, f"r{round_}", 100_000)
        began, before = time.monotonic(), path.read_bytes()
        while path.read_bytes() == before and process.poll() is None:
            assert time.monotonic() - began < 30
        time.sleep(chance.uniform(0, 0.05))
        process.kill()
        process.communicate()
        texts = [u.text for u in read(path).updates if u.text.startswith(f"r{round_}-")]
        assert texts == [f"r{round_}-{n}" for n in range(len(texts))]
        assert texts
