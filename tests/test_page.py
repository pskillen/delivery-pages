"""The page in a real browser. `browser.js` measures what is drawn."""

import base64
import json
import os
import shutil
from pathlib import Path

import invented
import pytest
from serving import canary, proxied, put, running, settings

from delivery_pages import changes, cli, store
from delivery_pages.page import records

pytestmark = pytest.mark.browser
pytest.importorskip("playwright.sync_api", reason="needs `uv sync --group browser`")

WIDTHS = (360, 390, 768, 1280)
MEASURE = (Path(__file__).parent / "browser.js").read_text()
LAYOUT_RULES = (Path(__file__).parent / "layout.js").read_text()
CONTRAST = (Path(__file__).parent / "contrast.js").read_text()
RANDOM = int(os.environ.get("RANDOM_RECORDS", "24"))


@pytest.fixture(scope="module")
def root(tmp_path_factory):
    return tmp_path_factory.mktemp("code")


@pytest.fixture(scope="module")
def site(root):
    for make in invented.ALL:
        put(root, make())
    for seed in range(RANDOM):
        put(root, invented.random_record(seed))
    with running(settings(root)) as port:
        yield f"http://127.0.0.1:{port}/"


@pytest.fixture
def garden(tmp_path):
    """One delivery with a server of its own, for a test to change. The record's path and the page's address."""
    path = put(tmp_path, invented.garden())
    with running(settings(tmp_path)) as port:
        yield path, f"http://127.0.0.1:{port}/allotment/herb-garden/"


def slugs():
    return [make()["delivery"] for make in invented.ALL] + [f"random-{seed}" for seed in range(RANDOM)]


def opened_everything(tab) -> None:
    """As if the reader had opened every phase and every fold."""
    tab.evaluate(
        """async () => {
          const { phases } = await (await fetch("data.json")).json();
          const opened = Object.fromEntries(phases.flatMap((p) => [[p.id, true], [`${p.id}:done`, true]]));
          sessionStorage.setItem(`delivery-pages.opened ${location.pathname}`, JSON.stringify(opened));
        }"""
    )
    tab.reload()
    tab.wait_for_selector(".dia-c")


@pytest.mark.parametrize("slug", slugs())
def test_nothing_overlaps_crosses_or_scrolls_sideways(site, tab, slug):
    tab.goto(f"{site}allotment/{slug}/")
    tab.wait_for_selector(".dia-c")
    for state in ("as it opens", "all open"):
        if state == "all open":
            opened_everything(tab)
        for width in WIDTHS:
            tab.set_viewport_size({"width": width, "height": 800})
            tab.wait_for_timeout(60)
            assert tab.evaluate(MEASURE) == [], f"{state}, {width} wide"


def test_the_measuring_notices(site, tab):
    """Each thing `browser.js` looks for, done to a good page."""
    tab.goto(f"{site}allotment/skipping/")
    tab.wait_for_selector("#dia svg")
    harm = {
        "wide": "document.querySelector('.repo').style.width = '2000px'",
        "overlaps": "document.querySelector('.row .node + .node').style.left = '-60px'",
        "crosses": "document.querySelector('.ph svg').style.top = '30px'",
        "13px": "document.querySelector('.node .title').style.fontSize = '13px'",
        "wider than itself": "document.querySelector('.row .node .title').textContent = 'm'.repeat(90);"
        "document.querySelector('.row .node').style.cssText = 'white-space: nowrap; overflow: hidden'",
        "leaves its frame": "document.querySelector('.ph svg').style.left = '-900px'",
    }
    for says, script in harm.items():
        tab.reload()
        tab.wait_for_selector("#dia svg")
        assert tab.evaluate(MEASURE) == []
        tab.evaluate(script)
        assert any(says in wrong for wrong in tab.evaluate(MEASURE)), says


@pytest.mark.parametrize("columns", [2, 3])
def test_layout_rules(site, tab, columns):
    """On 300 random records: every step is in one place, no row is too wide, and every arrow points down."""
    records = [as_sent(invented.random_record(seed)) for seed in range(1000, 1300)]
    tab.goto(site)
    wrong = tab.evaluate(
        LAYOUT_RULES,
        [records, columns],
    )
    assert wrong == []


def as_sent(data: dict) -> dict:
    from delivery_pages.model import Delivery
    from delivery_pages.page import view
    from delivery_pages.page.records import Entry

    entry = Entry(Path("delivery.yaml"), None, Delivery.load(data))
    return json.loads(json.dumps(view.delivery([entry], lambda repo, slug: [], None, 2)))


