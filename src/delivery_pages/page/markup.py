"""Decides what becomes of the HTML that people write in Markdown, before a sanitiser makes sure that it is harmless.

Tags that the page allows stay. Other tags of HTML go and leave their text. Whatever else stands in angle brackets, such
as `<name>` or `<base branch>` in a sentence, was meant to be read. In doubt it is shown, because a tag too many on the
page does less harm than a word that is missing.
"""

import re
from bisect import bisect
from collections import defaultdict
from html import escape

from markdown_it.token import Token

# What there is in HTML now and what there used to be.
ELEMENTS = {
    "a", "abbr", "acronym", "address", "applet", "area", "article", "aside", "audio", "b", "base", "basefont",
    "bdi", "bdo", "bgsound", "big", "blink", "blockquote", "body", "br", "button", "canvas", "caption", "center",
    "cite", "code", "col", "colgroup", "data", "datalist", "dd", "del", "details", "dfn", "dialog", "dir", "div",
    "dl", "dt", "em", "embed", "fencedframe", "fieldset", "figcaption", "figure", "font", "footer", "form", "frame",
    "frameset", "h1", "h2", "h3", "h4", "h5", "h6", "head", "header", "hgroup", "hr", "html", "i", "iframe",
    "image", "img", "input", "ins", "kbd", "label", "legend", "li", "link", "listing", "main", "map", "mark",
    "marquee", "math", "menu", "meta", "meter", "nav", "nobr", "noembed", "noframes", "noscript", "object", "ol",
    "optgroup", "option", "output", "p", "param", "picture", "plaintext", "pre", "progress", "q", "rb", "rp", "rt",
    "rtc", "ruby", "s", "samp", "script", "search", "section", "select", "slot", "small", "source", "span",
    "strike", "strong", "style", "sub", "summary", "sup", "svg", "table", "tbody", "td", "template", "textarea",
    "tfoot", "th", "thead", "time", "title", "tr", "track", "tt", "u", "ul", "var", "video", "wbr", "xmp",
}  # fmt: skip
NEVER_ENDED = {"br", "hr", "wbr"}  # Of the tags without an end, those that people write without attributes.
# A browser shows none of their text.
UNSEEN = {"datalist", "script", "select", "style", "svg", "template", "title"}
CODE = ("script", "style")  # Nothing in them is a tag, except their own end.
OTHERWISE = {"dir": "ul", "menu": "ul"} | dict.fromkeys(
    (
        "address",
        "article",
        "aside",
        "dialog",
        "fieldset",
        "footer",
        "form",
        "header",
        "hgroup",
        "main",
        "nav",
        "search",
    ),
    "div",
)
APART = {"button", "label", "legend", "option", "output", "textarea"}  # Their text must not run into what is beside it.

PIECE = re.compile(r"""<!--.*?-->|<(/?)([a-zA-Z][^\s>/<"']*+)(?:"[^"]*"|'[^']*'|[^'"<>])*>|<""", re.DOTALL)
BARE = re.compile(r"</?[^\s>/]+\s*/?>")
ATTRIBUTE = re.compile(r"""\s[a-z][\w:.-]*(?:=|\s+=\s*["'])""", re.IGNORECASE)
SOURCE = re.compile(r"\ssrc\s*=", re.IGNORECASE)
CHECKBOX = re.compile(r"""\stype\s*=\s*["']?checkbox\b""", re.IGNORECASE)


def tidy(leaves: list[Token], allowed: set[str]) -> None:
    """Changes the HTML among `leaves`, which are a whole document's tokens in order, the innermost ones only."""
    pieces = [piece for leaf in leaves if _is_html(leaf) for piece in PIECE.finditer(leaf.content)]
    ends = _ends(pieces)
    closing = set(ends.values())
    number = 0
    unseen = formula = -1  # The piece that ends what is being left out, and the formula whose tags are.

    def shown(piece: re.Match[str]) -> str:
        nonlocal number, unseen, formula
        n, name = number, (piece[2] or "").lower()
        number += 1
        if n <= unseen or piece[0].startswith("<!--"):
            return ""
        if name not in ELEMENTS:
            return "" if name and n < formula else escape(piece[0], quote=False)
        if n not in ends and n not in closing and not _stands_alone(piece):
            return escape(piece[0], quote=False)
        if not piece[1]:
            if name in UNSEEN and n in ends:
                unseen = ends[n]
                return ""
            if name == "math":
                formula = ends.get(n, -1)
        if name == "input" and not CHECKBOX.search(piece[0]):
            return ""
        if name == "img" and not SOURCE.search(piece[0]):  # A script was to say which picture.
            return ""
        if name in allowed:
            return piece[0]
        if name in OTHERWISE and (n in ends or n in closing):
            return f"<{piece[1]}{OTHERWISE[name]}{piece[0][len(piece[1]) + len(name) + 1 :]}"
        return " " if name in APART else ""

    for leaf in leaves:
        if _is_html(leaf):
            parts, at = [], 0
            for piece in PIECE.finditer(leaf.content):
                if number > unseen:
                    parts.append(leaf.content[at : piece.start()])
                parts.append(shown(piece))
                at = piece.end()
            leaf.content = "".join(parts) + ("" if number <= unseen else leaf.content[at:])
        elif number <= unseen and not leaf.nesting:
            leaf.type, leaf.content, leaf.children = "text", "", None


def _is_html(leaf: Token) -> bool:
    return leaf.type in ("html_inline", "html_block")


def _stands_alone(piece: re.Match[str]) -> bool:
    """Whether a tag that has no other half is clearly one all the same."""
    if piece[2].lower() in NEVER_ENDED and BARE.fullmatch(piece[0]):  # Browsers take `</br>` for one too.
        return True
    return not piece[1] and bool(ATTRIBUTE.search(piece[0]))


def _ends(pieces: list[re.Match[str]]) -> dict[int, int]:
    """Which piece ends the tag that each piece starts, for those that are ended at all."""
    ends: dict[int, int] = {}
    started: dict[str, list[int]] = defaultdict(list)
    stops = {name: [n for n, p in enumerate(pieces) if p[1] and p[2].lower() == name] for name in CODE}
    after = -1
    for n, piece in enumerate(pieces):
        name = (piece[2] or "").lower()
        if n <= after or name not in ELEMENTS:
            continue
        if name in CODE:
            later = stops[name][bisect(stops[name], n) :]
            if not piece[1] and later:
                ends[n] = after = later[0]
        elif not piece[1]:
            started[name].append(n)
        elif started[name]:
            ends[started[name].pop()] = n
    return ends
