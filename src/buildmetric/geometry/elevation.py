"""Elevation geometry reader: wall heights, horizontal steps, gable triangles, and datum
annotations from a vector elevation drawing.

Produces proposals only (``ElevationGeometry``): nothing writes to model entries until a user
reviews and confirms them. All coordinates use CAD-plotted PDF points (origin top-left, y down)
converted via ``mm_per_pt``.
"""

from __future__ import annotations

import itertools
import math
import re
from statistics import median

from buildmetric.drawing.pdf import Segment, SlopingLine, Span
from buildmetric.geometry.models import (
    Box,
    ElevationDatum,
    ElevationGeometry,
    ProposedGable,
    ProposedStep,
)

_SHAPE_ROLES = frozenset({"wall", "edge", "beam", "slab", "column"})
_SKIP_ROLES = frozenset({"dimension", "grid", "text"})
_HATCH_LAYER = re.compile(r"HATCH|PATT|TARAMA|SCHRAFFUR", re.I)

_MIN_WALL_MM = 250
_MIN_BAY_MM = 300
_MIN_GABLE_MM = 400
_STEP_MERGE_TOL_MM = 25
_HEIGHT_DIFF_WARN_MM = 60
_DATUM_ALIGN_TOL_MM = 300

#: Level datum labels: GL ±0.000, FFL +0.450, ROOF LVL +3.450 m, +3450, +3.000, PARAPET +7.350.
_DATUM_KEYWORD = re.compile(
    r"\b(?:GL|NGL|FGL|PLINTH|PL|FFL|SSL|SILL|LINTEL|EAVE|EAVES|RIDGE|APEX|ROOF|TERRACE|PARAPET"
    r"|SLAB|MUMTY|LVL|LEVEL|RL)\b",
    re.I,
)
_DATUM_SIGNED = re.compile(
    r"(?P<sign>[+\-\u00b1]|(?:\+/\-))\s*(?P<val>\d+(?:\.\d+)?)\s*(?P<unit>MM|M)?\b",
    re.I,
)
_DATUM_AFTER_KW = re.compile(
    r"(?P<val>\d+\.\d+)\s*(?P<unit>M)?\b|(?P<mm>\d{3,5})\s*(?P<mm_u>MM)\b",
    re.I,
)


def _round_mm(mm: float) -> int:
    val = round(mm)
    nearest5 = round(val / 5) * 5
    return nearest5 if abs(val - nearest5) <= 2 else val


def _select_layers(
    segments: list[Segment], slopes: list[SlopingLine], profile: dict[str, str]
) -> set[str] | None:
    """Layers carrying architectural facade geometry; None accepts all non-annotation layers."""
    layers = {g.layer for g in segments if g.layer} | {s.layer for s in slopes if s.layer}
    primary = {ly for ly in layers if profile.get(ly) in _SHAPE_ROLES}
    if primary:
        return primary
    fallback = {
        ly for ly in layers if profile.get(ly) not in _SKIP_ROLES and not _HATCH_LAYER.search(ly)
    }
    return fallback if fallback else None


def _parse_datum_mm(text: str) -> int | None:
    clean = " ".join(text.split())
    m = _DATUM_SIGNED.search(clean)
    if m:
        sign_str = m.group("sign")
        val = float(m.group("val"))
        unit = (m.group("unit") or "").lower()
        sign = -1 if sign_str == "-" else 1
        if unit == "mm":
            return sign * round(val)
        if unit == "m" or "." in m.group("val"):
            return sign * round(val * 1000)
        return sign * round(val)
    if _DATUM_KEYWORD.search(clean):
        m2 = _DATUM_AFTER_KW.search(clean)
        if m2:
            if m2.group("val"):
                return round(float(m2.group("val")) * 1000)
            if m2.group("mm"):
                return round(float(m2.group("mm")))
    return None


