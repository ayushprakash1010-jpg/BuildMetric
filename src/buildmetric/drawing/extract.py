"""Reads one PDF page into a DrawingExtraction."""

from __future__ import annotations

import hashlib
from collections import Counter
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path
from typing import Literal

from buildmetric.drawing import pointers
from buildmetric.drawing.dxf import MARGIN_PT
from buildmetric.drawing.labels import find_room_labels, find_tags
from buildmetric.drawing.layers import auto_profile, layers_with
from buildmetric.drawing.models import (
    Box,
    DrawingExtraction,
    DrawingKind,
    RoomLabel,
    ScaleEstimate,
    Schedule,
    StrokeTextHit,
    StructuralSchedule,
    TagHit,
    TranscribedRow,
)
from buildmetric.drawing.ocr import ENV as OCR_ENV
from buildmetric.drawing.ocr import OcrError, TextReader, find_reader, read_stroke_text
from buildmetric.drawing.patterns import tag_order
from buildmetric.drawing.pdf import Segment, Span, read_page
from buildmetric.drawing.rotation import Frame, Turned, dominant_angle
from buildmetric.drawing.scale import PT_TO_PAPER_MM, calibrate
from buildmetric.drawing.schedule import find_schedules
from buildmetric.drawing.strokes import find_stroke_text
from buildmetric.drawing.structural_schedule import find_structural_schedules, with_transcribed
from buildmetric.drawing.titleblock import TitleBlock, read_title_block
from buildmetric.drawing.unlayered import is_unlayered, sort_lines
from buildmetric.geometry.edits import apply_edits, apply_structure_edits
from buildmetric.geometry.elevation import read_elevation
from buildmetric.geometry.exterior import external_faces
from buildmetric.geometry.floor import read_floor
from buildmetric.geometry.models import (
    AddOpening,
    AddRoom,
    AddWall,
    DrawingEdit,
    EditResult,
    FloorGeometry,
    RemoveOpening,
    RemoveWall,
)
from buildmetric.geometry.structure import read_structure

#: Margin (points) around a schedule table whose text is not part of the plan.
_SCHEDULE_MARGIN_PT = 4.0
#: Below this many text spans the PDF probably has its text drawn as lines (SHX fonts).
_MIN_TEXT_SPANS = 10
#: Lines cut shorter than this (points) by a region's edge are dropped.
_MIN_CLIPPED_PT = 1.0
#: Rows of strokes are taken as text drawn as lines only when there are at least this many
#: per text item on the page.
_STROKE_TEXT_SHARE = 0.25
#: Roles whose short lines are shapes (a jamb, a door leaf, a grid bubble), never text.
_SHAPE_ROLES = {"wall", "column", "edge", "door", "window", "grid"}
#: Sheet titles of structural drawings.
_STRUCTURAL_TITLE = (
    "FOUNDATION PLAN",
    "FOOTING LAYOUT",
    "FOOTING PLAN",
    "COLUMN LAYOUT",
    "COLUMN PLAN",
    "FRAMING PLAN",
    "FLOOR FRAMING",
    "BEAM LAYOUT",
    "PLINTH BEAM",
    "SLAB LAYOUT",
    "ROOF SLAB",
    "STRUCTURAL LAYOUT",
)
#: Sheet titles of architectural elevation drawings.
_ELEVATION_TITLE = ("ELEVATION", "FACADE", "FAÇADE")


