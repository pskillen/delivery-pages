"""The one way in which the page changes a delivery: `POST <repo>/<slug>/answers`.

It can add and replace answers to guided asks, and nothing else. It is off unless the settings say who may answer.
"""

import copy
import hashlib
import ipaddress
import json
import logging
import math
from collections.abc import Callable
from datetime import UTC, datetime
from functools import partial
from typing import Any
from urllib.parse import urlsplit

import anyio
from fastapi import HTTPException, Request, Response
from fastapi.responses import JSONResponse

from .. import changes_guided, guided, results, rules, store
from .. import words as w
from ..model import Answer, Delivery
from ..settings import Settings
from ..store import Refused
from . import records
from .records import Entry, Records

OFF, THIS_MACHINE, ACCESS = MODES = ("off", "this-machine", "cloudflare-access")
ACCESS_SETTINGS = ("access_team", "access_audience", "access_email")
MOST_BYTES = 64_000
AT_ONCE = 4  # Writes that may wait for a lock together. Reading has the other threads.
FIELDS = ("ask", "q", "row", "revision", "value", "missed", "note")
LOCAL_NAMES = ("localhost", "127.0.0.1", "::1")  # A plain http address is only safe on these.
# What a proxy adds. Whoever comes through one may be anywhere.
PASSED_ON = ("forwarded", "x-forwarded-for", "x-real-ip", "cf-connecting-ip")

log = logging.getLogger(__name__)


class Stop(Exception):
    """The answers aren't taken. `code` is for the page, and `why` for whoever reads it."""

    def __init__(self, status: int, code: str, why: str):
        super().__init__(why)
        self.status, self.code, self.why = status, code, why


class Answering:
    """Who may answer, by the settings. It fails at the start if these make no sense together."""

    def __init__(self, settings: Settings, fetch: Callable[[], Any] | None = None):
        self.mode = settings.answering
        if self.mode not in MODES:
            raise Refused(f"`answering` can't be {self.mode!r}. Use one of: {', '.join(MODES)}")
        given = {name: getattr(settings, name) for name in ACCESS_SETTINGS}
        missing = [name.replace("_", "-") for name, value in given.items() if not value]
        if self.mode == ACCESS and missing:
            raise Refused(f"`answering` is {ACCESS}, so set {' and '.join(missing)} too")
        if self.mode != ACCESS and len(missing) < len(given):
            raise Refused(f"the settings for Cloudflare Access do nothing unless `answering` is {ACCESS}")
        if self.mode == THIS_MACHINE and (settings.allowed_hosts or not _is_local(settings.host)):
            raise Refused(
                f"`answering` is {THIS_MACHINE}, but the page can be opened from elsewhere, because of `host` or "
                f"`allowed-hosts`. Then anyone could answer. Use {ACCESS}, or remove those"
            )
        self._access = None
        if self.mode == ACCESS:
            from .access import TEAM, Access

            if not TEAM.fullmatch(settings.access_team):
                raise Refused("`access-team` is the name before .cloudflareaccess.com, such as example-team")
            self._access = Access(settings.access_team, settings.access_audience, settings.access_email, fetch)

    def check_reader(self, request: Request) -> None:
        """Fails unless whoever sent this may answer."""
        if self.mode == OFF:
            raise Stop(403, "off", "Answering on the page is off. The setting `answering` turns it on.")
        if self.mode == THIS_MACHINE:
            if any(name in request.headers for name in PASSED_ON):
                raise Stop(403, "not-you", "Only a browser on the same computer can answer here.")
            return
        from .access import HEADER, Denied, NoKeys, SomeoneElse

        try:
            self._access.check(request.headers.getlist(HEADER))
        except Denied as denied:
            raise Stop(401, "sign-in", f"Sign in again: {denied}.") from None
        except SomeoneElse:
            raise Stop(403, "not-you", "You are signed in, but not as the person who may answer.") from None
        except NoKeys:
            why = "Cloudflare can't be reached to check who you are. Your answers can be sent later."
            raise Stop(503, "try-again", why) from None

    def told(self, request: Request, entry: Entry, *others: Entry) -> dict[str, Any]:
        """What the page needs to know to offer answering, or not to. The path is only for someone who may answer."""
        try:
            self.check_reader(request)
        except Stop as stop:
            return {"may": False, "why_not": stop.code, "file": None, "store": False}
        if entry.archived or entry.delivery.finished:
            return {"may": False, "why_not": "archived" if entry.archived else "finished", "file": None, "store": False}
        if others:
            return {"may": False, "why_not": "twice", "file": None, "store": False}
        file = None
        if any(ask.questions for ask in entry.delivery.asks):
            current = results.is_current(entry.path, entry.delivery)
            file = {"path": str(results.path_for(entry.path)), "current": current}
        return {"may": True, "why_not": None, "file": file, "store": has_open_questions(entry)}


