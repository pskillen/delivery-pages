"""What the page's server finds, sends and refuses. Nothing here needs a browser."""

import hashlib
import json
import os
import re
import subprocess
import sys
import threading
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import invented
import pytest

pytest.importorskip("fastapi", reason="needs `uv sync --extra page`")
from fastapi.testclient import TestClient
from serving import put, settings

from delivery_pages import changes, page, store
from delivery_pages.page import documents, records, server, view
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


def show(client, garden, text, name="plan"):
    (garden.parent / f"docs/{name}.md").write_text(text)
    answer = client.get(f"{GARDEN}/docs/{name}")
    assert answer.status_code == 200
    return answer.text


def test_markdown(client, garden):
    html = show(client, garden, "# Beds\n\n| a | b |\n|--|--:|\n| 1 | 2 |\n\n- one\n\n`x < y`\n")
    for part in ("<h1>Beds</h1>", '<td class="right">2</td>', "<li>one</li>", "<code>x &lt; y</code>"):
        assert part in html
    assert "style=" not in html


@pytest.mark.parametrize(
    "text",
    [
        "<script>alert(1)</script>",
        "<img src=x onerror=alert(1)>",
        "[x](javascript:alert(1))",
        "[x](data:text/html,<script>alert(1)</script>)",
        "[x](JaVaScRiPt:alert(1))",
        "<javascript:alert(1)>",
        "![x](https://evil.example/pixel.png)",
        '[x](https://a.example/"onmouseover="alert(1))',
        "```\n</pre><script>alert(1)</script>\n```",
        "a\n\n[x]: javascript:alert(1)\n[x]",
    ],
)
def test_nothing_in_markdown_can_act(client, garden, text):
    html = show(client, garden, text)
    body = html[html.index("<article") :]
    assert not re.search(r"<(script|img|iframe|object)\b", body, re.IGNORECASE)
    assert not re.search(r"<[^>]*\son\w+=", body.replace("&quot;", ""))
    assert not re.search(r'href="(?!https?:)', body)


def test_links_to_other_sites_work_and_others_are_text(client, garden):
    html = show(client, garden, "[out](https://a.example/b?c=1&d=2) and [near](other.md)")
    assert '<a href="https://a.example/b?c=1&amp;d=2" rel="noopener noreferrer">out</a> and near' in html


def test_a_document_that_changed_after_publishing_says_so(garden, client):
    file = garden.parent / "docs/plan.md"
    said = "has changed since version 1 was published"
    old = "sha256:" + "0" * 64
    garden.write_text(garden.read_text().replace("path: docs/plan.md", f"path: docs/plan.md\n    hash: {old}"))
    assert said in client.get(f"{GARDEN}/docs/plan").text
    garden.write_text(garden.read_text().replace(old, f"sha256:{hashlib.sha256(file.read_bytes()).hexdigest()}"))
    assert said not in client.get(f"{GARDEN}/docs/plan").text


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
        patch.setattr(documents._MARKDOWN, "render", lambda *given: {}["gone"])
        assert "can&#x27;t show this file" in client.get(f"{GARDEN}/docs/plan").text
    garden.write_text(garden.read_text().replace("docs/plan.md", "docs/plan.html"))
    assert "can&#x27;t show .html files yet" in client.get(f"{GARDEN}/docs/plan").text
    assert client.get(f"{GARDEN}/docs/nothing").status_code == 404


def test_plain_text(client, garden):
    garden.write_text(garden.read_text().replace("docs/plan.md", "docs/plan.txt"))
    (garden.parent / "docs/plan.txt").write_text("a <b> c")
    assert "<pre>a &lt;b&gt; c</pre>" in client.get(f"{GARDEN}/docs/plan").text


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
