"""Reads and changes a record on disk.

A change takes a lock, reads the file afresh, checks it, applies the change, checks the result and swaps the new file
in with one rename. A reader sees the old file or the new one, never a part. The lock and the temporary file sit beside
the record because that is the one folder a sandboxed agent is sure to be able to write.
"""

import copy
import errno
import fcntl
import os
import stat
import tempfile
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from . import results, yamltext
from .model import Delivery
from .rules import problems

LOCK_WAIT_SECONDS = 20.0

Data = dict[str, Any]
Change = Callable[[Data], str]


class Refused(Exception):
    """Nothing was written. The message says why and what to do."""


class Broken(Refused):
    """The file isn't a valid record. `problems` says why, for a reader other than the command."""

    def __init__(self, message: str, problems: list[str]):
        super().__init__(message)
        self.problems = problems


class Unfit(Refused):
    """The record can't hold this change, or not in the way it is laid out. Trying again won't help."""


def now_in_seconds() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%MZ")


def read(path: Path) -> Delivery:
    """The record at `path`, which must be valid. Takes no lock: a swap can't be seen half done."""
    return Delivery.load(_checked(path, _read_text(path)))


def update(
    path: Path, change: Change, before_writing: Callable[[Data], None] = lambda data: None, stamp: bool = True
) -> str:
    """Applies `change` to the record and returns the line it reports.

    `before_writing` is given the new data once it is known to be good. If it fails, the record stays as it was.
    Without `stamp` the record's `updated` stays: that says when an agent last did something.
    """
    path = path.resolve()  # Replace the file a link points to, not the link.
    with _writing(path):
        text = _read_text(path)
        data = _checked(path, text)
        before = copy.deepcopy(data)
        said = change(data)
        if data == before:
            before_writing(data)
            return _with_results(said, path, data)
        if stamp:
            data["updated"] = now()
        _refuse_problems(data)
        try:
            new = yamltext.edit(text, data)
        except yamltext.CannotEdit as error:
            raise Unfit(
                f"{path} is laid out in a way this change can't be made in: {error}. Nothing was written. "
                f"Give each field and comment a line of its own there, or make the change by hand"
            ) from error
        before_writing(data)
        _swap(path, new, text)
        return _with_results(said, path, data)


def _with_results(said: str, path: Path, data: Data) -> str:
    """Brings the file with test results up to date. If that fails the change stands, and the report says so."""
    try:
        results.keep(path, Delivery.load(data))
    except Exception as error:  # Whatever it is, the change has been made.
        return f"{said}. WARNING: the record is up to date, but {error}"
    return said


def create(path: Path, data: Data) -> None:
    _refuse_problems(data)  # Before anything is made on disk.
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
    except OSError as error:
        raise _cannot_write(path.parent, error) from error
    with _writing(path):
        if path.exists():
            raise Refused(f"{path} already exists. Use it, or choose another name")
        _swap(path, yamltext.dump(data), None)


def _read_text(path: Path) -> str:
    try:
        return path.read_bytes().decode("utf-8")
    except UnicodeDecodeError as error:
        raise Broken(f"{path} isn't UTF-8 text. Save it as UTF-8", ["it isn't UTF-8 text"]) from error
    except OSError as error:
        raise Refused(f"can't read {path}: {error.strerror}") from error


def _checked(path: Path, text: str) -> Data:
    try:
        data = yamltext.parse(text)
    except yamltext.Unreadable as error:
        raise Broken(f"{path} can't be read as a record. {error}", [str(error)]) from error
    if wrong := problems(data):
        heading = f"{path} is already broken. Edit it by hand, then run `delivery check`:"
        raise Broken("\n  - ".join([heading, *wrong]), wrong)
    return data


def _refuse_problems(data: Data) -> None:
    if wrong := problems(data):
        raise Unfit("\n  - ".join([f"{len(wrong)} problems:", *wrong]) if len(wrong) > 1 else wrong[0])


@contextmanager
def _writing(path: Path) -> Iterator[None]:
    lock = path.with_name(f".{path.name}.lock")
    try:
        # The lock file stays: removing it would let two processes lock two different files.
        handle = os.open(lock, os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o666)
    except OSError as error:
        raise _cannot_write(path.parent, error) from error
    try:
        _wait_for(handle, path)
        for leftover in path.parent.glob(f".{path.name}.*.tmp"):  # From a process killed mid-write.
            leftover.unlink(missing_ok=True)
        yield
    except OSError as error:
        raise _cannot_write(path.parent, error) from error
    finally:
        os.close(handle)


def _wait_for(handle: int, path: Path) -> None:
    give_up = time.monotonic() + LOCK_WAIT_SECONDS
    while True:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return
        except BlockingIOError:
            if time.monotonic() > give_up:
                raise Refused(f"another process has held {path} for {LOCK_WAIT_SECONDS:.0f}s. Try again") from None
            time.sleep(0.02)


def _swap(path: Path, text: str, old: str | None) -> None:
    handle, name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="") as file:
            os.fchmod(file.fileno(), mode_for(path))
            file.write(text)
            file.flush()
            os.fsync(file.fileno())
        if old is not None and _read_text(path) != old:
            raise Refused(f"{path} was edited by hand just now. Run the command again")
        os.replace(name, path)
    except BaseException:
        Path(name).unlink(missing_ok=True)
        raise
    folder = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(folder)
    finally:
        os.close(folder)


def mode_for(path: Path) -> int:
    """The record's own permissions, or those any new file would get."""
    if path.exists():
        return stat.S_IMODE(path.stat().st_mode)
    mask = os.umask(0)
    os.umask(mask)
    return 0o666 & ~mask


def _cannot_write(folder: Path, error: OSError) -> Refused:
    message = f"can't write in {folder}: {error.strerror}"
    if error.errno in (errno.EROFS, errno.EACCES, errno.EPERM):
        message += (
            ". If a sandbox is stopping you, the session needs that folder made writable when it starts "
            f"(for Codex: `--add-dir {folder}`)"
        )
    return Refused(message)
