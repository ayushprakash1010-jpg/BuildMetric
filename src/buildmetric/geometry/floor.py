"""Floor geometry from the lines on wall layers.

1. Wall-layer lines are merged per coordinate (horizontal and vertical lines only; sloping wall
   lines are counted and reported, not analysed).
2. Parallel face lines 60-460 mm apart are paired into wall bands, nearest pairs first.
3. Where both faces of a wall break over the same 400-3600 mm stretch, that is an opening.
4. Bands on the same faces are joined across junctions and openings into walls. At an L corner
   the corner square is given to the thicker wall (the horizontal one when both are equally
   thick), at a T junction to the wall running through, so no wall area is counted twice or
   lost, also where the walls were drafted as rectangles overlapping at every junction.
5. Wall, column and opening lines (each opening closed by its face lines) are turned into closed
   faces. A face with a room label is that room; other large faces are unlabelled spaces.
   Lines on edge layers (a railing, the outline of a cut-out or courtyard) and boundary lines
   drawn by a person close a space without being walls: the stretches of a space along them are
   open (no wall finish there), and an area closed by them alone is an open area, not a room.
6. A gap in one face that could not be paired, where a door or window is drawn on a door or
   window layer, is an opening as wide as that drawing (within the gap). Where both faces run
   on unbroken (sill or threshold lines drawn on a wall layer), a door or window drawn inside
   the wall is an opening too. Only drawings inside the wall and door swings reaching its face
   set the width: a chajja beyond the outer face does not.
7. Each door/window tag is given to the nearest opening of its schedule width; the spaces on
   either side of the opening become its rooms.

Everything is in real millimetres (page points x the calibrated scale). The reader proposes;
whatever it cannot resolve is reported as an issue, never dropped.
"""

from __future__ import annotations

import itertools
import re
import statistics
from collections import Counter
from dataclasses import dataclass, field

from shapely import LineString, Point, Polygon, box, make_valid, unary_union
from shapely.ops import linemerge, polygonize

from buildmetric.drawing.layers import layers_with
from buildmetric.drawing.models import RoomLabel, TagHit
from buildmetric.drawing.pdf import Mark, Segment, Span
from buildmetric.geometry.models import (
    PICK_PT,
    FloorGeometry,
    GridLine,
    OpeningGeom,
    SpaceGeom,
    WallGeom,
)

TOL = 3.0  # mm: two lines this close are the same line
JOIN = 5.0  # mm: collinear pieces this close are one line
SNAP = 20.0  # mm: a line that stops this short of another still meets it
THICKNESS = (60.0, 460.0)  # mm: face-to-face distance of a wall
OPENING = (400.0, 3600.0)  # mm: width of a door/window gap
JUNCTION_MAX = 600.0  # mm: a break in one face this short is a wall junction
ALIGN = 40.0  # mm: the two faces of an opening agree within this
PEN_RATIO = 0.6  # a wall-layer line thinner than this share of the heavy pen is not a face
HEAVY_SHARE = 0.6  # ...when the heavy pen draws at least this share of the layer's length
MIN_OVERLAP = 50.0  # mm: shortest wall band, and shortest wall piece kept after junctions
CLUSTER_GAP = 50.0  # mm: door/window drawings closer than this along a wall are one opening
MIN_SPACE_M2 = 0.5
TAG_REACH = 3000.0  # mm: a tag further than this from every opening is not matched
WIDTH_MATCH = 60.0  # mm
PROBE = 150.0  # mm beyond the wall face to find the room on each side
#: mm: a part of a space's bounding box outside the space that is at least this thick is a notch
#: (a column, a recess, a missing corner) and becomes a cut-out; thinner parts are drawing slop
#: (faces a few mm out of line). Whether a notch is deducted is for the rule set and the human.
NOTCH_MIN = 20.0
#: mm: a boundary line drawn by a person is lengthened at each end to the nearest wall, column or
#: edge line this far away (a click a little short of a wall still closes the space).
REACH = 600.0
#: A face with less than this share of its outline along walls, columns or openings is an open
#: area (a courtyard, a cut-out, a step in one), not a room.
OPEN_AREA_WALLED = 0.1
#: mm: a space closed but for gaps narrower than twice this is closed (a line that stops short of
#: the one it meets, two lines side by side leaving a thin channel). No opening is this narrow.
HAIRLINE = 25.0
COMMON_THICKNESS = {75, 100, 110, 115, 125, 150, 200, 225, 230, 250, 300, 345, 350, 375, 450}
_GRID_LABEL = re.compile(r"[A-Z]{1,2}\d{0,2}'?|\d{1,3}'?")


@dataclass
class _Axis:
    horizontal: bool
    at: float
    spans: list[list[float]]


@dataclass
class _Band:
    horizontal: bool
    a: float
    b: float
    lo: float
    hi: float


@dataclass
class _Opening:
    horizontal: bool
    a: float
    b: float
    lo: float
    hi: float
    wall: int | None = None
    #: Indexes of the faces (spaces) on either side.
    spaces: list[int] = field(default_factory=list)
    #: Paired through a T junction (one face's gap runs on along a joining wall).
    junction: bool = False
    #: Found from the door/window drawing on this layer (the faces did not pair).
    layer: str | None = None
    #: Face gaps (face coordinate, from, to) this opening explains: each is closed along its
    #: own face, so the rooms close even where the faces break over different stretches.
    closes: list[tuple[float, float, float]] = field(default_factory=list)
    #: Found from the drawings across wall faces that run on unbroken.
    unbroken: bool = False

    @property
    def rect(self) -> Polygon:
        return _rect(self.horizontal, self.a, self.b, self.lo, self.hi)

    def probes(self) -> tuple[Point, Point]:
        """Points just beyond each face, at the middle of the opening."""
        mid = (self.lo + self.hi) / 2
        reach = (self.b - self.a) / 2 + PROBE
        centre = (self.a + self.b) / 2
        if self.horizontal:
            return Point(mid, centre - reach), Point(mid, centre + reach)
        return Point(centre - reach, mid), Point(centre + reach, mid)


@dataclass(frozen=True)
class _Symbol:
    """One drawing on a door or window layer, in mm: its box, layer and whether it has curves
    (a door swing)."""

    x0: float
    y0: float
    x1: float
    y1: float
    layer: str
    curved: bool


@dataclass(eq=False)
class _Wall:
    horizontal: bool
    a: float
    b: float
    lo: float
    hi: float
    openings: list[int] = field(default_factory=list)

    @property
    def rect(self) -> Polygon:
        return _rect(self.horizontal, self.a, self.b, self.lo, self.hi)


