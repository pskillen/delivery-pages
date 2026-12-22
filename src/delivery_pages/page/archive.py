"""Keeps finished deliveries readable after their folders are gone.

Each is copied to `<archive>/<repo>/<slug>/`, laid out like the folder it came from, so whatever can show the one can
show the other. Nothing here is ever deleted to make room. A full archive refuses new copies, and the page says so.
"""

import errno
import hashlib
import json
import logging
import os
import shutil
import tempfile
import threading
import time
from collections.abc import Iterable, Iterator
from contextlib import suppress
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, BinaryIO

from .. import files, store, versions
from ..model import Delivery
from ..words import RECORD_NAME, RESULTS_NAME
from . import records
from .records import Entry, Records
from .sealed import LARGEST as LARGEST_MOCK_UP

LOOK_EVERY_SECONDS = 20.0
TRY_AGAIN_SECONDS = 600.0  # When there was no room for all of a delivery and it hasn't changed since.
OTHERS_LIMIT = 100_000_000  # Bytes of files nobody published, for one delivery. The smallest go first.
KINDS = (*files.SHOWN, *files.PARTS)
OUT = ".old-"
PASSING = (".new-", OUT)  # How the names of folders start that are on their way in or out.
PASSED_SECONDS = 3600.0
GONE = (errno.ENOENT, errno.ENOTDIR, errno.ELOOP, errno.EINVAL)  # Nothing there, or a link or a pipe by now.
ABOUT = ".kept.json"  # A hidden name, so that it is never shown.

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Kept:
    at: str | None  # None if there is no copy.
    finished: str | None = None  # Which finish of the delivery it is a copy of.
    left_out: int = 0  # Files nobody published that were too much.
    trouble: str | None = None  # Why there is no copy, or not all that should be is in it.
    seen: str | None = None  # What the folder looked like when it was copied, see `_look`.


