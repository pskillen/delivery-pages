"""Testing where there is no signal, in a real browser that is closed and opened again, behind a proxy with a prefix."""

import json
import re
import shutil
import time
from contextlib import ExitStack
from pathlib import Path

import invented
import pytest
from serving import proxied, put, running, settings
from test_testing import LIST, REQUEST, Session

from delivery_pages.page import own

pytestmark = pytest.mark.browser
sync_api = pytest.importorskip("playwright.sync_api", reason="needs `uv sync --group browser`")

SAVED = "Saved on this phone, so it works without signal."
STORED = "This page is stored on this phone, from "
BRIEF = "No signal. Stored on this phone "
NO_SIGNAL = "No signal, or the server can't be reached."
PLACE = "/deliveries/allotment/path-lights/"
HTML = {"Content-Type": "text/html"}
SIGN_IN = {
    "redirect": lambda phone: (302, {"Location": f"http://127.0.0.1:{phone.public}/sign-in"}, ""),
    "a page": lambda phone: (200, HTML, "<h1>Sign in</h1>"),
    "refused": lambda phone: (401, HTML, "<h1>Sign in</h1>"),
}
STORES = """async () => {
  const found = {};
  for (const name of await caches.keys())
    found[name] = (await (await caches.open(name)).keys()).map((r) => new URL(r.url).pathname);
  return found;
}"""
REFUSES = "%s = async () => { throw new DOMException('', '%s') }"
WORKERS = "async () => (await navigator.serviceWorker.getRegistrations()).map((r) => new URL(r.scope).pathname)"


class Phone(Session):
    """A browser with a profile of its own, and all that lies between it and the record."""

    def __init__(self, chromium, root):
        self.kind, self.root = chromium.browser_type, root
        self.record = put(root, invented.trying())
        self.given = {"answering": "this-machine"}
        self.port = self.public = 0
        self.signal = "there"  # Or "gone", or how an ended sign-in shows.
        self.also = lambda path: None  # What else the host name has, or what goes wrong on the way.
        self.server = self.context = None

    def between(self, path):
        if self.signal == "gone":
            raise ConnectionError
        if path == "/sign-in":
            return 200, HTML, "<h1>Sign in</h1>"
        return self.also(path) or (SIGN_IN[self.signal](self) if self.signal != "there" else None)

    def serve(self, **more):
        """Starts the server, or another in its place."""
        self.given |= more
        if self.server:
            self.server.close()
        self.server = ExitStack()
        self.port = self.server.enter_context(running(settings(self.root, **self.given), self.port))

    def launch(self):
        """Opens the browser, after closing it if it was open."""
        if self.context:
            self.context.close()
        self.context = self.kind.launch_persistent_context(
            self.root / "profile", viewport={"width": 390, "height": 844}, reduced_motion="reduce"
        )
        self.tab = self.context.pages[0]
        self.tab.set_default_timeout(15_000)

    @property
    def url(self):
        return f"http://localhost:{self.public}{PLACE}"

    def data(self):
        """From the server itself, whatever the signal."""
        return self.context.request.get(f"http://localhost:{self.port}/allotment/path-lights/data.json").json()

    def open(self, at=""):
        self.tab.goto("about:blank")  # Otherwise another part of the same page is no new visit.
        super().open(at)

    def save(self):
        self.open()
        self.sees(SAVED)

    def stores(self):
        return self.tab.evaluate(STORES)

    def workers(self):
        return self.tab.evaluate(WORKERS)

    def is_clean(self):
        """No worker and nothing stored."""
        for _ in range(100):
            if (left := (self.stores(), self.workers())) == ({}, []):
                return
            self.tab.wait_for_timeout(50)
        raise AssertionError(left)

    def fails_to_open(self):
        with pytest.raises(sync_api.Error):
            self.tab.goto(self.url)
        self.tab.wait_for_timeout(500)  # Until the browser's own page about it is there.


