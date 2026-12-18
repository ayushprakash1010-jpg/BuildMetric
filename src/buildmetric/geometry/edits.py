"""Edits a person made on the drawing, applied to what the reader found.

Edits are stored with the drawing, keyed by page points, and applied on every reading, so they
survive reading again with other layer roles, boundary lines or a corrected scale. Walls drawn
or removed and openings removed by hand change the reading before the spaces are closed
(``floor.read_floor``), so the rooms follow; every other edit is applied here, after the
reading:

- a space named, or marked as not a room (a shaft) or open to the sky (a duct, a light well);
- an opening given another tag (one D4 of several made a D4P), or added;
- a rectangular room drawn where no closed space was found.

An edit that finds nothing at its place (the drawing changed) is reported, never applied
elsewhere. Nothing here computes a quantity: the edits change the reading, which a human then
applies to the model.
"""

from __future__ import annotations

import math
from typing import Any

from shapely import Point, Polygon
from shapely import box as shapely_box

from buildmetric.drawing.structural_schedule import normal_mark
from buildmetric.geometry.models import (
    PICK_PT,
    AddBeam,
    AddColumn,
    AddFooting,
    AddOpening,
    AddRoom,
    AddWall,
    BeamGeom,
    Box,
    ColumnGeom,
    DrawingEdit,
    EditResult,
    FloorGeometry,
    FootingGeom,
    NameSpace,
    OpeningGeom,
    RemoveOpening,
    RemoveStructure,
    RemoveWall,
    SpaceGeom,
    SpaceKind,
    StructureGeometry,
    TagOpening,
    TagStructure,
    WallGeom,
)

#: mm beyond a wall face where the space on each side of an opening is looked for.
PROBE_MM = 150.0
#: A room drawn by hand overlapping other spaces by more than this share is pointed out.
OVERLAP_SHARE = 0.01

_KIND_WORDS = {
    "room": "a room again",
    "not_room": "not a room (inside the building, not measured)",
    "open": "open to the sky (its walls' faces are external)",
}


def describe(edit: DrawingEdit) -> str:
    """One line for the audit log and the Edits panel."""
    if isinstance(edit, NameSpace):
        return f"{len(edit.at)} space(s) named {edit.name}{_to_check(edit)}"
    if isinstance(edit, SpaceKind):
        return f"{len(edit.at)} space(s) made {_KIND_WORDS[edit.kind]}"
    if isinstance(edit, TagOpening):
        like = f" (size as {edit.like})" if edit.like else ""
        return f"{len(edit.at)} opening(s) tagged {edit.tag}{like}{_to_check(edit)}"
    if isinstance(edit, RemoveOpening):
        return f"{len(edit.at)} opening(s) removed"
    if isinstance(edit, AddOpening):
        return f"opening added{f' ({edit.tag})' if edit.tag else ''}"
    if isinstance(edit, RemoveWall):
        return "wall removed"
    if isinstance(edit, AddWall):
        return f"{edit.thickness_mm} mm wall added"
    if isinstance(edit, TagStructure):
        return f"{len(edit.at)} {edit.element}(s) marked {edit.tag}{_to_check(edit)}"
    if isinstance(edit, RemoveStructure):
        return f"{len(edit.at)} {edit.element}(s) removed"
    if isinstance(edit, AddFooting):
        return f"footing added{f' ({edit.tag})' if edit.tag else ''}"
    if isinstance(edit, AddColumn):
        return f"column added{f' ({edit.tag})' if edit.tag else ''}"
    if isinstance(edit, AddBeam):
        return f"beam added{f' ({edit.tag})' if edit.tag else ''}"
    return f"room {edit.name} drawn"


def _to_check(edit: NameSpace | TagOpening | TagStructure) -> str:
    return " (an AI reading, to be checked)" if edit.review_note else ""


_STRUCT_ATTR = {"footing": "footings", "column": "columns", "beam": "beams", "slab": "slabs"}