def extract_drawing(
    path: str | Path,
    page: int = 0,
    *,
    source: str | None = None,
    profile: dict[str, str] | None = None,
    known_ratio: float | None = None,
    known_units: str | None = None,
    manual_ratio: float | None = None,
    manual_note: str = "",
    boundaries: list[tuple[float, float, float, float]] | None = None,
    region: Box | None = None,
    ocr: TextReader | Literal["auto"] | None = "auto",
    edits: list[DrawingEdit] | None = None,
    transcribed: list[TranscribedRow] | None = None,
    kind: DrawingKind = "architectural",
    paper_title: TitleBlock | None = None,
) -> DrawingExtraction:
    """Reads one page.

    ``kind`` says what to read: an architectural plan (rooms, walls, openings, door/window
    schedule) or a structural one (footings and columns, their schedules). The reading also
    suggests a kind from the layers, schedules and title, for the person who confirms it.

    ``profile`` (layer -> role) overrides the roles guessed from layer names. ``known_ratio``
    is an exact scale (100.0 for 1:100) that the caller knows, e.g. for a PDF made from a DXF
    (``known_units``: the units it states, to name the likely ones when the dimensions disagree).
    ``manual_ratio`` is a scale a human set (``manual_note`` says how); it wins over both. The
    dimensions are always read as a cross-check. ``boundaries`` are lines a human drew (page
    points) to close spaces where nothing on the drawing does (an open side of a corridor).

    ``region`` (page points) reads one plan cropped out of a sheet of several: tags, room
    labels, the scale and the geometry come from inside it; the door/window schedule and the
    title block from the whole page, wherever they sit on it.

    ``ocr`` reads text drawn as lines (SHX fonts): "auto" uses a local OCR engine if one is
    installed (``ocr.find_reader``), None reads none. The drawing never leaves this computer.

    ``edits`` are changes a person made on the drawing (``geometry/edits.py``): walls drawn or
    removed change the wall faces before they are read; the rest are applied to the reading.
    ``transcribed`` are structural schedule rows a person accepted from an AI transcription
    (kept with the drawing): they are parsed here like the rows found on the page.

    ``paper_title`` is a DXF's title block read from its paper space text
    (``DxfConversion.title_block``): it gives the fields the page's own text does not.
    """
    edits = edits or []
    path = Path(path)
    content = read_page(path, page)
    real_layers = sorted(
        {s.layer for s in content.spans}
        | {g.layer for g in content.segments}
        | {m.layer for m in content.marks}
    )
    guessed = auto_profile([layer for layer in real_layers if layer])
    guessed.update({k: v for k, v in (profile or {}).items() if k in guessed})

    # Text drawn as lines, read on this computer if an OCR engine is installed.
    shapes = {layer for layer, role in guessed.items() if role in _SHAPE_ROLES}
    stroke_rows = find_stroke_text(content.marks, skip_layers=shapes)
    if len(stroke_rows) < _STROKE_TEXT_SHARE * len(content.spans):
        # A page whose text is text: a few rows of strokes there are symbols (furniture,
        # hatching), not text.
        stroke_rows = []
    stroke_spans: list[Span | None] = [None] * len(stroke_rows)
    ocr_engine, ocr_failed = None, None
    if stroke_rows:
        reader = find_reader() if ocr == "auto" else ocr
        if reader is not None:
            try:
                stroke_spans, ocr_engine = read_stroke_text(path, page, stroke_rows, reader)
            except OcrError as exc:
                ocr_failed = str(exc)
    sheet = content.spans + [s for s in stroke_spans if s is not None]

    schedules = find_schedules(sheet)
    schedule_rows = [row for schedule in schedules for row in schedule.rows]
    structural = find_structural_schedules(sheet)
    exclude = [
        (
            x0 - _SCHEDULE_MARGIN_PT,
            y0 - _SCHEDULE_MARGIN_PT,
            x1 + _SCHEDULE_MARGIN_PT,
            y1 + _SCHEDULE_MARGIN_PT,
        )
        for x0, y0, x1, y1 in (
            s.bbox for s in [*schedules, *(structural if kind == "structural" else [])]
        )
    ]
    # Rows a person accepted from an AI transcription: read as if found here, after the tables
    # found were kept out of the plan (a transcribed table's box is only where it was asked).
    structural = with_transcribed(structural, transcribed or [])
    if region is not None:
        spans = [s for s in sheet if _inside(s.cx, s.cy, region)]
        segments = _clip(content.segments, region)
        marks = [m for m in content.marks if _inside(m.cx, m.cy, region)]
        slopes = [
            sl for sl in content.slopes if _inside((sl.ax + sl.bx) / 2, (sl.ay + sl.by) / 2, region)
        ]
        oblique = dict(Counter(m.layer for m in marks if m.sloping))
    else:
        spans, segments, marks, slopes, oblique = (
            sheet,
            content.segments,
            content.marks,
            content.slopes,
            content.oblique,
        )
    schedule_tags = {row.tag for row in schedule_rows}
    if kind in ("structural", "elevation"):
        tags, rooms = [], []  # marks are read with members or elevation datums
    else:
        tags = find_tags(spans, schedule_tags, exclude)
        rooms = find_room_labels(spans, exclude)
    scale = measured = calibrate(spans, segments, sheet=sheet, marks=marks)
    if manual_ratio:
        how = f"set by hand ({manual_note or 'no note'})"
        scale = _given_scale(manual_ratio, how, scale, "manual")
    elif known_ratio:
        scale = _given_scale(known_ratio, "from the drawing units (exact)", scale, "units")
        across = max(content.width, content.height) - 2 * MARGIN_PT
        scale.doubt = _units_doubt(scale, measured, known_units, across)
        if scale.doubt:
            scale.note = f"1:{known_ratio:.5g} as the DXF states. {scale.doubt}"

    is_raster = (
        content.images > 0
        and len(content.spans) == 0
        and len(content.segments) == 0
        and not content.slopes
    )
    # A page without CAD layers: its lines are sorted by how they are drawn.
    unlayered = False if is_raster else is_unlayered(content.segments, content.marks)
    sorted_lines = None
    if unlayered and scale.mm_per_pt:
        keep_out = exclude + [row.bbox for row in stroke_rows]
        sorted_lines = sort_lines(
            segments,
            marks,
            scale.mm_per_pt,
            page_size=(content.width, content.height),
            keep_out=keep_out,
        )
        segments, marks = sorted_lines.segments, sorted_lines.marks
        oblique = dict(Counter(m.layer for m in marks if m.sloping))
    roles = auto_profile([layer for layer in real_layers if layer])
    if sorted_lines is not None:
        roles.update(sorted_lines.roles)
    roles.update({k: v for k, v in (profile or {}).items() if k in roles})

    extraction = DrawingExtraction(
        source=source or path.name,
        kind=kind,
        suggested_kind=_suggest_kind(roles, segments, marks, sheet, structural),
        structural_schedules=structural,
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
        title_block=_with_paper(read_title_block(sheet, region), paper_title),
        layer_profile=roles,
        region=region,
        stroke_text=[
            StrokeTextHit(bbox=row.bbox, vertical=row.vertical, text=span.text if span else None)
            for row, span in zip(stroke_rows, stroke_spans, strict=True)
        ],
        ocr_engine=ocr_engine,
        unlayered=unlayered,
        is_raster=is_raster,
    )
    if kind == "structural":
        if scale.mm_per_pt:
            extraction.structure = read_structure(
                segments=segments,
                marks=marks,
                spans=spans,
                profile=roles,
                mm_per_pt=scale.mm_per_pt,
                footing_marks={r.tag for s in structural for r in s.footings},
                column_marks={r.tag for s in structural for r in s.columns},
                beam_marks={r.tag for s in structural for r in s.beams},
                slab_marks={r.tag for s in structural for r in s.slabs},
                exclude=exclude,
            )
        if edits:
            extraction.edits = list(edits)
            if extraction.structure is not None:
                extraction.edit_results = apply_structure_edits(
                    extraction.structure, extraction.edits
                )
    elif kind == "elevation":
        if scale.mm_per_pt:
            extraction.elevation = read_elevation(
                segments=segments,
                slopes=slopes,
                spans=spans,
                profile=roles,
                mm_per_pt=scale.mm_per_pt,
            )
        if edits:
            extraction.edits = list(edits)
    elif scale.mm_per_pt and (
        layers_with(roles, "wall")
        or (is_raster and any(isinstance(e, AddWall | AddRoom | AddOpening) for e in (edits or ())))
    ):
        widths = {row.tag: row.width_mm for row in schedule_rows}
        turned = Turned(None)
        if sorted_lines is None and not is_raster:
            turned = dominant_angle(segments, slopes, layers_with(roles, "wall"))
        extraction.edits = list(edits)
        if turned.turn is not None:
            extraction.geometry, extraction.edit_results, extraction.rooms = _read_turned(
                path,
                page,
                Frame(turned.turn, content.width, content.height),
                region=region,
                roles=roles,
                mm_per_pt=scale.mm_per_pt,
                rooms=rooms,
                tags=tags,
                widths=widths,
                boundaries=boundaries,
                edits=edits,
                exclude=exclude,
            )
        else:
            extraction.geometry = read_floor(
                segments=segments,
                spans=spans,
                profile=roles,
                mm_per_pt=scale.mm_per_pt,
                room_labels=rooms,
                tags=tags,
                widths=widths,
                oblique=oblique,
                marks=marks,
                boundaries=boundaries,
                added_walls=[(*e.a, *e.b, e.thickness_mm) for e in edits if isinstance(e, AddWall)],
                removed_walls=[e.box for e in edits if isinstance(e, RemoveWall)],
                removed_openings=[p for e in edits if isinstance(e, RemoveOpening) for p in e.at],
            )
            extraction.edit_results = apply_edits(extraction.geometry, extraction.edits)
            extraction.geometry.external = external_faces(extraction.geometry)
        if edits:
            pointers.place(extraction, content)
        if turned.finding:
            extraction.geometry.issues.append(turned.finding)
        if is_raster and not layers_with(roles, "wall"):
            extraction.geometry.issues = [
                msg
                for msg in extraction.geometry.issues
                if not msg.startswith("No lines found on the wall layers")
            ]
    elif edits:
        extraction.edits = list(edits)
    extraction.issues = _issues(extraction)
    notes = []
    if sorted_lines is not None:
        notes.append(sorted_lines.finding())
    elif unlayered and extraction.vector_lines:
        notes.append(
            "This page has no CAD layers. Once the scale is known (set it by hand if the "
            "dimensions do not give it), the reader sorts its lines by pen, dash pattern and "
            "shape (unlayered mode) to find the walls."
        )
    if stroke_rows:
        notes.append(_stroke_finding(extraction, ocr_failed))
    if region is not None:
        notes.append(
            "Only the cropped region of the page was read (tags, room labels, scale, walls); "
            "the door/window schedule and the title block were read from the whole page."
        )
    if edits and (
        (kind == "architectural" and extraction.geometry is None)
        or (kind == "structural" and extraction.structure is None)
        or (kind == "elevation" and extraction.elevation is None)
    ):
        notes.append(
            f"{len(edits)} edit(s) made on the drawing were not applied: no geometry was read "
            "from this reading. They are kept with the drawing."
        )
    extraction.issues = notes + extraction.issues
    return extraction


