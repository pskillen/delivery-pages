"""Runs the page, and a proxy like the ones people put in front of it, inside the tests."""

import http.client
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import uvicorn

from delivery_pages import yamltext
from delivery_pages.page.server import create
from delivery_pages.settings import Settings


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
def proxied(port: int, prefix: str, public_name: str) -> Iterator[tuple[int, list[str]]]:
    """Like nginx with `location /prefix/ { proxy_pass http://127.0.0.1:port/; }`. Yields its port and what it hears."""
    asked: list[str] = []

    class Proxy(BaseHTTPRequestHandler):
        def _pass_on(self) -> None:
            asked.append(self.path)
            if not self.path.startswith(f"{prefix}/"):
                self.send_error(404)
                return
            backend = http.client.HTTPConnection("127.0.0.1", port)
            headers = {k: v for k, v in self.headers.items() if k.lower() not in ("host", "connection")}
            headers |= {"Host": public_name, "X-Forwarded-Proto": "https"}
            backend.request(self.command, self.path.removeprefix(prefix), headers=headers)
            answer = backend.getresponse()
            body = answer.read()
            self.send_response(answer.status)
            for name, value in answer.getheaders():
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
