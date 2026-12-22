"""Shows files from a delivery's folder: Markdown, plain text, pictures and mock-ups."""

import hashlib
import json
import logging
import os
import subprocess
import sys
import threading
from collections import OrderedDict
from contextlib import suppress
from dataclasses import dataclass, field
from html import escape
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import quote

from .. import files
from . import sealed

log = logging.getLogger(__name__)

LARGEST = 2_000_000  # Bytes of text.
LARGEST_PAGE = 12_000_000  # Characters of HTML.
SECONDS = 10.0  # How long one text may take.
AT_ONCE = 3
REMEMBERED = 40_000_000  # Characters of HTML.


@dataclass(frozen=True)
class Shown:
    html: str
    titled: bool = False  # Whether it starts with a title of its own.
    contents: list[dict[str, str]] = field(default_factory=list)


class _TooMuch(Exception):
    pass


class Renderer:
    """Renders each text once, in a process of its own that is stopped when it takes too long."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._done: OrderedDict[str, dict[str, Any] | None] = OrderedDict()  # None for a text that was too much.
        self._size = 0
        self._doing: dict[str, threading.Event] = {}
        self._places = threading.Semaphore(AT_ONCE)

    def render(self, **job: str) -> dict[str, Any]:
        key = hashlib.sha256(json.dumps(job).encode()).hexdigest()
        while True:
            with self._lock:
                if key in self._done:
                    self._done.move_to_end(key)
                    result = self._done[key]
                    break
                doing = self._doing.get(key)
                if not doing:
                    self._doing[key] = threading.Event()
            if doing:
                doing.wait()
                continue
            try:
                with self._places:
                    result = self._run(job)
                self._remember(key, result)
            finally:
                self._doing.pop(key).set()
            break
        if result is None:
            raise _TooMuch
        return result

    def _remember(self, key: str, result: dict[str, Any] | None) -> None:
        with self._lock:
            self._done[key] = result
            self._size += len(result["html"]) if result else 0
            while self._size > REMEMBERED:
                _, oldest = self._done.popitem(last=False)
                self._size -= len(oldest["html"]) if oldest else 0

    @staticmethod
    def _run(job: dict[str, str]) -> dict[str, Any] | None:
        command = [sys.executable, "-I", "-m", f"{__package__}.render"]
        with subprocess.Popen(
            command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE
        ) as process:
            with suppress(OSError):  # Whoever reads another page goes first.
                os.setpriority(os.PRIO_PROCESS, process.pid, 10)
            try:
                said, wrong = process.communicate(json.dumps(job).encode(), timeout=SECONDS)
            except subprocess.TimeoutExpired:
                process.kill()
                return None
        if process.returncode:
            last = wrong.decode("utf-8", "replace").strip().rpartition("\n")[2]
            if last.startswith("MemoryError") or process.returncode < 0:
                return None
            log.warning("can't render %s: %s", job["path"], last or f"it ended with {process.returncode}")
            raise _TooMuch  # Not remembered, because it is not the text that is wrong.
        result = json.loads(said)
        return result if result and len(result["html"]) <= LARGEST_PAGE else None


def sorry(text: str) -> str:
    return f'<p class="card">{escape(text)}</p>'


def show(renderer: Renderer, root: Path, path: str, notes: str, pictures: str) -> Shown:
    """The file at `path` in `root`, or a sentence on why it can't be shown. It never fails.

    `notes` and `pictures` are the addresses, from the page, of what lies in the delivery's folder.
    """
    try:
        return _show(renderer, root, path, notes, pictures)
    except OSError as error:
        return Shown(sorry(f"The file can't be read: {error.strerror}."))
    except Exception:
        log.warning("can't show %s", root / path, exc_info=True)
        return Shown(sorry(f"The page can't show this file: {path}."))


def _show(renderer: Renderer, root: Path, path: str, notes: str, pictures: str) -> Shown:
    if files.private(path):
        return Shown(sorry(f"This file is hidden, or named like something secret, so it isn't shown: {path}."))
    real = files.inside(root, path)
    if real is None:
        return Shown(sorry("This file is outside the delivery's folder, so it isn't shown."))
    if files.in_code(root, path, real):
        return Shown(sorry(f"This file is in a clone or a folder of code, so it isn't shown: {path}."))
    kind = PurePosixPath(path).suffix.lower()
    if kind not in files.SHOWN or real.suffix.lower() not in files.SHOWN:
        return Shown(sorry(f"The page can't show {kind or 'this kind of'} files. This one is {path}."))
    if not real.is_file():
        return Shown(sorry(f"The file has gone: {path}."))
    address = f"{pictures}{quote(path)}"
    name = escape(PurePosixPath(path).name)
    if kind in files.PICTURES:
        return Shown(f'<article class="md"><a href="{address}"><img src="{address}" alt="{name}"></a></article>')
    if kind in files.SOUNDS:
        tag = files.SOUNDS[kind].partition("/")[0]
        return Shown(f'<article class="md"><{tag} src="{address}" controls></{tag}></article>')
    with files.opened(real) as file:
        if os.fstat(file.fileno()).st_size > (sealed.LARGEST if kind in files.HTML else LARGEST):
            return Shown(sorry(f"This file is too large to show: {path}."))
        text = "" if kind in files.HTML else file.read().decode("utf-8", "replace")
    if kind in files.HTML:
        # Its address is that of the page it is on, with `?frame`.
        return Shown(
            f'<p><a class="btn" href="?frame">Open on its own</a></p>'
            f'<iframe class="mock" src="?frame" sandbox="allow-scripts" title="{name}"></iframe>'
        )
    try:
        result = renderer.render(text=text, path=path, notes=notes, pictures=pictures)
    except _TooMuch:
        said = "This file is too much to lay out, so here is its text as it was written."
        return Shown(f'{sorry(said)}<article class="md"><pre class="plain">{escape(text)}</pre></article>')
    return Shown(f'<article class="md">{result["html"]}</article>', result["titled"], result["contents"])


def _is_html(name: str) -> bool:
    return name.lower().endswith(files.HTML)


def frame(root: Path, path: str) -> str | None:
    """The mock-up at `path`, sealed. None if there is none that can be shown."""
    real = None if files.private(path) else files.inside(root, path)
    if real is None or files.in_code(root, path, real) or not real.is_file():
        return None
    if not _is_html(path) or not _is_html(real.name):
        return None
    try:
        with files.opened(real) as file:
            if os.fstat(file.fileno()).st_size > sealed.LARGEST:
                return None
            text = file.read().decode("utf-8", "replace")
    except OSError:
        return None
    return sealed.sealed(text, path, sealed.reader(root))
