"""Structural geometry read from a structural drawing (footings, columns, beams and slabs).

Footings are the closed rectangles on footing layers (the outermost of nested ones: a sloped
footing's top, drawn inside it, is not another footing; dashed lines, such as a PCC bed shown
hidden, are not outlines). Columns are the closed rectangles and circles on column layers; a
drawing with no column layer may draw them as small free-standing squares on a wall layer, which
are read with a finding. Beams are read from beam layers, either as parallel face bands or as
single centrelines, split to clear spans between column faces. Slabs are the closed bays framed
by beams or drawn on slab layers, with interior holes and cut-outs. Sizes are measured on the
drawing in millimetres; no quantity is computed here.
"""

from __future__ import annotations

import math
import re
from collections.abc import Iterable
from dataclasses import dataclass

from shapely import LineString, Point, Polygon, make_valid, unary_union
from shapely import box as sbox
from shapely.ops import polygonize

from buildmetric.drawing.layers import layers_with
from buildmetric.drawing.patterns import plain_text
from buildmetric.drawing.pdf import Mark, Segment, Span
from buildmetric.drawing.structural_schedule import (
    is_mark,
    mark_family,
    normal_mark,
    parse_inline_size,
)
from buildmetric.geometry.floor import _grid
from buildmetric.geometry.models import (
    BeamGeom,
    Box,
    ColumnGeom,
    FootingGeom,
    GridLine,
    SlabGeom,
    SlabOpeningGeom,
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
#: mm: face-to-face width of a parallel-line beam band, and minimum beam clear span kept.
BEAM_WIDTH_MM = (100.0, 650.0)
MIN_BEAM_MM = 250.0
#: mm: smallest slab panel and smallest slab opening/cut-out recorded.
MIN_SLAB_AREA_MM2 = 250_000.0
MIN_SLAB_SIDE_MM = 250.0
MIN_SLAB_OPENING_MM2 = 50_000.0
#: mm: coordinate merge / join tolerance for beam axes and slab endpoint snapping.
BEAM_TOL_MM = 5.0
SLAB_SNAP_MM = 25.0
#: A mark belongs to an outline it is inside, or within this many outline sizes of it.
MARK_REACH = 1.5
#: mm: reach from a beam centreline/box for picking up its mark or inline size.
BEAM_MARK_REACH_MM = 1500.0
#: Explicit slab thickness notes, avoiding rebar spacing notes ("10Ø @ 150 C/C").
_REBAR_NOISE = re.compile(r"@|C/C|Ø|Φ|#|DIA\b", re.I)
_SLAB_THK_PREFIX = re.compile(
    r"(?:THK|THICK(?:NESS)?|SLAB(?:\s*THK)?)\s*[:=-]?\s*(\d{2,3})\s*(?:MM)?\b",
    re.I,
)
_SLAB_THK_SUFFIX = re.compile(r"\b(\d{2,3})\s*(?:MM\s*)?(?:THK|THICK(?:NESS)?)\b", re.I)
_SLAB_THK_INCH = re.compile(
    r"""(?:THK|THICK(?:NESS)?|SLAB)\s*[:=-]?\s*(\d{1,2}(?:\.\d+)?)\s*(?:"|'')|"""
    r"""(\d{1,2}(?:\.\d+)?)\s*(?:"|'')\s*(?:THK|THICK(?:NESS)?)""",
    re.I,
)
_INLINE_MARK = re.compile(r"^([A-Z]{1,3}-?\d{1,3}[A-Z]?)\s*[-:(]?\s*(.+)$", re.I)
_VOID_WORDS = re.compile(
    r"\b(?:OPEN(?:ING)?|VOID|CUT[\s-]*OUT|CUTOUT|DUCT|SHAFT|O\.?T\.?S\.?|LIFT(?:\s*WELL)?)\b",
    re.I,
)


def read_structure(
    *,
    segments: list[Segment],
    marks: list[Mark],
    spans: list[Span],
    profile: dict[str, str],
    mm_per_pt: float,
    footing_marks: set[str] = frozenset(),  # type: ignore[assignment]
    column_marks: set[str] = frozenset(),  # type: ignore[assignment]
    beam_marks: set[str] = frozenset(),  # type: ignore[assignment]
    slab_marks: set[str] = frozenset(),  # type: ignore[assignment]
    exclude: Iterable[Box] = (),
) -> StructureGeometry:
    """``footing_marks``, ``column_marks``, ``beam_marks`` and ``slab_marks`` are the marks
    of the schedules on the sheet; ``exclude`` are the schedules' areas."""
    exclude = list(exclude)
    issues: list[str] = []
    footing_layers = layers_with(profile, "footing")
    column_layers = layers_with(profile, "column")
    beam_layers = layers_with(profile, "beam")
    slab_layers = layers_with(profile, "slab")
    edge_layers = layers_with(profile, "edge")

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
    mark_sets = (footing_marks, column_marks, beam_marks, slab_marks)
    footing_tags = _assign(
        footing_boxes,
        [s for s in candidates if _family(s, *mark_sets) == "footing"],
    )
    column_tags = _assign(
        [b for b, _ in column_shapes],
        [s for s in candidates if _family(s, *mark_sets) == "column"],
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
                layer=",".join(sorted(column_layers)),
                on_wall_layer=on_wall,
            )
        )
    beams, band_boxes = _read_beams(
        segments=segments,
        spans=spans,
        beam_layers=beam_layers,
        columns=columns,
        mm_per_pt=mm_per_pt,
        mark_sets=mark_sets,
        exclude=exclude,
    )
    slabs = _read_slabs(
        segments=segments,
        marks=marks,
        spans=spans,
        layers=beam_layers | slab_layers | edge_layers,
        slab_layers=slab_layers,
        band_boxes=band_boxes,
        mm_per_pt=mm_per_pt,
        mark_sets=mark_sets,
        exclude=exclude,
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
        mm_per_pt=mm_per_pt,
        footings=footings,
        columns=columns,
        beams=beams,
        slabs=slabs,
        grid=grid,
        issues=issues,
    )


