"""Keeps finished deliveries readable after their folders are gone.

Each is copied to `<archive>/<repo>/<slug>/`, laid out like the folder it came from, so whatever can show the one can
show the other. Nothing here is ever deleted to make room. A full archive refuses new copies, and the page says so.
"""

import errno
import json
import logging
import os
import shutil
import tempfile
import threading
import time
from collections.abc import Iterable, Iterator
from contextlib import nullcontext, suppress
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import BinaryIO

from .. import files, versions
from ..words import RECORD_NAME
from .records import Entry, Records
from .sealed import LARGEST as LARGEST_MOCK_UP

LOOK_EVERY_SECONDS = 20.0
LOOK_CLOSELY_EVERY = 30  # Looks. Then it goes through the files even if the record hasn't changed.
OTHERS_LIMIT = 100_000_000  # Bytes of files nobody published, for one delivery. The smallest go first.
PASSING = (".new-", ".old-")  # How the names of folders start that are on their way in or out.
PASSED_SECONDS = 3600.0
GONE = (errno.ENOENT, errno.ENOTDIR, errno.ELOOP, errno.EINVAL)  # Nothing there, or a link or a pipe by now.
ABOUT = ".kept.json"  # A hidden name, so that it is never shown.

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Kept:
    at: str | None  # None if there is no copy.
    finished: str | None = None  # Which finish of the delivery it is a copy of.
    left_out: int = 0  # Files nobody published that were too much.
    trouble: str | None = None  # Why there is no copy, or not all that was published is in it.


class Archive:
    def __init__(self, folder: Path, limit: int):
        self.folder = folder
        self.limit = limit
        self._seen: dict[Path, object] = {}
        self._trouble: dict[tuple[str, str], str] = {}
        self._looks = 0
        for passing in (p for start in PASSING for p in folder.glob(f"{start}*")):  # From a server that was killed.
            with suppress(OSError):
                if time.time() - passing.stat().st_mtime > PASSED_SECONDS:
                    shutil.rmtree(passing)

    def records(self) -> Iterator[Path]:
        for repo in _folders(self.folder):
            for slug in _folders(repo):
                if (slug / RECORD_NAME).is_file():
                    yield slug / RECORD_NAME

    def about(self, repo: str, slug: str) -> Kept:
        try:
            kept = Kept(**json.loads((self.folder / repo / slug / ABOUT).read_text("utf-8")))
        except (OSError, ValueError, TypeError):
            kept = Kept(None)
        return replace(kept, trouble=self._trouble.get((repo, slug), kept.trouble))

    def keep_all(self, entries: Iterable[Entry]) -> None:
        """Copies what is finished and has changed since the last look."""
        closely = self._looks % LOOK_CLOSELY_EVERY == 0
        self._looks += 1
        addresses = set()
        for entry in entries:
            d = entry.delivery
            if not d or entry.archived or (d.repo, d.delivery) in addresses:
                continue
            addresses.add((d.repo, d.delivery))  # Only the latest is shown at an address, so only that is kept.
            if not d.finished or entry.problems:
                continue
            if self._seen.get(entry.path) == entry.signature and not closely:
                continue
            try:
                self._keep(entry)
                self._trouble.pop((d.repo, d.delivery), None)
                self._seen[entry.path] = entry.signature
            except OSError as error:
                log.warning("can't keep %s: %s", entry.path.parent, error)
                self._trouble[d.repo, d.delivery] = f"its files can't be copied: {error.strerror or error}"

    def _keep(self, entry: Entry) -> None:
        d, source = entry.delivery, entry.path.parent
        goal = self.folder / d.repo / d.delivery
        about = self.about(d.repo, d.delivery)
        # The same finish is added to, so a folder that is being cleared away takes nothing with it. Another finish
        # starts afresh, beside the old copy until it is whole.
        fresh = about.at is not None and about.finished != d.finished
        self.folder.mkdir(parents=True, exist_ok=True)
        into = Path(tempfile.mkdtemp(prefix=".new-", dir=self.folder)) if fresh else goal
        try:
            copier = _Copier(source, into, self.limit - _size(self.folder) + (_size(goal) if fresh else 0))
            into.mkdir(parents=True, exist_ok=True)
            published = [doc.path for doc in d.docs if _is_shown(source, doc.path)]
            published += sorted(_copies(source))
            for path in published:
                copier.copy(path)
            left_out = copier.others(_others(source, set(published)))
            if fresh and (copier.vanished or not entry.path.exists()):
                return  # It is being cleared away. The older copy has more to tell.
            trouble = None
            if copier.refused:
                trouble = f"the archive has reached its limit of {self.limit // 1_000_000} MB"
            elif not fresh:  # What the copy lacks may have been cleared away since.
                left_out = max(left_out, about.left_out)
                trouble = about.trouble if copier.vanished else None
            with files.opened(entry.path) as file:
                text = file.read()
            if not (into / RECORD_NAME).exists() or (into / RECORD_NAME).read_bytes() != text:
                _write(into / RECORD_NAME, text)  # Last, because a copy counts from when it has a record.
            now = datetime.now(UTC).isoformat(timespec="seconds")
            kept = {"at": now, "finished": d.finished, "left_out": left_out, "trouble": trouble}
            if copier.copied or fresh or about.at is None or about.trouble != trouble or about.left_out != left_out:
                _write(into / ABOUT, json.dumps(kept).encode())
            if fresh:
                old = Path(tempfile.mkdtemp(prefix=".old-", dir=self.folder))
                goal.rename(old / "copy")
                into.chmod(0o755)
                into.rename(goal)
                shutil.rmtree(old, ignore_errors=True)
        finally:
            if fresh:
                shutil.rmtree(into, ignore_errors=True)


