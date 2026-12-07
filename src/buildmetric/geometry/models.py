"""What the geometry reader found: walls, spaces (room polygons) and openings.

Positions are PDF points on the page (for the overlay); sizes are real millimetres.
"""

from __future__ import annotations

from pydantic import BaseModel, Field

Box = tuple[float, float, float, float]


class WallGeom(BaseModel):
    id: str
    horizontal: bool
    #: Wall rectangle on the page (points).
    bbox: Box
    length_mm: int
    thickness_mm: int
    description: str
    openings: list[str] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


class SpaceGeom(BaseModel):
    id: str
    #: Index into DrawingExtraction.rooms of the label inside this space, if any.
    label: int | None
    #: Every label inside the space (more than one means a wall may be missing).
    labels: list[int] = Field(default_factory=list)
    name: str | None
    polygon: list[tuple[float, float]]
    bbox: Box
    area_m2: float
    #: Bounding size, longer side first.
    length_mm: int
    breadth_mm: int
    rectangular: bool
    #: Wall face lengths around the space (for non-rectangular rooms, and rooms open on a side:
    #: the open stretches are left out).
    edges_mm: list[int] = Field(default_factory=list)
    #: Stretches of the outline with no wall: along an edge-layer line (a railing, a cut-out or
    #: courtyard outline) or a boundary line drawn by a person.
    open_mm: list[int] = Field(default_factory=list)
    #: Rectangles (length, breadth) of the bounding box that are not part of the space; None
    #: when they cannot be split into rectangles (sloping sides).
    cutouts_mm: list[tuple[int, int]] | None = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


class OpeningGeom(BaseModel):
    id: str
    tag: str | None
    #: Index into DrawingExtraction.tags of the tag given to this opening.
    tag_hit: int | None = None
    bbox: Box
    width_mm: int
    thickness_mm: int
    wall: str | None
    #: Space ids on either side; one entry for an opening in an external wall.
    spaces: list[str]
    notes: list[str] = Field(default_factory=list)


class GridLine(BaseModel):
    label: str
    horizontal: bool
    #: Page coordinate (y for horizontal lines, x for vertical), in points.
    at_pt: float


class FloorGeometry(BaseModel):
    mm_per_pt: float
    walls: list[WallGeom]
    spaces: list[SpaceGeom]
    openings: list[OpeningGeom]
    grid: list[GridLine]
    #: Breaks in one wall face that were not read as openings (page points, for the overlay).
    unexplained_gaps: list[Box] = Field(default_factory=list)
    #: Areas closed only by edge or boundary lines (courtyards, cut-outs): not rooms (page
    #: points, for the overlay).
    open_areas: list[Box] = Field(default_factory=list)
    issues: list[str] = Field(default_factory=list)