def apply_structure_edits(s: StructureGeometry, edits: list[DrawingEdit]) -> list[EditResult]:
    """Applies structural edits in order and records what each found."""
    results: list[EditResult] = []
    for edit in edits:
        if isinstance(edit, TagStructure | RemoveStructure):
            results.append(_struct_target_edit(s, edit))
        elif isinstance(edit, AddFooting):
            results.append(_add_footing(s, edit))
        elif isinstance(edit, AddColumn):
            results.append(_add_column(s, edit))
        elif isinstance(edit, AddBeam):
            results.append(_add_beam(s, edit))
        else:
            results.append(
                EditResult(
                    id=edit.id, found=0, of=1, text=describe(edit), note="not a structural edit"
                )
            )
            continue
        results[-1].text = describe(edit)
    lost = [r for r in results if r.found < r.of and r.note != "not a structural edit"]
    if lost:
        s.issues.append(
            f"{len(lost)} structural edit(s) found nothing at some places "
            f"({', '.join(r.id for r in lost)}): check them under Edits."
        )
    return results


def member_at(s: StructureGeometry, element: str, x: float, y: float) -> Any | None:
    """The footing, column, beam or slab a click at (x, y) picks, as a structural edit does."""
    items: list[Any] = getattr(s, _STRUCT_ATTR[element])
    pad = PICK_PT * 2 if element == "beam" else PICK_PT
    near = [m for m in items if _within(m.bbox, x, y, pad)]
    return min(near, key=lambda m: _centre_distance(m.bbox, x, y)) if near else None


def _struct_target_edit(s: StructureGeometry, edit: TagStructure | RemoveStructure) -> EditResult:
    items: list[Any] = getattr(s, _STRUCT_ATTR[edit.element])
    targets: list[str] = []
    hits = []
    for x, y in edit.at:
        chosen = member_at(s, edit.element, x, y)
        if chosen is None:
            continue
        targets.append(chosen.id)
        if isinstance(edit, TagStructure):
            was = chosen.tag or "no mark"
            chosen.tag = normal_mark(edit.tag)
            chosen.review_note = edit.review_note
            how = "from an AI reading" if edit.review_note else "by hand"
            chosen.notes.append(f"Marked {chosen.tag} {how} ({edit.id}); was {was}.")
        elif chosen not in hits:
            hits.append(chosen)
    if hits:
        items[:] = [m for m in items if m not in hits]
    return EditResult(id=edit.id, found=len(targets), of=len(edit.at), targets=targets)


def _add_footing(s: StructureGeometry, edit: AddFooting) -> EditResult:
    k = s.mm_per_pt
    x0, y0, x1, y1 = _ordered(edit.box)
    w_mm, h_mm = round((x1 - x0) * k), round((y1 - y0) * k)
    if min(w_mm, h_mm) < 100:
        return EditResult(id=edit.id, found=0, of=1, note="drawn too small to be a footing")
    tag = normal_mark(edit.tag) if edit.tag else None
    fg = FootingGeom(
        id=_next_id("FG", [f.id for f in s.footings]),
        bbox=(x0, y0, x1, y1),
        length_mm=w_mm,
        breadth_mm=h_mm,
        tag=tag,
        layer="edited",
        notes=[f"Drawn by hand ({edit.id})."],
    )
    s.footings.append(fg)
    return EditResult(id=edit.id, found=1, of=1, targets=[fg.id])


def _add_column(s: StructureGeometry, edit: AddColumn) -> EditResult:
    k = s.mm_per_pt
    x0, y0, x1, y1 = _ordered(edit.box)
    w_mm, h_mm = round((x1 - x0) * k), round((y1 - y0) * k)
    if min(w_mm, h_mm) < 50:
        return EditResult(id=edit.id, found=0, of=1, note="drawn too small to be a column")
    tag = normal_mark(edit.tag) if edit.tag else None
    dia = round((w_mm + h_mm) / 2) if edit.circular else None
    cg = ColumnGeom(
        id=_next_id("CG", [c.id for c in s.columns]),
        bbox=(x0, y0, x1, y1),
        width_mm=None if edit.circular else w_mm,
        depth_mm=None if edit.circular else h_mm,
        diameter_mm=dia,
        tag=tag,
        layer="edited",
        notes=[f"Drawn by hand ({edit.id})."],
    )
    s.columns.append(cg)
    return EditResult(id=edit.id, found=1, of=1, targets=[cg.id])


