"""Reads YAML, and changes it by editing the text, so that everything a person wrote stays as they wrote it.

`edit` compares the old data with the new and touches only the lines that differ. Comments, key order, quoting and
blank lines survive because nothing rewrites them, not because something puts them back. Before the new text is handed
over it is read again: if it doesn't hold exactly the new data, or a comment has gone, the edit is refused.
"""

import re
from collections import Counter
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from itertools import takewhile
from typing import Any

from ruamel.yaml import YAML
from ruamel.yaml.error import MarkedYAMLError, YAMLError
from ruamel.yaml.nodes import MappingNode, Node, ScalarNode
from ruamel.yaml.resolver import VersionedResolver

# How new parts are laid out. Lists named here take a line per item, and the items of ONE_LINERS take one line each.
BLOCK_LISTS = ("phases", "steps", "asks", "docs", "updates", "runs", "prs", "revisions", "questions", "answers")
ONE_LINERS = ("updates", "runs", "revisions", "questions", "answers")


class Unreadable(Exception):
    """The text isn't YAML this program can work with."""


class CannotEdit(Exception):
    """The change can't be made to this text without losing something."""


# --- Reading -----------------------------------------------------------------------------------------------------


class _Resolver(VersionedResolver):
    """Takes times as text."""

    def resolve(self, kind: Any, value: Any, implicit: Any) -> Any:
        tag = super().resolve(kind, value, implicit)
        return self.DEFAULT_SCALAR_TAG if str(tag) == "tag:yaml.org,2002:timestamp" else tag


def parse(text: str) -> dict[str, Any]:
    return _read(text)[1]


def _read(text: str) -> tuple[MappingNode, dict[str, Any]]:
    try:
        yaml = YAML(typ="safe", pure=True)
        yaml.Resolver = _Resolver
        root = yaml.compose(text)
        _refuse_shared_parts(root)
        data = yaml.load(text)
    except Unreadable:
        raise
    except MarkedYAMLError as error:
        mark = error.problem_mark or error.context_mark
        line = f"line {mark.line + 1}: " if mark else ""
        raise Unreadable(f"{line}{(error.problem or error.context or 'not YAML').splitlines()[0]}") from error
    except RecursionError as error:
        raise Unreadable("its lists or maps are nested too deeply") from error
    except (YAMLError, ValueError) as error:
        raise Unreadable((str(error).splitlines() or ["not YAML"])[0]) from error
    except Exception as error:  # The YAML library fails in many ways on a value that doesn't fit its tag.
        raise Unreadable("a value doesn't fit the `!!` tag in front of it. Remove the tag") from error
    if not isinstance(root, MappingNode) or not isinstance(data, dict):
        raise Unreadable("the file must hold `field: value` lines, starting with `delivery:`")
    return root, data


def _refuse_shared_parts(root: Node | None) -> None:
    """With an anchor and alias, changing one step would silently change another."""
    for node in _nodes(root):
        if node.anchor or (isinstance(node, ScalarNode) and node.value == "<<" and node.style is None):
            raise Unreadable("anchors (&), aliases (*) and merges (<<) aren't supported. Write the value out in full")


def _nodes(root: Node | None) -> Iterator[Node]:
    """Every node once, in the order of the text."""
    seen: set[int] = set()
    todo = [root] if root is not None else []
    while todo:
        node = todo.pop()
        if id(node) in seen:
            continue
        seen.add(id(node))
        yield node
        if isinstance(node, MappingNode):
            todo += [part for pair in reversed(node.value) for part in reversed(pair)]
        elif not isinstance(node, ScalarNode):
            todo += reversed(node.value)


# --- Writing values ----------------------------------------------------------------------------------------------


def dump(data: dict[str, Any]) -> str:
    """The text of a new file."""
    return "".join(_field(name, value, 0, 2) for name, value in data.items())


def _field(name: str, value: Any, column: int, offset: int) -> str:
    """`name: value` as whole lines, indented to `column`. `offset` is how far a list sits in from its key."""
    margin = " " * column
    if name in BLOCK_LISTS and value:
        return f"{margin}{name}:\n" + "".join(_entry(name, item, column + offset, offset) for item in value)
    return f"{margin}{name}: {_inline(value)}\n"


