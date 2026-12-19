"""Plans drawn at an angle: the walls' dominant angle, and the frame the plan is read square in.

The floor reader reads horizontal and vertical wall lines only. A plan drawn turned on the sheet
(to true north, or a wing set at an angle) has its walls sloping on the page: the page is then
read again with every point turned by the walls' dominant angle (``pdf.read_page(turn=)``), so
the walls are square; the walls, spaces and openings found are turned back onto the page. Sizes
(lengths, thicknesses, areas, in mm) do not change with the turn; positions (page points) are
turned back exactly, and a box is the box round the turned shape (walls and openings keep their
turned outline as well, for the overlay).

A plan already square is never turned. Wall lines at more than one angle (wings set at different
angles) are not turned either: each wing is cropped and read on its own, one angle per crop.

Reading only: nothing here measures a quantity.
"""

from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass

from buildmetric.drawing.models import RoomLabel, TagHit
from buildmetric.drawing.pdf import Segment, SlopingLine, turn_matrix
from buildmetric.geometry.models import (
    AddOpening,
    AddRoom,
    AddWall,
    DrawingEdit,
    FloorGeometry,
    NameSpace,
    RemoveOpening,
    RemoveWall,
    SpaceKind,
    TagOpening,
)

Box = tuple[float, float, float, float]
Pt = tuple[float, float]

#: Wall lines square to the page making up at least this share of the wall layers' length: the
#: plan is square, read as it is.
SQUARE_SHARE = 0.5
#: Degrees: sloping wall lines within this of one another are at one angle.
ANGLE_TOL_DEG = 0.5
#: Of the sloping wall lines' length, at least this share at one angle to turn the plan by it.
ONE_ANGLE_SHARE = 0.6
#: Degrees: a dominant angle smaller than this is drafting slop, not a turned plan.
MIN_TURN_DEG = 0.5


@dataclass(frozen=True)
class Turned:
    """What the wall lines say about the plan's angle."""

    #: Degrees to turn the page by (page coordinates, y down; -45 < turn <= 45), or None.
    turn: float | None
    #: Why the plan was not turned though its walls slope (None when turned or square).
    finding: str | None = None


def dominant_angle(
    segments: Iterable[Segment], slopes: Iterable[SlopingLine], wall_layers: set[str]
) -> Turned:
    """The angle the wall lines run at, when they slope: the length-weighted angle (modulo 90
    degrees) shared by most of the sloping wall-layer length."""
    square = sum(g.length for g in segments if g.layer in wall_layers)
    lines = [
        (
            math.degrees(math.atan2(s.by - s.ay, s.bx - s.ax)) % 90.0,
            math.hypot(s.bx - s.ax, s.by - s.ay),
        )
        for s in slopes
        if s.layer in wall_layers
    ]
    sloping = sum(length for _, length in lines)
    if not sloping or square >= SQUARE_SHARE * (square + sloping):
        return Turned(None)

    def gap(a: float, b: float) -> float:  # degrees apart, modulo 90
        d = abs(a - b) % 90.0
        return min(d, 90.0 - d)

    best, best_len = 0.0, -1.0
    for angle, _ in lines:
        near = sum(length for other, length in lines if gap(angle, other) <= ANGLE_TOL_DEG)
        if near > best_len:
            best, best_len = angle, near
    if best_len < ONE_ANGLE_SHARE * sloping:
        return Turned(
            None,
            "The wall lines run at several angles (wings set at different angles): the plan was "
            "not turned. Crop each wing and read it on its own (one angle per crop).",
        )
    # Refine: the length-weighted mean of the lines at that angle, taken about it.
    near = [
        (best + _signed(other - best), length)
        for other, length in lines
        if gap(best, other) <= ANGLE_TOL_DEG
    ]
    angle = sum(a * n for a, n in near) / sum(n for _, n in near)
    angle = (angle + 45.0) % 90.0 - 45.0  # the smaller turn: -45 .. 45
    if abs(angle) < MIN_TURN_DEG:
        return Turned(None)
    return Turned(round(angle, 6))


def _signed(d: float) -> float:
    """A difference of angles modulo 90, as -45 .. 45."""
    return (d + 45.0) % 90.0 - 45.0