# ------------------------------------------------------------------------------------------
# Beams and slabs


@dataclass
class _BeamAxis:
    horizontal: bool
    at: float
    spans: list[tuple[float, float]]


@dataclass
class _BeamBand:
    horizontal: bool
    a: float
    b: float
    lo: float
    hi: float


def _read_beams(
    *,
    segments: list[Segment],
    spans: list[Span],
    beam_layers: set[str],
    columns: list[ColumnGeom],
    mm_per_pt: float,
    mark_sets: tuple[set[str], set[str], set[str], set[str]],
    exclude: list[Box],
) -> tuple[list[BeamGeom], list[Box]]:
    if not beam_layers:
        return [], []
    beam_segs = [
        g
        for g in segments
        if g.layer in beam_layers
        and not g.dashed
        and g.length > 0.5
        and not any(_inside((g.x0 + g.x1) / 2, (g.y0 + g.y1) / 2, z) for z in exclude)
    ]
    if not beam_segs:
        return [], []

    tol_pt = BEAM_TOL_MM / mm_per_pt
    min_len_pt = MIN_BEAM_MM / mm_per_pt
    lo_w_pt = BEAM_WIDTH_MM[0] / mm_per_pt
    hi_w_pt = BEAM_WIDTH_MM[1] / mm_per_pt

    axes_by_dir: dict[bool, list[_BeamAxis]] = {
        horiz: _beam_axes(beam_segs, horiz, tol_pt) for horiz in (True, False)
    }
    bands: list[_BeamBand] = []
    avail_by_dir: dict[bool, list[list[tuple[float, float]]]] = {}
    for horiz, axes in axes_by_dir.items():
        avail = [list(ax.spans) for ax in axes]
        pairs = [
            (axes[j].at - axes[i].at, i, j)
            for i in range(len(axes))
            for j in range(i + 1, len(axes))
            if lo_w_pt <= axes[j].at - axes[i].at <= hi_w_pt
        ]
        for _, i, j in sorted(pairs):
            a_at, b_at = axes[i].at, axes[j].at
            overlaps = _common_spans(avail[i], avail[j], min_len_pt)
            for ol, oh in overlaps:
                if _has_middle_axis(axes, a_at, b_at, ol, oh, min_len_pt / 2):
                    continue
                bands.append(_BeamBand(horizontal=horiz, a=a_at, b=b_at, lo=ol, hi=oh))
                avail[i] = _subtract_interval(avail[i], ol, oh)
                avail[j] = _subtract_interval(avail[j], ol, oh)
        avail_by_dir[horiz] = avail

    raw_beams: list[tuple[bool, Box, int | None, bool]] = []
    band_boxes: list[Box] = []
    for band in bands:
        pieces = [(band.lo, band.hi)]
        for col in columns:
            c_across = (col.bbox[1], col.bbox[3]) if band.horizontal else (col.bbox[0], col.bbox[2])
            c_along = (col.bbox[0], col.bbox[2]) if band.horizontal else (col.bbox[1], col.bbox[3])
            if c_across[0] < band.b - 0.5 and c_across[1] > band.a + 0.5:
                pieces = _subtract_interval(pieces, c_along[0], c_along[1])
        for other in bands:
            if other.horizontal == band.horizontal:
                continue
            if not (other.lo < band.b - 0.5 and other.hi > band.a + 0.5):
                continue
            if _other_keeps_junction(band, other):
                pieces = _subtract_interval(pieces, other.a, other.b)
        width_mm = round((band.b - band.a) * mm_per_pt)
        for lo, hi in pieces:
            if (hi - lo) * mm_per_pt < MIN_BEAM_MM:
                continue
            box = (lo, band.a, hi, band.b) if band.horizontal else (band.a, lo, band.b, hi)
            box = tuple(round(v, 2) for v in box)  # type: ignore[assignment]
            raw_beams.append((band.horizontal, box, width_mm, False))
            band_boxes.append(box)

    col_snap_pt = max(1.0, BEAM_TOL_MM / mm_per_pt)
    for horiz, axes in axes_by_dir.items():
        for ax, left_spans in zip(axes, avail_by_dir[horiz], strict=True):
            pieces = list(left_spans)
            for col in columns:
                c_across = (col.bbox[1], col.bbox[3]) if horiz else (col.bbox[0], col.bbox[2])
                c_along = (col.bbox[0], col.bbox[2]) if horiz else (col.bbox[1], col.bbox[3])
                if c_across[0] - col_snap_pt <= ax.at <= c_across[1] + col_snap_pt:
                    pieces = _subtract_interval(pieces, c_along[0], c_along[1])
            for other in bands:
                if other.horizontal != horiz and other.lo - 0.5 <= ax.at <= other.hi + 0.5:
                    pieces = _subtract_interval(pieces, other.a, other.b)
            for lo, hi in pieces:
                if (hi - lo) * mm_per_pt < MIN_BEAM_MM:
                    continue
                box = (lo, ax.at, hi, ax.at) if horiz else (ax.at, lo, ax.at, hi)
                box = tuple(round(v, 2) for v in box)  # type: ignore[assignment]
                raw_beams.append((horiz, box, None, True))

    raw_beams.sort(key=lambda item: (not item[0], item[1][1], item[1][0]))
    tag_map = _assign_beam_notes(
        raw_beams, spans, mm_per_pt=mm_per_pt, mark_sets=mark_sets, exclude=exclude
    )
    layer_str = ",".join(sorted(beam_layers))
    beams: list[BeamGeom] = []
    for i, item in enumerate(raw_beams, start=1):
        horiz, box, band_width_mm, centreline = item
        length_mm = round(((box[2] - box[0]) if horiz else (box[3] - box[1])) * mm_per_pt)
        tag, inline_w, inline_d = tag_map.get(i - 1, (None, None, None))
        width_mm = inline_w if centreline and inline_w is not None else band_width_mm
        beams.append(
            BeamGeom(
                id=f"BG{i}",
                horizontal=horiz,
                bbox=box,
                length_mm=length_mm,
                width_mm=width_mm,
                depth_mm=inline_d,
                tag=tag,
                layer=layer_str,
                centreline=centreline,
            )
        )
    return beams, band_boxes


