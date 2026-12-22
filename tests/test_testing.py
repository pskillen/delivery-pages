"""The testing screens in a real browser, against a server that writes to a real record."""

# ruff: noqa: RUF001

import json
import re
from contextlib import ExitStack, contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

import invented
import pytest
from serving import put, running, settings

from delivery_pages import cli

pytestmark = pytest.mark.browser
sync_api = pytest.importorskip("playwright.sync_api", reason="needs `uv sync --group browser`")

CONTRAST = (Path(__file__).parent / "contrast.js").read_text()
DOCS = Path(__file__).parents[1] / "docs"
REQUEST = "Merge PR 12 into main and deploy it to the test site?"


class Session:
    """A phone with the page open, and the record behind it."""

    def __init__(self, tab, record, url):
        self.tab, self.record, self.url = tab, record, url
        tab.context.grant_permissions(["clipboard-read", "clipboard-write"], origin=re.match(r"http://[^/]+", url)[0])

    def open(self, at=""):
        self.tab.goto(self.url + at)
        self.tab.locator("#session h1, .needs-c").filter(visible=True).first.wait_for()

    def start(self):
        """At the first question."""
        self.open("#test")
        self.tap("Yes, start")
        self.on("Do the lights come on?")

    def tap(self, name):
        self.tab.get_by_role("button", name=name, exact=True).click()

    def link(self, name):
        self.tab.get_by_role("link", name=name, exact=True).click()

    def on(self, heading):
        self.tab.get_by_role("heading", level=1, name=heading).wait_for()

    def sees(self, text):
        self.tab.get_by_text(text).filter(visible=True).first.wait_for()

    def status(self, text):
        sync_api.expect(self.tab.locator(".saved")).to_have_text(text)

    def held(self):
        kept = self.tab.evaluate("localStorage.getItem(`delivery-pages.testing ${location.pathname}`)")
        return len(json.loads(kept)["waiting"])

    def run(self, *args):
        assert cli.main([*args, "--record", str(self.record)]) == 0

    def data(self):
        return self.tab.request.get(self.url + "data.json").json()

    def answers(self, ask="lights"):
        """What the server has, in words."""
        [guided] = [a["guided"] for a in self.data()["asks"] if a["id"] == ask]
        rows = [row for q in guided["questions"] for row in q["rows"]]
        return {r["key"]: r["answer"]["said"] for r in rows if r["answer"]}

    def results(self):
        return (self.record.parent / "test-results.md").read_text()

    @contextmanager
    def answered_by(self, *addresses, **reply):
        """Something in between answers these addresses, or nobody does if there is no reply."""
        for address in addresses:
            self.tab.route(f"**/{address}", lambda route: route.fulfill(**reply) if reply else route.abort())
        yield
        for address in addresses:
            self.tab.unroute(f"**/{address}")

    def expect_noise(self):
        """The browser itself writes failed requests in its console."""
        self.tab.said[:] = [line for line in self.tab.said if not line.startswith("Failed to load resource")]


@pytest.fixture
def phone(tmp_path, tab):
    record = put(tmp_path, invented.trying())
    with running(settings(tmp_path, answering="this-machine")) as port:
        phone = Session(tab, record, f"http://localhost:{port}/allotment/path-lights/")
        yield phone
        tab.goto("about:blank")  # So that it doesn't miss the server when that stops.
        phone.expect_noise()


