"""Keeps a copy of every published version of a document, with the pictures it shows.

A copy lies in `.versions/<document>/<number>/` beside the record, the one place a sandboxed agent can write. In it,
`files/` has the document and its pictures at the paths they had, so that whatever the text says about them still holds,
and `about.json` says which of the files is the document. When a document is removed and another gets its id, the copies
of the first move to `.versions/<document>.1/`.
"""

import json
import os
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from . import files

LARGEST_PART = 20_000_000  # Bytes.
LARGEST_PARTS = 100_000_000  # Bytes, for all the pictures of one version.


@dataclass(frozen=True)
class Copy:
    folder: Path
    path: str  # Of the document, from `folder`.
    title: str
    published: str | None


@dataclass(frozen=True)
class Parts:
    """The pictures and such that a document shows."""

    found: dict[str, Path]
    left_out: tuple[str, ...]  # Those that aren't there, aren't for showing or are too large.

    def note(self) -> str:
        if not self.left_out:
            return ""
        more = f" and {len(self.left_out) - 3} more" if len(self.left_out) > 3 else ""
        return f". Couldn't include {', '.join(self.left_out[:3])}{more}: missing, too large or outside the folder"


def parts(root: Path, path: str, content: bytes) -> Parts:
    found: dict[str, Path] = {}
    left_out = []
    space = LARGEST_PARTS
    todo = (
        files.uses(content.decode("utf-8", "replace"), path)
        if path.lower().endswith((*files.MARKDOWN, *files.HTML))
        else []
    )
    seen = {path}
    while todo:
        name = todo.pop(0)
        if name in seen:
            continue
        seen.add(name)
        real = files.open_to_readers(root, name, (*files.MEDIA, *files.PARTS))
        if real is None or not real.is_file():
            left_out.append(name)
            continue
        with files.opened(real) as file:
            size = os.fstat(file.fileno()).st_size
            if size > min(LARGEST_PART, space):
                left_out.append(name)
                continue
            space -= size
            found[name] = real
            if name.lower().endswith(".css"):
                todo += files.uses(file.read().decode("utf-8", "replace"), name)
    return Parts(found, tuple(left_out))


def _place(root: Path, name: str, version: int) -> Path:
    return root / files.VERSIONS / name / str(version)


def copy_of(root: Path, name: str, version: int) -> Copy | None:
    """The copy of one version. None if none was kept, or it is no longer whole."""
    place = _place(root, name, version)
    if os.path.realpath(place / "files") != str(place / "files"):
        return None  # A link, which might lead out of the folder.
    try:
        with files.opened(place / "about.json") as file:
            about = json.load(file)
        found = Copy(place / "files", str(about["path"]), str(about["title"]), about.get("published"))
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None
    real = files.inside(found.folder, found.path)
    return found if real and real.is_file() else None


def kept(root: Path, name: str, latest: int) -> list[int]:
    """The versions that have a copy, oldest first."""
    try:
        numbers = [int(entry) for entry in os.listdir(root / files.VERSIONS / name) if entry.isdecimal()]
    except OSError:
        return []
    return sorted(n for n in numbers if 0 < n <= latest and copy_of(root, name, n))


def same_parts(root: Path, name: str, version: int, path: str, now: Parts) -> bool:
    """Whether the pictures are those that `version` was published with. Yes, if nobody kept them."""
    copy = copy_of(root, name, version)
    if copy is None:
        return True

    def by_link(folder: str, names: list[str]) -> dict[str, str]:
        """By the way from the document to them, which stays the same when they move together."""
        return {os.path.relpath(name, folder or "."): name for name in names}

    copied = [str(p.relative_to(copy.folder)) for p in copy.folder.rglob("*") if p.is_file()]
    before = by_link(str(PurePosixPath(copy.path).parent), [p for p in copied if p != copy.path])
    after = by_link(str(PurePosixPath(path).parent), list(now.found))
    return before.keys() == after.keys() and all(
        _equal(copy.folder / before[link], now.found[after[link]]) for link in before
    )


def _equal(one: Path, other: Path) -> bool:
    try:
        with files.opened(one) as a, files.opened(other) as b:
            if os.fstat(a.fileno()).st_size != os.fstat(b.fileno()).st_size:
                return False
            while part := a.read(1_000_000):
                if part != b.read(1_000_000):
                    return False
            return True
    except OSError:
        return False


def set_aside(root: Path, name: str) -> str | None:
    """Makes room for a new document called `name`. Says where the copies of an earlier one with that id are now."""
    copies = root / files.VERSIONS / name
    if not copies.is_dir() or not any(entry.isdecimal() for entry in os.listdir(copies)):
        return None
    number = 1
    while (aside := copies.with_name(f"{name}.{number}")).exists():  # No id has a dot in it.
        number += 1
    copies.rename(aside)
    return str(aside.relative_to(root))


def keep(root: Path, doc: dict, content: bytes, now: Parts) -> None:
    """Writes the copy of the version `doc` stands at. One already there never made it into the record."""
    place = _place(root, doc["id"], doc["version"])
    place.parent.mkdir(parents=True, exist_ok=True)
    for leftover in place.parent.glob(".new-*"):  # From a process killed half way.
        shutil.rmtree(leftover, ignore_errors=True)
    before = copy_of(root, doc["id"], doc["version"] - 1)
    new = Path(tempfile.mkdtemp(prefix=".new-", dir=place.parent))
    try:
        new.chmod(0o755)
        for name, source in now.found.items():
            goal = new / "files" / name
            goal.parent.mkdir(parents=True, exist_ok=True)
            _copy(source, goal, before.folder / name if before else None)
        goal = new / "files" / doc["path"]
        goal.parent.mkdir(parents=True, exist_ok=True)
        goal.write_bytes(content)
        about = {"path": doc["path"], "title": doc["title"], "published": doc.get("published")}
        (new / "about.json").write_text(json.dumps(about, ensure_ascii=False, indent=1) + "\n", "utf-8")
        if place.exists():
            shutil.rmtree(place)
        new.rename(place)
    except BaseException:
        shutil.rmtree(new, ignore_errors=True)
        raise


def _copy(source: Path, goal: Path, earlier: Path | None) -> None:
    """A picture that hasn't changed since the version before takes no more space."""
    if earlier and _equal(source, earlier):
        try:
            os.link(earlier, goal)
            return
        except OSError:  # Not on every disk.
            pass
    with files.opened(source) as file, goal.open("wb") as copy:
        shutil.copyfileobj(file, copy)