def _read_turned(
    path: Path,
    page: int,
    frame: Frame,
    *,
    region: Box | None,
    roles: dict[str, str],
    mm_per_pt: float,
    rooms: list[RoomLabel],
    tags: list[TagHit],
    widths: dict[str, int],
    boundaries: list[tuple[float, float, float, float]] | None,
    edits: list[DrawingEdit],
    exclude: list[Box],
) -> tuple[FloorGeometry, list[EditResult], list[RoomLabel]]:
    """A plan drawn at an angle, read square in a turned frame and turned back onto the page
    (``drawing/rotation.py``). Tags are read from the page as drawn; room labels as drawn too,
    or in the frame when written along the plan (two lines, name over size, read square there):
    whichever names more rooms, the frame's when both name as many. Their boxes, the lines a
    person drew and the edits made on the page are turned into the frame. Returns the geometry,
    the edits' results and the room labels (on the page)."""
    turned = read_page(path, page, turn=frame.turn)

    def kept(x: float, y: float) -> bool:
        return region is None or _inside(*frame.back((x, y)), region)

    segments = [g for g in turned.segments if kept((g.x0 + g.x1) / 2, (g.y0 + g.y1) / 2)]
    spans = [s for s in turned.spans if kept(s.cx, s.cy)]
    marks = [m for m in turned.marks if kept(m.cx, m.cy)]
    removes = [e for e in edits if isinstance(e, RemoveWall)]
    along = find_room_labels(spans, [frame.box_to(b) for b in exclude])
    if (sum(1 for r in along if r.name), len(along)) >= (
        sum(1 for r in rooms if r.name),
        len(rooms),
    ):
        labels, rooms = along, [frame.label_back(r) for r in along]
    else:
        labels = [frame.label(r) for r in rooms]

    def read(removed: list[Box]) -> FloorGeometry:
        return read_floor(
            segments=segments,
            spans=spans,
            profile=roles,
            mm_per_pt=mm_per_pt,
            room_labels=labels,
            tags=[frame.tag(tag) for tag in tags],
            widths=widths,
            oblique=dict(Counter(m.layer for m in marks if m.sloping)),
            marks=marks,
            boundaries=[frame.line(b) for b in boundaries or []],
            added_walls=[
                (*frame.to(e.a), *frame.to(e.b), e.thickness_mm)
                for e in edits
                if isinstance(e, AddWall)
            ],
            removed_walls=removed,
            removed_openings=[
                frame.to(p) for e in edits if isinstance(e, RemoveOpening) for p in e.at
            ],
        )

    # A removed wall's box is the box of the wall as read on the page: found in a reading
    # without it, so the wall's own box in the frame is what is left out.
    walls: dict[Box, Box] = {}
    if removes:
        walls = {frame.box_back(w.bbox): w.bbox for w in read([]).walls}
    geometry = read([frame.wall_box(e.box, walls) for e in removes])
    results = apply_edits(geometry, [frame.edit(e, walls) for e in edits])
    geometry.external = external_faces(geometry)
    frame.geometry_back(geometry)
    geometry.issues.insert(
        0,
        f"The walls run at {round(frame.turn, 2):g} degrees to the page: the plan was read "
        "turned square and what was found turned back onto the page (sizes are as read square). "
        "A wing at another angle is not read: crop it and read it on its own (one angle per "
        "crop).",
    )
    return geometry, results, rooms


