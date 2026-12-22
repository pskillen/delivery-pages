"""Remembers when the owner last looked at each delivery, so that every device agrees on what is new."""

import json
import logging
import os
import tempfile
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path

NEW_VISIT_AFTER = timedelta(minutes=30)

log = logging.getLogger(__name__)


class Looked:
    """For each delivery: `now`, the latest look, and `before`, the end of the visit before this one."""

    def __init__(self, folder: Path):
        self.path = folder / "looked.json"
        self._lock = threading.Lock()
        self._times = self._load()

    def before(self, name: str, at: datetime | None = None) -> str | None:
        """The end of the last visit. None if there has been none."""
        with self._lock:
            return self._before(name, at or datetime.now(UTC))

    def _before(self, name: str, at: datetime) -> str | None:
        times = self._times.get(name)
        if not times:
            return None
        away = at - datetime.fromisoformat(times["now"])
        return times["now"] if away > NEW_VISIT_AFTER else times["before"]

    def look(self, name: str, at: datetime | None = None) -> None:
        at = at or datetime.now(UTC)
        with self._lock:
            self._times[name] = {"before": self._before(name, at), "now": at.isoformat(timespec="seconds")}
            self._save()

    def _load(self) -> dict[str, dict[str, str | None]]:
        try:
            data = json.loads(self.path.read_text("utf-8"))
            for times in data.values():
                for text in (times["now"], times["before"] or times["now"]):
                    if datetime.fromisoformat(text).tzinfo is None:
                        raise ValueError(f"{text} has no time zone")
            return data
        except FileNotFoundError:
            return {}
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
            log.warning("starting afresh: can't read %s: %s", self.path, error)
            return {}

    def _save(self) -> None:
        """A failure is logged and no more: the page still works, and forgets when it stops."""
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            handle, name = tempfile.mkstemp(prefix=".looked.", dir=self.path.parent)
            try:
                with os.fdopen(handle, "w", encoding="utf-8") as file:
                    json.dump(self._times, file, indent=1)
                os.replace(name, self.path)
            except BaseException:
                Path(name).unlink(missing_ok=True)
                raise
        except OSError as error:
            log.warning("can't remember when you last looked: %s", error)