def test_a_whole_session(phone):
    tab = phone.tab
    phone.open()
    assert tab.locator(".go").inner_text() == "Start testing\n2.1 · 7 questions"
    tab.locator(".go").click()
    phone.on("Testing 2.1 on the shed")
    for text in (
        "Is that what's on the shed?",
        "Where it shows: On the inside of the door",
        "Saved on this phone, so it works without signal.",
    ):
        phone.sees(text)
    phone.tap("Yes, start")

    phone.on("Do the lights come on?")
    phone.sees("Wait until dark.")
    phone.tap("All yes")
    phone.on("Does the gate stick?")
    phone.status("✓ Sent")
    phone.sees("Your last answer: Yes.")
    phone.tap("Yes")  # Not what was expected, so it stays and asks.
    phone.sees("Not what was expected. What happened?")
    tab.locator("textarea").fill("Only when wet")
    phone.tap("Next ›")

    phone.on("How many lamps are lit?")
    phone.sees("Expected: 1 or more")
    phone.sees("On 2.0: 0, “All dark”")
    assert tab.get_by_role("button", name="Plus or minus").count() == 0
    tab.get_by_role("textbox").fill("7")
    phone.tap("Save")

    phone.on("What colour is the porch?")
    phone.tap("Something else")
    tab.get_by_label("Not what was expected").fill("Blue")
    phone.tap("Next ›")

    phone.on("What does the label say?")
    tab.get_by_role("textbox").fill("Shed,  12 V")
    tab.get_by_role("textbox").press("Enter")

    phone.on("How far off is the timer?")
    tab.get_by_role("textbox").fill("5")
    phone.tap("Plus or minus")
    phone.tap("Save")

    phone.on(re.compile(re.escape(REQUEST)))
    phone.sees("The lamps are ready.")
    phone.sees("Yes allows exactly this and nothing else.")
    for name in ("Not sure", "Skip", "All yes"):
        assert tab.get_by_role("button", name=name).count() == 0
    phone.tap("Yes, go ahead")

    phone.on("All answered")
    tab.get_by_label("Anything else you noticed?").fill("The door squeaks")
    phone.status("✓ Sent")
    phone.tap("Copy for the agent")
    phone.sees("Copied")
    assert tab.evaluate("navigator.clipboard.readText()") == (
        "I've finished testing 2.1 on the shed.\n"
        "Yes, go ahead: Merge PR 12 into main and deploy it to the test site.\n"
        f"Read the results, then carry on:\n{phone.record.parent}/test-results.md"
    )
    results = phone.results()
    for line in (
        "NOT EXPECTED q2 Does the gate stick? yes (expected no). Note: Only when wet",
        "NOT EXPECTED q4 What colour is the porch? Something else (expected Red). Note: Blue",
        "ANSWER q5 What does the label say? Shed, 12 V",
        "ANSWER q6 How far off is the timer? -5 min",
        "as expected: q1 q3",
        f"OK q1 {REQUEST} Yes, go ahead",
        "NOTICED on 2.1: The door squeaks",
    ):
        assert line in results

    phone.link("‹ Overview")
    phone.sees("Nothing needs you.")
    phone.sees("How 2.1 is doing")
    phone.sees("3 as expected, 2 not, 2 noted.")
    phone.sees("No agent has read this yet")
    phone.run("results", "--read")
    phone.sees("Read by the agent")
    tab.get_by_role("link", name="All results").click()
    phone.on("Results by revision")
    phone.sees("on 2.1, was 0")
    tab.set_viewport_size({"width": 1280, "height": 800})
    assert tab.locator("thead").first.inner_text().split()[1:] == ["2.0", "2.1"]


def test_a_lost_connection_and_a_reload_between(phone):
    tab = phone.tab
    phone.start()
    with phone.answered_by("answers"):
        phone.tap("All yes")
        phone.on("Does the gate stick?")
        phone.status("2 not sent yet")
        phone.tap("No")
        phone.on("How many lamps are lit?")
        phone.status("3 not sent yet")
        phone.open()
        phone.sees("3 answers are kept on this phone.")
        assert tab.locator(".go").inner_text() == "Carry on testing\n2 of 7 answered"
        phone.open(LIST)
        assert tab.get_by_role("button", name="Copy for the agent").count() == 0
        assert phone.answers() == {}
        page = tab.context.new_page()  # The phone closed the tab, and here it is again.
        page.goto(phone.url)
        page.close()
        tab.reload()
        phone.status("3 not sent yet")
    phone.status("✓ Sent")
    assert phone.answers() == {"q1.front": "Yes", "q1.back": "Yes", "q2": "No"}
    assert phone.record.read_text().count("by: page") == 3
    assert phone.held() == 0
    phone.tap("Copy for the agent")
    assert "I've done part of the testing of 2.1 on the shed: 2 of 7 answered." in tab.evaluate(
        "navigator.clipboard.readText()"
    )


LIST = "#test/list"


def test_with_no_signal_at_all_it_goes_on(phone):
    phone.start()
    phone.tab.context.set_offline(True)
    phone.tap("Front: Yes")
    phone.tap("Back: No")
    phone.tab.locator("textarea").fill("Dark")
    phone.tap("Next ›")
    phone.on("Does the gate stick?")
    phone.link("‹ Overview")
    phone.sees("No signal, or the server can't be reached. 2 answers are kept on this phone.")
    phone.tab.context.set_offline(False)
    phone.tab.locator(".go").click()
    phone.status("✓ Sent")
    assert "NOT EXPECTED q1.back Do the lights come on? no (expected yes). Note: Dark" in phone.results()


