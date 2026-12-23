"""An open page and a server that has been upgraded, in a real browser."""

# ruff: noqa: RUF001

import json
import re
import shutil
from contextlib import contextmanager
from pathlib import Path

import invented
import pytest
from serving import proxied, put, running, settings
from test_testing import LIST, Session

from delivery_pages.page import own

pytestmark = pytest.mark.browser
sync_api = pytest.importorskip("playwright.sync_api", reason="needs `uv sync --group browser`")

LINE = "There is a new version of this page."


class Upgrades:
    """A server whose page can be replaced by one with a changed script, at the same address."""

    def __init__(self, tmp_path, tab, monkeypatch):
        self.tab, self.root, self.monkeypatch = tab, tmp_path, monkeypatch
        self.made = 0
        self.port = 0
        self.loads = []
        self.given = {"answering": "this-machine"}
        self.record = put(tmp_path, invented.trying())
        tab.on("load", lambda page: self.loads.append(page.url))

    @contextmanager
    def server(self):
        """Each script says which one it is."""
        self.made += 1
        folder = Path(shutil.copytree(own.FOLDER, self.root / f"web{self.made}"))
        script = folder / "app.js"
        script.write_text(
            re.sub(r"\n//! .*", "", script.read_text()) + f"\n//! \ndocument.body.dataset.made = {self.made};\n"
        )
        self.monkeypatch.setattr(own, "FOLDER", folder)
        with running(settings(self.root, **self.given), self.port) as self.port:
            yield
        self.tab.said[:] = [line for line in self.tab.said if not line.startswith("Failed to load resource")]

    @property
    def phone(self):
        return Session(self.tab, self.record, f"http://localhost:{self.port}/allotment/path-lights/")

    def runs(self, made):
        self.tab.locator(f"body[data-made='{made}']").wait_for()

    def stays(self, made):
        """The page has heard of the new one, says so, and doesn't change."""
        self.tab.locator(".newer").get_by_text(LINE).wait_for()
        loads = len(self.loads)
        self.tab.wait_for_timeout(3500)
        self.runs(made)
        assert len(self.loads) == loads


@pytest.fixture
def upgrades(tmp_path, tab, monkeypatch):
    yield Upgrades(tmp_path, tab, monkeypatch)
    tab.goto("about:blank")
    tab.said[:] = [line for line in tab.said if not line.startswith("Failed to load resource")]


@pytest.mark.parametrize(
    ("address", "words"), [("", "2 things for you"), ("allotment/path-lights/", "Lights along the path")]
)
def test_an_open_page_takes_the_new_version_by_itself(upgrades, address, words):
    tab = upgrades.tab
    with upgrades.server():
        tab.goto(f"http://localhost:{upgrades.port}/{address}")
        upgrades.runs(1)
        tab.get_by_text(words).first.wait_for()
        tab.wait_for_timeout(3500)
        assert len(upgrades.loads) == 1, "no reload without a reason"
    with upgrades.server():
        upgrades.runs(2)
        tab.get_by_text(words).first.wait_for()
        tab.wait_for_timeout(3500)
        assert len(upgrades.loads) == 2
        assert tab.locator(".newer").count() == 0
    with upgrades.server():  # And the time after that.
        upgrades.runs(3)


def test_the_new_version_shows_the_same_place(upgrades):
    tab = upgrades.tab
    put(upgrades.root, invented.garden())
    tab.set_viewport_size({"width": 390, "height": 500})
    with upgrades.server():
        tab.goto(f"http://localhost:{upgrades.port}/allotment/herb-garden/#phases")
        design = tab.get_by_role("button", name="Design")
        design.click()
        tab.get_by_text("Heavy clay, so the beds must be raised.").wait_for()
        tab.evaluate("scrollTo(0, 250)")
        seen = design.bounding_box()
    with upgrades.server():
        upgrades.runs(2)
        tab.get_by_text("Heavy clay, so the beds must be raised.").wait_for()
        tab.wait_for_timeout(300)
        assert tab.evaluate("scrollY") == 250
        assert design.bounding_box() == seen
        tab.evaluate("scrollTo(0, 0)")
        tab.reload()  # That was for once.
        tab.get_by_role("button", name="Design").wait_for()
        assert tab.evaluate("scrollY") == 0


