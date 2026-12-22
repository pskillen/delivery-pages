"""The page's own scripts, styles and pictures. Each version of them has an address of its own, `web/<version>/`.

A browser, or a proxy on the way, may then keep them for good: an update has other addresses, which the HTML names. They
are read once, when the server starts. If they changed on the disk later, the old address would give out new files.
"""

import hashlib
import re
from base64 import b64encode
from dataclasses import dataclass
from importlib.resources import files
from importlib.resources.abc import Traversable

FOLDER: Traversable = files(__package__) / "web"
KINDS = {".js": "text/javascript", ".css": "text/css", ".svg": "image/svg+xml"}
DIAGRAMS = "diagrams"
ADDRESS = re.compile(r"/web(/[0-9a-f]{16}(/.*)?)?")
FOR_GOOD = "max-age=31536000, immutable"  # Not `public`: who may read the page is up to the proxy.


@dataclass(frozen=True)
class Own:
    version: str
    files: dict[str, tuple[bytes, str]]  # By name, with the type.
    diagrams: tuple[bytes, str]  # The frame that `document.js` has diagrams drawn in, and what it may do.
    workers: dict[bool, bytes]  # What opens a delivery without a signal, and what takes that away again.

    @property
    def stored(self) -> list[str]:
        """The files that a delivery's page needs to open without a signal."""
        return sorted(self.files.keys() - {"document.js"})


def load() -> Own:
    found = {}
    for file in FOLDER.iterdir():
        if kind := KINDS.get(f".{file.name.rpartition('.')[2]}"):
            found[file.name] = (file.read_bytes(), kind)
    frame, policy = _diagrams()
    known = hashlib.sha256()
    for name, content in [*sorted((name, content) for name, (content, _) in found.items()), (DIAGRAMS, frame)]:
        known.update(f"{name} {len(content)} ".encode() + content)
    workers = {
        keeps: (FOLDER / "worker" / name).read_bytes() for keeps, name in ((True, "keeps.js"), (False, "goes.js"))
    }
    return Own(known.hexdigest()[:16], found, (frame, policy), workers)


def _diagrams() -> tuple[bytes, str]:
    scripts = [(FOLDER / "mermaid" / name).read_text("utf-8") for name in ("mermaid.min.js", "frame.js")]
    allowed = " ".join(f"'sha256-{b64encode(hashlib.sha256(s.encode()).digest()).decode()}'" for s in scripts)
    policy = (
        f"sandbox allow-scripts; default-src 'none'; script-src {allowed}; style-src 'unsafe-inline'; "
        f"base-uri 'none'; form-action 'none'; frame-ancestors 'self'"
    )
    html = '<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Diagrams</title></head><body>'
    return (html + "".join(f"<script>{s}</script>" for s in scripts) + "</body></html>").encode(), policy