class Archive:
    def __init__(self, folder: Path, limit: int):
        self.folder = Path(os.path.realpath(folder))  # `files.opened` goes through no links.
        self.limit = limit
        self._known: dict[tuple[str, str], object] = {}  # The records that are of the same delivery as the copy there.
        self._tried: dict[Path, tuple[str, float]] = {}  # What didn't work out for a folder that looked like this.
        self._looks: dict[Path, tuple[float, str]] = {}
        self._trouble: dict[tuple[str, str], str] = {}
        # From a server that was killed.
        for passing in (p for start in PASSING for p in self.folder.glob(f"{start}*")):
            try:
                old = time.time() - passing.stat().st_mtime > PASSED_SECONDS
                if self._is_spare(passing) and old:
                    shutil.rmtree(passing)
            except OSError as error:
                log.warning("can't clear %s: %s", passing, error)

    def _is_spare(self, passing: Path) -> bool:
        """Puts a copy back that was on its way out and never got its successor. Whether nothing is lost without it."""
        repos = _real_folders(passing) if passing.name.startswith(OUT) else []
        for copy in (copy for repo in repos for copy in _real_folders(repo)):
            goal = self.folder / copy.relative_to(passing)
            if not goal.exists():
                goal.parent.mkdir(exist_ok=True)
                copy.rename(goal)
            elif not _versions(copy) <= _versions(goal):
                return False
        return True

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

    def told(self, entry: Entry) -> dict[str, Any]:
        """What the page says of the copy. It is `current` if all that the page shows of the folder is in it."""
        kept = self.about(entry.delivery.repo, entry.delivery.delivery)
        current = False
        if kept.at and kept.trouble is None and not entry.archived:
            at, look = self._looks.get(entry.path, (float("-inf"), ""))
            if time.monotonic() - at >= records.LOOK_AGAIN_SECONDS:
                try:
                    look = _look(entry)
                except OSError:
                    look = ""
                self._looks[entry.path] = (time.monotonic(), look)
            current = look == kept.seen
        return {"at": kept.at, "left_out": kept.left_out, "trouble": kept.trouble, "current": current}

    def keep_all(self, entries: Iterable[Entry]) -> None:
        """Copies what is finished and has changed since the last look."""
        addresses = set()
        for entry in entries:
            d = entry.delivery
            if not d or entry.archived or (address := (d.repo, d.delivery)) in addresses:
                continue
            addresses.add(address)  # Only the latest is shown at an address, so only that is kept.
            if entry.problems:
                continue
            try:
                self._make_room(entry)
                if d.finished:
                    self._keep_what_changed(entry)
                self._trouble.pop(address, None)
            except OSError as error:
                log.warning("can't keep %s: %s", entry.path.parent, error)
                self._trouble[address] = f"its files can't be copied: {error.strerror or error}"

    # --- One delivery ---

    def _make_room(self, entry: Entry) -> None:
        """Sets the copy at the address of `entry` aside if it is of another delivery, one that had the same name."""
        d = entry.delivery
        goal = self.folder / d.repo / d.delivery
        if self._known.get((d.repo, d.delivery)) == entry.signature:
            return
        if goal.exists() and not _is_same(goal, entry):
            self._set_aside(goal)
        self._known[d.repo, d.delivery] = entry.signature

    def _set_aside(self, goal: Path) -> None:
        """To an address of its own, which no delivery can have, because the names of deliveries have no dots."""
        finished = self.about(goal.parent.name, goal.name).finished or "earlier"
        name = aside = f"{goal.name}.{finished[:10]}"
        number = 1
        while (goal.parent / aside).exists():
            number += 1
            aside = f"{name}.{number}"
        goal.rename(goal.parent / aside)
        log.info("the copy at %s may be of another delivery than the one there now, so it is at %s", goal.name, aside)

    def _keep_what_changed(self, entry: Entry) -> None:
        look = _look(entry)
        kept = self.about(entry.delivery.repo, entry.delivery.delivery)
        if kept.at and kept.seen == look and not kept.trouble:
            return
        tried, at = self._tried.get(entry.path, ("", 0.0))
        if kept.at and tried == look and time.monotonic() - at < TRY_AGAIN_SECONDS:
            return
        self._keep(entry, look)
        self._tried[entry.path] = (look, time.monotonic())

    def _keep(self, entry: Entry, look: str) -> None:
        d, source = entry.delivery, entry.path.parent
        goal = self.folder / d.repo / d.delivery
        about = self.about(d.repo, d.delivery)
        # The same finish is added to, so a folder that is being cleared away takes nothing with it. Another finish
        # starts afresh, beside the old copy until it is whole.
        fresh = about.at is not None and about.finished != d.finished
        before = _versions(goal) if fresh else set()  # First, because if this fails there is no use in copying.
        self.folder.mkdir(parents=True, exist_ok=True)
        into = Path(tempfile.mkdtemp(prefix=".new-", dir=self.folder)) if fresh else goal
        try:
            copier = _Copier(source, into, self.limit - _size(self.folder) + (_size(goal) if fresh else 0))
            into.mkdir(parents=True, exist_ok=True)
            published = _published(entry)
            for path in published:
                copier.copy(path)
            left_out = copier.others(_others(source, set(published)))
            if fresh and (copier.vanished or not entry.path.exists()):
                return  # It is being cleared away. The older copy has more to tell.
            full = f"the archive has reached its limit of {self.limit // 1_000_000} MB"
            trouble = full if copier.refused else None
            if (
                not fresh and about.at and _is_being_cleared(source, goal)
            ):  # Then what the copy lacks may have gone too.
                left_out = max(left_out, about.left_out)
                trouble = trouble or about.trouble
            with files.opened(entry.path) as file:
                text = file.read()
            if not (into / RECORD_NAME).exists() or (into / RECORD_NAME).read_bytes() != text:
                _write(into / RECORD_NAME, text)  # Last, because a copy counts from when it has a record.
            now = datetime.now(UTC).isoformat(timespec="seconds")
            kept = Kept(now, d.finished, left_out, trouble, look)
            _write(into / ABOUT, json.dumps(asdict(kept)).encode())
            if fresh:
                self._replace(goal, into, before)
        finally:
            if fresh:
                shutil.rmtree(into, ignore_errors=True)

    def _replace(self, goal: Path, new: Path, before: set[tuple]) -> None:
        """Puts a new copy of a delivery in the place of the old, unless something published is only in the old."""
        old = None
        new.chmod(0o755)
        if before <= _versions(new):
            old = Path(tempfile.mkdtemp(prefix=OUT, dir=self.folder))
            place = old / goal.relative_to(self.folder)  # It says where to put it back.
            place.parent.mkdir()
            goal.rename(place)
        else:
            self._set_aside(goal)
        new.rename(goal)
        if old:
            shutil.rmtree(old, ignore_errors=True)


def _look(entry: Entry) -> str:
    """Changes when a file does that the page can show. It costs little, because it opens none of them."""
    source = entry.path.parent
    paths = {RECORD_NAME, *_shown_docs(entry), *files.listing(source, KINDS, whole=True), *_copies(source)}
    look = hashlib.sha256()
    for path in sorted(paths):
        try:
            found = os.stat(f"{source}/{path}")
            line = f"{path}\0{found.st_size}\0{found.st_mtime_ns}\n"
        except FileNotFoundError:
            line = f"{path}\0gone\n"
        look.update(line.encode("utf-8", "surrogateescape"))
    return look.hexdigest()


# --- Whether two records are of one delivery ---