def _beam_axes(segments: list[Segment], horizontal: bool, tol_pt: float) -> list[_BeamAxis]:
    aligned = [s for s in segments if s.horizontal is horizontal]
    aligned.sort(key=lambda s: s.y0 if horizontal else s.x0)
    groups: list[list[Segment]] = []
    for seg in aligned:
        coord = seg.y0 if horizontal else seg.x0
        if (
            not groups
            or abs(coord - (groups[-1][0].y0 if horizontal else groups[-1][0].x0)) > tol_pt
        ):
            groups.append([seg])
        else:
            groups[-1].append(seg)
    out: list[_BeamAxis] = []
    for grp in groups:
        coord = sum((s.y0 if horizontal else s.x0) for s in grp) / len(grp)
        raw_spans = sorted((s.x0, s.x1) if horizontal else (s.y0, s.y1) for s in grp)
        merged: list[tuple[float, float]] = []
        for lo, hi in raw_spans:
            if merged and lo - merged[-1][1] <= tol_pt:
                merged[-1] = (merged[-1][0], max(merged[-1][1], hi))
            else:
                merged.append((lo, hi))
        out.append(_BeamAxis(horizontal=horizontal, at=coord, spans=merged))
    return out


def _common_spans(
    a: list[tuple[float, float]], b: list[tuple[float, float]], min_len: float
) -> list[tuple[float, float]]:
    out: list[tuple[float, float]] = []
    for alo, ahi in a:
        for blo, bhi in b:
            lo, hi = max(alo, blo), min(ahi, bhi)
            if hi - lo >= min_len:
                out.append((lo, hi))
    return out