@pytest.mark.parametrize("width", [390, 1280])
def test_the_main_screens(site, tab, width):
    tab.set_viewport_size({"width": width, "height": 800})
    tab.goto(site)
    needs = tab.locator(".card", has=tab.get_by_role("heading", name="Needs you"))
    assert "1 thing for you" in needs.get_by_role("link", name="herb-garden").inner_text()
    needs.get_by_role("link", name="herb-garden").click()

    tab.get_by_role("heading", name="Needs you (1)").wait_for()
    assert tab.get_by_text("At the same time").is_visible()
    assert tab.get_by_text("Check found: One bed is in the shade.").is_visible()
    tab.get_by_role("button", name="Colours").click()
    assert tab.locator(".key").inner_text().split("\n") == [
        "Done", "Active", "Needs you", "Blocked", "To do", "Parked", "Dropped"
    ]  # fmt: skip
    assert tab.evaluate(MEASURE) == []

    tab.get_by_role("button", name="Bed layout").first.click()
    sheet = tab.get_by_role("dialog")
    for words in ("Bed frames", "Fix: now, round 1", "Builder: Opus", "Checker: Sonnet", "Bed plan"):
        assert sheet.get_by_text(words).first.is_visible(), words
    assert sheet.get_by_text("You approved version 1; this is version 2.").is_visible()
    tab.keyboard.press("Escape")
    assert not sheet.is_visible()
    assert "Bed layout" in tab.evaluate("document.activeElement.textContent")

    tab.get_by_role("link", name="Phases").click()
    tab.get_by_role("link", name="What to look at in the beds").wait_for()
    tab.get_by_role("button", name="Design").click()
    assert tab.get_by_text("Heavy clay, so the beds must be raised.").is_visible()
    assert tab.get_by_text("None yet").count() == 3
    assert tab.evaluate(MEASURE) == []

    tab.get_by_role("link", name="Documents").click()
    tab.get_by_role("button", name="All", exact=True).wait_for()
    assert tab.locator("main .doc").count() == 3
    tab.get_by_role("button", name="Test plan").click()
    assert tab.locator("main .doc").count() == 1
    assert "waiting for you" in tab.locator("main .doc").inner_text()
    assert tab.evaluate(MEASURE) == []
    tab.locator("main .doc").click()
    assert tab.locator(".md strong").inner_text() == "words"
    assert "waiting for you" in tab.locator(".wrap > .mut").inner_text()
    assert tab.get_by_role("heading", name="What to look at in the beds").count() == 1
    assert tab.evaluate(MEASURE) == []

    tab.go_back()
    tab.get_by_role("link", name="Notes").click()
    tab.get_by_text("No notes yet.").wait_for()
    tab.get_by_role("link", name="All deliveries").click()
    tab.get_by_role("heading", name="Deliveries").wait_for()
    assert tab.evaluate(MEASURE) == []


def test_a_test_plan_shows_in_the_phase_whose_ask_needs_it(tmp_path, tab):
    data = invented.garden()
    data["asks"][0]["doc"] = "checks"
    next(d for d in data["docs"] if d["id"] == "checks")["step"] = "butts"
    put(tmp_path, data)
    with running(settings(tmp_path)) as port:
        tab.goto(f"http://127.0.0.1:{port}/allotment/herb-garden/#phases")
        tab.locator(".pr", has_text="Raised beds").get_by_role("link", name="What to look at").wait_for()
        assert tab.get_by_role("link", name="What to look at").count() == 2


def test_everything_by_keyboard(site, tab):
    tab.goto(f"{site}allotment/herb-garden/")
    tab.get_by_role("button", name="Design").focus()
    tab.keyboard.press("Enter")
    fold = tab.get_by_role("button", name="Design fold")
    assert fold.get_attribute("aria-expanded") == "true"
    assert fold.evaluate("(e) => e === document.activeElement")
    tab.keyboard.press("Tab")
    tab.keyboard.press("Enter")
    assert tab.get_by_role("dialog", name="Survey the soil").is_visible()
    tab.keyboard.press("Tab")  # It stays inside.
    assert tab.evaluate("document.querySelector('dialog').contains(document.activeElement) || !document.hasFocus()")


def test_a_change_shows_without_moving_the_reader(garden, tab):
    path, address = garden
    tab.goto(address)
    tab.get_by_role("button", name="Design").click()
    tab.get_by_role("button", name="Draw the plan").wait_for()
    target = tab.get_by_role("button", name="Cut the signs").first
    target.scroll_into_view_if_needed()
    tab.evaluate("scrollBy(0, 200)")
    before = target.bounding_box()["y"]
    store.update(path, lambda d: changes.step_status(d, "words", "done"))
    store.update(path, lambda d: changes.answer(d, "soil", "Peat-free"))
    tab.get_by_text("Nothing needs you.").wait_for(timeout=8000)
    assert abs(target.bounding_box()["y"] - before) < 1.5
    assert tab.get_by_role("button", name="Draw the plan").count() == 1, "the phase the reader opened has closed"


def test_an_open_sheet_stays_open_and_changes(garden, tab):
    path, address = garden
    tab.goto(address)
    tab.get_by_role("button", name="Bed layout").first.click()
    store.update(path, lambda d: changes.stage(d, "layout", "fix", "done"))
    tab.get_by_role("dialog").get_by_text("Fix: done, round 1").wait_for()


