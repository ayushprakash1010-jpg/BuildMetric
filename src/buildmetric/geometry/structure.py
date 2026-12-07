"""Footings and columns read from a structural drawing (a foundation plan, a column layout).

Footings are the closed rectangles on footing layers (the outermost of nested ones: a sloped
footing's top, drawn inside it, is not another footing; dashed lines, such as a PCC bed shown
hidden, are not outlines). Columns are the closed rectangles and circles on column layers; a
drawing with no column layer may draw them as small free-standing squares on a wall layer, which
are read with a finding. Each outline takes the mark written at it (F1, C2) by family and
distance. Sizes are measured on the drawing in millimetres; no quantity is computed here.
"""

from __future__ import annotations

import math
from collections.abc import Iterable

from shapely import LineString, Polygon, unary_union
from shapely.ops import polygonize

from buildmetric.drawing.layers import layers_with
from buildmetric.drawing.pdf import Mark, Segment, Span
from buildmetric.drawing.structural_schedule import is_mark, mark_family, normal_mark
from buildmetric.geometry.floor import _grid
from buildmetric.geometry.models import (
    Box,
    ColumnGeom,
    FootingGeom,
    GridLine,
    StructureGeometry,
)

#: mm: the smallest footing outline read (smaller closed shapes are symbols).
MIN_FOOTING_MM = 300
#: mm: column outlines between these sizes.
COLUMN_MM = (100, 2500)
#: mm: a free-standing square on a wall layer between these sizes, no longer than wide by more
#: than this ratio, is read as a column when no column layer has any.
WALL_COLUMN_MM = (150, 1200)
WALL_COLUMN_ASPECT = 2.5
#: A mark belongs to an outline it is inside, or within this many outline sizes of it.
MARK_REACH = 1.5


def read_structure(
    *,
    segments: list[Segment],
    marks: list[Mark],
    spans: list[Span],
    profile: dict[str, str],
    mm_per_pt: float,
    footing_marks: set[str] = frozenset(),  # type: ignore[assignment]
    column_marks: set[str] = frozenset(),  # type: ignore[assignment]
    exclude: Iterable[Box] = (),
) -> StructureGeometry:
    """``footing_marks`` and ``column_marks`` are the marks of the schedules on the sheet (a
    mark of either family counts for it); ``exclude`` are the schedules' areas."""
    exclude = list(exclude)
    issues: list[str] = []
    footing_layers = layers_with(profile, "footing")
    column_layers = layers_with(profile, "column")

    footing_boxes = _outermost(
        b
        for b in _rectangles(segments, footing_layers, exclude)
        if min(_mm(b, mm_per_pt)) >= MIN_FOOTING_MM
    )
    column_shapes = [
        (b, False)
        for b in _rectangles(segments, column_layers, exclude)
        if _within(_mm(b, mm_per_pt), COLUMN_MM)
    ]
    column_shapes = [(b, c) for b, c in column_shapes if not _contains_other(b, column_shapes)]
    column_shapes += [
        (b, True)
        for b in _circles(marks, column_layers, exclude)
        if _within(_mm(b, mm_per_pt), COLUMN_MM)
    ]
    on_wall = False
    if not column_shapes:
        wall_squares = _free_standing_squares(
            segments, layers_with(profile, "wall"), mm_per_pt, exclude
        )
        if wall_squares:
            column_shapes = [(b, False) for b in wall_squares]
            on_wall = True
            issues.append(
                f"No column layer has columns: {len(wall_squares)} small free-standing "
                "square(s) on wall layers were read as columns. Check them, or give the "
                "column layer its role."
            )

    candidates = [
        s
        for s in spans
        if s.horizontal and is_mark(s.text) and not any(_inside(s.cx, s.cy, z) for z in exclude)
    ]
    footing_tags = _assign(
        footing_boxes,
        [s for s in candidates if _family(s, footing_marks, column_marks) == "footing"],
    )
    column_tags = _assign(
        [b for b, _ in column_shapes],
        [s for s in candidates if _family(s, footing_marks, column_marks) == "column"],
    )

    footings = []
    for i, box in enumerate(sorted(footing_boxes, key=lambda b: (b[1], b[0])), start=1):
        length, breadth = _mm(box, mm_per_pt)
        footings.append(
            FootingGeom(
                id=f"FG{i}",
                bbox=box,
                length_mm=length,
                breadth_mm=breadth,
                tag=footing_tags.get(box),
                layer=",".join(sorted(footing_layers)),
            )
        )
    columns = []
    ordered = sorted(column_shapes, key=lambda bc: (bc[0][1], bc[0][0]))
    for i, (box, circle) in enumerate(ordered, start=1):
        width, depth = _mm(box, mm_per_pt)
        columns.append(
            ColumnGeom(
                id=f"CG{i}",
                bbox=box,
                width_mm=None if circle else width,
                depth_mm=None if circle else depth,
                diameter_mm=round((width + depth) / 2) if circle else None,
                tag=column_tags.get(box),
                on_wall_layer=on_wall,
            )
        )
    untagged = [f.id for f in footings if f.tag is None] + [c.id for c in columns if c.tag is None]
    if untagged:
        issues.append(
            f"{len(untagged)} footing or column outline(s) have no mark near them: their type "
            "is left for you to choose."
        )
    grid = [
        GridLine(label=label, horizontal=horizontal, at_pt=at / mm_per_pt)
        for label, horizontal, at in _grid(segments, spans, profile, mm_per_pt)
    ]
    return StructureGeometry(
        mm_per_pt=mm_per_pt, footings=footings, columns=columns, grid=grid, issues=issues
    )