@pytest.mark.parametrize(
    "reply",
    [
        {"status": 302, "headers": {"Location": "https://sign-in.example/"}},
        {"status": 200, "content_type": "text/html", "body": "<p>Sign in</p>"},
        {"status": 401, "content_type": "text/plain", "body": "No"},
        {"status": 401, "content_type": "application/json", "body": '{"code": "sign-in", "why": "Sign in again."}'},
    ],
)
def test_an_expired_sign_in_says_so_and_loses_nothing(phone, reply):
    phone.start()
    with phone.answered_by("answers", "data.json", **reply):
        phone.tap("All yes")
        phone.on("Does the gate stick?")
        phone.sees("Your sign-in has ended. 2 answers are kept on this phone.")
        phone.tap("No")
        phone.on("How many lamps are lit?")
        phone.status("3 not sent yet")
        assert phone.tab.get_by_role("button", name="Sign in again to send 3 answers").count() == 1
        phone.link("‹ Overview")
        phone.sees("Your sign-in has ended, so this may be out of date.")
        phone.tab.go_back()
        phone.tap("Sign in again to send 3 answers")  # Which loads the page anew.
        phone.sees("Your sign-in has ended, so this may be out of date.")
        phone.tab.get_by_role("button", name="Sign in again", exact=True).wait_for()
    phone.status("✓ Sent")
    assert len(phone.answers()) == 3


def test_an_ask_withdrawn_half_way(phone):
    phone.start()
    with phone.answered_by("answers"):
        phone.tap("All yes")
        phone.on("Does the gate stick?")
        phone.link("All questions")
        phone.tab.get_by_role("link", name=re.compile("How many lamps")).click()
        phone.on("How many lamps are lit?")
        phone.tab.get_by_role("textbox").fill("99")
        phone.run("withdraw", "lights")
        phone.on("Nothing to answer here")
        phone.sees("Typed, but not saved as an answer.")
    phone.sees("Not taken: the agent has withdrawn this question.")
    phone.tap("Copy them")
    copied = phone.tab.evaluate("navigator.clipboard.readText()")
    for line in (
        "Try the new lights. Do the lights come on? Front: Yes. (Not taken",
        "How many lamps are lit? 99. (Typed",
    ):
        assert line in copied
    phone.tap("Remove from this phone")
    phone.tab.get_by_text("These don't count").wait_for(state="detached")
    assert phone.held() == 0


def test_a_delivery_finished_half_way(phone):
    phone.start()
    with phone.answered_by("answers"):
        phone.tap("All yes")
        phone.on("Does the gate stick?")
        for ask in ("lights", "merge"):
            phone.run("withdraw", ask)
            phone.run("step", "status", ask, "dropped")
        phone.run("results", "--read")
        phone.run("finish")
        phone.on("No answers can be given")
        phone.sees("Not sent: This delivery is finished, so it takes no more answers.")
    phone.link("‹ Overview")
    phone.sees("These don't count")
    assert phone.tab.locator(".go").count() == 0
    assert phone.held() == 2


def test_an_ok_answered_no_then_yes(phone):
    phone.open("#test/merge/q1")
    phone.on(re.compile(re.escape(REQUEST)))
    phone.tap("No")
    phone.on("1 of 7 answered")
    phone.status("✓ Sent")
    assert f"REFUSED q1 {REQUEST} No" in phone.results()
    assert "go ahead" not in phone.tab.locator(".msg").inner_text()
    phone.tab.wait_for_timeout(1100)  # Within one second, the No would stay.
    phone.tab.go_back()
    phone.on(re.compile(re.escape(REQUEST)))
    with phone.answered_by("answers"):
        phone.tap("Yes, go ahead")
        phone.on("1 of 7 answered")
        phone.sees("Yes, go ahead (not sent yet)")
        assert phone.tab.locator(".ans.ok").count() == 0
    phone.status("✓ Sent")
    phone.tab.locator(".ans.ok").wait_for()
    assert f"OK q1 {REQUEST} Yes, go ahead" in phone.results()
    assert "Yes, go ahead: Merge PR 12 into main and deploy it" in phone.tab.locator(".msg").inner_text()


def test_a_yes_too_soon_after_a_no_says_that_it_does_not_count(phone):
    phone.open("#test/merge/q1")
    with phone.answered_by("answers"):
        phone.tap("Yes, go ahead")
        phone.on("1 of 7 answered")
        phone.run("answer", "merge", "q1=no")  # In chat, after the Yes that is still on the phone.
        phone.sees("Yes, go ahead (not sent yet)")
    phone.sees("Not taken: “No” was given at about the same time or later, so this isn't an OK.")
    assert phone.tab.locator(".ans.ok").count() == 0
    assert "OK q1" not in phone.results()


