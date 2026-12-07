"""What the drawing reader found on one PDF page.

Everything here is a reading of the drawing, not a quantity. A human reviews it, and the draft
builder (``draft.py``) turns it into building-model entries with CAD provenance.
"""

from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, Field

from buildmetric.drawing.titleblock import TitleBlock
from buildmetric.geometry.models import (
    DrawingEdit,
    EditResult,
    FloorGeometry,
    StructureGeometry,
)
from buildmetric.model.enums import OpeningKind

#: (x0, y0, x1, y1) in PDF points, origin top-left.
Box = tuple[float, float, float, float]

EXTRACTOR_VERSION = "0.4"


class ScheduleRow(BaseModel):
    tag: str
    kind: OpeningKind | None
    width_mm: int
    height_mm: int
    #: None when the schedule gives no usable sill (a window then needs a human to fill it in).
    sill_mm: int | None
    lintel_mm: int | None = None
    bbox: Box
    needs_review: bool = False
    notes: list[str] = Field(default_factory=list)


class Schedule(BaseModel):
    heading: str
    bbox: Box
    rows: list[ScheduleRow]
    #: True when the size column was headed "H X W" instead of "W X H".
    height_first: bool = False


class FootingScheduleRow(BaseModel):
    """One row of a footing schedule. Values the schedule does not give stay None."""

    tag: str
    length_mm: int | None = None
    breadth_mm: int | None = None
    #: Depth of the pad (at its edge, for a sloped footing: the schedule's "d").
    depth_mm: int | None = None
    #: Overall depth at the centre of a sloped footing (the schedule's "D").
    total_depth_mm: int | None = None
    bbox: Box
    notes: list[str] = Field(default_factory=list)


class ColumnScheduleRow(BaseModel):
    """One column size in a column schedule: rectangular (width x depth) or circular. A
    schedule with the marks across and the floors down gives one row per mark and floor range."""

    tag: str
    width_mm: int | None = None
    depth_mm: int | None = None
    diameter_mm: int | None = None
    #: The floors it applies to, as written ("GF TO FF"); None in a schedule of one size each.
    levels: str | None = None
    bbox: Box
    notes: list[str] = Field(default_factory=list)


class BeamScheduleRow(BaseModel):
    """One row of a beam schedule: mark (B1, FB1, PB1) and section width x depth (mm)."""

    tag: str
    width_mm: int | None = None
    depth_mm: int | None = None
    slab_thickness_mm: int | None = None
    on_ground: bool = False
    bbox: Box
    notes: list[str] = Field(default_factory=list)


class SlabScheduleRow(BaseModel):
    """One row of a slab schedule: mark (S1, SL1) and thickness (mm)."""

    tag: str
    thickness_mm: int | None = None
    bbox: Box
    notes: list[str] = Field(default_factory=list)


class StructuralSchedule(BaseModel):
    kind: Literal["footing", "column", "beam", "slab"]
    heading: str
    bbox: Box
    footings: list[FootingScheduleRow] = Field(default_factory=list)
    columns: list[ColumnScheduleRow] = Field(default_factory=list)
    beams: list[BeamScheduleRow] = Field(default_factory=list)
    slabs: list[SlabScheduleRow] = Field(default_factory=list)
    #: Marks across the top and floors down the side (column schedules).
    transposed: bool = False


class TagHit(BaseModel):
    tag: str
    layer: str
    bbox: Box
    in_schedule: bool


class RoomLabel(BaseModel):
    """A size label such as "3600X3000" and the room name written above it."""

    text: str
    name: str | None
    #: Longer side first: the label's order is not reliable (both 3600X3000 and 3000X3600 occur).
    length_mm: int
    breadth_mm: int
    bbox: Box
    name_bbox: Box | None = None