def _entry(section: str, item: Any, column: int, offset: int) -> str:
    """One item of a list, as whole lines, with its dash at `column`."""
    if not isinstance(item, dict) or section in ONE_LINERS:
        return f"{' ' * column}- {_inline(item)}\n"
    fields = "".join(_field(name, value, column + 2, offset) for name, value in item.items())
    return f"{' ' * column}- {fields[column + 2 :]}"


def _inline(value: Any) -> str:
    if isinstance(value, dict):
        return "{" + ", ".join(f"{name}: {_inline(v)}" for name, v in value.items()) + "}"
    if isinstance(value, list):
        return "[" + ", ".join(map(_inline, value)) + "]"
    return _scalar(value) if isinstance(value, str) else str(value)


_TIME = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\dZ")  # As this program writes it. With seconds, YAML has it as a date.
_LIKE_A_DATE = re.compile(r"\d{4}-\d")
_WORDS_WITH_MEANING = {"true", "false", "null", "yes", "no", "on", "off", "y", "n"}


def _scalar(text: str) -> str:
    """Bare when every YAML reader takes it as text, on its own or inside brackets. Otherwise in single quotes."""
    number_or_date = text[:1].isdigit() and (" " not in text or _LIKE_A_DATE.match(text))
    starts_well = text[:1].isalnum() and (not number_or_date or _TIME.fullmatch(text))
    safe = starts_well and text.lower() not in _WORDS_WITH_MEANING and text == text.strip()
    if safe and not re.search(r":(\s|$)|\s#|[,\[\]{}]", text):
        return text
    return "'" + text.replace("'", "''") + "'"


# --- Editing -----------------------------------------------------------------------------------------------------


def edit(text: str, new: dict[str, Any]) -> str:
    """`text` changed to hold `new`."""
    mark = "\ufeff" if text.startswith("\ufeff") else ""
    windows = "\r\n" in text
    body = text.removeprefix(mark).replace("\r\n", "\n")
    if not body.endswith("\n"):
        body += "\n"
    root, old = _read(body)
    changed = _Edit(body, root)
    changed.change_map(root, old, new)
    result = changed.apply()
    try:
        _verify(result, new, _comments(body, root) - changed.removed_comments())
    except Unreadable as error:
        raise CannotEdit(str(error)) from error
    return mark + (result.replace("\n", "\r\n") if windows else result)


def _verify(text: str, wanted: dict[str, Any], comments: Counter[str]) -> None:
    root, data = _read(text)
    if data != wanted:
        raise CannotEdit("it would not read back the same")
    if lost := comments - _comments(text, root):
        raise CannotEdit(f"it would lose the comment `{next(iter(lost))}`")


def _comments(text: str, root: Node) -> Counter[str]:
    """Every comment. A `#` outside the values can be nothing else."""
    found: Counter[str] = Counter()
    place = 0
    for node in _nodes(root):
        if isinstance(node, ScalarNode):
            start = node.start_mark.index
            if node.style in ("|", ">"):  # A comment may follow the sign that opens a text of many lines.
                start = _line_end(text, start) - 1
            found.update(_comments_between(text, place, start))
            place = max(place, _end(node, text))
    found.update(_comments_between(text, place, len(text)))
    return found


def _comments_between(text: str, start: int, end: int) -> list[str]:
    return [c.strip() for c in re.findall(r"#[^\n]*", text[start:end])]


def _line_start(text: str, place: int) -> int:
    return text.rfind("\n", 0, place) + 1


def _line_end(text: str, place: int) -> int:
    """Just after the line break that ends this line."""
    return text.index("\n", place) + 1


def _end(node: Node, text: str) -> int:
    """Where a value's own text ends. For parts that span lines, YAML's own mark runs on over blanks and comments."""
    while not isinstance(node, ScalarNode) and not node.flow_style:
        last = node.value[-1]
        node = last[1] if isinstance(last, tuple) else last
    start, end = node.start_mark.index, node.end_mark.index
    if isinstance(node, ScalarNode) and node.style in ("|", ">"):
        return start + len(text[start:end].rstrip())
    return end