def read_floor(
    *,
    segments: list[Segment],
    spans: list[Span],
    profile: dict[str, str],
    mm_per_pt: float,
    room_labels: list[RoomLabel],
    tags: list[TagHit],
    widths: dict[str, int],
    oblique: dict[str, int] | None = None,
    marks: list[Mark] | None = None,
    boundaries: list[tuple[float, float, float, float]] | None = None,
    added_walls: list[tuple[float, float, float, float, int]] | None = None,
    removed_walls: list[tuple[float, float, float, float]] | None = None,
    removed_openings: list[tuple[float, float]] | None = None,
) -> FloorGeometry:
    """``boundaries`` are lines a person drew to close a space where nothing on the drawing does
    (page points, x0, y0, x1, y1); each is taken as horizontal or vertical.

    ``added_walls`` are walls a person drew (centre line x0, y0, x1, y1 in page points, and the
    thickness in mm); ``removed_walls`` are boxes (page points) round walls a person said are
    not walls. Both change the wall faces before they are paired, so the rooms follow.

    ``removed_openings`` are points (page points) on openings a person said are not openings
    (a passage read as split, a recess's open side): the opening nearest each point is left
    out before the spaces are closed, so the spaces either side join. A tag that would have
    gone to it is set aside (``dismissed_tags``), never moved to another opening."""
    k = mm_per_pt
    issues: list[str] = []
    wall_layers = layers_with(profile, "wall")
    column_layers = layers_with(profile, "column")
    edge_layers = layers_with(profile, "edge")

    sloping = sum(n for layer, n in (oblique or {}).items() if layer in wall_layers)
    if sloping:
        issues.append(
            f"{sloping} sloping line(s) on wall layers were not analysed (only horizontal and "
            "vertical walls are read); measure sloping walls by hand."
        )

    faces_in = _cut_faces([g for g in segments if g.layer in wall_layers], issues)
    wall_lines = [_to_mm(g, k) for g in faces_in]
    column_axes = _merge([_to_mm(g, k) for g in segments if g.layer in column_layers])
    if removed_walls:
        wall_lines = _without_walls(wall_lines, [tuple(v * k for v in b) for b in removed_walls])
    if added_walls:
        barrier = unary_union(_lines(_merge(wall_lines)) + _lines(column_axes))
        wall_lines += _drawn_walls(added_walls, k, barrier)
    wall_axes = _merge(wall_lines)
    columns: list[Polygon] = []
    if column_axes:
        outlines = polygonize(unary_union(_lines(column_axes, SNAP)))
        columns = [p for p in outlines if p.area >= 10_000]  # at least 100 x 100 mm

    bands = _bands(wall_axes)
    openings, unpaired = _openings(wall_axes, bands)
    recesses = _recesses(openings, wall_axes, column_axes, bands)
    if recesses:
        openings = [op for i, op in enumerate(openings) if i not in recesses]
        issues.append(
            f"{len(recesses)} recess(es) in the walls (cupboards, niches) were found; the rooms "
            "around them are not plain rectangles."
        )
    # A gap matters only where a wall band stops at it; collinear jamb lines of two unrelated
    # openings also leave a "gap" between them.
    loose = [g for g in unpaired if _ends_band(g, bands)]
    symbol_layers = layers_with(profile, "door") | layers_with(profile, "window")
    symbols = [
        _Symbol(m.x0 * k, m.y0 * k, m.x1 * k, m.y1 * k, m.layer, m.curved)
        for m in marks or []
        if m.layer in symbol_layers
    ]
    drawn, loose = _drawn_openings(loose, bands, openings, symbols)
    if drawn:
        openings += drawn
        at_gaps = sum(1 for op in drawn if not op.unbroken)
        if at_gaps:
            issues.append(
                f"{at_gaps} opening(s) were found from the door/window layers where the two "
                "wall faces do not line up; check their widths."
            )
        if len(drawn) > at_gaps:
            issues.append(
                f"{len(drawn) - at_gaps} opening(s) were found from the door/window layers "
                "across wall faces that run on unbroken (sill or threshold lines drawn on a wall "
                "layer); check their widths."
            )
    if loose:
        issues.append(
            f"{len(loose)} gap(s) in single wall faces were not recognised as openings "
            "(the two faces do not line up); they are marked on the drawing."
        )
    gone = _picked(openings, removed_openings or [], k)
    gone_openings = [op for i, op in enumerate(openings) if i in gone]
    openings = [op for i, op in enumerate(openings) if i not in gone]
    walls = _walls(bands, openings, columns, wall_axes, issues)

    # Closed faces: wall + column lines, each opening closed along both faces.
    lines = _lines(wall_axes, SNAP) + _lines(column_axes, SNAP)
    closing = []
    for op in openings:
        for at in (op.a, op.b):
            closing.append(_segment(op.horizontal, at, op.lo, op.hi))
        for at, lo, hi in op.closes:
            closing.append(_segment(op.horizontal, at, lo, hi))
    lines += closing
    # Lines that close a space without being walls: edge layers, and boundaries drawn by hand.
    edge_axes = _merge([_to_mm(g, k) for g in segments if g.layer in edge_layers])
    edge_lines = _lines(edge_axes, SNAP)
    by_hand = [_boundary(b, k) for b in boundaries or []]
    short = [b for b in by_hand if b[3] - b[2] < NOTCH_MIN]
    if short:
        issues.append(
            f"{len(short)} boundary line(s) shorter than {NOTCH_MIN:g} mm were left out: draw "
            "each across the whole open side."
        )
    by_hand = [b for b in by_hand if b[3] - b[2] >= NOTCH_MIN]
    hand_lines = []
    if by_hand:
        barrier = unary_union(lines + edge_lines)
        hand_lines = [_segment(*b) for b in _reach(by_hand, barrier)]
        edge_lines += hand_lines
    lines += edge_lines
    # The same lines as drawn, not lengthened at their ends: for the hairline gaps.
    as_drawn = _lines(wall_axes) + _lines(column_axes) + closing + _lines(edge_axes) + hand_lines
    pieces = (
        [w.rect for w in walls]
        + [_rect(b.horizontal, b.a, b.b, b.lo, b.hi) for b in bands]
        + columns
        + [op.rect for op in openings]
    )
    material = unary_union(pieces) if pieces else Polygon()
    faces: list[Polygon] = []
    open_areas: list[Polygon] = []
    if lines:
        joined = unary_union(lines)
        every = list(polygonize(joined))
        faces = [f for f in every if _is_space(f, material)]
        nearly = [f for f in _nearly_closed(unary_union(as_drawn), every) if _is_space(f, material)]
        if nearly:
            faces += nearly
            issues.append(
                f"{len(nearly)} space(s) are closed except for gaps under {2 * HAIRLINE:g} mm in "
                "the drawing (a line that stops just short of the one it meets, or two lines side "
                "by side); they were read as closed. Check their outlines."
            )
    if edge_lines:
        faces, open_areas = _open_areas(faces, material)
        if open_areas:
            issues.append(
                f"{len(open_areas)} area(s) closed only by edge or boundary lines (courtyards, "
                "cut-outs) are open areas, not rooms."
            )

    edges = unary_union(edge_lines) if edge_lines else None
    spaces = _spaces(faces, room_labels, k, issues, edges, material)
    _connect(openings, faces)
    grid = _grid(segments, spans, profile, k)
    wall_out = _wall_models(walls, grid, k)
    opening_out, dismissed = _opening_models(
        openings, walls, faces, tags, widths, k, issues, gone_openings
    )

    for space in spaces:
        if space.label is None:
            continue
        label = room_labels[space.label]
        if space.rectangular and (
            abs(space.length_mm - label.length_mm) > 30
            or abs(space.breadth_mm - label.breadth_mm) > 30
        ):
            space.notes.append(
                f"Label says {label.length_mm} x {label.breadth_mm}; the drawing measures "
                f"{space.length_mm} x {space.breadth_mm}."
            )
    mismatched = [s for s in spaces if s.notes and s.label is not None]
    if mismatched:
        issues.append(
            f"{len(mismatched)} room(s) measure differently from their size label or are not "
            "rectangular; see the room notes."
        )
    unusual = [w for w in wall_out if w.thickness_mm not in COMMON_THICKNESS]
    if unusual:
        issues.append(
            f"{len(unusual)} wall(s) have an unusual thickness "
            f"({', '.join(sorted({str(w.thickness_mm) for w in unusual}))} mm); check them."
        )
    if not wall_axes:
        issues.append("No lines found on the wall layers; check the layer roles.")
    return FloorGeometry(
        mm_per_pt=k,
        walls=wall_out,
        spaces=spaces,
        openings=opening_out,
        grid=[GridLine(label=g[0], horizontal=g[1], at_pt=g[2] / k) for g in grid],
        unexplained_gaps=[_gap_box(g, k) for g in loose],
        open_areas=[tuple(v / k for v in a.bounds) for a in open_areas],
        solids=[tuple(v / k for v in p.bounds) for p in pieces if not p.is_empty],
        dismissed_tags=dismissed,
        removed_openings=[tuple(v / k for v in op.rect.bounds) for op in gone_openings],
        issues=issues,
    )


# -- lines --------------------------------------------------------------------------------------


def _cut_faces(segments: list[Segment], issues: list[str]) -> list[Segment]:
    """The lines of each wall layer that are cut wall faces.

    Drafting convention: walls cut by the plan are drawn with a heavier pen than what is seen
    beyond the cut (beams, column outlines, sills). Where most of a layer's length is drawn
    with one heavy pen, lines much thinner than it are set aside, and the issue says so.
    """
    kept: list[Segment] = []
    for layer in sorted({g.layer for g in segments}):
        lines = [g for g in segments if g.layer == layer]
        by_pen: dict[float, float] = {}
        for g in lines:
            by_pen[round(g.pen, 2)] = by_pen.get(round(g.pen, 2), 0.0) + g.length
        heavy = max(by_pen)
        total = sum(by_pen.values())
        thin = [g for g in lines if g.pen < PEN_RATIO * heavy]
        if heavy > 0 and thin and by_pen[heavy] >= HEAVY_SHARE * total:
            kept += [g for g in lines if g.pen >= PEN_RATIO * heavy]
            issues.append(
                f"Layer {layer}: {len(thin)} thin line(s) (pen under {PEN_RATIO * heavy:.2f} pt) "
                f"were read as lines beyond the cut, not wall faces; the wall faces are drawn "
                f"with a {heavy:.2f} pt pen."
            )
        else:
            kept += lines
    return kept