@pytest.fixture
def phone(chromium, tmp_path):
    phone = Phone(chromium, tmp_path)
    phone.serve()

    def port_now(path):
        return phone.between(path)

    with proxied(phone.port, "/deliveries", "", between=port_now) as (phone.public, phone.asked):
        phone.launch()
        yield phone
        phone.context.close()
    phone.server.close()


def answer_all(phone):
    tab = phone.tab
    tab.locator(".go").click()
    phone.on("Testing 2.1 on the shed")
    phone.sees(STORED)
    phone.tap("Yes, start")
    phone.on("Do the lights come on?")
    phone.sees(BRIEF)
    phone.tap("All yes")
    phone.on("Does the gate stick?")
    phone.tap("No")
    phone.on("How many lamps are lit?")
    tab.get_by_role("textbox").fill("7")
    phone.tap("Save")
    phone.on("What colour is the porch?")
    phone.tap("Red")
    phone.on("What does the label say?")
    tab.get_by_role("textbox").fill("Shed")
    phone.tap("Save")
    phone.on("How far off is the timer?")
    tab.get_by_role("textbox").fill("5")
    phone.tap("Save")
    phone.on(re.compile(re.escape(REQUEST)))
    phone.tap("Yes, go ahead")
    phone.on("All answered")


def test_from_home_and_back_again(phone):
    """Opened at home, tested where there is no signal, with the browser closed twice."""
    phone.save()
    phone.signal = "gone"
    phone.launch()
    phone.open()
    phone.sees(f"{NO_SIGNAL} {STORED}")
    assert phone.tab.get_by_text(SAVED).count() == 0
    answer_all(phone)
    phone.status("8 not sent yet")
    phone.sees("Yes, go ahead (not sent yet)")
    assert phone.tab.locator(".ans.ok").count() == 0
    assert phone.tab.get_by_role("button", name="Copy for the agent").count() == 0
    assert "by: page" not in phone.record.read_text()

    phone.launch()
    phone.open(LIST)
    phone.on("All answered")
    phone.status("8 not sent yet")
    phone.sees(STORED)

    phone.signal = "there"
    phone.status("✓ Sent")
    phone.tab.get_by_text(STORED).wait_for(state="detached")
    assert phone.tab.locator(".ans.ok").count() == 1
    assert phone.answers() == {
        "q1.front": "Yes", "q1.back": "Yes", "q2": "No", "q3": "7", "q4": "Red", "q5": "Shed", "q6": "+5 min",
    }  # fmt: skip
    assert f"OK q1 {REQUEST} Yes, go ahead" in phone.results()
    assert phone.record.read_text().count("by: page") == 8
    assert phone.asked.count(f"{PLACE}answers") == 1
    phone.is_clean()  # All is answered and sent.
    phone.open()
    phone.sees("Nothing needs you.")
    phone.signal = "gone"
    phone.fails_to_open()


def test_only_the_page_its_files_and_its_data_are_stored(phone):
    put(phone.root, invented.garden())
    phone.serve()
    phone.save()
    phone.tab.goto(f"http://localhost:{phone.public}/deliveries/allotment/herb-garden/docs/plan")
    phone.tab.goto(f"http://localhost:{phone.public}/deliveries/allotment/herb-garden/#documents")
    phone.sees("All deliveries")
    phone.tab.goto(phone.url + "files/")
    phone.tab.goto(phone.url + "?again")
    phone.sees(SAVED)
    files = own.load()
    web = {f"/deliveries/web/{files.version}/{name}" for name in files.files if name != "document.js"}
    [(name, stored)] = phone.stores().items()
    assert name == f"delivery-pages {PLACE}"
    assert set(stored) == {PLACE, f"{PLACE}data.json"} | web
    assert phone.workers() == [PLACE]
    kept = phone.tab.evaluate("async (path) => Object.fromEntries((await caches.match(path)).headers)", PLACE)
    assert "default-src 'none'" in kept["content-security-policy"], "it is as strict without a signal"