class _Copier:
    def __init__(self, source: Path, goal: Path, space: int):
        self.source, self.goal, self.space = source, goal, space
        self.copied = 0
        self.refused = False
        self.vanished = False
        self._linked: dict[tuple[int, int], Path] = {}  # Pictures that several versions share.

    def copy(self, path: str, room: int | None = None) -> bool:
        """Whether the copy at `path` is as the file is now."""
        real = files.inside(self.source, path) if not path.startswith(f"{files.VERSIONS}/") else self.source / path
        try:
            file = files.opened(real) if real else None
        except OSError as error:
            if error.errno not in GONE:
                raise
            file = None
        if file is None:
            self.vanished = True
            return True  # Nothing is left out: there is nothing.
        with file:
            return self._copy(file, path, room)

    def _copy(self, file: BinaryIO, path: str, room: int | None) -> bool:
        found = os.fstat(file.fileno())
        goal = self.goal / path
        before = goal.stat() if goal.is_file() else None
        if before and (before.st_size, before.st_mtime_ns) == (found.st_size, found.st_mtime_ns):
            return True
        shared = self._linked.get((found.st_dev, found.st_ino))
        if not shared and found.st_size > (self.space if room is None else min(room, self.space)):
            self.refused = self.refused or room is None
            return False
        goal.parent.mkdir(parents=True, exist_ok=True)
        handle, name = tempfile.mkstemp(prefix=".new-", dir=goal.parent)
        os.close(handle)
        try:
            if shared:
                os.unlink(name)
                os.link(shared, name)
            else:
                with open(name, "wb") as copy:
                    shutil.copyfileobj(file, copy)
                os.chmod(name, 0o644)
                os.utime(name, ns=(found.st_atime_ns, found.st_mtime_ns))
                self.space -= found.st_size
            os.replace(name, goal)
        finally:
            Path(name).unlink(missing_ok=True)
        if found.st_nlink > 1:
            self._linked[found.st_dev, found.st_ino] = goal
        self.copied += 1
        return True

    def others(self, paths: list[str]) -> int:
        """Copies files nobody published, the smallest first, and says how many were too much."""
        sizes = []
        for path in paths:
            try:
                sizes.append(((self.source / path).stat().st_size, path))
            except OSError:
                self.vanished = True
        room, left_out = OTHERS_LIMIT, 0
        for size, path in sorted(sizes):
            if self.copy(path, room):
                room -= size
            else:
                left_out += 1
        return left_out


def _is_shown(source: Path, path: str) -> bool:
    """Whether the page shows a published document that lies there."""
    real = None if files.private(path) else files.inside(source, path)
    return real is not None and not files.in_code(source, path, real)


def _others(source: Path, published: set[str]) -> list[str]:
    """The files that the page lists, and the styles and scripts of the mock-ups among them and among `published`."""
    listed = set(files.listing(source))
    for path in sorted(listed | published):
        if path.lower().endswith(files.HTML) and not path.startswith(f"{files.VERSIONS}/"):
            try:
                real = files.inside(source, path)
                with files.opened(real) if real else nullcontext() as file:
                    if file and os.fstat(file.fileno()).st_size <= LARGEST_MOCK_UP:
                        listed.update(versions.parts(source, path, file.read()).found)
            except OSError:
                pass  # It has just gone, as `copy` will notice.
    return sorted(listed - published)


def _copies(source: Path) -> Iterator[str]:
    """Everything in the folder of published versions. Links are left alone, because the command makes none."""
    if (source / files.VERSIONS).is_symlink():
        return
    for folder, folders, names in os.walk(source / files.VERSIONS):
        folders[:] = [f for f in folders if not f.startswith(".")]
        for name in names:
            full = Path(folder, name)
            if not full.is_symlink():
                yield str(full.relative_to(source))


def _folders(folder: Path) -> list[Path]:
    try:
        return sorted(Path(e.path) for e in os.scandir(folder) if e.is_dir() and not e.name.startswith(PASSING))
    except OSError:
        return []


def _size(folder: Path) -> int:
    """What the files in `folder` take, counting those with several names once."""
    seen, total = set(), 0
    for where, _, names in os.walk(folder):
        for name in names:
            try:
                found = os.lstat(os.path.join(where, name))
            except OSError:
                continue
            if (found.st_dev, found.st_ino) not in seen:
                seen.add((found.st_dev, found.st_ino))
                total += found.st_size
    return total


def _write(path: Path, content: bytes) -> None:
    handle, name = tempfile.mkstemp(prefix=".new-", dir=path.parent)
    try:
        with os.fdopen(handle, "wb") as file:
            file.write(content)
            os.fchmod(file.fileno(), 0o644)
        os.replace(name, path)
    except BaseException:
        Path(name).unlink(missing_ok=True)
        raise


class Keeper:
    """Looks for finished deliveries now and then, whether or not anyone has the page open."""

    def __init__(self, archive: Archive, records: Records):
        self._archive, self._records = archive, records
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(5)

    def _run(self) -> None:
        while True:
            try:
                self._archive.keep_all(self._records.latest())
            except Exception:
                log.exception("can't look for finished deliveries")
            if self._stop.wait(LOOK_EVERY_SECONDS):
                return
