"""Turns a document's text into HTML that can do nothing but be read.

It runs as a program of its own, `python -m delivery_pages.page.render`, because an awkward text can take any amount of
time and memory: `documents` stops it when it has had enough. It reads a job as JSON and writes the result as JSON.
"""

import json
import re
import resource
import sys
from contextlib import suppress
from html import escape
from pathlib import PurePosixPath
from typing import Any
from urllib.parse import quote

import nh3
from markdown_it import MarkdownIt
from markdown_it.rules_core import StateCore
from markdown_it.token import Token
from mdit_py_plugins.footnote import footnote_plugin
from mdit_py_plugins.front_matter import front_matter_plugin
from mdit_py_plugins.tasklists import tasklists_plugin

from .. import files

MEMORY = 1_500_000_000  # Bytes.
DEEPEST = 100  # How many lists and quotes may lie in each other. The parser leaves out all that lies deeper.
COLOURED = 300_000  # Characters of code in one document. The rest is shown plain.
NARROW = 12  # Characters. Columns with no more than this in any cell, such as numbers and dates, keep to one line.
NEAR_THE_TOP = 6  # A first heading within this many blocks is the document's title.

# --- Code ----------------------------------------------------------------------------------------------------------


def _colours() -> list[tuple[Any, str]]:
    from pygments.token import Comment, Generic, Keyword, Name, Number, Operator, String

    return [
        (Comment, "c-comment"),
        (Keyword, "c-key"),
        (Operator.Word, "c-key"),
        (Name.Tag, "c-key"),
        (String, "c-text"),
        (Number, "c-number"),
        (Name.Function, "c-name"),
        (Name.Class, "c-name"),
        (Name.Attribute, "c-name"),
        (Name.Decorator, "c-name"),
        (Name.Builtin, "c-name"),
        (Name.Variable, "c-number"),
        (Generic.Inserted, "c-added"),
        (Generic.Deleted, "c-gone"),
        (Generic.Heading, "c-name"),
        (Generic.Subheading, "c-name"),
    ]


def coloured(code: str, language: str = "", name: str = "") -> str:
    """`code` as HTML, coloured if the language, or the name of the file, says what it is."""
    from pygments.lexers import get_lexer_by_name, get_lexer_for_filename
    from pygments.util import ClassNotFound

    if not language and not name:
        return escape(code)
    try:
        options = {"stripnl": False, "ensurenl": False}
        lexer = get_lexer_by_name(language, **options) if language else get_lexer_for_filename(name, **options)
    except ClassNotFound:
        return escape(code)
    colours = _colours()
    known: dict[Any, str] = {}
    parts: list[str] = []
    last, held = "", ""
    for kind, text in lexer.get_tokens(code):
        if kind not in known:
            known[kind] = next((colour for wanted, colour in colours if kind in wanted), "")
        if known[kind] != last:
            parts.append(_piece(last, held))
            last, held = known[kind], ""
        held += text
    return "".join([*parts, _piece(last, held)])


def _piece(colour: str, text: str) -> str:
    return f'<span class="{colour}">{escape(text)}</span>' if colour and text else escape(text)


# --- Markdown ------------------------------------------------------------------------------------------------------

BLOCKS = {
    "p", "div", "br", "hr", "h1", "h2", "h3", "h4", "h5", "h6", "ul", "ol", "li", "dl", "dt", "dd", "blockquote", "pre",
    "section", "table", "thead", "tbody", "tfoot", "tr", "th", "td", "caption", "details", "summary", "figure",
    "figcaption", "center",
}  # fmt: skip
INLINE = {
    "a", "abbr", "b", "code", "del", "em", "i", "img", "input", "ins", "kbd", "mark", "q", "s", "samp", "small", "span",
    "strike", "strong", "sub", "sup", "tt", "u", "var", "wbr", "audio", "video", "source",
}  # fmt: skip
TAGS = BLOCKS | INLINE
ATTRIBUTES = {
    "*": {"id", "title", "align", "dir", "lang", "aria-label"},
    "a": {"href"},
    "img": {"src", "alt", "width", "height", "loading"},
    "audio": {"src", "controls", "preload"},
    "video": {"src", "controls", "preload", "width", "height"},
    "source": {"src", "type"},
    "input": {"checked"},
    "ol": {"start"},
    "th": {"colspan", "rowspan"},
    "td": {"colspan", "rowspan"},
    "details": {"open"},
    "div": {"tabindex"},
}
CLASSES = {
    "div": {"tw"},
    "th": {"right", "center", "narrow"},
    "td": {"right", "center", "narrow"},
    "pre": {"mermaid"},
    "ul": {"contains-task-list"},
    "ol": {"contains-task-list"},
    "li": {"task-list-item", "footnote-item"},
    "section": {"footnotes"},
    "sup": {"footnote-ref"},
    "a": {"footnote-backref"},
    "span": {"mut", *(colour for _, colour in _colours())},
}
SCHEMES = re.compile(r"(https?://|mailto:|tel:)", re.IGNORECASE)
DATA = re.compile(r"data:(image|audio|video)/[a-z0-9.+-]+[;,]", re.IGNORECASE)