def _with_paper(block: TitleBlock, paper: TitleBlock | None) -> TitleBlock:
    """The fields of the page's own title block, those it lacks from the paper space's."""
    if paper is None:
        return block
    given = {k: v for k, v in block.model_dump().items() if v is not None}
    return TitleBlock(**{**paper.model_dump(), **given})


def _inside(x: float, y: float, region: Box) -> bool:
    return region[0] <= x <= region[2] and region[1] <= y <= region[3]


def _clip(segments: list[Segment], region: Box) -> list[Segment]:
    """The parts of the lines inside the region."""
    x0, y0, x1, y1 = region
    out = []
    for g in segments:
        if g.horizontal:
            if not y0 <= g.y0 <= y1 or g.x1 < x0 or g.x0 > x1:
                continue
            a, b = max(g.x0, x0), min(g.x1, x1)
            if b - a >= _MIN_CLIPPED_PT:
                out.append(replace(g, x0=a, x1=b))
        else:
            if not x0 <= g.x0 <= x1 or g.y1 < y0 or g.y0 > y1:
                continue
            a, b = max(g.y0, y0), min(g.y1, y1)
            if b - a >= _MIN_CLIPPED_PT:
                out.append(replace(g, y0=a, y1=b))
    return out


def _stroke_finding(ex: DrawingExtraction, failed: str | None) -> str:
    n = len(ex.stroke_text)
    read = sum(1 for hit in ex.stroke_text if hit.text)
    found = (
        f"{n} row(s) of short strokes look like text drawn as lines (SHX fonts), which a PDF "
        "cannot give as text."
    )
    redo = (
        "Re-export the PDF with TrueType fonts or with SHX text kept as text, or install the "
        f"Tesseract OCR program on this computer (or set {OCR_ENV} to its path) and read again."
    )
    if failed:
        return f"{found} Local OCR could not read them ({failed}). {redo}"
    if ex.ocr_engine is None:
        return (
            f"{found} They were not read: no local OCR engine is installed, and reading a "
            f"drawing sends nothing online. Tags, room labels or the schedule may be missing. "
            f"{redo}"
        )
    return (
        f"{found} {ex.ocr_engine} read {read} of them on this computer (nothing was sent "
        "online); they are marked on the drawing. OCR can misread characters: check the tags, "
        "room names and sizes it read against the drawing."
        + (f" {n - read} row(s) could not be read." if read < n else "")
    )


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


