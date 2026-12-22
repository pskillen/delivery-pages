"""Keeps the records the page shows: finds them, re-reads those that changed, and remembers the last good version."""

import glob
import logging
import os
import re
import stat
import threading
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path

from .. import store
from ..model import Delivery
from ..words import RECORD_NAME

LOOK_AGAIN_SECONDS = 1.0
LARGEST = 256_000  # Bytes: about 2,000 updates. Junk of this size takes seconds to read, and hundreds of megabytes.
READ_ASIDE_FROM = 20_000  # Bytes. Records at least this long are read on a thread, so that nobody waits for junk.
PATIENCE_SECONDS = 1.0  # How long an answer waits for such a record. After that it goes without.

NEVER = datetime(1970, 1, 1, tzinfo=UTC)

Signature = tuple[int, int, int]

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Entry:
    path: Path
    signature: Signature | None
    delivery: Delivery | None  # The last good version. None if there has been none since the page started.
    updated: datetime = NEVER  # When that version changed, by its own account or the file's.
    problems: tuple[str, ...] = ()  # What is wrong with the file now.
    claims: tuple[str | None, str] | None = None  # Without a good version: the repo and slug it seems to be for.
    archived: bool = False  # A copy, shown when the record it was made from has gone.


def moment(text: str) -> datetime:
    """A time from a record. One without a zone is this machine's local time."""
    return datetime.fromisoformat(text).astimezone(UTC)


def _signature(found: os.stat_result) -> Signature:
    return (found.st_mtime_ns, found.st_size, found.st_ino)


def _claims(path: Path) -> tuple[str | None, str]:
    """The address a broken record would have, as far as its text can tell. The folder's name stands in for a slug."""
    text = ""
    try:
        if path.is_file():  # Not a pipe, which would never end.
            with path.open("rb") as file:
                text = file.read(LARGEST).decode("utf-8", "replace")
    except OSError:
        pass

    def field(name: str) -> str | None:
        found = re.search(rf"""^{name}:[ \t]*(['"]?)([A-Za-z0-9._-]+)\1[ \t]*(#.*)?\r?$""", text, re.MULTILINE)
        return found[2] if found else None

    return field("repo"), field("delivery") or path.parent.name


def checked_pattern(pattern: str, base: Path) -> str:
    """`pattern` in full. It may name record files, or the folders that hold them."""
    if "**" in pattern:
        raise store.Refused(f"`**` in {pattern} would search whole folder trees. Use one `*` for each folder level")
    # Only what was typed is a pattern. The folders it starts from may have any name, brackets included.
    first, slash, rest = pattern.partition("/")
    if first.startswith("~"):
        pattern = glob.escape(os.path.expanduser(first)) + slash + rest
    path = Path(glob.escape(str(base))) / pattern
    return str(path if path.name == RECORD_NAME else path / RECORD_NAME)


def _marked(entry: Entry, archived: bool) -> Entry:
    """A copy goes by the name of its folder, which isn't that in its record if it had to make room for another."""
    if archived and entry.delivery:
        return replace(entry, archived=True, delivery=replace(entry.delivery, delivery=entry.path.parent.name))
    return replace(entry, archived=archived)


def _claiming(entries: Iterable[Entry], repo: str, slug: str) -> Entry | None:
    return next((e for e in entries if not e.delivery and e.claims in ((repo, slug), (None, slug))), None)