def _to_mm(g: Segment, k: float) -> tuple[bool, float, float, float]:
    if g.horizontal:
        return (True, g.y0 * k, g.x0 * k, g.x1 * k)
    return (False, g.x0 * k, g.y0 * k, g.y1 * k)


def _merge(segs: list[tuple[bool, float, float, float]]) -> list[_Axis]:
    axes: list[_Axis] = []
    for horizontal in (True, False):
        items = sorted((s for s in segs if s[0] == horizontal), key=lambda s: s[1])
        clusters: list[list[tuple[bool, float, float, float]]] = []
        for s in items:
            if clusters and s[1] - clusters[-1][-1][1] <= TOL:
                clusters[-1].append(s)
            else:
                clusters.append([s])
        for cluster in clusters:
            merged: list[list[float]] = []
            for _, _, lo, hi in sorted(cluster, key=lambda s: s[2]):
                if merged and lo <= merged[-1][1] + JOIN:
                    merged[-1][1] = max(merged[-1][1], hi)
                else:
                    merged.append([lo, hi])
            axes.append(_Axis(horizontal, statistics.median(s[1] for s in cluster), merged))
    return axes


def _segment(horizontal: bool, at: float, lo: float, hi: float) -> LineString:
    return LineString([(lo, at), (hi, at)] if horizontal else [(at, lo), (at, hi)])


def _lines(axes: list[_Axis], extend: float = 0.0) -> list[LineString]:
    """The lines of the axes, each lengthened by ``extend`` at both ends (to close hairline
    gaps where a line stops just short of the one it meets)."""
    return [
        _segment(ax.horizontal, ax.at, lo - extend, hi + extend)
        for ax in axes
        for lo, hi in ax.spans
    ]


def _rect(horizontal: bool, a: float, b: float, lo: float, hi: float) -> Polygon:
    return box(lo, a, hi, b) if horizontal else box(a, lo, b, hi)


def _boundary(
    line: tuple[float, float, float, float], k: float
) -> tuple[bool, float, float, float]:
    """A boundary line drawn by hand (page points), taken as horizontal or vertical, in mm."""
    x0, y0, x1, y1 = (v * k for v in line)
    if abs(x1 - x0) >= abs(y1 - y0):
        return (True, (y0 + y1) / 2, min(x0, x1), max(x0, x1))
    return (False, (x0 + x1) / 2, min(y0, y1), max(y0, y1))


def _without_walls(
    lines: list[tuple[bool, float, float, float]], boxes: list[tuple[float, ...]]
) -> list[tuple[bool, float, float, float]]:
    """The wall-face lines with the faces of each removed wall cut out (lines along the box's
    long side, inside it), and a line across each end of the box: where the removed wall met
    another wall, that wall's face is closed again."""
    out = list(lines)
    for x0, y0, x1, y1 in boxes:
        horizontal = (x1 - x0) >= (y1 - y0)
        a, b, lo, hi = (y0, y1, x0, x1) if horizontal else (x0, x1, y0, y1)
        kept = []
        for line in out:
            line_h, at, l_lo, l_hi = line
            if line_h != horizontal or not a - TOL <= at <= b + TOL or l_hi <= lo or l_lo >= hi:
                kept.append(line)
                continue
            if l_lo < lo - JOIN:
                kept.append((line_h, at, l_lo, lo))
            if l_hi > hi + JOIN:
                kept.append((line_h, at, hi, l_hi))
        kept += [(not horizontal, end, a, b) for end in (lo, hi)]
        out = kept
    return out


def _drawn_walls(
    walls: list[tuple[float, float, float, float, int]], k: float, barrier
) -> list[tuple[bool, float, float, float]]:
    """The face lines of walls drawn by a person (centre line in page points, thickness in mm):
    each taken as horizontal or vertical, lengthened at each end to the wall it was clicked
    near (within REACH), with both faces and both ends."""
    centres = [_boundary((x0, y0, x1, y1), k) for x0, y0, x1, y1, _ in walls]
    out = []
    for (horizontal, at, lo, hi), (*_, thickness) in zip(
        _reach(centres, barrier), walls, strict=True
    ):
        a, b = at - thickness / 2, at + thickness / 2
        out += [(horizontal, a, lo, hi), (horizontal, b, lo, hi)]
        out += [(not horizontal, end, a, b) for end in (lo, hi)]
    return out


def _reach(
    drawn: list[tuple[bool, float, float, float]], barrier
) -> list[tuple[bool, float, float, float]]:
    """Each line lengthened at both ends to the nearest line of ``barrier``, or of another drawn
    line it turns a corner with, within REACH (else by SNAP): a line clicked a little short of a
    wall, or of the line across its end, still meets it."""
    out = []
    for n, (horizontal, at, lo, hi) in enumerate(drawn):
        # Where the drawn lines across this one (reaching it within REACH) cross it.
        across = [
            o_at
            for m, (o_horizontal, o_at, o_lo, o_hi) in enumerate(drawn)
            if m != n and o_horizontal != horizontal and o_lo - REACH <= at <= o_hi + REACH
        ]
        before = _hits(_segment(horizontal, at, lo - REACH, lo + TOL), barrier, horizontal)
        after = _hits(_segment(horizontal, at, hi - TOL, hi + REACH), barrier, horizontal)
        before += [c for c in across if lo - REACH <= c <= lo + TOL]
        after += [c for c in across if hi - TOL <= c <= hi + REACH]
        out.append(
            (
                horizontal,
                at,
                max(before) if before else lo - SNAP,
                min(after) if after else hi + SNAP,
            )
        )
    return out


def _hits(ray: LineString, barrier, horizontal: bool) -> list[float]:
    """Where the ray meets the barrier lines, along the ray."""
    cut = ray.intersection(barrier)
    points = [p for g in getattr(cut, "geoms", [cut]) if not g.is_empty for p in g.coords]
    return [x if horizontal else y for x, y in points]


# -- openings and wall bands -----------------------------------------------------------------


_Gap = tuple[bool, float, float, float]  # horizontal, face coordinate, from, to (mm)


def _openings(axes: list[_Axis], bands: list[_Band]) -> tuple[list[_Opening], list[_Gap]]:
    """Gaps on the two faces of a wall that line up are an opening.

    The ends of the two gaps agree within ALIGN, or one face runs on past the opening into a
    T junction: the extra length of its gap is exactly where another wall meets that face (a
    door beside a junction). The opening is then the part both faces leave open.
    """
    gaps = [
        (ax.horizontal, ax.at, s[1], t[0])
        for ax in axes
        for s, t in itertools.pairwise(ax.spans)
        if OPENING[0] <= t[0] - s[1] <= OPENING[1] + THICKNESS[1]
    ]
    candidates = []
    for i, g in enumerate(gaps):
        for j, h in enumerate(gaps):
            if g[0] != h[0] or not THICKNESS[0] <= h[1] - g[1] <= THICKNESS[1]:
                continue
            lo, hi = max(g[2], h[2]), min(g[3], h[3])
            if not OPENING[0] <= hi - lo <= OPENING[1]:
                continue
            ends: list[float] = []
            for end, inner in ((2, lo), (3, hi)):
                a, b = g[end], h[end]
                if abs(a - b) <= ALIGN:
                    ends.append((a + b) / 2)
                    continue
                # The gap that reaches further out at this end must stop at a joining wall.
                outer = g if (a < b if end == 2 else a > b) else h
                if not _junction(outer, (min(a, b), max(a, b)), bands):
                    break
                ends.append(inner)
            else:
                misfit = abs(g[2] - h[2]) + abs(g[3] - h[3])
                walled = _walled(g, h, (ends[0], ends[1]), bands)
                candidates.append((not walled, misfit, h[1] - g[1], i, j, ends[0], ends[1]))
    used: set[int] = set()
    openings = []
    for *_, i, j, lo, hi in sorted(candidates):
        if i in used or j in used:
            continue
        used |= {i, j}
        g, h = gaps[i], gaps[j]
        aligned = abs(g[2] - h[2]) <= ALIGN and abs(g[3] - h[3]) <= ALIGN
        openings.append(_Opening(g[0], g[1], h[1], lo, hi, junction=not aligned))
    return openings, [g for i, g in enumerate(gaps) if i not in used and g[3] - g[2] <= OPENING[1]]


