"""What the drawing reader found on one PDF page.

Everything here is a reading of the drawing, not a quantity. A human reviews it, and the draft
builder (``draft.py``) turns it into building-model entries with CAD provenance.
"""

from __future__ import annotations

import hashlib
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from buildmetric.drawing.patterns import tag_order
from buildmetric.drawing.titleblock import TitleBlock
from buildmetric.geometry.models import (
    DrawingEdit,
    EditResult,
    ElevationGeometry,
    FloorGeometry,
    StructureGeometry,
)
from buildmetric.model.enums import OpeningKind

#: (x0, y0, x1, y1) in PDF points, origin top-left.
Box = tuple[float, float, float, float]

EXTRACTOR_VERSION = "0.5"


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


#: Fields added later are left out of a reading while empty: one made before them keeps its
#: fingerprint (``DrawingExtraction.fingerprint``).
_SaidLater = Annotated[list[str], Field(default_factory=list, exclude_if=lambda value: not value)]


class Schedule(BaseModel):
    heading: str
    bbox: Box
    rows: list[ScheduleRow]
    #: True when the size column was headed "H X W" instead of "W X H".
    height_first: bool = False
    #: Rows for several tags, as read ("'W2/W3' as W2, W3"), and rows whose tags could not be
    #: told for sure: not read (``drawing/groups.py``).
    grouped: _SaidLater
    unread: _SaidLater


class BarCallout(BaseModel):
    """One bar specification read from a reinforcement cell of a structural schedule: n bars of
    a diameter ("4-16Ø"), or bars of a diameter at a spacing ("8Ø @ 150 C/C"), and the words
    around them. What the text does not say stays None; doubts are in ``notes`` (bars drafted
    from it need review). Nothing here is a quantity."""

    #: The cell as written, and the part of it this callout was read from.
    text: str
    spec: str
    #: Bars in each member, or the spacing (mm); neither when the spacing is not read (zones).
    count: int | None = None
    spacing_mm: int | None = None
    #: None when the diameter cannot be read for sure (a US bar number on an imperial drawing).
    dia_mm: int | None = None
    #: Legs of a stirrup ("2L-8Ø @ 150").
    legs: int | None = None
    #: The way the bars run, as written (along L or B, both ways, along the short or long side).
    direction: Literal["length", "breadth", "both", "short", "long"] | None = None
    layers: list[Literal["top", "bottom"]] = Field(default_factory=list)
    #: What the header or the text calls the bars.
    role: Literal["main", "distribution", "tie", "extra"] | None = None
    #: Ties written as rings or hoops; bars written as cranked (bent up).
    ring: bool = False
    cranked: bool = False
    #: The spacing changes along the member ("@ 100 UPTO 600, REST @ 150"): not read.
    zoned: bool = False
    #: The reinforcement cell on the page.
    bbox: Box
    notes: list[str] = Field(default_factory=list)


class FootingScheduleRow(BaseModel):
    """One row of a footing schedule. Values the schedule does not give stay None."""

    tag: str
    length_mm: int | None = None
    breadth_mm: int | None = None
    #: Depth of the pad (at its edge, for a sloped footing: the schedule's "d").
    depth_mm: int | None = None
    #: Overall depth at the centre of a sloped footing (the schedule's "D").
    total_depth_mm: int | None = None
    #: Bars read from its reinforcement cell(s), left to right.
    reinforcement: list[BarCallout] = Field(default_factory=list)
    bbox: Box
    notes: list[str] = Field(default_factory=list)
    #: A doubt about the row itself (transcribed by AI and accepted by a person): what is
    #: drafted from it carries it, so its lines stay NEEDS_REVIEW until a person clears it.
    review_note: str | None = None


class ColumnScheduleRow(BaseModel):
    """One column size in a column schedule: rectangular (width x depth) or circular. A
    schedule with the marks across and the floors down gives one row per mark and floor range."""

    tag: str
    width_mm: int | None = None
    depth_mm: int | None = None
    diameter_mm: int | None = None
    #: The floors it applies to, as written ("GF TO FF"); None in a schedule of one size each.
    levels: str | None = None
    #: Bars read for this mark (and floor range), left to right or top to bottom.
    reinforcement: list[BarCallout] = Field(default_factory=list)
    bbox: Box
    notes: list[str] = Field(default_factory=list)
    #: A doubt about the row itself (transcribed by AI and accepted by a person): what is
    #: drafted from it carries it, so its lines stay NEEDS_REVIEW until a person clears it.
    review_note: str | None = None


class BeamScheduleRow(BaseModel):
    """One row of a beam schedule: mark (B1, FB1, PB1) and section width x depth (mm)."""

    tag: str
    width_mm: int | None = None
    depth_mm: int | None = None
    slab_thickness_mm: int | None = None
    on_ground: bool = False
    reinforcement: list[BarCallout] = Field(default_factory=list)
    bbox: Box
    notes: list[str] = Field(default_factory=list)
    #: A doubt about the row itself (transcribed by AI and accepted by a person): what is
    #: drafted from it carries it, so its lines stay NEEDS_REVIEW until a person clears it.
    review_note: str | None = None