def has_open_questions(entry: Entry) -> bool:
    """Whether there is something to answer on the page, also without a signal."""
    is_over = entry.archived or entry.delivery.finished
    return not is_over and any(ask.questions and ask.state == "open" for ask in entry.delivery.asks)


def _is_local(host: str) -> bool:
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return host.lower() == "localhost"


def _check_origin(request: Request) -> None:
    """Stops other websites, which can make a browser send things but not lie about where these come from."""
    host = request.headers.get("host", "").lower()
    origins = request.headers.getlist("origin")
    if len(origins) == 1:
        try:
            came_from = urlsplit(origins[0].lower())
            port = {"https": ":443", "http": ":80"}.get(came_from.scheme, "")
            safe = came_from.scheme == "https" or came_from.hostname in LOCAL_NAMES
            same = came_from.netloc.removesuffix(port) == host.removesuffix(port)
            if port and safe and same and origins[0].lower() == f"{came_from.scheme}://{came_from.netloc}":
                return
        except ValueError:
            pass
    raise Stop(403, "elsewhere", "Answers are only taken from the page itself.")


async def _body(request: Request) -> bytes:
    if request.headers.get("content-type", "").partition(";")[0].strip().lower() != "application/json":
        raise Stop(415, "unclear", "Answers are sent as JSON.")
    body = bytearray()
    async for part in request.stream():
        body += part
        if len(body) > MOST_BYTES:
            raise Stop(413, "too-large", f"That is over {MOST_BYTES} bytes. Send fewer answers at a time.")
    return bytes(body)


def _answers(body: bytes) -> tuple[list[Any], datetime | None]:
    """The answers, and what the page's clock said when it sent them."""

    def never(name: str) -> None:
        raise ValueError(f"{name} isn't a number")

    try:
        given = json.loads(body.decode("utf-8"), parse_constant=never)
    except (ValueError, RecursionError):
        raise Stop(400, "unclear", "That isn't JSON.") from None
    if not isinstance(given, dict) or given.keys() - {"sent"} != {"answers"} or not isinstance(given["answers"], list):
        raise Stop(400, "unclear", 'Send {"answers": [...], "sent": "..."} and nothing else.')
    try:
        return given["answers"], _moment(given["sent"]) if given.get("sent") is not None else None
    except (TypeError, ValueError, OverflowError):
        raise Stop(400, "unclear", "`sent` must say when this was sent, such as 2030-01-31T09:30:15Z") from None


def _moment(text: Any) -> datetime:
    found = datetime.fromisoformat(text)
    if not found.tzinfo:
        raise ValueError("it has no zone")
    return found.astimezone(UTC)


def _in_seconds(moment: datetime) -> str:
    return moment.isoformat(timespec="seconds").replace("+00:00", "Z")


def _read(given: Any, now: datetime, sent: datetime | None) -> tuple[Answer, str | None] | str:
    """An answer and the seal of the question it was given to, or what is wrong with it."""
    if not isinstance(given, dict):
        return "an answer is a set of fields"
    if unknown := given.keys() - {*FIELDS, "at", "seal"}:
        return f"there is no field called {min(unknown)}"
    fields = {name: given[name] for name in FIELDS if given.get(name) is not None}
    for name in ("value", "note", "revision"):  # A text box may give line breaks, which the record has no room for.
        if isinstance(fields.get(name), str):
            fields[name] = " ".join(fields[name].split())
    if fields.get("note") == "":
        del fields["note"]
    if isinstance(fields.get("value"), float) and math.isfinite(fields["value"]):
        fields["value"] = guided.whole(fields["value"])
    try:
        clock = _moment(given["at"])
        # A clock that is wrong must not make an answer win over later ones, or lose to earlier ones.
        fields["at"] = _in_seconds(min(clock + (now - sent) if sent else clock, now))
    except (KeyError, TypeError, ValueError, OverflowError):
        return "`at` must say when it was given, such as 2030-01-31T09:30:15Z"
    fields["by"] = w.PAGE
    tap = json.dumps([clock.isoformat(), *(fields.get(name) for name in ("value", "missed", "note"))])
    fields |= {"clock": _in_seconds(clock), "taps": [hashlib.sha256(tap.encode()).hexdigest()[:8]]}
    if wrong := rules.answer_problem(fields):
        return wrong
    return Answer.of(fields), given.get("seal")