def _walled(g: _Gap, h: _Gap, span: tuple[float, float], bands: list[_Band]) -> bool:
    """A wall (a band on these two faces, longer than it is thick) runs on beside the opening
    over ``span``. Where one face gap could pair with two others (a 230 wall, and a pier drawn
    against its face beside a window), the opening is in the wall, not between the piers."""
    lo, hi = span
    return any(
        b.horizontal == g[0]
        and abs(b.a - g[1]) <= TOL
        and abs(b.b - h[1]) <= TOL
        and b.hi - b.lo > b.b - b.a + TOL
        and b.hi >= lo - JUNCTION_MAX
        and b.lo <= hi + JUNCTION_MAX
        for b in bands
    )


def _junction(gap: _Gap, span: tuple[float, float], bands: list[_Band]) -> bool:
    """A wall band meets this gap's face exactly over ``span`` (a T junction)."""
    horizontal, at, _, _ = gap
    lo, hi = span
    return any(
        b.horizontal != horizontal
        and abs(b.a - lo) <= ALIGN
        and abs(b.b - hi) <= ALIGN
        and (abs(b.lo - at) <= ALIGN or abs(b.hi - at) <= ALIGN)
        for b in bands
    )


def _recesses(
    openings: list[_Opening], wall_axes: list[_Axis], column_axes: list[_Axis], bands: list[_Band]
) -> set[int]:
    """Openings paired through a junction that lead into a small closed pocket: the mouth of a
    recess (a cupboard or niche in the wall), not a way through it."""
    suspects = [i for i, op in enumerate(openings) if op.junction]
    if not suspects:
        return set()
    lines = _lines(wall_axes, SNAP) + _lines(column_axes, SNAP)
    for op in openings:
        lines += [_segment(op.horizontal, at, op.lo, op.hi) for at in (op.a, op.b)]
    faces = list(polygonize(unary_union(lines)))
    banded = unary_union([_rect(b.horizontal, b.a, b.b, b.lo, b.hi) for b in bands])
    found = set()
    for i in suspects:
        for probe in openings[i].probes():
            face = next((f for f in faces if f.contains(probe)), None)
            if (
                face is not None
                and face.area < MIN_SPACE_M2 * 1e6
                and face.intersection(banded).area < 0.5 * face.area
            ):
                found.add(i)
    return found


def _ends_band(gap: _Gap, bands: list[_Band]) -> bool:
    return _band_at(gap, bands) is not None


def _band_at(gap: _Gap, bands: list[_Band]) -> _Band | None:
    """A wall band that stops at this gap in one of its faces."""
    horizontal, at, lo, hi = gap
    return next(
        (
            b
            for b in bands
            if b.horizontal == horizontal
            and (abs(b.a - at) <= TOL or abs(b.b - at) <= TOL)
            and (abs(b.hi - lo) <= JOIN or abs(b.lo - hi) <= JOIN)
        ),
        None,
    )


def _drawn_openings(
    gaps: list[_Gap],
    bands: list[_Band],
    openings: list[_Opening],
    symbols: list[_Symbol],
) -> tuple[list[_Opening], list[_Gap]]:
    """Openings the wall faces alone do not show, found from the door and window layers.

    1. A gap in one wall face that could not be paired with the other face (the faces do not
       line up, or the gap runs on into a column), where a door or window is drawn: the
       opening is the stretch of the gap those drawings cover, on the faces of the wall the
       gap ends.
    2. Wall faces that run on unbroken across a door or window (sill or threshold lines drawn
       on a wall layer): a group of door/window drawings inside a wall band, where no opening
       was found, is an opening as wide as the group. A group of door swings alone is not
       taken: it may belong to a door in a wall at right angles.

    Only the parts of the drawings inside the wall (frames, glass lines, a leaf across the
    wall) and door swings reaching the wall face set a width; a chajja or sunshade outline
    beyond the outer face, or anything else outside the wall, does not.
    Returns the openings and the gaps still unexplained."""
    found: list[_Opening] = []
    left: list[_Gap] = []
    for gap in gaps:
        horizontal, at, lo, hi = gap
        band = _band_at(gap, bands)
        parts = _symbol_parts(band, lo, hi, symbols) if band else []
        if band is None or not parts:
            left.append(gap)
            continue
        start, end = min(p[0] for p in parts), max(p[1] for p in parts)
        if not OPENING[0] <= end - start <= OPENING[1]:
            left.append(gap)
            continue
        op = _Opening(horizontal, band.a, band.b, start, end, layer=_main_layer(parts))
        same = next((o for o in openings + found if _overlapping(op, o)), None)
        if same is None:  # else already found from the other face of the same wall
            found.append(op)
        (same or op).closes.append((at, lo, hi))

    for band in bands:
        known = [o for o in openings + found if o.horizontal == band.horizontal]
        for start, end, group in _groups(_symbol_parts(band, band.lo, band.hi, symbols)):
            if not any(inside for *_, inside in group):
                continue
            if not OPENING[0] <= end - start <= OPENING[1]:
                continue
            op = _Opening(
                band.horizontal,
                band.a,
                band.b,
                start,
                end,
                layer=_main_layer(group),
                unbroken=True,
            )
            if any(_overlapping(op, o) for o in known):
                continue
            found.append(op)
            known.append(op)
    return found, left


_Part = tuple[float, float, str, bool]  # from, to (along the wall), layer, inside the wall


def _symbol_parts(band: _Band, lo: float, hi: float, symbols: list[_Symbol]) -> list[_Part]:
    """The stretches between ``lo`` and ``hi`` along a wall band that door/window drawings
    cover: a drawing counts when part of it lies inside the band, between its faces (a door
    leaf drawn across the wall counts, though it has no length along it), or when it is a door
    swing (curved) reaching a face."""
    parts: list[_Part] = []
    for s in symbols:
        a0, a1 = (s.y0, s.y1) if band.horizontal else (s.x0, s.x1)  # across the wall
        b0, b1 = (s.x0, s.x1) if band.horizontal else (s.y0, s.y1)  # along it
        inside = a0 < band.b - TOL and a1 > band.a + TOL
        swing = s.curved and a0 <= band.b + SNAP and a1 >= band.a - SNAP
        start, end = max(b0, lo), min(b1, hi)
        if (inside and end >= start) or (swing and end - start > TOL):
            parts.append((start, end, s.layer, inside))
    return parts


def _groups(parts: list[_Part]) -> list[tuple[float, float, list[_Part]]]:
    """Parts along one wall, joined where they overlap or lie within CLUSTER_GAP."""
    groups: list[tuple[float, float, list[_Part]]] = []
    for part in sorted(parts):
        if groups and part[0] <= groups[-1][1] + CLUSTER_GAP:
            start, end, members = groups[-1]
            groups[-1] = (start, max(end, part[1]), [*members, part])
        else:
            groups.append((part[0], part[1], [part]))
    return groups


def _main_layer(parts: list[_Part]) -> str:
    return Counter(layer for _, _, layer, _ in parts).most_common(1)[0][0]


def _overlapping(op: _Opening, other: _Opening) -> bool:
    return op.rect.intersection(other.rect).area > 0.1 * op.rect.area


def _gap_box(gap: _Gap, k: float) -> tuple[float, float, float, float]:
    horizontal, at, lo, hi = gap
    pad = 50.0  # mm, so a gap on one face line is visible
    rect = box(lo, at - pad, hi, at + pad) if horizontal else box(at - pad, lo, at + pad, hi)
    x0, y0, x1, y1 = rect.bounds
    return (x0 / k, y0 / k, x1 / k, y1 / k)