def _add_beam(s: StructureGeometry, edit: AddBeam) -> EditResult:
    k = s.mm_per_pt
    (ax, ay), (bx, by) = edit.a, edit.b
    horizontal = abs(bx - ax) >= abs(by - ay)
    span_pt = abs(bx - ax) if horizontal else abs(by - ay)
    length_mm = round(span_pt * k)
    if length_mm < 150:
        return EditResult(id=edit.id, found=0, of=1, note="drawn too short to be a beam")
    pad = (edit.width_mm / 2 / k) if edit.width_mm else 0.0
    if horizontal:
        y = (ay + by) / 2
        box = (round(min(ax, bx), 2), round(y - pad, 2), round(max(ax, bx), 2), round(y + pad, 2))
    else:
        x = (ax + bx) / 2
        box = (round(x - pad, 2), round(min(ay, by), 2), round(x + pad, 2), round(max(ay, by), 2))
    tag = normal_mark(edit.tag) if edit.tag else None
    bg = BeamGeom(
        id=_next_id("BG", [b.id for b in s.beams]),
        horizontal=horizontal,
        bbox=box,
        length_mm=length_mm,
        width_mm=edit.width_mm,
        tag=tag,
        layer="edited",
        centreline=edit.width_mm is None,
        notes=[f"Drawn by hand ({edit.id})."],
    )
    s.beams.append(bg)
    return EditResult(id=edit.id, found=1, of=1, targets=[bg.id])


def apply_edits(g: FloorGeometry, edits: list[DrawingEdit]) -> list[EditResult]:
    """Applies the edits in order (a later edit of the same shape wins) and says what each
    found. Walls added or removed were applied by the reader: here they are only checked."""
    results = []
    for edit in edits:
        if isinstance(edit, NameSpace | SpaceKind):
            results.append(_space_edit(g, edit))
        elif isinstance(edit, TagOpening | RemoveOpening):
            results.append(_opening_edit(g, edit))
        elif isinstance(edit, AddOpening):
            results.append(_add_opening(g, edit))
        elif isinstance(edit, AddRoom):
            results.append(_add_room(g, edit))
        elif isinstance(edit, AddWall):
            results.append(_check_added_wall(g, edit))
        elif isinstance(edit, RemoveWall):
            results.append(_check_removed_wall(g, edit))
        else:
            results.append(
                EditResult(
                    id=edit.id, found=0, of=1, text=describe(edit), note="not an architectural edit"
                )
            )
            continue
        results[-1].text = describe(edit)
    lost = [r for r in results if r.found < r.of]
    if lost:
        g.issues.append(
            f"{len(lost)} edit(s) made on the drawing found nothing at some of their places "
            f"({', '.join(r.id for r in lost)}): the drawing or its reading changed. Check them "
            "under Edits; they are kept until removed."
        )
    return results


# -- spaces -------------------------------------------------------------------------------------


def space_at(g: FloorGeometry, x: float, y: float) -> SpaceGeom | None:
    point = Point(x, y)
    inside = [
        s for s in g.spaces if len(s.polygon) >= 3 and Polygon(s.polygon, s.holes).contains(point)
    ]
    return min(inside, key=lambda s: s.area_m2) if inside else None


def _space_edit(g: FloorGeometry, edit: NameSpace | SpaceKind) -> EditResult:
    targets = []
    for x, y in edit.at:
        space = space_at(g, x, y)
        if space is None:
            continue
        if isinstance(edit, NameSpace):
            space.name = edit.name.strip()
            space.review_note = edit.review_note
            space.notes.append(f"Named {space.name} by hand ({edit.id}){_to_check(edit)}.")
        else:
            space.kind = edit.kind
            space.notes.append(f"Marked {_KIND_WORDS[edit.kind]} by hand ({edit.id}).")
        targets.append(space.id)
    return EditResult(id=edit.id, found=len(targets), of=len(edit.at), targets=targets)


