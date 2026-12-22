"""Reads and writes YAML so that hand edits, comments and key order survive a change made by the command.

ruamel.yaml keeps comments, but hangs each one on the value *before* it. Adding a line to a step would then land after
the comment that introduces the next step. `keeping_comments` lifts those comments out during a change and puts them
back at the end of the item they followed.
"""

import io
import re
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from ruamel.yaml import YAML
from ruamel.yaml.comments import CommentedMap, CommentedSeq
from ruamel.yaml.emitter import RoundTripEmitter
from ruamel.yaml.error import CommentMark, MarkedYAMLError, YAMLError
from ruamel.yaml.resolver import VersionedResolver
from ruamel.yaml.tokens import CommentToken


class Unreadable(Exception):
    """The text isn't YAML this program can keep intact."""


class _Resolver(VersionedResolver):
    """Takes times as text, so they are written back as they were found."""

    def resolve(self, kind: Any, value: Any, implicit: Any) -> Any:
        tag = super().resolve(kind, value, implicit)
        return self.DEFAULT_SCALAR_TAG if str(tag) == "tag:yaml.org,2002:timestamp" else tag


class _Emitter(RoundTripEmitter):
    """Always starts a list below its key. Left alone, ruamel.yaml can put the first dash on the key's own line."""

    def expect_block_sequence(self) -> None:
        if self.mapping_context and self.column:
            self.no_newline = False
        super().expect_block_sequence()


def _yaml(text: str = "") -> YAML:
    yaml = YAML()
    yaml.Resolver = _Resolver
    yaml.Emitter = _Emitter
    yaml.preserve_quotes = True
    yaml.width = 1 << 20  # Never re-wrap a line.
    dash = re.search(r"^[\w-]+:[ \t]*(?:#.*)?\n(?:[ \t]*(?:#.*)?\n)*( *)- ", text, re.MULTILINE)
    offset = len(dash[1]) if dash else 2
    yaml.indent(mapping=2, sequence=offset + 2, offset=offset)
    return yaml


def parse(text: str) -> CommentedMap:
    try:
        data = _yaml(text).load(text)
    except MarkedYAMLError as error:
        mark = error.problem_mark or error.context_mark
        line = f"line {mark.line + 1}: " if mark else ""
        raise Unreadable(f"{line}{(error.problem or error.context or 'not YAML').splitlines()[0]}") from error
    except (YAMLError, ValueError) as error:
        raise Unreadable(str(error).splitlines()[0]) from error
    if not isinstance(data, CommentedMap):
        raise Unreadable("the file must hold `field: value` lines, starting with `delivery:`")
    _refuse_shared_parts(data)
    return data


def dump(data: CommentedMap, like: str = "") -> str:
    """The text of `data`, with lists indented the way they are in `like`."""
    out = io.StringIO()
    _yaml(like).dump(data, out)
    return out.getvalue()


def plain(value: Any) -> Any:
    """The same data as ordinary dicts, lists and strings."""
    if isinstance(value, dict):
        return {str(k): plain(v) for k, v in value.items()}
    if isinstance(value, list):
        return [plain(v) for v in value]
    return str(value) if isinstance(value, str) else value


def _refuse_shared_parts(data: CommentedMap) -> None:
    """With an anchor and alias, changing one step would silently change another."""
    seen: set[int] = set()
    todo: list[Any] = [data]
    while todo:
        part = todo.pop()
        if id(part) in seen or getattr(part, "merge", None):
            raise Unreadable("anchors (&), aliases (*) and merges (<<) aren't supported. Write the value out in full")
        seen.add(id(part))
        values = part.values() if isinstance(part, dict) else part
        todo += [v for v in values if isinstance(v, dict | list)]


# --- Building and removing parts ---------------------------------------------------------------------------------


def block(**fields: Any) -> CommentedMap:
    """A map with one line per field. `led_by` becomes `led-by`, `for_` becomes `for`, and None is left out."""
    return CommentedMap((k.rstrip("_").replace("_", "-"), v) for k, v in fields.items() if v is not None)


def inline(value: dict[str, Any] | list[Any]) -> CommentedMap | CommentedSeq:
    """A map or list written on one line."""
    made = CommentedMap(value) if isinstance(value, dict) else CommentedSeq(value)
    made.fa.set_flow_style()
    return made


