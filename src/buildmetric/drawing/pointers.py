"""Names and tags written away from what they name, with a thin line (a pointer) running to it: a
small toilet named in the margin, a door tagged beside the plan. The line is followed in the
drawing itself. Nothing here is a reading of its own: a person (or the AI, accepted by a person)
names the space or tags the opening, and this only says what the drawing shows for or against it,
and that the label is that space's or opening's, so that it is not measured once more by itself.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass

from shapely.geometry import LineString, box
from shapely.ops import unary_union

from buildmetric.drawing.models import DrawingExtraction
from buildmetric.drawing.patterns import plain_text, tag_key, written_tag
from buildmetric.drawing.pdf import PageContent, Span
from buildmetric.geometry.edits import space_at
from buildmetric.geometry.models import FloorGeometry

Box = tuple[float, float, float, float]
End = tuple[float, float]

#: Page points: a line that starts this near a text belongs to it.
START_PT = 8.0
#: Two pieces of one pointer (its shelf and its slope) meet within this.
JOIN_PT = 1.0
#: A pointer that ends this near an opening's box points at it.
AT_OPENING_PT = 6.0
#: A shorter line is an underline's tick or an arrow head, a longer one a line of the drawing.
MIN_PT = 6.0
MAX_PT = 350.0
#: A pointer has at most this many straight pieces.
PIECES = 3
#: A name has at most this many words (a note beside the plan has more).
NAME_WORDS = 4


@dataclass(frozen=True)
class Label:
    """A name or tag written outside every space, and the spaces and openings its line runs to
    (none: no line from it was found)."""

    text: str
    box: Box
    to: tuple[str, ...] = ()


def labels(ex: DrawingExtraction, content: PageContent, spans: list[Span]) -> list[Label]:
    """The names and tags that stand outside every space of the plan (``spans``: the texts of
    the part of the page the plan is read from). A tag placed at an opening is left out."""
    g = ex.geometry
    if g is None or not g.spaces:
        return []
    placed = {ex.tags[o.tag_hit].bbox for o in g.openings if o.tag_hit is not None}
    outside = [
        s
        for s in spans
        if _names(s.text) and s.bbox not in placed and space_at(g, s.cx, s.cy) is None
    ]
    if not outside:
        return []
    lines = _Lines(g, content)
    return [Label(s.text, s.bbox, lines.ends_of(s.bbox)) for s in outside]


def place(ex: DrawingExtraction, content: PageContent) -> None:
    """Places the tags and room labels whose line runs to an opening tagged alike, or a space
    named alike, by a person: the label is the opening's or the space's own then, as one written
    at it, and no entry is drafted from the label alone (it would be measured twice)."""
    g = ex.geometry
    if g is None:
        return
    tagged = [o for o in g.openings if o.tag and o.tag_hit is None]
    named = [s for s in g.spaces if s.name and not s.labels and s.kind == "room"]
    if not tagged and not named:
        return
    lines = _Lines(g, content)
    used = {o.tag_hit for o in g.openings if o.tag_hit is not None} | set(g.dismissed_tags)
    for i, hit in enumerate(ex.tags):
        if i in used or not any(tag_key(o.tag or "") == tag_key(hit.tag) for o in tagged):
            continue
        to = lines.ends_of(hit.bbox)
        for o in tagged:
            if o.id in to and o.tag_hit is None and tag_key(o.tag or "") == tag_key(hit.tag):
                o.tag_hit = i
                o.notes.append(f"{hit.tag} is written beside the plan, with a line to it.")
                break
    placed = {i for s in g.spaces for i in s.labels}
    for i, label in enumerate(ex.rooms):
        if i in placed or not label.name:
            continue
        alike = [s for s in named if not s.labels and _words(s.name or "") == _words(label.name)]
        if not alike:
            continue
        to = lines.ends_of(label.bbox)
        if label.name_bbox is not None:
            to = (*to, *lines.ends_of(label.name_bbox))
        for s in alike:
            if s.id in to:
                s.label, s.labels = i, [i]
                s.notes.append(f"{label.name} is written beside the plan, with a line to it.")
                break


def _words(text: str) -> list[str]:
    return re.findall(r"\w+", plain_text(text).casefold())


def _names(text: str) -> bool:
    """Whether a text can be a room's name or an opening's tag."""
    plain = plain_text(text).strip()
    if written_tag(plain.upper().replace(" ", "")):
        return True
    return bool(re.search(r"[^\W\d_]{2}", plain)) and len(plain.split()) <= NAME_WORDS


def names_to(found: list[Label], sid: str) -> list[str]:
    """The texts whose line runs to this space (a name in two lines of text: both)."""
    return [
        label.text
        for label in found
        if sid in label.to and not written_tag(plain_text(label.text).upper().replace(" ", ""))
    ]


def tags_to(found: list[Label], oid: str) -> list[str]:
    """The tags whose line runs to this opening."""
    tags = [
        written_tag(plain_text(label.text).upper().replace(" ", ""))
        for label in found
        if oid in label.to
    ]
    return [t for t in tags if t]


def same_tag(found: list[Label], tag: str) -> list[Label]:
    """The tags written outside the spaces that are this one, with or without a hyphen."""
    return [
        label
        for label in found
        if (t := written_tag(plain_text(label.text).upper().replace(" ", "")))
        and tag_key(t) == tag_key(tag)
    ]


class _Lines:
    """The thin lines of the page, found by their ends."""

    def __init__(self, g: FloorGeometry, content: PageContent) -> None:
        self._g = g
        self._lines: list[tuple[End, End]] = []
        ends = [((s.ax, s.ay), (s.bx, s.by)) for s in content.slopes if not s.dashed]
        ends += [
            ((s.x0, s.y0), (s.x1, s.y1)) for s in content.segments if not s.dashed and not s.filled
        ]
        for a, b in ends:
            if MIN_PT <= max(abs(a[0] - b[0]), abs(a[1] - b[1])) <= MAX_PT:
                self._lines.append((a, b))
        self._at: dict[tuple[int, int], list[int]] = defaultdict(list)
        for i, line in enumerate(self._lines):
            for x, y in line:
                self._at[_cell(x, y)].append(i)
        walls = [box(*w.bbox) for w in g.walls if w.outline is None]
        self._walls = unary_union(walls).buffer(1.0) if walls else None

    def ends_of(self, text: Box) -> tuple[str, ...]:
        """What the lines that start at a text run to, at most ``PIECES`` pieces on."""
        seen: set[int] = set()
        now = list(dict.fromkeys(self._near(text, START_PT)))
        found: dict[str, None] = {}
        for _ in range(PIECES):
            after: list[int] = []
            for i in now:
                if i in seen or self._of_a_wall(i):
                    continue
                seen.add(i)
                for x, y in self._lines[i]:
                    if _gap((x, y), text) <= START_PT:
                        after += self._near((x, y, x, y), JOIN_PT)
                    elif hit := self._shapes_at(x, y):
                        found.update(dict.fromkeys(hit))
                    else:
                        after += self._near((x, y, x, y), JOIN_PT)
            now = after
        return tuple(found)

    def _near(self, area: Box, by: float) -> Iterable[int]:
        x0, y0 = _cell(area[0] - by, area[1] - by)
        x1, y1 = _cell(area[2] + by, area[3] + by)
        for cx in range(x0, x1 + 1):
            for cy in range(y0, y1 + 1):
                for i in self._at.get((cx, cy), ()):
                    if any(_gap(end, area) <= by for end in self._lines[i]):
                        yield i

    def _of_a_wall(self, i: int) -> bool:
        return self._walls is not None and bool(self._walls.covers(LineString(self._lines[i])))

    def _shapes_at(self, x: float, y: float) -> list[str]:
        out = [o.id for o in self._g.openings if _gap((x, y), o.bbox) <= AT_OPENING_PT]
        space = space_at(self._g, x, y)
        return [*out, space.id] if space is not None else out


def _cell(x: float, y: float) -> tuple[int, int]:
    return int(x // 20), int(y // 20)


def _gap(at: End, area: Box) -> float:
    dx = max(area[0] - at[0], at[0] - area[2], 0.0)
    dy = max(area[1] - at[1], at[1] - area[3], 0.0)
    return max(dx, dy)