def _add_room(g: FloorGeometry, edit: AddRoom) -> EditResult:
    k = g.mm_per_pt
    x0, y0, x1, y1 = _ordered(edit.box)
    shape = shapely_box(x0, y0, x1, y1)
    if shape.area * k * k < 1e5:  # under 0.1 m2: a slip of the mouse
        return EditResult(id=edit.id, found=0, of=1, note="drawn too small to be a room")
    length, breadth = sorted((round((x1 - x0) * k), round((y1 - y0) * k)), reverse=True)
    notes = [f"Drawn by hand ({edit.id}): check its size against the drawing's dimensions."]
    over = [
        s.id
        for s in g.spaces
        if len(s.polygon) >= 3
        and Polygon(s.polygon, s.holes).intersection(shape).area > OVERLAP_SHARE * shape.area
    ]
    if over:
        notes.append(
            f"It overlaps space(s) {', '.join(over)} read from the drawing: mark those not a "
            "room, or draw a wall instead, so no area is counted twice."
        )
        g.issues.append(f"Room {edit.name} drawn by hand ({edit.id}) overlaps {', '.join(over)}.")
    space = SpaceGeom(
        id=_next_id("S", [s.id for s in g.spaces]),
        label=None,
        name=edit.name.strip(),
        polygon=[(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)],
        bbox=(x0, y0, x1, y1),
        point=((x0 + x1) / 2, (y0 + y1) / 2),
        area_m2=round(length * breadth / 1e6, 3),
        length_mm=length,
        breadth_mm=breadth,
        rectangular=True,
        edges_mm=[length, breadth, length, breadth],
        notes=notes,
    )
    g.spaces.append(space)
    for op in g.openings:
        inside = any(shape.contains(Point(p)) for p in _probes(g, op))
        if inside and len(op.spaces) < 2 and space.id not in op.spaces:
            op.spaces.append(space.id)
    return EditResult(id=edit.id, found=1, of=1, targets=[space.id])


# -- openings -----------------------------------------------------------------------------------


def opening_at(g: FloorGeometry, x: float, y: float) -> OpeningGeom | None:
    near = [o for o in g.openings if _within(o.bbox, x, y, PICK_PT)]
    return min(near, key=lambda o: _centre_distance(o.bbox, x, y)) if near else None


def wall_at(g: FloorGeometry, x: float, y: float) -> WallGeom | None:
    near = [w for w in g.walls if _within(w.bbox, x, y, PICK_PT)]
    return min(near, key=lambda w: _centre_distance(w.bbox, x, y)) if near else None


def _opening_edit(g: FloorGeometry, edit: TagOpening | RemoveOpening) -> EditResult:
    targets = []
    removed = 0
    for x, y in edit.at:
        op = opening_at(g, x, y)
        if op is None:
            # Removed openings were left out by the reader (the spaces either side joined).
            if isinstance(edit, RemoveOpening) and any(
                _within(b, x, y, PICK_PT) for b in g.removed_openings
            ):
                removed += 1
            continue
        targets.append(op.id)
        if isinstance(edit, TagOpening):
            was = op.tag or "no tag"
            op.tag = edit.tag
            op.review_note = edit.review_note
            op.notes.append(
                f"Tagged {edit.tag} by hand ({edit.id}){_to_check(edit)}; read as {was}."
            )
            continue
        g.openings.remove(op)
        for w in g.walls:
            if op.id in w.openings:
                w.openings.remove(op.id)
        if op.tag_hit is not None:
            g.dismissed_tags.append(op.tag_hit)
    return EditResult(id=edit.id, found=len(targets) + removed, of=len(edit.at), targets=targets)