def _bands(axes: list[_Axis]) -> list[_Band]:
    candidates = []
    for horizontal in (True, False):
        order = sorted(
            (i for i, ax in enumerate(axes) if ax.horizontal == horizontal),
            key=lambda i: axes[i].at,
        )
        for p, i in enumerate(order):
            for j in order[p + 1 :]:
                gap = axes[j].at - axes[i].at
                if gap < THICKNESS[0]:
                    continue
                if gap > THICKNESS[1]:
                    break
                for s in axes[i].spans:
                    for t in axes[j].spans:
                        lo, hi = max(s[0], t[0]), min(s[1], t[1])
                        if hi - lo >= MIN_OVERLAP:
                            candidates.append((gap, i, j, lo, hi))
    used: dict[int, list[tuple[float, float]]] = {}
    bands = []
    # Nearest pairs first, but a block no longer than it is thick (a pier drawn against a wall
    # face) leaves a face line it shares with a longer band to that band.
    order = sorted((hi - lo <= gap + TOL, gap, i, j, lo, hi) for gap, i, j, lo, hi in candidates)
    for _, _, i, j, lo, hi in order:
        for piece in _subtract(lo, hi, used.get(i, []) + used.get(j, [])):
            bands.append(_Band(axes[i].horizontal, axes[i].at, axes[j].at, *piece))
            used.setdefault(i, []).append(piece)
            used.setdefault(j, []).append(piece)
    return bands


def _subtract(lo: float, hi: float, used: list[tuple[float, float]]) -> list[tuple[float, float]]:
    pieces = [(lo, hi)]
    for u0, u1 in used:
        nxt = []
        for a, b in pieces:
            if u1 <= a or u0 >= b:
                nxt.append((a, b))
                continue
            if u0 > a:
                nxt.append((a, u0))
            if u1 < b:
                nxt.append((u1, b))
        pieces = nxt
    return [(a, b) for a, b in pieces if b - a >= MIN_OVERLAP]


def _walls(
    bands: list[_Band],
    openings: list[_Opening],
    columns: list[Polygon],
    axes: list[_Axis],
    issues: list[str],
) -> list[_Wall]:
    groups: list[list[_Band]] = []
    for band in sorted(bands, key=lambda b: (b.horizontal, b.a, b.b, b.lo)):
        group = next(
            (
                g
                for g in groups
                if g[0].horizontal == band.horizontal
                and abs(g[0].a - band.a) <= TOL
                and abs(g[0].b - band.b) <= TOL
            ),
            None,
        )
        if group is None:
            groups.append([band])
        else:
            group.append(band)

    walls: list[_Wall] = []
    for group in groups:
        group.sort(key=lambda b: b.lo)
        first = group[0]
        current = _Wall(first.horizontal, first.a, first.b, first.lo, first.hi)
        for band in group[1:]:
            gap_lo, gap_hi = current.hi, band.lo
            inside = [
                i
                for i, op in enumerate(openings)
                if _same_faces(op, current) and op.lo >= gap_lo - ALIGN and op.hi <= gap_hi + ALIGN
            ]
            filled = sum(openings[i].hi - openings[i].lo for i in inside)
            gap_rect = _rect(
                current.horizontal, current.a, current.b, gap_lo, max(gap_hi, gap_lo + 1)
            )
            blocked = any(c.intersection(gap_rect).area > 0.3 * gap_rect.area for c in columns)
            if gap_hi - gap_lo - filled <= JUNCTION_MAX and not blocked:
                current.hi = max(current.hi, band.hi)
                current.openings += inside
            else:
                walls.append(current)
                current = _Wall(band.horizontal, band.a, band.b, band.lo, band.hi)
        walls.append(current)

    # Openings at the end of a wall (a door beside a corner) extend that wall; openings across
    # faces that run on unbroken lie within one.
    for i, op in enumerate(openings):
        if any(i in w.openings for w in walls):
            continue
        for w in walls:
            if not _same_faces(op, w):
                continue
            within = op.lo >= w.lo - ALIGN and op.hi <= w.hi + ALIGN
            after, before = op.lo - w.hi, w.lo - op.hi
            beside = -ALIGN <= after <= JUNCTION_MAX or -ALIGN <= before <= JUNCTION_MAX
            if within or beside:
                w.lo, w.hi = min(w.lo, op.lo), max(w.hi, op.hi)
                w.openings.append(i)
                break

    piers = _piers(walls)
    if piers:
        walls = [w for w in walls if all(w is not p for p in piers)]
        issues.append(
            f"{len(piers)} block(s) no longer than they are thick stand against wall faces "
            "(piers or projections, such as beside window jambs); they are not taken as walls. "
            "If they are brickwork, add them as extra lines."
        )
    _fill_corners(walls, axes)
    walls = _resolve_overlaps(walls, openings, issues)
    for w_index, w in enumerate(walls):
        for i in w.openings:
            openings[i].wall = w_index
    return walls


def _piers(walls: list[_Wall]) -> list[_Wall]:
    """Walls no longer than they are thick, holding no opening, that stand against a face of a
    longer wall (outside it, within its length): piers or projections drawn on the wall layer,
    not walls of their own. A free-standing pillar is kept, and so is a block at the end of a
    wall."""

    def block(w: _Wall) -> bool:
        return w.hi - w.lo <= w.b - w.a + TOL

    def against(w: _Wall, v: _Wall) -> bool:
        x0, y0, x1, y1 = w.rect.bounds
        along, across = ((x0, x1), (y0, y1)) if v.horizontal else ((y0, y1), (x0, x1))
        within = along[0] >= v.lo - TOL and along[1] <= v.hi + TOL
        return within and (abs(across[0] - v.b) <= TOL or abs(across[1] - v.a) <= TOL)

    return [
        w
        for w in walls
        if block(w)
        and not w.openings
        and any(v is not w and not block(v) and against(w, v) for v in walls)
    ]


def _resolve_overlaps(
    walls: list[_Wall], openings: list[_Opening], issues: list[str]
) -> list[_Wall]:
    """Walls drafted as overlapping rectangles each run through the square where they meet.
    The square is kept in one wall only: at an L corner the thicker one (the structural wall
    the thinner one is built against; the horizontal one when both are equally thick), at a
    T junction the wall running through, and at a crossing the vertical wall is split in two.
    A wall that is nothing but such a square is dropped, and so is a piece shorter than
    MIN_OVERLAP left by trimming (drawing slop); their openings move to the wall that now holds
    them. Overlapping parallel walls are only reported."""
    horizontals = [w for w in walls if w.horizontal]
    verticals = [w for w in walls if not w.horizontal]
    dropped: dict[int, _Wall] = {}
    pieces: dict[int, list[_Wall]] = {}
    junctions = 0
    for v in verticals:  # grows as vertical walls are split
        for h in horizontals:
            if id(v) in dropped:
                break
            if id(h) in dropped:
                continue
            on_h, on_v = _covered(h, v), _covered(v, h)
            if on_h is None or on_v is None:
                continue
            junctions += 1
            at_h, at_v = _where(h, on_h), _where(v, on_v)
            if at_v == "whole":
                dropped[id(v)] = v
            elif at_h == "whole":
                dropped[id(h)] = h
            elif at_v == "end" and at_h == "end":
                if v.b - v.a > h.b - h.a + TOL:
                    _trim(h, on_h)
                else:
                    _trim(v, on_v)
            elif at_v == "end":
                _trim(v, on_v)
            elif at_h == "end":
                _trim(h, on_h)
            else:
                piece = _split(v, on_v, openings)
                pieces.setdefault(id(v), []).append(piece)
                verticals.append(piece)

    def emit(w: _Wall) -> list[_Wall]:
        kept = [] if id(w) in dropped else [w]
        for piece in pieces.get(id(w), []):
            kept += emit(piece)
        return kept

    out = [piece for w in walls for piece in emit(w)]
    slivers = [w for w in out if w.hi - w.lo < MIN_OVERLAP]
    out = [w for w in out if w.hi - w.lo >= MIN_OVERLAP]
    _rehost([*dropped.values(), *slivers], out, openings)
    if junctions:
        issues.append(
            f"{junctions} wall junction(s) were drawn inside both walls that meet there; each "
            "junction square is counted once (in the thicker wall at a corner, the horizontal "
            "one if both are equally thick; in the wall running through at a T junction)."
        )
    if slivers:
        issues.append(
            f"{len(slivers)} piece(s) of wall shorter than {MIN_OVERLAP:.0f} mm were left beside "
            "junctions (faces drawn a little past the wall they meet); they are not counted as "
            "walls."
        )
    parallel = sum(
        1
        for i, w in enumerate(out)
        for o in out[i + 1 :]
        if w.horizontal == o.horizontal and _thick_overlap(w.rect.intersection(o.rect))
    )
    if parallel:
        issues.append(
            f"{parallel} pair(s) of parallel walls overlap (a wall drawn over another, or an "
            "inner line read as a face); their overlap may be counted twice: check them."
        )
    return out