def _read_datums(spans: list[Span], mm_per_pt: float) -> list[ElevationDatum]:
    found: list[ElevationDatum] = []
    for sp in spans:
        height = _parse_datum_mm(sp.text)
        if height is None:
            continue
        found.append(
            ElevationDatum(
                id=f"LV{len(found) + 1}",
                label=" ".join(sp.text.split()),
                height_mm=height,
                y_pt=sp.cy,
                bbox=sp.bbox,
            )
        )
    # Bottom-to-top order on sheet (largest y first -> smallest y).
    found.sort(key=lambda d: (-d.y_pt, d.bbox[0]))
    for idx, d in enumerate(found, start=1):
        d.id = f"LV{idx}"
    return found


def read_elevation(
    *,
    segments: list[Segment],
    slopes: list[SlopingLine],
    spans: list[Span],
    profile: dict[str, str],
    mm_per_pt: float,
) -> ElevationGeometry:
    """Reads wall base/top horizontal bays, stepped heights, pitched gable triangles, and datum
    labels from a vector elevation sheet at ``mm_per_pt``. Proposals only."""
    datums = _read_datums(spans, mm_per_pt)
    allowed = _select_layers(segments, slopes, profile)

    def keep(layer: str, dashed: bool) -> bool:
        if dashed or _HATCH_LAYER.search(layer):
            return False
        return allowed is None or not layer or layer in allowed

    horiz = [g for g in segments if g.horizontal and keep(g.layer, g.dashed)]
    vert = [g for g in segments if not g.horizontal and keep(g.layer, g.dashed)]
    valid_slopes = [s for s in slopes if keep(s.layer, s.dashed)]

    issues: list[str] = []
    min_wall_pt = _MIN_WALL_MM / mm_per_pt
    min_bay_pt = _MIN_BAY_MM / mm_per_pt
    snap_pt = max(2.0, 50.0 / mm_per_pt)

    tall_vert = [v for v in vert if (v.y1 - v.y0) >= min_wall_pt]
    if not tall_vert and not valid_slopes:
        issues.append("No exterior wall or roof elevation outline was found at this scale.")
        return ElevationGeometry(mm_per_pt=mm_per_pt, datums=datums, issues=issues)

    # Determine ground/plinth baseline (largest y at bottom of exterior vertical edges or bottom
    # continuous horizontal baseline).
    bottom_ys = [v.y1 for v in tall_vert] + [h.y0 for h in horiz if (h.x1 - h.x0) >= min_bay_pt * 2]
    if not bottom_ys:
        issues.append("Could not determine elevation baseline.")
        return ElevationGeometry(mm_per_pt=mm_per_pt, datums=datums, issues=issues)

    # Bottommost cluster among vertical wall bottoms if vertical walls exist.
    ref_bottoms = [v.y1 for v in tall_vert] if tall_vert else bottom_ys
    max_y = max(ref_bottoms)
    base_cluster = [y for y in ref_bottoms if max_y - y <= snap_pt]
    y_base = median(base_cluster)

    # Annotate datums with scaled heights relative to y_base and flag discrepancies.
    zero_datum = next((d for d in datums if d.height_mm == 0), None)
    base_for_datums = zero_datum.y_pt if zero_datum is not None else y_base
    for d in datums:
        scaled = _round_mm((base_for_datums - d.y_pt) * mm_per_pt)
        d.scaled_height_mm = scaled
        # Check relative spacing when a zero datum exists or against the lowest datum.
        ref_d = zero_datum or (datums[0] if datums else None)
        if ref_d is not None and ref_d is not d:
            expected_dy = d.height_mm - ref_d.height_mm
            measured_dy = round((ref_d.y_pt - d.y_pt) * mm_per_pt)
            if abs(measured_dy - expected_dy) > _HEIGHT_DIFF_WARN_MM:
                d.needs_review = True
                d.notes.append(
                    f"Text difference {expected_dy} mm disagrees with scaled {measured_dy} mm."
                )

    # Collect X coordinates of vertical discontinuities and slope eaves to partition facade bays.
    raw_xs: list[float] = []
    for v in tall_vert:
        if v.y0 < y_base - min_wall_pt * 0.5:
            raw_xs.append(v.x0)
    for s in valid_slopes:
        raw_xs.extend((s.ax, s.bx))
    if not raw_xs:
        for h in horiz:
            raw_xs.extend((h.x0, h.x1))

    xs: list[float] = []
    for x in sorted(raw_xs):
        if not xs or x - xs[-1] > min_bay_pt * 0.6:
            xs.append(x)
        else:
            xs[-1] = (xs[-1] + x) / 2  # cluster closely coinciding verticals

    # Inspect horizontal wall envelope across each [x_left, x_right] bay above y_base.
    raw_bays: list[tuple[float, float, float]] = []  # (x0, x1, y_top)
    for x0, x1 in itertools.pairwise(xs):
        span = x1 - x0
        if span < min_bay_pt:
            continue
        # Must be supported by a baseline horizontal or bottoming vertical walls on either side
        # (filters roof eaves overhangs sticking beyond exterior corners).
        has_base = any(
            abs(h.y0 - y_base) <= snap_pt and min(h.x1, x1) - max(h.x0, x0) >= 0.6 * span
            for h in horiz
        )
        left_wall = any(
            abs(v.x0 - x0) <= snap_pt and abs(v.y1 - y_base) <= snap_pt for v in tall_vert
        )
        right_wall = any(
            abs(v.x0 - x1) <= snap_pt and abs(v.y1 - y_base) <= snap_pt for v in tall_vert
        )
        if not (has_base or (left_wall and right_wall)):
            continue
        tops = [
            h.y0
            for h in horiz
            if h.y0 <= y_base - min_wall_pt and min(h.x1, x1) - max(h.x0, x0) >= 0.7 * span
        ]
        if not tops:
            continue
        raw_bays.append((x0, x1, min(tops)))

    # Merge adjacent bays with equal height (within _STEP_MERGE_TOL_MM).
    merged: list[tuple[float, float, float]] = []
    tol_pt = _STEP_MERGE_TOL_MM / mm_per_pt
    for x0, x1, y_top in raw_bays:
        if merged and abs(merged[-1][1] - x0) <= snap_pt and abs(merged[-1][2] - y_top) <= tol_pt:
            prev_x0, _, prev_top = merged[-1]
            merged[-1] = (prev_x0, x1, (prev_top + y_top) / 2)
        else:
            merged.append((x0, x1, y_top))

    steps: list[ProposedStep] = []
    for idx, (x0, x1, y_top) in enumerate(merged, start=1):
        length_mm = _round_mm((x1 - x0) * mm_per_pt)
        height_mm = _round_mm((y_base - y_top) * mm_per_pt)
        if length_mm < _MIN_BAY_MM or height_mm < _MIN_WALL_MM:
            continue
        steps.append(
            ProposedStep(
                id=f"S{len(steps) + 1}",
                description=f"Bay {idx}" if len(merged) > 1 else "Wall elevation",
                length_mm=length_mm,
                height_mm=height_mm,
                bbox=(x0, y_top, x1, y_base),
            )
        )

    gables, gable_notes = _extract_gables(valid_slopes, y_base, mm_per_pt)
    issues.extend(gable_notes)

    uniform_height = steps[0].height_mm if len(steps) == 1 else None
    total_len = (
        sum(s.length_mm for s in steps)
        if steps
        else (max((g.base_mm for g in gables), default=None))
    )

    all_boxes: list[Box] = [s.bbox for s in steps] + [g.bbox for g in gables]
    bbox: Box | None = None
    if all_boxes:
        bbox = (
            min(b[0] for b in all_boxes),
            min(b[1] for b in all_boxes),
            max(b[2] for b in all_boxes),
            max(b[3] for b in all_boxes),
        )

    return ElevationGeometry(
        mm_per_pt=mm_per_pt,
        baseline_y_pt=y_base,
        total_length_mm=total_len,
        uniform_height_mm=uniform_height,
        steps=steps,
        gables=gables,
        datums=datums,
        bbox=bbox,
        issues=issues,
    )


