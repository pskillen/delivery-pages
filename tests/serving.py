"""Runs the page, and a proxy like the ones people put in front of it, inside the tests."""

import http.client
import socket
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import uvicorn

from delivery_pages import yamltext
from delivery_pages.page.server import create
from delivery_pages.settings import Settings

Between = Callable[[str], tuple[int, dict[str, str], str] | None]


def put(root: Path, data: dict) -> Path:
    """Writes a record, and a small file for each of its documents, where `root/*/tmp/*` finds it."""
    folder = root / data["repo"] / "tmp" / data["delivery"]
    folder.mkdir(parents=True, exist_ok=True)
    for doc in data.get("docs", []):
        path = folder / doc["path"]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"# {doc['title']}\n\nSome **words**.\n")
    (folder / "delivery.yaml").write_text(yamltext.dump(data))
    return folder / "delivery.yaml"


def settings(root: Path, **more) -> Settings:
    return Settings(records=(str(root / "*/tmp/*"),), state=str(root / "state"), **more)


@contextmanager
def running(given: Settings, port: int = 0) -> Iterator[int]:
    """The port of a server that stops afterwards. 0 means any free one."""
    server = uvicorn.Server(uvicorn.Config(create(given, Path.cwd()), port=port, log_level="warning"))
    thread = threading.Thread(target=server.run)
    thread.start()
    try:
        while not server.started:
            assert thread.is_alive(), "the server didn't start"
            time.sleep(0.01)
        yield server.servers[0].sockets[0].getsockname()[1]
    finally:
        server.should_exit = True
        thread.join()


@contextmanager
def canary(folder: Path) -> Iterator[tuple[int, list[str]]]:
    """Someone outside, who hears whatever is sent to its port, by TCP or UDP. It also serves the files in `folder`."""
    heard: list[str] = []

    class Outside(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            file = folder / self.path.strip("/")
            if not file.is_file():
                heard.append(self.path)
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(file.read_bytes() if file.is_file() else b"")

        def log_message(self, *args) -> None:
            pass

    def listen() -> None:
        while said := calls.recv(10_000):
            heard.append(f"a call of {len(said)} bytes")

    server = ThreadingHTTPServer(("127.0.0.1", 0), Outside)
    calls = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    calls.bind(("127.0.0.1", server.server_port))
    threads = [threading.Thread(target=server.serve_forever), threading.Thread(target=listen)]
    for thread in threads:
        thread.start()
    try:
        yield server.server_port, heard
    finally:
        server.shutdown()
        server.server_close()
        calls.sendto(b"", calls.getsockname())
        for thread in threads:
            thread.join()
        calls.close()


@contextmanager
def proxied(
    port: int, prefix: str, public_name: str, without: str = "", keep: str = "", between: Between | None = None
) -> Iterator[tuple[int, list[str]]]:
    """Like nginx with `location /prefix/ { proxy_pass http://127.0.0.1:port/; }`. Yields its port and what it hears.

    It can pass requests on `without` one header, and `keep` says how long browsers may keep scripts and
    styles, whatever the server says. With an empty `public_name` it passes on the name it was asked under.
    `between` may answer a request itself, with a status, headers and a body, or cut it off with an exception.
    """
    asked: list[str] = []

    class Proxy(BaseHTTPRequestHandler):
        def _pass_on(self) -> None:
            asked.append(self.path)
            try:
                own = between and between(self.path)
            except ConnectionError:
                self.close_connection = True
                return
            if own:
                status, headers, body = own
                self.send_response(status)
                for name, value in headers.items():
                    self.send_header(name, value)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body.encode())
                return
            if not self.path.startswith(f"{prefix}/"):
                self.send_error(404)
                return
            backend = http.client.HTTPConnection("127.0.0.1", port)
            headers = {k: v for k, v in self.headers.items() if k.lower() not in ("host", "connection", without)}
            headers |= {"Host": public_name or self.headers["Host"], "X-Forwarded-Proto": "https"}
            sent = self.rfile.read(int(self.headers.get("Content-Length", 0)))
            backend.request(self.command, self.path.removeprefix(prefix), sent or None, headers)
            answer = backend.getresponse()
            body = answer.read()
            self.send_response(answer.status)
            for name, value in answer.getheaders():
                if keep and name.lower() == "cache-control" and self.path.endswith((".js", ".css")):
                    value = keep
                if name.lower() not in ("content-length", "transfer-encoding", "connection"):
                    self.send_header(name, value)
            if answer.status not in (204, 304):
                self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            backend.close()

        do_GET = do_POST = _pass_on

        def log_message(self, *args) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Proxy)
    threading.Thread(target=server.serve_forever).start()
    try:
        yield server.server_port, asked
    finally:
        server.shutdown()
        server.server_close()