SCRIPT_OR_STYLE = re.compile(r"<(script|style)\b[^>]*>.*?</\1\s*>", re.IGNORECASE | re.DOTALL)
PIECE_OF_HTML = re.compile(r"""<!--.*?-->|</?([a-zA-Z][^\s>/]*)(?:"[^"]*"|'[^']*'|[^'"<>])*>|<""", re.DOTALL)


def _only_known_tags(html: str) -> str:
    """Tags that aren't HTML, such as `<name>` in a sentence, are meant to be read. So are loose brackets."""

    def shown(piece: re.Match[str]) -> str:
        if piece[0].startswith("<!--"):
            return ""
        return piece[0] if piece[1] and piece[1].lower() in TAGS else escape(piece[0], quote=False)

    return PIECE_OF_HTML.sub(shown, SCRIPT_OR_STYLE.sub("", html))


def _slug(text: str) -> str:
    """As GitHub makes them, because that is what people write in links."""
    return re.sub(r"[^\w\- ]", "", text.strip().lower()).replace(" ", "-")


def _words(inline: Token) -> str:
    return "".join(t.content for t in inline.children or [] if t.type in ("text", "code_inline", "text_special"))


def _columns(state: StateCore) -> None:
    """Marks the cells of columns that hold only a few characters, so that they leave the room to the others."""
    columns: list[list[Token]] = []
    column = 0
    for n, token in enumerate(state.tokens):
        if token.type == "table_open":
            columns = []
        elif token.type == "tr_open":
            column = 0
        elif token.type in ("th_open", "td_open"):
            if column == len(columns):
                columns.append([])
            columns[column].append(token)
            inline = state.tokens[n + 1]
            plain = not any(t.type in ("image", "html_inline", "softbreak") for t in inline.children or [])
            token.meta["short"] = plain and len(_words(inline)) <= NARROW
            column += 1
        elif token.type == "table_close":
            for cells in columns:
                narrow = all(cell.meta["short"] for cell in cells)
                for cell in cells:
                    cell.meta["narrow"] = narrow


def _headings(state: StateCore) -> None:
    """Gives every heading a name to link to, and lists them all in `env`."""
    seen: dict[str, int] = {}
    found = state.env["headings"] = []
    blocks = 0
    for n, token in enumerate(state.tokens):
        if token.level == 0 and token.nesting >= 0:
            blocks += token.type != "inline"
        if token.type != "heading_open":
            continue
        inline = state.tokens[n + 1]
        text = _words(inline)
        name = _slug(text) or "part"
        count = seen[name] = seen.get(name, -1) + 1
        token.attrSet("id", f"{name}-{count}" if count else name)
        if token.level == 0:
            found.append({"level": int(token.tag[1]), "id": token.attrGet("id"), "text": text, "block": blocks})