BAD = {
    "a redirect": lambda path: (302, {"Location": "http://127.0.0.1:9/"}, ""),
    "a sign-in page": lambda path: (200, HTML, "<h1>Sign in</h1>"),
    "refused": lambda path: (
        401,
        {"Content-Type": "image/svg+xml" if path.endswith("svg") else "text/javascript"},
        "no",
    ),
    "an error": lambda path: (502, HTML, "Bad gateway"),
}


@pytest.mark.parametrize("bad", BAD)
@pytest.mark.parametrize("what", ["the page", "a file", "the worker"])
def test_it_says_when_something_is_missing(phone, bad, what):
    """Nothing but what was asked for is stored, and the page says that it won't open."""
    path = {"the page": PLACE, "a file": "/icon.svg", "the worker": f"{PLACE}worker"}[what]
    asked = []

    def spoil(at):
        asked.append(at)
        # The browser itself asks for the page first.
        return BAD[bad](at) if at.endswith(path) and (what != "the page" or asked.count(at) > 1) else None

    phone.also = spoil
    if what == "a file":
        phone.tab.route("**/icon.svg", lambda route: route.abort())  # So that the browser has no copy of its own.
        phone.tab.goto("about:blank")
        phone.tab.unroute_all()
    phone.open()
    phone.sees("Not saved on this phone: not all of it has arrived yet. Without a signal, keep this page open.")
    phone.tab.locator(".go").click()
    phone.sees("Not saved on this phone: not all of it has arrived yet.")
    if what != "the worker":
        assert set(phone.stores()[f"delivery-pages {PLACE}"]) == {f"{PLACE}data.json"}
    assert phone.workers() == []
    phone.signal = "gone"
    phone.fails_to_open()


@pytest.mark.parametrize("way", SIGN_IN)
def test_an_ended_sign_in_is_what_opens(phone, way):
    """Not the stored page. What was answered is still there after signing in."""
    phone.save()
    phone.signal = "gone"
    phone.open("#test")
    phone.tap("Yes, start")
    phone.tap("All yes")
    phone.on("Does the gate stick?")
    phone.status("2 not sent yet")
    phone.signal = way
    phone.launch()
    phone.tab.goto(phone.url)
    phone.on("Sign in")
    assert phone.tab.get_by_text("Lights along the path").count() == 0
    phone.signal = "there"
    phone.open(LIST)
    phone.status("✓ Sent")
    assert phone.answers() == {"q1.front": "Yes", "q1.back": "Yes"}


@pytest.mark.parametrize("way", SIGN_IN)
def test_the_sign_in_has_ended_when_the_signal_is_back(phone, way):
    phone.save()
    phone.signal = "gone"
    phone.launch()
    phone.open("#test")
    phone.tap("Yes, start")
    phone.signal = way
    phone.sees("Your sign-in has ended, so this may be out of date. This page is stored")
    phone.tap("All yes")
    phone.on("Does the gate stick?")
    phone.sees("Your sign-in has ended. 2 answers are kept on this phone.")
    assert phone.tab.get_by_text(NO_SIGNAL).count() == 0
    phone.tap("Sign in again to send 2 answers")
    phone.on("Sign in")
    phone.signal = "there"
    phone.open(LIST)
    phone.status("✓ Sent")
    assert len(phone.answers()) == 2


def test_an_error_of_the_server_is_no_lack_of_signal(phone):
    phone.save()
    phone.also = lambda path: (502, HTML, "<h1>Bad gateway</h1>")
    phone.tab.goto(phone.url)
    phone.on("Bad gateway")


@pytest.mark.parametrize("way", [*SIGN_IN, "an error"])
def test_what_is_stored_is_not_shown_if_only_the_data_fails(phone, way):
    phone.save()
    answer = SIGN_IN.get(way, lambda phone: (502, HTML, "Bad gateway"))
    phone.also = lambda path: answer(phone) if path.endswith("data.json") else None
    phone.tab.goto("about:blank")
    phone.tab.goto(phone.url)
    phone.sees("Your sign-in has ended" if way in SIGN_IN else "Can't reach the server")
    assert phone.tab.get_by_text("Lights along the path").count() == 0
    assert phone.tab.get_by_text(STORED).count() == 0