def _add_opening(g: FloorGeometry, edit: AddOpening) -> EditResult:
    k = g.mm_per_pt
    (ax, ay), (bx, by) = edit.a, edit.b
    wall = wall_at(g, (ax + bx) / 2, (ay + by) / 2)
    if wall is None:
        return EditResult(id=edit.id, found=0, of=1, note="no wall read where it was drawn")
    x0, y0, x1, y1 = wall.bbox
    if wall.horizontal:
        lo, hi = max(min(ax, bx), x0), min(max(ax, bx), x1)
        rect = (lo, y0, hi, y1)
    else:
        lo, hi = max(min(ay, by), y0), min(max(ay, by), y1)
        rect = (x0, lo, x1, hi)
    width = round((hi - lo) * k)
    if width < 100:
        return EditResult(id=edit.id, found=0, of=1, note="drawn too short to be an opening")
    op = OpeningGeom(
        id=_next_id("O", [o.id for o in g.openings]),
        tag=edit.tag,
        bbox=rect,
        width_mm=width,
        thickness_mm=wall.thickness_mm,
        wall=wall.id,
        spaces=[],
        notes=[f"Added by hand ({edit.id}): check its width against the schedule."],
    )
    for point in _probes(g, op, horizontal=wall.horizontal):
        space = space_at(g, *point)
        if space is not None and space.id not in op.spaces:
            op.spaces.append(space.id)
    if not op.spaces:
        op.notes.append("No room found on either side.")
    g.openings.append(op)
    wall.openings.append(op.id)
    return EditResult(id=edit.id, found=1, of=1, targets=[op.id, wall.id])


def _probes(
    g: FloorGeometry, op: OpeningGeom, horizontal: bool | None = None
) -> list[tuple[float, float]]:
    """Points just beyond each face of the wall, at the middle of the opening."""
    k = g.mm_per_pt
    x0, y0, x1, y1 = op.bbox
    if horizontal is None:  # the opening runs along its wall: its width is its long side
        horizontal = abs((x1 - x0) * k - op.width_mm) <= abs((y1 - y0) * k - op.width_mm)
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    if horizontal:
        reach = (y1 - y0) / 2 + PROBE_MM / k
        return [(cx, cy - reach), (cx, cy + reach)]
    reach = (x1 - x0) / 2 + PROBE_MM / k
    return [(cx - reach, cy), (cx + reach, cy)]


# -- walls (applied by the reader; checked here) ------------------------------------------------


def _check_added_wall(g: FloorGeometry, edit: AddWall) -> EditResult:
    (ax, ay), (bx, by) = edit.a, edit.b
    mid = ((ax + bx) / 2, (ay + by) / 2)
    wall = wall_at(g, *mid)
    if wall is None:
        return EditResult(id=edit.id, found=0, of=1, note="no wall was read from it")
    wall.notes.append(f"Drawn by hand ({edit.id}).")
    return EditResult(id=edit.id, found=1, of=1, targets=[wall.id])


def _check_removed_wall(g: FloorGeometry, edit: RemoveWall) -> EditResult:
    x0, y0, x1, y1 = _ordered(edit.box)
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    still = [w.id for w in g.walls if _within(w.bbox, cx, cy, 0.0) and _same_box(w.bbox, edit.box)]
    if still:
        return EditResult(id=edit.id, found=0, of=1, note="the wall is still read there")
    return EditResult(id=edit.id, found=1, of=1)


# -- helpers ------------------------------------------------------------------------------------


def _ordered(b: Box) -> Box:
    return (min(b[0], b[2]), min(b[1], b[3]), max(b[0], b[2]), max(b[1], b[3]))


def _within(b: Box, x: float, y: float, pad: float) -> bool:
    return b[0] - pad <= x <= b[2] + pad and b[1] - pad <= y <= b[3] + pad


def _centre_distance(b: Box, x: float, y: float) -> float:
    return math.hypot((b[0] + b[2]) / 2 - x, (b[1] + b[3]) / 2 - y)


def _same_box(a: Box, b: Box, tol: float = 0.5) -> bool:
    return all(abs(u - v) <= tol for u, v in zip(_ordered(a), _ordered(b), strict=True))


def _next_id(prefix: str, ids: list[str]) -> str:
    numbers = [int(i[len(prefix) :]) for i in ids if i[len(prefix) :].isdigit()]
    return f"{prefix}{max(numbers, default=0) + 1}"
