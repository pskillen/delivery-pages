"""The web server. It has no login, writes nothing but when you last looked, and sends only relative addresses."""

import glob
import logging
from importlib.resources import files
from pathlib import Path
from typing import Any

import uvicorn
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import PlainTextResponse, RedirectResponse

from ..find import repo_root
from ..settings import Settings
from . import answers, view
from .answers import as_json, drawn, tagged
from .looked import Looked
from .reading import Reading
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
    reading = Reading()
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
        for name, value in HEADERS.items():
            response.headers.setdefault(name, value)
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
        return drawn("Deliveries", "", "home")

    @app.get("/data.json")
    def home_data(request: Request) -> Response:
        return as_json(request, view.home(records.all(), records.named, settings.quiet_hours))

    @app.get("/diagrams")
    def diagrams(request: Request) -> Response:
        return answers.diagrams(request)

    @app.get("/{name}")
    def web(name: str, request: Request) -> Response:
        kind = WEB.get(Path(name).suffix)
        file = files(__package__) / "web" / name
        if not kind or not file.is_file():
            raise HTTPException(404)
        return tagged(request, file.read_bytes(), kind)

    @app.get("/{repo}/{slug}")
    def without_slash(repo: str, slug: str) -> Response:
        entries(repo, slug)
        return RedirectResponse(f"{slug}/", 307)

    @app.get("/{repo}/{slug}/")
    def delivery(repo: str, slug: str) -> Response:
        return drawn(f"{entries(repo, slug)[0].delivery.title} · {repo}", "../../", "delivery")

    @app.get("/{repo}/{slug}/data.json")
    def delivery_data(repo: str, slug: str, request: Request) -> Response:
        before = looked.before(f"{repo}/{slug}")
        return as_json(request, view.delivery(entries(repo, slug), records.named, before, settings.quiet_hours))

    @app.post("/{repo}/{slug}/looked", status_code=204)
    def look(repo: str, slug: str, request: Request) -> None:
        entries(repo, slug)
        if request.headers.get("sec-fetch-site", "same-origin") != "same-origin":
            raise HTTPException(403)
        looked.look(f"{repo}/{slug}")

    @app.get("/{repo}/{slug}/files.json")
    def other_files(repo: str, slug: str, request: Request) -> Response:
        return as_json(request, reading.others(entries(repo, slug)[0]))

    @app.get("/{repo}/{slug}/docs/{name}")
    def document(repo: str, slug: str, name: str, request: Request) -> Response:
        return reading.document(request, entries(repo, slug)[0], name, None)

    @app.get("/{repo}/{slug}/docs/{name}/v{version:int}")
    def version(repo: str, slug: str, name: str, version: int, request: Request) -> Response:
        return reading.document(request, entries(repo, slug)[0], name, version)

    @app.get("/{repo}/{slug}/docs/{name}/v{version:int}/{path:path}")
    def part(repo: str, slug: str, name: str, version: int, path: str, request: Request) -> Response:
        return reading.part(request, entries(repo, slug)[0], name, version, path)

    @app.get("/{repo}/{slug}/files/{path:path}")
    def file(repo: str, slug: str, path: str, request: Request) -> Response:
        return reading.file(request, entries(repo, slug)[0], path)

    return app


def _without_port(host: str) -> str:
    name, colon, port = host.rpartition(":")
    return name if colon and port.isdigit() else host


def serve(settings: Settings, cwd: Path) -> None:
    app = create(settings, cwd)
    print(f"Showing deliveries at http://{settings.host}:{settings.port}/. Press Ctrl+C to stop", flush=True)
    uvicorn.run(app, host=settings.host, port=settings.port, log_level="warning")