@pytest.fixture
def before_the_ok(tmp_path, tab):
    """Opens a page at a last question and then an OK. Its size and that question are given."""
    with ExitStack() as stack:

        def start(question, size):
            given = invented.trying()
            given["asks"][0]["questions"] = [{"id": "q1", "text": "Ready?"} | question]
            given["answers"] = []
            record = put(tmp_path, given)
            port = stack.enter_context(running(settings(tmp_path, answering="this-machine")))
            tab.set_viewport_size({"width": size[0], "height": size[1]})
            phone = Session(tab, record, f"http://localhost:{port}/allotment/path-lights/")
            phone.open("#test")
            phone.tap("Yes, start")
            phone.on("Ready?")
            return phone

        yield start
        tab.goto("about:blank")


SIZES = [(390, 844), (360, 640)]
LAST = [
    ({}, "Yes"),
    ({"rows": ["Front", "Back"]}, "All yes"),
    ({"rows": ["Front", "Back"], "expect": "no"}, "All no"),
    ({"type": "number"}, "Save"),
]


def middle(locator, across=0.5):
    box = locator.bounding_box()
    return box["x"] + box["width"] * across, box["y"] + box["height"] / 2


@pytest.mark.parametrize("wait", [300, 600, 900])
@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize(("question", "button"), LAST)
def test_a_second_tap_on_one_spot_never_answers_the_ok(before_the_ok, question, button, size, wait):
    phone = before_the_ok(question, size)
    tab = phone.tab
    if button == "Save":
        tab.locator(".typed input").fill("5")
    spot = middle(tab.get_by_role("button", name=button, exact=True), 0.25)
    tab.mouse.click(*spot)
    tab.wait_for_timeout(wait)
    tab.mouse.click(*spot)
    phone.on(re.compile(re.escape(REQUEST)))
    tab.wait_for_timeout(1300)
    phone.on(re.compile(re.escape(REQUEST)))
    phone.status("✓ Sent")
    assert phone.answers("merge") == {}


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize(("question", "button"), [*LAST, ({"rows": ["A", "B", "C", "D"]}, "All yes")])
def test_the_ok_is_not_where_an_answer_was(before_the_ok, question, button, size):
    phone = before_the_ok(question, size)
    places = "[...document.querySelectorAll('.big')].map((e) => e.getBoundingClientRect().toJSON())"
    was = phone.tab.evaluate(places)
    if button == "Save":
        phone.tab.locator(".typed input").fill("5")
    phone.tap(button)
    phone.on(re.compile(re.escape(REQUEST)))
    [yes, _] = phone.tab.evaluate(places)
    for old in was:
        apart = yes["bottom"] <= old["top"] or yes["top"] >= old["bottom"]
        assert apart or yes["right"] <= old["left"] or yes["left"] >= old["right"], (yes, old)


@pytest.mark.parametrize("way", ["opened", "reloaded", "Back", "All questions"])
def test_yes_and_no_wait_a_second_however_the_ok_appears(phone, way):
    tab = phone.tab
    phone.open("#test/merge/q1")
    phone.on(re.compile(re.escape(REQUEST)))
    if way == "reloaded":
        tab.reload()
    elif way != "opened":
        phone.link("All questions")
        phone.on("0 of 7 answered")
        if way == "Back":
            tab.go_back()
        else:
            tab.get_by_role("link", name=re.compile(re.escape(REQUEST))).click()
    phone.on(re.compile(re.escape(REQUEST)))
    yes = tab.get_by_role("button", name="Yes, go ahead")
    assert yes.is_disabled()
    assert tab.get_by_role("button", name="No", exact=True).is_disabled()
    assert float(yes.evaluate("(e) => getComputedStyle(e).opacity")) < 0.6
    for _ in range(3):
        tab.mouse.click(*middle(yes))
        yes.evaluate("(e) => { e.focus(); e.click(); }")
        tab.keyboard.press("Enter")
        tab.wait_for_timeout(200)
    x, y = middle(yes)
    tab.mouse.move(x, y)
    tab.mouse.down()  # Held until the buttons work.
    sync_api.expect(yes).to_be_enabled()
    tab.mouse.up()
    tab.wait_for_timeout(400)
    assert phone.held() == 0
    assert phone.answers("merge") == {}
    phone.on(re.compile(re.escape(REQUEST)))
    phone.tap("Yes, go ahead")
    phone.on("1 of 7 answered")
    phone.status("✓ Sent")
    assert phone.answers("merge") == {"q1": "Yes, go ahead"}


