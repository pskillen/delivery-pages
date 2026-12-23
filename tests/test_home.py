"""The list of all deliveries in a real browser: its groups, its order, and what the reader has chosen or has open."""

import json

import invented
import pytest
from serving import put, running, settings
from test_newer import upgrades  # noqa: F401

from delivery_pages import changes, store

pytestmark = pytest.mark.browser
pytest.importorskip("playwright.sync_api", reason="needs `uv sync --group browser`")

KEY = "delivery-pages.home"


def one(repo: str, slug: str, day: int, *steps: dict, **more) -> dict:
    """A delivery with one phase, last changed on that day in April."""
    phases = [invented.phase("p", "Everything")]
    return invented.record(slug, slug.capitalize(), phases, list(steps), updated=f"2020-04-{day:02}T12:00Z") | {
        "repo": repo,
        **more,
    }


def shelf() -> list[dict]:
    """One of each status in three repos, whose names sort another way when capitals count."""
    soil, ask = invented.owner("soil", "p", "Which soil")
    done = invented.step("a", "p", "Put it up", "done")
    return [
        one("allotment", "herb-garden", 1, soil, asks=[ask]),
        one("allotment", "bean-poles", 6, done, finished="2020-04-06T12:00Z"),
        one("allotment", "water-butts", 2, invented.step("a", "p", "Dig the drain", "active")),
        one("Orchard", "apple-press", 3, invented.step("a", "p", "Build the press", "active")),
        one("Orchard", "tree-ties", 5, invented.step("a", "p", "Tie the trees")),
        one(
            "beehives",
            "frame-store",
            4,
            invented.step("a", "p", "Buy timber", "blocked"),
            invented.step("b", "p", "Cut the frames", after="a"),
        ),
    ]


@pytest.fixture
def home(tmp_path, tab):
    """The list, open. The records' paths by slug."""
    paths = {data["delivery"]: put(tmp_path, data) for data in shelf()}
    with running(settings(tmp_path, quiet_hours=1_000_000)) as port:
        tab.goto(f"http://127.0.0.1:{port}/")
        tab.get_by_label("Group by").wait_for()
        yield paths
        tab.goto("about:blank")


def drawn(tab) -> dict[str, list[str]]:
    """The names under each heading."""
    script = """() => Object.fromEntries([...document.querySelectorAll(".home .card")].map((card) =>
      [card.querySelector("h2").textContent, [...card.querySelectorAll("a.d b")].map((b) => b.textContent)]))"""
    shown = tab.evaluate(script)
    assert list(shown) == tab.locator(".home h2").all_inner_texts()
    return shown


def in_order(shown: dict[str, list[str]]) -> list[tuple[str, list[str]]]:
    return list(shown.items())


def chosen(tab) -> tuple[str, str]:
    return tab.get_by_label("Group by").input_value(), tab.get_by_label("Sort by").input_value()


BY_STATUS = [
    ("Needs you", ["herb-garden"]),
    ("Working", ["tree-ties", "apple-press", "water-butts"]),
    ("On hold", ["frame-store"]),
    ("Finished", ["bean-poles"]),
]


def test_grouped_by_status_and_the_last_updated_first(home, tab):
    assert chosen(tab) == ("status", "updated")
    assert in_order(drawn(tab)) == BY_STATUS
    row = tab.get_by_role("link", name="tree-ties")
    assert "Orchard · updated 5 Apr" in row.inner_text()
    tab.get_by_label("Sort by").select_option("Name")
    assert drawn(tab)["Working"] == ["apple-press", "tree-ties", "water-butts"]


def test_grouped_by_repo(home, tab):
    tab.get_by_label("Group by").select_option("Repo")
    assert in_order(drawn(tab)) == [
        ("allotment", ["water-butts", "herb-garden", "bean-poles"]),
        ("beehives", ["frame-store"]),
        ("Orchard", ["tree-ties", "apple-press"]),
    ]
    assert "Orchard" not in tab.get_by_role("link", name="tree-ties").inner_text()
    assert tab.locator(".pill.needs-you").all_inner_texts() == ["1 thing for you"]
    tab.get_by_label("Sort by").select_option("Name")
    assert drawn(tab)["allotment"] == ["herb-garden", "water-butts", "bean-poles"]
    assert drawn(tab)["Orchard"] == ["apple-press", "tree-ties"]


def test_not_grouped(home, tab):
    tab.get_by_label("Group by").select_option("None")
    assert drawn(tab) == {
        "All": ["tree-ties", "frame-store", "apple-press", "water-butts", "herb-garden", "bean-poles"]
    }
    assert "Orchard · " in tab.get_by_role("link", name="tree-ties").inner_text()
    tab.get_by_label("Sort by").select_option("Name")
    assert drawn(tab) == {
        "All": ["apple-press", "frame-store", "herb-garden", "tree-ties", "water-butts", "bean-poles"]
    }


def news(tab, paths, slug: str, title: str) -> None:
    """The step under way there gets another name, and so the delivery is the last updated. Returns when it shows."""

    def rename(d):
        d["steps"][0]["title"] = title

    store.update(paths[slug], rename)
    tab.get_by_role("link", name=slug).get_by_text(title).wait_for()


def test_the_choice_is_remembered(home, tab):
    tab.get_by_label("Group by").select_option("Repo")
    tab.get_by_label("Sort by").select_option("Name")
    news(tab, home, "water-butts", "Lay the pipe")
    assert chosen(tab) == ("repo", "name")
    assert drawn(tab)["allotment"] == ["herb-garden", "water-butts", "bean-poles"]
    tab.reload()
    tab.get_by_label("Group by").wait_for()
    assert chosen(tab) == ("repo", "name")
    assert list(drawn(tab)) == ["allotment", "beehives", "Orchard"]