def _is_same(copy: Path, entry: Entry) -> bool:
    """Whether the copy is of the delivery that has its address now, or of an earlier one with the same name.

    A record has no number of its own, so this goes by what is dated in it. In doubt they are two, because then nothing
    is lost.
    """
    if not (copy / RECORD_NAME).exists():
        return _is_begun(copy, entry.path.parent)
    try:
        old = store.read(copy / RECORD_NAME)
    except store.Refused:
        return False
    new = entry.delivery

    def lasting(d: Delivery) -> set[tuple]:
        """What nothing takes out of a record again."""
        return {(u.at, u.text) for u in d.updates} | {(a.asked, a.id) for a in d.asks if a.asked}

    def dated(d: Delivery) -> set[tuple]:
        return {(x.published, x.id, x.version) for x in d.docs if x.published} | {
            (s.changed, s.id) for s in d.steps if s.changed
        }

    if before := lasting(old):
        return 2 * len(before & lasting(new)) >= len(before)
    versions_before = _versions(copy)
    if before := dated(old) | versions_before:
        return bool(before & (dated(new) | _versions(entry.path.parent)))
    return (old.title, [s.id for s in old.steps]) == (new.title, [s.id for s in new.steps])


def _is_begun(copy: Path, source: Path) -> bool:
    """Whether a copy that was cut off before it got its record holds nothing but files that `source` has too."""
    for folder, _, names in os.walk(copy, onerror=files.fail):
        for name in names:
            if name.startswith(PASSING):  # What was being written just then. It is never shown.
                continue
            one = Path(folder, name)
            try:
                before, now = one.stat(), (source / one.relative_to(copy)).stat()
            except FileNotFoundError:
                return False
            if (before.st_size, before.st_mtime_ns) != (now.st_size, now.st_mtime_ns):
                return False
    return True


def _versions(folder: Path) -> set[tuple]:
    """The number of each kept version of a document, and what it says about itself, such as when it was published.

    It fails if it can't read one, because without that one it would seem that there is nothing to lose.
    """
    found = set()
    if (folder / files.VERSIONS).is_symlink():  # Links are left alone, because the command makes none.
        return found
    for document in _real_folders(folder / files.VERSIONS):
        for about in (version / "about.json" for version in _real_folders(document)):
            if not about.is_symlink():
                with suppress(FileNotFoundError), files.opened(about) as file:
                    found.add((about.parent.name, file.read(10_000)))
    return found


def _real_folders(folder: Path) -> list[Path]:
    """The folders in `folder`, without links. None if it isn't there, but it fails if `folder` can't be read."""
    try:
        with os.scandir(folder) as entries:
            return [Path(e.path) for e in entries if e.is_dir(follow_symlinks=False)]
    except FileNotFoundError:
        return []


def _is_being_cleared(source: Path, copy: Path) -> bool:
    """Whether something that was copied has gone from the folder since."""
    for folder, _, names in os.walk(copy):
        for name in names:
            path = os.path.relpath(os.path.join(folder, name), copy)
            if path != ABOUT and not os.path.lexists(source / path):
                return True
    return False


# --- Copying ---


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
        if not shared and found.st_size > self.space:
            self.refused = True
            return False
        if not shared and room is not None and found.st_size > room:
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
            except FileNotFoundError:
                self.vanished = True
        room, left_out = OTHERS_LIMIT, 0
        for size, path in sorted(sizes):
            if self.copy(path, room):
                room -= size
            else:
                left_out += 1
        return left_out


def _shown_docs(entry: Entry) -> list[str]:
    """The paths of the published documents, but for those that the page wouldn't show."""
    source = entry.path.parent

    def is_shown(path: str) -> bool:
        real = None if files.private(path) else files.inside(source, path)
        return real is not None and not files.in_code(source, path, real)

    return [doc.path for doc in entry.delivery.docs if is_shown(doc.path)]


def _published(entry: Entry) -> list[str]:
    """The published documents, what they are made of, and the copies of all their versions."""
    source = entry.path.parent
    found = dict.fromkeys(_shown_docs(entry))
    if any(ask.questions for ask in entry.delivery.asks) and (source / RESULTS_NAME).exists():
        found[RESULTS_NAME] = None
    for path in list(found):
        found |= dict.fromkeys(_parts(source, path))
    return [*found, *sorted(_copies(source))]


def _parts(source: Path, path: str) -> list[str]:
    """The pictures, styles and scripts of a document. Even large ones, because the page shows those too."""
    real = files.inside(source, path)
    if not real or not path.lower().endswith((*files.MARKDOWN, *files.HTML)):
        return []
    try:
        with files.opened(real) as file:
            if os.fstat(file.fileno()).st_size > LARGEST_MOCK_UP:
                return []
            parts = versions.parts(source, path, file.read())
    except OSError as error:
        if error.errno not in GONE:
            raise
        return []  # `copy` will notice.
    return [*parts.found, *(p for p in parts.left_out if files.open_to_readers(source, p, KINDS))]


def _others(source: Path, published: set[str]) -> list[str]:
    """The files that nobody published, and what the mock-ups among them are made of."""
    found = set(files.listing(source, whole=True))
    for path in sorted(found):
        if path.lower().endswith(files.HTML):
            found.update(_parts(source, path))
    return sorted(found - published)


def _copies(source: Path) -> Iterator[str]:
    """Everything in the folder of published versions. Links are left alone, because the command makes none."""
    if os.path.islink(source / files.VERSIONS):
        return
    for folder, folders, names in os.walk(source / files.VERSIONS, onerror=files.fail):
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