#: Drawing units, in mm, the likelier ones first.
_UNITS_MM = {"mm": 1.0, "cm": 10.0, "m": 1000.0, "inches": 25.4, "feet": 304.8, "dm": 100.0}
#: A building, or a sheet of several plans, across (m); beyond it the units are in doubt when
#: another unit gives a size within it.
_ACROSS_M = (0.15, 300.0)
_LIKELY_M = (3.0, 300.0)


def _units_doubt(
    given: ScaleEstimate, measured: ScaleEstimate, units: str | None, across_pt: float
) -> str | None:
    """Why the units a DXF states may not be those it was drawn in: its dimensions agree on the
    scale of another unit, or, with no scale from them, the drawing would be of no likely size."""
    unit = _UNITS_MM.get(units or "")
    if unit is None or not given.ratio or not given.mm_per_pt:
        return None
    if measured.ratio is not None:
        times = given.ratio / measured.ratio
        if abs(times - 1) <= 0.005:
            return None
        drawn = next((u for u, mm in _UNITS_MM.items() if abs(times * mm / unit - 1) < 0.02), None)
        if drawn is None:
            return None  # an odd scale: said in the note, but not by the units
        how = f"{unit / _UNITS_MM[drawn]:.5g} times too long"
        if unit < _UNITS_MM[drawn]:
            how = f"{_UNITS_MM[drawn] / unit:.5g} times too short"
        return (
            f"The DXF states its units as {units}, but it reads as if it was drawn in {drawn}. "
            f"The dimension text suggests 1:{measured.ratio:g}, not 1:{given.ratio:g}: if it is "
            f"right, every length read here is {how}. Nothing was changed: choose Use the "
            "dimension text, not the DXF units under Scale, or set the units in CAD and export "
            "again."
        )
    across = across_pt * given.mm_per_pt / 1000
    if _ACROSS_M[0] <= across <= _ACROSS_M[1]:
        return None
    for drawn, mm in _UNITS_MM.items():
        size = across * mm / unit
        if drawn != units and _LIKELY_M[0] <= size <= _LIKELY_M[1]:
            return (
                f"The DXF states its units as {units}: so read, the drawing is {across:.3g} m "
                f"across. Drawn in {drawn} it is {size:.3g} m. Nothing was changed: check a "
                "length you know with measure, and set the scale by hand or the units in CAD if "
                "it is wrong."
            )
    return None


