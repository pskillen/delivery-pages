"""What stays of a finished delivery when its folder goes, and where the addresses of old notes lead."""

import json
import os
import shutil
import sys
import time
from pathlib import Path

import invented
import pytest

pytest.importorskip("fastapi", reason="needs `uv sync --extra page`")
from fastapi.testclient import TestClient
from serving import put, running, settings

from delivery_pages import changes, changes_guided, cli, files, store
from delivery_pages.page import archive, records, server
from delivery_pages.store import Refused

GARDEN = "/allotment/herb-garden"


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch):
    monkeypatch.setattr(records, "LOOK_AGAIN_SECONDS", 0)
    monkeypatch.setattr("delivery_pages.page.reading.LIST_AGAIN_SECONDS", 0)


def start(tmp_path, **more):
    """As after a restart: it knows nothing but what is on the disk."""
    app = server.create(settings(tmp_path, **more), tmp_path)
    return TestClient(app, base_url="http://localhost", follow_redirects=False)


def look(client):
    client.app.state.archive.keep_all(client.app.state.records.latest())


def data(client):
    return client.get(f"{GARDEN}/data.json").json()


def is_kept(client):
    """Whether the page says so, just like that."""
    kept = data(client)["kept"]
    return kept["current"] and not kept["trouble"] and not kept["left_out"]


def write(record, path, content="x"):
    file = record.parent / path
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_bytes(content if isinstance(content, bytes) else content.encode())


def publish(record, path):
    assert cli.main(["doc", "publish", path, "--record", str(record)]) in (0, None)


@pytest.fixture(params=["plain", "linked"])
def state(request, tmp_path):
    """Where the copies go. Many people have it on another disk, behind a link."""
    if request.param == "linked":
        (tmp_path / "disk").mkdir()
        (tmp_path / "state").symlink_to(tmp_path / "disk")
    return tmp_path / "state"


def finish(record, at="2030-05-01T12:00:00+00:00"):
    def change(d):
        d["finished"] = at

    store.update(record, change)


@pytest.fixture
def garden(tmp_path, monkeypatch):
    """Finished, with two versions of its plan."""
    with monkeypatch.context() as patch:
        patch.setattr(changes, "now", lambda: "2030-04-30T10:00Z")
        return finished_garden(tmp_path)


def finished_garden(tmp_path):
    record = put(tmp_path, invented.settled())
    write(record, "docs/plan.md", "# Plan\n\n![Bed](../shots/bed.png) [soil](../reports/soil.md)")
    write(record, "shots/bed.png", "first")
    publish(record, "docs/plan.md")
    write(record, "shots/bed.png", "second")
    publish(record, "docs/plan.md")
    write(record, "reports/soil.md", "# Soil")
    write(record, "reports/look.html", '<link rel="stylesheet" href="look.css"><h1>Look</h1>')
    write(record, "reports/look.css", "h1 { color: red }")
    write(record, ".env", "hush")
    write(record, "clone/.git/HEAD", "hush")
    write(record, "clone/README.md", "hush")
    finish(record)
    return record


ADDRESSES = {
    "/": "Plant a herb garden",
    "/docs/plan": "Plan",
    "/docs/plan/v2": 'src="../../docs/plan/v2/shots/bed.png"',
    "/docs/plan/v2/shots/bed.png": "first",
    "/docs/plan/v3/shots/bed.png": "second",
    "/files/shots/bed.png": "second",
    "/files/reports/soil.md": "Soil",
    "/files/reports/look.html?frame": "data:text/css;base64,",
    "/files/reports/": "soil.md",
}


def test_a_finished_delivery_outlives_its_folder(garden, tmp_path):
    client = start(tmp_path)
    assert data(client)["kept"]["at"] is None
    look(client)
    assert data(client)["kept"]["at"]
    assert (data(client)["archived"], data(client)["kept"]["trouble"]) == (False, None)
    listed = client.get(f"{GARDEN}/files.json").json()
    shutil.rmtree(garden.parent)
    for server_now in (client, start(tmp_path)):
        client = server_now
        look(client)
        assert data(client)["archived"] is True
        assert [d["delivery"] for d in client.get("/data.json").json()["deliveries"]] == ["herb-garden"]
        for address, part in ADDRESSES.items():
            answer = client.get(f"{GARDEN}{address}")
            assert (answer.status_code, part in answer.text) == (200, True), address
        assert client.get(f"{GARDEN}/files.json").json() == listed
        assert "has changed since" not in client.get(f"{GARDEN}/docs/plan").text
        for address in ("/files/.env", "/files/clone/README.md", "/files/.kept.json", "/files/.versions/"):
            assert client.get(f"{GARDEN}{address}").status_code == 404
    names = {p.name for p in (tmp_path / "state").rglob("*")}
    assert not names & {".env", "README.md", "HEAD"}