class Writer:
    def __init__(self, answering: Answering, known: Records):
        self._answering, self._records = answering, known
        self._few = anyio.CapacityLimiter(AT_ONCE)

    async def post(self, request: Request, entries: Callable[[], list[Entry]]) -> Response:
        """The host's name has been checked by now, and the rest is in this order. Then comes the record."""
        came = datetime.now(UTC)
        try:
            if self._answering.mode == OFF:
                self._answering.check_reader(request)
            _check_origin(request)
            given, sent = _answers(await _body(request))
            take = partial(self._take, request, given, sent, came, entries)
            return JSONResponse(await anyio.to_thread.run_sync(take, limiter=self._few))
        except Stop as stop:
            return JSONResponse({"code": stop.code, "why": stop.why}, stop.status)

    def _take(
        self,
        request: Request,
        given: list[Any],
        sent: datetime | None,
        came: datetime,
        entries: Callable[[], list[Entry]],
    ) -> dict[str, Any]:
        self._answering.check_reader(request)
        try:
            entry, *others = entries()
        except HTTPException as missing:
            broken = missing.status_code == 503
            raise Stop(409 if broken else 404, "broken" if broken else "gone", missing.detail) from None
        if entry.archived:
            raise Stop(409, "archived", "This is a copy of a finished delivery, so nothing in it can change.")
        if others:
            raise Stop(409, "twice", "Two records have this address. An agent has to rename or remove one first.")
        read = [_read(one, came, sent) for one in given]
        good = [one for one in read if not isinstance(one, str)]
        outcomes: list[changes_guided.Outcome] = []
        held: list[Delivery] = []

        def change(data: store.Data) -> str:
            if (data["repo"], data["delivery"]) != (entry.delivery.repo, entry.delivery.delivery):
                raise Stop(409, "gone", "This delivery has just gone, or has another name now.")
            if "finished" in data:
                raise Stop(409, "finished", "This delivery is finished, so it takes no more answers.")
            size = entry.path.stat().st_size + 2 * sum(len(str(one)) for one in given)
            if size > records.LARGEST:
                raise Stop(409, "full", "This delivery's record is as large as the page can show.")
            outcomes.extend(_put_in(data, good))
            held.append(Delivery.load(data))
            return ""

        try:
            store.update(entry.path, change, stamp=False)
        except store.Broken:
            raise Stop(409, "broken", "The delivery's record is broken. An agent has to mend it first.") from None
        except store.Unfit as unfit:
            log.warning("can't record answers in %s: %s", entry.path, unfit)
            why = "The record is laid out in a way the page can't change. An agent has to mend it first."
            raise Stop(409, "broken", why) from None
        except Refused as refused:
            log.warning("can't record answers in %s: %s", entry.path, refused)
            raise Stop(503, "try-again", f"The answers can't be recorded just now: {refused}") from None
        finally:
            self._records.look_again()
        said = iter(outcomes)
        return {
            "answers": [_told(changes_guided.Outcome(one) if isinstance(one, str) else next(said)) for one in read],
            "file_current": results.is_current(entry.path, held[0]),
        }


def _put_in(data: store.Data, given: list[tuple[Answer, str | None]]) -> list[changes_guided.Outcome]:
    """Records them all. If the record can't be right with them, each goes in alone, so that one can't stop the rest."""
    before = copy.deepcopy(data)
    outcomes = changes_guided.record(data, [answer for answer, _ in given], [seal for _, seal in given])
    if not rules.problems(data):
        return outcomes
    good = before
    for place, (answer, seal) in sorted(enumerate(given), key=lambda item: item[1][0].q is None):
        trial = copy.deepcopy(good)
        [outcomes[place]] = changes_guided.record(trial, [answer], [seal])
        if wrong := rules.problems(trial):
            outcomes[place] = changes_guided.Outcome(f"the record has no room for it: {wrong[0]}")
        else:
            good = trial
    data.clear()
    data.update(good)
    return outcomes


def _told(outcome: changes_guided.Outcome) -> dict[str, Any]:
    if outcome.why:
        return {"state": "refused", "why": outcome.why}
    return {"state": "older" if outcome.older else "saved"}