def test_selected_text_stays_selected(upgrades):
    tab = upgrades.tab
    with upgrades.server():
        upgrades.phone.open()
        tab.get_by_text("Saved on this phone").wait_for()  # Otherwise the server may stop while that is under way.
        tab.evaluate("getSelection().selectAllChildren(document.querySelector('h1'))")
    with upgrades.server():
        upgrades.stays(1)
        assert tab.evaluate("String(getSelection())").strip() == "Lights along the path"


def test_not_in_the_middle_of_a_session(upgrades):
    tab = upgrades.tab
    with upgrades.server():
        phone = upgrades.phone
        phone.start()
        phone.tap("All yes")
        phone.on("Does the gate stick?")
        phone.status("✓ Sent")
        tab.context.set_offline(True)
        phone.tap("No")
        phone.on("How many lamps are lit?")
        phone.status("1 not sent yet")
        box = tab.locator(".typed input")
        box.fill("61")
    with upgrades.server():
        with phone.answered_by("answers"):
            tab.context.set_offline(False)
            upgrades.stays(1)
            assert box.input_value() == "61"
            assert tab.evaluate("document.activeElement.name") == "answer"
            assert tab.locator("p[role=status]").count() == 1
            phone.tap("Reload")
            upgrades.runs(2)
            phone.on("How many lamps are lit?")
            assert box.input_value() == "61"
            phone.status("1 not sent yet")
            assert tab.locator(".newer").count() == 0
        phone.status("✓ Sent")
        assert phone.answers() == {"q1.front": "Yes", "q1.back": "Yes", "q2": "No"}


def test_an_ok_waits_again_when_the_line_moves_it(upgrades):
    tab = upgrades.tab
    tab.set_viewport_size({"width": 360, "height": 640})
    yes = tab.get_by_role("button", name="Yes, go ahead")
    with upgrades.server():
        upgrades.phone.open("#test/merge/q1")
        sync_api.expect(yes).to_be_enabled()
        before = yes.bounding_box()
    with upgrades.server():
        tab.locator(".newer").wait_for()
        assert yes.is_disabled()
        assert yes.bounding_box()["y"] > before["y"]
        sync_api.expect(yes).to_be_enabled()


def test_what_was_typed_and_not_saved_keeps_the_page(upgrades):
    """Also after leaving the question. Without it, leaving the session is a good moment."""
    tab = upgrades.tab
    with upgrades.server():
        phone = upgrades.phone
        phone.open("#test/lights/q3")
        phone.tap("Yes, start")
        phone.on("How many lamps are lit?")
        tab.locator(".typed input").fill("61")
    with upgrades.server():
        upgrades.stays(1)
        phone.link("‹ Overview")
        tab.locator(".go").wait_for()
        upgrades.stays(1)
        tab.go_back()
        phone.on("How many lamps are lit?")
        tab.locator(".typed input").fill("")
        phone.link("‹ Overview")
        upgrades.runs(2)
        assert len(upgrades.loads) == 2


def test_not_while_a_drawer_is_open(upgrades):
    tab = upgrades.tab
    with upgrades.server():
        upgrades.phone.open()
        tab.get_by_role("button", name="Try the lights").first.click()
        tab.locator("dialog[open]").wait_for()
    with upgrades.server():
        upgrades.stays(1)
        assert tab.locator("dialog[open] .newer").get_by_role("button", name="Reload").is_visible()
        tab.set_viewport_size({"width": 360, "height": 400})
        tab.get_by_role("button", name="Close", exact=True).click()
        upgrades.runs(2)
        assert len(upgrades.loads) == 2


def test_a_page_that_comes_back_old_reloads_once(upgrades):
    """Something in between keeps giving out the old page."""
    tab = upgrades.tab
    tab.add_init_script("delete Navigator.prototype.serviceWorker")  # What a worker asks for doesn't come by `route`.
    kept = {}
    with upgrades.server():
        phone = upgrades.phone
        kept[phone.url] = tab.request.get(phone.url)
        phone.open()
        version = phone.data()["page"]
        for name in own.load().files:
            address = f"http://localhost:{upgrades.port}/web/{version}/{name}"
            kept[address] = tab.request.get(address)
        kept = {address: (answer.body(), answer.headers) for address, answer in kept.items()}

    def serve(body, headers):
        return lambda route: route.fulfill(body=body, headers=headers)

    for address, (body, headers) in kept.items():
        tab.route(address, serve(body, headers))
    with upgrades.server():
        tab.locator(".newer").wait_for()
        assert len(upgrades.loads) == 2
        upgrades.stays(1)
        phone.tap("Reload")  # That can always be tried again, and still doesn't go round.
        tab.wait_for_timeout(500)
        upgrades.stays(1)
        assert len(upgrades.loads) == 3
        tab.unroute_all()