class SlabScheduleRow(BaseModel):
    """One row of a slab schedule: mark (S1, SL1) and thickness (mm)."""

    tag: str
    thickness_mm: int | None = None
    reinforcement: list[BarCallout] = Field(default_factory=list)
    bbox: Box
    notes: list[str] = Field(default_factory=list)
    #: A doubt about the row itself (transcribed by AI and accepted by a person): what is
    #: drafted from it carries it, so its lines stay NEEDS_REVIEW until a person clears it.
    review_note: str | None = None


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
    #: Rows for several marks, as read, and rows whose marks could not be told for sure.
    grouped: _SaidLater
    unread: _SaidLater


#: The fields of a transcribed schedule row, as the deterministic row builders name them.
TranscribedField = Literal[
    "size",
    "length",
    "breadth",
    "depth",
    "total",
    "edge",
    "width",
    "diameter",
    "thickness",
    "slab_thickness",
    "location",
]
_Cell = Annotated[str, Field(min_length=1, max_length=80)]
_Mark = Annotated[str, Field(min_length=1, max_length=20, pattern=r"^[A-Z]{1,3}-?\d{1,3}[A-Z]?$")]


class TranscribedBars(BaseModel):
    """One reinforcement cell as printed, with the heading of its column (MAIN BARS, TIES)."""

    model_config = ConfigDict(extra="forbid")
    heading: Annotated[str, Field(max_length=80)] = ""
    text: _Cell


class TranscribedRow(BaseModel):
    """A structural schedule row the AI transcribed, as printed, and a person accepted. It is
    kept with the drawing and parsed at every reading by the same code as the rows the reader
    finds itself (``structural_schedule.with_transcribed``), with its review note."""

    model_config = ConfigDict(extra="forbid")
    schedule: Literal["footing", "column", "beam", "slab"]
    tag: _Mark
    #: The floors the row applies to, as printed (a column schedule with sizes by floor).
    levels: Annotated[str, Field(max_length=80)] | None = None
    cells: dict[TranscribedField, _Cell] = Field(default_factory=dict)
    bars: Annotated[list[TranscribedBars], Field(max_length=12)] = Field(default_factory=list)
    #: The schedule is in feet and inches.
    imperial: bool = False
    #: The table on the page (page points).
    box: Box
    review_note: Annotated[str, Field(min_length=1, max_length=400)]


class TagHit(BaseModel):
    tag: str
    layer: str
    bbox: Box
    in_schedule: bool
    #: What the plan writes, where that is not the schedule's own spelling (D1 for D-1).
    written: str | None = Field(default=None, exclude_if=lambda value: value is None)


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
    #: Why the units a DXF states may not be those it was drawn in. The scale stays the stated
    #: one until a person changes it.
    doubt: str | None = Field(default=None, exclude_if=lambda value: value is None)


class StrokeTextHit(BaseModel):
    """A row of text drawn as lines (SHX fonts), and what local OCR read there (None: not
    read)."""

    bbox: Box
    vertical: bool = False
    text: str | None = None


DrawingKind = Literal["architectural", "structural", "elevation"]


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
    #: The page has raster image(s) with no vector lines or CAD text (assisted scan mode).
    is_raster: bool = False
    #: Walls, spaces and openings read from the drawing lines (None if not possible).
    geometry: FloorGeometry | None = None
    #: Footings, columns, beams and slabs read from a structural drawing (None for architectural).
    structure: StructureGeometry | None = None
    #: Proposed wall heights, horizontal steps, gables and datums from an elevation sheet.
    elevation: ElevationGeometry | None = None
    #: Edits a person made on the drawing (stored with it, applied on every reading), and what
    #: each found in this reading.
    edits: list[DrawingEdit] = Field(default_factory=list)
    edit_results: list[EditResult] = Field(default_factory=list)
    #: Findings a human must look at (missing schedule rows, unnamed rooms, ...).
    issues: list[str] = Field(default_factory=list)

    @property
    def schedule_rows(self) -> list[ScheduleRow]:
        return [row for schedule in self.schedules for row in schedule.rows]

    def fingerprint(self) -> str:
        """The same for the same reading; another after a new revision, an edit on the drawing,
        a schedule row accepted, or the reader itself changed."""
        return hashlib.sha256(self.model_dump_json().encode("utf-8")).hexdigest()[:16]

    def tag_counts(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for hit in self.tags:
            counts[hit.tag] = counts.get(hit.tag, 0) + 1
        return dict(sorted(counts.items(), key=lambda kv: tag_order(kv[0])))
