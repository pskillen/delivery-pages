"""The pages for documents and other files of one delivery."""

import hashlib
import threading
import time
from collections import Counter
from html import escape
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import quote

from fastapi import HTTPException, Request, Response
from fastapi.responses import RedirectResponse

from .. import files, versions
from ..model import Doc
from ..words import spoken
from . import answers, documents, view
from .records import Entry

LIST_AGAIN_SECONDS = 10.0
MOCK_UP = {"frame", "alone"}


def _note(html: str) -> str:
    return f'<div class="note">{html}</div>'


class Reading:
    def __init__(self) -> None:
        self._renderer = documents.Renderer()
        self._lock = threading.Lock()
        self._lists: dict[Path, tuple[float, list[str]]] = {}

    # --- Documents ---

    def document(self, request: Request, entry: Entry, name: str, version: int | None) -> Response:
        """The latest version, or the one that was asked for."""
        root, slug = entry.path.parent, entry.delivery.delivery
        doc = _doc(entry, name)
        number = doc.version if version is None else version
        copy = versions.copy_of(root, name, number) if number <= doc.version else None
        if not copy and number != doc.version:
            raise HTTPException(
                404, f"There is no copy of version {number} of {doc.title}. It is at version {doc.version}."
            )
        folder, path = (copy.folder, copy.path) if copy else (root, doc.path)
        up = "../" if version is None else "../../"
        if request.query_params.keys() & MOCK_UP:
            return _mock_up(request, folder, path, f"{doc.title} · {slug}", up)

        pictures = f"{up}docs/{name}/v{number}/" if copy else f"{up}files/"
        shown = documents.show(self._renderer, folder, path, f"{up}files/", pictures)
        state = view.standing(doc.state, doc.reader)
        if number != doc.version:
            state = "approved" if number == doc.approved else "an earlier version"
        title = copy.title if copy and number != doc.version else doc.title
        about = [entry.delivery.repo, spoken(doc.kind).capitalize(), f"version {number}", state]
        return _page(
            request,
            title=title,
            slug=slug,
            up=up,
            about=" · ".join(about),
            more=_versions(root, doc, number, up) + "".join(_notes(root, doc, number, copy, up, entry)),
            shown=shown,
        )

    def part(self, request: Request, entry: Entry, name: str, version: int, path: str) -> Response:
        """A picture as it was when that version was published."""
        doc = _doc(entry, name)
        copy = versions.copy_of(entry.path.parent, name, version) if version <= doc.version else None
        real = files.inside(copy.folder, path) if copy and not files.private(path) else None
        if real is None or not real.is_file() or real.suffix.lower() not in files.MEDIA:
            raise HTTPException(404, f"Version {version} of {doc.title} has no picture called {path}.")
        return _media(request, real)

    # --- Other files ---

    def file(self, request: Request, entry: Entry, path: str) -> Response:
        root, d = entry.path.parent, entry.delivery
        clean = path.strip("/")
        up = "../" * (path.count("/") + 1)
        if clean in ("", "."):  # As a link to the delivery's own folder says it.
            return RedirectResponse(f"{up}#documents", 307)
        doc = next((doc for doc in d.docs if doc.path == clean), None)
        now = request.query_params.keys() & {"now", *MOCK_UP}
        if doc and not now and not clean.lower().endswith(tuple(files.MEDIA)):
            return RedirectResponse(f"{up}docs/{doc.id}", 307)
        real = files.open_to_readers(root, clean) if clean else None
        if real is None:
            text = f"There is no file called {clean} here, or it isn't one that this page shows."
            return _page(request, "Not here", d.delivery, up, d.repo, "", documents.Shown(documents.sorry(text)), 404)
        if real.is_dir():
            if not path.endswith("/"):
                return RedirectResponse(f"{quote(PurePosixPath(clean).name)}/", 307)
            shown = documents.Shown(_folder(self._list(root), clean, up))
            return _page(request, f"{clean}/", d.delivery, up, f"{d.repo} · Other files", "", shown)
        if real.suffix.lower() in files.MEDIA:
            return _media(request, real)
        if request.query_params.keys() & MOCK_UP:
            return _mock_up(request, root, clean, f"{PurePosixPath(clean).name} · {d.delivery}", up)
        shown = documents.show(self._renderer, root, clean, f"{up}files/", f"{up}files/")
        about = f"{d.repo} · {clean} · " + ("the file as it is now" if doc else "not a published document")
        return _page(request, PurePosixPath(clean).name, d.delivery, up, about, "", shown)

    def others(self, entry: Entry) -> dict[str, Any]:
        """The files nobody published: those beside the record one by one, and how many each folder has."""
        published = {doc.path for doc in entry.delivery.docs}
        found = [path for path in self._list(entry.path.parent) if path not in published]
        folders = Counter(path.partition("/")[0] for path in found if "/" in path)
        return {"files": [path for path in found if "/" not in path], "folders": sorted(folders.items())}

    def _list(self, root: Path) -> list[str]:
        with self._lock:
            at, found = self._lists.get(root, (float("-inf"), []))
            if time.monotonic() - at >= LIST_AGAIN_SECONDS:
                found = files.listing(root)
                self._lists[root] = (time.monotonic(), found)
            return found


