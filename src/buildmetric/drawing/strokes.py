"""Text drawn as lines: CAD text in SHX fonts is exported to PDF as short strokes, not as text.

Such text cannot be searched or read from the PDF. This module only finds where it is: rows of
small glyph-sized groups of strokes, with strokes in several directions (or curves), lying along
one line. Reading it is left to a local OCR engine (``ocr.py``), if one is installed; the
drawing never leaves this computer.
"""

from __future__ import annotations

import itertools
import math
import statistics
from collections import Counter
from dataclasses import dataclass

import numpy as np
from shapely import STRtree, box

from buildmetric.drawing.pdf import Mark

#: A stroke of text is no longer than this (points): about 6 mm on paper, a large text height.
TEXT_MAX_PT = 17.0
#: Text this thin (points, about 0.35 mm on paper) is not read: hatching or a line, not text.
TEXT_MIN_PT = 1.0
#: Strokes of one glyph touch: their boxes come this close (points).
TOUCH_PT = 0.1
#: A stroke touching more strokes than this is part of hatching or a dense symbol.
MAX_TOUCHING = 60
#: Glyphs of one string: side by side across most of their height...
ALIGN_SHARE = 0.5
#: ...with a gap along the line of at most this share of the text height (a word space).
GAP_SHARE = 1.0
#: A glyph is not much longer along the line than the text is high ("W", "M").
GLYPH_ASPECT = 1.5
#: Strokes go in at least this many directions (horizontal, vertical, sloping in 30 degree
#: bins), or some are curved: hatching and parallel lines go in one or two.
MIN_DIRECTIONS = 3
#: At least this share of the glyphs have two strokes or more (hatching: one stroke each).
MULTI_STROKE_SHARE = 0.3
#: Letters stand apart: the middle gap between neighbouring glyphs is at least this share of
#: the text height (lettering runs about 0.15-0.4; furniture blocks and hatching touch).
MIN_GAP_SHARE = 0.1
#: A row of more glyphs than this, all alike but one, is a pattern (hatching), not a word.
PATTERN_GLYPHS = 4
MIN_GLYPHS = 2
MIN_STROKES = 4


@dataclass(frozen=True)
class StrokeText:
    """A row of glyphs drawn as lines: one string of text, as far as the strokes tell."""

    x0: float
    y0: float
    x1: float
    y1: float
    #: The row runs up or down the page (text rotated by 90 degrees).
    vertical: bool
    strokes: int
    #: The layer most of its strokes are on ("" in a PDF without layers).
    layer: str

    @property
    def bbox(self) -> tuple[float, float, float, float]:
        return (self.x0, self.y0, self.x1, self.y1)

    @property
    def height(self) -> float:
        """The text height: the row's extent across its direction."""
        return (self.x1 - self.x0) if self.vertical else (self.y1 - self.y0)


@dataclass
class _Glyph:
    x0: float
    y0: float
    x1: float
    y1: float
    members: list[int]


def find_stroke_text(marks: list[Mark], *, skip_layers: set[str] = frozenset()) -> list[StrokeText]:
    """Rows of strokes that look like text. ``skip_layers`` hold walls, doors and the like:
    their short lines (a jamb, a door leaf) are never text."""
    pieces = [
        i
        for i, m in enumerate(marks)
        if m.layer not in skip_layers and max(m.x1 - m.x0, m.y1 - m.y0) <= TEXT_MAX_PT
    ]
    if len(pieces) < MIN_STROKES:
        return []
    glyphs = _glyphs([marks[i] for i in pieces])
    for g in glyphs:
        g.members = [pieces[i] for i in g.members]
    found: list[StrokeText] = []
    used: set[int] = set()
    for vertical in (False, True):
        free = [g for i, g in enumerate(glyphs) if i not in used]
        index = [i for i in range(len(glyphs)) if i not in used]
        for row in _rows(free, vertical):
            text = _as_text([free[i] for i in row], marks, vertical)
            if text is not None:
                found.append(text)
                used.update(index[i] for i in row)
    return found


def _glyphs(marks: list[Mark]) -> list[_Glyph]:
    """Strokes joined where they touch."""
    t = TOUCH_PT
    edges = np.array([(m.x0, m.y0, m.x1, m.y1) for m in marks], dtype=float)
    shapes = box(edges[:, 0] - t, edges[:, 1] - t, edges[:, 2] + t, edges[:, 3] + t)
    pairs = STRtree(shapes).query(shapes)  # boxes: overlapping envelopes is intersecting
    # A stroke touching very many others is in hatching or a dense symbol, never in a letter;
    # it and what touches it are left out (and dense hatching would give millions of pairs).
    dense = np.bincount(pairs[0], minlength=len(marks)) > MAX_TOUCHING
    near_dense = dense.copy()
    near_dense[pairs[1][dense[pairs[0]]]] = True
    keep = (pairs[0] < pairs[1]) & ~near_dense[pairs[0]] & ~near_dense[pairs[1]]
    groups = [g for g in _union(len(marks), pairs[:, keep]) if not near_dense[g[0]]]
    out = []
    for members in groups:
        out.append(
            _Glyph(
                min(marks[i].x0 for i in members),
                min(marks[i].y0 for i in members),
                max(marks[i].x1 for i in members),
                max(marks[i].y1 for i in members),
                members,
            )
        )
    return out


