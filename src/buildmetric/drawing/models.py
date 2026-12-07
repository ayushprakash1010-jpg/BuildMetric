"""What the drawing reader found on one PDF page.

Everything here is a reading of the drawing, not a quantity. A human reviews it, and the draft
builder (``draft.py``) turns it into building-model entries with CAD provenance.
"""

from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, Field

from buildmetric.drawing.titleblock import TitleBlock
from buildmetric.geometry.models import DrawingEdit, EditResult, FloorGeometry
from buildmetric.model.enums import OpeningKind

#: (x0, y0, x1, y1) in PDF points, origin top-left.
Box = tuple[float, float, float, float]

EXTRACTOR_VERSION = "0.3"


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


class DrawingExtraction(BaseModel):
    extractor_version: str = EXTRACTOR_VERSION
    source: str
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