def test_only_the_page_itself_opens_from_the_store(phone):
    phone.save()
    phone.signal = "gone"
    for address in ("files/", "docs/plan", "data.json"):
        with pytest.raises(sync_api.Error):
            phone.tab.goto(phone.url + address)
        phone.tab.wait_for_timeout(500)


def without_signal(phone):
    phone.save()
    phone.signal = "gone"
    phone.launch()
    phone.open("#test")
    phone.tap("Yes, start")
    phone.tap("All yes")
    phone.on("Does the gate stick?")


def test_withdrawn_in_the_meantime(phone):
    without_signal(phone)
    phone.run("withdraw", "lights")
    phone.signal = "there"
    phone.sees("Not taken: the agent has withdrawn this question.")
    phone.sees("Do the lights come on? Front")
    phone.tap("Copy them")
    assert phone.held() == 0


def test_reworded_in_the_meantime(phone):
    without_signal(phone)
    text = phone.record.read_text()
    assert text.count("Do the lights come on?") == 1
    phone.record.write_text(text.replace("Do the lights come on?", "Do the lights go off?"))
    phone.signal = "there"
    phone.link("All questions")
    phone.sees("Not taken: the question has changed")
    phone.sees("Do the lights go off?")
    assert phone.answers() == {}


def test_finished_in_the_meantime(phone):
    without_signal(phone)
    for ask in ("lights", "merge"):
        phone.run("withdraw", ask)
        phone.run("step", "status", ask, "dropped")
    phone.run("results", "--read")
    phone.run("finish")
    phone.signal = "there"
    phone.on("No answers can be given")
    phone.sees("Not sent: This delivery is finished, so it takes no more answers.")
    assert phone.held() == 2
    phone.is_clean()
    phone.open()
    phone.sees("These don't count")


def test_a_no_from_chat_in_the_meantime_beats_an_ok_given_before_it(phone):
    phone.save()
    phone.signal = "gone"
    phone.open("#test/merge/q1")
    phone.on(re.compile(re.escape(REQUEST)))
    phone.tap("Yes, go ahead")
    phone.on("1 of 7 answered")
    time.sleep(1.1)
    phone.run("answer", "merge", "q1=no")
    phone.signal = "there"
    phone.status("✓ Sent")
    phone.sees("so this isn't an OK")
    assert "OK q1" not in phone.results()


def upgraded(phone, monkeypatch, made):
    folder = Path(shutil.copytree(own.FOLDER, phone.root / f"web{made}"))
    script = folder / "app.js"
    script.write_text(re.sub(r"\n//! .*", "", script.read_text()) + f"\n//! \ndocument.body.dataset.made = {made};\n")
    monkeypatch.setattr(own, "FOLDER", folder)


def test_a_new_version_is_what_opens(phone, monkeypatch):
    made = "document.body.dataset.made"
    phone.save()
    upgraded(phone, monkeypatch, 2)
    phone.serve()
    phone.launch()
    phone.save()
    assert phone.tab.evaluate(made) == "2"
    assert len({path.split("/")[3] for path in next(iter(phone.stores().values())) if "/web/" in path}) == 1
    phone.signal = "gone"
    phone.launch()
    phone.open()
    phone.sees(STORED)
    assert phone.tab.evaluate(made) == "2"
    upgraded(phone, monkeypatch, 3)  # Now while an old stored one is on show.
    phone.serve()
    phone.signal = "there"
    phone.tab.locator("body[data-made='3']").wait_for()
    phone.sees(SAVED)