# ------------------------------------------------------------------------------------------
# Outlines


def _rectangles(segments: list[Segment], layers: set[str], exclude: list[Box]) -> list[Box]:
    """Closed axis-aligned rectangles formed by the solid lines on these layers."""
    lines = [
        LineString([(g.x0, g.y0), (g.x1, g.y1)])
        for g in segments
        if g.layer in layers and not g.dashed and g.length > 0.5
    ]
    if not lines:
        return []
    boxes: list[Box] = []
    for poly in polygonize(unary_union(lines)):
        outline = Polygon(poly.exterior)
        x0, y0, x1, y1 = outline.bounds
        if (x1 - x0) * (y1 - y0) <= 0 or outline.area < 0.97 * (x1 - x0) * (y1 - y0):
            continue  # not a rectangle
        box = (round(x0, 2), round(y0, 2), round(x1, 2), round(y1, 2))
        if any(_inside((x0 + x1) / 2, (y0 + y1) / 2, z) for z in exclude):
            continue
        if not any(_same(box, b) for b in boxes):
            boxes.append(box)
    return boxes


def _circles(marks: list[Mark], layers: set[str], exclude: list[Box]) -> list[Box]:
    """Circles: arc pieces on these layers that touch one another and together make a square
    box (a circle is drawn as four quarter arcs)."""
    arcs = [m for m in marks if m.layer in layers and m.curved]
    groups: list[list[Mark]] = []
    for m in arcs:
        joined = [g for g in groups if any(_touch(m, n) for n in g)]
        merged = [m] + [n for g in joined for n in g]
        groups = [g for g in groups if g not in joined] + [merged]
    out = []
    for g in groups:
        x0, y0 = min(m.x0 for m in g), min(m.y0 for m in g)
        x1, y1 = max(m.x1 for m in g), max(m.y1 for m in g)
        w, h = x1 - x0, y1 - y0
        square = len(g) >= 2 and w > 0 and abs(w - h) <= 0.05 * max(w, h)
        if square and not any(_inside((x0 + x1) / 2, (y0 + y1) / 2, z) for z in exclude):
            out.append((x0, y0, x1, y1))
    return out


