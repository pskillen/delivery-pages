"""Settings: from the settings file, with environment variables winning."""

import os
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, fields
from pathlib import Path
from typing import Any

from .store import Refused


@dataclass(frozen=True)
class Settings:
    """A field `quiet_hours` is `quiet-hours` in the file and `DELIVERY_QUIET_HOURS` in the environment."""

    folder: str = "tmp"  # Where new deliveries go, inside the repo.
    # The rest are for the page.
    records: tuple[str, ...] = ()  # Where to look for records. Empty means `folder` in the repo it is started from.
    host: str = "127.0.0.1"
    port: int = 8642
    allowed_hosts: tuple[str, ...] = ()  # Names the page may be opened under, besides this machine's own.
    quiet_hours: float = 2.0
    state: str = "~/.local/state/delivery"
    archive_limit: int = 2000  # Megabytes, for all copies of finished deliveries together.
    answering: str = "off"  # Who may answer guided asks on the page: "off", "this-machine" or "cloudflare-access".
    access_team: str = ""  # For "cloudflare-access": the team, the application's audience, and who may answer.
    access_audience: str = ""
    access_email: str = ""
    forwards: tuple[str, ...] = ()  # Old addresses that lead to deliveries here: "/notes/pond=/deliveries/garden/pond".

    @classmethod
    def load(cls, env: Mapping[str, str]) -> "Settings":
        home = env.get("XDG_CONFIG_HOME") or Path.home() / ".config"
        path = Path(env.get("DELIVERY_CONFIG") or Path(home, "delivery", "config.toml"))
        given: dict[str, Any] = {}
        if path.is_file():
            try:
                given = tomllib.loads(path.read_text("utf-8"))
            except (OSError, ValueError) as error:
                raise Refused(f"can't read the settings in {path}: {error}") from error
        elif env.get("DELIVERY_CONFIG"):
            raise Refused(f"DELIVERY_CONFIG names {path}, which isn't there")

        known = {f.name.replace("_", "-"): f for f in fields(cls)}
        if unknown := given.keys() - known:
            raise Refused(f"{path}: there is no setting called {min(unknown)}. Use: {', '.join(known)}")
        chosen: dict[str, Any] = {}
        if state_home := env.get("XDG_STATE_HOME"):
            chosen["state"] = str(Path(state_home, "delivery"))
        for name, f in known.items():
            variable = f"DELIVERY_{f.name.upper()}"
            if text := env.get(variable):
                chosen[f.name] = _from_text(variable, text, f.default)
            elif name in given:
                chosen[f.name] = _from_file(f"{path}: `{name}`", given[name], f.default)
        return cls(**chosen)


def _from_text(name: str, text: str, default: Any) -> Any:
    if isinstance(default, tuple):
        return _from_file(name, [part for part in text.split(os.pathsep) if part], default)
    if isinstance(default, str):
        return text
    try:
        value = type(default)(text)
    except ValueError:
        raise Refused(f"{name} must be a number, such as {default}, not {text!r}") from None
    return _from_file(name, value, default)


def _from_file(name: str, value: Any, default: Any) -> Any:
    if isinstance(default, tuple):
        if not isinstance(value, list) or not all(isinstance(part, str) and part for part in value):
            raise Refused(f'{name} must be a list of texts, such as ["one", "two"]')
        return tuple(value)
    if isinstance(default, str):
        if not isinstance(value, str) or not value:
            raise Refused(f"{name} must be text" + (f", such as {default}" if default else ""))
        return value
    whole = isinstance(default, int)
    if isinstance(value, bool) or not isinstance(value, int if whole else int | float) or not value > 0:
        raise Refused(f"{name} must be a number above 0, such as {default}")
    return type(default)(value)