def test_only_finished_deliveries_are_kept(tmp_path):
    record = put(tmp_path, invented.settled())
    client = start(tmp_path)
    look(client)
    assert not (tmp_path / "state/archive").exists()
    assert data(client)["kept"] is None
    finish(record)
    look(client)
    assert (tmp_path / "state/archive/allotment/herb-garden/delivery.yaml").exists()


def test_what_was_finished_while_the_server_was_down(garden, tmp_path):
    """The server itself makes the copy, soon after it starts and with nobody looking at the page."""
    with running(settings(tmp_path)):
        until(lambda: (tmp_path / "state/archive/allotment/herb-garden/.kept.json").exists())
    shutil.rmtree(garden.parent)
    assert start(tmp_path).get(f"{GARDEN}/docs/plan").status_code == 200


def until(true):
    for _ in range(400):
        if true():
            return
        time.sleep(0.02)
    raise AssertionError("never true")


def test_a_folder_that_is_being_cleared_takes_nothing_with_it(garden, tmp_path, monkeypatch):
    client = start(tmp_path)
    look(client)
    for path in ("docs/plan.md", "shots/bed.png", "reports/soil.md"):
        (garden.parent / path).unlink()
    shutil.rmtree(garden.parent / ".versions")
    look(client)
    shutil.rmtree(garden.parent)
    for address, part in ADDRESSES.items():
        assert part in client.get(f"{GARDEN}{address}").text, address


@pytest.mark.parametrize("path", ["reports/late.md", "late.md", "reports/soil.md", "reports/look.css", "docs/plan.md"])
def test_a_later_change_is_noticed_at_once_and_kept_soon(garden, tmp_path, path):
    client = start(tmp_path)
    look(client)
    assert is_kept(client)
    write(garden, path, "a later text")
    assert not is_kept(client)
    look(client)
    assert is_kept(client)
    assert (tmp_path / "state/archive/allotment/herb-garden" / path).read_text() == "a later text"


def test_finished_again_within_the_same_minute(garden, tmp_path):
    """The record gives the time of a finish to the minute."""
    client = start(tmp_path)
    look(client)
    assert is_kept(client)
    store.update(garden, changes.reopen)
    write(garden, "docs/plan.md", "# Plan four")
    publish(garden, "docs/plan.md")
    finish(garden)
    assert not is_kept(client)
    look(client)
    assert is_kept(client)
    shutil.rmtree(garden.parent)
    assert "Plan four" in client.get(f"{GARDEN}/docs/plan").text
    assert "soil" in client.get(f"{GARDEN}/docs/plan/v3").text


@pytest.mark.skipif(os.geteuid() == 0, reason="root can read everything")
@pytest.mark.parametrize("mode", [0, 0o400])
@pytest.mark.parametrize("path", [".versions", ".versions/plan", ".versions/plan/2", "docs", "reports"])
def test_a_folder_that_cannot_be_read_is_trouble(garden, tmp_path, path, mode):
    folder = garden.parent / path
    folder.chmod(mode)
    try:
        client = start(tmp_path)
        look(client)
        assert not is_kept(client)
        assert "can't be copied: Permission denied" in data(client)["kept"]["trouble"]
        assert client.get(f"{GARDEN}/files.json").status_code == 200
    finally:
        folder.chmod(0o755)
    look(client)
    assert is_kept(client)


@pytest.mark.skipif(os.geteuid() == 0, reason="root can read everything")
def test_a_file_that_cannot_be_read_is_trouble(garden, tmp_path):
    (garden.parent / ".versions/plan/2/files/docs/plan.md").chmod(0)
    client = start(tmp_path)
    look(client)
    assert "Permission denied" in data(client)["kept"]["trouble"]


