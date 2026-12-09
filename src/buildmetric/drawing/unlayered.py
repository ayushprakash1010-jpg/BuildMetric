"""Pages without CAD layers: the lines are sorted by how they are drawn.

A CAD plot without layers still follows drafting conventions:

- cut walls are drawn with the heaviest pen, as two parallel faces a wall's thickness apart,
  closed at their ends;
- what is seen beyond or above the cut (beams, lofts) is drawn dashed, the rest (furniture,
  dimensions, hatching) with thinner pens;
- columns are small filled rectangles;
- a door swing is an open arc;
- a window is drawn with thin lines in the gap between two pieces of wall.

Each group becomes a layer of its own, named "(no layer) ...", with a role. The geometry reader
then works as for a layered PDF, and a person can change a group's role under Layers. Nothing
here is a quantity; it only decides which lines are read as what.
"""

from __future__ import annotations

import statistics
from collections import Counter
from dataclasses import dataclass, field, replace

from shapely import LineString, unary_union
from shapely import box as shape_box
from shapely.ops import polygonize

from buildmetric.drawing.pdf import Mark, Segment

WALLS = "(no layer) walls"
COLUMNS = "(no layer) columns"
DOOR_SWINGS = "(no layer) door swings"
WINDOWS = "(no layer) windows"
HEAVY = "(no layer) heavy lines, unpaired"
THIN = "(no layer) thin lines"
DASHED = "(no layer) dashed lines"
FRAME = "(no layer) sheet frame"
ROLES = {
    WALLS: "wall",
    COLUMNS: "column",
    DOOR_SWINGS: "door",
    WINDOWS: "window",
    HEAVY: "other",
    THIN: "other",
    DASHED: "other",
    FRAME: "other",
}

THICKNESS_MM = (60.0, 460.0)  # face-to-face distance of a wall
MIN_OVERLAP_MM = 50.0  # two faces run side by side at least this far
PEN_RATIO = 0.6  # a line thinner than this share of the heavy pen is not a wall face
PEN_SHARE = 0.1  # a pen counts as "the heavy pen" when it draws this share of the length
COLUMN_MM = (150.0, 1500.0)  # side of a filled rectangle that is a column
DASH_MAX_MM = 600.0  # the pieces of a dashed line exploded into separate lines...
DASH_GAP_MAX_MM = 400.0  # ...with gaps shorter than any door or window
DASH_MIN_PIECES = 4
FRAME_EDGE = 0.06  # a line this close to the paper edge (share of the page)...
FRAME_LENGTH = 0.4  # ...and at least this long (share of the page) is the sheet frame
TOUCH_PT = 0.6  # two lines this close (points) touch
SAME_LINE_PT = 0.05  # collinear: across their direction, two lines are this close (points)


@dataclass
class Sorted:
    segments: list[Segment]
    marks: list[Mark]
    roles: dict[str, str]
    #: Lines per group, for the finding.
    counts: dict[str, int] = field(default_factory=dict)
    heavy_pen: float = 0.0
    #: Sloping lines drawn with the heavy pen: perhaps sloping walls, which are not read.
    sloping_heavy: int = 0

    def finding(self) -> str:
        n = self.counts
        pen = f"pen {self.heavy_pen:.2f} pt and heavier" if self.heavy_pen else "all pens alike"
        return (
            "This page has no CAD layers, so the reader sorted its lines by how they are drawn "
            f"(unlayered mode): {n.get(WALLS, 0)} wall face line(s) ({pen}, in parallel pairs "
            f"{THICKNESS_MM[0]:g}-{THICKNESS_MM[1]:g} mm apart, with their ends), "
            f"{n.get(COLUMNS, 0)} column line(s) (small filled rectangles), "
            f"{n.get(DOOR_SWINGS, 0)} door swing(s) (open arcs), {n.get(WINDOWS, 0)} window "
            f"line(s) (thin lines in wall gaps); {n.get(HEAVY, 0)} heavy unpaired, "
            f"{n.get(THIN, 0)} thin, {n.get(DASHED, 0)} dashed and {n.get(FRAME, 0)} sheet-frame "
            "line(s) were set aside. Check the walls and rooms; under Layers each group can be "
            "given another role. A title block or legend drawn with lines can be read as walls: "
            "crop the plan region if it is."
        ) + (
            f" {self.sloping_heavy} sloping line(s) drawn with the wall pen were not analysed "
            "(only horizontal and vertical walls are read); measure sloping walls by hand."
            if self.sloping_heavy
            else ""
        )