def test_two_servers_that_take_turns(upgrades):
    """Each version gets one try, whatever the order they come in."""
    tab = upgrades.tab
    turn = []

    def answer(route):
        real = route.fetch()
        turn.append(1)
        route.fulfill(response=real, body=json.dumps(real.json() | {"page": "ab"[len(turn) % 2] * 16}))

    with upgrades.server():
        tab.route("**/data.json", answer)
        upgrades.phone.open()
        tab.wait_for_timeout(8000)
        assert len(turn) > 4
        assert len(upgrades.loads) == 3
        tab.unroute_all()


def test_without_storage_nothing_is_lost(upgrades):
    """Answers that only this page holds would go with it, and it couldn't remember that it has tried."""
    tab = upgrades.tab
    refuse = "Storage.prototype.setItem = () => { throw new Error('full'); };"
    tab.add_init_script(refuse)
    with upgrades.server():
        phone = upgrades.phone
        phone.start()
        tab.route("**/answers", lambda route: route.abort())
        phone.tap("All yes")
        phone.on("Does the gate stick?")
    with upgrades.server():
        tab.get_by_text("Reload it once your answers are sent.").wait_for()
        assert tab.get_by_role("button", name="Reload").count() == 0
        phone.link("‹ Overview")
        upgrades.stays(1)
        assert tab.get_by_role("button", name="Reload").count() == 0
        tab.unroute_all()
        tab.get_by_role("button", name="Reload").wait_for()
        assert len(phone.answers()) == 2
        upgrades.stays(1)


@pytest.mark.parametrize("way", ["reload", "open again"])
def test_an_update_gets_past_a_cache_that_keeps_scripts(upgrades, way):
    """As a proxy may tell browsers to. That the page can reload itself has no part in this."""
    tab = upgrades.tab
    upgrades.given = {"allowed_hosts": ("pages.example",)}
    first = upgrades.server()
    first.__enter__()
    with proxied(upgrades.port, "/deliveries", "pages.example", keep="max-age=14400") as (public, asked):
        address = f"http://localhost:{public}/deliveries/allotment/path-lights/"
        for _ in range(2):
            tab.goto(address)
            upgrades.runs(1)
        assert len([path for path in asked if path.endswith("/app.js")]) == 1, "the browser kept it"
        tab.evaluate("() => { window.fetch = () => Promise.reject(); }")  # So this page never hears of the new version.
        first.__exit__(None, None, None)
        with upgrades.server():
            if way == "reload":
                tab.reload()
            else:
                tab.goto("about:blank")
                tab.goto(address)
            upgrades.runs(2)
            tab.wait_for_timeout(3500)
            assert tab.evaluate("sessionStorage.length") == 0, "it didn't have to reload itself"
            tab.goto("about:blank")


def test_not_while_an_answer_is_on_its_way(upgrades):
    tab = upgrades.tab
    waiting = []
    with upgrades.server():
        phone = upgrades.phone
        phone.start()
        tab.route("**/answers", lambda route: waiting.append(route))
        phone.tap("All yes")
        phone.on("Does the gate stick?")
        phone.link("‹ Overview")
        tab.locator(".go").wait_for()
        tab.wait_for_timeout(300)
        assert len(waiting) == 1
    with upgrades.server():
        tab.wait_for_timeout(5000)
        upgrades.runs(1)
        assert len(upgrades.loads) == 1
        waiting[0].continue_()
        upgrades.runs(2)
        assert len(phone.answers()) == 2
        tab.unroute_all()


def test_the_list_is_a_session_too(upgrades):
    with upgrades.server():
        upgrades.phone.start()
        upgrades.phone.open(LIST)
    with upgrades.server():
        upgrades.stays(1)
