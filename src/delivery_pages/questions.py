"""Reads questions as an agent types them, one to a line:

Does the door stick? [Front, Back] (expect no)
How many lamps are lit? (number 0 to 60, expect 1 or more)
What does it show? (pick: Red, Green; expect Red)
What did it say? (text)
Merge PR 12 into main? (ok)
"""

import re
from typing import Any

from . import words as w
from .guided import NUMBER, number
from .store import Refused

Data = dict[str, Any]

HOW = (
    "A question is for yes or no unless it ends with (number), (pick: A, B), (text) or (ok). "
    "Only one for yes or no takes rows, such as: Does it open? [Front, Back] (expect no)"
)
_NUMBER_TYPE = re.compile(rf"number(?: ({NUMBER}) to ({NUMBER}))?(?: ([^\d,;]+))?")


class _Unclear(Exception):
    pass


def read(text: str) -> list[Data]:
    """The questions with their numbers, as the record keeps them."""
    found = []
    for line, words in enumerate(text.splitlines(), 1):
        if not words.strip():
            continue
        try:
            found.append({"id": f"q{len(found) + 1}"} | _question(" ".join(words.split())))
        except _Unclear as unclear:
            raise Refused(f"questions, line {line}: {unclear}. {HOW}") from None
    if not found:
        raise Refused(f"there are no questions. Give one on each line. {HOW}")
    return found


def _question(line: str) -> Data:
    line, given = _last_part(line, "(", ")")
    line, rows = _last_part(line, "[", "]")
    if not line:
        raise _Unclear("there is no question in it")
    if line.endswith((")", "]")):
        raise _Unclear(f"there is one bracket too many at the end of `{line}`. Put it elsewhere in the sentence")
    question: Data = {"text": line}
    if rows is not None:
        question["rows"] = _list(rows, "rows")
    return question | (_type(given) if given is not None else {})


def _last_part(line: str, opening: str, closing: str) -> tuple[str, str | None]:
    """The line without the part in brackets that ends it, and what is in that part."""
    if not line.endswith(closing):
        return line, None
    depth = 0
    for place in range(len(line) - 1, -1, -1):
        depth += (line[place] == closing) - (line[place] == opening)
        if not depth:
            return line[:place].rstrip(), line[place + 1 : -1].strip()
    raise _Unclear(f"a `{closing}` has no `{opening}`")


def _list(text: str, what: str) -> list[str]:
    items = [item.strip() for item in text.split(",")]
    if not all(items):
        raise _Unclear(f"there is an empty place among the {what} in `{text}`")
    return items


def _type(given: str) -> Data:
    if given.startswith("pick:"):
        choices, *more = (part.strip() for part in given.removeprefix("pick:").split(";"))
        return {"pick": _list(choices, "choices")} | _extras(more, given)
    first, *more = (part.strip() for part in re.split("[,;]", given))
    if first in (w.TEXT, w.OK):
        return {"type": first} | _extras(more, given)
    if found := _NUMBER_TYPE.fullmatch(first):
        low, high, unit = found.groups()
        question: Data = {"type": w.NUMBER}
        if low:
            question |= {"min": number(low), "max": number(high)}
        if unit:
            question["unit"] = unit.strip()
        return question | _extras(more, given)
    return _extras([first, *more], given)


def _extras(parts: list[str], given: str) -> Data:
    found: Data = {}
    for part in parts:
        name, _, value = part.partition(" ")
        if name not in ("expect", "suggest") or not value.strip() or name in found:
            raise _Unclear(f"`({given})` isn't clear at `{part}`")
        found[name] = value.strip()
    return found