def test_the_keyboard_and_a_screen_reader_at_an_ok(phone):
    tab = phone.tab
    said = tab.locator("p[role=status]")
    phone.open("#test/merge/q1")
    phone.on(re.compile(re.escape(REQUEST)))
    assert "Yes and No work" not in said.inner_text()
    tab.keyboard.press("Tab")  # From the heading. The buttons can't be reached yet, so this is Note.
    assert tab.evaluate("document.activeElement.textContent") == "Note"
    sync_api.expect(said).to_have_text("Yes and No work now.")
    tab.keyboard.press("Shift+Tab")
    tab.keyboard.press("Shift+Tab")
    assert tab.evaluate("document.activeElement.textContent") == "Yes, go ahead"
    tab.keyboard.press("Enter")
    phone.on("1 of 7 answered")
    phone.status("✓ Sent")
    assert phone.answers("merge") == {"q1": "Yes, go ahead"}
    tab.go_back()  # And it is said again the next time.
    phone.on(re.compile(re.escape(REQUEST)))
    sync_api.expect(said).to_have_text("Yes and No work now.")


def test_a_request_with_other_words_waits_again(phone):
    phone.open("#test/merge/q1")
    yes = phone.tab.get_by_role("button", name="Yes, go ahead")
    sync_api.expect(yes).to_be_enabled()
    words = phone.record.read_text()
    phone.record.write_text(words.replace("Merge PR 12 into main", "Merge PR 13 into main"))
    phone.on(re.compile("Merge PR 13"))
    assert yes.is_disabled()
    sync_api.expect(yes).to_be_enabled()


def test_a_note_never_renews_an_ok(phone):
    """The No from chat came after the only tap on Yes."""
    tab = phone.tab
    note = tab.locator("textarea")
    phone.open("#test/merge/q1")
    phone.tap("Note")
    note.fill("After lunch")
    phone.sees("Not sent yet. The note goes with your Yes or No.")
    phone.status("Note not sent")
    phone.tap("Yes, go ahead")
    phone.status("✓ Sent")
    assert "Note: After lunch" in phone.results()
    tab.wait_for_timeout(1100)
    with phone.answered_by("answers", "data.json"):
        phone.run("answer", "merge", "q1=no")
        note.fill("After lunch, please")
        tab.wait_for_timeout(1500)
        assert phone.held() == 0
        phone.sees("Not sent yet. To send it, tap Yes or No again.")
        phone.link("All questions")
        phone.sees("Note, not sent: After lunch, please")
    phone.sees("A note isn't sent yet")
    tab.wait_for_timeout(1500)
    [row] = [q["rows"][0] for a in phone.data()["asks"] if a["id"] == "merge" for q in a["guided"]["questions"]]
    assert row["answer"]["said"] == "No"
    assert row["answer"]["standing"] != "ok"
    assert f"REFUSED q1 {REQUEST} No" in phone.results()
    assert "OK q1" not in phone.results()
    phone.open("#test/merge/q1")
    sync_api.expect(note).to_have_value("After lunch, please")
    phone.tap("Yes, go ahead")  # Now it was asked for.
    phone.status("✓ Sent")
    assert "Note: After lunch, please" in phone.results()


@pytest.mark.parametrize("q", ["q2", "q3", "q4", "q5", "q6"])
def test_a_note_without_an_answer_says_that_it_is_not_sent(phone, q):
    tab = phone.tab
    phone.start()
    phone.tap("All yes")
    phone.on("Does the gate stick?")
    phone.status("✓ Sent")
    phone.open(f"#test/lights/{q}")
    phone.tap("Note")
    tab.locator("textarea").fill("Too dark")
    phone.sees("Not sent yet. The note goes with your answer. Not sure and Skip count too.")
    phone.status("Note not sent")
    phone.link("All questions")
    phone.status("Note not sent")
    phone.sees("Note, not sent: Too dark")
    phone.sees("A note isn't sent yet")
    assert tab.get_by_role("button", name="Copy for the agent").count() == 0
    phone.tab.locator("[data-key='hand over']").get_by_role("link").click()
    sync_api.expect(tab.locator("textarea")).to_have_value("Too dark")
    phone.tap("Skip")
    phone.open(LIST)
    phone.status("✓ Sent")
    tab.get_by_role("button", name="Copy for the agent").wait_for()
    assert "Note: Too dark" in phone.results()