def test_finished_again(garden, tmp_path):
    client = start(tmp_path)
    look(client)
    kept = tmp_path / "state/archive/allotment/herb-garden"
    store.update(garden, changes.reopen)
    look(client)
    assert data(client)["kept"] is None
    (garden.parent / "reports/soil.md").unlink()
    finish(garden, "2030-06-01T12:00:00+00:00")
    assert data(client)["kept"]["current"] is False
    look(client)
    assert data(client)["kept"]["current"] is True
    assert json.loads((kept / ".kept.json").read_text())["finished"] == "2030-06-01T12:00:00+00:00"
    assert not (kept / "reports/soil.md").exists()
    assert sorted(p.name for p in (tmp_path / "state/archive").iterdir()) == ["allotment"]


def test_an_unfinished_copy_never_replaces_a_whole_one(garden, tmp_path, monkeypatch):
    client = start(tmp_path)
    look(client)
    finish(garden, "2030-06-01T12:00:00+00:00")
    (garden.parent / "docs/plan.md").unlink()
    look(client)
    kept = tmp_path / "state/archive/allotment/herb-garden"
    assert json.loads((kept / ".kept.json").read_text())["finished"] == "2030-05-01T12:00:00+00:00"
    assert (kept / "docs/plan.md").exists()


def test_a_full_archive_keeps_what_it_has_and_says_so(garden, tmp_path, monkeypatch):
    client = start(tmp_path, archive_limit=1)
    look(client)
    other = put(tmp_path, invented.settled() | {"delivery": "pond", "title": "Dig a pond"})
    write(other, "docs/plan.md", "x" * 1_100_000)
    finish(other)
    look(client)
    assert data(client)["kept"]["trouble"] is None
    trouble = client.get("/allotment/pond/data.json").json()["kept"]["trouble"]
    assert trouble == "the archive has reached its limit of 1 MB"
    shutil.rmtree(garden.parent)
    assert client.get(f"{GARDEN}/docs/plan").status_code == 200
    roomy = start(tmp_path, archive_limit=5)
    look(roomy)
    assert roomy.get("/allotment/pond/data.json").json()["kept"]["trouble"] is None


def test_a_full_archive_says_so_for_other_files_too(garden, tmp_path):
    for n in range(3):
        write(garden, f"notes/{n}.md", "x" * 400_000)
    client = start(tmp_path, archive_limit=1)
    look(client)
    assert data(client)["kept"]["trouble"] == "the archive has reached its limit of 1 MB"
    assert not data(client)["kept"]["current"]
    for n in range(3):
        (garden.parent / f"notes/{n}.md").write_text("smaller")
    look(client)
    assert is_kept(client)


def test_a_published_mock_up_is_kept_whole(garden, tmp_path, monkeypatch):
    """Its parts don't count as other files, which have a limit."""
    monkeypatch.setattr(archive, "OTHERS_LIMIT", 500)
    monkeypatch.setattr("delivery_pages.versions.LARGEST_PART", 500)
    write(garden, "mock/page.html", '<link rel="stylesheet" href="look.css"><h1>Mock</h1>')
    write(garden, "mock/look.css", "h1 { color: red }" + " " * 600)
    garden.write_text(garden.read_text().replace("docs/beds.md", "mock/page.html"))
    client = start(tmp_path)
    look(client)
    assert is_kept(client)
    before = client.get(f"{GARDEN}/docs/beds?frame").text
    assert "data:text/css" in before
    shutil.rmtree(garden.parent)
    assert client.get(f"{GARDEN}/docs/beds?frame").text == before


def test_other_files_have_a_limit_of_their_own(garden, tmp_path, monkeypatch):
    monkeypatch.setattr(archive, "OTHERS_LIMIT", 500)
    write(garden, "large.log", "x" * 600)
    client = start(tmp_path)
    look(client)
    assert (data(client)["kept"]["left_out"], data(client)["kept"]["trouble"]) == (1, None)
    kept = tmp_path / "state/archive/allotment/herb-garden"
    assert (kept / "reports/soil.md").exists()
    assert not (kept / "large.log").exists()


