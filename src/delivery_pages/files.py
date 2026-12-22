"""What may be read from a delivery's folder, for the command that copies documents and the page that shows them.

`root` is always the real path of a folder, without links in it. A folder that turns into a link opens nothing.
"""

import errno
import os
import re
import stat
from collections.abc import Iterable, Iterator
from html import unescape
from pathlib import Path, PurePosixPath
from posixpath import normpath
from typing import BinaryIO
from urllib.parse import unquote

from .words import RECORD_NAME

MARKDOWN = (".md", ".markdown")
PLAIN = (".txt", ".text", ".yaml", ".yml", ".json", ".toml", ".csv", ".tsv", ".log", ".diff", ".patch")
HTML = (".html", ".htm")
PICTURES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".avif": "image/avif",
    ".svg": "image/svg+xml",
}
SOUNDS = {
    ".mp3": "audio/mpeg",
    ".m4a": "audio/mp4",
    ".ogg": "audio/ogg",
    ".wav": "audio/wav",
    ".mp4": "video/mp4",
    ".webm": "video/webm",
}
MEDIA = PICTURES | SOUNDS
# What a mock-up may be made of, besides pictures.
PARTS = {".css": "text/css", ".js": "text/javascript", ".woff2": "font/woff2", ".woff": "font/woff", ".ttf": "font/ttf"}
SHOWN = (*MARKDOWN, *PLAIN, *HTML, *MEDIA)

VERSIONS = ".versions"  # Beside the record: the copies of published documents.

# Folders of code, by name. Those with a repo of their own are found by looking.
CODE = re.compile(r"node_modules|vendor|src|.*-src|venv|site-packages|__pycache__")
SECRET = re.compile(
    r"(^|[^a-z])(env|secrets?|credentials?|passwords?|passwd|tokens?|api[-_]?keys?|private[-_]?keys?|id_[a-z0-9]+)([^a-z]|$)"
)

MOST_FILES = 20_000


def private(path: str) -> bool:
    """Whether names alone say that a file isn't for showing: hidden, or data that is called something like a secret.

    It may be the file that is called so, or a folder it lies in.
    """
    path = path.lower()
    parts = [part for part in path.split("/") if part not in ("", ".")]
    if any(part.startswith(".") for part in parts):
        return True
    return path.endswith(PLAIN) and any(SECRET.search(part) for part in parts)


def inside(root: Path, path: str) -> Path | None:
    """The real file or folder at `path`. None if a link leads out of `root`, or to something hidden in it.

    What lies there can change at any moment, so read it through `opened`.
    """
    if "\0" in path:
        return None
    top = str(root)
    real = os.path.realpath(os.path.join(top, path))  # It takes links that lead round in a circle.
    if real == top:
        return Path(real)
    return Path(real) if real.startswith(top + os.sep) and not private(os.path.relpath(real, top)) else None


FOLDER = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | getattr(os, "O_PATH", 0)


def opened(real: Path) -> BinaryIO:
    """The ordinary file at `real`, a path that `inside` gave. It fails if any part of the path has become a link."""
    *folders, name = real.parts[1:]
    at = os.open(real.anchor, FOLDER)
    try:
        for folder in folders:
            below = os.open(folder, FOLDER, dir_fd=at)
            os.close(at)
            at = below
        # Without waiting, because opening a pipe could take for ever.
        file = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=at)
    finally:
        os.close(at)
    if not stat.S_ISREG(os.fstat(file).st_mode):
        os.close(file)
        raise OSError(errno.EINVAL, "it isn't an ordinary file", str(real))
    return os.fdopen(file, "rb")


def is_checkout(folder: Path) -> bool:
    """Whether `folder` is a clone or a worktree. Some tools leave an empty `.git` folder behind, which is neither."""
    git = folder / ".git"
    # Not with `Path`, which may fail on a folder that can't be read.
    return (
        os.path.isfile(git)
        or os.path.exists(git / "HEAD")
        or any(os.path.isdir(folder / name) for name in (".hg", ".svn", ".jj"))
    )


def _is_code(folder: Path) -> bool:
    return bool(CODE.fullmatch(folder.name.lower())) or os.path.exists(folder / "pyvenv.cfg") or is_checkout(folder)


def in_code(root: Path, path: str, real: Path) -> bool:
    """Whether `path`, or the place it really lies in, is in a clone, a worktree or a folder of code below `root`."""
    for end in (Path(normpath(root / path)), real):
        folder = end if end.is_dir() else end.parent
        while folder != root:
            if not folder.is_relative_to(root) or _is_code(folder):
                return True
            folder = folder.parent
    return False


def open_to_readers(root: Path, path: str, kinds: Iterable[str] = SHOWN) -> Path | None:
    """The folder at `path`, or a file of one of these kinds, if it may be shown though nobody published it."""
    try:
        real = None if private(path) else inside(root, path)
        if real is None or is_checkout(root) or in_code(root, path, real):
            return None
        return real if real.is_dir() or (real.is_file() and real.suffix.lower() in kinds) else None
    except OSError:  # Such as a name that is too long.
        return None