def _has_middle_axis(
    axes: list[_BeamAxis], a_at: float, b_at: float, ol: float, oh: float, min_span: float
) -> bool:
    for ax in axes:
        if a_at + 0.5 < ax.at < b_at - 0.5 and any(
            min(hi, oh) - max(lo, ol) >= min_span for lo, hi in ax.spans
        ):
            return True
    return False


def _other_keeps_junction(band: _BeamBand, other: _BeamBand) -> bool:
    """True when perpendicular ``other`` claims the corner/crossing where it meets ``band``."""
    passes_through = other.lo < band.a - 0.5 and other.hi > band.b + 0.5
    if not passes_through:
        return False
    band_passes = band.lo < other.a - 0.5 and band.hi > other.b + 0.5
    if not band_passes:
        return True
    w_band, w_other = band.b - band.a, other.b - other.a
    if abs(w_other - w_band) > 0.5:
        return w_other > w_band
    return not band.horizontal


def _subtract_interval(
    spans: list[tuple[float, float]], cut_lo: float, cut_hi: float
) -> list[tuple[float, float]]:
    if cut_hi <= cut_lo:
        return spans
    out: list[tuple[float, float]] = []
    for lo, hi in spans:
        if cut_hi <= lo or cut_lo >= hi:
            out.append((lo, hi))
        else:
            if cut_lo > lo:
                out.append((lo, cut_lo))
            if cut_hi < hi:
                out.append((cut_hi, hi))
    return out