def test_pictures_that_versions_share_take_space_once(garden, tmp_path):
    write(garden, "docs/plan.md", "# Plan, again\n\n![Bed](../shots/bed.png)")
    store.update(garden, changes.reopen)
    publish(garden, "docs/plan.md")
    finish(garden)
    look(start(tmp_path))
    versions = tmp_path / "state/archive/allotment/herb-garden/.versions/plan"
    assert os.path.samefile(versions / "3/files/shots/bed.png", versions / "4/files/shots/bed.png")
    assert not os.path.samefile(versions / "2/files/shots/bed.png", versions / "3/files/shots/bed.png")


def test_trouble_with_the_disk_is_told_and_tried_again(garden, tmp_path):
    (tmp_path / "state").mkdir()
    (tmp_path / "state/archive").write_text("in the way")
    client = start(tmp_path)
    look(client)
    assert "can't be copied" in data(client)["kept"]["trouble"]
    (tmp_path / "state/archive").unlink()
    look(client)
    assert data(client)["kept"]["trouble"] is None


def test_links_out_of_the_folder_are_not_copied(garden, tmp_path):
    (tmp_path / "outside").mkdir()
    (tmp_path / "outside/hush.md").write_text("hush")
    (garden.parent / "docs/plan.md").unlink()
    (garden.parent / "docs/plan.md").symlink_to(tmp_path / "outside/hush.md")
    (garden.parent / "linked.md").symlink_to(tmp_path / "outside/hush.md")
    (garden.parent / ".versions/plan/2/files/shots/bed.png").unlink()
    (garden.parent / ".versions/plan/2/files/shots/bed.png").symlink_to(tmp_path / "outside/hush.md")
    (garden.parent / ".versions/beds").symlink_to(tmp_path / "outside")
    look(start(tmp_path))
    copied = [p for p in (tmp_path / "state/archive").rglob("*") if p.is_file()]
    assert copied
    assert not [p for p in copied if b"hush" in p.read_bytes()]


@pytest.mark.parametrize("path", ["docs/plan.md", "reports/soil.md", ".versions/plan/3/files/docs/plan.md"])
def test_a_file_swapped_for_a_link_while_it_is_copied(garden, tmp_path, monkeypatch, path):
    outside = tmp_path / "hush.md"
    outside.write_text("hush")
    right, swaps = files.opened, []

    def opened(real):
        if real == garden.parent / path:
            swaps.append(real)
            real.unlink()
            real.symlink_to(outside)
        return right(real)

    monkeypatch.setattr(files, "opened", opened)
    look(start(tmp_path))
    assert swaps
    kept = tmp_path / "state/archive"
    assert [p for p in kept.rglob("*") if p.is_file()]
    assert not [p for p in kept.rglob("*") if p.is_file() and b"hush" in p.read_bytes()]


def test_published_code_is_not_copied(garden, tmp_path):
    write(garden, "src/plan.md", "hush")
    garden.write_text(garden.read_text().replace("path: docs/plan.md", "path: src/plan.md"))
    look(start(tmp_path))
    kept = tmp_path / "state/archive/allotment/herb-garden"
    assert (kept / "delivery.yaml").exists()
    assert not (kept / "src").exists()


def test_a_live_record_comes_before_its_copy(garden, tmp_path):
    client = start(tmp_path)
    look(client)
    store.update(garden, changes.reopen)
    assert (data(client)["archived"], data(client)["finished"]) == (False, None)
    garden.write_text("repo: allotment\ndelivery: herb-garden\njunk")
    client = start(tmp_path)
    shown = data(client)
    assert shown["archived"] is True
    assert shown["problems"]


def test_of_two_records_with_one_name_the_one_shown_is_kept(garden, tmp_path):
    later = invented.settled() | {"title": "Later", "updated": "2031-01-01T00:00:00+00:00"}
    other = tmp_path / "elsewhere/tmp/herb-garden/delivery.yaml"
    put(tmp_path / "aside", later)
    other.parent.parent.mkdir(parents=True)
    shutil.move(tmp_path / "aside/allotment/tmp/herb-garden", other.parent)
    look(start(tmp_path))
    assert not (tmp_path / "state/archive").exists()


def test_leftovers_of_a_server_that_was_killed_are_cleared(tmp_path):
    place = tmp_path / "state/archive"
    for name in (".new-old", ".new-young", "allotment"):
        (place / name).mkdir(parents=True)
        os.utime(place / name, (1, 1) if name != ".new-young" else None)
    start(tmp_path)
    assert sorted(p.name for p in place.iterdir()) == [".new-young", "allotment"]


