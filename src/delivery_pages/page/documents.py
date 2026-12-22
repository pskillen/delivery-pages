"""Shows one of a delivery's documents: simply rendered Markdown, or plain text."""

import hashlib
import logging
import os
import re
from html import escape
from pathlib import Path

from markdown_it import MarkdownIt

from ..model import Doc

log = logging.getLogger(__name__)

LARGEST = 2_000_000  # Bytes.
MARKDOWN = (".md", ".markdown")
PLAIN = (".txt", ".text", ".yaml", ".yml", ".json", ".toml", ".csv", ".tsv", ".log", ".diff", ".patch")


def _renderer() -> MarkdownIt:
    # Without `html`, tags in the text are shown as text, so everything in the output was written by the renderer.
    md = MarkdownIt("commonmark", {"html": False}).enable(["table", "strikethrough"])

    def link_open(self, tokens, i, options, env):
        """Only links to other sites work so far. Others are left as text rather than as links that go nowhere."""
        address = tokens[i].attrGet("href") or ""
        works = re.match(r"(https?://|mailto:)", address, re.IGNORECASE)
        env.setdefault("open", []).append(bool(works))
        return f'<a href="{escape(address)}" rel="noopener noreferrer">' if works else ""

    def link_close(self, tokens, i, options, env):
        return "</a>" if env["open"].pop() else ""

    def image(self, tokens, i, options, env):
        return f'<span class="mut">[Picture: {escape(tokens[i].content or "no description")}]</span>'

    def cell_open(self, tokens, i, options, env):
        """With a class for its alignment, because the page allows no inline styles."""
        side = re.search(r"right|center", str(tokens[i].attrGet("style") or ""))
        return f"<{tokens[i].tag}" + (f' class="{side[0]}"' if side else "") + ">"

    md.add_render_rule("link_open", link_open)
    md.add_render_rule("link_close", link_close)
    md.add_render_rule("image", image)
    md.add_render_rule("th_open", cell_open)
    md.add_render_rule("td_open", cell_open)
    md.add_render_rule("table_open", lambda *_: '<div class="tw" tabindex="0"><table>')
    md.add_render_rule("table_close", lambda *_: "</table></div>")
    return md


_MARKDOWN = _renderer()


def html(folder: Path, doc: Doc) -> str:
    """The document as safe HTML, or a sentence on why it can't be shown."""
    try:
        return _html(folder, doc)
    except OSError as error:
        return _sorry(f"The file can't be read: {error.strerror}.")
    except Exception:
        log.warning("can't show %s", folder / doc.path, exc_info=True)
        return _sorry(f"The page can't show this file: {doc.path}.")


def _html(folder: Path, doc: Doc) -> str:
    path = Path(os.path.realpath(folder / doc.path))  # It takes links that lead round in a circle.
    if not path.is_relative_to(os.path.realpath(folder)):  # Through a link.
        return _sorry("This file is outside the delivery's folder, so it isn't shown.")
    kind = path.suffix.lower()
    if kind not in (*MARKDOWN, *PLAIN):
        return _sorry(f"The page can't show {kind or 'this kind of'} files yet. This one is {doc.path}.")
    if not path.is_file():
        return _sorry(f"The file has gone: {doc.path}.")
    if path.stat().st_size > LARGEST:
        return _sorry(f"This file is too large to show: {doc.path}.")
    content = path.read_bytes()
    text = content.decode("utf-8", "replace")
    changed = doc.hash and doc.hash != f"sha256:{hashlib.sha256(content).hexdigest()}"
    note = f'<p class="card">The file has changed since version {doc.version} was published.</p>' if changed else ""
    body = _MARKDOWN.render(text, {}) if kind in MARKDOWN else f"<pre>{escape(text)}</pre>"
    return f'{note}<article class="md">{body}</article>'


def _sorry(text: str) -> str:
    return f'<p class="card">{escape(text)}</p>'
