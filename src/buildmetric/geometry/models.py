"""What the geometry reader found: walls, spaces (room polygons) and openings; and the edits a
person made on the drawing.

Positions are PDF points on the page (for the overlay); sizes are real millimetres.
"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

Box = tuple[float, float, float, float]
Point = tuple[float, float]

#: Page points: a click this close to an opening or wall picks it (about 50 mm at 1:100).
PICK_PT = 1.5


def _absent(value: object) -> bool:
    """Fields added later are left out of a reading while unset, so a reading made before them
    keeps its fingerprint (``DrawingExtraction.fingerprint``)."""
    return value is None


_Finite = Annotated[float, Field(allow_inf_nan=False)]
_PagePoint = tuple[_Finite, _Finite]
_PageBox = tuple[_Finite, _Finite, _Finite, _Finite]
#: Points of the shapes an edit applies to (one click each; several to change several at once).
_Targets = Annotated[list[_PagePoint], Field(min_length=1, max_length=500)]
_Name = Annotated[str, Field(min_length=1, max_length=80, pattern=r"\S")]
#: What is still to be checked about an edit (one accepted from an AI proposal): it goes on the
#: model entry the edit makes, as its ``review_note``. None: the person's own reading.
_Note = Annotated[str, Field(min_length=1, max_length=400, pattern=r"\S")]
_Tag = Annotated[
    str, Field(min_length=1, max_length=20, pattern=r"^[A-Za-z0-9][A-Za-z0-9 ._'/-]*$")
]


class _Edit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    #: Given by the app when the edit is stored ("E1", "E2", ...).
    id: str = Field("", max_length=12)


class NameSpace(_Edit):
    """Give the spaces at these points a room name (an unnamed electrical room, a renamed
    hall)."""

    action: Literal["name_space"] = "name_space"
    at: _Targets
    name: _Name
    review_note: _Note | None = None


class SpaceKind(_Edit):
    """The spaces at these points are not rooms: ``not_room`` (a shaft or a void between walls,
    inside the building) or ``open`` (a duct or light well open to the sky: its walls' faces
    are external faces). ``room`` makes them rooms again."""

    action: Literal["space_kind"] = "space_kind"
    at: _Targets
    kind: Literal["room", "not_room", "open"]


class TagOpening(_Edit):
    """Give the openings at these points this tag: one D4 of several made a D4P. ``like`` is the
    schedule type whose size a new tag takes (D4P like D4)."""

    action: Literal["tag_opening"] = "tag_opening"
    at: _Targets
    tag: _Tag
    like: _Tag | None = None
    review_note: _Note | None = None


class RemoveOpening(_Edit):
    """The openings at these points are not openings (a gap read by mistake)."""

    action: Literal["remove_opening"] = "remove_opening"
    at: _Targets


class AddOpening(_Edit):
    """An opening the reader missed: drawn along its wall from one jamb (``a``) to the other
    (``b``)."""

    action: Literal["add_opening"] = "add_opening"
    a: _PagePoint
    b: _PagePoint
    tag: _Tag | None = None
    like: _Tag | None = None


class RemoveWall(_Edit):
    """The wall in this box (as read when the edit was made) is not a wall: its face lines are
    left out, so the spaces either side become one."""

    action: Literal["remove_wall"] = "remove_wall"
    box: _PageBox


class AddWall(_Edit):
    """A wall the drawing does not show on a wall layer: its centre line from ``a`` to ``b``
    (taken as horizontal or vertical) and its thickness. Ends clicked a little short of a wall
    are taken to it."""

    action: Literal["add_wall"] = "add_wall"
    a: _PagePoint
    b: _PagePoint
    thickness_mm: int = Field(ge=50, le=600)


class AddRoom(_Edit):
    """A rectangular room drawn by hand where no closed space was found."""

    action: Literal["add_room"] = "add_room"
    box: _PageBox
    name: _Name


class TagStructure(_Edit):
    """Give structural members (footings, columns, beams or slabs) at these points a mark.
    ``review_note``: see ``NameSpace.review_note`` (the members drafted carry it)."""

    action: Literal["tag_structure"] = "tag_structure"
    element: Literal["footing", "column", "beam", "slab"]
    at: _Targets
    tag: _Tag
    review_note: _Note | None = None


class RemoveStructure(_Edit):
    """Remove structural members read by mistake at these points (e.g. a wall-layer symbol)."""

    action: Literal["remove_structure"] = "remove_structure"
    element: Literal["footing", "column", "beam", "slab"]
    at: _Targets


class AddFooting(_Edit):
    """A rectangular footing outline drawn by hand on the structural drawing."""

    action: Literal["add_footing"] = "add_footing"
    box: _PageBox
    tag: _Tag | None = None


class AddColumn(_Edit):
    """A rectangular or circular column outline drawn by hand on the structural drawing."""

    action: Literal["add_column"] = "add_column"
    box: _PageBox
    tag: _Tag | None = None
    circular: bool = False


class AddBeam(_Edit):
    """A beam drawn from ``a`` to ``b`` (taken horizontal or vertical), optional width in mm."""

    action: Literal["add_beam"] = "add_beam"
    a: _PagePoint
    b: _PagePoint
    width_mm: int | None = Field(default=None, ge=50, le=1200)
    tag: _Tag | None = None


DrawingEdit = Annotated[
    NameSpace
    | SpaceKind
    | TagOpening
    | RemoveOpening
    | AddOpening
    | RemoveWall
    | AddWall
    | AddRoom
    | TagStructure
    | RemoveStructure
    | AddFooting
    | AddColumn
    | AddBeam,
    Field(discriminator="action"),
]


class EditResult(BaseModel):
    """What one edit changed in this reading."""

    id: str
    #: Shapes found at the edit's points (or made by it), out of the points given.
    found: int
    of: int
    #: Geometry ids changed or made (spaces, openings, walls).
    targets: list[str] = Field(default_factory=list)
    #: What the edit does, in words.
    text: str = ""
    note: str = ""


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
    #: On a plan read turned (``FloorGeometry.turn_deg``): the wall's outline on the page,
    #: closed; ``bbox`` is the box round it.
    outline: list[tuple[float, float]] | None = Field(default=None, exclude_if=_absent)


class SpaceGeom(BaseModel):
    id: str
    #: Index into DrawingExtraction.rooms of the label inside this space, if any.
    label: int | None
    #: Every label inside the space (more than one means a wall may be missing).
    labels: list[int] = Field(default_factory=list)
    name: str | None
    polygon: list[tuple[float, float]]
    #: Holes in the space (a courtyard or cut-out it runs round), page points.
    holes: list[list[tuple[float, float]]] = Field(default_factory=list)
    bbox: Box
    #: A point inside the space (page points): where an edit picked from a list applies.
    point: tuple[float, float] | None = None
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
    #: room; not_room (a shaft, a void: inside the building, not measured); open (a duct or
    #: light well open to the sky: its walls' faces are external). Set by a person.
    kind: Literal["room", "not_room", "open"] = "room"
    #: What is still to be checked about its name (see ``NameSpace.review_note``).
    review_note: str | None = None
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
    #: What is still to be checked about its tag (see ``TagOpening.review_note``).
    review_note: str | None = None
    notes: list[str] = Field(default_factory=list)
    #: On a plan read turned: the opening's outline on the page (see ``WallGeom.outline``).
    outline: list[tuple[float, float]] | None = Field(default=None, exclude_if=_absent)


class GridLine(BaseModel):
    label: str
    horizontal: bool
    #: Page coordinate (y for horizontal lines, x for vertical), in points.
    at_pt: float


class ExternalGeom(BaseModel):
    """One outline of the outside faces of the walls: round the building (``outside``), or
    round a courtyard, cut-out, duct or light well inside it (``inner``)."""

    id: str
    kind: Literal["outside", "inner"]
    #: The outline (page points), closed.
    ring: list[tuple[float, float]]
    bbox: Box
    #: Length of the outline along walls (and openings in them), mm.
    length_mm: int
    #: Length along edge or boundary lines, with no wall: not a wall face, left out (mm).
    open_mm: int = 0
    #: Openings in the walls along this outline.
    openings: list[str] = Field(default_factory=list)
    #: What the inner outline goes round: "open area", or the names of spaces marked open.
    around: str | None = None
    notes: list[str] = Field(default_factory=list)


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
    #: The solid parts of the plan (walls, columns, openings in walls; page points): with the
    #: spaces, they make up the building's outline for its external faces.
    solids: list[Box] = Field(default_factory=list)
    #: The outlines of the outside faces of the walls (see ``geometry/exterior.py``).
    external: list[ExternalGeom] = Field(default_factory=list)
    #: Tags (indexes into DrawingExtraction.tags) of openings a person removed: not placed, and
    #: not to be placed again.
    dismissed_tags: list[int] = Field(default_factory=list)
    #: Openings a person removed (page points): left out before the spaces were closed.
    removed_openings: list[Box] = Field(default_factory=list)
    issues: list[str] = Field(default_factory=list)
    #: Degrees the page was turned by to read a plan drawn at an angle (``drawing/rotation.py``);
    #: None for a plan read as drawn. Positions are on the page either way.
    turn_deg: float | None = Field(default=None, exclude_if=_absent)


class FootingGeom(BaseModel):
    """A footing outline on a structural drawing (a closed rectangle on a footing layer)."""

    id: str
    bbox: Box
    #: Sizes measured on the drawing, mm (as drawn: x then y).
    length_mm: int
    breadth_mm: int
    #: The mark written at it (F1), None if none is near.
    tag: str | None = None
    layer: str = ""
    notes: list[str] = Field(default_factory=list)
    #: What is still to be checked about its mark (see ``TagStructure.review_note``).
    review_note: str | None = None


class ColumnGeom(BaseModel):
    """A column outline: a closed rectangle (width x depth) or circle (diameter)."""

    id: str
    bbox: Box
    width_mm: int | None = None
    depth_mm: int | None = None
    diameter_mm: int | None = None
    tag: str | None = None
    layer: str = ""
    #: Found as a small closed square on a wall layer (no column layer has any).
    on_wall_layer: bool = False
    notes: list[str] = Field(default_factory=list)
    #: What is still to be checked about its mark (see ``TagStructure.review_note``).
    review_note: str | None = None


class SlabOpeningGeom(BaseModel):
    """An opening or cut-out inside a slab panel (page points and real mm)."""

    bbox: Box
    description: str = "Opening"
    length_mm: int
    breadth_mm: int


class BeamGeom(BaseModel):
    """A beam read on a structural framing drawing: either two parallel face lines (a band)
    or a single centre line on a beam layer. Length is clear between column faces."""

    id: str
    horizontal: bool
    bbox: Box
    #: Clear length along the beam (between column faces where columns sit), mm.
    length_mm: int
    #: Width read from parallel beam lines or an inline note (None for a plain single line).
    width_mm: int | None = None
    #: Depth read from an inline note (e.g. "FB1 (230x450)"); None in plan.
    depth_mm: int | None = None
    tag: str | None = None
    layer: str = ""
    #: True when read from a single centre line rather than two parallel face lines.
    centreline: bool = False
    notes: list[str] = Field(default_factory=list)
    #: What is still to be checked about its mark (see ``TagStructure.review_note``).
    review_note: str | None = None


class SlabGeom(BaseModel):
    """A slab panel bounded by beams, walls or slab outlines."""

    id: str
    bbox: Box
    length_mm: int
    breadth_mm: int
    #: Thickness read from an inline slab note ("125 THK"); None when not shown in plan.
    thickness_mm: int | None = None
    tag: str | None = None
    layer: str = ""
    rectangular: bool = True
    openings: list[SlabOpeningGeom] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)
    #: What is still to be checked about its mark (see ``TagStructure.review_note``).
    review_note: str | None = None


class StructureGeometry(BaseModel):
    """What a structural drawing shows (footings, columns, beams and slabs), measured on the
    drawing. Sizes only: no quantity is computed here."""

    mm_per_pt: float
    footings: list[FootingGeom] = Field(default_factory=list)
    columns: list[ColumnGeom] = Field(default_factory=list)
    beams: list[BeamGeom] = Field(default_factory=list)
    slabs: list[SlabGeom] = Field(default_factory=list)
    grid: list[GridLine] = Field(default_factory=list)
    issues: list[str] = Field(default_factory=list)


class ElevationDatum(BaseModel):
    """A level/datum annotation read on an elevation sheet (e.g. GL +0.000, ROOF +3.450)."""

    id: str
    label: str
    height_mm: int
    y_pt: float
    bbox: Box
    scaled_height_mm: int | None = None
    needs_review: bool = False
    notes: list[str] = Field(default_factory=list)


class ProposedStep(BaseModel):
    """One horizontal wall bay read from an elevation outline (uniform if single bay)."""

    id: str
    description: str
    length_mm: int
    height_mm: int
    bbox: Box
    needs_review: bool = False
    notes: list[str] = Field(default_factory=list)


class ProposedGable(BaseModel):
    """A triangular gable peak read from pitched/sloping roof lines on an elevation."""

    id: str
    description: str
    base_mm: int
    height_mm: int
    eave_height_mm: int | None = None
    bbox: Box
    polygon: list[Point]
    needs_review: bool = False
    notes: list[str] = Field(default_factory=list)


class ElevationGeometry(BaseModel):
    """Proposed wall heights, horizontal steps, gable triangles, and level datums read from an
    elevation drawing. Proposals only: nothing modifies building model entries until confirmed."""

    mm_per_pt: float
    baseline_y_pt: float | None = None
    total_length_mm: int | None = None
    uniform_height_mm: int | None = None
    steps: list[ProposedStep] = Field(default_factory=list)
    gables: list[ProposedGable] = Field(default_factory=list)
    datums: list[ElevationDatum] = Field(default_factory=list)
    bbox: Box | None = None
    issues: list[str] = Field(default_factory=list)