def sort_lines(
    segments: list[Segment],
    marks: list[Mark],
    mm_per_pt: float,
    *,
    page_size: tuple[float, float],
    keep_out: list[tuple[float, float, float, float]] = (),
) -> Sorted:
    """Gives every line and mark of an unlayered page a "(no layer) ..." layer.

    ``keep_out`` boxes (a schedule table, text drawn as strokes) hold no walls: their lines are
    thin lines whatever their pen.
    """
    k = mm_per_pt
    layer_of: dict[int, str] = {}
    width, height = page_size

    def inside(g: Segment) -> bool:
        return any(
            x0 <= g.x0 and g.x1 <= x1 and y0 <= g.y0 and g.y1 <= y1 for x0, y0, x1, y1 in keep_out
        )

    for i, g in enumerate(segments):
        if _frame(g, width, height):
            layer_of[i] = FRAME
        elif inside(g):
            layer_of[i] = THIN
    dashed = {i for i, g in enumerate(segments) if g.dashed} | exploded_dashes(segments, k)
    for i in dashed:
        layer_of.setdefault(i, DASHED)

    columns = _column_lines(segments, k, layer_of)
    for i in columns:
        layer_of[i] = COLUMNS

    free = [i for i in range(len(segments)) if i not in layer_of]
    heavy_pen = _heavy_pen([segments[i] for i in free])
    if heavy_pen:
        candidates = [i for i in free if segments[i].pen >= PEN_RATIO * heavy_pen]
    else:
        candidates = list(free)
    faces = _paired(segments, candidates, k)
    caps = _end_caps(segments, [i for i in candidates if i not in faces], faces, k)
    for i in faces | caps:
        layer_of[i] = WALLS
    heavy = set(candidates)
    windows = _window_lines(segments, [i for i in free if i not in layer_of], faces, k)
    for i in windows:
        layer_of[i] = WINDOWS
    for i in range(len(segments)):
        layer_of.setdefault(i, HEAVY if i in heavy else THIN)

    sorted_segments = [replace(g, layer=layer_of[i]) for i, g in enumerate(segments)]
    by_box = {_key(_box(g)): g.layer for g in sorted_segments}
    window_boxes = [_box(segments[i]) for i in windows]
    sorted_marks = [_mark_layer(m, by_box, window_boxes, heavy_pen) for m in marks]
    counts = Counter(layer_of.values())
    counts[DOOR_SWINGS] = sum(1 for m in sorted_marks if m.layer == DOOR_SWINGS)
    used = {g.layer for g in sorted_segments} | {m.layer for m in sorted_marks}
    return Sorted(
        segments=sorted_segments,
        marks=sorted_marks,
        roles={name: role for name, role in ROLES.items() if name in used},
        counts=dict(counts),
        heavy_pen=heavy_pen,
        sloping_heavy=sum(
            1 for m in marks if m.sloping and heavy_pen and m.pen >= PEN_RATIO * heavy_pen
        ),
    )


def is_unlayered(segments: list[Segment], marks: list[Mark]) -> bool:
    return (
        bool(segments or marks)
        and not any(g.layer for g in segments)
        and not any(m.layer for m in marks)
    )


def exploded_dashes(segments: list[Segment], mm_per_pt: float) -> set[int]:
    """Lines that are the pieces of a dashed line exported as separate lines: at least
    DASH_MIN_PIECES collinear pieces of about one length, each shorter than DASH_MAX_MM, with
    gaps shorter than any opening between them."""
    k = mm_per_pt
    rows: dict[tuple[bool, float], list[int]] = {}
    for i, g in enumerate(segments):
        at = g.y0 if g.horizontal else g.x0
        rows.setdefault((g.horizontal, round(at, 1)), []).append(i)
    found: set[int] = set()
    for (horizontal, _), members in rows.items():
        span = [
            (segments[i].x0 if horizontal else segments[i].y0, i)
            for i in members
            if segments[i].length * k <= DASH_MAX_MM
        ]
        span.sort()
        run: list[int] = []
        for _, i in span:
            if run and not _next_dash(segments[run[-1]], segments[i], horizontal, k):
                found |= _dash_run(segments, run)
                run = []
            run.append(i)
        found |= _dash_run(segments, run)
    return found