def test_neighbours_are_left_alone(phone):
    """Another site under the same host name, with a worker and a store of its own, and another delivery here."""
    put(phone.root, invented.garden())
    phone.serve()
    script = (
        "addEventListener('fetch', (e) => { "
        "if (e.request.url.endsWith('/hello')) e.respondWith(new Response('mine')) })"
    )
    phone.also = lambda path: {
        "/notes/": (200, HTML, "<h1>Notes</h1>"),
        "/notes/sw.js": (200, {"Content-Type": "text/javascript"}, script),
        "/": (200, HTML, "<h1>Everything</h1>"),
        "/notes/a/b/": (200, HTML, "<h1>A note</h1>"),
    }.get(path)
    host = f"http://localhost:{phone.public}"
    phone.tab.goto(f"{host}/notes/")
    fill = """async () => {
      await navigator.serviceWorker.register("sw.js");
      await navigator.serviceWorker.ready;
      for (const name of ["notes", "delivery-pages /notes/a/b/", "delivery-pages"])
        await (await caches.open(name)).put("/notes/x", new Response("theirs"));
    }"""
    phone.tab.evaluate(fill)
    theirs = {name: ["/notes/x"] for name in ("notes", "delivery-pages /notes/a/b/", "delivery-pages")}
    phone.save()
    assert sorted(phone.workers()) == [PLACE, "/notes/"]
    assert phone.stores().items() > theirs.items()
    phone.tab.goto(f"{host}/notes/")
    assert phone.tab.evaluate("navigator.serviceWorker.controller.scriptURL") == f"{host}/notes/sw.js"
    assert phone.tab.evaluate("fetch('hello').then((r) => r.text())") == "mine"
    for address in ("/", "/deliveries/", "/deliveries/allotment/herb-garden/"):
        phone.tab.goto(host + address)
        assert phone.tab.evaluate("navigator.serviceWorker.controller") is None, address
    phone.serve(answering="off")
    phone.open()
    for _ in range(100):
        if phone.workers() == ["/notes/"]:
            break
        phone.tab.wait_for_timeout(50)
    assert (phone.workers(), phone.stores()) == (["/notes/"], theirs)


def test_turned_off_it_is_gone(phone):
    phone.save()
    phone.serve(answering="off")
    phone.open()
    phone.is_clean()
    phone.tab.reload()
    assert phone.tab.evaluate("navigator.serviceWorker.controller") is None
    phone.signal = "gone"
    phone.fails_to_open()


def test_the_list_of_deliveries_takes_away_what_is_no_longer_needed(phone):
    phone.save()
    for ask in ("lights", "merge"):
        phone.run("withdraw", ask)
    phone.serve()  # So that it doesn't take a moment to notice.
    phone.tab.goto(f"http://localhost:{phone.public}/deliveries/")
    phone.is_clean()


@pytest.mark.parametrize("fault", ["event.respondWith(new Response('rubbish'))", "event.respondWith(Promise.reject())"])
def test_a_faulty_worker_can_be_switched_off_from_the_server(phone, monkeypatch, fault):
    """It answers every request with rubbish, so that nothing of the page itself runs any more."""
    folder = Path(shutil.copytree(own.FOLDER, phone.root / "faulty"))
    (folder / "worker/keeps.js").write_text(f"addEventListener('fetch', (event) => {fault})")
    with monkeypatch.context() as patched:
        patched.setattr(own, "FOLDER", folder)
        phone.serve()
    phone.save()
    home = f"http://localhost:{phone.public}/deliveries/"

    def opens():
        try:
            phone.tab.goto(phone.url)
            phone.tab.get_by_text("Needs you").first.wait_for(timeout=1500)
        except sync_api.Error:
            phone.tab.wait_for_timeout(500)  # Until the browser's own page about it is there.
            return False
        return True

    assert not opens()
    phone.tab.goto(home)
    phone.sees("path-lights")
    assert not opens(), "it stays as long as the server gives it out"
    phone.serve(answering="off")
    another = phone.context.new_page()  # A tab left open on the delivery doesn't hold it up.
    if "Response" in fault:
        another.goto(phone.url)
    phone.tab.goto(home)
    phone.is_clean()
    assert opens()