def _free_standing_squares(
    segments: list[Segment], layers: set[str], mm_per_pt: float, exclude: list[Box]
) -> list[Box]:
    """Small rectangles on wall layers drawn with four lines of their own (not parts of longer
    wall lines): columns drawn on the wall layer. Found from the lines directly, since walls
    running into a column would split it as a face."""
    lo, hi = (v / mm_per_pt for v in WALL_COLUMN_MM)
    lines = [g for g in segments if g.layer in layers and lo - 0.5 <= g.length <= hi + 0.5]
    horizontal = [g for g in lines if g.horizontal]
    vertical = [g for g in lines if not g.horizontal]
    out: list[Box] = []
    for top in horizontal:
        for bottom in horizontal:
            depth = bottom.y0 - top.y0
            same_span = abs(bottom.x0 - top.x0) <= 0.5 and abs(bottom.x1 - top.x1) <= 0.5
            if not (lo <= depth <= hi) or not same_span:
                continue
            width = top.x1 - top.x0
            if max(width, depth) > WALL_COLUMN_ASPECT * min(width, depth):
                continue
            sides = {
                round(v.x0)
                for v in vertical
                if abs(v.y0 - top.y0) <= 0.5
                and abs(v.y1 - bottom.y0) <= 0.5
                and (abs(v.x0 - top.x0) <= 0.5 or abs(v.x0 - top.x1) <= 0.5)
            }
            if len(sides) < 2:
                continue
            box = (top.x0, top.y0, top.x1, bottom.y0)
            if any(_inside((box[0] + box[2]) / 2, (box[1] + box[3]) / 2, z) for z in exclude):
                continue
            if not any(_same(box, b) for b in out):
                out.append(box)
    return out


def _outermost(boxes: Iterable[Box]) -> list[Box]:
    boxes = list(boxes)
    return [b for b in boxes if not any(o is not b and _encloses(o, b) for o in boxes)]


def _contains_other(box: Box, shapes: list[tuple[Box, bool]]) -> bool:
    return any(o is not box and _encloses(box, o) for o, _ in shapes)


# ------------------------------------------------------------------------------------------
# Marks


def _family(span: Span, footing_marks: set[str], column_marks: set[str]) -> str | None:
    mark = normal_mark(span.text)
    if mark in footing_marks:
        return "footing"
    if mark in column_marks:
        return "column"
    return mark_family(mark)


def _assign(boxes: list[Box], spans: list[Span]) -> dict[Box, str]:
    """Each outline the nearest mark inside it or within reach; each mark to one outline."""
    pairs = []
    for box in boxes:
        x0, y0, x1, y1 = box
        size = max(x1 - x0, y1 - y0)
        for s in spans:
            d = _distance(box, s.cx, s.cy)
            if d <= MARK_REACH * size:
                pairs.append((d, id(s), box, s))
    out: dict[Box, str] = {}
    taken: set[int] = set()
    for _, sid, box, s in sorted(pairs, key=lambda p: (p[0], p[1])):
        if box in out or sid in taken:
            continue
        out[box] = normal_mark(s.text)
        taken.add(sid)
    return out


# ------------------------------------------------------------------------------------------


def _mm(box: Box, mm_per_pt: float) -> tuple[int, int]:
    x0, y0, x1, y1 = box
    return round((x1 - x0) * mm_per_pt), round((y1 - y0) * mm_per_pt)


def _within(size: tuple[int, int], limits: tuple[int, int]) -> bool:
    return all(limits[0] <= v <= limits[1] for v in size)


def _inside(x: float, y: float, box: Box) -> bool:
    return box[0] <= x <= box[2] and box[1] <= y <= box[3]


def _encloses(outer: Box, inner: Box) -> bool:
    return (
        outer[0] <= inner[0] + 0.5
        and outer[1] <= inner[1] + 0.5
        and outer[2] >= inner[2] - 0.5
        and outer[3] >= inner[3] - 0.5
        and not _same(outer, inner)
    )


def _same(a: Box, b: Box, tol: float = 0.5) -> bool:
    return all(abs(p - q) <= tol for p, q in zip(a, b, strict=True))


def _touch(a: Mark, b: Mark, tol: float = 0.5) -> bool:
    return a.x0 <= b.x1 + tol and b.x0 <= a.x1 + tol and a.y0 <= b.y1 + tol and b.y0 <= a.y1 + tol


def _distance(box: Box, x: float, y: float) -> float:
    dx = max(box[0] - x, 0.0, x - box[2])
    dy = max(box[1] - y, 0.0, y - box[3])
    return math.hypot(dx, dy)
