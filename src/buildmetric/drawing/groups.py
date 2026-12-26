"""One schedule row for several tags or marks: "C1,C4,C9", "W2/W3", "C6 TO C8".

Each tag gets the row's own values. A cell that starts with a tag and cannot be told for sure
("C1-4") is no row: the schedule names it (``unread``) for a person to enter by hand.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace

from buildmetric.drawing.patterns import plain_text, written_tag
from buildmetric.drawing.pdf import Span

_ONE = r"[A-Z]{1,3}\s?-?\s?\d{1,3}[A-Z]?'?"
#: What stands between two tags of a cell.
_BETWEEN = re.compile(r"\s*(?:[,;&+]|\bAND\b)\s*")
_SIDE_BY_SIDE = re.compile(r"\s*/\s*|(?<=[0-9A-Z'])\s+(?=[A-Z])")
_RANGE = re.compile(rf"({_ONE})\s*(?:\bTO\b\s*(\d{{1,3}})|(?:\bTO\b|-|~)\s*({_ONE}))")
_NUMBERED = re.compile(r"([A-Z]{1,3}-?)(\d{1,3})")
#: No schedule row is for more tags than this; a longer range is something else.
_MAX_RANGE = 40
#: A cell that starts with a tag and goes on, however it says which others it is for.
_STARTS_WITH_TAG = re.compile(rf"({_ONE})(?=[^A-Z0-9'])\s*\S.*")
#: The tags go on in the line below.
_GOES_ON = re.compile(r"(?:[,;&+/]|\bAND|\bTO)\s*$", re.I)


def _plain(text: str) -> str:
    return plain_text(text).strip().upper()


def several_tags(text: str) -> list[str] | None:
    """The tags a schedule cell names together, as printed. None when it names one, or when they
    cannot be told for sure."""
    tags: list[str] = []
    for part in _BETWEEN.split(_plain(text).rstrip(",;&+/ ")):
        ranged = _RANGE.fullmatch(part)
        if ranged:
            run = _run(ranged.group(1), ranged.group(3), ranged.group(2))
            if run is None:
                return None
            tags += run
        elif tags and part.isdigit() and (m := _NUMBERED.fullmatch(tags[-1])):
            tags.append(m.group(1) + part)  # "C1, 2 & 3": the letters written once
        else:
            for name in _SIDE_BY_SIDE.split(part):
                tag = written_tag(name)
                if tag is None:
                    return None
                tags.append(tag)
    return tags if len(tags) > 1 and len(set(tags)) == len(tags) else None


def _run(first: str, last: str | None, number: str | None) -> list[str] | None:
    """The tags from first to last: numbered ones, of the same letters, going up."""
    a = _NUMBERED.fullmatch(written_tag(first) or "")
    b = _NUMBERED.fullmatch(written_tag(last) or "") if last else a
    if a is None or b is None or a.group(1) != b.group(1):
        return None
    low, high = int(a.group(2)), int(number or b.group(2))
    if not low < high <= low + _MAX_RANGE:
        return None
    width = len(a.group(2)) if a.group(2).startswith("0") else 0
    return [f"{a.group(1)}{n:0{width}d}" for n in range(low, high + 1)]


def first_tag(text: str) -> str | None:
    """The tag a cell starts with when it is no single tag ("C1,C4", "C1-4", "C1 (4 NOS)")."""
    text = _plain(text)
    m = _STARTS_WITH_TAG.fullmatch(text)
    return written_tag(m.group(1).strip()) if m and written_tag(text) is None else None


def join_wrapped(spans: list[Span]) -> list[Span]:
    """The texts of a table, with a cell whose tags go on in the line below ("C1,C4," over "C9")
    as one text."""
    out = list(spans)
    for start in sorted((s for s in spans if _goes_on(s)), key=lambda s: s.y0):
        here = next((s for s in out if s is start), None)
        while here is not None and _goes_on(here):
            below = [
                s
                for s in out
                if 0 < s.cy - here.y1 <= 1.6 * start.height
                and min(s.x1, here.x1) > max(s.x0, here.x0)
                and (written_tag(_plain(s.text)) or first_tag(s.text))
            ]
            if not below:
                break
            line = min(below, key=lambda s: s.cy)
            joined = replace(
                here,
                text=f"{here.text} {line.text}",
                x0=min(here.x0, line.x0),
                x1=max(here.x1, line.x1),
                y1=line.y1,
            )
            out = [joined if s is here else s for s in out if s is not line]
            here = joined
    return out


def _goes_on(span: Span) -> bool:
    if not _GOES_ON.search(span.text):
        return False
    return bool(first_tag(span.text) or written_tag(_plain(_GOES_ON.sub("", span.text))))


@dataclass
class RowTags:
    """The rows of one schedule by what their first cell names: which tags each gives, and what a
    person is told of the cells for several."""

    #: Span (id) -> the tags of its row; empty for a cell that cannot be told.
    of: dict[int, list[str]] = field(default_factory=dict)
    #: "'C6 TO C8' as C6, C7, C8" for each row read as several.
    grouped: list[str] = field(default_factory=list)
    unread: list[str] = field(default_factory=list)

    def __contains__(self, span: Span) -> bool:
        return id(span) in self.of

    def settle(self, rows: list[Span]) -> None:
        """Of the rows kept: a tag that has a row of its own is not a range's, and what is said
        of the rows for several."""
        ranges = {id(s) for s in rows if _RANGE.search(_plain(s.text))}
        own = {tag for s in rows if id(s) not in ranges for tag in self.of[id(s)]}
        for span in rows:
            tags = self.of[id(span)]
            if not tags:
                self.unread.append(span.text)
            elif len(tags) > 1:
                aside = [t for t in tags if t in own] if id(span) in ranges else []
                self.of[id(span)] = kept = [t for t in tags if t not in aside]
                said = f"'{span.text}' as {', '.join(kept) or 'none'}"
                if aside:
                    has = "has a row of its own" if len(aside) == 1 else "have rows of their own"
                    said += f" ({', '.join(aside)} {has})"
                self.grouped.append(said)