def test_a_change_leaves_the_focus_in_a_sheet_where_it_is(garden, tab):
    path, address = garden
    url = "https://github.com/example/garden/pull/"
    for number in (7, 8):
        store.update(path, lambda d, n=number: changes.pr_add(d, "layout", f"{url}{n}"))
    tab.goto(address)
    tab.get_by_role("button", name="Bed layout").first.click()
    sheet = tab.get_by_role("dialog")
    focus = "document.activeElement.textContent"
    for name, words in (("#8", "#8"), ("Bed plan", "Bed plan"), ("Close", "Close")):
        sheet.get_by_text(name, exact=True).evaluate("(e) => e.closest('a, button').focus()")
        store.update(path, lambda d, news=f"News {name}": changes.log(d, news))
        tab.get_by_text(f"News {name}").first.wait_for(state="attached")
        assert words in tab.evaluate(focus)


def test_a_phase_on_show_stays_open_when_it_finishes(garden, tab):
    path, address = garden
    tab.goto(address)
    tab.get_by_role("button", name="Write the labels").first.wait_for()
    store.update(path, lambda d: changes.step_status(d, "words", "done"))
    store.update(path, lambda d: changes.step_hold(d, "signs", "dropped"))
    tab.locator(".node.dropped").wait_for()
    assert tab.locator(".node", has_text="Write the labels").is_visible()
    tab.reload()
    tab.locator(".node", has_text="Labels and signs").wait_for()
    assert tab.locator(".node", has_text="Write the labels").count() == 0


def finished_phase(count: int, *more: dict) -> dict:
    steps = [invented.step(f"d{n}", "p", f"Dig hole {n}", "done") for n in range(count)]
    return invented.record("holes", "Dig holes", [invented.phase("p", "Holes")], [*steps, *more])


@pytest.mark.parametrize(("count", "folds"), [(3, False), (4, True)])
def test_more_than_three_finished_steps_fold_in_a_phase_under_way(tmp_path, tab, count, folds):
    put(tmp_path, finished_phase(count, invented.step("fill", "p", "Fill them in", "active")))
    with running(settings(tmp_path)) as port:
        tab.goto(f"http://127.0.0.1:{port}/allotment/holes/")
        tab.locator(".node", has_text="Fill them in").wait_for()
        fold = tab.locator(".node", has_text=f"{count} steps done")
        assert fold.count() == folds
        assert tab.locator(".node", has_text="Dig hole").count() == (0 if folds else count)
        if folds:
            fold.click()
            assert tab.locator(".node", has_text="Dig hole").count() == count


@pytest.mark.parametrize("leaves", [False, True])
def test_a_finished_phase_the_reader_opened_stays_as_it_was(tmp_path, tab, leaves):
    path = put(tmp_path, finished_phase(4))
    with running(settings(tmp_path)) as port:
        tab.goto(f"http://127.0.0.1:{port}/allotment/holes/")
        tab.get_by_role("button", name="Holes").click()
        assert tab.locator(".node", has_text="Dig hole").count() == 4
        if leaves:
            tab.goto(f"http://127.0.0.1:{port}/")
        store.update(path, lambda d: changes.step_add(d, "fill", "Fill them in", "p", "research"))
        if leaves:
            tab.wait_for_timeout(1500)  # Until the server looks again, so that the first answer has the new step.
            tab.go_back()
        tab.locator(".node", has_text="Fill them in").wait_for()
        assert tab.locator(".node", has_text="Dig hole").count() == 4
        tab.get_by_role("button", name="Holes fold").click()
        tab.locator(".node", has_text="Holes").click()
        tab.locator(".node", has_text="4 steps done").wait_for()


def test_a_broken_record_keeps_the_last_good_page(garden, tab):
    path, address = garden
    good = path.read_text()
    tab.goto(address)
    tab.get_by_text("Bed layout").first.wait_for()
    path.write_text(good.replace("status: active", "status: digging"))
    tab.get_by_text("The record is broken, so this is the last good version").wait_for()
    assert "can't be 'digging'" in tab.locator(".note").first.inner_text()
    assert tab.get_by_text("Bed layout").first.is_visible()
    path.write_text(good)
    tab.get_by_text("The record is broken").wait_for(state="detached")


def test_a_record_broken_while_the_server_was_away(tmp_path, tab):
    path = put(tmp_path, invented.garden())
    with running(settings(tmp_path)) as port:
        tab.goto(f"http://127.0.0.1:{port}/allotment/herb-garden/")
        tab.get_by_text("Bed layout").first.wait_for()
    path.write_text(path.read_text().replace("status: active", "status: digging"))
    with running(settings(tmp_path), port):
        tab.get_by_text("The record of allotment/herb-garden is broken").wait_for()
        assert "This is how it last stood." in tab.locator(".note").inner_text()
        assert tab.get_by_text("Bed layout").first.is_visible()
        path.unlink()
        tab.get_by_text("This delivery's record has gone").wait_for()
    tab.said.clear()  # The browser logs each refused request.