def _rows(glyphs: list[_Glyph], vertical: bool) -> list[list[int]]:
    """Glyphs that stand side by side along one line, joined into rows."""
    if len(glyphs) < MIN_GLYPHS:
        return []

    def across(g: _Glyph) -> tuple[float, float]:
        return (g.x0, g.x1) if vertical else (g.y0, g.y1)

    def along(g: _Glyph) -> tuple[float, float]:
        return (g.y0, g.y1) if vertical else (g.x0, g.x1)

    edges = np.array([(g.x0, g.y0, g.x1, g.y1) for g in glyphs], dtype=float)
    reach = GAP_SHARE * np.maximum(
        edges[:, 2] - edges[:, 0] if vertical else edges[:, 3] - edges[:, 1], 0.5
    )
    if vertical:
        shapes = box(edges[:, 0], edges[:, 1] - reach, edges[:, 2], edges[:, 3] + reach)
    else:
        shapes = box(edges[:, 0] - reach, edges[:, 1], edges[:, 2] + reach, edges[:, 3])
    pairs = STRtree(shapes).query(shapes, predicate="intersects")
    keep = []
    for a, b in zip(pairs[0], pairs[1], strict=True):
        if a >= b:
            continue
        ga, gb = glyphs[a], glyphs[b]
        (a0, a1), (b0, b1) = across(ga), across(gb)
        overlap = min(a1, b1) - max(a0, b0)
        if overlap < ALIGN_SHARE * max(min(a1 - a0, b1 - b0), 0.1):
            continue
        (p0, p1), (q0, q1) = along(ga), along(gb)
        gap = max(p0, q0) - min(p1, q1)
        if gap <= GAP_SHARE * max(a1 - a0, b1 - b0):
            keep.append((a, b))
    edges = np.array(keep, dtype=int).T if keep else np.zeros((2, 0), dtype=int)
    return [row for row in _union(len(glyphs), edges) if len(row) >= MIN_GLYPHS]


def _as_text(glyphs: list[_Glyph], marks: list[Mark], vertical: bool) -> StrokeText | None:
    x0, y0 = min(g.x0 for g in glyphs), min(g.y0 for g in glyphs)
    x1, y1 = max(g.x1 for g in glyphs), max(g.y1 for g in glyphs)
    height = (x1 - x0) if vertical else (y1 - y0)
    if not TEXT_MIN_PT <= height <= TEXT_MAX_PT:
        return None
    if (vertical and (y1 - y0) < (x1 - x0)) or (not vertical and (x1 - x0) < (y1 - y0)):
        return None
    strokes = [i for g in glyphs for i in g.members]
    if len(strokes) < MIN_STROKES:
        return None
    for g in glyphs:
        length = (g.y1 - g.y0) if vertical else (g.x1 - g.x0)
        if length > GLYPH_ASPECT * height:
            return None
    ordered = sorted(glyphs, key=lambda g: g.y0 if vertical else g.x0)
    gaps = [(b.y0 - a.y1) if vertical else (b.x0 - a.x1) for a, b in itertools.pairwise(ordered)]
    if statistics.median(gaps) < MIN_GAP_SHARE * height:
        return None
    shapes = Counter((round(g.x1 - g.x0, 1), round(g.y1 - g.y0, 1), len(g.members)) for g in glyphs)
    if len(glyphs) > PATTERN_GLYPHS and shapes.most_common(1)[0][1] >= len(glyphs) - 1:
        return None
    multi = sum(1 for g in glyphs if len(g.members) >= 2)
    if multi < MULTI_STROKE_SHARE * len(glyphs):
        return None
    curved = any(marks[i].curved for i in strokes)
    if not curved and len({_direction(marks[i]) for i in strokes}) < MIN_DIRECTIONS:
        return None
    layer = Counter(marks[i].layer for i in strokes).most_common(1)[0][0]
    return StrokeText(x0, y0, x1, y1, vertical, len(strokes), layer)


def _direction(m: Mark) -> str:
    """Horizontal, vertical, or a 30 degree bin of a sloping stroke. A mark keeps only its box,
    so a sloping stroke's direction is its box diagonal; rising or falling is not known, and
    both count as one bin (enough to tell a glyph from parallel hatching)."""
    w, h = m.x1 - m.x0, m.y1 - m.y0
    if not m.sloping:
        return "h" if w >= h else "v"
    angle = math.degrees(math.atan2(h, w))
    return f"s{int(angle // 30)}"


def _union(n: int, pairs) -> list[list[int]]:
    """Connected groups of 0..n-1 joined by the index pairs (2 x k array), in numpy: dense
    hatching gives millions of touching pairs."""
    a, b = np.asarray(pairs[0], dtype=np.int64), np.asarray(pairs[1], dtype=np.int64)
    labels = np.arange(n, dtype=np.int64)
    while True:
        low = np.minimum(labels[a], labels[b])
        new = labels.copy()
        np.minimum.at(new, a, low)
        np.minimum.at(new, b, low)
        while True:  # every node takes its label's label, until nothing changes
            jumped = new[new]
            if np.array_equal(jumped, new):
                break
            new = jumped
        if np.array_equal(new, labels):
            break
        labels = new
    order = np.argsort(labels, kind="stable")
    cuts = np.flatnonzero(np.diff(labels[order])) + 1
    return [group.tolist() for group in np.split(order, cuts)] if n else []