def drop(item: CommentedMap, key: str) -> None:
    """Removes a field, keeping a comment that sits below it."""
    if key not in item:
        return
    keys = list(item)
    tail = _cut_tail(item, key)
    del item[key]
    item.ca.items.pop(key, None)
    if tail and (before := keys.index(key)):
        _put_tail(*_last_leaf(item[keys[before - 1]], item, keys[before - 1]), tail)


# --- Comments ----------------------------------------------------------------------------------------------------


@contextmanager
def keeping_comments(data: CommentedMap) -> Iterator[None]:
    lifted = []
    for name, section in list(data.items()):
        if not isinstance(section, CommentedSeq):
            continue
        tails = [(item, _cut_below(item, section, i)) for i, item in enumerate(section)]
        own = tails.pop()[1] + _cut_end(section) if tails else _cut_tail(data, name)
        lifted.append((name, tails, own))
    yield
    for name, tails, own in lifted:
        section = data[name]  # The change may have put a new list here.
        spare = ""
        places = {id(item): i for i, item in enumerate(section)}
        # Backwards, so a removed item's comment can move to the item before it.
        for item, tail in reversed(tails):
            tail += spare
            spare = ""
            if id(item) in places:
                _put_tail(*_last_leaf(item, section, places[id(item)]), tail)
            else:
                spare = tail
        own = spare + own
        if section:
            _put_tail(*_last_leaf(section[-1], section, len(section) - 1), own)
        else:
            _put_tail(data, name, _cut_opening(data, name) + own)


Leaf = tuple[CommentedMap | CommentedSeq, Any]


def _last_leaf(value: Any, parent: CommentedMap | CommentedSeq, key: Any) -> Leaf:
    """Where ruamel keeps a comment that follows `value`: on the last thing written inside it."""
    while isinstance(value, CommentedMap | CommentedSeq) and value and not value.fa.flow_style():
        parent, key = value, next(reversed(value)) if isinstance(value, CommentedMap) else len(value) - 1
        value = parent[key]
    return parent, key


def _cut_below(value: Any, parent: CommentedMap | CommentedSeq, key: Any) -> str:
    """Takes the lines that follow `value`, wherever ruamel put them: on its last leaf or on a list that ends there."""
    ends = ""
    while isinstance(value, CommentedMap | CommentedSeq) and value and not value.fa.flow_style():
        ends = _cut_end(value) + ends
        parent, key = value, next(reversed(value)) if isinstance(value, CommentedMap) else len(value) - 1
        value = parent[key]
    return _cut_tail(parent, key) + ends


def _cut_end(part: CommentedMap | CommentedSeq) -> str:
    lines = _lines(part.ca.end)
    part.ca.end = []
    return lines


def _lines(tokens: list[CommentToken] | None) -> str:
    return "".join((" " * t.start_mark.column if t.value.strip() else "") + t.value for t in tokens or [])


def _slot(parent: CommentedMap | CommentedSeq) -> int:
    return 2 if isinstance(parent, CommentedMap) else 0


def _cut_tail(parent: CommentedMap | CommentedSeq, key: Any) -> str:
    """Takes the lines below a value, leaving a comment on the same line where it is."""
    held = parent.ca.items.get(key)
    token = held[_slot(parent)] if held else None
    if token is None:
        return ""
    same_line, _, below = token.value.partition("\n")
    if same_line:
        token.value = same_line + "\n"
    else:
        held[_slot(parent)] = None
        if not any(held):
            del parent.ca.items[key]
    return below


def _cut_opening(data: CommentedMap, name: str) -> str:
    """Takes the lines between a list's key and its first item."""
    held = data.ca.items.get(name)
    if not held or not held[3]:
        return ""
    lines = _lines(held[3])
    held[3] = None
    return lines


def _put_tail(parent: CommentedMap | CommentedSeq, key: Any, tail: str) -> None:
    if not tail:
        return
    slot = _slot(parent)
    held = parent.ca.items.setdefault(key, [None] * (4 if slot else 2))
    if held[slot] is None:
        held[slot] = CommentToken("\n" + tail, CommentMark(0), None)
    else:
        held[slot].value = held[slot].value.rstrip("\n") + "\n" + tail