class Records:
    """`trial` is given each new version, and fails if that can't be shown. Such a version counts as broken.

    `archived` lists the records of kept copies.
    """

    def __init__(
        self,
        patterns: Iterable[str],
        trial: Callable[[Entry], object] = lambda entry: None,
        archived: Callable[[], Iterable[Path]] = tuple,
    ):
        self.patterns = tuple(patterns)
        self._archived = archived
        self._trial = trial
        self._lock = threading.Lock()
        self._entries: dict[Path, Entry] = {}
        self._looked = float("-inf")
        self._aside: dict[Path, tuple[threading.Event, float]] = {}  # Being read on a thread, and since when.
        self._one_aside = threading.Semaphore()

    def all(self) -> list[Entry]:
        with self._lock:
            if time.monotonic() - self._looked >= LOOK_AGAIN_SECONDS:
                self._look()
                self._looked = time.monotonic()
            aside = list(self._aside.values())
        for finished, since in aside:
            finished.wait(max(0.0, since + PATIENCE_SECONDS - time.monotonic()))
        with self._lock:
            entries = [self._entries[path] for path in sorted(self._entries)]
        there = {(e.delivery.repo, e.delivery.delivery) for e in entries if e.delivery and not e.archived}
        return [
            e for e in entries if not (e.archived and e.delivery and (e.delivery.repo, e.delivery.delivery) in there)
        ]

    def look_again(self) -> None:
        """Whoever asks next gets what is on the disk by then."""
        with self._lock:
            self._looked = float("-inf")

    def latest(self) -> list[Entry]:
        """Every record, the one changed last first."""
        return sorted(self.all(), key=lambda e: (e.updated, str(e.path)), reverse=True)

    def named(self, repo: str, slug: str) -> list[Entry]:
        """Every record that claims this address, the latest first."""
        entries = self.latest()
        found = [e for e in entries if e.delivery and (e.delivery.repo, e.delivery.delivery) == (repo, slug)]
        if found and found[0].archived and (broken := _claiming(entries, repo, slug)):
            return [replace(found[0], problems=broken.problems)]
        return found

    def broken(self, repo: str, slug: str) -> Entry | None:
        """A record that seems to be for this address and has had no good version since the page started."""
        return _claiming(self.all(), repo, slug)

    def _look(self) -> None:
        # `glob` reads only the folders a pattern names, and passes over hidden ones.
        # `realpath` takes links that lead round in a circle, which `Path.resolve` may not.
        paths = {Path(os.path.realpath(found)) for pattern in self.patterns for found in glob.glob(pattern)}
        copies = {Path(os.path.realpath(found)) for found in self._archived()} - paths
        paths |= copies
        self._entries = {path: entry for path, entry in self._entries.items() if path in paths}
        for path in sorted(paths - self._aside.keys()):
            before = self._entries.get(path)
            if self._is_long(path, before):
                finished = threading.Event()
                self._aside[path] = (finished, time.monotonic())
                given = (path, before, path in copies, finished)
                threading.Thread(target=self._read_aside, args=given, daemon=True).start()
            else:
                self._entries[path] = _marked(self._read(path, before), path in copies)

    @staticmethod
    def _is_long(path: Path, before: Entry | None) -> bool:
        """Whether there is something to read that may take long."""
        try:
            found = path.stat()
        except OSError:
            return False
        return READ_ASIDE_FROM <= found.st_size <= LARGEST and not (before and before.signature == _signature(found))

    def _read_aside(self, path: Path, before: Entry | None, archived: bool, finished: threading.Event) -> None:
        with self._one_aside:
            entry = _marked(self._read(path, before), archived)
        with self._lock:
            self._entries[path] = entry  # If the file has gone since, the next look drops it.
            del self._aside[path]
        finished.set()

    def _read(self, path: Path, before: Entry | None) -> Entry:
        entry = self._read_record(path, before)
        return entry if entry.delivery or entry.claims else replace(entry, claims=_claims(path))

    def _read_record(self, path: Path, before: Entry | None) -> Entry:
        """Never fails: whatever is wrong with one record is told in its own entry, and the others don't notice."""
        last = replace(before, claims=None) if before else Entry(path, None, None)
        signature = None  # Without one, it is read again next time.
        try:
            found = path.stat()
            signature = _signature(found)
            if before and before.signature == signature:
                return before
            if not stat.S_ISREG(found.st_mode):  # Reading a pipe would wait for ever.
                return replace(last, signature=signature, problems=("it isn't an ordinary file",))
            if found.st_size > LARGEST:
                return replace(last, signature=signature, problems=("it is too large to be a record",))
            delivery = store.read(path)
            updated = moment(delivery.updated) if delivery.updated else datetime.fromtimestamp(found.st_mtime, UTC)
            entry = Entry(path, signature, delivery, updated)
            self._trial(entry)
            return entry
        except store.Broken as broken:
            return replace(last, signature=signature, problems=tuple(broken.problems))
        except (store.Refused, OSError) as error:  # Perhaps only just now.
            return replace(last, signature=None, problems=(str(error),))
        except Exception as error:
            log.warning("can't show %s", path, exc_info=True)
            return replace(last, signature=signature, problems=(f"the page can't show it ({error!r})",))