def _next_dash(prev: Segment, g: Segment, horizontal: bool, k: float) -> bool:
    gap = (g.x0 - prev.x1) if horizontal else (g.y0 - prev.y1)
    return gap > 0.1 and gap * k < DASH_GAP_MAX_MM


def _dash_run(segments: list[Segment], run: list[int]) -> set[int]:
    if len(run) < DASH_MIN_PIECES:
        return set()
    lengths = [segments[i].length for i in run]
    typical = statistics.median(lengths)
    alike = sum(1 for n in lengths if abs(n - typical) <= 0.15 * typical)
    return set(run) if alike >= DASH_MIN_PIECES - 1 else set()


def _frame(g: Segment, width: float, height: float) -> bool:
    if g.horizontal:
        near = min(g.y0, height - g.y0) <= FRAME_EDGE * height
        return near and g.length >= FRAME_LENGTH * width
    near = min(g.x0, width - g.x0) <= FRAME_EDGE * width
    return near and g.length >= FRAME_LENGTH * height


def _heavy_pen(lines: list[Segment]) -> float:
    """The heaviest pen that draws a fair share of the lines (0 when the pens do not differ or
    the PDF does not say)."""
    by_pen: Counter[float] = Counter()
    for g in lines:
        by_pen[round(g.pen, 2)] += g.length
    total = sum(by_pen.values())
    if not total:
        return 0.0
    shared = [pen for pen, length in by_pen.items() if length >= PEN_SHARE * total]
    heavy = max(shared, default=0.0)
    if not heavy or all(pen >= PEN_RATIO * heavy for pen in by_pen):
        return 0.0
    return heavy


def _column_lines(segments: list[Segment], k: float, taken: dict[int, str]) -> set[int]:
    """Sides of small filled rectangles."""
    filled = [i for i, g in enumerate(segments) if i not in taken and g.filled]
    if not filled:
        return set()
    lines = unary_union([_line(segments[i]) for i in filled])
    boxes = []
    for face in polygonize(lines):
        x0, y0, x1, y1 = face.bounds
        w, h = (x1 - x0) * k, (y1 - y0) * k
        rectangular = face.area >= 0.95 * (x1 - x0) * (y1 - y0)
        if rectangular and all(COLUMN_MM[0] <= v <= COLUMN_MM[1] for v in (w, h)):
            boxes.append(shape_box(x0, y0, x1, y1).exterior.buffer(TOUCH_PT))
    if not boxes:
        return set()
    outline = unary_union(boxes)
    return {i for i in filled if outline.contains(_line(segments[i]))}


def _paired(segments: list[Segment], candidates: list[int], k: float) -> set[int]:
    """Candidates with a parallel candidate a wall's thickness away, running beside it.

    Collinear pieces that meet are taken as one line first: CAD splits a wall outline wherever
    another wall joins it, and the piece at a corner has no partner of its own."""
    lo_gap, hi_gap = THICKNESS_MM[0] / k, THICKNESS_MM[1] / k
    overlap_min = MIN_OVERLAP_MM / k
    found: set[int] = set()
    for horizontal in (True, False):
        runs = _runs(segments, [i for i in candidates if segments[i].horizontal == horizontal])
        for n, (at, lo, hi, members) in enumerate(runs):
            for at2, lo2, hi2, others in runs[n + 1 :]:
                if at2 - at > hi_gap:
                    break
                if at2 - at < lo_gap:
                    continue
                if min(hi, hi2) - max(lo, lo2) >= overlap_min:
                    found.update(members)
                    found.update(others)
    return found