def test_gone_quiet(tmp_path, tab):
    put(tmp_path, invented.garden() | {"updated": "2020-04-02T15:20Z"})
    put(tmp_path, invented.garden() | {"delivery": "fresh", "updated": store.now()})
    with running(settings(tmp_path)) as port:
        tab.goto(f"http://127.0.0.1:{port}/allotment/herb-garden/")
        assert "Gone quiet: Bed layout is active, but nothing has changed for" in tab.locator(".note").inner_text()
        tab.goto(f"http://127.0.0.1:{port}/allotment/fresh/")
        tab.get_by_text("Bed layout").first.wait_for()
        assert tab.locator(".note").count() == 0


@pytest.mark.parametrize("address", ["", "allotment/herb-garden/"])
def test_an_open_page_goes_quiet(tmp_path, tab, address):
    put(tmp_path, invented.garden() | {"updated": store.now()})
    with running(settings(tmp_path)) as port:
        tab.clock.install()
        tab.goto(f"http://127.0.0.1:{port}/{address}")
        tab.get_by_text("herb-garden").first.wait_for()
        assert tab.get_by_text("quiet").count() == 0
        tab.clock.fast_forward("03:00:00")
        tab.get_by_text("quiet for 3 hours" if not address else "nothing has changed for 3 hours").wait_for()


def test_waiting_for_another_delivery_is_not_quiet(tmp_path, tab):
    theirs = invented.step("roof", "p", "Their part", "active", kind="external", external="shed/roof")
    put(tmp_path, invented.record("main", "Main", [invented.phase("p", "P")], [theirs], updated="2020-04-02T15:20Z"))
    with running(settings(tmp_path)) as port:
        tab.goto(f"http://127.0.0.1:{port}/")
        assert "quiet" not in tab.get_by_role("link", name="main").inner_text()
        tab.goto(f"http://127.0.0.1:{port}/allotment/main/")
        tab.get_by_text("Their part").first.wait_for()
        assert tab.locator(".note").count() == 0


def test_since_you_last_looked(garden, tab):
    path, address = garden
    state = path.parents[3] / "state/looked.json"
    state.parent.mkdir()
    tab.goto(address)
    assert tab.locator(".since-c .up span:not(.label)").first.inner_text() == "Digging has begun for the water butts."
    assert tab.get_by_role("button", name="1 earlier").is_visible()
    tab.wait_for_timeout(300)
    assert "allotment/herb-garden" in json.loads(state.read_text())


@pytest.mark.parametrize(("looked", "new"), [("15:20:05", True), ("15:21:00", False)])
def test_an_update_in_the_minute_you_looked_is_new(tmp_path, tab, looked, new):
    put(tmp_path, invented.garden() | {"updates": [{"at": "2020-04-02T15:20Z", "text": "Digging has begun."}]})
    (tmp_path / "state").mkdir()
    times = {"before": None, "now": f"2020-04-02T{looked}+00:00"}
    (tmp_path / "state/looked.json").write_text(json.dumps({"allotment/herb-garden": times}))
    with running(settings(tmp_path)) as port:
        tab.goto(f"http://127.0.0.1:{port}/allotment/herb-garden/")
        tab.get_by_role("heading", name="Since you last looked").wait_for()
        assert tab.get_by_text("Digging has begun.").count() == new
        assert tab.get_by_text("Nothing new since").count() == (not new)


def test_behind_a_proxy_that_strips_a_prefix(tmp_path, tab):
    path = put(tmp_path, invented.garden())
    with (
        running(settings(tmp_path, allowed_hosts=("pages.example",))) as port,
        proxied(port, "/deliveries", "pages.example") as (public, asked),
    ):
        tab.goto(f"http://127.0.0.1:{public}/deliveries/")
        tab.get_by_role("link", name="herb-garden").click()
        tab.get_by_role("link", name="Documents").click()
        tab.get_by_role("link", name="Garden plan").click()
        assert tab.locator(".md strong").is_visible()
        tab.get_by_role("link", name="herb-garden").click()
        tab.get_by_role("link", name="All deliveries").click()
        tab.get_by_role("heading", name="Deliveries").wait_for()
        tab.goto(f"http://127.0.0.1:{public}/deliveries/allotment/herb-garden")
        assert tab.url.endswith("/deliveries/allotment/herb-garden/")
        store.update(path, lambda d: changes.log(d, "News through the proxy"))
        tab.get_by_text("News through the proxy").wait_for()
    assert "/deliveries/allotment/herb-garden/looked" in asked
    assert [a for a in asked if not a.startswith("/deliveries/")] == []


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_the_theme_follows_the_device_until_it_is_chosen(site, tab, scheme):
    tab.emulate_media(color_scheme=scheme)
    tab.goto(site)
    background = "getComputedStyle(document.body).backgroundColor"
    first = tab.evaluate(background)
    assert first == {"light": "rgb(246, 247, 249)", "dark": "rgb(14, 18, 24)"}[scheme]
    tab.get_by_role("button", name="Light / dark").click()
    second = tab.evaluate(background)
    assert second != first
    tab.reload()
    assert tab.evaluate(background) == second


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_every_box_can_be_read(site, tab, scheme):
    tab.emulate_media(color_scheme=scheme)
    tab.goto(f"{site}allotment/every-status/")
    tab.wait_for_selector("#dia")
    opened_everything(tab)
    assert tab.locator("#dia small", has_text="Blocked:").count() > 1
    assert tab.evaluate(CONTRAST, ["#dia", ".node"]) == []