# --- A name used again ---------------------------------------------------------------------------------------------


def another(tmp_path, monkeypatch, garden, day, **more):
    """A new delivery with the same name, where the folder of the old one used to be."""
    shutil.rmtree(garden.parent)
    new = put(tmp_path, invented.settled() | {"title": "Plant it again"} | more)
    write(new, "docs/plan.md", "# Another plan")
    monkeypatch.setattr(changes, "now", lambda: f"2030-05-{day}T10:00Z")
    publish(new, "docs/plan.md")
    return new


def test_another_delivery_with_the_name_of_a_finished_one(garden, tmp_path, monkeypatch):
    client = start(tmp_path)
    look(client)
    new = another(tmp_path, monkeypatch, garden, "02")
    look(client)
    earlier = f"{GARDEN}.2030-05-01"

    def both_are_there(client):
        assert data(client)["title"] == "Plant it again"
        assert "Another plan" in client.get(f"{GARDEN}/docs/plan").text
        old = client.get(f"{earlier}/data.json").json()
        assert (old["title"], old["archived"], old["delivery"]) == (
            "Plant a herb garden", True, "herb-garden.2030-05-01"
        )  # fmt: skip
        for address, part in ADDRESSES.items():
            answer = client.get(f"{earlier}{address}")
            assert (answer.status_code, part in answer.text) == (200, True), address
        listed = [d["delivery"] for d in client.get("/data.json").json()["deliveries"]]
        assert listed == ["herb-garden", "herb-garden.2030-05-01"]

    both_are_there(client)  # Even before the new one is finished.
    finish(new, "2030-05-01T23:00:00+00:00")
    look(client)
    assert is_kept(client)
    both_are_there(client)
    third = another(tmp_path, monkeypatch, new, "03", title="And again")
    finish(third, "2030-07-01T12:00:00+00:00")
    client = start(tmp_path)
    look(client)
    shutil.rmtree(third.parent)
    client = start(tmp_path)
    titles = {d["delivery"]: d["title"] for d in client.get("/data.json").json()["deliveries"]}
    assert titles == {
        "herb-garden": "And again",
        "herb-garden.2030-05-01": "Plant a herb garden",
        "herb-garden.2030-05-01.2": "Plant it again",
    }


def test_a_delivery_that_is_opened_again_keeps_one_copy(garden, tmp_path):
    """However much of it has changed when the server looks again."""
    copies = tmp_path / "state/archive/allotment"
    client = start(tmp_path)
    look(client)
    for n in range(3):
        store.update(garden, changes.reopen)
        store.update(garden, lambda d: d.update(title="Another title"))
        look(client)
        write(garden, "docs/plan.md", f"# Plan {n}")
        publish(garden, "docs/plan.md")
        assert cli.main(["doc", "remove", "beds" if n == 0 else "plan", "--record", str(garden)]) in (0, None)
        write(garden, "docs/more.md", f"# More {n}")
        cli.main(["doc", "publish", "docs/more.md", "--step", "layout", "--kind", "plan", "--record", str(garden)])
        cli.main(["doc", "publish", "docs/plan.md", "--step", "layout", "--kind", "plan", "--record", str(garden)])
        finish(garden, f"2030-06-0{n + 1}T12:00:00+00:00")
        look(client if n else start(tmp_path))
        assert [p.name for p in copies.iterdir()] == ["herb-garden"]
        assert is_kept(client)


def test_a_copy_with_versions_that_the_folder_has_lost_stays(garden, tmp_path, state):
    client = start(tmp_path)
    look(client)
    store.update(garden, changes.reopen)
    shutil.rmtree(garden.parent / ".versions/plan/2")
    finish(garden, "2030-06-01T12:00:00+00:00")
    look(client)
    assert is_kept(client)
    assert client.get(f"{GARDEN}/docs/plan/v2").status_code == 404
    assert client.get(f"{GARDEN}.2030-05-01/docs/plan/v2").status_code == 200