def fail(error: OSError) -> None:
    """For `os.walk`, which otherwise passes over a folder that it can't read. One that has just gone is no trouble."""
    if not isinstance(error, FileNotFoundError):
        raise error


def listing(root: Path, kinds: tuple[str, ...] = SHOWN, whole: bool = False) -> list[str]:
    """Every file that `open_to_readers` lets through, except the record itself, without following links to folders.

    With `whole`, it fails if there is a folder that it can't read, and it lists them however many there are.
    """
    found: list[str] = []
    if is_checkout(root):
        return found
    for folder, folders, names in os.walk(str(root), onerror=fail if whole else None):
        if whole and not os.access(folder, os.X_OK) and os.path.exists(folder):
            raise PermissionError(errno.EACCES, os.strerror(errno.EACCES), folder)
        folders[:] = sorted(f for f in folders if not f.startswith(".") and not _is_code(Path(folder, f)))
        below = os.path.relpath(folder, root)
        for name in sorted(names):
            path = name if below == "." else f"{below}/{name}"
            if not name.lower().endswith(kinds) or private(path) or path == RECORD_NAME:
                continue
            full = os.path.join(folder, name)
            if os.path.isfile(full) and (not os.path.islink(full) or open_to_readers(root, path, kinds)):
                found.append(path)
        if len(found) >= MOST_FILES and not whole:
            return found[:MOST_FILES]
    return found


# --- Links ---------------------------------------------------------------------------------------------------------


def target(address: str, folder: str) -> tuple[str, str] | None:
    """Where a link in a file in `folder` leads: a path from the delivery's folder, and the `#part` of it.

    None if it leads to another site or out of the folder.
    """
    address = address.strip()
    if re.match(r"[a-zA-Z][a-zA-Z0-9+.-]*:|[/\\#?]", address):
        return None
    path, hash, part = address.partition("#")
    path = unquote(path.partition("?")[0])
    if not path or "\0" in path or "\\" in path:
        return None
    path = normpath(f"{folder}/{path}" if folder else path)
    return None if path == ".." or path.startswith(("../", "/")) else (path, hash + part)


# These run over whole documents, on the thread that answers, so an awkward text must not take them much longer.
# Whatever may start in many places stops at the next place where it could start.
FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,}).*?(^ {0,3}\1[`~]*[ \t]*$|\Z)", re.MULTILINE | re.DOTALL)
CODE_SPAN = re.compile(r"(?:(?<!`)|(?<=\\`))(`+)(?!`)[^\n]{0,2000}?(?<!`)\1(?!`)")
QUOTED = re.compile(r"^(?: {0,3}>)+ ?", re.MULTILINE)
ESCAPED = re.compile(r"""\\([!-/:-@\[-`{-~])""")
MARKDOWN_PICTURE = re.compile(
    r"!\[(?:\\.|[^\\\[\]])*(?:\[(?:\\.|[^\\\[\]])*\](?:\\.|[^\\\[\]])*)*\]"
    r"\(\s*(?:<((?:\\.|[^\\<>\n])*)>|((?:\\.|[^\\\s()])+(?:\((?:\\.|[^\\\s()])*\)(?:\\.|[^\\\s()])*)*))",
    re.DOTALL,
)
DEFINITION = re.compile(
    r"^ {0,3}\[(?:\\.|[^\\\[\]])+\]:[ \t]*+\n?+[ \t]*+(?:<((?:\\.|[^\\<>\n])*)>|(\S+))", re.MULTILINE
)
ATTRIBUTE = re.compile(r"""\b(?:src|href|poster)\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'<>]+))""", re.IGNORECASE)
PARTED = r"<(?:img|script|link|source|audio|video|image)\b"  # The tags that name other files.
TAG = re.compile(rf"""{PARTED}(?:"[^"]*"|'[^']*'|(?!{PARTED})[^'">])*>""", re.IGNORECASE)
CSS_URL = re.compile(r"""url\(\s*(?:"([^"]*)"|'([^']*)'|([^\s"'()]+))\s*\)""")


def _addresses(text: str, kind: str) -> Iterator[str]:
    if kind in MARKDOWN:
        text = CODE_SPAN.sub("", FENCE.sub("", QUOTED.sub("", text)))
        for found in (*MARKDOWN_PICTURE.finditer(text), *DEFINITION.finditer(text)):
            yield unescape(ESCAPED.sub(r"\1", found[1] or found[2] or ""))
    if kind in (*MARKDOWN, *HTML):
        for tag in TAG.finditer(text):
            for found in ATTRIBUTE.finditer(tag[0]):
                yield unescape(found[1] or found[2] or found[3] or "")
    if kind in (*HTML, ".css"):
        for found in CSS_URL.finditer(text):
            yield found[1] or found[2] or found[3] or ""


def uses(text: str, path: str) -> list[str]:
    """The pictures and other parts that the document at `path` shows, as paths from the delivery's folder."""
    kind = PurePosixPath(path).suffix.lower()
    wanted = MEDIA if kind in MARKDOWN else MEDIA | PARTS
    folder = str(PurePosixPath(path).parent)
    found = (target(address, "" if folder == "." else folder) for address in _addresses(text, kind))
    return sorted({t[0] for t in found if t and t[0].lower().endswith(tuple(wanted))})
