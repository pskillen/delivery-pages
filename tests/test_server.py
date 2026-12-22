"""What the page's server finds, sends and refuses. Nothing here needs a browser."""

import base64
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from datetime import UTC, datetime, timedelta
from html import escape
from pathlib import Path

import invented
import pytest

pytest.importorskip("fastapi", reason="needs `uv sync --extra page`")
from fastapi.testclient import TestClient
from serving import put, settings

from delivery_pages import changes, files, page, store
from delivery_pages.page import documents, own, records, server, view
from delivery_pages.page.looked import Looked
from delivery_pages.settings import Settings
from delivery_pages.store import Refused

GARDEN = "/allotment/herb-garden"


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch):
    monkeypatch.setattr(records, "LOOK_AGAIN_SECONDS", 0)


@pytest.fixture
def client(tmp_path):
    return TestClient(server.create(settings(tmp_path), tmp_path), base_url="http://localhost", follow_redirects=False)


@pytest.fixture
def garden(tmp_path):
    return put(tmp_path, invented.garden())


def data(client, address=GARDEN):
    answer = client.get(f"{address}/data.json" if address else "/data.json")
    assert answer.status_code == 200, answer.text
    return answer.json()


# --- Finding records ---------------------------------------------------------------------------------------------


def test_records_come_and_go_without_a_restart(client, tmp_path):
    assert data(client, "")["deliveries"] == []
    path = put(tmp_path, invented.garden())
    assert [d["delivery"] for d in data(client, "")["deliveries"]] == ["herb-garden"]
    path.unlink()
    assert client.get(f"{GARDEN}/data.json").status_code == 404


def test_one_slug_in_two_repos(client, tmp_path):
    put(tmp_path, invented.garden())
    put(tmp_path, invented.garden() | {"repo": "orchard", "title": "Another"})
    assert data(client)["title"] == "Plant a herb garden"
    assert data(client, "/orchard/herb-garden")["title"] == "Another"


def test_two_records_with_one_name_show_the_latest(client, tmp_path):
    put(tmp_path, invented.garden())
    other = tmp_path / "copy/tmp/herb-garden/delivery.yaml"
    other.parent.mkdir(parents=True)
    text = (tmp_path / "allotment/tmp/herb-garden/delivery.yaml").read_text()
    other.write_text(text.replace("updated: 2030-04-02", "updated: 2030-04-03").replace("Plant a", "Replant the"))
    assert (data(client)["title"], data(client)["others"]) == ("Replant the herb garden", 1)
    assert len(data(client, "")["deliveries"]) == 1


def test_a_pattern_may_name_files_or_folders_but_never_whole_trees(tmp_path):
    put(tmp_path, invented.garden())
    for pattern in ("*/tmp/*", "*/tmp/*/delivery.yaml"):
        assert len(records.Records([records.checked_pattern(pattern, tmp_path)]).all()) == 1
    with pytest.raises(Refused, match="whole folder trees"):
        records.checked_pattern("**/delivery.yaml", tmp_path)


def test_without_patterns_it_shows_the_repo_it_is_started_in(repo, delivery, monkeypatch):
    delivery.ok("new", "pond", "--title", "Dig a pond")
    client = TestClient(server.create(Settings(state=str(repo / "state")), repo), base_url="http://localhost")
    assert [d["title"] for d in data(client, "")["deliveries"]] == ["Dig a pond"]


def test_brackets_in_the_name_of_a_folder(tmp_path, monkeypatch):
    root = tmp_path / "my[1]code"
    put(root, invented.garden())
    monkeypatch.setenv("HOME", str(root))
    for start, given in (
        (root / "allotment", {}),
        (root, {"records": ("*/tmp/*",)}),
        (tmp_path, {"records": ("~/*/tmp/*",)}),
    ):
        app = server.create(Settings(state=str(tmp_path / "state"), **given), start)
        found = data(TestClient(app, base_url="http://localhost"), "")["deliveries"]
        assert [d["delivery"] for d in found] == ["herb-garden"], given


def test_a_broken_record_keeps_its_last_good_version(client, garden):
    good = garden.read_text()
    assert data(client)["problems"] == []
    garden.write_text(good.replace("status: active", "status: digging"))
    shown = data(client)
    assert shown["title"] == "Plant a herb garden"
    assert "can't be 'digging'" in shown["problems"][0]
    assert data(client, "")["deliveries"][0]["broken"] is True
    garden.write_text("phases: [")
    assert len(data(client)["problems"]) == 1
    garden.write_text(good)
    assert data(client)["problems"] == []


def test_a_record_that_was_never_good_is_listed(client, garden):
    garden.write_text("delivery: herb-garden\n")
    shown = data(client, "")
    assert shown["deliveries"] == []
    assert shown["unreadable"][0]["path"] == str(garden)


@pytest.mark.parametrize(
    "text",
    [
        "delivery: herb-garden\nrepo: 'allotment' # Ours\nphases: [",
        "repo: allotment\n",
        "phases: [",
        "delivery: herb-garden\nrepo: allotment\ntitle: !!bool maybe\n",
    ],
)
def test_the_address_of_a_broken_record_says_so(client, garden, text):
    garden.write_text(text)
    for rest in ("", "/", "/data.json", "/docs/plan"):
        answer = client.get(f"{GARDEN}{rest}")
        assert answer.status_code == 503
        assert answer.text.startswith("The record of allotment/herb-garden is broken. What's wrong: ")
    assert client.get("/allotment/pond/").status_code == 404
    assert client.get("/orchard/herb-garden/").status_code == (404 if "repo:" in text else 503)


def _pipe(path):
    path.unlink()
    os.mkfifo(path)


def _loop(path):
    path.unlink()
    path.symlink_to(path.name)


def _folder(path):
    path.unlink()
    path.mkdir()


ODD = {
    "a tag that doesn't fit": lambda path: path.write_text("updated: !!bool maybe\n"),
    "a time before the first": lambda path: path.write_text(
        path.read_text().replace("updated: 2030-04-02T15:20Z", "updated: '0001-01-01T00:00+01:00'")
    ),
    "not text": lambda path: path.write_bytes(b"\xff\xfe"),
    "too large": lambda path: path.write_text("#" * (records.LARGEST + 1)),
    "a pipe": _pipe,
    "a link to itself": _loop,
    "a folder": _folder,
}


@pytest.mark.parametrize("known", [False, True], ids=["new", "known"])
@pytest.mark.parametrize("harm", ODD.values(), ids=ODD)
def test_one_odd_record_never_touches_another(client, tmp_path, garden, harm, known):
    odd = put(tmp_path, invented.garden() | {"repo": "orchard"})
    if known:
        assert data(client, "/orchard/herb-garden")["problems"] == []
    harm(odd)
    assert data(client)["title"] == "Plant a herb garden"
    assert client.get(f"{GARDEN}/").status_code == 200
    home = data(client, "")
    if known:
        assert {d["repo"]: d["broken"] for d in home["deliveries"]} == {"allotment": False, "orchard": True}
        assert data(client, "/orchard/herb-garden")["problems"]
    else:
        assert [r["path"] for r in home["unreadable"]] == [str(odd)]