@pytest.mark.skipif(os.geteuid() == 0, reason="root can read everything")
@pytest.mark.parametrize("path", [".versions", ".versions/plan", ".versions/plan/2", ".versions/plan/2/about.json"])
def test_a_copy_that_cannot_be_read_is_never_taken_for_an_empty_one(garden, tmp_path, path):
    client = start(tmp_path)
    look(client)
    store.update(garden, changes.reopen)
    shutil.rmtree(garden.parent / ".versions/plan/2")
    finish(garden, "2030-06-01T12:00:00+00:00")
    unreadable = tmp_path / "state/archive/allotment/herb-garden" / path
    mode = unreadable.stat().st_mode
    unreadable.chmod(0)
    try:
        for server_now in (client, start(tmp_path)):
            look(server_now)
            assert "Permission denied" in data(server_now)["kept"]["trouble"]
    finally:
        unreadable.chmod(mode)
    look(client)
    assert is_kept(client)
    assert client.get(f"{GARDEN}.2030-05-01/docs/plan/v2").status_code == 200


def test_an_archive_that_turns_into_a_link(garden, tmp_path):
    client = start(tmp_path)
    look(client)
    store.update(garden, changes.reopen)
    shutil.rmtree(garden.parent / ".versions/plan/2")
    finish(garden, "2030-06-01T12:00:00+00:00")
    (tmp_path / "state").rename(tmp_path / "disk")
    (tmp_path / "state").symlink_to(tmp_path / "disk")
    look(client)
    assert data(client)["kept"]["trouble"]
    look(client := start(tmp_path))
    assert is_kept(client)
    assert client.get(f"{GARDEN}.2030-05-01/docs/plan/v2").status_code == 200


def cut_off(tmp_path, monkeypatch, client):
    """The disk is full when the first copy is about to get its record."""

    def full(path, content):
        raise OSError(28, "No space left on device")

    with monkeypatch.context() as patch:
        patch.setattr(archive, "_write", full)
        look(client)
    assert "No space left" in data(client)["kept"]["trouble"]


@pytest.mark.parametrize("restarted", [False, True])
def test_another_delivery_takes_over_nothing_from_a_copy_that_was_cut_off(garden, tmp_path, monkeypatch, restarted):
    client = start(tmp_path)
    cut_off(tmp_path, monkeypatch, client)
    new = another(tmp_path, monkeypatch, garden, "02")
    finish(new, "2030-05-02T12:00:00+00:00")
    if restarted:
        client = start(tmp_path)
    look(client)
    assert is_kept(client)
    shutil.rmtree(new.parent)
    assert "Another plan" in client.get(f"{GARDEN}/docs/plan").text
    assert client.get(f"{GARDEN}/files/reports/soil.md").status_code == 404
    assert (tmp_path / "state/archive/allotment/herb-garden.earlier/reports/soil.md").exists()


def test_a_copy_that_was_cut_off_is_finished(garden, tmp_path, monkeypatch):
    for _ in range(3):
        client = start(tmp_path)
        cut_off(tmp_path, monkeypatch, client)
    (tmp_path / "state/archive/allotment/herb-garden/docs/.new-half").write_text("ha")
    look(client := start(tmp_path))
    assert is_kept(client)
    assert [p.name for p in (tmp_path / "state/archive/allotment").iterdir()] == ["herb-garden"]


CHANGES = {"os.rename"}
if os.environ.get("EVERY_MOMENT"):  # This takes minutes.
    CHANGES |= {"open", "os.mkdir", "os.link", "os.remove", "os.rmdir", "os.chmod", "os.utime", "shutil.rmtree"}


def killed(tmp_path, number):
    """A server that is killed just before its change number `number` to the archive. False if it made fewer."""
    child = os.fork()
    if not child:
        left = number

        def before(event, args):
            nonlocal left
            if event in CHANGES and "archive" in str(args[0]) and (event != "open" or args[2] & os.O_ACCMODE):
                left -= 1
                if left < 0:
                    os._exit(9)

        try:
            app = start(tmp_path)
            sys.addaudithook(before)
            look(app)
        finally:
            os._exit(0)
    return os.waitstatus_to_exitcode(os.waitpid(child, 0)[1]) == 9