def test_a_note_that_is_cleared_holds_nothing_up(phone):
    phone.start()
    phone.tap("All yes")
    phone.on("Does the gate stick?")
    phone.tap("Note")
    phone.tab.locator("textarea").fill("Too dark")
    phone.status("Note not sent")
    phone.tab.locator("textarea").fill("")
    phone.status("✓ Sent")
    phone.link("All questions")
    phone.tab.get_by_role("button", name="Copy for the agent").wait_for()


def test_copying_waits_for_every_answer(phone):
    phone.start()
    phone.tap("All yes")
    phone.on("Does the gate stick?")
    phone.open(LIST)
    copy = phone.tab.get_by_role("button", name="Copy for the agent")
    copy.wait_for()
    with phone.answered_by("answers"):
        phone.open("#test/lights/q2")
        phone.tap("No")
        phone.on("How many lamps are lit?")
        phone.link("All questions")
        phone.on("2 of 7 answered")
        phone.status("1 not sent yet")
        phone.tab.wait_for_timeout(500)
        assert copy.count() == 0
    copy.wait_for()
    phone.status("✓ Sent")


def test_a_no_counts_from_a_phone_whose_clock_is_slow(phone):
    """So every request has to say what the phone's clock is."""
    sent = []
    phone.tab.on("request", lambda r: sent.append(json.loads(r.post_data)) if r.url.endswith("/answers") else None)
    phone.run("answer", "merge", "q1=yes", "--ok-in-chat")
    phone.tab.clock.install(time=datetime.now(UTC) - timedelta(minutes=10))
    phone.open("#test/merge/q1")
    phone.tab.wait_for_timeout(1100)
    phone.tap("No")
    phone.on("1 of 7 answered")
    phone.status("✓ Sent")
    assert "REFUSED q1" in phone.results()
    assert sent and all("sent" in body for body in sent)


def test_typing_survives_a_refresh_and_back_goes_back_one(phone):
    tab = phone.tab
    phone.start()
    phone.tap("Front: Yes")
    phone.tap("Back: No")
    note = tab.locator("textarea")
    note.press_sequentially("It flick")
    tab.evaluate("window.field = document.activeElement")
    phone.run("log", "The lamps have been cleaned")
    phone.run("ask", "more", "Which hedge?", "--phase", "all")
    tab.wait_for_timeout(4000)
    assert tab.evaluate("window.field === document.activeElement && field.isConnected")
    note.press_sequentially("ers")
    note.press("Enter")
    phone.status("✓ Sent")
    tab.wait_for_timeout(500)  # The server has it by now, without the line break.
    note.press_sequentially("at night")
    assert note.input_value() == "It flickers\nat night"
    phone.tap("Next ›")
    phone.on("Does the gate stick?")
    phone.tap("No")
    phone.on("How many lamps are lit?")
    tab.go_back()
    phone.on("Does the gate stick?")
    tab.go_back()
    phone.on("Do the lights come on?")
    phone.status("✓ Sent")
    assert note.input_value() == "It flickers at night"
    assert "Note: It flickers at night" in phone.results()


@pytest.mark.parametrize("leave", ["Next ›", "‹ Back", "All questions", "‹ Overview", "the phone's Back"])
def test_what_was_typed_but_not_saved_is_kept(phone, leave):
    tab = phone.tab

    def go():
        if leave == "the phone's Back":
            tab.go_back()
        elif leave in ("All questions", "‹ Overview"):
            phone.link(leave)
        else:
            phone.tap(leave)

    phone.start()
    phone.tap("All yes")
    phone.on("Does the gate stick?")
    phone.tap("No")
    phone.on("How many lamps are lit?")
    box = tab.locator(".typed input")
    box.fill("61")
    go()
    if leave == "Next ›":
        phone.sees("It has to be from 0 to 60.")
    else:
        sync_api.expect(box).to_have_count(0)
        phone.open(LIST)
        phone.sees("Typed, not saved: 61")
        phone.open("#test/lights/q2")
        phone.open("#test/lights/q3")
    assert box.input_value() == "61"
    box.fill("12")
    go()
    phone.open(LIST)
    phone.status("✓ Sent")
    assert phone.answers()["q3"] == "12"


