"""Keeps the records the page shows: finds them, re-reads those that changed, and remembers the last good version."""

import glob
import threading
import time
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from .. import store
from ..model import Delivery
from ..words import RECORD_NAME

LOOK_AGAIN_SECONDS = 1.0

Signature = tuple[int, int, int]


@dataclass(frozen=True)
class Entry:
    path: Path
    signature: Signature | None
    delivery: Delivery | None  # The last good version. None if there has been none since the page started.
    problems: tuple[str, ...] = ()  # What is wrong with the file now.

    @property
    def updated(self) -> datetime:
        """When the record last changed, by its own account or else the file's."""
        if self.delivery and self.delivery.updated:
            return moment(self.delivery.updated)
        return datetime.fromtimestamp(self.signature[0] / 1e9 if self.signature else 0, UTC)


def moment(text: str) -> datetime:
    """A time from a record. One without a zone is this machine's local time."""
    return datetime.fromisoformat(text).astimezone(UTC)


def checked_pattern(pattern: str, base: Path) -> str:
    """`pattern` in full. It may name record files, or the folders that hold them."""
    if "**" in pattern:
        raise store.Refused(f"`**` in {pattern} would search whole folder trees. Use one `*` for each folder level")
    path = base / Path(pattern).expanduser()
    return str(path if path.name == RECORD_NAME else path / RECORD_NAME)


class Records:
    def __init__(self, patterns: Iterable[str]):
        self.patterns = tuple(patterns)
        self._lock = threading.Lock()
        self._entries: dict[Path, Entry] = {}
        self._looked = float("-inf")

    def all(self) -> list[Entry]:
        with self._lock:
            if time.monotonic() - self._looked >= LOOK_AGAIN_SECONDS:
                self._look()
                self._looked = time.monotonic()
            return list(self._entries.values())

    def named(self, repo: str, slug: str) -> list[Entry]:
        """Every record that claims this address, the latest first."""
        found = [e for e in self.all() if e.delivery and (e.delivery.repo, e.delivery.delivery) == (repo, slug)]
        return sorted(found, key=lambda e: (e.updated, str(e.path)), reverse=True)

    def _look(self) -> None:
        # `glob` reads only the folders a pattern names, and passes over hidden ones.
        paths = {Path(found).resolve() for pattern in self.patterns for found in glob.glob(pattern)}
        self._entries = {path: _read(path, self._entries.get(path)) for path in sorted(paths)}


def _read(path: Path, before: Entry | None) -> Entry:
    good = before.delivery if before else None
    try:
        found = path.stat()
        signature = (found.st_mtime_ns, found.st_size, found.st_ino)
        if before and before.signature == signature:
            return before
        return Entry(path, signature, store.read(path))
    except store.Broken as broken:
        return Entry(path, signature, good, tuple(broken.problems))
    except (store.Refused, OSError) as error:  # Unreadable just now, so there is no signature: try again next time.
        return Entry(path, None, good, (str(error),))
