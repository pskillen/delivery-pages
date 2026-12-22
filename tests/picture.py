"""Takes the README's pictures, of an invented delivery: `uv run python tests/picture.py`."""

import tempfile
from pathlib import Path

import invented
from playwright.sync_api import sync_playwright
from serving import put, running, settings

DOCS = Path(__file__).parents[1] / "docs"

with tempfile.TemporaryDirectory() as folder, sync_playwright() as playwright:
    put(Path(folder), invented.garden())
    with running(settings(Path(folder))) as port:
        browser = playwright.chromium.launch()
        for name, width, height in (("page", 1200, 860), ("phone", 390, 860)):
            tab = browser.new_page(
                viewport={"width": width, "height": height}, color_scheme="light", timezone_id="UTC", locale="en-GB"
            )
            tab.goto(f"http://127.0.0.1:{port}/allotment/herb-garden/")
            tab.locator("#dia svg").first.wait_for(state="attached")
            tab.screenshot(path=DOCS / f"{name}.png")
        browser.close()