def _rehost(lost: list[_Wall], walls: list[_Wall], openings: list[_Opening]) -> None:
    """The openings of walls that were dropped move to the wall now holding them: one on the
    same faces that spans them, else the one their outline overlaps most. An opening left in no
    wall is reported with the openings (see _opening_models)."""
    for gone in lost:
        for i in gone.openings:
            op = openings[i]
            host = next(
                (
                    w
                    for w in walls
                    if _same_faces(op, w) and op.lo >= w.lo - ALIGN and op.hi <= w.hi + ALIGN
                ),
                None,
            )
            if host is None:
                area, host = max(
                    ((w.rect.intersection(op.rect).area, w) for w in walls),
                    key=lambda pair: pair[0],
                    default=(0.0, None),
                )
                host = host if area > 0 else None
            if host is not None and i not in host.openings:
                host.openings.append(i)


def _covered(x: _Wall, y: _Wall) -> tuple[float, float] | None:
    """The stretch of wall x (along its length) that the crossing wall y runs through."""
    lo, hi = max(x.lo, y.a), min(x.hi, y.b)
    return (lo, hi) if hi - lo > TOL and y.lo < x.b - TOL and y.hi > x.a + TOL else None


def _where(w: _Wall, span: tuple[float, float]) -> str:
    at_lo, at_hi = span[0] - w.lo <= TOL, w.hi - span[1] <= TOL
    return "whole" if at_lo and at_hi else "end" if at_lo or at_hi else "middle"


def _trim(w: _Wall, span: tuple[float, float]) -> None:
    if span[0] - w.lo <= TOL:
        w.lo = span[1]
    else:
        w.hi = span[0]


def _split(w: _Wall, span: tuple[float, float], openings: list[_Opening]) -> _Wall:
    """Cuts ``span`` out of the wall; the wall keeps the part before it, the part after it is
    returned. Openings go with the part holding their middle."""
    after = [i for i in w.openings if (openings[i].lo + openings[i].hi) / 2 > span[1]]
    piece = _Wall(w.horizontal, w.a, w.b, span[1], w.hi, openings=after)
    w.hi = span[0]
    w.openings = [i for i in w.openings if i not in after]
    return piece


def _thick_overlap(shape) -> bool:
    if shape.is_empty:
        return False
    x0, y0, x1, y1 = shape.bounds
    return min(x1 - x0, y1 - y0) > TOL


def _same_faces(op: _Opening | _Wall, w: _Wall) -> bool:
    return op.horizontal == w.horizontal and abs(op.a - w.a) <= TOL and abs(op.b - w.b) <= TOL


def _fill_corners(walls: list[_Wall], axes: list[_Axis]) -> None:
    """L corners: extend the horizontal wall over the corner square left by both walls."""
    covered = unary_union([w.rect for w in walls]) if walls else Polygon()
    for h in (w for w in walls if w.horizontal):
        for v in (w for w in walls if not w.horizontal):
            touches_faces = abs(v.lo - h.b) <= TOL or abs(v.hi - h.a) <= TOL
            if not touches_faces:
                continue
            if abs(v.b - h.lo) <= TOL:
                square = box(v.a, h.a, h.lo, h.b)
                if square.area > 0 and covered.intersection(square).area < 0.5 * square.area:
                    h.lo = v.a
            elif abs(v.a - h.hi) <= TOL:
                square = box(h.hi, h.a, v.b, h.b)
                if square.area > 0 and covered.intersection(square).area < 0.5 * square.area:
                    h.hi = v.b


# -- spaces and openings ---------------------------------------------------------------------


def _is_space(face: Polygon, material) -> bool:
    """Large enough, and not mostly wall: a wall body between its two faces is not a space."""
    return face.area >= MIN_SPACE_M2 * 1e6 and face.intersection(material).area < 0.5 * face.area


def _nearly_closed(lines, faces: list[Polygon]) -> list[Polygon]:
    """Spaces that ``faces`` (the areas the lines close exactly) miss because of hairline gaps.

    What no face covers is narrowed by HAIRLINE from every line (as drawn: a line lengthened
    past a corner would bite into the space), so that gaps up to twice that close; each part
    that no longer reaches the outside is widened back by the same amount (square corners stay
    square) and is a space.
    """
    x0, y0, x1, y1 = lines.bounds
    frame = box(x0 - 1000, y0 - 1000, x1 + 1000, y1 + 1000)
    rest = frame.difference(unary_union(faces)) if faces else frame
    narrowed = rest.difference(lines.buffer(HAIRLINE, cap_style="square", join_style="mitre"))
    found = []
    for part in getattr(narrowed, "geoms", [narrowed]):
        if part.is_empty or part.distance(frame.exterior) < HAIRLINE:
            continue
        widened = part.buffer(HAIRLINE, join_style="mitre").intersection(rest)
        pieces = [g for g in getattr(widened, "geoms", [widened]) if isinstance(g, Polygon)]
        if pieces:
            found.append(max(pieces, key=lambda g: g.area))
    return found


def _open_areas(faces: list[Polygon], material) -> tuple[list[Polygon], list[Polygon]]:
    """Faces with (almost) no wall, column or opening along their outline are open areas (a
    courtyard, a cut-out, a step inside one), not rooms. Returns (rooms, open areas)."""
    near = material.buffer(TOL)
    rooms: list[Polygon] = []
    open_areas: list[Polygon] = []
    for face in faces:
        walled = face.exterior.intersection(near).length
        (rooms if walled >= OPEN_AREA_WALLED * face.exterior.length else open_areas).append(face)
    return rooms, open_areas


def _open_pieces(face: Polygon, edges, material) -> list[LineString]:
    """The stretches of the face's outline along edge or boundary lines and away from walls,
    columns and openings: its open sides. Each ends TOL short of the wall it meets."""
    part = face.exterior.intersection(edges.buffer(TOL)).difference(material.buffer(TOL))
    found = [g for g in getattr(part, "geoms", [part]) if isinstance(g, LineString) and g.length]
    if not found:
        return []
    merged = linemerge(found)
    return [g for g in getattr(merged, "geoms", [merged]) if g.length >= NOTCH_MIN]


def _walled_lengths(outline: Polygon, open_pieces: list[LineString]) -> list[int]:
    """The outline's side lengths less their open stretches (each taken TOL longer at both ends,
    up to the walls it meets); sides left shorter than NOTCH_MIN are dropped (wholly open)."""
    out = []
    for p, q in itertools.pairwise(outline.exterior.coords):
        horizontal, vertical = abs(q[1] - p[1]) < 1.0, abs(q[0] - p[0]) < 1.0
        lo, hi = sorted((p[0], q[0]) if horizontal else (p[1], q[1]))
        at = p[1] if horizontal else p[0]
        lost = 0.0
        for piece in open_pieces:
            for a, b in itertools.pairwise(piece.coords):
                if horizontal and abs(a[1] - b[1]) < 1.0 and abs(a[1] - at) <= NOTCH_MIN:
                    lost += _overlap(lo, hi, min(a[0], b[0]) - TOL, max(a[0], b[0]) + TOL)
                elif vertical and abs(a[0] - b[0]) < 1.0 and abs(a[0] - at) <= NOTCH_MIN:
                    lost += _overlap(lo, hi, min(a[1], b[1]) - TOL, max(a[1], b[1]) + TOL)
        walled = Point(p).distance(Point(q)) - lost
        if walled >= NOTCH_MIN:
            out.append(round(walled))
    return out


def _overlap(lo: float, hi: float, a: float, b: float) -> float:
    return max(0.0, min(hi, b) - max(lo, a))