def test_the_dot_keeps_still_when_asked(garden, tab):
    _, address = garden
    tab.goto(address)
    tab.locator(".stage.active").first.wait_for()
    dot = "getComputedStyle(document.querySelector('.stage.active'), '::before').animationName"
    assert tab.evaluate(dot) == "none"
    tab.emulate_media(reduced_motion="no-preference")
    assert tab.evaluate(dot) == "pulse"


def test_text_from_a_record_is_never_markup(tmp_path, tab):
    nasty = "<img src=x onerror=alert(1)><b>bold</b>"
    data = invented.garden() | {"title": nasty}
    data["steps"][0] |= {"title": nasty, "outcome": nasty}
    data["asks"][0] |= {"text": nasty, "why": nasty, "recommend": nasty}
    data["phases"][0]["title"] = nasty
    data["phases"][1]["milestone"] = "<i>x</i>"
    data["updates"].append({"at": "2030-04-03T09:00Z", "text": nasty})
    data["docs"][0]["title"] = nasty
    write(put(tmp_path, data), "docs/plan.md", "Some words")
    with running(settings(tmp_path)) as port:
        base = f"http://127.0.0.1:{port}/allotment/herb-garden/"
        for address in (base, f"{base}#phases", f"{base}#documents", f"{base}docs/plan"):
            tab.goto("about:blank")
            tab.goto(address)
            tab.get_by_text("<img src=x").first.wait_for()
            assert tab.locator("img, main b b").count() == 0


# --- Documents -----------------------------------------------------------------------------------------------------

PICTURE = base64.b64decode(  # One dot.
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
)
AWKWARD = f"""# Everything at once

A [link](other.md#there) and `{"long/" * 40}`.

![A dot](shots/dot.png)

## A wide table

| {" | ".join(f"Column {n}" for n in range(12))} |
|{"---|" * 12}
| {" | ".join("Some words in a cell" for _ in range(12))} |

- one
  - two
    - three
      1. four
      2. {"m" * 120}

- [ ] to do
- [x] done

## Code

```python
print("{"x" * 200}")
```

## A diagram

```mermaid
flowchart LR
  a["Dig<br/>the beds"] --> b[Plant] --> c[Water] --> d[Wait] --> e[Weed] --> f[Pick] --> g[Eat] --> h[Rest]
```

```mermaid
not a diagram
```

## The end

{"Words. " * 300}
"""


def until(tab, script, *given):
    """Playwright's own way of waiting for a script needs `eval`, which the page doesn't allow."""
    for _ in range(200):
        if tab.evaluate(script, *given):
            return
        tab.wait_for_timeout(50)
    raise AssertionError(f"never true: {script}")


def write(path, name, content):
    file = path.parent / name
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_bytes(content if isinstance(content, bytes) else content.encode())


@pytest.mark.parametrize("scheme", ["light", "dark"])
@pytest.mark.parametrize("width", WIDTHS)
def test_an_awkward_document(garden, tab, width, scheme):
    path, address = garden
    write(path, "docs/plan.md", AWKWARD)
    write(path, "docs/shots/dot.png", PICTURE)
    write(path, "docs/other.md", "# Other\n\n## There")
    tab.emulate_media(color_scheme=scheme)
    tab.set_viewport_size({"width": width, "height": 800})
    tab.goto(f"{address}docs/plan")
    diagram = tab.locator(".diagram img")
    diagram.wait_for()
    tab.get_by_text("This diagram can't be drawn").wait_for()
    assert tab.locator("pre.mermaid").inner_text().strip() == "not a diagram"
    assert tab.evaluate(MEASURE) == []
    assert tab.evaluate(CONTRAST, [".md", ".md"]) == []
    assert tab.evaluate("document.querySelector('.md img').naturalWidth") == 1
    # Its text is written in 16px.
    scale = diagram.evaluate("(e) => e.getBoundingClientRect().width / e.naturalWidth")
    assert (0.74 if width < 900 else 0.59) < scale < 1.01
    whole = tab.get_by_role("button", name="See the whole diagram")
    assert whole.count() == (width < 900)
    if whole.count():
        whole.click()
        assert tab.evaluate("[document.querySelector('.diagram')].every((e) => e.scrollWidth <= e.clientWidth)")
        tab.get_by_role("button", name="Make it readable").click()
    assert tab.locator(".toc").evaluate("(e) => e.open") == (width >= 900)
    if width < 900:
        tab.get_by_text("Contents").click()
    tab.get_by_role("link", name="The end").click()
    assert tab.get_by_role("heading", name="The end").bounding_box()["y"] < 400
    tab.get_by_role("link", name="link").click()
    tab.get_by_role("heading", name="There").wait_for()
    assert tab.url.endswith("/files/docs/other.md#there")