class Frame:
    """Page points <-> the turned frame the plan is read square in (about the page centre)."""

    def __init__(self, turn: float, width: float, height: float):
        self.turn = turn
        self._to = turn_matrix(turn, width, height)
        self._back = ~self._to

    def to(self, p: Pt) -> Pt:
        return _apply(self._to, p)

    def back(self, p: Pt) -> Pt:
        return _apply(self._back, p)

    def box_to(self, b: Box) -> Box:
        """A page box in the frame: the box round its turned corners."""
        return _box([self.to(c) for c in _corners(b)])

    def outline_back(self, b: Box) -> list[Pt]:
        """A box of the frame as its outline on the page (closed)."""
        ring = [self.back(c) for c in _corners(b)]
        return [*ring, ring[0]]

    def box_back(self, b: Box) -> Box:
        return _box([self.back(c) for c in _corners(b)])

    # -- what the page says, in the frame ----------------------------------------------------

    def label(self, label: RoomLabel) -> RoomLabel:
        update: dict = {"bbox": self.box_to(label.bbox)}
        if label.name_bbox is not None:
            update["name_bbox"] = self.box_to(label.name_bbox)
        return label.model_copy(update=update)

    def label_back(self, label: RoomLabel) -> RoomLabel:
        """A label read in the frame, on the page (the box round its turned box)."""
        update: dict = {"bbox": self.box_back(label.bbox)}
        if label.name_bbox is not None:
            update["name_bbox"] = self.box_back(label.name_bbox)
        return label.model_copy(update=update)

    def tag(self, tag: TagHit) -> TagHit:
        return tag.model_copy(update={"bbox": self.box_to(tag.bbox)})

    def line(self, line: Box) -> Box:
        """A line (x0, y0, x1, y1) given by its ends."""
        (x0, y0), (x1, y1) = self.to(line[:2]), self.to(line[2:])
        return (x0, y0, x1, y1)

    def edit(self, edit: DrawingEdit, walls: dict[Box, Box] | None = None) -> DrawingEdit:
        """An edit made on the page, in the frame. A removed wall's box is the box of a wall as
        read: ``walls`` maps such page boxes to the wall's box in the frame."""
        if isinstance(edit, NameSpace | SpaceKind | TagOpening | RemoveOpening):
            return edit.model_copy(update={"at": [self.to(p) for p in edit.at]})
        if isinstance(edit, AddOpening | AddWall):
            return edit.model_copy(update={"a": self.to(edit.a), "b": self.to(edit.b)})
        if isinstance(edit, RemoveWall):
            return edit.model_copy(update={"box": self.wall_box(edit.box, walls or {})})
        if isinstance(edit, AddRoom):
            return edit.model_copy(update={"box": self.box_to(edit.box)})
        return edit

    def wall_box(self, box: Box, walls: dict[Box, Box]) -> Box:
        for page, frame in walls.items():
            if all(abs(a - b) <= 0.5 for a, b in zip(page, box, strict=True)):
                return frame
        return self.box_to(box)

    # -- what was read, back on the page ----------------------------------------------------

    def geometry_back(self, g: FloorGeometry) -> FloorGeometry:
        """The geometry read in the frame, on the page. Sizes in mm are kept as read."""
        for w in g.walls:
            w.outline = self.outline_back(w.bbox)
            w.bbox = self.box_back(w.bbox)
        for o in g.openings:
            o.outline = self.outline_back(o.bbox)
            o.bbox = self.box_back(o.bbox)
        for s in g.spaces:
            s.polygon = [self.back(p) for p in s.polygon]
            s.holes = [[self.back(p) for p in hole] for hole in s.holes]
            if s.point is not None:
                s.point = self.back(s.point)
            s.bbox = _box(s.polygon) if s.polygon else self.box_back(s.bbox)
        for x in g.external:
            x.ring = [self.back(p) for p in x.ring]
            x.bbox = _box(x.ring) if x.ring else self.box_back(x.bbox)
        g.unexplained_gaps = [self.box_back(b) for b in g.unexplained_gaps]
        g.open_areas = [self.box_back(b) for b in g.open_areas]
        g.solids = [self.box_back(b) for b in g.solids]
        g.removed_openings = [self.box_back(b) for b in g.removed_openings]
        if g.grid:
            g.grid = []  # a grid line square to the frame is not square to the page
        g.turn_deg = self.turn
        return g


def _apply(m, p: Pt) -> Pt:
    x, y = p
    return (x * m.a + y * m.c + m.e, x * m.b + y * m.d + m.f)


def _corners(b: Box) -> list[Pt]:
    x0, y0, x1, y1 = b
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]


def _box(points: list[Pt]) -> Box:
    xs, ys = [x for x, _ in points], [y for _, y in points]
    return (min(xs), min(ys), max(xs), max(ys))