def _spaces(
    faces: list[Polygon],
    labels: list[RoomLabel],
    k: float,
    issues: list[str],
    edges=None,
    material=None,
) -> list[SpaceGeom]:
    label_points = [
        Point((lb.bbox[0] + lb.bbox[2]) / 2 * k, (lb.bbox[1] + lb.bbox[3]) / 2 * k) for lb in labels
    ]
    placed: set[int] = set()
    spaces = []
    for f_index, face in enumerate(faces):
        inside = [i for i, p in enumerate(label_points) if face.contains(p)]
        notes = []
        if len(inside) > 1:
            names = ", ".join(f"{labels[i].name or '?'} {labels[i].text}" for i in inside)
            notes.append(f"{len(inside)} labels in one space ({names}); is a wall missing?")
        label = inside[0] if inside else None
        placed.update(inside)
        x0, y0, x1, y1 = face.bounds
        rectangular = not _notches(face)
        if not rectangular:
            notes.append("Not rectangular: check its area and wall lengths.")
        outline = _tidy_outline(face)
        if outline is None:
            outline = face.simplify(1.0)
            notes.append(
                "Wall lengths are as drawn: steps under "
                f"{NOTCH_MIN:.0f} mm in its faces could not be tidied away; check them."
            )
        opened = _open_pieces(face, edges, material) if edges is not None else []
        if opened:
            lengths = " + ".join(str(round(p.length + 2 * TOL)) for p in opened)
            notes.append(
                f"Open on {len(opened)} stretch(es) ({lengths} mm) along edge or boundary lines: "
                "no wall there, so no wall finish."
            )
        simple = face.simplify(1.0)
        coords = list(simple.exterior.coords)
        inner = face.representative_point()
        spaces.append(
            SpaceGeom(
                id=f"S{f_index + 1}",
                point=(inner.x / k, inner.y / k),
                label=label,
                labels=inside,
                cutouts_mm=[] if rectangular else _cutouts(face),
                name=labels[label].name if label is not None else None,
                polygon=[(x / k, y / k) for x, y in coords],
                holes=[[(x / k, y / k) for x, y in ring.coords] for ring in simple.interiors],
                bbox=(x0 / k, y0 / k, x1 / k, y1 / k),
                area_m2=round(face.area / 1e6, 3),
                length_mm=round(max(x1 - x0, y1 - y0)),
                breadth_mm=round(min(x1 - x0, y1 - y0)),
                rectangular=rectangular,
                edges_mm=_walled_lengths(outline, opened) if opened else _lengths(outline),
                open_mm=[round(p.length + 2 * TOL) for p in opened],
                notes=notes,
            )
        )
    lost = [i for i in range(len(labels)) if i not in placed]
    if lost:
        issues.append(
            f"{len(lost)} room label(s) are not inside any closed space "
            f"({', '.join(labels[i].text for i in lost[:6])}); the walls around them may be open."
        )
    unlabelled = sum(1 for s in spaces if s.label is None)
    if unlabelled:
        issues.append(f"{unlabelled} closed space(s) have no room label (corridors, stairs?).")
    return spaces


def _edges(face: Polygon) -> list[int]:
    """Wall face lengths around a space, with drawing slop tidied away (see _tidy_outline);
    as drawn where that is not possible."""
    return _lengths(_tidy_outline(face) or face.simplify(1.0))


def _lengths(outline: Polygon) -> list[int]:
    points = list(outline.exterior.coords)
    return [round(Point(p).distance(Point(q))) for p, q in itertools.pairwise(points)]


def _tidy_outline(face: Polygon) -> Polygon | None:
    """The space's outline without drawing slop (a face drawn a few mm out of line, which would
    add short edges): x and y coordinates closer than NOTCH_MIN are snapped to the one carrying
    the most wall length. Notches at least NOTCH_MIN deep are kept as drawn.

    Snapping x and y separately can fold a thin sliver of the outline onto itself (a spike, or
    two corners on one point). The outline is then repaired orthogonally: the folded sliver is
    removed and the largest remaining part kept, provided that changes the area by no more than
    moving every face NOTCH_MIN would. Returns None when no such outline exists."""
    coords = list(face.exterior.coords)
    along_x: dict[float, float] = {}  # x of vertical faces -> their length
    along_y: dict[float, float] = {}
    for (x0, y0), (x1, y1) in itertools.pairwise(coords):
        if abs(x1 - x0) < 1.0:
            along_x[x0] = along_x.get(x0, 0.0) + abs(y1 - y0)
        elif abs(y1 - y0) < 1.0:
            along_y[y0] = along_y.get(y0, 0.0) + abs(x1 - x0)
    snap_x = _snap([x for x, _ in coords], along_x)
    snap_y = _snap([y for _, y in coords], along_y)
    snapped = Polygon([(snap_x[x], snap_y[y]) for x, y in coords])
    if not snapped.is_valid:
        repaired = make_valid(snapped)
        parts = [
            g for g in getattr(repaired, "geoms", [repaired]) if isinstance(g, Polygon) and g.area
        ]
        if not parts:
            return None
        snapped = Polygon(max(parts, key=lambda g: g.area).exterior)
    snapped = snapped.simplify(0.5)
    if (
        snapped.is_empty
        or not isinstance(snapped, Polygon)
        or not snapped.is_valid
        or abs(snapped.area - Polygon(face.exterior).area) > NOTCH_MIN * face.exterior.length
    ):
        return None
    return snapped


def _snap(values: list[float], weight: dict[float, float]) -> dict[float, float]:
    """Each value -> the heaviest value of its group (values spanning under NOTCH_MIN)."""
    out: dict[float, float] = {}
    group: list[float] = []
    for v in [*sorted(set(values)), float("inf")]:
        if group and v - group[0] >= NOTCH_MIN:
            best = max(group, key=lambda g: weight.get(g, 0.0))
            out.update(dict.fromkeys(group, best))
            group = []
        group.append(v)
    return out


def _notches(face: Polygon) -> list[Polygon]:
    """The parts of the face's bounding box outside it that are at least NOTCH_MIN thick."""
    rest = box(*face.bounds).difference(face)
    return [
        poly
        for poly in getattr(rest, "geoms", [rest])
        if not poly.is_empty and not poly.buffer(-NOTCH_MIN / 2).is_empty
    ]


def _cutouts(face: Polygon) -> list[tuple[int, int]] | None:
    """The notches of the face (bounding box minus face), as rectangles (longer side first);
    None when a notch is not made of rectangles (a sloping or curved side)."""
    rects: list[tuple[float, float, float, float]] = []
    for poly in _notches(face):
        xs = sorted({x for x, _ in poly.exterior.coords})
        strips = []
        for xa, xb in itertools.pairwise(xs):
            if xb - xa < 1.0:
                continue  # sliver between two nearly equal coordinates
            part = poly.intersection(box(xa, poly.bounds[1] - 1, xb, poly.bounds[3] + 1))
            for piece in getattr(part, "geoms", [part]):
                x0, y0, x1, y1 = piece.bounds if not piece.is_empty else (0, 0, 0, 0)
                if min(x1 - x0, y1 - y0) < NOTCH_MIN:
                    continue  # slop beside the notch
                if box(x0, y0, x1, y1).area - piece.area > NOTCH_MIN * max(x1 - x0, y1 - y0):
                    return None  # sloping edge: not a set of rectangles
                strips.append((x0, y0, x1, y1))
        # Join neighbouring strips that span the same height.
        for x0, y0, x1, y1 in sorted(strips, key=lambda b: (b[1], b[3], b[0])):
            last = rects[-1] if rects else None
            if last and abs(last[1] - y0) < 1 and abs(last[3] - y1) < 1 and abs(last[2] - x0) < 1:
                rects[-1] = (last[0], y0, x1, y1)
            else:
                rects.append((x0, y0, x1, y1))
    out = []
    for x0, y0, x1, y1 in rects:
        w, h = round(x1 - x0), round(y1 - y0)
        out.append((max(w, h), min(w, h)))
    return sorted(out, reverse=True)


def _connect(openings: list[_Opening], faces: list[Polygon]) -> None:
    for op in openings:
        op.spaces = []
        for probe in op.probes():
            hit = next((i for i, f in enumerate(faces) if f.contains(probe)), None)
            if hit is not None and hit not in op.spaces:
                op.spaces.append(hit)