def _doc(entry: Entry, name: str) -> Doc:
    doc = next((d for d in entry.delivery.docs if d.id == name), None)
    if not doc:
        raise HTTPException(
            404, f"There is no document called {name} in {entry.delivery.repo}/{entry.delivery.delivery}."
        )
    return doc


def _media(request: Request, real: Path) -> Response:
    try:
        return answers.media(request, real)
    except OSError as error:
        raise HTTPException(404, f"{real.name} can't be read: {error.strerror}.") from error


def _mock_up(request: Request, root: Path, path: str, title: str, up: str) -> Response:
    """What goes in the frame, or a page with only the frame on it."""
    html = documents.frame(root, path)
    if html is None:
        raise HTTPException(404, f"{path} isn't a mock-up that can be shown.")
    if "frame" in request.query_params:
        return answers.mock_up(request, html)
    return answers.document(request, title, f"{up}../../", f'<div class="alone">{documents.framed(path)}</div>', 200)


def _versions(root: Path, doc: Doc, number: int, up: str) -> str:
    """Links to the copies there are, if there is a choice."""
    kept = {*versions.kept(root, doc.id, doc.version), doc.version}
    if len(kept) < 2:
        return ""
    links = (
        f'<b aria-current="page">{n}</b>' if n == number else f'<a href="{up}docs/{doc.id}{_at(doc, n)}">{n}</a>'
        for n in sorted(kept)
    )
    return f'<p class="versions">Versions {" ".join(links)}</p>'


def _at(doc: Doc, number: int) -> str:
    return "" if number == doc.version else f"/v{number}"


def _notes(root: Path, doc: Doc, number: int, copy: versions.Copy | None, up: str, entry: Entry) -> list[str]:
    def link(n: int) -> str:
        there = n == doc.version or versions.copy_of(root, doc.id, n)
        return f'<a href="{up}docs/{doc.id}{_at(doc, n)}">version {n}</a>' if there else f"version {n}"

    if number != doc.version:
        return [_note(f"This is version {number}. The latest is {link(doc.version)}.")]
    notes = []
    if doc.approved and doc.approved != number:
        notes.append(_note(f"You approved {link(doc.approved)}; this is version {number}."))
    file = None if entry.archived and copy else files.inside(root, doc.path)
    if doc.hash and file and _hash(file) not in (doc.hash, None):
        said = f"The file has changed since version {number} was published."
        if copy and files.open_to_readers(root, doc.path):
            said += f' <a href="{up}files/{quote(doc.path)}?now">See it as it is now</a>.'
        notes.append(_note(said))
    return notes


def _hash(real: Path) -> str | None:
    try:
        with files.opened(real) as file:
            return f"sha256:{hashlib.file_digest(file, 'sha256').hexdigest()}"
    except OSError:
        return None


def _folder(listing: list[str], path: str, up: str) -> str:
    """What lies in the folder at `path`, its own folders first."""
    below = [name.removeprefix(f"{path}/") for name in listing if name.startswith(f"{path}/")]
    folders = Counter(name.partition("/")[0] for name in below if "/" in name)
    rows = [(f"{name}/", answers.count(n, "file")) for name, n in sorted(folders.items())]
    rows += [(name, "") for name in below if "/" not in name]
    above = PurePosixPath(path).parent
    back = f"{up}#documents" if str(above) == "." else "../"
    links = "".join(
        f'<a class="doc" href="{quote(name)}"><span class="t">{escape(name)}</span><span class="mut">{more}</span></a>'
        for name, more in rows
    )
    way_up = f'<p><a class="btn" href="{back}">&lsaquo; Up</a></p>'
    return f'{way_up}<section class="card">{links or "Nothing to show."}</section>'


def _page(
    request: Request, title: str, slug: str, up: str, about: str, more: str, shown: documents.Shown, status: int = 200
) -> Response:
    """The way back, what this is, the contents list and the document."""
    links = "".join(f'<a href="#{escape(c["id"])}">{escape(c["text"])}</a>' for c in shown.contents)
    contents = f'<details class="toc"><summary>Contents</summary>{links}</details>'
    heading = "" if shown.titled else f'<h1 class="title">{escape(title)}</h1>'
    body = (
        f'<div class="wrap"><div class="top"><a href="{up}#documents">&lsaquo; {escape(slug)}</a>'
        f'<button type="button" id="theme">Light / dark</button></div>'
        f'<div class="mut">{escape(about)}</div>{more}'
        f'<div class="{"docg" if links else ""}">{contents if links else ""}'
        f"<main>{heading}{shown.html}</main></div></div>"
    )
    return answers.document(request, f"{title} · {slug}", f"{up}../../", body, status)