def _assign_beam_notes(
    raw_beams: list[tuple[bool, Box, int | None, bool]],
    spans: list[Span],
    *,
    mm_per_pt: float,
    mark_sets: tuple[set[str], set[str], set[str], set[str]],
    exclude: list[Box],
) -> dict[int, tuple[str | None, int | None, int | None]]:
    """Matches beam marks (and optional inline section size) to beams, supporting both
    horizontal and vertical rotated CAD labels."""
    usable = [s for s in spans if not any(_inside(s.cx, s.cy, z) for z in exclude)]
    notes: list[tuple[Span, str, int | None, int | None]] = []
    for s in usable:
        text = plain_text(s.text).strip()
        if is_mark(text) and _family(s, *mark_sets) == "beam":
            w, d = _nearby_beam_size(s, usable)
            notes.append((s, normal_mark(text), w, d))
            continue
        m = _INLINE_MARK.match(text)
        if m and is_mark(m.group(1)):
            tag = normal_mark(m.group(1))
            if tag in mark_sets[2] or mark_family(tag) == "beam":
                pair = parse_inline_size(m.group(2).strip("()[] "))
                if pair is not None:
                    notes.append((s, tag, pair[0], pair[1]))

    reach_pt = BEAM_MARK_REACH_MM / mm_per_pt
    pairs: list[tuple[int, float, int, int]] = []
    for idx, (horiz, box, _, _) in enumerate(raw_beams):
        span_len = (box[2] - box[0]) if horiz else (box[3] - box[1])
        limit = min(reach_pt, max(span_len, reach_pt * 0.5))
        for nidx, (s, _, _, _) in enumerate(notes):
            dist = _distance(box, s.cx, s.cy)
            if dist <= limit:
                wrong_dir = 0 if s.horizontal is horiz else 1
                pairs.append((wrong_dir, dist, idx, nidx))
    out: dict[int, tuple[str | None, int | None, int | None]] = {}
    taken_notes: set[int] = set()
    for _, _, idx, nidx in sorted(pairs):
        if idx in out or nidx in taken_notes:
            continue
        _, tag, w, d = notes[nidx]
        out[idx] = (tag, w, d)
        taken_notes.add(nidx)
    return out


def _nearby_beam_size(mark: Span, spans: list[Span]) -> tuple[int | None, int | None]:
    """Reads an adjacent "(230X450)" span right next to a standalone beam mark."""
    unit = max(mark.height, mark.width, 4.0)
    for s in spans:
        if s is mark or s.horizontal is not mark.horizontal:
            continue
        dist = math.hypot(s.cx - mark.cx, s.cy - mark.cy)
        if dist > max(mark.width + s.width, 6 * unit):
            continue
        pair = parse_inline_size(plain_text(s.text).strip("()[] "))
        if pair is not None and max(pair) <= 1200:
            return pair
    return (None, None)


