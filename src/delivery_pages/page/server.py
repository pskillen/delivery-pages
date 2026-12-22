"""The web server. It has no login, writes nothing but when you last looked, and sends only relative addresses."""

import glob
import hashlib
import json
import logging
from html import escape
from importlib.resources import files
from pathlib import Path
from typing import Any

import uvicorn
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse

from ..find import repo_root
from ..settings import Settings
from ..words import spoken
from . import documents, view
from .looked import Looked
from .records import Records, checked_pattern

HEADERS = {
    "Content-Security-Policy": (
        "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; connect-src 'self'; "
        "base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-cache",  # Keep a copy, but ask whether it is still right.
}
WEB = {".js": "text/javascript", ".css": "text/css", ".svg": "image/svg+xml"}
THIS_MACHINE = ("localhost", "127.0.0.1", "[::1]")

log = logging.getLogger(__name__)


def create(settings: Settings, cwd: Path) -> FastAPI:
    patterns = settings.records or (glob.escape(str(repo_root(cwd) / settings.folder)) + "/*",)
    records = Records((checked_pattern(p, cwd) for p in patterns), view.trial)
    looked = Looked(Path(settings.state).expanduser())
    hosts = {h.lower() for h in (*THIS_MACHINE, *settings.allowed_hosts)}
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, redirect_slashes=False)

    @app.middleware("http")
    async def guard(request: Request, answer: Any) -> Response:
        # Without this, any website could point a name of its own at this machine and read the page through it.
        host = request.headers.get("host", "").lower()
        if host not in hosts and _without_port(host) not in hosts:
            text = f"This page isn't set up to be opened as {host}. Add that name to `allowed-hosts` in its settings.\n"
            response: Response = PlainTextResponse(text, status_code=421)
        else:
            try:
                response = await answer(request)
            except Exception:  # Answered here, because an answer made further out would lack the headers.
                log.exception("can't answer %s", request.url.path)
                response = PlainTextResponse("Something went wrong. The server's log says what.\n", status_code=500)
        response.headers.update(HEADERS)
        return response

    def entries(repo: str, slug: str) -> list[Any]:
        if found := records.named(repo, slug):
            return found
        if broken := records.broken(repo, slug):
            wrong = "; ".join(broken.problems)
            raise HTTPException(503, f"The record of {repo}/{slug} is broken. What's wrong: {wrong}.")
        raise HTTPException(404, f"There is no delivery called {repo}/{slug}.")

    @app.exception_handler(404)
    @app.exception_handler(503)
    async def missing(request: Request, error: HTTPException) -> Response:
        text = error.detail if error.detail != "Not Found" else "There is nothing at this address."
        return PlainTextResponse(f"{text}\n", status_code=error.status_code)

    @app.get("/")
    def home() -> Response:
        return _drawn("Deliveries", "", "home")

    @app.get("/data.json")
    def home_data(request: Request) -> Response:
        return _json(request, view.home(records.all(), records.named, settings.quiet_hours))

    @app.get("/{name}")
    def web(name: str, request: Request) -> Response:
        kind = WEB.get(Path(name).suffix)
        file = files(__package__) / "web" / name
        if not kind or not file.is_file():
            raise HTTPException(404)
        return _tagged(request, file.read_bytes(), kind)

    @app.get("/{repo}/{slug}")
    def without_slash(repo: str, slug: str) -> Response:
        entries(repo, slug)
        return RedirectResponse(f"{slug}/", 307)

    @app.get("/{repo}/{slug}/")
    def delivery(repo: str, slug: str) -> Response:
        return _drawn(f"{entries(repo, slug)[0].delivery.title} · {repo}", "../../", "delivery")

    @app.get("/{repo}/{slug}/data.json")
    def delivery_data(repo: str, slug: str, request: Request) -> Response:
        before = looked.before(f"{repo}/{slug}")
        return _json(request, view.delivery(entries(repo, slug), records.named, before, settings.quiet_hours))

    @app.post("/{repo}/{slug}/looked", status_code=204)
    def look(repo: str, slug: str, request: Request) -> None:
        entries(repo, slug)
        if request.headers.get("sec-fetch-site", "same-origin") != "same-origin":
            raise HTTPException(403)
        looked.look(f"{repo}/{slug}")

    @app.get("/{repo}/{slug}/docs/{name}")
    def document(repo: str, slug: str, name: str) -> Response:
        entry = entries(repo, slug)[0]
        doc = next((d for d in entry.delivery.docs if d.id == name), None)
        if not doc:
            raise HTTPException(404, f"There is no document called {name} in {repo}/{slug}.")
        about = f"{repo} · {spoken(doc.kind).capitalize()} · version {doc.version} · {doc.state}"
        body = (
            f'<div class="wrap"><div class="top"><a href="../">&lsaquo; {escape(slug)}</a>'
            f'<button type="button" id="theme">Light / dark</button></div>'
            f'<main><h1>{escape(doc.title)}</h1><p class="mut">{escape(about)}</p>'
            f"{documents.html(entry.path.parent, doc)}</main></div>"
        )
        return _page(f"{doc.title} · {slug}", "../../../", body)

    return app


def _without_port(host: str) -> str:
    name, colon, port = host.rpartition(":")
    return name if colon and port.isdigit() else host


def _drawn(title: str, root: str, kind: str) -> Response:
    """A page that the browser fills in from `data.json`."""
    body = (
        f'<div class="wrap" id="app" data-page="{kind}"><p class="mut">Loading…</p></div>'
        f'<noscript><p class="wrap">This page needs JavaScript to draw the diagram.</p></noscript>'
        f'<script type="module" src="{root}app.js"></script>'
    )
    return _page(title, root, body)


def _page(title: str, root: str, body: str) -> Response:
    return HTMLResponse(
        f'<!doctype html><html lang="en"><head><meta charset="utf-8">'
        f'<meta name="viewport" content="width=device-width,initial-scale=1"><title>{escape(title)}</title>'
        f'<link rel="icon" href="{root}icon.svg"><link rel="stylesheet" href="{root}page.css">'
        f'<script src="{root}theme.js"></script></head><body>{body}</body></html>'
    )


def _json(request: Request, data: Any) -> Response:
    return _tagged(request, json.dumps(data, ensure_ascii=False).encode("utf-8", "replace"), "application/json")


def _tagged(request: Request, content: bytes, kind: str) -> Response:
    """With a tag, so that asking again costs next to nothing while nothing has changed."""
    tag = f'"{hashlib.sha256(content).hexdigest()[:32]}"'
    # A proxy that compresses may mark the tag as weak.
    if tag in request.headers.get("if-none-match", "").replace("W/", "").split(", "):
        return Response(status_code=304, headers={"ETag": tag})
    return Response(content, media_type=kind, headers={"ETag": tag})


def serve(settings: Settings, cwd: Path) -> None:
    app = create(settings, cwd)
    print(f"Showing deliveries at http://{settings.host}:{settings.port}/. Press Ctrl+C to stop", flush=True)
    uvicorn.run(app, host=settings.host, port=settings.port, log_level="warning")