def test_by_keyboard_alone_and_for_a_screen_reader(phone):
    tab = phone.tab
    said = tab.locator("p[role=status]")
    phone.open()

    def reach(name):
        for _ in range(60):
            tab.keyboard.press("Tab")
            focus = "[document.activeElement.getAttribute('aria-label'), document.activeElement.textContent]"
            if name in tab.evaluate(focus):
                return tab.keyboard.press("Enter")
        raise AssertionError(f"can't reach {name}")

    def hears(question):
        """The heading has the focus, so it is read out."""
        phone.on(question)
        assert question in tab.evaluate("document.activeElement.textContent")

    reach("Start testing2.1 · 7 questions")
    hears("Testing 2.1 on the shed")
    reach("Yes, start")
    hears("Do the lights come on?")
    reach("Front: Yes")
    reach("Back: Yes")
    hears("Does the gate stick?")
    sync_api.expect(said).to_have_text("Sent: Yes")
    reach("No")
    hears("How many lamps are lit?")
    reach("How many lamps are lit?")  # The box.
    with phone.answered_by("answers"):
        tab.keyboard.type("7")
        tab.keyboard.press("Enter")
        hears("What colour is the porch?")
        sync_api.expect(said).to_have_text("Not sent yet. No signal, or the server can't be reached.")
    sync_api.expect(said).to_have_text("Sent: 7")
    reach("Skip")
    hears("What does the label say?")
    reach("Not sure")
    tab.keyboard.press("Shift+Tab")  # The note has come before it.
    tab.keyboard.type("Too dark")
    reach("Next ›")
    hears("How far off is the timer?")
    phone.open(LIST)
    phone.status("✓ Sent")
    assert "NOT SURE q5 What does the label say?. Note: Too dark" in phone.results()


def test_something_else_than_what_was_asked_about(phone):
    phone.open("#test")
    phone.tap("No, something else")
    phone.tab.get_by_label("What it shows").fill("3.0 beta")
    phone.tap("Use this")
    phone.on("Testing 3.0 beta on the shed")
    phone.sees("Not one the agent knows")
    phone.tap("Yes, start")
    phone.on("Do the lights come on?")
    phone.tap("All yes")
    phone.on("Does the gate stick?")
    phone.status("✓ Sent")
    phone.link("All questions")
    phone.on("1 of 7 answered")
    phone.sees("You were asked about 2.1, so the questions stay open")
    assert phone.answers() == {}
    assert "2 answered on 3.0 beta" in phone.results()
    assert (
        "I've done part of the testing of 3.0 beta on the shed, not 2.1: 1 of 7"
        in phone.tab.locator(".msg").inner_text()
    )


def test_an_ok_is_not_offered_for_another_revision(phone):
    phone.run("ask", "ship", "Ship it", "--phase", "all", "--revision", "2.1", "--questions", str(ok_question(phone)))
    phone.open("#test")
    phone.tap("No, something else")
    phone.tab.get_by_role("button", name=re.compile("^2.0")).click()
    phone.tap("Yes, start")
    phone.on("Do the lights come on?")
    phone.link("All questions")
    assert phone.tab.get_by_text("Release 2.1 to the street?").count() == 0


def ok_question(phone):
    path = phone.record.parent / "questions.txt"
    path.write_text("Release 2.1 to the street? (ok)\n")
    return path


def test_a_new_revision_half_way(phone):
    phone.start()
    phone.tap("Front: Yes")
    phone.tap("Back: No")
    phone.tap("Next ›")
    phone.on("Does the gate stick?")
    phone.status("✓ Sent")
    phone.run("revision", "2.2", "A new fuse", "--on", "the shed", "--retest", "lights")
    phone.sees("2.2 is ready to test. These answers are still about 2.1.")
    phone.tap("No")
    phone.on("How many lamps are lit?")
    phone.status("✓ Sent")
    assert "2.1" in str(phone.data()["asks"][0]["guided"]["questions"][1]["rows"][0]["others"])
    phone.link("Test 2.2")
    phone.on("Testing 2.2 on the shed")
    phone.tap("Yes, start")
    phone.on("Do the lights come on?")
    assert phone.tab.get_by_role("button", name="Front: Yes").count() == 0, "it was fine"
    phone.sees("On 2.1: Back no")
    phone.tap("Back: Yes")
    phone.on("Does the gate stick?")
    phone.status("✓ Sent")
    assert phone.answers() == {"q1.back": "Yes"}


def test_the_note_goes_with_the_odd_answer_and_the_rest_is_skipped(phone):
    phone.start()
    phone.tap("Note")
    phone.tab.locator("textarea").fill("After a minute")
    phone.tap("Front: Yes")
    phone.tap("Back: No")
    phone.link("All questions")
    phone.tap("I'm not testing the other 5")
    phone.on("6 of 7 answered")
    phone.status("✓ Sent")
    results = phone.results()
    assert "NOT EXPECTED q1.back Do the lights come on? no (expected yes). Note: After a minute" in results
    assert "as expected: q1.front" in results
    assert "NO ANSWER YET q1" in results, "an OK is never filled in"


