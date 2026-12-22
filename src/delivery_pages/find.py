"""Finds the record to use, and where a new one goes. It never chooses between two."""

import subprocess
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from .store import Refused
from .words import RECORD_NAME


@dataclass(frozen=True)
class Settings:
    folder: str = "tmp"  # Where new deliveries go, inside the repo.

    @classmethod
    def load(cls, env: Mapping[str, str]) -> "Settings":
        """From the settings file, with environment variables winning."""
        home = env.get("XDG_CONFIG_HOME") or Path.home() / ".config"
        path = Path(env.get("DELIVERY_CONFIG") or Path(home, "delivery", "config.toml"))
        given = {}
        if path.is_file():
            try:
                given = tomllib.loads(path.read_text("utf-8"))
            except (OSError, ValueError) as error:
                raise Refused(f"can't read the settings in {path}: {error}") from error
        elif env.get("DELIVERY_CONFIG"):
            raise Refused(f"DELIVERY_CONFIG names {path}, which isn't there")
        if unknown := given.keys() - {"folder"}:
            raise Refused(f"{path}: there is no setting called {min(unknown)}. Use: folder")
        folder = env.get("DELIVERY_FOLDER") or given.get("folder", cls.folder)
        if not isinstance(folder, str) or not folder:
            raise Refused(f"{path}: `folder` must be text, such as {cls.folder}")
        return cls(folder)


def find_record(given: str | None, env: Mapping[str, str], cwd: Path, settings: Settings) -> Path:
    """The record named by the option or DELIVERY_RECORD, else the only one in this folder or those above it."""
    if named := given or env.get("DELIVERY_RECORD"):
        path = cwd / Path(named).expanduser()
        path = path / RECORD_NAME if path.is_dir() else path
        if not path.is_file():
            raise Refused(f"there is no record at {path}. Create one with `delivery new`")
        return path

    found = records_above(cwd)
    if len(found) == 1:
        return found[0]
    if found:
        raise Refused(_choose("there is more than one record in the folders above here", found))
    root = repo_root(cwd)
    below = sorted((root / settings.folder).glob(f"*/{RECORD_NAME}"))
    if below:
        raise Refused(_choose("there is no record in this folder or above it", below))
    raise Refused(
        f"there is no {RECORD_NAME} in this folder or above it. Go to the delivery's folder, or say which record "
        f"with --record <path> or DELIVERY_RECORD"
    )


def records_above(folder: Path) -> list[Path]:
    return [p / RECORD_NAME for p in (folder, *folder.parents) if (p / RECORD_NAME).is_file()]


def _choose(why: str, records: list[Path]) -> str:
    return "\n".join([f"{why}. Say which with --record <path> or DELIVERY_RECORD:", *map(str, records)])


def repo_root(cwd: Path) -> Path:
    """The main checkout, even from a worktree, because that is where the notes are. Outside a repo, this folder."""
    common = _git(cwd, "rev-parse", "--path-format=absolute", "--git-common-dir")
    if common and Path(common).name == ".git":
        return Path(common).parent
    return Path(_git(cwd, "rev-parse", "--show-toplevel") or cwd)


def repo_name(cwd: Path) -> str:
    url = _git(cwd, "remote", "get-url", "origin")
    if url:
        return url.rstrip("/").replace(":", "/").rsplit("/", 1)[-1].removesuffix(".git")
    return repo_root(cwd).name


def _git(cwd: Path, *args: str) -> str | None:
    try:
        done = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, check=False)
    except OSError:
        return None
    return done.stdout.strip() or None if done.returncode == 0 else None