def test_whoever_comes_for_one_part_stays_there(garden, tab):
    path, address = garden
    write(path, "docs/shots/dot.png", PICTURE)
    write(
        path,
        "docs/plan.md",
        AWKWARD.replace("not a diagram", "flowchart TD\n" + "\n".join(f"a{n}-->a{n + 1}" for n in range(12))),
    )
    tab.goto(f"{address}docs/plan#the-end")
    until(tab, "document.querySelectorAll('.diagram').length === 2")
    tab.wait_for_timeout(100)
    assert -5 < tab.get_by_role("heading", name="The end").bounding_box()["y"] < 60


def test_a_diagram_follows_the_theme(garden, tab):
    path, address = garden
    write(path, "docs/shots/dot.png", PICTURE)
    write(path, "docs/plan.md", AWKWARD)
    tab.goto(f"{address}docs/plan")
    tab.locator(".diagram img").wait_for()
    before = tab.locator(".diagram img").get_attribute("src")
    tab.get_by_role("button", name="Light / dark").click()
    until(tab, "(before) => document.querySelector('.diagram img')?.getAttribute('src') !== before", before)


def test_hostile_documents_run_nothing(garden, tab):
    """In a real browser, through Markdown, a diagram, a picture and a mock-up."""
    path, address = garden
    script = "<script>top.document.title = 'harmed'; fetch('/harm')</script>"
    picture = f"<svg xmlns='http://www.w3.org/2000/svg' width='9' height='9' onload='alert(1)'>{script}</svg>"
    write(path, "docs/bad.svg", picture)
    text = f"""# Bad

{script}<img src=x onerror="document.title = 'harmed'">

<svg onload="document.title = 'harmed'"></svg> [x](javascript:document.title='harmed') ![x](bad.svg)

```mermaid
flowchart LR
  a["<img src=x onerror=alert(1)>{script}"] --> b[Good]
  click b href "javascript:alert(1)"
  click a call alert()
```
"""
    write(path, "docs/plan.md", text)
    dialogs, asked = [], []
    tab.on("dialog", lambda d: (dialogs.append(d.message), d.dismiss()))
    tab.on("request", lambda r: asked.append(r.url))
    tab.goto(f"{address}docs/plan")
    tab.locator(".diagram img, .note").first.wait_for()
    tab.wait_for_timeout(300)
    assert tab.title() == "Garden plan · herb-garden"
    tab.goto(f"{address}files/docs/bad.svg")
    assert tab.title() != "harmed"
    assert dialogs == []
    assert not [url for url in asked if "harm" in url]
    tab.said.clear()  # What was refused.


def test_a_mock_up_works_but_reaches_nothing(garden, tab, monkeypatch):
    monkeypatch.setattr(records, "LOOK_AGAIN_SECONDS", 0)
    path, address = garden
    page = """<!doctype html><title>Mock</title><link rel="stylesheet" href="look.css">
      <h1>Before</h1><img src="dot.png">
      <script>
        const tries = {
          parent: () => parent.document.title,
          cookies: () => document.cookie,
          storage: () => { localStorage.setItem("a", 1); if (localStorage.getItem("a") !== "1") throw Error("lost"); },
          top: () => { if (top === window) throw Error("alone"); top.location = "/harm-top"; },
          popup: () => { if (!open("/harm-popup")) throw Error("refused"); },
          form: () => {
            const form = Object.assign(document.createElement("form"), { action: "/harm-form" });
            document.body.append(form);
            form.submit();
          },
        };
        const said = {};
        for (const [name, attempt] of Object.entries(tries)) {
          try { attempt(); said[name] = "worked"; } catch (error) { said[name] = "refused"; }
        }
        const load = (tag, src) => new Promise((resolve) => {
          const [onload, onerror] = [() => resolve("worked"), () => resolve("refused")];
          document.body.append(Object.assign(document.createElement(tag), { src, onload, onerror }));
        });
        Promise.all([
          fetch("/data.json").then(() => "worked", () => "refused"),
          load("img", "/icon.svg"),
          load("script", "/theme.js"),
        ]).then(([fetched, image, script]) => {
          document.querySelector("h1").textContent = JSON.stringify({ ...said, fetched, image, script });
        });
      </script>"""
    write(path, "docs/mock.html", page)
    write(path, "docs/look.css", "h1 { color: rgb(1, 2, 3) }")
    write(path, "docs/dot.png", PICTURE)
    store.update(
        path, lambda d: changes.doc_publish(d, "docs/mock.html", "sha256:" + "0" * 64, step="layout", kind="mock-up")
    )
    asked = []
    tab.goto(address)
    tab.get_by_text("Bed layout").first.wait_for()  # Otherwise the page's own request for its data may be heard too.
    tab.on("request", lambda r: asked.append(r.url))
    for show in (f"{address}docs/mock", f"{address}docs/mock?alone"):
        tab.goto(show)
        inner = tab.frame_locator("iframe.mock")
        title = inner.get_by_role("heading", name="fetched")
        title.wait_for()
        said = json.loads(title.inner_text())
        expected = dict.fromkeys(("cookies", "popup", "fetched", "image", "script"), "refused") | {"storage": "worked"}
        assert expected.items() <= said.items()
        assert (said["parent"], said["top"]) == ("refused", "refused")
        assert title.evaluate("(e) => getComputedStyle(e).color") == "rgb(1, 2, 3)"
        assert inner.locator("img").first.evaluate("(e) => e.naturalWidth") == 1
        assert tab.url == show
    assert not [url for url in asked if "harm-popup" in url or "harm-form" in url or "data.json" in url]
    tab.said.clear()