def _identity(place: int, item: Any) -> Any:
    """What makes an item the same one before and after: its id, session or question, or its place. Text is itself."""
    if isinstance(item, dict):
        if "q" in item:
            return tuple(str(item.get(name)) for name in ("ask", "q", "row", "revision"))
        return item.get("id") or item.get("session") or place
    return item


@dataclass
class _Edit:
    """Collects the cuts and insertions that turn the old data into the new. Places are in the old text."""

    text: str
    root: Node
    pieces: list[tuple[int, int, str]] = field(default_factory=list)
    removed: list[tuple[int, int]] = field(default_factory=list)  # Whole parts that go, with their own comments.

    def apply(self) -> str:
        out, place = [], 0
        for start, end, new in sorted(self.pieces, key=lambda piece: piece[:2]):
            if start < place:
                raise CannotEdit("two changes meet in the same line")
            out += [self.text[place:start], new]
            place = end
        return "".join([*out, self.text[place:]])

    def removed_comments(self) -> Counter[str]:
        spans = [(n.start_mark.index, _end(n, self.text)) for n in _nodes(self.root) if isinstance(n, ScalarNode)]
        found: Counter[str] = Counter()
        for start, end in self.removed:
            place = start
            for first, last in spans:
                if start <= first < end:
                    found.update(_comments_between(self.text, place, first))
                    place = last
            found.update(_comments_between(self.text, place, end))
        return found

    def insert(self, place: int, new: str) -> None:
        self.pieces.append((place, place, new))

    def cut(self, start: int, end: int) -> None:
        self.pieces.append((start, end, ""))
        self.removed.append((start, end))

    def change_value(self, node: Node, old: Any, new: Any, name: str, offset: int) -> None:
        if old == new:
            return
        if isinstance(old, dict) and isinstance(new, dict):
            self.change_map(node, old, new, offset)
        elif isinstance(old, list) and isinstance(new, list):
            self.change_list(node, old, new, name, offset)
        else:
            self.pieces.append((node.start_mark.index, _end(node, self.text), _inline(new)))

    # Maps

    def change_map(
        self, node: MappingNode, old: dict[str, Any], new: dict[str, Any], offset: int | None = None
    ) -> None:
        offset = self.list_offset(node) if offset is None else offset
        added = {name: value for name, value in new.items() if name not in old}
        for place, (key, value) in enumerate(node.value):
            if key.value not in new:
                if not node.flow_style:
                    self.cut_field(key, value)
                elif place == 0 or node.value[place - 1][0].value in new:  # The first of a run of cuts.
                    run = takewhile(lambda pair: pair[0].value not in new, node.value[place:])
                    self.cut_inline(*zip(*node.value, strict=True), place, place + len(list(run)))
            elif not node.flow_style and key.value in BLOCK_LISTS and not old[key.value] and new[key.value]:
                self.open_list(key, value, new[key.value], offset)
            elif old[key.value] and new[key.value] == [] and not value.flow_style:
                self.insert(self.after_colon(key), " []")
                self.change_value(value, old[key.value], [], key.value, offset)
            else:
                self.change_value(value, old[key.value], new[key.value], key.value, offset)
        if not added:
            return
        if node.flow_style:
            words = ", ".join(f"{name}: {_inline(value)}" for name, value in added.items())
            self.insert_inline(node, words)
        else:
            column = node.value[0][0].start_mark.column
            lines = "".join(_field(name, value, column, offset) for name, value in added.items())
            self.insert(_line_end(self.text, _end(node, self.text)), lines)

    def cut_field(self, key: Node, value: Node) -> None:
        start = _line_start(self.text, key.start_mark.index)
        end = _line_end(self.text, max(_end(value, self.text), key.end_mark.index))
        if self.text[start : key.start_mark.index].strip():  # It shares its line with the dash, which stays.
            self.cut(key.start_mark.index, end - 1)
        else:
            self.cut(start, end)

    def after_colon(self, key: Node) -> int:
        return self.text.index(":", key.end_mark.index) + 1

    def list_offset(self, root: MappingNode) -> int:
        """How far this file sets a list in from its key, going by the first list it has."""
        for key, value in root.value:
            if not isinstance(value, ScalarNode | MappingNode) and not value.flow_style and not root.flow_style:
                return (
                    self.dash(value.value[0])
                    - _line_start(self.text, self.dash(value.value[0]))
                    - (key.start_mark.column)
                )
        return 2

    # Lists

    def open_list(self, key: Node, value: Node, items: list[Any], offset: int) -> None:
        """Turns `name: []` into a list with a line per item."""
        self.pieces.append((self.after_colon(key), _end(value, self.text), ""))
        column = key.start_mark.column + offset
        lines = "".join(_entry(key.value, item, column, offset) for item in items)
        self.insert(_line_end(self.text, _end(value, self.text)), lines)

    def change_list(self, node: Node, old: list[Any], new: list[Any], name: str, offset: int) -> None:
        before = [_identity(n, item) for n, item in enumerate(old)]
        after = [_identity(n, item) for n, item in enumerate(new)]
        for what, i, i_end, j, j_end in SequenceMatcher(None, before, after, autojunk=False).get_opcodes():
            if what == "equal":
                for n in range(i_end - i):
                    self.change_value(node.value[i + n], old[i + n], new[j + n], "", offset)
                continue
            if node.flow_style and i < i_end:
                self.cut_inline(node.value, node.value, i, i_end)
            elif i < i_end:
                for item in node.value[i:i_end]:
                    start = _line_start(self.text, self.dash(item))
                    self.cut(start, _line_end(self.text, _end(item, self.text)))
            if j < j_end:
                self.insert_items(node, i, new[j:j_end], name, offset, len(new) > j_end)

    def insert_items(self, node: Node, place: int, items: list[Any], name: str, offset: int, more: bool) -> None:
        """Puts items after the one before `place`, so above any comment that introduces the next one."""
        if node.flow_style:
            words = ", ".join(map(_inline, items))
            if place:
                self.insert(_end(node.value[place - 1], self.text), f", {words}")
            else:
                self.insert(node.start_mark.index + 1, f"{words}, " if more else words)
            return
        first = self.dash(node.value[0])
        column = first - _line_start(self.text, first)
        lines = "".join(_entry(name, item, column, offset) for item in items)
        if place:
            self.insert(_line_end(self.text, _end(node.value[place - 1], self.text)), lines)
        else:
            self.insert(self.line_after_key(first), lines)

    def line_after_key(self, first_dash: int) -> int:
        """Above the comments and blank lines that lead up to a list's first dash."""
        start = _line_start(self.text, first_dash)
        while start:
            above = _line_start(self.text, start - 1)
            line = self.text[above:start].strip()
            if line and not line.startswith("#"):
                break
            start = above
        return start

    def dash(self, item: Node) -> int:
        """An item's dash: on its own line, or alone or before a comment on a line above."""
        start = _line_start(self.text, item.start_mark.index)
        line = self.text[start : item.start_mark.index]
        while not (found := re.match(r"\s*(-)\s*(#|$)", line)):
            if line.strip() and not line.strip().startswith("#"):
                raise CannotEdit(f"no dash was found for line {item.start_mark.line + 1}")
            start, end = _line_start(self.text, start - 1), start
            line = self.text[start:end]
        return start + found.start(1)

    # Inside brackets

    def insert_inline(self, node: MappingNode, words: str) -> None:
        if node.value:
            self.insert(_end(node.value[-1][1], self.text), f", {words}")
        else:
            self.insert(node.start_mark.index + 1, words)

    def cut_inline(self, starts: Sequence[Node], ends: Sequence[Node], first: int, stop: int) -> None:
        """Cuts parts `first` up to `stop`, with one comma each. A comment by a comma makes `_verify` refuse."""
        for n in range(first, stop):
            self.cut(starts[n].start_mark.index, _end(ends[n], self.text))
        for n in range(first if first else 1, stop if first else min(stop + 1, len(starts))):
            self.pieces.append((_end(ends[n - 1], self.text), starts[n].start_mark.index, ""))