def test_what_was_noticed_first_is_there_to_edit(phone):
    phone.start()
    phone.tap("All yes")
    phone.on("Does the gate stick?")
    phone.link("All questions")
    box = phone.tab.get_by_label("Anything else you noticed?")
    box.fill("The door squeaks")
    phone.status("✓ Sent")
    phone.tab.evaluate("localStorage.clear()")  # Another phone.
    phone.open()
    phone.open(LIST)
    assert box.input_value() == "The door squeaks"
    box.press("End")
    box.press_sequentially(", and so does the gate")
    phone.status("✓ Sent")
    assert "NOTICED on 2.1: The door squeaks, and so does the gate" in phone.results()


def test_copying_waits_for_the_file(phone):
    phone.start()
    phone.tap("All yes")
    phone.on("Does the gate stick?")
    phone.status("✓ Sent")
    (phone.record.parent / "test-results.md").unlink()
    with phone.answered_by("answers"):
        phone.link("All questions")
        phone.sees("isn't up to date yet")
        assert phone.tab.get_by_role("button", name="Copy for the agent").count() == 0
    phone.tab.reload()
    phone.tab.get_by_role("button", name="Copy for the agent").wait_for()
    assert "as expected: q1" in phone.results()


def test_answering_is_off(tmp_path, tab):
    put(tmp_path, invented.trying())
    with running(settings(tmp_path)) as port:
        url = f"http://localhost:{port}/allotment/path-lights/"
        tab.goto(url)
        tab.locator(".needs-c").get_by_role("button").first.click()
        assert "Do the lights come on?" in tab.locator("dialog[open]").inner_text()
        assert tab.locator(".go").count() == 0
        tab.goto(url + "#test/lights/q1")
        tab.reload()
        tab.get_by_text("Answering on this page has been turned off.").wait_for()
        assert tab.locator("#session button").count() == 0


def test_every_refusal_has_plain_words(phone):
    """Each code in the documentation, and nothing that a person can't read."""
    phone.open()
    table = (DOCS / "answering.md").read_text().split("| Status | `code` |")[1].split("\n\n")[0]
    codes = {code for line in table.splitlines()[2:] for code in re.findall("`([a-z-]+)`", line.split("|")[2])}
    assert len(codes) == 13
    for code in codes:
        body = json.dumps({"code": code, "why": "x"})
        with phone.answered_by("answers", status=409, content_type="application/json", body=body):
            phone.start()
            phone.tap("Front: Yes")
            phone.status("1 not sent yet")
            phone.link("‹ Overview")
            note = phone.tab.locator(".need .note").inner_text()
            assert "1 answer is kept on this phone." in note
            assert len(note) > 60, code
            phone.tab.evaluate("localStorage.clear()")


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_every_screen_fits_and_can_be_read(tmp_path, tab, scheme):
    given = invented.trying()
    lights = given["asks"][0]
    lights |= {"text": "W" * 140, "setup": "W" * 300}
    lights["questions"][0] |= {"text": "W" * 200, "rows": ["W" * 24, "Back"]}
    lights["questions"][3]["pick"] = ["W" * 40, "Red"]
    tab.emulate_media(color_scheme=scheme)
    record = put(tmp_path, given)
    with running(settings(tmp_path, answering="this-machine")) as port:
        phone = Session(tab, record, f"http://localhost:{port}/allotment/path-lights/")
        phone.open("#test")
        phone.tap("Yes, start")
        phone.tap("Back: No")
        tab.locator("textarea").fill("W" * 400)
        phone.open("#test/lights/q3")
        tab.get_by_role("textbox").fill("61")
        phone.tap("Save")
        places = [f"#test/lights/q{n}" for n in range(1, 7)]
        for place in ("", "#test", *places, "#test/merge/q1", LIST, "#results"):
            phone.open(place)
            for width, height in ((360, 640), (390, 844), (768, 1024), (1280, 860)):
                tab.set_viewport_size({"width": width, "height": height})
                tab.wait_for_timeout(60)
                assert tab.evaluate("document.documentElement.scrollWidth <= innerWidth"), f"{place} at {width}"
            assert tab.evaluate(CONTRAST, ["body", ".needs-c, #session"]) == [], place
            tall = "[...document.querySelectorAll('.big')].filter(b => b.clientHeight && b.offsetHeight < 54)"
            assert tab.evaluate(f"{tall}.length") == 0
        phone.expect_noise()