def _reader() -> MarkdownIt:
    md = MarkdownIt("commonmark", {"html": True, "linkify": True, "maxNesting": DEEPEST}).enable(
        ["table", "strikethrough", "linkify"]
    )
    md.linkify.set({"fuzzy_link": False, "fuzzy_email": False})  # Otherwise `notes.md` is a site in Moldova.
    md.use(footnote_plugin).use(front_matter_plugin).use(tasklists_plugin)
    md.core.ruler.push("headings", _headings)
    md.core.ruler.push("columns", _columns)
    md.validateLink = lambda address: True  # `_allowed` judges every address, however it was written.

    def fence(self, tokens, i, options, env):
        token = tokens[i]
        language = token.info.split()[0].lower() if token.info.strip() else ""
        if language == "mermaid":
            return f'<pre class="mermaid">{escape(token.content)}</pre>\n'
        env["code"] = env.get("code", 0) + len(token.content)
        plain = env["code"] > COLOURED
        inner = escape(token.content) if plain else coloured(token.content, language)
        return f'<div class="tw" tabindex="0"><pre><code>{inner}</code></pre></div>\n'

    def image(self, tokens, i, options, env):
        """A picture from another site would need that site, so there is a link to it instead."""
        address = str(tokens[i].attrGet("src") or "")
        text = self.renderInlineAsText(tokens[i].children or [], options, env)
        if SCHEMES.match(address):
            return f'<a href="{escape(address)}">[Picture: {escape(text or address)}]</a>'
        title = tokens[i].attrGet("title")
        more = f' title="{escape(str(title))}"' if title else ""
        return f'<img src="{escape(address)}" alt="{escape(text)}"{more} loading="lazy">'

    def cell_open(self, tokens, i, options, env):
        """With a class for its alignment, because the page allows no inline styles."""
        side = re.search(r"right|center", str(tokens[i].attrGet("style") or ""))
        classes = [*([side[0]] if side else []), *(["narrow"] if tokens[i].meta.get("narrow") else [])]
        return f"<{tokens[i].tag}" + (f' class="{" ".join(classes)}"' if classes else "") + ">"

    def html(self, tokens, i, options, env):
        return _only_known_tags(tokens[i].content)

    md.add_render_rule("fence", fence)
    md.add_render_rule(
        "code_block", lambda self, tokens, i, *_: f"<pre><code>{escape(tokens[i].content)}</code></pre>\n"
    )
    md.add_render_rule("image", image)
    md.add_render_rule("th_open", cell_open)
    md.add_render_rule("td_open", cell_open)
    md.add_render_rule("table_open", lambda *_: '<div class="tw" tabindex="0"><table>')
    md.add_render_rule("table_close", lambda *_: "</table></div>")
    md.add_render_rule("html_inline", html)
    md.add_render_rule("html_block", html)
    md.add_render_rule(
        "front_matter", lambda self, tokens, i, *_: f"<pre><code>{coloured(tokens[i].content, 'yaml')}</code></pre>"
    )
    return md


def markdown(text: str, path: str, notes: str, pictures: str) -> dict[str, Any] | None:
    """None if some of the text would be missing.

    `notes` and `pictures` are the addresses, from the page, of what lies in the delivery's folder.
    """
    folder = str(PurePosixPath(path).parent)
    folder = "" if folder == "." else folder

    def allowed(tag: str, name: str, value: str) -> str | None:
        """Addresses lead to a web site, a part of this page, or a file in the delivery's folder. All others go."""
        if name == "href":
            if value.startswith("#") or SCHEMES.match(value):
                return value
            found = files.target(value, folder)
            return f"{notes}{quote(found[0])}{quote(found[1], safe='#%')}" if found else None
        if name == "src":
            if DATA.match(value):
                return value
            found = files.target(value, folder)
            return f"{pictures}{quote(found[0])}" if found and found[0].lower().endswith(tuple(files.MEDIA)) else None
        return value

    env: dict[str, Any] = {}
    md = _reader()
    tokens = md.parse(text, env)
    if any(token.level >= DEEPEST - 1 for token in tokens):
        return None
    html = nh3.clean(
        md.renderer.render(tokens, md.options, env),
        tags=TAGS,
        clean_content_tags=set(),
        attributes=ATTRIBUTES,
        allowed_classes=CLASSES,
        attribute_filter=allowed,
        url_schemes={"http", "https", "mailto", "tel", "data"},
        set_tag_attribute_values={
            "input": {"type": "checkbox", "disabled": ""},
            "audio": {"controls": ""},
            "video": {"controls": ""},
        },
    )
    headings = env["headings"]
    titled = bool(headings) and headings[0]["level"] == 1 and headings[0]["block"] <= NEAR_THE_TOP
    return {"html": html, "titled": titled, "contents": _contents(headings[1:] if titled else headings)}


def _contents(headings: list[dict[str, Any]]) -> list[dict[str, str]]:
    """The headings of the highest level that there are at least two of."""
    for level in range(1, 7):
        found = [{"id": h["id"], "text": h["text"]} for h in headings if h["level"] == level]
        if len(found) > 1:
            return found
    return []


def render(job: dict[str, Any]) -> dict[str, Any] | None:
    text, path = job["text"], job["path"]
    if path.lower().endswith(files.MARKDOWN):
        return markdown(text, path, job["notes"], job["pictures"])
    inner = coloured(text, name=PurePosixPath(path).name) if len(text) <= COLOURED else escape(text)
    return {"html": f'<pre class="plain" tabindex="0">{inner}</pre>', "titled": False, "contents": []}


def main() -> None:
    with suppress(ValueError, OSError):  # Not every system can limit it.
        resource.setrlimit(resource.RLIMIT_AS, (MEMORY, MEMORY))
    json.dump(render(json.load(sys.stdin)), sys.stdout)


if __name__ == "__main__":
    main()