def _read_slabs(
    *,
    segments: list[Segment],
    marks: list[Mark],
    spans: list[Span],
    layers: set[str],
    slab_layers: set[str],
    band_boxes: list[Box],
    mm_per_pt: float,
    mark_sets: tuple[set[str], set[str], set[str], set[str]],
    exclude: list[Box],
) -> list[SlabGeom]:
    if not layers:
        return []
    segs = [
        g
        for g in segments
        if g.layer in layers
        and not g.dashed
        and g.length > 0.5
        and not any(_inside((g.x0 + g.x1) / 2, (g.y0 + g.y1) / 2, z) for z in exclude)
    ]
    if not segs:
        return []
    snap_pt = SLAB_SNAP_MM / mm_per_pt
    lines = _snap_segments(segs, snap_pt)
    if not lines:
        return []

    band_polys = [sbox(*b) for b in band_boxes]
    raw_polys: list[Polygon] = []
    for poly in polygonize(unary_union(lines)):
        clean = make_valid(poly) if not poly.is_valid else poly
        if not isinstance(clean, Polygon):
            continue
        x0, y0, x1, y1 = clean.bounds
        w_mm = (x1 - x0) * mm_per_pt
        h_mm = (y1 - y0) * mm_per_pt
        if clean.area * (mm_per_pt**2) < MIN_SLAB_AREA_MM2 or min(w_mm, h_mm) < MIN_SLAB_SIDE_MM:
            continue
        if any(
            clean.intersects(bp) and clean.intersection(bp).area >= 0.65 * clean.area
            for bp in band_polys
        ):
            continue
        raw_polys.append(clean)

    hole_polys = [Polygon(ring) for poly in raw_polys for ring in poly.interiors]
    usable_spans = [s for s in spans if not any(_inside(s.cx, s.cy, z) for z in exclude)]
    oblique_marks = [m for m in marks if m.sloping and m.layer in layers]

    slabs: list[SlabGeom] = []
    kept_polys: list[Polygon] = []
    for poly in sorted(raw_polys, key=lambda p: (p.bounds[1], p.bounds[0])):
        if any(poly.equals(hp) or (poly.area < hp.area and hp.covers(poly)) for hp in hole_polys):
            continue
        if _is_void_polygon(poly, oblique_marks, usable_spans, mm_per_pt):
            continue
        kept_polys.append(poly)

    layer_str = ",".join(sorted(slab_layers or layers))
    for i, poly in enumerate(kept_polys, start=1):
        x0, y0, x1, y1 = poly.bounds
        bbox = (round(x0, 2), round(y0, 2), round(x1, 2), round(y1, 2))
        w_mm = round((x1 - x0) * mm_per_pt)
        h_mm = round((y1 - y0) * mm_per_pt)
        length_mm, breadth_mm = max(w_mm, h_mm), min(w_mm, h_mm)
        bbox_area = (x1 - x0) * (y1 - y0)
        outer_rect = abs(Polygon(poly.exterior).area - bbox_area) <= 0.03 * bbox_area
        rectangular = outer_rect

        openings = _slab_openings(poly, mm_per_pt, usable_spans, outer_rect=outer_rect)
        tag, thickness_mm = _slab_annotations(poly, usable_spans, mark_sets)
        slabs.append(
            SlabGeom(
                id=f"SG{i}",
                bbox=bbox,
                length_mm=length_mm,
                breadth_mm=breadth_mm,
                thickness_mm=thickness_mm,
                tag=tag,
                layer=layer_str,
                rectangular=rectangular,
                openings=openings,
            )
        )
    return slabs


def _snap_segments(segs: list[Segment], snap_pt: float) -> list[LineString]:
    """Extends segment endpoints slightly onto nearby perpendicular lines to close gaps."""
    horiz = [g for g in segs if g.horizontal]
    vert = [g for g in segs if not g.horizontal]
    out: list[LineString] = []
    for g in horiz:
        x0, x1, y = g.x0, g.x1, (g.y0 + g.y1) / 2
        for v in vert:
            if v.y0 - snap_pt <= y <= v.y1 + snap_pt:
                if 0 < abs(v.x0 - x0) <= snap_pt:
                    x0 = min(x0, v.x0)
                if 0 < abs(v.x0 - x1) <= snap_pt:
                    x1 = max(x1, v.x0)
        out.append(LineString([(x0, y), (x1, y)]))
    for g in vert:
        x, y0, y1 = (g.x0 + g.x1) / 2, g.y0, g.y1
        for h in horiz:
            if h.x0 - snap_pt <= x <= h.x1 + snap_pt:
                if 0 < abs(h.y0 - y0) <= snap_pt:
                    y0 = min(y0, h.y0)
                if 0 < abs(h.y0 - y1) <= snap_pt:
                    y1 = max(y1, h.y0)
        out.append(LineString([(x, y0), (x, y1)]))
    return out


def _is_void_polygon(
    poly: Polygon, oblique: list[Mark], spans: list[Span], mm_per_pt: float
) -> bool:
    x0, y0, x1, y1 = poly.bounds
    pw, ph = x1 - x0, y1 - y0
    diag = [
        m
        for m in oblique
        if poly.buffer(1.0).contains(Point((m.x0 + m.x1) / 2, (m.y0 + m.y1) / 2))
        and (m.x1 - m.x0) >= 0.55 * pw
        and (m.y1 - m.y0) >= 0.55 * ph
    ]
    if len(diag) >= 2:
        return True
    area_mm2 = poly.area * (mm_per_pt**2)
    if area_mm2 <= 12_000_000:  # avoid treating whole multi-bay slab with word "OPEN" inside
        for s in spans:
            if poly.buffer(1.0).contains(Point(s.cx, s.cy)) and _VOID_WORDS.search(
                plain_text(s.text)
            ):
                return True
    return False