def _suggest_kind(
    roles: dict[str, str],
    segments: list[Segment],
    marks: list,
    sheet: list[Span],
    structural: list[StructuralSchedule],
) -> DrawingKind:
    """Structural when the sheet has structural schedules/titles/layers; elevation when its title
    names an elevation/facade (without structural items); architectural otherwise."""
    if structural:
        return "structural"
    if any(title in s.text.upper() for s in sheet for title in _STRUCTURAL_TITLE):
        return "structural"
    lines = Counter(roles.get(g.layer) for g in segments) + Counter(
        roles.get(m.layer) for m in marks
    )
    if lines["footing"] or lines["slab"] or (lines["beam"] and not lines["wall"]):
        return "structural"
    if any(title in s.text.upper() for s in sheet for title in _ELEVATION_TITLE):
        return "elevation"
    return "architectural"


def _elevation_issues(ex: DrawingExtraction) -> list[str]:
    issues: list[str] = []
    if ex.text_spans == 0 and ex.vector_lines == 0:
        what = "like a scan or an image" if ex.images else "empty"
        issues.append(
            f"This page has no text and no lines: it looks {what}. BuildMetric reads vector "
            "PDFs exported from CAD (or DXF files); ask for the CAD export of this drawing."
        )
        return issues
    if ex.scale.ratio is None:
        issues.append(f"Scale not calibrated: {ex.scale.note}")
    elif ex.scale.doubt:
        issues.append(f"Scale: {ex.scale.note}")
    if ex.elevation is None:
        issues.append(
            "Elevation heights and gables were not read (the scale is not calibrated): set the "
            "scale, or enter heights on Walls manually."
        )
        return issues
    el = ex.elevation
    issues.extend(f"Elevation: {issue}" for issue in el.issues)
    for datum in el.datums:
        if datum.needs_review and datum.notes:
            issues.append(f"Datum {datum.label}: {'; '.join(datum.notes)}")
    for gable in el.gables:
        if gable.needs_review and gable.notes:
            issues.append(f"Gable {gable.description}: {'; '.join(gable.notes)}")
    return issues


