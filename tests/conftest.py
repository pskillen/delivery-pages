import copy
import subprocess

import pytest

from delivery_pages import cli

GARDEN = {
    "delivery": "herb-garden",
    "repo": "allotment",
    "title": "Plant a herb garden",
    "phases": [
        {"id": "design", "title": "Design"},
        {"id": "beds", "title": "Raised beds", "led-by": "builder", "milestone": "Beds planted"},
    ],
    "steps": [
        {"id": "survey", "phase": "design", "title": "Survey the soil", "kind": "research", "status": "done"},
        {
            "id": "pick",
            "phase": "design",
            "title": "Pick the herbs",
            "kind": "owner",
            "after": ["survey"],
            "status": "needs-you",
        },
        {
            "id": "layout",
            "phase": "beds",
            "title": "Bed layout",
            "kind": "build",
            "after": ["pick"],
            "stages": {"plan": "done", "build": "done", "check": "failed"},
            "runs": [
                {"agent": "Opus", "session": "s1", "did": ["plan", "build"]},
                {"agent": "Sonnet", "session": "s2", "did": ["check"]},
            ],
        },
    ],
    "asks": [{"id": "herbs", "step": "pick", "text": "Which herbs?", "state": "open"}],
    "docs": [
        {
            "id": "map",
            "step": "layout",
            "kind": "plan",
            "title": "Bed map",
            "path": "plans/map.md",
            "version": 2,
            "state": "draft",
            "approved": 1,
        }
    ],
    "updates": [{"at": "2030-04-01T09:30Z", "text": "Digging has begun"}],
}


@pytest.fixture
def garden():
    """A valid record as plain data, for a test to break."""
    return copy.deepcopy(GARDEN)


@pytest.fixture
def repo(tmp_path, monkeypatch):
    """An empty repo to work in, with no settings from the machine running the tests."""
    for name in ("DELIVERY_RECORD", "DELIVERY_CONFIG", "DELIVERY_FOLDER"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "settings"))
    folder = tmp_path / "allotment"
    folder.mkdir()
    subprocess.run(["git", "init", "-q", str(folder)], check=True)
    monkeypatch.chdir(folder)
    return folder


class Command:
    """Runs the command in this process: `ok` for one that must work, `refused` for one that must not."""

    def __init__(self, capsys):
        self.capsys = capsys

    def _run(self, args):
        self.capsys.readouterr()
        code = cli.main([str(a) for a in args])
        out = self.capsys.readouterr()
        return code, out.out.strip(), out.err.strip()

    def ok(self, *args):
        code, out, err = self._run(args)
        assert (code, err) == (0, ""), err
        return out

    def refused(self, *args):
        code, out, err = self._run(args)
        assert (code, out) == (1, "")
        return err


@pytest.fixture
def delivery(capsys):
    return Command(capsys)


@pytest.fixture
def record(repo, delivery, monkeypatch):
    """A new record with one phase and one build step, in the current folder."""
    delivery.ok("new", "herb-garden", "--title", "Plant a herb garden")
    folder = repo / "tmp" / "herb-garden"
    monkeypatch.chdir(folder)
    delivery.ok("phase", "add", "beds", "Raised beds", "--led-by", "builder")
    delivery.ok("step", "add", "layout", "Bed layout", "--phase", "beds", "--kind", "build")
    return folder / "delivery.yaml"


@pytest.fixture(scope="session")
def chromium():
    sync_api = pytest.importorskip("playwright.sync_api", reason="needs `uv sync --group browser`")
    with sync_api.sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        yield browser
        browser.close()


@pytest.fixture
def tab(chromium):
    """A browser tab that fails the test if anything goes wrong in its console."""
    context = chromium.new_context(viewport={"width": 390, "height": 844}, reduced_motion="reduce")
    page = context.new_page()
    page.set_default_timeout(10_000)
    page.said = []
    page.on("console", lambda m: page.said.append(m.text) if m.type in ("error", "warning") else None)
    page.on("pageerror", lambda e: page.said.append(str(e)))
    yield page
    context.close()
    assert page.said == []