def readable(client):
    """Those of every version of the plan, wherever they are kept, and a file nobody published."""
    found = set()
    for d in client.get("/data.json").json()["deliveries"]:
        found.add(client.get(f"/allotment/{d['delivery']}/files/reports/soil.md").status_code)
        for version in range(1, 5):
            answer = client.get(f"/allotment/{d['delivery']}/docs/plan/v{version}/shots/bed.png")
            found |= {answer.text} if answer.status_code == 200 else set()
    return found - {404}


@pytest.mark.parametrize("what", ["first", "again", "again with less", "reused", "reused and finished"])
def test_a_server_that_is_killed_at_any_moment_loses_nothing(garden, tmp_path, monkeypatch, state, what):
    if what != "first":
        look(start(tmp_path))
    before = readable(start(tmp_path))
    if what.startswith("again"):
        store.update(garden, changes.reopen)
        write(garden, "shots/bed.png", "third")
        publish(garden, "docs/plan.md")
        if what == "again with less":
            shutil.rmtree(garden.parent / ".versions/plan/2")
        finish(garden, "2030-06-01T12:00:00+00:00")
    if what.startswith("reused"):
        new = another(tmp_path, monkeypatch, garden, "02")
        if what != "reused":
            finish(new, "2030-06-01T12:00:00+00:00")
    live, aside = garden.parent, tmp_path / "aside"
    whole = shutil.copytree(state / "archive", tmp_path / "whole") if what != "first" else None
    number = 0
    while killed(tmp_path, number):
        number += 1
        live.rename(aside)
        client = start(tmp_path)
        assert what == "first" or readable(client) >= before, number
        aside.rename(live)
        look(client := start(tmp_path))
        assert readable(client) >= before, number
        assert what == "reused" or is_kept(client), number
        shutil.rmtree(state / "archive")
        if whole:
            shutil.copytree(whole, state / "archive")
    assert number > (0 if what == "reused" else 5)


def test_what_was_on_its_way_out_goes_only_if_nothing_is_lost(garden, tmp_path):
    look(start(tmp_path))
    place = tmp_path / "state/archive"
    out = shutil.copytree(place / "allotment", place / ".old-1/allotment").parent
    os.utime(out, (1, 1))
    shutil.rmtree(place / "allotment/herb-garden/.versions/plan/2")
    start(tmp_path)
    assert out.exists()
    shutil.rmtree(out / "allotment/herb-garden/.versions/plan/2")
    os.utime(out, (1, 1))
    start(tmp_path)
    assert not out.exists()


UPDATES = [{"at": "2030-04-01T09:30Z", "text": "Digging"}, {"at": "2030-04-02T09:30Z", "text": "Sowing"}]


@pytest.mark.parametrize(
    ("before", "after", "same"),
    [
        ({}, {}, True),
        ({}, {"title": "Another"}, False),
        ({"updates": UPDATES}, {"updates": UPDATES, "title": "Another"}, True),
        ({"updates": UPDATES}, {"updates": [*UPDATES[1:], {"at": "2030-04-03T09:30Z", "text": "Rain"}]}, True),
        ({"updates": UPDATES}, {}, False),
        ({"updates": UPDATES}, {"updates": [{"at": "2031-04-01T09:30Z", "text": "Digging"}]}, False),
    ],
)
def test_whether_two_records_are_of_one_delivery(tmp_path, before, after, same):
    record = put(tmp_path, invented.settled() | {"finished": "2030-05-01T12:00Z"} | before)
    client = start(tmp_path)
    look(client)
    shutil.rmtree(record.parent)
    put(tmp_path, invented.settled() | {"finished": "2030-05-02T12:00Z"} | after)
    look(client)
    names = sorted(p.name for p in (tmp_path / "state/archive/allotment").iterdir())
    assert names == (["herb-garden"] if same else ["herb-garden", "herb-garden.2030-05-01"])


# --- Old addresses ---------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("/notes/herbs", "/pages/allotment/herb-garden/"),
        ("/notes/herbs?new=//evil.example&path=x", "/pages/allotment/herb-garden/"),
        ("/notes/herbs2/a.md", "/pages/allotment/second/files/a.md"),
        ("/notes/herbs/", "/pages/allotment/herb-garden/"),
        ("/notes/herbs/PROGRESS.md", "/pages/allotment/herb-garden/"),
        ("/notes/herbs/reports/soil%20a.md", "/pages/allotment/herb-garden/files/reports/soil%20a.md"),
        ("/notes/herbs//evil.example", "/pages/allotment/herb-garden/files//evil.example"),
        ("/notes/pond/a.md", "https://pages.example/garden/pond/files/a.md"),
    ],
)
def test_old_addresses_lead_here(tmp_path, old, new):
    given = (
        "/notes/herbs=/pages/allotment/herb-garden",
        "/notes/herbs2=/pages/allotment/second",
        "/notes/pond/ = https://pages.example/garden/pond/",
    )
    answer = start(tmp_path, forwards=given).get(old)
    assert (answer.status_code, answer.headers["location"]) == (302, new)