def _rows_for_several(schedules: Sequence[Schedule | StructuralSchedule], what: str) -> list[str]:
    """What is said of schedule rows for several tags or marks (``drawing/groups.py``)."""
    issues = []
    if grouped := [text for schedule in schedules for text in schedule.grouped]:
        issues.append(
            f"Schedule rows for several {what}s were read as a row for each: {'; '.join(grouped)}."
        )
    for schedule in schedules:
        if schedule.unread:
            issues.append(
                f"{len(schedule.unread)} row(s) of {schedule.heading} were not read, because the "
                f"{what}s they are for could not be told for sure: "
                f"{', '.join(repr(text) for text in schedule.unread)}. Enter their sizes by hand."
            )
    return issues


def _structural_issues(ex: DrawingExtraction) -> list[str]:
    issues: list[str] = []
    if ex.is_raster:
        if ex.scale.ratio is None:
            issues.append(
                "This page has no text and no lines: it looks like a scan or an image (assisted "
                "structural mode). Calibrate the scale from two known points, then draw footings, "
                "columns or beams (or run Crop OCR on schedules)."
            )
            return issues
        st = ex.structure
        has_traced = st is not None and bool(st.footings or st.columns or st.beams or st.slabs)
        if not has_traced:
            issues.append(
                f"Raster structural drawing calibrated at 1:{ex.scale.ratio:g} (no vector layers). "
                "Draw footings, columns or beams in the viewer, or run Crop OCR on a schedule box."
            )
        else:
            issues.append(
                "Raster assisted mode: structural members come only from your calibrated edits."
            )
            if st is not None:
                issues += [f"Structure: {issue}" for issue in st.issues]
        return issues
    if ex.scale.doubt:
        issues.append(f"Scale: {ex.scale.note}")
    footing_rows = [r for s in ex.structural_schedules for r in s.footings]
    column_rows = [r for s in ex.structural_schedules for r in s.columns]
    beam_rows = [r for s in ex.structural_schedules for r in s.beams]
    slab_rows = [r for s in ex.structural_schedules for r in s.slabs]
    if not ex.structural_schedules:
        issues.append(
            "No structural schedule found (looked for a heading containing SCHEDULE and "
            "FOOTING, COLUMN, BEAM or SLAB). Sizes come from the drawing alone; depths must be "
            "entered."
        )
    issues += _rows_for_several(ex.structural_schedules, "mark")
    for row in [*footing_rows, *column_rows, *beam_rows, *slab_rows]:
        issues += [f"Schedule {row.tag}: {note}" for note in row.notes]
    if ex.scale.ratio is None:
        issues.append(f"Scale not calibrated: {ex.scale.note}")
    if ex.structure is None:
        issues.append(
            "Structural members were not read from the drawing (the scale is not calibrated): "
            "set the scale, or enter them by hand."
        )
        return issues
    issues += [f"Structure: {issue}" for issue in ex.structure.issues]
    scheduled = (
        {r.tag for r in footing_rows}
        | {r.tag for r in column_rows}
        | {r.tag for r in beam_rows}
        | {r.tag for r in slab_rows}
    )
    drawn = Counter(
        e.tag
        for e in [
            *ex.structure.footings,
            *ex.structure.columns,
            *ex.structure.beams,
            *ex.structure.slabs,
        ]
        if e.tag
    )
    for tag, n in sorted(drawn.items()):
        if scheduled and tag not in scheduled:
            issues.append(f"Mark {tag} is used {n} time(s) on the plan but is not in a schedule.")
    if drawn:
        unused = sorted(t for t in scheduled if t not in drawn)
        if unused:
            issues.append(f"Schedule mark(s) not found on this plan: {', '.join(unused)}.")
    return issues


