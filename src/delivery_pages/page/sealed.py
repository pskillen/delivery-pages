"""HTML mock-ups, shown so that their scripts work and can reach nothing else here, and as little elsewhere as can be.

The browser treats a mock-up as a site of its own that has no storage, no network and no way to its surroundings. That
holds only in a frame of a page whose policy keeps the frame here: no policy of its own stops a page that has a tab to
itself from going elsewhere, and taking along what it holds. So a mock-up is never given a tab to itself. What policies
don't cover is taken from its scripts at the start, as well as that can be done.

Whatever it is made of is put inside it here. Asking for the parts one by one would also fail wherever a login stands in
front of the page, because browsers send no cookies with what a sealed frame asks for.
"""

import base64
import os
import re
from collections.abc import Callable
from contextlib import nullcontext
from pathlib import Path, PurePosixPath

from .. import files

LARGEST = 32_000_000  # Bytes, before and after its parts are put in.

POLICY = (
    "sandbox allow-scripts; default-src 'none'; script-src 'unsafe-inline' data:; style-src 'unsafe-inline' data:; "
    "img-src data: blob:; font-src data:; media-src data: blob:; base-uri 'none'; form-action 'none'; "
    "frame-ancestors 'self'"
)

FIRST = (
    "<script>"
    # A browser that doesn't say what it wants a page for may have opened it in a tab of its own. Nothing after this is
    # read then.
    "if(self===top){stop();location.replace('?alone')}"
    # Calls between browsers, which can carry anything to anywhere.
    "for(const name of Object.getOwnPropertyNames(window))if(/^(webkit|moz)?RTC/.test(name))"
    "Object.defineProperty(window,name,{value:undefined});"
    # A sealed page that so much as touches these fails, and many mock-ups remember a theme in them.
    "for(const name of ['localStorage','sessionStorage']){const kept=new Map();"
    "Object.defineProperty(window,name,{value:{getItem:k=>kept.get(String(k))??null,"
    "setItem:(k,v)=>void kept.set(String(k),String(v)),removeItem:k=>void kept.delete(String(k)),"
    "clear:()=>kept.clear(),key:n=>[...kept.keys()][n]??null,get length(){return kept.size}}})}</script>"
)
# Only what can come before a page's first tag, and does nothing.
START = re.compile(r"(?:[\s\ufeff]|<!--(?:[^<>-]|-(?!-))*-->)*<!doctype[^>]*>", re.IGNORECASE)

Read = Callable[[str], bytes | None]


def reader(root: Path) -> Read:
    def read(path: str) -> bytes | None:
        real = files.open_to_readers(root, path, (*files.MEDIA, *files.PARTS))
        try:
            with files.opened(real) if real else nullcontext() as file:
                return file.read() if file and os.fstat(file.fileno()).st_size <= LARGEST else None
        except OSError:
            return None

    return read


def sealed(text: str, path: str, read: Read) -> str:
    """The mock-up at `path` with its scripts, styles and pictures inside it."""
    space = LARGEST - len(text)

    def inside(address: str, folder: str, styles: bool = True) -> str | None:
        """The file at `address` as an address that holds it. A style sheet's own parts can't be style sheets."""
        nonlocal space
        found = files.target(address, folder)
        kinds = files.MEDIA | files.PARTS
        kind = kinds.get(PurePosixPath(found[0]).suffix.lower()) if found else None
        content = read(found[0]) if found and kind and (styles or kind != "text/css") else None
        if content is None:
            return None
        if kind == "text/css":
            content = _styles(content.decode("utf-8", "replace"), _folder(found[0]), inside).encode()
        coded = base64.b64encode(content).decode()
        if len(coded) > space:
            return None
        space -= len(coded)
        return f"data:{kind};base64,{coded}"

    folder = _folder(path)

    def tag(found: re.Match[str]) -> str:
        def attribute(part: re.Match[str]) -> str:
            address = next(group for group in part.groups() if group is not None)
            new = inside(address.replace("&amp;", "&"), folder)
            return f'{part[0][: part[0].index("=")]}="{new}"' if new else part[0]

        return files.ATTRIBUTE.sub(attribute, found[0])

    text = files.TAG.sub(tag, _styles(text, folder, inside))
    start = START.match(text)
    at = start.end() if start else 0
    return text[:at] + FIRST + text[at:]


def _folder(path: str) -> str:
    folder = str(PurePosixPath(path).parent)
    return "" if folder == "." else folder


def _styles(text: str, folder: str, inside: Callable[[str, str, bool], str | None]) -> str:
    def address(found: re.Match[str]) -> str:
        new = inside(next(group for group in found.groups() if group is not None), folder, False)
        return f"url({new})" if new else found[0]

    return files.CSS_URL.sub(address, text)