def _slab_openings(
    poly: Polygon, mm_per_pt: float, spans: list[Span], *, outer_rect: bool
) -> list[SlabOpeningGeom]:
    parts: list[tuple[Polygon, str]] = []
    for ring in poly.interiors:
        hole = Polygon(ring)
        desc = _opening_name(hole, spans) or "Opening"
        parts.append((hole, desc))
    if not outer_rect:
        diff = make_valid(sbox(*poly.bounds).difference(Polygon(poly.exterior)))
        geoms = getattr(diff, "geoms", [diff])
        for g in geoms:
            if isinstance(g, Polygon):
                parts.append((g, "Cut-out"))
    openings: list[SlabOpeningGeom] = []
    for part, desc in parts:
        if part.area * (mm_per_pt**2) < MIN_SLAB_OPENING_MM2:
            continue
        px0, py0, px1, py1 = part.bounds
        l_mm = round((px1 - px0) * mm_per_pt)
        b_mm = round((py1 - py0) * mm_per_pt)
        length_mm, breadth_mm = max(l_mm, b_mm), min(l_mm, b_mm)
        if min(length_mm, breadth_mm) < 100:
            continue
        openings.append(
            SlabOpeningGeom(
                bbox=(round(px0, 2), round(py0, 2), round(px1, 2), round(py1, 2)),
                description=desc,
                length_mm=length_mm,
                breadth_mm=breadth_mm,
            )
        )
    return sorted(openings, key=lambda o: (o.bbox[1], o.bbox[0]))


def _opening_name(hole: Polygon, spans: list[Span]) -> str | None:
    for s in spans:
        if hole.buffer(2.0).contains(Point(s.cx, s.cy)):
            m = _VOID_WORDS.search(plain_text(s.text))
            if m:
                return m.group(0).strip().title()
    return None


def _slab_annotations(
    poly: Polygon,
    spans: list[Span],
    mark_sets: tuple[set[str], set[str], set[str], set[str]],
) -> tuple[str | None, int | None]:
    inside = [s for s in spans if poly.buffer(2.0).contains(Point(s.cx, s.cy))]
    tag: str | None = None
    thickness: int | None = None
    for s in inside:
        text = plain_text(s.text).strip()
        if tag is None:
            if is_mark(text) and _family(s, *mark_sets) == "slab":
                tag = normal_mark(text)
            elif (m := _INLINE_MARK.match(text)) is not None and is_mark(m.group(1)):
                cand = normal_mark(m.group(1))
                if cand in mark_sets[3] or mark_family(cand) == "slab":
                    tag = cand
        if thickness is None and not _REBAR_NOISE.search(text):
            if (m := _SLAB_THK_PREFIX.search(text) or _SLAB_THK_SUFFIX.search(text)) is not None:
                val = int(m.group(1))
                if 50 <= val <= 600:
                    thickness = val
            elif (mi := _SLAB_THK_INCH.search(text)) is not None:
                val = round(float(mi.group(1) or mi.group(2)) * 25.4)
                if 50 <= val <= 600:
                    thickness = val
    return tag, thickness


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


def _family(
    span: Span,
    footing_marks: set[str],
    column_marks: set[str],
    beam_marks: set[str] = frozenset(),  # type: ignore[assignment]
    slab_marks: set[str] = frozenset(),  # type: ignore[assignment]
) -> str | None:
    mark = normal_mark(span.text)
    if mark in footing_marks:
        return "footing"
    if mark in column_marks:
        return "column"
    if mark in beam_marks:
        return "beam"
    if mark in slab_marks:
        return "slab"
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
