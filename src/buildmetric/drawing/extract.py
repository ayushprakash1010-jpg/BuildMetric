"""Reads one PDF page into a DrawingExtraction."""

from __future__ import annotations

import hashlib
from collections import Counter
from pathlib import Path
from typing import Literal

from buildmetric.drawing.labels import find_room_labels, find_tags
from buildmetric.drawing.layers import auto_profile, layers_with
from buildmetric.drawing.models import DrawingExtraction, ScaleEstimate
from buildmetric.drawing.pdf import read_page
from buildmetric.drawing.scale import PT_TO_PAPER_MM, calibrate
from buildmetric.drawing.schedule import find_schedules
from buildmetric.drawing.titleblock import read_title_block
from buildmetric.geometry.floor import read_floor

#: Margin (points) around a schedule table whose text is not part of the plan.
_SCHEDULE_MARGIN_PT = 4.0
#: Below this many text spans the PDF probably has its text drawn as lines (SHX fonts).
_MIN_TEXT_SPANS = 10


def extract_drawing(
    path: str | Path,
    page: int = 0,
    *,
    source: str | None = None,
    profile: dict[str, str] | None = None,
    known_ratio: float | None = None,
    manual_ratio: float | None = None,
    manual_note: str = "",
    boundaries: list[tuple[float, float, float, float]] | None = None,
) -> DrawingExtraction:
    """Reads one page.

    ``profile`` (layer -> role) overrides the roles guessed from layer names. ``known_ratio``
    is an exact scale (100.0 for 1:100) that the caller knows, e.g. for a PDF made from a DXF.
    ``manual_ratio`` is a scale a human set (``manual_note`` says how); it wins over both. The
    dimensions are always read as a cross-check. ``boundaries`` are lines a human drew (page
    points) to close spaces where nothing on the drawing does (an open side of a corridor).
    """
    path = Path(path)
    content = read_page(path, page)
    used_layers = sorted({s.layer for s in content.spans} | {g.layer for g in content.segments})
    roles = auto_profile([layer for layer in used_layers if layer])
    roles.update({k: v for k, v in (profile or {}).items() if k in roles})
    schedules = find_schedules(content.spans)
    rows = [row for schedule in schedules for row in schedule.rows]
    exclude = [
        (
            x0 - _SCHEDULE_MARGIN_PT,
            y0 - _SCHEDULE_MARGIN_PT,
            x1 + _SCHEDULE_MARGIN_PT,
            y1 + _SCHEDULE_MARGIN_PT,
        )
        for x0, y0, x1, y1 in (s.bbox for s in schedules)
    ]
    schedule_tags = {row.tag for row in rows}
    tags = find_tags(content.spans, schedule_tags, exclude)
    rooms = find_room_labels(content.spans, exclude)
    scale = calibrate(content.spans, content.segments)
    if manual_ratio:
        how = f"set by hand ({manual_note or 'no note'})"
        scale = _given_scale(manual_ratio, how, scale, "manual")
    elif known_ratio:
        scale = _given_scale(known_ratio, "from the drawing units (exact)", scale, "units")

    extraction = DrawingExtraction(
        source=source or path.name,
        sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
        page=page,
        page_count=content.page_count,
        width_pt=content.width,
        height_pt=content.height,
        layers=content.layers,
        text_spans=len(content.spans),
        vector_lines=len(content.segments) + sum(content.oblique.values()),
        images=content.images,
        schedules=schedules,
        tags=tags,
        rooms=rooms,
        scale=scale,
        title_block=read_title_block(content.spans),
        layer_profile=roles,
    )
    if scale.mm_per_pt and layers_with(roles, "wall"):
        widths = {row.tag: row.width_mm for row in rows}
        extraction.geometry = read_floor(
            segments=content.segments,
            spans=content.spans,
            profile=roles,
            mm_per_pt=scale.mm_per_pt,
            room_labels=rooms,
            tags=tags,
            widths=widths,
            oblique=content.oblique,
            marks=content.marks,
            boundaries=boundaries,
        )
    extraction.issues = _issues(extraction)
    return extraction


def _given_scale(
    ratio: float, how: str, measured: ScaleEstimate, source: Literal["units", "manual"]
) -> ScaleEstimate:
    note = f"1:{ratio:.5g} {how}."
    if measured.ratio is not None and abs(measured.ratio / ratio - 1) > 0.005:
        note += (
            f" The dimension text suggests 1:{measured.ratio:g}; dimensions may be overridden, "
            "or the scale given is wrong."
        )
    return ScaleEstimate(
        ratio=ratio,
        mm_per_pt=ratio * PT_TO_PAPER_MM,
        samples=measured.samples,
        agreeing=measured.agreeing,
        stated=measured.stated,
        note=note,
        source=source,
    )


def _issues(ex: DrawingExtraction) -> list[str]:
    issues: list[str] = []
    if ex.text_spans == 0 and ex.vector_lines == 0:
        what = "like a scan or an image" if ex.images else "empty"
        issues.append(
            f"This page has no text and no lines: it looks {what}. BuildMetric reads vector "
            "PDFs exported from CAD (or DXF files); ask for the CAD export of this drawing."
        )
        return issues
    if ex.text_spans < _MIN_TEXT_SPANS:
        issues.append(
            f"Only {ex.text_spans} text item(s) found. The CAD text may have been exported as "
            "lines (SHX fonts); re-export the PDF with TrueType fonts or SHX text as text."
        )
    rows = ex.schedule_rows
    if not ex.schedules:
        issues.append(
            "No door/window schedule found (looked for a heading containing SCHEDULE and "
            "DOOR/WINDOW). Enter the opening types by hand."
        )
    duplicate_rows = [tag for tag, n in Counter(r.tag for r in rows).items() if n > 1]
    if duplicate_rows:
        issues.append(f"Tag(s) listed more than once in the schedule: {', '.join(duplicate_rows)}.")
    for row in rows:
        for note in row.notes:
            issues.append(f"Schedule {row.tag}: {note}")

    counts = ex.tag_counts()
    for tag, n in counts.items():
        if tag not in {r.tag for r in rows}:
            issues.append(f"Tag {tag} is used {n} time(s) on the plan but is not in the schedule.")
    unused = [r.tag for r in rows if r.tag not in counts]
    if unused:
        issues.append(f"Schedule tag(s) not found on this plan: {', '.join(unused)}.")

    unnamed = sum(1 for room in ex.rooms if room.name is None)
    if unnamed:
        issues.append(f"{unnamed} room size label(s) have no room name above them.")
    if ex.scale.ratio is None:
        issues.append(f"Scale not calibrated: {ex.scale.note}")
    elif "suggests" in ex.scale.note:
        issues.append(f"Scale: {ex.scale.note}")
    if ex.geometry is None:
        why = (
            "no layer is mapped to walls"
            if not layers_with(ex.layer_profile, "wall")
            else "the scale is not calibrated"
        )
        issues.append(
            f"Walls and room shapes were not read: {why}. Rooms come from labels only; enter "
            "walls and each opening's rooms by hand, or fix the layer roles and read again."
        )
    else:
        issues += [f"Geometry: {issue}" for issue in ex.geometry.issues]
    return issues