def _extract_gables(
    slopes: list[SlopingLine], y_base: float, mm_per_pt: float
) -> tuple[list[ProposedGable], list[str]]:
    """Pairs rising/falling pitched roof slopes into triangular gables (and flags single slopes)."""
    min_pt = _MIN_GABLE_MM / mm_per_pt
    snap_pt = max(2.0, 50.0 / mm_per_pt)

    # Normalize left-to-right; filter out tiny chamfer ticks and nearly flat/vertical lines.
    directed: list[tuple[float, float, float, float]] = []
    for s in slopes:
        lx, ly, rx, ry = (s.ax, s.ay, s.bx, s.by) if s.ax <= s.bx else (s.bx, s.by, s.ax, s.ay)
        dx, dy = rx - lx, abs(ry - ly)
        if math.hypot(dx, dy) < min_pt or dx < snap_pt or dy < snap_pt:
            continue
        angle = math.degrees(math.atan2(dy, dx))
        if not (5.0 <= angle <= 85.0):
            continue
        if ry <= y_base + snap_pt and ly <= y_base + snap_pt:
            directed.append((lx, ly, rx, ry))

    # Up slopes: left y > right y (going up to apex in PDF y-down coords).
    ups = [seg for seg in directed if seg[3] < seg[1]]
    downs = [seg for seg in directed if seg[3] > seg[1]]
    used_downs: set[int] = set()
    used_ups: set[int] = set()
    gables: list[ProposedGable] = []
    issues: list[str] = []

    for ui, (ulx, uly, urx, ury) in enumerate(ups):
        best_di: int | None = None
        best_dist = snap_pt
        for di, (dlx, dly, _drx, _dry) in enumerate(downs):
            if di in used_downs:
                continue
            dist = math.hypot(dlx - urx, dly - ury)
            if dist <= best_dist:
                best_dist = dist
                best_di = di
        if best_di is None:
            continue
        dlx, dly, drx, dry = downs[best_di]
        used_ups.add(ui)
        used_downs.add(best_di)
        peak_x = (urx + dlx) / 2
        peak_y = (ury + dly) / 2
        eave_y = (uly + dry) / 2
        mismatch = abs(uly - dry) > snap_pt
        base_mm = _round_mm((drx - ulx) * mm_per_pt)
        height_mm = _round_mm((eave_y - peak_y) * mm_per_pt)
        if base_mm < _MIN_GABLE_MM or height_mm <= 0:
            continue
        eave_mm = _round_mm((y_base - eave_y) * mm_per_pt)
        notes = []
        if mismatch:
            eave_y = max(uly, dry)
            height_mm = _round_mm((eave_y - peak_y) * mm_per_pt)
            notes.append("Asymmetric gable eaves: check triangular height and base.")
        gables.append(
            ProposedGable(
                id=f"G{len(gables) + 1}",
                description=f"Gable {len(gables) + 1}",
                base_mm=base_mm,
                height_mm=height_mm,
                eave_height_mm=eave_mm if eave_mm > 0 else None,
                bbox=(ulx, peak_y, drx, eave_y),
                polygon=[(ulx, eave_y), (peak_x, peak_y), (drx, eave_y)],
                needs_review=mismatch,
                notes=notes,
            )
        )

    # Remaining unpaired clean roof slopes: propose as NEEDS_REVIEW mono-pitch triangles.
    for idx, seg in [(i, ups[i]) for i in range(len(ups)) if i not in used_ups] + [
        (i + len(ups), downs[i]) for i in range(len(downs)) if i not in used_downs
    ]:
        del idx
        lx, ly, rx, ry = seg
        base_mm = _round_mm((rx - lx) * mm_per_pt)
        height_mm = _round_mm(abs(ry - ly) * mm_per_pt)
        if base_mm < _MIN_GABLE_MM or height_mm < 250:
            continue
        eave_y = max(ly, ry)
        peak_y = min(ly, ry)
        peak_x = rx if ry < ly else lx
        eave_mm = _round_mm((y_base - eave_y) * mm_per_pt)
        gables.append(
            ProposedGable(
                id=f"G{len(gables) + 1}",
                description=f"Mono-pitch slope {len(gables) + 1}",
                base_mm=base_mm,
                height_mm=height_mm,
                eave_height_mm=eave_mm if eave_mm > 0 else None,
                bbox=(lx, peak_y, rx, eave_y),
                polygon=[(lx, eave_y), (peak_x, peak_y), (rx, eave_y)],
                needs_review=True,
                notes=["Single roof slope read: verify whether mono-pitch triangle or roof line."],
            )
        )
    return gables, issues