WAYS_OUT = {
    "location": "<script>location.href = 'http://OUT/?' + document.title</script>",
    "refresh": "<meta http-equiv=refresh content='0;url=http://OUT/'>",
    "refresh before all else": "<!--><meta http-equiv=refresh content='0;url=http://OUT/'>--><!doctype html>",
    "link": "<a id=go href='http://OUT/'>Go</a>",
    "speculation": """<script type=speculationrules>
      {"prefetch": [{"source": "list", "urls": ["http://OUT/"]}], "prerender": [{"source": "list", "urls": ["http://OUT/"]}]}
      </script>""",
    "call": """<script>
      const call = new RTCPeerConnection(
        { iceServers: [{ urls: "turn:OUT?transport=udp", username: "words", credential: "x" }] });
      call.createDataChannel("a");
      call.createOffer().then((offer) => call.setLocalDescription(offer));
      </script>""",
}


@pytest.mark.parametrize("way", WAYS_OUT)
def test_a_mock_up_has_no_way_out(tmp_path, tab, way):
    """Whichever way its address is opened. The canary really hears each of them when nothing stops it."""
    path = put(tmp_path, invented.garden())

    def visit(address) -> None:
        tab.goto(address, wait_until="commit")
        tab.wait_for_timeout(300)
        for frame in tab.frames:
            if frame.locator("#go").count():
                frame.locator("#go").click(no_wait_after=True)
        tab.wait_for_timeout(300)

    with (
        canary(path.parent) as (outside, heard),
        running(settings(tmp_path, allowed_hosts=("pages.example",))) as port,
        proxied(port, "", "pages.example", without="sec-fetch-dest") as (old, _),
    ):
        write(path, "mock.html", WAYS_OUT[way].replace("OUT", f"127.0.0.1:{outside}") + "<title>Mock</title><p>Words")
        visit(f"http://127.0.0.1:{outside}/mock.html")
        for _ in range(100):
            if heard:
                break
            tab.wait_for_timeout(50)
        assert heard
        tab.goto("about:blank")
        tab.wait_for_timeout(100)
        heard.clear()
        for server in (port, old):  # An old browser doesn't say what it wants a page for.
            for address in ("mock.html", "mock.html?alone", "mock.html?frame"):
                visit(f"http://127.0.0.1:{server}/allotment/herb-garden/files/{address}")
                assert tab.url.partition("?")[0].endswith("/files/mock.html")
                assert tab.locator("iframe.mock").count() == 1, address
                assert heard == [], address
    tab.said.clear()


def test_other_files_and_folders(garden, tab):
    path, address = garden
    write(path, "loose note.md", "# Loose")
    write(path, "shots/one/dot.png", PICTURE)
    tab.goto(f"{address}#documents")
    tab.get_by_role("link", name="loose note.md").wait_for()
    assert tab.evaluate(MEASURE) == []
    tab.get_by_role("link", name="shots/ 1 file").click()
    tab.get_by_role("link", name="one/ 1 file").click()
    tab.get_by_role("link", name="Up").click()
    tab.get_by_role("link", name="Up").click()
    tab.get_by_role("link", name="loose note.md").click()
    tab.get_by_role("heading", name="Loose").wait_for()


