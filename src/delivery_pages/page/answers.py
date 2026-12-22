"""The kinds of answer the server gives."""

import hashlib
import json
import os
from base64 import b64encode
from functools import cache
from html import escape
from importlib.resources import files as resources
from pathlib import Path
from typing import Any

from fastapi import Request, Response
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse

from .. import files
from . import sealed

# Pictures may come from the text itself (`data:`) or be drawn on the spot (`blob:`). Neither can run anything.
DOCUMENT_POLICY = (
    "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data: blob:; media-src 'self' data:; "
    "connect-src 'self'; frame-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)
# A picture opened by itself is a page of its own, and an SVG can hold scripts.
FILE_POLICY = "sandbox; default-src 'none'; style-src 'unsafe-inline'; img-src data:; media-src 'self'"


def count(n: int, what: str) -> str:
    return f"{n} {what}" if n == 1 else f"{n} {what}s"


def drawn(title: str, root: str, kind: str) -> Response:
    """A page that the browser fills in from `data.json`."""
    body = (
        f'<div class="wrap" id="app" data-page="{kind}"><p class="mut">Loading…</p></div>'
        f'<noscript><p class="wrap">This page needs JavaScript to draw the diagram.</p></noscript>'
        f'<script type="module" src="{root}app.js"></script>'
    )
    return _whole_page(title, root, body)


def document(request: Request, title: str, root: str, body: str, status: int) -> Response:
    """A page that is complete as it comes. `document.js` draws the diagrams in it."""
    body = f'{body}<script type="module" src="{root}document.js" data-diagrams="{root}diagrams"></script>'
    response = tagged(request, _html(title, root, body).encode("utf-8", "replace"), "text/html", status)
    response.headers["Content-Security-Policy"] = DOCUMENT_POLICY
    return response


def _whole_page(title: str, root: str, body: str) -> Response:
    return HTMLResponse(_html(title, root, body).encode("utf-8", "replace"))


def _html(title: str, root: str, body: str) -> str:
    return (
        f'<!doctype html><html lang="en"><head><meta charset="utf-8">'
        f'<meta name="viewport" content="width=device-width,initial-scale=1"><title>{escape(title)}</title>'
        f'<link rel="icon" href="{root}icon.svg"><link rel="stylesheet" href="{root}page.css">'
        f'<script src="{root}theme.js"></script></head><body>{body}</body></html>'
    )


def as_json(request: Request, data: Any) -> Response:
    return tagged(request, json.dumps(data, ensure_ascii=False).encode("utf-8", "replace"), "application/json")


def tagged(request: Request, content: bytes, kind: str, status: int = 200) -> Response:
    """With a tag, so that asking again costs next to nothing while nothing has changed."""
    tag = f'"{hashlib.sha256(content).hexdigest()[:32]}"'
    if _has(request, tag):
        return Response(status_code=304, headers={"ETag": tag})
    return Response(content, status, media_type=kind, headers={"ETag": tag})


def _has(request: Request, tag: str) -> bool:
    # A proxy that compresses may mark the tag as weak.
    return tag in request.headers.get("if-none-match", "").replace("W/", "").split(", ")


def media(request: Request, real: Path) -> Response:
    """A picture or a recording. Parts of it may be asked for, which some browsers insist on."""
    file = files.opened(real)
    found = os.fstat(file.fileno())
    tag = f'"{found.st_mtime_ns:x}-{found.st_size:x}"'
    headers = {"ETag": tag, "Content-Security-Policy": FILE_POLICY}
    if _has(request, tag):
        file.close()
        return Response(status_code=304, headers=headers)
    # It is sent from the file that was opened, whatever lies at its path by then.
    kind = files.MEDIA[real.suffix.lower()]
    response = FileResponse(f"/dev/fd/{file.fileno()}", media_type=kind, headers=headers, stat_result=found)
    response.opened = file  # It closes when the response goes, sent or not.
    return response


def mock_up(request: Request, html: str) -> Response:
    """For a frame. Whoever opens its address in a tab gets a page around it, see `sealed`."""
    if request.headers.get("sec-fetch-dest", "iframe") != "iframe":
        response: Response = RedirectResponse("?alone", 307)
    else:
        response = _framed(request, html.encode("utf-8", "replace"), sealed.POLICY)
        response.headers["X-DNS-Prefetch-Control"] = "off"  # Even asking for the name of a site tells it something.
    response.headers["Vary"] = "Sec-Fetch-Dest"
    return response


def diagrams(request: Request) -> Response:
    """The frame that `document.js` has diagrams drawn in."""
    return _framed(request, *_diagrams())


@cache
def _diagrams() -> tuple[bytes, str]:
    folder = resources(__package__) / "web" / "mermaid"
    scripts = [(folder / name).read_text("utf-8") for name in ("mermaid.min.js", "frame.js")]
    allowed = " ".join(f"'sha256-{b64encode(hashlib.sha256(s.encode()).digest()).decode()}'" for s in scripts)
    policy = (
        f"sandbox allow-scripts; default-src 'none'; script-src {allowed}; style-src 'unsafe-inline'; "
        f"base-uri 'none'; form-action 'none'; frame-ancestors 'self'"
    )
    html = '<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Diagrams</title></head><body>'
    return (html + "".join(f"<script>{s}</script>" for s in scripts) + "</body></html>").encode(), policy


def _framed(request: Request, content: bytes, policy: str) -> Response:
    response = tagged(request, content, "text/html")
    response.headers["Content-Security-Policy"] = policy
    return response