@pytest.mark.parametrize(
    ("kept", "shown"),
    [
        ("{", ("status", "updated")),
        ("null", ("status", "updated")),
        (json.dumps({"group": "colour", "sort": "constructor"}), ("status", "updated")),
        (json.dumps({"group": "none", "sort": "size"}), ("none", "updated")),
    ],
)
def test_an_unknown_choice_is_the_default(home, tab, kept, shown):
    tab.evaluate("([key, kept]) => localStorage.setItem(key, kept)", [KEY, kept])
    tab.reload()
    tab.get_by_label("Group by").wait_for()
    assert chosen(tab) == shown


def test_without_storage(home, tab):
    tab.add_init_script("Object.defineProperty(window, 'localStorage', { get() { throw new Error('none') } })")
    tab.reload()
    tab.get_by_label("Group by").wait_for()
    assert chosen(tab) == ("status", "updated")
    tab.get_by_label("Group by").select_option("Repo")
    assert list(drawn(tab)) == ["allotment", "beehives", "Orchard"]


def test_an_open_list_stays_open(home, tab):
    group = tab.get_by_label("Group by")
    group.click()
    is_open = "(e) => e.isConnected && e.matches(':open') && e === document.activeElement"
    same = group.element_handle()
    assert same.evaluate(is_open)
    news(tab, home, "water-butts", "Lay the pipe")
    store.update(home["herb-garden"], lambda d: changes.answer(d, "soil", "Peat-free"))
    tab.get_by_role("heading", name="Needs you").wait_for(state="detached")
    assert same.evaluate(is_open)
    tab.keyboard.press("ArrowDown")
    tab.keyboard.press("Enter")
    tab.get_by_role("heading", name="Orchard").wait_for()
    assert not same.evaluate("(e) => e.matches(':open')")


def test_the_focus_stays(home, tab):
    """Also on a delivery that another one passes in the list."""
    focused = "document.activeElement.dataset.key"
    tab.get_by_label("Sort by").focus()
    news(tab, home, "apple-press", "Turn the screw")
    assert tab.evaluate(focused) == "sort by"
    tab.get_by_role("link", name="tree-ties").focus()
    news(tab, home, "water-butts", "Lay the pipe")
    assert drawn(tab)["Working"] == ["water-butts", "apple-press", "tree-ties"]
    assert tab.evaluate(focused) == "Orchard/tree-ties/"


@pytest.mark.parametrize("mover", ["apple-press", "herb-garden"])
def test_a_delivery_that_moves_up_leaves_the_rest_in_place(home, tab, mover):
    """Whether it was the first in sight or further down."""
    tab.set_viewport_size({"width": 390, "height": 160})
    tab.get_by_label("Group by").select_option("None")
    assert drawn(tab)["All"][2:5] == ["apple-press", "water-butts", "herb-garden"]
    tab.evaluate("scrollBy(0, document.querySelectorAll('a.d')[2].getBoundingClientRect().top - 5)")
    stays = tab.get_by_role("link", name="water-butts")
    before = stays.bounding_box()["y"]
    assert 0 < before < 160 < tab.get_by_role("link", name="herb-garden").bounding_box()["y"]
    store.update(home[mover], lambda d: changes.log(d, "Something has changed"))
    tab.locator(f"a.d:first-of-type[href$='/{mover}/']").wait_for()
    assert drawn(tab)["All"][0] == mover
    assert abs(stays.bounding_box()["y"] - before) < 1.5


def test_a_choice_leaves_the_lists_where_they_are(home, tab):
    tab.set_viewport_size({"width": 390, "height": 330})
    group = tab.get_by_label("Group by")
    group.evaluate("(e) => scrollTo(0, e.getBoundingClientRect().top + 10)")  # Its edge is out of sight.
    top = "(e) => e.getBoundingClientRect().top"
    for name in ("Repo", "None", "Status"):
        assert abs(group.evaluate(top) + 10) < 1.5
        group.evaluate("(e, name) => { e.value = name; e.dispatchEvent(new Event('change')) }", name.lower())
    assert abs(group.evaluate(top) + 10) < 1.5


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_it_fits(home, tab, scheme):
    tab.emulate_media(color_scheme=scheme)
    for width in (360, 390, 1280):
        tab.set_viewport_size({"width": width, "height": 800})
        group, sort = (tab.get_by_label(name).bounding_box() for name in ("Group by", "Sort by"))
        assert group["y"] == sort["y"] and group["x"] + group["width"] < sort["x"]
        assert sort["x"] + sort["width"] <= width - 16
        assert min(group["height"], sort["height"]) >= 44
        for name in ("Repo", "None", "Status"):
            tab.get_by_label("Group by").select_option(name)
            assert tab.evaluate("document.documentElement.scrollWidth <= innerWidth")


def test_a_new_version_waits_for_an_open_list(upgrades):  # noqa: F811
    tab = upgrades.tab
    with upgrades.server():
        tab.goto(f"http://localhost:{upgrades.port}/")
        tab.get_by_label("Sort by").click()
    with upgrades.server():
        upgrades.stays(1)
        assert tab.get_by_label("Sort by").evaluate("(e) => e.matches(':open')")
        tab.keyboard.press("Escape")
        tab.get_by_label("Sort by").blur()
        upgrades.runs(2)