def _picked(openings: list[_Opening], points: list[tuple[float, float]], k: float) -> set[int]:
    """The openings nearest the points (page points) a person clicked, within PICK_PT."""
    found: set[int] = set()
    for x, y in points:
        at = Point(x * k, y * k)
        near = [(op.rect.distance(at), i) for i, op in enumerate(openings)]
        near = [(d, i) for d, i in near if d <= PICK_PT * k]
        if near:
            found.add(min(near, key=lambda n: (n[0], openings[n[1]].rect.centroid.distance(at)))[1])
    return found


def _opening_models(
    openings: list[_Opening],
    walls: list[_Wall],
    faces: list[Polygon],
    tags: list[TagHit],
    widths: dict[str, int],
    k: float,
    issues: list[str],
    gone: list[_Opening] = (),
) -> tuple[list[OpeningGeom], list[int]]:
    """The openings, each with the tag nearest it; and the tags that went to the openings a
    person removed (``gone``), set aside rather than given to another opening."""
    tag_points = [
        Point((t.bbox[0] + t.bbox[2]) / 2 * k, (t.bbox[1] + t.bbox[3]) / 2 * k) for t in tags
    ]
    every = [*openings, *gone]
    candidates = []
    for ti, (tag, point) in enumerate(zip(tags, tag_points, strict=True)):
        for oi, op in enumerate(every):
            distance = op.rect.distance(point)
            if distance > TAG_REACH:
                continue
            width = widths.get(tag.tag)
            mismatch = 0 if width is None or abs(width - (op.hi - op.lo)) <= WIDTH_MATCH else 1
            candidates.append((mismatch, distance, ti, oi))
    tag_of: dict[int, int] = {}
    taken: set[int] = set()
    for _, _, ti, oi in sorted(candidates):
        if ti in taken or oi in tag_of:
            continue
        tag_of[oi] = ti
        taken.add(ti)

    dismissed = sorted(ti for oi, ti in tag_of.items() if oi >= len(openings))
    out = []
    for oi, op in enumerate(openings):
        notes = []
        tag = tags[tag_of[oi]].tag if oi in tag_of else None
        width = round(op.hi - op.lo)
        if op.layer is not None:
            why = (
                "the wall faces run on unbroken here (sill or threshold lines)"
                if op.unbroken
                else "the wall faces do not line up here"
            )
            notes.append(f"Found from the drawing on layer {op.layer}: {why}; check the width.")
        if op.wall is None:
            notes.append(
                "In no wall read from the drawing: choose its wall by hand (brickwork "
                "deductions need it)."
            )
        if tag is None:
            notes.append("No tag found near this opening.")
        elif tag in widths and abs(widths[tag] - width) > WIDTH_MATCH:
            notes.append(f"Schedule width of {tag} is {widths[tag]}; the gap measures {width}.")
        spaces = [f"S{i + 1}" for i in op.spaces]
        if not spaces:
            notes.append("No room found on either side.")
        x0, y0, x1, y1 = op.rect.bounds
        out.append(
            OpeningGeom(
                id=f"O{oi + 1}",
                tag=tag,
                tag_hit=tag_of.get(oi),
                bbox=(x0 / k, y0 / k, x1 / k, y1 / k),
                width_mm=width,
                thickness_mm=_thickness(op.b - op.a),
                wall=f"W{op.wall + 1}" if op.wall is not None else None,
                spaces=spaces,
                notes=notes,
            )
        )
    unmatched_tags = [tags[i].tag for i in range(len(tags)) if i not in taken]
    if gone:
        issues.append(
            f"{len(gone)} opening(s) were removed by hand: the spaces either side are read as "
            f"one{f', and {len(dismissed)} tag(s) near them are set aside' if dismissed else ''}."
        )
    if unmatched_tags:
        issues.append(
            f"{len(unmatched_tags)} tag(s) have no opening found near them "
            f"({', '.join(sorted(set(unmatched_tags)))}); their rooms must be chosen by hand."
        )
    untagged = sum(1 for o in out if o.tag is None)
    if untagged:
        issues.append(f"{untagged} opening(s) in the walls have no tag near them.")
    homeless = sum(1 for o in out if o.wall is None)
    if homeless:
        issues.append(
            f"{homeless} opening(s) are in no wall read from the drawing; their walls must be "
            "chosen by hand."
        )
    return out, dismissed


# -- grid and descriptions -------------------------------------------------------------------


def _grid(
    segments: list[Segment], spans: list[Span], profile: dict[str, str], k: float
) -> list[tuple[str, bool, float]]:
    """Grid lines with their bubble labels: (label, horizontal, coordinate in mm)."""
    grid_layers = layers_with(profile, "grid")
    if not grid_layers:
        return []
    axes = _merge(
        [
            (
                g.horizontal,
                g.y0 if g.horizontal else g.x0,
                g.x0 if g.horizontal else g.y0,
                g.x1 if g.horizontal else g.y1,
            )
            for g in segments
            if g.layer in grid_layers
        ]
    )
    if not axes:
        return []
    longest = max(hi - lo for ax in axes for lo, hi in ax.spans)
    labels = [s for s in spans if _GRID_LABEL.fullmatch(s.text) and s.layer in grid_layers]
    out = []
    for ax in axes:
        lo = min(s[0] for s in ax.spans)
        hi = max(s[1] for s in ax.spans)
        if hi - lo < 0.3 * longest:
            continue
        best = None
        for s in labels:
            near, along = (s.cy, s.cx) if ax.horizontal else (s.cx, s.cy)
            if abs(near - ax.at) > 2 * max(s.height, s.width):
                continue
            beyond = max(lo - along, along - hi)
            if -2 * s.height <= beyond <= 15 * max(s.height, 1.0) and (
                best is None or beyond < best[0]
            ):
                best = (beyond, s.text)
        if best is not None:
            out.append((best[1], ax.horizontal, ax.at * k))
    return out


def _place(grid: list[tuple[str, bool, float]], horizontal: bool, at: float, tol: float):
    """'B' on grid line B, else 'B + 1.25 m' from the nearest one; None without grid lines."""
    found = [(abs(g[2] - at), g) for g in grid if g[1] == horizontal]
    if not found:
        return None
    _, (label, _, line_at) = min(found, key=lambda f: f[0])
    offset = at - line_at
    if abs(offset) <= tol:
        return label
    return f"{label} {'+' if offset > 0 else '-'} {abs(offset) / 1000:.2f} m"


def _wall_models(
    walls: list[_Wall], grid: list[tuple[str, bool, float]], k: float
) -> list[WallGeom]:
    origin_x = min((w.lo if w.horizontal else w.a) for w in walls) if walls else 0.0
    origin_y = min((w.a if w.horizontal else w.lo) for w in walls) if walls else 0.0
    out = []
    for i, w in enumerate(walls):
        thickness = _thickness(w.b - w.a)
        centre = (w.a + w.b) / 2
        along = _place(grid, w.horizontal, centre, (w.b - w.a) / 2 + 60)
        start = _place(grid, not w.horizontal, w.lo, 400)
        end = _place(grid, not w.horizontal, w.hi, 400)
        if along and start and end:
            if " " in along:  # off the grid: name the stretch first, then where it lies
                description = f"Grid no. - {start} to {end}, at {along}"
            else:
                description = f"Grid no. - {along}/{start} to {end}"
        else:
            # No grid: positions from the plan's top-left outer corner (y measured down).
            at0, lo0 = (origin_y, origin_x) if w.horizontal else (origin_x, origin_y)
            description = (
                f"{'Horizontal' if w.horizontal else 'Vertical'} wall "
                f"{(centre - at0) / 1000:.2f} m from the plan's "
                f"{'top' if w.horizontal else 'left'} edge, "
                f"{(w.lo - lo0) / 1000:.2f} to {(w.hi - lo0) / 1000:.2f} m along"
            )
        x0, y0, x1, y1 = w.rect.bounds
        out.append(
            WallGeom(
                id=f"W{i + 1}",
                horizontal=w.horizontal,
                bbox=(x0 / k, y0 / k, x1 / k, y1 / k),
                length_mm=round(w.hi - w.lo),
                thickness_mm=thickness,
                description=description,
                openings=[f"O{j + 1}" for j in w.openings],
            )
        )
    return out


def _thickness(raw: float) -> int:
    """Nearest 5 mm: CAD faces are drawn at the nominal thickness; this removes plot noise."""
    return int(round(raw / 5.0) * 5)
