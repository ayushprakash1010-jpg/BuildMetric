"""The outside faces of the walls, from the outline of the plan.

The solid parts of the plan (walls, columns, openings in walls) and its spaces together make up
the building's outline. Its outer boundary is the outside face of the external walls; each hole
in it (a courtyard, a cut-out, or a space a person marked open to the sky, such as a duct or a
light well) is another outline whose faces are external too. Each outline is measured along the
walls only: where it runs along an edge or boundary line (a corridor open to a courtyard) there
is no wall face to finish. The openings in the walls along an outline are listed with it.

This module proposes the faces for a human to check (``draft.py`` turns them into external-face
entries); it computes no quantity.
"""

from __future__ import annotations

from shapely import LineString, Polygon, box, line_merge, unary_union

from buildmetric.geometry.models import ExternalGeom, FloorGeometry

#: mm: gaps between solid parts narrower than twice this are closed (drawing slop, a hairline
#: between a wall and a column); no courtyard or duct is that narrow.
CLOSE_MM = 30.0
#: mm: an outline is along a wall where it lies this close to a solid part.
ON_WALL_MM = 2.0
#: An inner outline smaller than this (m2) is a sliver left between solid parts, not a void.
MIN_INNER_M2 = 0.05
#: mm: an outline with less wall than this along it is no wall face (a cut-out with a railing).
MIN_WALLED_MM = 100.0


def external_faces(g: FloorGeometry) -> list[ExternalGeom]:
    k = g.mm_per_pt
    if not g.solids:
        return []
    solid = unary_union([box(*b) for b in g.solids])
    inside = [
        Polygon(s.polygon, s.holes).buffer(0)
        for s in g.spaces
        if s.kind != "open" and len(s.polygon) >= 3
    ]
    close = CLOSE_MM / k
    shape = (
        unary_union([solid, *inside])
        .buffer(close, join_style="mitre")
        .buffer(-close, join_style="mitre")
    )
    on_wall = solid.buffer(ON_WALL_MM / k, join_style="mitre")
    open_spaces = [s for s in g.spaces if s.kind == "open" and len(s.polygon) >= 3]

    rings: list[tuple[str, object]] = []
    polygons = sorted(getattr(shape, "geoms", [shape]), key=lambda p: -p.area)
    for poly in polygons:
        if poly.is_empty:
            continue
        rings.append(("outside", poly.exterior))
    for poly in polygons:
        if poly.is_empty:
            continue
        for hole in poly.interiors:
            if Polygon(hole).area * k * k >= MIN_INNER_M2 * 1e6:
                rings.append(("inner", hole))

    out: list[ExternalGeom] = []
    for kind, ring in rings:
        line = LineString(ring.coords)
        total = line.length * k
        open_mm = _open_length(line, on_wall, k)
        walled = total - open_mm
        if walled < MIN_WALLED_MM:
            continue
        hole = Polygon(ring.coords)
        around = None
        if kind == "inner":
            names = [
                s.name or f"space {s.id}"
                for s in open_spaces
                if hole.contains(Polygon(s.polygon).representative_point())
            ]
            areas = sum(1 for a in g.open_areas if hole.contains(box(*a).representative_point()))
            around = ", ".join(names + (["open area"] if areas or not names else []))
        notes = []
        open_mm = round(open_mm)
        if open_mm:
            notes.append(
                f"{open_mm} mm of this outline runs along edge or boundary lines (no wall): left "
                "out of its length."
            )
        tol = ON_WALL_MM / k
        x0, y0, x1, y1 = line.bounds
        out.append(
            ExternalGeom(
                id=f"X{len(out) + 1}",
                kind=kind,  # type: ignore[arg-type]
                ring=[(round(x, 3), round(y, 3)) for x, y in line.coords],
                bbox=(x0, y0, x1, y1),
                length_mm=round(walled),
                open_mm=open_mm,
                openings=[o.id for o in g.openings if box(*o.bbox).distance(line) <= tol],
                around=around,
                notes=notes,
            )
        )
    return out


def _open_length(line: LineString, on_wall, k: float) -> float:
    """mm of the outline away from every solid part: its stretches along edge or boundary lines.
    Each stretch is found ON_WALL_MM short at both ends (the walls' tolerance reaches into it),
    so that is added back; stretches shorter than CLOSE_MM are drawing slop, not open."""
    away = line.difference(on_wall)
    if away.is_empty:
        return 0.0
    if hasattr(away, "geoms"):  # pieces cut at the ring's start point are one stretch
        away = line_merge(away)
    pieces = [p.length * k for p in getattr(away, "geoms", [away]) if not p.is_empty]
    return sum(p + 2 * ON_WALL_MM for p in pieces if p >= CLOSE_MM)