def test_an_old_address_opens_the_document(garden, tmp_path):
    client = start(tmp_path, forwards=(f"/notes/herbs={GARDEN}",))
    client.follow_redirects = True
    answer = client.get("/notes/herbs/docs/plan.md")
    assert answer.url.path == f"{GARDEN}/docs/plan"
    assert "Plan" in answer.text
    assert client.get("/notes/other/docs/plan.md").status_code == 404


@pytest.mark.parametrize("text", ["/notes/herbs", "notes=/a/b", "/=/a/b", "/a=javascript:x", "/a=//b"])
def test_a_forward_that_makes_no_sense(tmp_path, text):
    with pytest.raises(Refused, match="must look like"):
        start(tmp_path, forwards=(text,))


@pytest.mark.parametrize(
    "forwards",
    [
        ("/a=/a",),
        ("/a/=/a/b",),
        ("/a=/b/c", "/b=/a/c"),
        ("/a=/b", "/b=/c"),
    ],
)
def test_forwards_that_lead_to_an_old_address(tmp_path, forwards):
    with pytest.raises(Refused, match="which is an old address itself"):
        start(tmp_path, forwards=forwards)


@pytest.mark.parametrize(
    "old", ["/app.js", "/page.css", "/data.json", "/diagrams", "/web", "/web/0123456789abcdef/app.js"]
)
def test_a_forward_never_takes_what_the_page_needs(tmp_path, old):
    with pytest.raises(Refused, match="which the page needs itself"):
        start(tmp_path, forwards=(f"{old}=/a/b",))


def test_a_delivery_comes_before_an_old_address(garden, tmp_path):
    client = start(tmp_path, forwards=("/allotment=/x", "/allotment/pond=/y/pond"))
    assert client.get(f"{GARDEN}/").status_code == 200
    assert client.get(f"{GARDEN}/files/gone.md").status_code == 404
    assert client.get("/allotment/notes/a.md").headers["location"] == "/x/files/notes/a.md"
    assert client.get("/allotment/pond/a.md").headers["location"] == "/y/pond/files/a.md"
    put(tmp_path, invented.settled() | {"delivery": "pond", "title": "Dig a pond"})
    assert client.get("/allotment/pond/").status_code == 200


def test_the_archive_is_beside_what_the_page_remembers(tmp_path):
    assert start(tmp_path).app.state.archive.folder == Path(tmp_path, "state/archive")


def test_a_kept_copy_has_the_answers_and_the_results(garden, tmp_path, monkeypatch):
    """Even with no room for other files, since the results are part of the delivery."""
    monkeypatch.setattr(archive, "OTHERS_LIMIT", 0)
    assert cli.main(["reopen", "--record", str(garden)]) == 0
    questions = [{"id": "q1", "text": "Do the lights come on?"}]
    phase = store.read(garden).phases[0].id
    store.update(garden, lambda d: changes_guided.revision(d, "2.0", "New lamps"))
    store.update(garden, lambda d: changes_guided.ask(d, "lights", "Try", questions, phase=phase, revision="2.0"))
    store.update(garden, lambda d: changes_guided.answer(d, "lights", ["q1=no"], note="Only a flicker"))
    finish(garden)
    client = start(tmp_path)
    look(client)
    results = (garden.parent / "test-results.md").read_text()
    before = data(client)
    shutil.rmtree(garden.parent)
    client.app.state.records.look_again()
    after = data(client)
    for name in ("asks", "noticed", "revisions"):
        assert after[name] == before[name]
    assert after["asks"][-1]["guided"]["questions"][0]["rows"][0]["answer"]["note"] == "Only a flicker"
    assert [p.read_text() for p in (tmp_path / "state").rglob("test-results.md")] == [results]