def test_a_record_that_takes_long_to_read_holds_nobody_up(client, tmp_path, garden, monkeypatch):
    monkeypatch.setattr(records, "PATIENCE_SECONDS", 0.2)
    right, go_on = store.read, threading.Event()
    monkeypatch.setattr(
        store, "read", lambda path: go_on.wait(30) and right(path) if "junk" in str(path) else right(path)
    )
    junk = "a: [" + "1," * (records.LARGEST // 2 - 10) + "]\n"
    for name in ("junk-a", "junk-b"):
        put(tmp_path, invented.garden() | {"repo": name}).write_text(junk)
    try:
        start = time.monotonic()
        for n in range(20):
            store.update(garden, lambda d, n=n: changes.log(d, f"News {n}"))
            assert data(client)["updates"][0]["text"] == f"News {n}"
            assert len(data(client, "")["deliveries"]) == 1
        assert time.monotonic() - start < 5
    finally:
        go_on.set()


def test_a_long_record_shows_as_soon_as_it_is_read(client, garden, monkeypatch):
    monkeypatch.setattr(records, "PATIENCE_SECONDS", 30)
    long = "\n".join(f"# {n}: {'x' * 90}" for n in range(records.READ_ASIDE_FROM // 80))
    garden.write_text(f"{garden.read_text()}{long}\n")
    assert data(client)["title"] == "Plant a herb garden"
    garden.write_text(garden.read_text().replace("title: Plant a herb garden", "title: Plant two"))
    assert data(client)["title"] == "Plant two"
    garden.write_text(garden.read_text().replace("title: Plant two", "title: [Plant"))
    assert (data(client)["title"], len(data(client)["problems"])) == ("Plant two", 1)


@pytest.mark.parametrize("part", ["store.read", "view._row", "view.delivery"])
def test_a_fault_in_the_program_stays_with_its_record(tmp_path, garden, monkeypatch, part):
    """Whatever the cause, even one nobody has thought of."""
    module, name = part.split(".")
    module = {"store": store, "view": view}[module]
    right = getattr(module, name)

    def faulty(given, *rest):
        entry = given[0] if isinstance(given, list) else given
        path = getattr(entry, "path", entry)
        return {}["gone"] if "orchard" in str(path) else right(given, *rest)

    monkeypatch.setattr(module, name, faulty)
    odd = put(tmp_path, invented.garden() | {"repo": "orchard"})
    client = TestClient(server.create(settings(tmp_path), tmp_path), base_url="http://localhost")
    assert data(client)["title"] == "Plant a herb garden"
    home = data(client, "")
    assert [d["repo"] for d in home["deliveries"]] == ["allotment"]
    assert [r["path"] for r in home["unreadable"]] == [str(odd)]


def test_a_folder_whose_name_is_not_text(client, tmp_path, garden):
    try:
        folder = Path(os.fsdecode(os.fsencode(tmp_path) + b"/x/tmp/\xff"))
        folder.mkdir(parents=True)
    except OSError:
        pytest.skip("this disk only takes names that are text")
    (folder / "delivery.yaml").write_text("phases: [")
    assert data(client, "")["unreadable"][0]["path"].endswith("/x/tmp/?/delivery.yaml")


def test_a_time_long_ago(client, garden):
    garden.write_text(garden.read_text().replace("updated: 2030-04-02T15:20Z", "updated: 0099-04-02T15:20Z"))
    assert data(client)["updated"] == "0099-04-02T15:20:00Z"


def test_reading_waits_for_no_lock_and_writes_nothing(client, garden):
    before = {p: p.stat().st_mtime_ns for p in garden.parent.rglob("*")}
    with store._writing(garden):
        assert data(client)["title"] == "Plant a herb garden"
        client.get(f"{GARDEN}/docs/plan")
        client.post(f"{GARDEN}/looked")
    after = {p: p.stat().st_mtime_ns for p in garden.parent.rglob("*") if p.name != ".delivery.yaml.lock"}
    assert after == before


# --- What is sent ------------------------------------------------------------------------------------------------


def test_the_facts_come_from_the_model(client, garden):
    shown = data(client)
    beds = next(p for p in shown["phases"] if p["id"] == "beds")
    layout = next(s for s in shown["steps"] if s["id"] == "layout")
    assert beds["status"] == "needs-you"
    assert layout["status"] == "active"
    assert layout["stages"] == [["plan", "done"], ["build", "done"], ["fix", "active"], ["check", "todo"]]
    assert (shown["now"], shown["next"]) == (["layout", "butts", "words"], ["signs"])
    assert shown["updates"][0]["at"] == "2030-04-02T15:20:00Z"
    assert "path" not in shown["docs"][0]


FAR_BEHIND = (("b", "p", "B", "todo", "a"), ("c", "p", "C", "todo", "b"))


@pytest.mark.parametrize(
    ("steps", "held"),
    [
        ([invented.step("a", "p", "A", "parked"), invented.step("b", "p", "B", after="a")], True),
        ([invented.step("a", "p", "A", "blocked"), invented.step("b", "p", "B", after="a")], True),
        ([invented.step("a", "p", "A", "blocked"), *(invented.step(*s) for s in FAR_BEHIND)], True),
        ([invented.build("a", "p", "A", "done active todo", hold="parked")], True),
        ([invented.step("a", "p", "A", "parked"), invented.step("b", "p", "B")], False),
        ([invented.step("a", "p", "A", "dropped"), invented.step("b", "p", "B", after="a")], False),
        ([invented.step("a", "p", "A", "parked"), invented.step("b", "p", "B", "active")], False),
        ([invented.step("a", "p", "A", "done")], False),
        ([], False),
    ],
)
def test_on_hold_means_that_nothing_can_go_on(client, garden, steps, held):
    put(garden.parents[3], invented.record("shed", "Paint the shed", [invented.phase("p", "P")], steps))
    shown = next(d for d in data(client, "")["deliveries"] if d["delivery"] == "shed")
    assert shown["on_hold"] is held


@pytest.mark.parametrize(
    ("steps", "status"),
    [
        ([invented.step("a", "p", "A", "active")], "active"),
        ([invented.step("a", "p", "A", "blocked")], "blocked"),
        ([invented.step("a", "p", "A", "todo")], "todo"),
        ([invented.step("a", "p", "A", "done"), invented.step("b", "p", "B", "todo")], "active"),
        ([invented.step("a", "p", "A", "done"), invented.step("b", "p", "B", "dropped")], "done"),
        ([invented.step("a", "p", "A", "done"), invented.step("b", "p", "B", "parked")], "parked"),
        ([invented.step("a", "p", "A", "parked"), invented.step("b", "p", "B", "dropped")], "parked"),
        ([invented.step("a", "p", "A", "dropped")], "dropped"),
        ([invented.owner("a", "p", "A")[0]], "active"),
        ([], "todo"),
    ],
)
def test_an_external_step_shows_how_its_owner_stands(client, tmp_path, steps, status):
    outside = invented.step("roof", "p", "The roof", "todo", kind="external", external="shed/roof")
    put(tmp_path, invented.record("main", "Main", [invented.phase("p", "P")], [outside]))
    before = data(client, "/allotment/main")["steps"][0]
    assert (before["status"], before["external_known"]) == ("todo", False)

    asks = [invented.owner("a", "p", "A")[1]] if any(s["kind"] == "owner" for s in steps) else []
    roof = invented.record("roof", "Roof", [invented.phase("p", "P")], steps, asks=asks) | {"repo": "shed"}
    put(tmp_path, roof)
    after = data(client, "/allotment/main")
    assert (after["steps"][0]["status"], after["steps"][0]["external_known"]) == (status, True)
    assert after["phases"][0]["status"] == status
    assert (after["steps"][0]["blocked_by"] is not None) == (status == "blocked")


@pytest.mark.parametrize(
    ("statuses", "status"),
    [(["done", "parked"], "done"), (["dropped"], "dropped"), (["parked"], "parked"), ([], "done")],
)
def test_an_external_step_whose_owner_has_finished(client, tmp_path, statuses, status):
    outside = invented.step("roof", "p", "The roof", "todo", kind="external", external="shed/roof")
    put(tmp_path, invented.record("main", "Main", [invented.phase("p", "P")], [outside]))
    steps = [invented.step(s, "p", s, s) for s in statuses]
    roof = invented.record("roof", "Roof", [invented.phase("p", "P")], steps, finished="2030-04-02T15:20Z")
    put(tmp_path, roof | {"repo": "shed"})
    assert data(client, "/allotment/main")["steps"][0]["status"] == status


def test_nothing_is_sent_twice_while_nothing_changes(client, garden):
    first = client.get(f"{GARDEN}/data.json")
    tag = first.headers["etag"]
    assert client.get(f"{GARDEN}/data.json", headers={"If-None-Match": f"W/{tag}"}).status_code == 304
    store.update(garden, lambda d: changes.log(d, "News"))
    assert client.get(f"{GARDEN}/data.json", headers={"If-None-Match": tag}).status_code == 200


@pytest.mark.parametrize("address", ["/", "/app.js", "/data.json", f"{GARDEN}/", f"{GARDEN}/docs/plan", "/nowhere"])
def test_every_answer_is_locked_down(client, garden, address):
    headers = client.get(address).headers
    policy = headers["content-security-policy"]
    assert "default-src 'none'" in policy
    assert "unsafe" not in policy
    assert "http" not in policy
    assert headers["x-content-type-options"] == "nosniff"


def _versions(html):
    return set(re.findall(r"web/([0-9a-f]{16})/", html))


@pytest.mark.parametrize(
    "address", ["/", f"{GARDEN}/", f"{GARDEN}/docs/plan", f"{GARDEN}/files/", f"{GARDEN}/files/no"]
)
def test_every_page_names_this_version_of_its_files(client, garden, address):
    answer = client.get(address)
    assert answer.headers["cache-control"] == "no-cache"
    if answer.status_code != 307:
        assert _versions(answer.text) == {client.get("/data.json").json()["page"]}
        assert not re.search(r'(?:src|href)="[./]*(?:\w+\.(?:js|css|svg)|diagrams)"', answer.text)


def test_a_version_may_be_kept_for_good_and_no_other_is_served(client, garden):
    version = client.get(f"{GARDEN}/data.json").json()["page"]
    for name in ("app.js", "page.css", "icon.svg", "diagrams"):
        answer = client.get(f"/web/{version}/{name}")
        assert (answer.status_code, answer.headers["cache-control"]) == (200, "max-age=31536000, immutable")
        plain = client.get(f"/{name}")  # As older pages ask for it.
        assert (plain.content, plain.headers["cache-control"]) == (answer.content, "no-cache")
        assert plain.headers["content-security-policy"] == answer.headers["content-security-policy"]
        old = client.get(f"/web/{'0' * 16}/{name}")
        assert (old.status_code, old.headers["cache-control"]) == (404, "no-cache")
    for path in (
        f"/web/{version}/",
        f"/web/{version}/gone.js",
        f"/web/{version}/LICENSES.txt",
        f"/web/{version}/app.js/x",
    ):
        assert client.get(path).status_code == 404


def test_the_worker_is_there_only_while_there_is_something_to_answer(tmp_path):
    def given(name="path-lights", **more):
        client = TestClient(server.create(settings(tmp_path, **more), tmp_path), base_url="http://localhost")
        answer = client.get(f"/allotment/{name}/worker")
        assert (answer.status_code, answer.headers["cache-control"]) == (200, "no-store")
        assert answer.headers["content-type"].startswith("text/javascript")
        assert ("unregister()" in answer.text) != ("respondWith" in answer.text)
        return "respondWith" in answer.text

    data = invented.trying()
    record = put(tmp_path, data)
    put(tmp_path, invented.garden())
    here = {"answering": "this-machine"}
    assert given(**here)
    assert not given()
    assert not given("herb-garden", **here)
    assert not given("gone", **here)
    record.write_text(record.read_text() + "nonsense: 1\n")
    client = TestClient(server.create(settings(tmp_path, **here), tmp_path), base_url="http://localhost")
    assert client.get("/allotment/path-lights/worker").status_code == 503, "a browser then keeps the one it has"
    for ask in data["asks"]:
        ask["state"] = "withdrawn"
    for step in data["steps"]:
        step["status"] = "dropped"
    put(tmp_path, data)
    assert not given(**here)


def _copied(tmp_path, monkeypatch):
    monkeypatch.setattr(own, "FOLDER", Path(shutil.copytree(own.FOLDER, tmp_path / "web")))
    return own.FOLDER


@pytest.mark.parametrize("name", ["app.js", "dom.js", "page.css", "icon.svg", "mermaid/frame.js"])
def test_any_changed_file_makes_another_version(tmp_path, monkeypatch, name):
    folder = _copied(tmp_path, monkeypatch)
    before = own.load().version
    assert own.load().version == before
    (folder / name).write_text((folder / name).read_text() + " ")
    assert own.load().version != before


def test_a_running_server_keeps_to_the_files_it_started_with(tmp_path, garden, monkeypatch):
    """Otherwise an upgrade would put new files under the old address, to be kept for good."""
    folder = _copied(tmp_path, monkeypatch)
    client = TestClient(server.create(settings(tmp_path), tmp_path), base_url="http://localhost")
    address = f"/web/{client.get('/data.json').json()['page']}/app.js"
    before = client.get(address).content
    (folder / "app.js").write_text("other")
    assert client.get(address).content == client.get("/app.js").content == before


@pytest.mark.parametrize("slug", ["pond", "0123456789abcdef"])
def test_a_repo_may_be_called_web(tmp_path, client, slug):
    put(tmp_path, invented.garden() | {"repo": "web", "delivery": slug})
    assert client.get(f"/web/{slug}/").status_code == 200
    assert client.get(f"/web/{slug}/data.json").json()["delivery"] == slug
    assert client.get(f"/web/{slug}/files.json").status_code == 200
    assert client.get(f"/web/{client.get('/data.json').json()['page']}/app.js").status_code == 200


def test_a_failure_is_locked_down_too(tmp_path, garden, monkeypatch):
    monkeypatch.setattr(view, "home", lambda *given: {}["gone"])
    client = TestClient(server.create(settings(tmp_path), tmp_path), base_url="http://localhost")
    answer = client.get("/data.json")
    assert answer.status_code == 500
    assert "default-src 'none'" in answer.headers["content-security-policy"]
    assert "gone" not in answer.text


@pytest.mark.parametrize("address", ["/", f"{GARDEN}/", f"{GARDEN}/docs/plan"])
def test_every_address_sent_is_relative(client, garden, address):
    html = client.get(address).text
    found = re.findall(r'(?:src|href)="([^"]*)"', html)
    assert found
    for link in found:
        assert not re.match(r"/|[a-z]+:", link), link
        if link.endswith((".js", ".css", ".svg")):
            assert client.get(str(client.base_url.join(address).join(link))).status_code == 200


def test_a_missing_slash_is_put_right_with_a_relative_address(client, garden):
    answer = client.get(GARDEN)
    assert (answer.status_code, answer.headers["location"]) == (307, "herb-garden/")


def test_only_known_hosts(tmp_path, garden):
    app = server.create(settings(tmp_path, allowed_hosts=("pages.example",)), tmp_path)
    for host, status in {
        "localhost": 200, "127.0.0.1:8642": 200, "[::1]:8642": 200, "pages.example": 200, "PAGES.example:443": 200,
        "evil.example": 421, "localhost.evil.example": 421,
    }.items():  # fmt: skip
        assert TestClient(app).get("/", headers={"Host": host}).status_code == status, host


def test_looking_is_only_for_this_site(client, garden):
    assert client.post(f"{GARDEN}/looked", headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
    assert client.post(f"{GARDEN}/looked", headers={"Sec-Fetch-Site": "same-origin"}).status_code == 204
    assert client.post("/allotment/nowhere/looked").status_code == 404


# --- When you last looked ----------------------------------------------------------------------------------------


def test_a_visit_ends_after_half_an_hour_away(tmp_path):
    looked = Looked(tmp_path)
    start = datetime(2030, 4, 1, 9, 0, tzinfo=UTC)

    def before(minutes):
        said = looked.before("a/b", start + timedelta(minutes=minutes))
        return said and said[11:16]

    assert before(0) is None
    looked.look("a/b", start)
    assert before(5) is None  # Still the first visit.
    looked.look("a/b", start + timedelta(minutes=20))
    assert before(45) is None
    assert before(60) == "09:20"
    looked.look("a/b", start + timedelta(minutes=60))
    assert before(61) == "09:20"
    assert Looked(tmp_path).before("a/b", start + timedelta(minutes=61))[11:16] == "09:20"


@pytest.mark.parametrize("text", ["", "[]", "{", '{"a/b": 3}', '{"a/b": {"now": "soon", "before": null}}'])
def test_a_spoilt_memory_starts_afresh(tmp_path, text):
    (tmp_path / "looked.json").write_text(text)
    looked = Looked(tmp_path)
    assert looked.before("a/b") is None
    looked.look("a/b")
    assert "a/b" in json.loads((tmp_path / "looked.json").read_text())


def test_a_state_folder_that_cannot_be_written(tmp_path):
    (tmp_path / "file").write_text("")
    Looked(tmp_path / "file" / "state").look("a/b")


# --- Documents ---------------------------------------------------------------------------------------------------


def write(garden, path, content="x"):
    file = garden.parent / path
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_bytes(content if isinstance(content, bytes) else content.encode())
    return file


def show(client, garden, text, name="plan"):
    write(garden, f"docs/{name}.md", text)
    answer = client.get(f"{GARDEN}/docs/{name}")
    assert answer.status_code == 200
    return answer.text


def article(html):
    return html[html.index("<article") : html.index("</article>")]


def publish(garden, delivery, path, *more):
    return delivery.ok("doc", "publish", path, "--record", garden, *more)


def test_markdown(client, garden):
    html = show(
        client,
        garden,
        "# Beds\n\n| a | b |\n|--|--:|\n| 1<br>2 | 2 |\n\n- one\n- [ ] to do\n- [x] done\n\n"
        "`x < y` ~~old~~[^1]\n\n[^1]: A note\n\n"
        "```python\ndef f(): return 1\n```\n\n```nonsense\na < b\n```\n\nSee https://a.example/b.\n",
    )
    for part in (
        '<h1 id="beds">Beds</h1>', '<td class="right narrow">2</td>', "<td>1<br>2</td>", "<li>one</li>",
        "<code>x &lt; y</code>",
        "<s>old</s>", '<a href="#fn1" id="fnref1"', '<li id="fn1"', '<span class="c-key">def</span>', "a &lt; b",
        '<a href="https://a.example/b" rel="noopener noreferrer">https://a.example/b</a>.',
    ):  # fmt: skip
        assert part in html, part
    boxes = re.findall(r"<input ([^>]*)> (to do|done)", html)
    assert [(" ".join(sorted(given.split())), said) for given, said in boxes] == [
        ('disabled="" type="checkbox"', "to do"),
        ('checked="checked" disabled="" type="checkbox"', "done"),
    ]
    assert "style=" not in html


@pytest.mark.parametrize(
    "text",
    [
        "<script>alert(1)</script>",
        "a <script>alert(1)</script> b",
        "<script>\nalert(1)",
        "<style>body { display: none }</style>",
        "<img src=x onerror=alert(1)>",
        "<svg onload=alert(1)><script>alert(1)</script></svg>",
        "<math><mtext><table><mglyph><style><img src=x onerror=alert(1)></style></table></mtext></math>",
        "<iframe src='https://evil.example'></iframe>",
        "<object data=x></object><embed src=x><base href='https://evil.example/'>",
        "<meta http-equiv=refresh content='0;url=//evil.example'>",
        "<form action='https://evil.example'><button>Go</button></form>",
        "<a href='javascript:alert(1)'>x</a>",
        "<a href='java&#10;script:alert(1)'>x</a>",
        "<a href='//evil.example/x'>x</a>",
        "<img src='//evil.example/x.png'><img src='https://evil.example/x.png' srcset='https://evil.example/y.png'>",
        "<div class='wrap note' style='position:fixed' onclick=alert(1)>x</div></article></main>",
        "[x](javascript:alert(1))",
        "[x](data:text/html,<script>alert(1)</script>)",
        "[x](JaVaScRiPt:alert(1))",
        "[x](vbscript:alert(1)) [x](file:///etc/passwd)",
        "<javascript:alert(1)>",
        "![x](https://evil.example/pixel.png)",
        "![x](javascript:alert(1))",
        '[x](https://a.example/"onmouseover="alert(1))',
        '![x"onerror="alert(1)](a.png "x\\" onerror=alert(1)")',
        "```\n</pre><script>alert(1)</script>\n```",
        "```mermaid\n</pre><script>alert(1)</script>\n```",
        '```"onclick=alert(1)\nx\n```',
        "a\n\n[x]: javascript:alert(1)\n[x]",
        "[^1]\n\n[^1]: <img src=x onerror=alert(1)>",
        "# <img src=x onerror=alert(1)>\n## <b onclick=alert(1)>x</b>\n## y",
    ],
)
def test_nothing_in_markdown_can_act(client, garden, text):
    html = show(client, garden, text)
    assert html.count("</article>") == 1
    body = html[
        html.index("<main") if "toc" not in html else html.index('<details class="toc') : html.index("</article>")
    ]
    assert not re.search(r"<(script|style|iframe|object|embed|base|meta|form|button|svg|math)\b", body, re.IGNORECASE)
    for tag in re.findall(r"<[a-z][^>]*>", body, re.IGNORECASE):
        bare = re.sub(r'"[^"]*"', '""', tag)
        assert not re.search(r"\s(on\w+|style|srcset)\b", bare), tag
        assert not re.search(r'class="(?!md|narrow|tw|mermaid|title|toc|card|foot|")', tag), tag
    assert not re.search(r'href="(?!https?:|#|\.\./)', body)
    assert not re.search(r'src="(?!\.\./files/)', body)


def test_words_in_angle_brackets_are_not_lost(client, garden):
    html = show(
        client,
        garden,
        "Run delivery new <slug> --dir <a/b>, if a < b.\n\n<repo>/tmp\n\n<!-- a remark -->\n\n<!-- one\n\nThe end",
    )
    for part in ("delivery new &lt;slug&gt; --dir &lt;a/b&gt;, if a &lt; b", "&lt;repo&gt;/tmp"):
        assert part in html
    assert "a remark" not in html


@pytest.mark.parametrize(
    ("text", "shown"),
    [
        ("<picture><source srcset=b.png><img src=a.png alt=x></picture>", '<img src="../files/docs/a.png" alt="x">'),
        ("<article id=a>\n\ntext\n\n</article>", '<div id="a">\n<p>text</p>\n</div>'),
        ("<nav><a href=a.md>A</a></nav>", "<div><a "),
        ("<header>T</header>\n\nend", "<div>T</div>\n<p>end</p>"),
        ("<font color=red>red</font> <cite>C</cite> <bdi>B</bdi> <big>G</big>", "<p>red C B G</p>"),
        ('<button type="button" data-a="b">One</button><button>Two</button>', "<p> One  Two </p>"),
        ("At <time>12:00</time> and <time datetime=x>13</time>", "<p>At 12:00 and 13</p>"),
        ("<table><colgroup><col width=1></colgroup><tr><td>1</td></tr></table>", "<table><tbody><tr><td>1</td>"),
        ('<label>Area <select id="a"><option value="1">One</option></select></label> end', "<p> Area   end</p>"),
        ("<label>One</label><label>Two</label><img id=a alt=b>", "<p> One  Two </p>"),
        ("<select>\n\n- a\n\n```\ncode\n```\n\n<option>x</option>\n\n</select>\n\nend", "<p>end</p>"),
        ("<svg viewBox='0 0 1 1'>\n<text>in</text>\n\n<g>in</g></svg>\n\nend", "<p>end</p>"),
        ("a <svg><svg><path d=a/></svg>in</svg> b", "<p>a  b</p>"),
        ("<script>\nif (a<b && c>d) '<select>'\n</script>\n\nend", "<p>end</p>"),
        ("<math><mi>x</mi><mo>=</mo><mn>1</mn></math>", "<p>x=1</p>"),
        ('<input type="range"> <input type="text" value="in">end', "<p> end</p>"),
        # A tag with neither attributes nor an end is a word in brackets, even if HTML has one of that name.
        ("Run it at <time> with <label> and <input>.", "at &lt;time&gt; with &lt;label&gt; and &lt;input&gt;."),
        ("From <time> to <time> at <time>12</time>", "From &lt;time&gt; to &lt;time&gt; at 12"),
        ("<select> or <code>", "&lt;select&gt; or &lt;code&gt;"),
        ("one<br>two<wbr>three", "one<br>two<wbr>three"),
    ],
)
def test_html_that_the_page_does_not_allow_leaves_its_text(client, garden, text, shown):
    html = article(show(client, garden, text))
    assert shown in html
    assert "\ncode" not in html
    assert not re.search(r"&lt;(/|\w+ )|\bin\b", html)


@pytest.mark.parametrize(
    "words",
    [
        "<base branch>", "<main checkout>", "<time zone>", "<data dir>", "<object id>", "<menu item>",
        "<label or 5 MHz>", "<head>", "<body>", "<html>", "<option>", "<li>", "<p>", "<td>", "<col>", "<thead>",
        "<br tag>", "</div>", "</p>", "<title or name>", "<a href>", "<input>", "<time when x = 5>", "<option/>",
        "<script>", "<select or type>",
    ],
)  # fmt: skip
def test_words_that_are_also_names_of_html_are_shown(client, garden, words):
    html = article(show(client, garden, f"Run it with {words} here.\n\nOr {words}\n\n{words}\n\nThe end"))
    shown = escape(words)
    assert f"Run it with {shown} here." in html
    assert html.count(shown) == 3
    assert "The end" in html


def test_a_tag_that_is_clearly_one_is_not_shown(client, garden):
    text = "a<br>b<br/>c</br>d<hr>e<wbr>f\n\n<font color=red>g <basefont size = '3'>h <p align=center>i"
    html = article(show(client, garden, text))
    assert "&lt;" not in html
    assert re.sub(r"<[^>]*>|\s", "", html).endswith("abcdefghi")


def test_links_between_notes(client, garden):
    write(garden, "reports/soil.md", "# Soil\n\n[plan](../docs/plan.md#why) [home](.) [beds](../docs/beds.md)")
    html = article(
        show(
            client,
            garden,
            "[a](../reports/soil.md#clay%20soil) [b](checks.md) [c](#here) [d](../../../x.md) [e](https://a.example/)",
        )
    )
    found = re.findall(r'href="([^"]*)"', html)
    assert found == ["../files/reports/soil.md#clay%20soil", "../files/docs/checks.md", "#here", "https://a.example/"]
    soil = client.get(f"{GARDEN}/files/reports/soil.md")
    assert '<h1 id="soil">Soil</h1>' in soil.text
    assert 'href="../../files/docs/plan.md#why"' in soil.text
    # A published document has one address, and the browser takes the `#why` along.
    answer = client.get(f"{GARDEN}/files/docs/checks.md")
    assert (answer.status_code, answer.headers["location"]) == (307, "../../docs/checks")
    assert client.get(f"{GARDEN}/files/reports").headers["location"] == "reports/"
    assert 'href="soil.md"' in client.get(f"{GARDEN}/files/reports/").text


def test_a_link_to_the_folder_itself_leads_to_the_page(client, garden):
    html = article(show(client, garden, "[files](..) [too](../) [reports](../reports)"))
    for address in re.findall(r'href="([^"]*)"', html)[:2]:
        answer = client.get(str(client.base_url.join(f"{GARDEN}/docs/plan").join(address)))
        there = client.base_url.join(f"{GARDEN}/files/").join(answer.headers["location"])
        assert (answer.status_code, str(there)) == (307, f"http://localhost{GARDEN}/#documents")


def test_one_title_and_the_contents(client, garden):
    html = show(client, garden, "# Another title\n\n## One\n\n### In one\n\n## `Two` & *three*\n\n## One\n")
    assert html.count("<h1") == 1
    contents = re.search(r'<details class="toc">.*?</details>', html)[0]
    assert re.findall(r'<a href="(.*?)">(.*?)</a>', contents) == [
        ("#one", "One"), ("#two--three", "Two &amp; three"), ("#one-1", "One")
    ]  # fmt: skip
    for name in ("one", "two--three", "one-1"):
        assert f'id="{name}"' in html
    html = show(client, garden, "Only words\n\n## One")
    assert '<h1 class="title">Garden plan</h1>' in html
    assert "toc" not in html


def test_what_a_document_says_about_itself(client, garden):
    assert "allotment · Test plan · version 1 · waiting for you<" in client.get(f"{GARDEN}/docs/checks").text
    assert "allotment · Plan · version 2 · for agents<" in client.get(f"{GARDEN}/docs/beds").text
    assert "allotment · Design · version 1 · approved<" in client.get(f"{GARDEN}/docs/plan").text


def test_a_document_that_changed_after_publishing_says_so(garden, client):
    file = garden.parent / "docs/plan.md"
    said = "has changed since version 1 was published"
    old = "sha256:" + "0" * 64
    garden.write_text(garden.read_text().replace("path: docs/plan.md", f"path: docs/plan.md\n    hash: {old}"))
    assert said in client.get(f"{GARDEN}/docs/plan").text
    garden.write_text(garden.read_text().replace(old, f"sha256:{hashlib.sha256(file.read_bytes()).hexdigest()}"))
    assert said not in client.get(f"{GARDEN}/docs/plan").text


def test_versions(client, garden, delivery):
    write(garden, "docs/soil.md", "# Soil one\n\n![Clay](../shots/clay.png)\n")
    write(garden, "shots/clay.png", "first")
    publish(garden, delivery, "docs/soil.md", "--step", "layout", "--kind", "report", "--state", "approved")
    assert "Versions" not in client.get(f"{GARDEN}/docs/soil").text
    write(garden, "shots/clay.png", "second")
    publish(garden, delivery, "docs/soil.md")
    write(garden, "docs/soil.md", "# Soil three")
    publish(garden, delivery, "docs/soil.md")
    write(garden, "docs/soil.md", "# Soil, being written")

    latest = client.get(f"{GARDEN}/docs/soil").text
    assert "Soil three" in latest
    assert 'You approved <a href="../docs/soil/v1">version 1</a>; this is version 3.' in latest
    assert 'changed since version 3 was published. <a href="../files/docs/soil.md?now">' in latest
    assert "Soil, being written" in client.get(f"{GARDEN}/files/docs/soil.md?now").text
    assert re.findall(r'<a href="(\.\./docs/soil[^"]*)">\d', latest) == ["../docs/soil/v1", "../docs/soil/v2"]

    for number, content, state in ((1, b"first", "approved"), (2, b"second", "an earlier version")):
        old = client.get(f"{GARDEN}/docs/soil/v{number}").text
        assert "Soil one" in old
        assert f"version {number} · {state}<" in old
        assert f'This is version {number}. The latest is <a href="../../docs/soil">version 3</a>.' in old
        picture = re.search(r'<img src="([^"]*)"', old)[1]
        assert picture == f"../../docs/soil/v{number}/shots/clay.png"
        answer = client.get(str(client.base_url.join(f"{GARDEN}/docs/soil/v{number}").join(picture)))
        assert (answer.content, answer.headers["content-type"]) == (content, "image/png")
    assert client.get(f"{GARDEN}/docs/soil/v3").status_code == 200
    for gone in ("v4", "v0", "v1/shots/none.png", "v1/docs/soil.md", "v1/%2e%2e/about.json", "vx"):
        assert client.get(f"{GARDEN}/docs/soil/{gone}").status_code == 404, gone


def test_a_version_without_a_copy(client, garden, delivery):
    """Published by a command that kept none."""
    assert client.get(f"{GARDEN}/docs/beds/v2").status_code == 200
    html = client.get(f"{GARDEN}/docs/beds").text
    assert "You approved version 1; this is version 2." in html
    assert client.get(f"{GARDEN}/docs/beds/v1").status_code == 404


def test_documents_that_cannot_be_shown(client, garden, tmp_path, monkeypatch):
    file = garden.parent / "docs/plan.md"
    monkeypatch.setattr(documents, "LARGEST", 5)
    assert "too large" in client.get(f"{GARDEN}/docs/plan").text
    file.unlink()
    assert "has gone" in client.get(f"{GARDEN}/docs/plan").text
    (tmp_path / "secret.md").write_text("hidden")
    file.symlink_to(tmp_path / "secret.md")
    html = client.get(f"{GARDEN}/docs/plan").text
    assert "outside the delivery" in html
    assert "hidden" not in html
    file.unlink()
    file.symlink_to(file.name)
    assert "has gone" in client.get(f"{GARDEN}/docs/plan").text
    file.unlink()
    file.write_text("Hi")
    with monkeypatch.context() as patch:
        patch.setattr(documents.Renderer, "render", lambda *given, **more: {}["gone"])
        assert "can&#x27;t show this file" in client.get(f"{GARDEN}/docs/plan").text
    garden.write_text(garden.read_text().replace("docs/plan.md", "docs/plan.pdf"))
    assert "can&#x27;t show .pdf files" in client.get(f"{GARDEN}/docs/plan").text
    garden.write_text(garden.read_text().replace("docs/plan.pdf", ".env.md"))
    write(garden, ".env.md", "hush")
    html = client.get(f"{GARDEN}/docs/plan").text
    assert "isn&#x27;t shown" in html
    assert "hush" not in html
    assert client.get(f"{GARDEN}/docs/nothing").status_code == 404


@pytest.mark.parametrize("path", ["src/a.md", "clone/a.md", "clone/a.html"])
def test_a_document_that_lies_in_code_is_not_shown(client, garden, path):
    """An older command let such a one be published."""
    write(garden, path, "hush")
    write(garden, "clone/.git/HEAD")
    garden.write_text(garden.read_text().replace("docs/plan.md", path))
    html = client.get(f"{GARDEN}/docs/plan").text
    assert "in a clone or a folder of code" in html
    assert "hush" not in html
    assert client.get(f"{GARDEN}/docs/plan?frame").status_code == 404


def test_plain_text(client, garden):
    garden.write_text(garden.read_text().replace("docs/plan.md", "docs/plan.yaml"))
    write(garden, "docs/plan.yaml", "a: <b>\n")
    assert (
        '<pre class="plain" tabindex="0"><span class="c-key">a</span>: &lt;b&gt;\n</pre>'
        in client.get(f"{GARDEN}/docs/plan").text
    )


# --- How much a document may take ----------------------------------------------------------------------------------


def test_a_document_that_takes_too_long_is_shown_as_text(client, garden, monkeypatch):
    monkeypatch.setattr(documents, "SECONDS", 0.7)
    text = "<b>Awkward</b> " + "[a](" * 200_000
    start = time.monotonic()
    html = show(client, garden, text)
    assert time.monotonic() - start < 5
    assert "too much to lay out" in html
    assert "&lt;b&gt;Awkward&lt;/b&gt;" in html
    monkeypatch.setattr(documents.Renderer, "_run", lambda job: pytest.fail("asked again"))
    assert "too much to lay out" in show(client, garden, text)


def test_a_document_that_gets_too_long_is_shown_as_text(client, garden, monkeypatch):
    monkeypatch.setattr(documents, "LARGEST_PAGE", 50)
    assert "too much to lay out" in show(client, garden, "* a\n" * 20)


@pytest.mark.parametrize(
    "deep", [lambda n: "> " * n, lambda n: "".join(f"{'  ' * k}- {k}\n" for k in range(n)) + "  " * n]
)
def test_no_text_is_lost_in_deep_lists_and_quotes(client, garden, deep):
    for levels in (9, 21, 40, 49, 50, 98, 99, 100, 101, 400):
        html = show(client, garden, deep(levels) + "lastword")
        assert "lastword" in html, levels
        assert "too much to lay out" not in html or levels > 40, levels
    assert "too much to lay out" in html


def test_a_document_that_needs_too_much_memory_is_shown_as_text(client, garden, monkeypatch):
    run = "import json, sys; job = json.load(sys.stdin); print('MemoryError', file=sys.stderr); sys.exit(1)"
    right = subprocess.Popen
    monkeypatch.setattr(subprocess, "Popen", lambda command, **more: right([sys.executable, "-c", run], **more))
    assert "too much to lay out" in show(client, garden, "Words")


def test_other_pages_do_not_wait_for_an_awkward_document(client, garden, monkeypatch):
    monkeypatch.setattr(documents, "SECONDS", 6)
    write(garden, "docs/plan.md", ("[a](" * 25 + "\n") * 19_000)
    waiting = threading.Thread(target=client.get, args=(f"{GARDEN}/docs/plan",))
    waiting.start()
    slowest = 0.0
    while waiting.is_alive():
        start = time.monotonic()
        assert client.get(f"{GARDEN}/docs/beds").status_code == 200
        assert client.get(f"{GARDEN}/data.json").status_code == 200
        slowest = max(slowest, time.monotonic() - start)
    assert slowest < 2


def test_awkward_documents_hold_up_nobody_else(tmp_path, client, garden, monkeypatch):
    """More of them at once than are laid out at once, and more than may wait."""
    monkeypatch.setattr(documents, "SECONDS", 3)
    monkeypatch.setattr(documents, "MOST_WAITING", 5)
    pond = put(tmp_path, invented.settled() | {"delivery": "pond", "title": "Dig a pond"})
    for n in range(7):
        write(pond, f"awkward/{n}.md", f"{n}\n" + ("[a](" * 25 + "\n") * 19_000)
    said = []
    waiting = [
        threading.Thread(target=lambda n=n: said.append(client.get(f"/allotment/pond/files/awkward/{n}.md").text))
        for n in range(7)
    ]
    for thread in waiting:
        thread.start()
    time.sleep(0.5)
    write(garden, "docs/plan.md", "# Small " + "word " * 5_000)
    start = time.monotonic()
    assert '<h1 id="small-' in client.get(f"{GARDEN}/docs/plan").text
    assert client.get(f"{GARDEN}/data.json").status_code == 200
    assert time.monotonic() - start < 3
    assert any(thread.is_alive() for thread in waiting)
    for thread in waiting:
        thread.join()
    assert sum("Reload to try again" in text for text in said) == 2
    assert sum("too much to lay out" in text for text in said) == 5


def test_a_text_is_laid_out_once(monkeypatch):
    runs = []

    def run(job):
        runs.append(job["path"])
        time.sleep(0.1)
        return {"html": "x" * 10}

    renderer = documents.Renderer()
    monkeypatch.setattr(documents.Renderer, "_run", staticmethod(run))
    at_once = [threading.Thread(target=renderer.render, kwargs={"path": "a", "text": ""}) for _ in range(5)]
    for thread in at_once:
        thread.start()
    for thread in at_once:
        thread.join()
    assert runs == ["a"]
    monkeypatch.setattr(documents, "REMEMBERED", 25)
    for path in ("b", "a", "c", "a", "b"):
        renderer.render(path=path, text="")
    assert runs == ["a", "b", "c", "b"]


# --- Other files -------------------------------------------------------------------------------------------------


def test_other_files_are_listed(client, garden, delivery):
    for path in ("notes.md", "reports/a.md", "reports/b/c.png", ".env", "run.py", "clone/README.md", "clone/.git/HEAD"):
        write(garden, path)
    found = client.get(f"{GARDEN}/files.json").json()
    assert found == {"files": ["notes.md"], "folders": [["reports", 2]]}
    html = client.get(f"{GARDEN}/files/reports/").text
    assert re.findall(r'class="doc" href="([^"]*)"', html) == ["b/", "a.md"]
    assert 'href="c.png"' in client.get(f"{GARDEN}/files/reports/b/").text


@pytest.mark.parametrize("swapped", ["file", "folder"])
@pytest.mark.parametrize(
    ("address", "path"),
    [
        ("files/loose/a.md", "loose/a.md"),
        ("files/loose/a.png", "loose/a.png"),
        ("files/loose/a.html?frame", "loose/a.html"),
        ("files/loose/b.html?frame", "loose/b.css"),
        ("docs/plan", "docs/plan.md"),
        ("docs/soil/v1", ".versions/soil/1/files/loose/soil.md"),
        ("docs/soil/v1/loose/a.png", ".versions/soil/1/files/loose/a.png"),
    ],
)
def test_a_file_swapped_for_a_link_while_it_is_served(
    client, garden, delivery, tmp_path, monkeypatch, address, path, swapped
):
    """Between looking at where a path leads and opening it."""
    write(garden, "loose/a.png")
    write(garden, "loose/a.md")
    write(garden, "loose/a.html")
    write(garden, "loose/b.css")
    write(garden, "loose/b.html", "<link rel=stylesheet href=b.css>")
    write(garden, "loose/soil.md", "![A](a.png)")
    publish(garden, delivery, "loose/soil.md", "--step", "layout", "--kind", "report")
    file = garden.parent / path
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / file.name).write_text("hush")
    assert client.get(f"{GARDEN}/{address}").status_code == 200
    right, swaps = files.opened, []

    def opened(real):
        if real == file and not swaps:
            swaps.append(real)
            harmed = file if swapped == "file" else file.parent
            harmed.rename(harmed.with_name("aside"))
            harmed.symlink_to(outside / file.name if swapped == "file" else outside)
        return right(real)

    monkeypatch.setattr(files, "opened", opened)
    text = client.get(f"{GARDEN}/{address}").text
    assert swaps
    assert "hush" not in text
    assert base64.b64encode(b"hush").decode() not in text


def test_nothing_else_is_served(client, garden, tmp_path):
    (tmp_path / "outside").mkdir()
    (tmp_path / "outside/hush.md").write_text("hush")
    for path in (
        ".env",
        ".hidden/a.md",
        "secrets.json",
        "run.py",
        "clone/README.md",
        "clone/.git/HEAD",
        "src/a.md",
        "key.pem",
    ):
        write(garden, path, "hush")
    (garden.parent / "out").symlink_to(tmp_path / "outside")
    (garden.parent / "out.md").symlink_to(tmp_path / "outside/hush.md")
    for path in (
        ".env", ".hidden/a.md", "secrets.json", "run.py", "clone/README.md", "clone/.git/HEAD", "clone/", "clone",
        "src/a.md", "key.pem", "out.md", "out/hush.md", "out/", "%2e%2e/%2e%2e/%2e%2e/outside/hush.md",
        "docs/..%2f..%2f..%2f..%2foutside%2fhush.md",
        "%2fetc%2fpasswd", "/etc/passwd", "a%00.md", ".versions/", ".delivery.yaml.lock", "x" * 3000 + ".md",
    ):  # fmt: skip
        answer = client.get(f"{GARDEN}/files/{path}")
        assert answer.status_code == 404, path
        assert "hush" not in answer.text.replace("hush.md", "")


def test_pictures_and_recordings(client, garden):
    write(garden, "a b.svg", "<svg xmlns='http://www.w3.org/2000/svg'><script>alert(1)</script></svg>")
    write(garden, "hum.mp3", "0123456789")
    answer = client.get(f"{GARDEN}/files/a%20b.svg")
    assert answer.headers["content-type"] == "image/svg+xml"
    assert answer.headers["content-security-policy"].startswith("sandbox; default-src 'none'")
    assert client.get(f"{GARDEN}/files/a%20b.svg", headers={"If-None-Match": answer.headers["etag"]}).status_code == 304
    part = client.get(f"{GARDEN}/files/hum.mp3", headers={"Range": "bytes=2-4"})
    assert (part.status_code, part.content) == (206, b"234")


def test_a_mock_up_is_sealed_with_its_parts_inside(client, garden, delivery):
    write(garden, "mock/look.css", "a { background: url('back.png') } b { background: url(look.css) }")
    write(garden, "mock/back.png", "picture")
    write(garden, "mock/act.js", "act()")
    write(garden, "secret.js", "hush")
    page = """<!doctype html><head><link rel="stylesheet" href="look.css"></head><img src=back.png alt="x">
        <script src='act.js'></script><script src="../run.sh"></script>
        <img src="https://a.example/x.png"><a href="look.md">x</a>"""
    write(garden, "mock/page.html", page)
    publish(garden, delivery, "mock/page.html", "--step", "layout", "--kind", "mock-up")
    html = client.get(f"{GARDEN}/docs/page").text
    assert '<iframe class="mock" src="?frame" sandbox="allow-scripts"' in html
    for address in (f"{GARDEN}/docs/page?frame", f"{GARDEN}/docs/page/v1?frame"):
        frame = client.get(address)
        policy = frame.headers["content-security-policy"]
        assert policy.startswith("sandbox allow-scripts; default-src 'none'")
        assert "allow-same-origin" not in policy
        assert "'self'" not in policy.replace("frame-ancestors 'self'", "")
        assert 'src="data:text/javascript;base64,YWN0KCk="' in frame.text
        assert frame.text.count('src="data:image/png;base64,cGljdHVyZQ=="') == 1
        styles = base64.b64decode(re.search(r'href="data:text/css;base64,([^"]*)"', frame.text)[1]).decode()
        assert styles == "a { background: url(data:image/png;base64,cGljdHVyZQ==) } b { background: url(look.css) }"
        assert 'src="../run.sh"' in frame.text
        # In a tab of its own it could go anywhere, so whoever opens it there gets a page around it.
        answer = client.get(address, headers={"Sec-Fetch-Dest": "document"})
        assert (answer.status_code, answer.headers["location"]) == (307, "?alone")
        alone = client.get(address.replace("?frame", "?alone"))
        assert alone.text.count('<iframe class="mock" src="?frame" sandbox="allow-scripts"') == 1
        assert "act()" not in alone.text
        assert "frame-src 'self'" in alone.headers["content-security-policy"]
    for path in ("docs/plan?frame", "docs/plan?alone", "files/mock/act.js"):
        assert client.get(f"{GARDEN}/{path}").status_code == 404


def test_the_licences_are_those_of_the_script():
    """The versions that the script itself gives, and its checksum, stand in the list."""
    folder = Path(page.__file__).parent / "web/mermaid"
    script, licences = (folder / "mermaid.min.js").read_bytes(), (folder / "LICENSES.txt").read_text()
    assert f"sha256 {hashlib.sha256(script).hexdigest()}\n" in licences
    purifier = re.search(rb"DOMPurify (\d+\.\d+\.\d+)|version ?= ?[\"'](3\.\d+\.\d+)[\"']", script)
    assert f"\ndompurify {next(filter(None, purifier.groups())).decode()} " in licences
    for name, version in re.findall(r"^(cytoscape|katex) ([\d.]+)", licences, re.MULTILINE):
        assert re.search(rb"[\"'`]" + re.escape(version).encode() + rb"[\"'`]", script), name


# --- Settings and the command ------------------------------------------------------------------------------------


def test_settings_from_the_file_and_the_environment(tmp_path):
    file = tmp_path / "config.toml"
    file.write_text('records = ["/code/*/tmp/*"]\nport = 9001\nquiet-hours = 0.5\nallowed-hosts = ["a.example"]\n')
    env = {"DELIVERY_CONFIG": str(file), "DELIVERY_PORT": "9002", "XDG_STATE_HOME": "/state"}
    found = Settings.load(env | {"DELIVERY_RECORDS": os.pathsep.join(["/a/*", "/b/*"])})
    assert (found.records, found.port, found.quiet_hours) == (("/a/*", "/b/*"), 9002, 0.5)
    assert (found.allowed_hosts, found.state) == (("a.example",), "/state/delivery")
    assert (Settings().host, Settings.load({"DELIVERY_CONFIG": str(file)}).records) == ("127.0.0.1", ("/code/*/tmp/*",))


@pytest.mark.parametrize("text", ['port = "x"', "port = 0", "port = true", "records = 'x'", "quiet-hours = -1"])
def test_bad_page_settings(tmp_path, text):
    (tmp_path / "c.toml").write_text(text)
    with pytest.raises(Refused, match=r"c\.toml: `"):
        Settings.load({"DELIVERY_CONFIG": str(tmp_path / "c.toml")})
    with pytest.raises(Refused, match="DELIVERY_PORT must be a number"):
        Settings.load({"DELIVERY_PORT": "x"})


def test_serve_without_the_extra_says_how_to_get_it(delivery, repo, monkeypatch):
    monkeypatch.setitem(sys.modules, "fastapi", None)
    monkeypatch.delitem(sys.modules, "delivery_pages.page.server")
    monkeypatch.delattr(page, "server")
    assert "delivery-pages[page]" in delivery.refused("serve")


def test_the_command_does_not_load_the_page():
    code = (
        "import sys, delivery_pages.cli; print([m for m in sys.modules if m.split('.')[0] in ('fastapi', 'uvicorn')])"
    )
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True, cwd=Path.cwd())
    assert done.stdout.strip() == "[]"