def _issues(ex: DrawingExtraction) -> list[str]:
    if ex.kind == "structural":
        return _structural_issues(ex)
    if ex.kind == "elevation":
        return _elevation_issues(ex)
    issues: list[str] = []
    if ex.is_raster:
        if ex.scale.ratio is None:
            issues.append(
                "This page has no text and no lines: it looks like a scan or an image (assisted "
                "mode). Calibrate the scale using two points of a known dimension, then use Draw "
                "tools or Crop OCR to measure interactively. Automatic raster takeoff is never "
                "performed."
            )
            return issues
        if ex.geometry is None:
            issues.append(
                f"Raster drawing calibrated at 1:{ex.scale.ratio:g} (no CAD wall layers). Use "
                "the Draw tools (draw room, draw wall, draw opening) to trace spaces on the "
                "scan, or use Crop OCR on labels/schedules to propose entries."
            )
            return issues
        issues.append(
            "Raster assisted mode: rooms, walls and openings come only from your calibrated "
            "edits on the scan."
        )
        issues += [f"Geometry: {issue}" for issue in ex.geometry.issues]
        return issues
    if ex.text_spans == 0 and ex.vector_lines == 0:
        what = "like a scan or an image" if ex.images else "empty"
        issues.append(
            f"This page has no text and no lines: it looks {what}. BuildMetric reads vector "
            "PDFs exported from CAD (or DXF files); ask for the CAD export of this drawing."
        )
        return issues
    if ex.text_spans < _MIN_TEXT_SPANS and not ex.stroke_text:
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
    issues += _rows_for_several(ex.schedules, "tag")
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

    otherwise = sorted(
        {(t.written, t.tag) for t in ex.tags if t.written}, key=lambda pair: tag_order(pair[1])
    )
    if otherwise:
        issues.append(
            "The plan writes some tags otherwise than the schedule: "
            f"{', '.join(f'{written} for {tag}' for written, tag in otherwise)}. "
            "Each was read as the same tag."
        )

    unnamed = sum(1 for room in ex.rooms if room.name is None)
    if unnamed:
        issues.append(f"{unnamed} room size label(s) have no room name above them.")
    if ex.scale.ratio is None:
        issues.append(f"Scale not calibrated: {ex.scale.note}")
    elif ex.scale.doubt or "suggests" in ex.scale.note:
        issues.append(f"Scale: {ex.scale.note}")
    if ex.geometry is None:
        if ex.scale.mm_per_pt is None:
            why = "the scale is not calibrated"
        elif ex.unlayered:
            why = "no line group has the wall role (unlayered mode; see Layers)"
        else:
            why = "no layer is mapped to walls"
        issues.append(
            f"Walls and room shapes were not read: {why}. Rooms come from labels only; enter "
            "walls and each opening's rooms by hand, or fix the layer roles and read again."
        )
    else:
        issues += [f"Geometry: {issue}" for issue in ex.geometry.issues]
    return issues