def test_what_is_old_is_neither_used_nor_kept(phone):
    phone.save()
    age = """async ([place, days]) => {
      const store = await caches.open(`delivery-pages ${place}`);
      const headers = { "Stored-At": new Date(Date.now() - days * 86_400_000).toISOString() };
      const text = await (await store.match(`${place}data.json`)).text();
      await store.put(`${place}data.json`, new Response(text, { headers }));
    }"""
    phone.tab.goto(phone.url + "files/")  # Where nothing stores it again.
    phone.tab.evaluate(age, [PLACE, 13.9])
    phone.signal = "gone"
    phone.open()
    phone.sees(STORED)
    phone.tab.evaluate(age, [PLACE, 14.1])
    phone.fails_to_open()
    phone.signal = "there"
    phone.tab.goto(f"http://localhost:{phone.public}/deliveries/")
    phone.sees("path-lights")
    phone.is_clean()


def test_a_signal_that_carries_nothing(phone):
    """The request neither fails nor gets an answer."""
    phone.save()
    hanging = [True]

    def hang(path):
        while hanging[0]:
            time.sleep(0.1)

    phone.launch()
    phone.also = hang
    try:
        began = time.monotonic()
        phone.tab.set_default_timeout(30_000)
        phone.open()
        phone.sees(STORED)
        assert 15 < time.monotonic() - began < 25
    finally:
        hanging[0] = False


@pytest.mark.parametrize("why", ["off", "nothing guided"])
def test_without_a_reason_there_is_no_worker(phone, why):
    if why == "off":
        phone.serve(answering="off")
    else:
        given = invented.trying()
        for ask in given["asks"]:
            for name in ("questions", "revision", "setup"):
                ask.pop(name, None)
        put(phone.root, given | {"answers": [], "revisions": []})
        phone.serve()
    phone.open()
    phone.tab.wait_for_timeout(1000)
    assert (phone.workers(), phone.stores()) == ([], {})
    assert phone.tab.get_by_text("on this phone").count() == 0
    assert f"{PLACE}worker" not in phone.asked


@pytest.mark.parametrize(
    ("spoil", "why"),
    [
        ("delete Navigator.prototype.serviceWorker", "this browser doesn't allow it at this address"),
        (REFUSES % ("CacheStorage.prototype.open", "SecurityError"), "this browser doesn't allow it"),
        (REFUSES % ("Cache.prototype.put", "QuotaExceededError"), "there is no room for it"),
        ("Cache.prototype.put = async () => {}", "the browser didn't keep all of it"),
        ("Storage.prototype.setItem = () => { throw new Error() }", "this browser can't keep your answers"),
    ],
)
def test_a_browser_that_cannot_keep_it(phone, spoil, why):
    phone.tab.add_init_script(spoil)
    phone.open()
    phone.sees(f"Not saved on this phone: {why}. Without a signal, keep this page open.")
    assert phone.tab.get_by_text(SAVED).count() == 0


def test_yes_and_no_wait_again_when_the_stored_line_goes(phone):
    phone.save()
    phone.signal = "gone"
    phone.open("#test/merge/q1")
    yes = phone.tab.get_by_role("button", name="Yes, go ahead")
    sync_api.expect(yes).to_be_enabled()
    phone.sees(BRIEF)
    before = yes.bounding_box()
    phone.signal = "there"
    phone.tab.get_by_text(BRIEF).wait_for(state="detached")
    assert yes.is_disabled()
    assert yes.bounding_box()["y"] < before["y"]
    sync_api.expect(yes).to_be_enabled()


def test_what_is_stored_follows_the_answers(phone):
    phone.save()
    phone.open("#test")
    phone.tap("Yes, start")
    phone.tap("All yes")
    phone.on("Does the gate stick?")
    phone.status("✓ Sent")
    phone.tab.wait_for_function(
        """async (place) => (await (await caches.match(`${place}data.json`)).text()).includes('"answered": 2')""",
        arg=PLACE,
    )
    phone.signal = "gone"
    phone.launch()
    phone.open(LIST)
    phone.on("1 of 7 answered")
    phone.status("✓ Sent")
    assert json.loads(phone.tab.evaluate("localStorage.getItem(`delivery-pages.testing ${location.pathname}`)"))