def test_documents_behind_a_proxy(tmp_path, tab):
    path = put(tmp_path, invented.garden())
    write(path, "docs/plan.md", AWKWARD)
    write(path, "docs/shots/dot.png", PICTURE)
    write(path, "docs/other.md", "# Other\n\n[back](plan.md)\n\n![A dot](shots/dot.png)")
    write(path, "docs/checks.html", "<h1>Mock</h1>")
    cli.main(["doc", "publish", "docs/plan.md", "--record", str(path)])
    with (
        running(settings(tmp_path, allowed_hosts=("pages.example",))) as port,
        proxied(port, "/deliveries", "pages.example") as (public, asked),
    ):
        base = f"http://127.0.0.1:{public}/deliveries/allotment/herb-garden/"
        for start in ("docs/plan", "docs/plan/v2"):
            tab.goto(f"{base}{start}")
            tab.locator(".diagram img").wait_for()
            assert tab.evaluate("document.querySelector('.md img').naturalWidth") == 1
            tab.get_by_role("link", name="link").click()
            tab.get_by_role("heading", name="Other").wait_for()
            until(tab, "document.querySelector('.md img').naturalWidth === 1")
            tab.get_by_role("link", name="back").click()
            tab.get_by_role("heading", name="Everything at once").wait_for()
            assert tab.url == f"{base}docs/plan"
        tab.goto(f"{base}files/docs/")
        tab.get_by_role("link", name="checks.html").click()
        tab.frame_locator("iframe.mock").get_by_role("heading", name="Mock").wait_for()
    assert [a for a in asked if not a.startswith("/deliveries/")] == []


def test_a_finished_delivery_says_whether_its_folder_can_go(tmp_path, tab):
    path = put(tmp_path, invented.settled() | {"finished": "2030-04-03T10:00Z"})
    write(path, "docs/plan.md", AWKWARD)
    write(path, "docs/shots/dot.png", PICTURE)
    given = settings(tmp_path)
    with running(given) as port:
        tab.goto(f"http://127.0.0.1:{port}/allotment/herb-garden/")
        kept = tmp_path / "state/archive/allotment/herb-garden/.kept.json"
        for _ in range(200):
            if kept.exists():
                break
            tab.wait_for_timeout(50)
        tab.reload()
        tab.get_by_text("Kept. This page and its documents stay when its folder goes.").wait_for()
        write(path, "late.md", "# Late")
        tab.wait_for_timeout(1100)
        tab.reload()
        tab.get_by_text("for now: the last changes haven't been copied yet.").wait_for()
    shutil.rmtree(path.parent)
    with running(given) as port:
        tab.goto(f"http://127.0.0.1:{port}/allotment/herb-garden/")
        tab.get_by_text("Its folder has gone. This is the copy that was kept.").wait_for()
        assert tab.evaluate(MEASURE) == []
        tab.goto(f"http://127.0.0.1:{port}/allotment/herb-garden/docs/plan")
        tab.locator(".diagram img").wait_for()
        assert tab.evaluate("document.querySelector('.md img').naturalWidth") == 1


def test_a_guided_ask_is_shown_as_text(tab, site):
    """The questions and answers so far. Nothing to answer with yet."""
    tab.goto(f"{site}allotment/guided-tests/")
    assert "6 questions on 2.1, 4 of 8 answered" in tab.locator(".needs-c").inner_text()
    tab.locator(".needs-c").get_by_role("link").or_(tab.locator(".needs-c").get_by_role("button")).first.click()
    sheet = tab.locator("dialog[open]")
    text = sheet.inner_text()
    for part in (
        "Wait until dark.",
        "Front: Yes",
        "Back: No (not what was expected). After a minute",
        "By the greenhouse: no answer yet",
        "Not sure (from chat)",
        "Merge PR 12 into main and deploy it to the test site?",
        "Also noticed: WWW",
    ):
        assert part in text, part
    assert sheet.locator("input, textarea, select").count() == 0


def test_a_row_says_which_revision_it_was_fine_on(tab, tmp_path):
    record = put(tmp_path, invented.tested())
    record.write_text(record.read_text().replace("2030-04", "2025-04"))

    def run(*args):
        assert cli.main([*args, "--record", str(record)]) == 0

    run("revision", "3.0", "Mended", "--retest", "lights")
    run("revision", "1.0", "An older one")
    run("answer", "lights", "q3=0", "--revision", "1.0")
    with running(settings(tmp_path)) as port:
        tab.goto(f"http://127.0.0.1:{port}/allotment/guided-tests/")
        tab.locator(".needs-c").get_by_role("link").or_(tab.locator(".needs-c").get_by_role("button")).first.click()
        text = tab.locator("dialog[open]").inner_text()
    assert "Front: fine on 2.1" in text
    assert "How many lamps are lit?\nnot asked again. Before: 0" in text


def test_an_old_ok_never_reads_like_one_that_holds(tab, tmp_path):
    record = put(tmp_path, invented.tested())
    record.write_text(record.read_text().replace("2030-04", "2025-04"))
    assert cli.main(["answer", "lights", "q6=yes", "--ok-in-chat", "--record", str(record)]) == 0
    assert cli.main(["revision", "3.0", "Mended", "--retest", "lights", "--record", str(record)]) == 0
    with running(settings(tmp_path)) as port:
        tab.goto(f"http://127.0.0.1:{port}/allotment/guided-tests/")
        tab.locator(".needs-c").get_by_role("button").first.click()
        text = tab.locator("dialog[open]").inner_text()
    assert "Merge PR 12 into main and deploy it to the test site?\nnot asked again. An OK never carries over" in text
    assert "go ahead" not in text