class ScaleEstimate(BaseModel):
    """Drawing scale calibrated from dimension text against dimension-line lengths."""

    #: Real millimetres per paper millimetre (100.0 means 1:100). None if not calibrated.
    ratio: float | None = None
    #: Real millimetres per PDF point; what the viewer uses to measure.
    mm_per_pt: float | None = None
    #: Dimension texts paired with a dimension line.
    samples: int = 0
    #: Samples within the agreement tolerance of the estimate.
    agreeing: int = 0
    #: Scales written on the sheet, e.g. ["1:100"].
    stated: list[str] = Field(default_factory=list)
    note: str = ""
    #: Where ``ratio`` came from: the dimension text, the units a DXF states, or a human
    #: (two points a known length apart).
    source: Literal["dimensions", "units", "manual"] = "dimensions"


class StrokeTextHit(BaseModel):
    """A row of text drawn as lines (SHX fonts), and what local OCR read there (None: not
    read)."""

    bbox: Box
    vertical: bool = False
    text: str | None = None


DrawingKind = Literal["architectural", "structural"]


class DrawingExtraction(BaseModel):
    extractor_version: str = EXTRACTOR_VERSION
    source: str
    #: How the drawing was read: as an architectural plan (rooms, walls, openings) or a
    #: structural one (footings, columns, ...). A person confirms it.
    kind: DrawingKind = "architectural"
    #: What the drawing looks like, from its layers, schedules and title (for the person who
    #: confirms ``kind``).
    suggested_kind: DrawingKind = "architectural"
    sha256: str
    page: int
    page_count: int
    width_pt: float
    height_pt: float
    layers: list[str]
    text_spans: int
    #: Horizontal/vertical lines read from the page, and raster images on it.
    vector_lines: int = 0
    images: int = 0
    schedules: list[Schedule]
    #: Footing, column, beam and slab schedules (read on every drawing; used by structural
    #: readings).
    structural_schedules: list[StructuralSchedule] = Field(default_factory=list)
    tags: list[TagHit]
    rooms: list[RoomLabel]
    scale: ScaleEstimate
    title_block: TitleBlock = Field(default_factory=TitleBlock)
    #: Layer -> role (wall, door, dimension, ...) used for this reading.
    layer_profile: dict[str, str] = Field(default_factory=dict)
    #: The part of the page read (page points), when a person cropped one plan out of a
    #: sheet; None reads the whole page. The schedule and title block are read from the whole
    #: page either way.
    region: Box | None = None
    #: Text drawn as lines (SHX fonts), and the local OCR engine that read it (None: no engine).
    stroke_text: list[StrokeTextHit] = Field(default_factory=list)
    ocr_engine: str | None = None
    #: The page has no CAD layers: its lines were sorted by pen, pattern and shape into
    #: "(no layer) ..." groups (see ``drawing/unlayered.py``).
    unlayered: bool = False
    #: Walls, spaces and openings read from the drawing lines (None if not possible).
    geometry: FloorGeometry | None = None
    #: Footings, columns, beams and slabs read from a structural drawing (None for architectural).
    structure: StructureGeometry | None = None
    #: Edits a person made on the drawing (stored with it, applied on every reading), and what
    #: each found in this reading.
    edits: list[DrawingEdit] = Field(default_factory=list)
    edit_results: list[EditResult] = Field(default_factory=list)
    #: Findings a human must look at (missing schedule rows, unnamed rooms, ...).
    issues: list[str] = Field(default_factory=list)

    @property
    def schedule_rows(self) -> list[ScheduleRow]:
        return [row for schedule in self.schedules for row in schedule.rows]

    def tag_counts(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for hit in self.tags:
            counts[hit.tag] = counts.get(hit.tag, 0) + 1
        return dict(sorted(counts.items(), key=lambda kv: _tag_sort_key(kv[0])))


def _tag_sort_key(tag: str) -> tuple[str, int, str]:
    # D2 before D10; W5 before W5'.
    m = re.match(r"([A-Za-z]*)(\d*)(.*)", tag)
    assert m is not None  # the pattern matches any string
    return (m.group(1), int(m.group(2) or 0), m.group(3))