def _runs(
    segments: list[Segment], members: list[int]
) -> list[tuple[float, float, float, list[int]]]:
    """Collinear lines of one direction joined where they meet: (at, from, to, lines), sorted
    by where they are across the direction."""
    items = sorted((*_along(segments[i]), i) for i in members)
    runs: list[tuple[float, float, float, list[int]]] = []
    for at, lo, hi, i in items:
        if runs:
            at0, lo0, hi0, group = runs[-1]
            if abs(at - at0) <= SAME_LINE_PT and lo <= hi0 + TOUCH_PT:
                runs[-1] = (at0, lo0, max(hi0, hi), [*group, i])
                continue
        runs.append((at, lo, hi, [i]))
    return runs


def _end_caps(segments: list[Segment], others: list[int], faces: set[int], k: float) -> set[int]:
    """Short lines across a wall's thickness whose two ends are on wall faces."""
    lo_len, hi_len = THICKNESS_MM[0] / k, THICKNESS_MM[1] / k + TOUCH_PT
    face_lines = unary_union([_line(segments[i]) for i in faces]) if faces else None
    if face_lines is None:
        return set()
    near = face_lines.buffer(TOUCH_PT)
    found = set()
    for i in others:
        g = segments[i]
        if not lo_len <= g.length <= hi_len:
            continue
        a, b = _line(g).boundary.geoms
        if near.contains(a) and near.contains(b):
            found.add(i)
    return found


def _window_lines(segments: list[Segment], thin: list[int], faces: set[int], k: float) -> set[int]:
    """Thin lines along a wall, between its two faces, that run from one jamb to the other:
    a window drawn in the gap of the wall."""
    ends: dict[bool, list[tuple[float, float, float]]] = {True: [], False: []}
    for i in faces:
        ends[segments[i].horizontal].append(_along(segments[i]))
    hi_gap = THICKNESS_MM[1] / k
    found = set()
    for i in thin:
        g = segments[i]
        at, lo, hi = _along(g)
        near = [f for f in ends[g.horizontal] if abs(f[0] - at) <= hi_gap]
        stops = any(abs(f[2] - lo) <= TOUCH_PT for f in near)  # a face piece ends at one end
        starts = any(abs(f[1] - hi) <= TOUCH_PT for f in near)  # ...and one starts at the other
        if stops and starts:
            found.add(i)
    return found


def _mark_layer(m: Mark, by_box: dict[tuple, str], window_boxes: list, heavy_pen: float) -> Mark:
    """A straight mark takes the group of its line (a rectangle: of its top side); an open
    curve is a door swing; other marks inside a window's lines are part of the window."""
    if not m.curved and not m.sloping:
        top = (m.x0, m.y0, m.x1, m.y0) if m.closed else (m.x0, m.y0, m.x1, m.y1)
        if (layer := by_box.get(_key(top))) is not None:
            return replace(m, layer=layer)
    if m.curved and not m.closed:
        return replace(m, layer=DOOR_SWINGS)
    if not m.curved and any(_touches(m, b) for b in window_boxes):
        return replace(m, layer=WINDOWS)
    if heavy_pen and m.pen >= PEN_RATIO * heavy_pen:
        return replace(m, layer=HEAVY)
    return replace(m, layer=THIN)


def _touches(m: Mark, b: tuple[float, float, float, float]) -> bool:
    return (
        m.x0 >= b[0] - TOUCH_PT
        and m.x1 <= b[2] + TOUCH_PT
        and m.y0 >= b[1] - TOUCH_PT
        and m.y1 <= b[3] + TOUCH_PT
    )


def _along(g: Segment) -> tuple[float, float, float]:
    """Where a line is across its direction, and where it starts and ends along it."""
    return (g.y0, g.x0, g.x1) if g.horizontal else (g.x0, g.y0, g.y1)


def _box(g: Segment) -> tuple[float, float, float, float]:
    return (g.x0, g.y0, g.x1, g.y1)


def _key(b: tuple[float, float, float, float]) -> tuple[float, ...]:
    return tuple(round(v, 1) for v in b)


def _line(g: Segment) -> LineString:
    return LineString([(g.x0, g.y0), (g.x1, g.y1)])
