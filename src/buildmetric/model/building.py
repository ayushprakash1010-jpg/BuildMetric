"""Building model: the structured input to the takeoff engine.

In Phase 1 the model is written by hand (YAML). From Phase 2 the drawing pipeline produces the
same model, so calculators never depend on where a number came from; provenance fields record it.
All lengths are integer millimetres.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Annotated, Any, Literal, NamedTuple

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    NonNegativeInt,
    PositiveInt,
    model_validator,
)

from buildmetric.model.enums import STEEL_UNITS, LineForm, OpeningKind, Provenance, Unit
from buildmetric.units import Dec, mm2_to_m2

CalculatorName = Literal[
    "flooring",
    "skirting",
    "dado",
    "wall_plaster",
    "wall_paint",
    "ceiling_plaster",
    "ceiling_paint",
    "external_plaster",
    "external_paint",
    "brickwork",
    "openings",
    "excavation",
    "footing_pcc",
    "footing_concrete",
    "footing_formwork",
    "column_concrete",
    "column_formwork",
    "beam_concrete",
    "beam_formwork",
    "slab_concrete",
    "slab_formwork",
    "lintel_concrete",
    "lintel_formwork",
    "stair_concrete",
    "stair_formwork",
    "landing_formwork",
    "edge_formwork",
    "extra_height_formwork",
    "reinforcement",
    "manual",
    "derived",
    "same_as",
    "not_measured",
]

#: Calculators that measure footings; they select footing types by ``tags`` (None: all).
FOOTING_CALCULATORS: tuple[str, ...] = (
    "excavation",
    "footing_pcc",
    "footing_concrete",
    "footing_formwork",
)
#: Frame calculators, as (concrete, formwork) pairs of each element.
FRAME_ELEMENTS: dict[str, tuple[str, str]] = {
    "column": ("column_concrete", "column_formwork"),
    "beam": ("beam_concrete", "beam_formwork"),
    "slab": ("slab_concrete", "slab_formwork"),
    "lintel": ("lintel_concrete", "lintel_formwork"),
}
#: Staircase calculators: their concrete, then their formwork (flights, landings, edges).
STAIR_CALCULATORS: tuple[str, ...] = (
    "stair_concrete",
    "stair_formwork",
    "landing_formwork",
    "edge_formwork",
)
#: Calculators whose ``tags`` select by type: openings and lintels by opening type, footings by
#: footing type, columns by column type.
TAGGED_CALCULATORS: tuple[str, ...] = (
    "openings",
    *FOOTING_CALCULATORS,
    "column_concrete",
    "column_formwork",
    "lintel_concrete",
    "lintel_formwork",
)

#: Calculators that measure rooms. A room opts in through ``finishes[<calculator>] = <finish>``.
ROOM_CALCULATORS: tuple[str, ...] = (
    "flooring",
    "skirting",
    "dado",
    "wall_plaster",
    "wall_paint",
    "ceiling_plaster",
    "ceiling_paint",
)

_ALLOWED_UNITS: dict[str, frozenset[Unit]] = {
    "flooring": frozenset({Unit.SQM}),
    "skirting": frozenset({Unit.SQM, Unit.RMT}),
    "dado": frozenset({Unit.SQM}),
    "wall_plaster": frozenset({Unit.SQM}),
    "wall_paint": frozenset({Unit.SQM}),
    "ceiling_plaster": frozenset({Unit.SQM}),
    "ceiling_paint": frozenset({Unit.SQM}),
    "external_plaster": frozenset({Unit.SQM}),
    "external_paint": frozenset({Unit.SQM}),
    "brickwork": frozenset({Unit.CUM, Unit.SQM}),
    #: Sqm: width x height (of the shutter, with frame_mm); Nos: openings or leaves; Rmt: frame.
    "openings": frozenset({Unit.SQM, Unit.NOS, Unit.RMT}),
    "excavation": frozenset({Unit.CUM}),
    "footing_pcc": frozenset({Unit.CUM}),
    "footing_concrete": frozenset({Unit.CUM}),
    "footing_formwork": frozenset({Unit.SQM}),
    "column_concrete": frozenset({Unit.CUM}),
    "column_formwork": frozenset({Unit.SQM}),
    "beam_concrete": frozenset({Unit.CUM}),
    "beam_formwork": frozenset({Unit.SQM}),
    "slab_concrete": frozenset({Unit.CUM}),
    "slab_formwork": frozenset({Unit.SQM}),
    "lintel_concrete": frozenset({Unit.CUM}),
    "lintel_formwork": frozenset({Unit.SQM}),
    "stair_concrete": frozenset({Unit.CUM}),
    "stair_formwork": frozenset({Unit.SQM}),
    "landing_formwork": frozenset({Unit.SQM}),
    "edge_formwork": frozenset({Unit.RMT}),
    "extra_height_formwork": frozenset({Unit.SQM}),
    #: The weight of bars on the bar bending schedule, by diameter: MT or Kg only (a steel
    #: item in quintals is refused here, never converted).
    "reinforcement": frozenset(STEEL_UNITS),
    "manual": frozenset(Unit),
    #: Lines from other items' totals, in this item's unit (the same unit as theirs).
    "derived": frozenset(Unit),
    #: The lines of another item (``same_as``), in its unit.
    "same_as": frozenset(Unit),
    #: Nothing yet: the item is pending, never 0.
    "not_measured": frozenset(Unit),
}
#: Calculator -> units it can produce.
ALLOWED_UNITS = _ALLOWED_UNITS
#: Calculators that measure what opts in by a finish key (rooms, external faces).
FINISH_CALCULATORS: tuple[str, ...] = (*ROOM_CALCULATORS, "external_plaster", "external_paint")


def unmapped(item: dict[str, Any]) -> bool:
    """Whether nobody has said yet how a BOQ item (plain data) is measured: no calculator, or
    marked ``not_measured``, as the items of an imported BOQ are."""
    return item.get("calculator") in (None, "", "not_measured")


def _code_to_str(value: object) -> object:
    # BOQ numbers are identifiers. A file read by ``yamlio`` gives them as written ("9.10"); a
    # number given as one (JSON, Python) has lost its last zeros already: 9.10 is 9.1.
    if isinstance(value, int | float) and not isinstance(value, bool):
        return str(value)
    return value


BoqCode = Annotated[str, BeforeValidator(_code_to_str)]


#: What the drawing gave the entry's sizes, counts and types (``model/hand.py``): a value that
#: differs is by hand. Written by applying a drawing, never by a person; None: not read from one.
AsRead = dict[str, Any] | None


#: On an entry made by repeating a floor (``model/repeat.py``): the id of the entry it is a copy of.
#: It says where the values came from; the copy is an entry of its own.
CopyOf = str | None


class _Strict(BaseModel):
    # Unknown keys are errors: a misspelt key (e.g. "plaster_hieght_mm") must never be ignored.
    model_config = ConfigDict(extra="forbid")


class ProjectInfo(_Strict):
    name_of_work: str
    building: str
    client: str | None = None
    agency: str | None = None
    agreement_no: str | None = None


class RepeatedFloor(_Strict):
    """What a level was repeated from, and marks of what was there then (``model/repeat.py``), so
    that a change of that floor since is found. Written by repeating a floor, never by a person."""

    level: str
    at: str
    #: The other floor's heights, where this level took them.
    heights: str | None = None
    #: List of the model -> id of the entry there -> its mark.
    entries: dict[str, dict[str, str]] = Field(default_factory=dict)
    #: BOQ code -> the mark of the lines typed for it on that floor; None: not repeated.
    lines: dict[BoqCode, str] | None = None


class Level(_Strict):
    id: str
    name: str
    #: Default finish height for wall plaster/paint (e.g. floor to slab soffit).
    plaster_height_mm: PositiveInt | None = None
    #: Default brickwork height (e.g. floor to beam bottom).
    brick_height_mm: PositiveInt | None = None
    #: Default height of the external faces measured with this level (e.g. floor to floor; for
    #: the top level, to the top of the parapet).
    external_height_mm: PositiveInt | None = None
    #: Default height of the columns of this level's storey: from the top of this floor (or of
    #: the footing or pedestal) to the top of the floor above.
    storey_height_mm: PositiveInt | None = None
    #: A doubt about its default heights (e.g. read by AI from the general notes): the lines
    #: measured with them are NEEDS_REVIEW with this note until a person clears it.
    review_note: str | None = None
    #: The floors repeated on this level (one, or more: the rooms of one, the frame of another).
    repeats: list[RepeatedFloor] = Field(default_factory=list)
    provenance: Provenance = Provenance.USER_INPUT


class OpeningType(_Strict):
    """One row of the door/window schedule."""

    tag: str
    kind: OpeningKind
    width_mm: PositiveInt
    height_mm: PositiveInt
    sill_mm: NonNegativeInt = 0
    #: Shutter leaves (2 for a double-leaf door); counted by items with ``per_leaf``.
    leaves: PositiveInt = 1
    #: A doubt recorded when the type was read (e.g. by AI): every line its size enters is
    #: NEEDS_REVIEW with this note until a person clears it.
    review_note: str | None = None
    as_read: AsRead = None
    provenance: Provenance = Provenance.USER_INPUT

    @property
    def top_mm(self) -> int:
        return self.sill_mm + self.height_mm

    @property
    def area_m2(self) -> Decimal:
        return mm2_to_m2(self.width_mm, self.height_mm)

    @property
    def label(self) -> str:
        return f"{self.kind.label} ({self.tag})"


#: The dimensions each line form needs (and, for the rest, must not have).
_FORM_DIMS: dict[LineForm, tuple[str, ...]] = {
    LineForm.PERIMETER: ("length_mm", "breadth_mm", "height_mm"),
    LineForm.U_SECTION: ("length_mm", "breadth_mm", "height_mm"),
    LineForm.TWO_SIDES: ("length_mm", "height_mm"),
    LineForm.FRUSTUM: ("length_mm", "breadth_mm", "height_mm", "top_length_mm", "top_breadth_mm"),
    LineForm.CIRCLE_AREA: ("length_mm", "height_mm"),
    LineForm.CIRCUMFERENCE: ("length_mm", "height_mm"),
}
_ALL_DIMS = ("length_mm", "breadth_mm", "height_mm", "top_length_mm", "top_breadth_mm")


class ExtraLine(_Strict):
    """A manual measurement line (e.g. column offsets). ``nos`` is the total for the group.

    ``form`` says how the quantity follows from the dimensions (see ``LineForm``): Nos x L x B x
    H unless stated. A frustum (the sloped part of a footing) is L x B at the bottom,
    top_length_mm x top_breadth_mm at the top and height_mm high; a circle form takes the
    diameter as length_mm."""

    description: str
    nos: Dec
    length_mm: PositiveInt | None = None
    breadth_mm: PositiveInt | None = None
    height_mm: PositiveInt | None = None
    form: LineForm = LineForm.PRODUCT
    top_length_mm: PositiveInt | None = None
    top_breadth_mm: PositiveInt | None = None
    note: str | None = None

    @model_validator(mode="after")
    def _dims_for_form(self) -> ExtraLine:
        if self.form == LineForm.PRODUCT:
            needed: tuple[str, ...] = ()
            allowed: tuple[str, ...] = ("length_mm", "breadth_mm", "height_mm")
        else:
            needed = allowed = _FORM_DIMS[self.form]
        missing = [name for name in needed if getattr(self, name) is None]
        extra = [name for name in _ALL_DIMS if name not in allowed and getattr(self, name)]
        if missing:
            raise ValueError(
                f"extra line '{self.description}': a {self.form.value} line needs "
                f"{', '.join(missing)}"
            )
        if extra:
            raise ValueError(
                f"extra line '{self.description}': a {self.form.value} line has no "
                f"{', '.join(extra)}"
            )
        return self


class ItemExtraLine(ExtraLine):
    level: str
    #: A group of the item's lines (e.g. "Drains"); items with groups show a total for each.
    group: str | None = None


#: The unit changes a derived line may make, by its ``thickness_mm`` as B: an area times a
#: thickness is a volume (a floor's sub-base from the flooring), a length times a width an area
#: (a damp-proof course from the walls' length). No other unit is ever converted.
DERIVED_UNIT_CHANGES: frozenset[tuple[Unit, Unit]] = frozenset(
    {(Unit.SQM, Unit.CUM), (Unit.RMT, Unit.SQM)}
)


class DerivedLine(_Strict):
    """A line whose L is the total of another BOQ item, or of one group of its lines: filling
    as the excavation less the concrete placed in it, an "extra for" item on the quantity of
    the item it is extra to. ``factor`` is the line's Nos: -1 to deduct, 0.25 for a share.
    ``thickness_mm`` is the line's B, and only where it changes the unit (see
    ``DERIVED_UNIT_CHANGES``): Nos x L (the total, in m2) x B (the thickness, in m) = m3."""

    description: str
    level: str
    from_item: BoqCode
    #: One group of that item's lines (see ItemExtraLine.group); None for its whole total.
    from_group: str | None = None
    factor: Dec = Decimal(1)
    #: A group of this item's lines that the derived line belongs to.
    group: str | None = None
    note: str | None = None
    #: B of the line (mm), turning the total's unit into this item's: Sqm -> Cum, Rmt -> Sqm.
    thickness_mm: PositiveInt | None = None

    @model_validator(mode="after")
    def _factor_not_zero(self) -> DerivedLine:
        if self.factor == 0:
            raise ValueError(f"derived line '{self.description}': factor 0 measures nothing")
        return self


class Cutout(_Strict):
    """Part of a room's L x B rectangle that is not floor (the missing corner of an L-shaped
    room, a column notch). Deducted wherever the room's floor area is measured."""

    description: str = "Cut-out"
    length_mm: PositiveInt
    breadth_mm: PositiveInt
    #: Number of such cut-outs in each room of the entry.
    count: PositiveInt = 1


class Room(_Strict):
    id: str
    level: str
    name: str
    length_mm: PositiveInt
    breadth_mm: PositiveInt
    #: Number of identical rooms this entry represents (billed as one line with Nos = count).
    count: PositiveInt = 1
    #: Printed description; defaults to "<name> (<L> X <B>)" as in measurement sheets.
    label: str | None = None
    #: Individual wall lengths for non-rectangular rooms, or rooms open on a side (an open side
    #: has no wall and is left out); replaces 2 x (L + B) for wall faces.
    wall_lengths_mm: list[PositiveInt] | None = None
    #: Parts of L x B that are not floor (non-rectangular rooms); deducted from floor and ceiling.
    cutouts: list[Cutout] = Field(default_factory=list)
    plaster_height_mm: PositiveInt | None = None
    skirting_height_mm: PositiveInt | None = None
    dado_height_mm: PositiveInt | None = None
    #: calculator name -> finish key, e.g. {"flooring": "vitrified", "wall_plaster": "cp12"}.
    finishes: dict[str, str] = Field(default_factory=dict)
    #: calculator name -> manual lines added to that calculator's output for this room.
    extra_lines: dict[str, list[ExtraLine]] = Field(default_factory=dict)
    #: A doubt recorded when the entry was read (e.g. a name or tag read by AI and accepted):
    #: its lines are NEEDS_REVIEW with this note until a person clears it.
    review_note: str | None = None
    as_read: AsRead = None
    copy_of: CopyOf = None
    provenance: Provenance = Provenance.USER_INPUT

    @property
    def description(self) -> str:
        return self.label or f"{self.name} ({self.length_mm} X {self.breadth_mm})"


class Opening(_Strict):
    """``count`` instances of an opening type, each connecting one instance of each space."""

    id: str
    type: str
    level: str
    count: PositiveInt = 1
    #: Rooms on either side (1 = opening in an external wall, 2 = between two rooms). The same
    #: room group twice is a door between two of its rooms.
    spaces: list[str] = Field(default_factory=list, max_length=2)
    #: Host wall (needed for brickwork deductions and wall thickness).
    wall: str | None = None
    #: Wall thickness when no host wall is modelled (used for door sills and jambs).
    wall_thickness_mm: PositiveInt | None = None
    #: Floor finish that receives the door-sill strip, if it cannot be inferred from the spaces.
    sill_finish: str | None = None
    #: A doubt recorded when the entry was read (e.g. a name or tag read by AI and accepted):
    #: its lines are NEEDS_REVIEW with this note until a person clears it.
    review_note: str | None = None
    as_read: AsRead = None
    copy_of: CopyOf = None
    provenance: Provenance = Provenance.USER_INPUT


class Wall(_Strict):
    id: str
    level: str
    #: Location as written in the measurement sheet, e.g. "Grid no. - X1/Y8 to Y9".
    description: str
    length_mm: PositiveInt
    thickness_mm: PositiveInt
    #: Overrides the level's brick height (e.g. 2100 mm high toilet partitions).
    height_mm: PositiveInt | None = None
    material: str = "brick"
    count: PositiveInt = 1
    #: A doubt recorded when the entry was read (e.g. a name or tag read by AI and accepted):
    #: its lines are NEEDS_REVIEW with this note until a person clears it.
    review_note: str | None = None
    as_read: AsRead = None
    copy_of: CopyOf = None
    provenance: Provenance = Provenance.USER_INPUT


class Beam(_Strict):
    """A beam below the slab inside a room: its sides are plastered with the room's ceiling and
    measured with it (when the rule set says so)."""

    id: str
    #: The room (entry) the beam is in; with a room count above 1, in each of its rooms.
    room: str
    description: str = "Beam"
    #: Length between the walls it spans (its exposed length in the room).
    length_mm: PositiveInt
    #: Depth below the slab soffit (the drop): the height of each side.
    depth_mm: PositiveInt
    #: Exposed sides: 2 for a beam across the room, 1 for one flush with a wall face.
    sides: Literal[1, 2] = 2
    #: Beams like this in each room of the entry.
    count: PositiveInt = 1
    copy_of: CopyOf = None
    provenance: Provenance = Provenance.USER_INPUT


class FootingType(_Strict):
    """One row of the footing schedule: a pad L x B, depth_mm deep, with optionally a sloped
    top (a frustum from the pad's L x B up to top_length_mm x top_breadth_mm, slope_height_mm
    high) and a pedestal on it; under it a PCC bed.

    A pedestal is measured with the footing; the column above it (measured with the columns)
    starts on top of the pedestal, so no volume is measured twice."""

    tag: str
    length_mm: PositiveInt
    breadth_mm: PositiveInt
    #: Depth of the pad (at its edge, for a sloped footing).
    depth_mm: PositiveInt
    slope_height_mm: PositiveInt | None = None
    top_length_mm: PositiveInt | None = None
    top_breadth_mm: PositiveInt | None = None
    pedestal_length_mm: PositiveInt | None = None
    pedestal_breadth_mm: PositiveInt | None = None
    pedestal_height_mm: PositiveInt | None = None
    #: PCC bed under the footing: its thickness (0: no bed) and how far it projects beyond the
    #: footing on every side (0: flush). None: not known, so what needs it is MISSING_INFO.
    pcc_thickness_mm: NonNegativeInt | None = None
    pcc_projection_mm: NonNegativeInt | None = None
    #: A doubt recorded when the type was read (the drawing and the schedule disagree): its
    #: lines are NEEDS_REVIEW with this note until a person verifies them or clears it.
    review_note: str | None = None
    as_read: AsRead = None
    provenance: Provenance = Provenance.USER_INPUT

    @model_validator(mode="after")
    def _shape(self) -> FootingType:
        slope = (self.slope_height_mm, self.top_length_mm, self.top_breadth_mm)
        pedestal = (self.pedestal_length_mm, self.pedestal_breadth_mm, self.pedestal_height_mm)
        for name, group in (("slope", slope), ("pedestal", pedestal)):
            if any(v is None for v in group) and any(v is not None for v in group):
                raise ValueError(
                    f"footing type {self.tag}: give all three {name} dimensions or none"
                )
        if self.sloped and (
            self.top_length_mm > self.length_mm or self.top_breadth_mm > self.breadth_mm
        ):
            raise ValueError(
                f"footing type {self.tag}: the top of the slope is larger than the pad"
            )
        if self.has_pedestal:
            under = (
                (self.top_length_mm, self.top_breadth_mm)
                if self.sloped
                else (self.length_mm, self.breadth_mm)
            )
            if self.pedestal_length_mm > under[0] or self.pedestal_breadth_mm > under[1]:
                raise ValueError(
                    f"footing type {self.tag}: the pedestal is larger than what it stands on"
                )
        return self

    @property
    def sloped(self) -> bool:
        return self.slope_height_mm is not None

    @property
    def has_pedestal(self) -> bool:
        return self.pedestal_height_mm is not None


class Footing(_Strict):
    """``count`` footings of one type."""

    id: str
    level: str
    type: str
    count: PositiveInt = 1
    #: Printed description; defaults to "Footing (<type>)", so entries of one type are one line.
    label: str | None = None
    #: Depth of the excavation, from the ground to the bottom of the PCC bed (of the footing,
    #: without a bed). None: not known, so the excavation is MISSING_INFO.
    excavation_depth_mm: PositiveInt | None = None
    #: A doubt recorded when it was read from a drawing (its mark read by AI): its lines are
    #: NEEDS_REVIEW with this note until a person verifies them or clears it.
    review_note: str | None = None
    as_read: AsRead = None
    provenance: Provenance = Provenance.USER_INPUT

    @property
    def description(self) -> str:
        return self.label or f"Footing ({self.type})"


class ColumnType(_Strict):
    """One row of the column schedule: rectangular (width x depth) or circular (diameter)."""

    tag: str
    width_mm: PositiveInt | None = None
    depth_mm: PositiveInt | None = None
    diameter_mm: PositiveInt | None = None
    #: See FootingType.review_note.
    review_note: str | None = None
    as_read: AsRead = None
    provenance: Provenance = Provenance.USER_INPUT

    @model_validator(mode="after")
    def _shape(self) -> ColumnType:
        rectangular = self.width_mm is not None and self.depth_mm is not None
        partial = (self.width_mm is None) != (self.depth_mm is None)
        if partial or rectangular == (self.diameter_mm is not None):
            raise ValueError(f"column type {self.tag}: give width_mm and depth_mm, or diameter_mm")
        return self

    @property
    def circular(self) -> bool:
        return self.diameter_mm is not None

    @property
    def size(self) -> str:
        if self.diameter_mm is not None:
            return f"{self.diameter_mm} dia"
        return f"{self.width_mm} X {self.depth_mm}"


class Column(_Strict):
    """``count`` columns of one type through one storey. A column on a footing with a pedestal
    starts on top of the pedestal (which is measured with the footing)."""

    id: str
    level: str
    type: str
    count: PositiveInt = 1
    #: Full height through the storey: from the top of the floor, footing or pedestal below to
    #: the top of the floor above. None: the level's storey_height_mm.
    height_mm: PositiveInt | None = None
    #: Thickness of the slab the column stops under, needed when the rule set measures columns
    #: to the slab soffit.
    slab_thickness_mm: NonNegativeInt | None = None
    #: Printed description; defaults to "Column (<type>) <size>".
    label: str | None = None
    #: See Footing.review_note.
    review_note: str | None = None
    as_read: AsRead = None
    copy_of: CopyOf = None
    provenance: Provenance = Provenance.USER_INPUT


class FrameBeam(_Strict):
    """``count`` beams of the frame (not the ``beams`` measured with ceiling plaster). Beams
    cast on the ground or a PCC bed (tie and plinth beams) have ``on_ground``."""

    id: str
    level: str
    #: Location as written in the measurement sheet, e.g. "Grid B/1 to 4 (FB1)".
    description: str
    #: The beam's mark in the beam schedule (FB1), which its reinforcement is drafted from.
    mark: str | None = None
    #: Length measured: clear between the faces of the columns.
    length_mm: PositiveInt
    width_mm: PositiveInt | None = None
    #: Overall depth, the slab's thickness included. None: depth unknown (MISSING_INFO).
    depth_mm: PositiveInt | None = None
    count: PositiveInt = 1
    on_ground: bool = False
    #: A stair landing beam: its depth follows concrete.landing_beam_depth, with
    #: slab_thickness_mm the waist or landing slab it carries.
    landing: bool = False
    #: Thickness of the slab the beam carries (0: none), needed where the rule set measures the
    #: beam, or its formed sides, below the slab.
    slab_thickness_mm: NonNegativeInt | None = None
    #: Doubt recorded when read from a drawing; clears once a person checks it.
    review_note: str | None = None
    as_read: AsRead = None
    copy_of: CopyOf = None
    provenance: Provenance = Provenance.USER_INPUT

    @model_validator(mode="after")
    def _slab_within_depth(self) -> FrameBeam:
        if self.landing and self.on_ground:
            raise ValueError(f"frame beam {self.id}: a landing beam is not cast on the ground")
        # A beam as deep as its slab (a band in the slab) has no sides below it: allowed.
        if (
            self.slab_thickness_mm is not None
            and self.depth_mm is not None
            and self.slab_thickness_mm > self.depth_mm
        ):
            raise ValueError(f"frame beam {self.id}: the slab is deeper than the beam")
        return self


class SlabOpening(_Strict):
    """An opening through a slab (a duct, a stair well): deducted where large enough."""

    description: str = "Opening"
    length_mm: PositiveInt
    breadth_mm: PositiveInt
    #: Openings like this in each slab of the entry.
    count: PositiveInt = 1


class Slab(_Strict):
    """``count`` slab panels L x B, thickness_mm thick, as measured (clear between beams where
    beams are measured their full depth). A projection (chhajja, sunshade) is a slab too."""

    id: str
    level: str
    description: str
    #: The slab's mark in the slab schedule (S1), which its reinforcement is drafted from.
    mark: str | None = None
    length_mm: PositiveInt
    breadth_mm: PositiveInt
    thickness_mm: PositiveInt | None = None
    count: PositiveInt = 1
    openings: list[SlabOpening] = Field(default_factory=list)
    #: Length of the slab's free edges (formed, measured in running metres when thin enough).
    edge_mm: PositiveInt | None = None
    #: Doubt recorded when read from a drawing; clears once a person checks it.
    review_note: str | None = None
    as_read: AsRead = None
    copy_of: CopyOf = None
    provenance: Provenance = Provenance.USER_INPUT

    @model_validator(mode="after")
    def _openings_fit(self) -> Slab:
        area = sum(o.length_mm * o.breadth_mm * o.count for o in self.openings)
        if area >= self.length_mm * self.breadth_mm:
            raise ValueError(f"slab {self.id}: the openings are as large as the slab")
        return self


class StairFlight(_Strict):
    """``count`` flights alike in each staircase: a waist slab ``width_mm`` wide along its
    inclined length (given, or from its horizontal going and vertical rise), with ``steps``
    steps on it."""

    description: str = "Flight"
    count: PositiveInt = 1
    width_mm: PositiveInt
    inclined_length_mm: PositiveInt | None = None
    going_mm: PositiveInt | None = None
    rise_mm: PositiveInt | None = None
    steps: NonNegativeInt = 0
    tread_mm: PositiveInt | None = None
    riser_mm: PositiveInt | None = None
    #: Risers whose edges are formed; None: one per step. Some sheets count the riser up to the
    #: landing or floor too.
    risers: NonNegativeInt | None = None
    #: Sides of the flight not against a wall: formed edges (0, 1 or 2).
    side_edges: Literal[0, 1, 2] = 0

    @model_validator(mode="after")
    def _length(self) -> StairFlight:
        slope = (self.going_mm, self.rise_mm)
        if any(v is None for v in slope) and any(v is not None for v in slope):
            raise ValueError(f"flight '{self.description}': give both going_mm and rise_mm")
        if self.inclined_length_mm is not None and self.going_mm is not None:
            raise ValueError(
                f"flight '{self.description}': give inclined_length_mm, or going_mm and "
                "rise_mm, not both"
            )
        return self


class StairLanding(_Strict):
    """``count`` landings alike in each staircase. ``thickness_mm`` defaults to the staircase's
    waist."""

    description: str = "Landing"
    count: PositiveInt = 1
    length_mm: PositiveInt
    breadth_mm: PositiveInt
    thickness_mm: PositiveInt | None = None
    #: Length of its free edge (formed), if any.
    edge_mm: PositiveInt | None = None
    #: Cast on the ground or filling (a landing at the foot of the stair): no soffit formwork.
    on_ground: bool = False


class Staircase(_Strict):
    """``count`` staircases alike between two floors, measured on the level they start from.
    Their landing beams are frame beams with ``landing``."""

    id: str
    level: str
    description: str
    count: PositiveInt = 1
    #: Thickness of the waist slab of every flight (and of a landing that gives none).
    waist_mm: PositiveInt | None = None
    flights: list[StairFlight] = Field(default_factory=list)
    landings: list[StairLanding] = Field(default_factory=list)
    copy_of: CopyOf = None
    provenance: Provenance = Provenance.USER_INPUT


class ExtraHeightArea(_Strict):
    """A plan area whose formwork is propped higher than usual (a stair well, a double-height
    hall): measured by the extra-for-height item where the rule set says."""

    id: str
    level: str
    description: str
    length_mm: PositiveInt
    breadth_mm: PositiveInt
    count: PositiveInt = 1
    #: Height of the props: floor to the soffit of the formwork. None: MISSING_INFO.
    prop_height_mm: PositiveInt | None = None
    copy_of: CopyOf = None
    provenance: Provenance = Provenance.USER_INPUT


#: Bar shapes: the segments (mm) each takes, the bends inside the bar (degrees) and its
#: hooks (degrees: 180 a standard hook, 135 a stirrup or tie hook). "custom" takes any
#: segments, with the bends and hooks given on the bar group.
BarShape = Literal[
    "straight",
    "straight_hooked",
    "l_bar",
    "u_bar",
    "crank",
    "stirrup",
    "ring",
    "link",
    "chair",
    "custom",
]
BAR_SHAPES: dict[str, tuple[tuple[str, ...], tuple[int, ...], tuple[int, ...]]] = {
    "straight": (("a",), (), ()),
    "straight_hooked": (("a",), (), (180, 180)),
    "l_bar": (("a", "b"), (90,), ()),
    #: A footing or slab bar with a leg up at each end: a leg, the length, a leg.
    "u_bar": (("a", "b", "c"), (90, 90), ()),
    #: A cranked (bent-up) bar: flat, incline, flat, incline, flat.
    "crank": (("a", "b", "c", "d", "e"), (45, 45, 45, 45), ()),
    #: A closed stirrup or column tie: its four sides, three corners and two 135 degree hooks
    #: (the fourth corner is where the hooks overlap).
    "stirrup": (("a", "b", "c", "d"), (90, 90, 90), (135, 135)),
    #: A circular hoop around a round column: its circumference with two 135 degree hooks.
    "ring": (("a",), (), (135, 135)),
    #: A single-leg link with a hook at each end.
    "link": (("a",), (), (135, 135)),
    #: A chair: foot, leg, top, leg, foot.
    "chair": (("a", "b", "c", "d", "e"), (90, 90, 90, 90), ()),
    "custom": (("a", "b", "c", "d", "e", "f"), (), ()),
}
#: Entities a bar group can belong to (its member), by the model key that holds them.
BAR_MEMBER_KEYS = ("footings", "columns", "frame_beams", "slabs", "staircases")


class BarSegments(_Strict):
    """The straight segments of a bar, mm, as the bending schedule names them (a to f). A
    segment the shape needs but left empty makes the bar MISSING_INFO."""

    a: PositiveInt | None = None
    b: PositiveInt | None = None
    c: PositiveInt | None = None
    d: PositiveInt | None = None
    e: PositiveInt | None = None
    f: PositiveInt | None = None


class BarFromMember(_Strict):
    """Compute a bar group's segments (and spacing span, when spaced) from the member's
    dimensions rather than typing segments a..f by hand. Missing member dims make it
    MISSING_INFO."""

    #: Direction the bar runs along: length or breadth for a footing or slab (the perpendicular
    #: side gives the spacing span); width or depth for a link across a column or beam; height
    #: or length for longitudinal column or beam bars.
    along: Literal["length", "breadth", "width", "depth", "height"] | None = None
    #: Nominal cover (mm) on each face; None takes the rule set's bbs.cover_mm[kind].
    cover_mm: NonNegativeInt | None = None
    #: Leg height/length (mm) for l_bar / u_bar / chair; None derives thickness - 2 x cover on
    #: footings, beams and slabs.
    leg_mm: PositiveInt | None = None
    #: Support bearing or end extension (mm) added at each end of bars along the member
    #: (straight, hooked, L and U bars; 0: they stop at the cover). None: not known (bars
    #: drafted from a schedule), so those bars are MISSING_INFO until it is entered.
    bearing_mm: NonNegativeInt | None = 0
    #: Foot (a, e) and top (c) lengths (mm) of a chair.
    foot_mm: PositiveInt | None = None
    top_mm: PositiveInt | None = None


class BarGroup(_Strict):
    """Bars of one mark in a member: ``per_member`` bars (or as many as fit at ``spacing_mm``
    along ``span_mm``) in each of ``members`` members, each cut to its shape's segments plus
    hooks and laps. Nothing is assumed: a value left empty makes its line MISSING_INFO."""

    id: str
    level: str
    #: The footing, column, frame beam, slab or staircase entry it belongs to; None for bars of
    #: no modelled member (spacers, shelves), which then give ``members``.
    member: str | None = None
    mark: str
    dia_mm: PositiveInt | None = None
    shape: BarShape
    segments: BarSegments = Field(default_factory=BarSegments)
    from_member: BarFromMember | None = None
    #: Custom shapes: the bends inside the bar and its hooks (degrees).
    bends_deg: list[Literal[45, 90, 135]] | None = None
    hooks_deg: list[Literal[135, 180]] | None = None
    #: This group's own hook allowance, in diameters (the sheet's 5d ties), else the rule's.
    hook_d: Dec | None = Field(None, gt=0)
    #: Bars in each member, or a spacing along a span with an end distance at each end.
    per_member: PositiveInt | None = None
    spacing_mm: PositiveInt | None = None
    span_mm: PositiveInt | None = None
    end_mm: NonNegativeInt | None = None
    #: Members alike; None: the member entry's count.
    members: PositiveInt | None = None
    #: Laps on each bar. None: not known (bars drafted from a schedule): MISSING_INFO.
    laps: NonNegativeInt | None = 0
    #: This group's own lap length, else the rule's diameters.
    lap_mm: PositiveInt | None = None
    #: Which layer of a slab or footing mat (for the chair check).
    layer: Literal["bottom", "top", "none"] = "none"
    note: str | None = None
    #: A doubt recorded when the group was drafted from a drawing: its bars are NEEDS_REVIEW
    #: with this note until a person checks them and clears it.
    review_note: str | None = None
    as_read: AsRead = None
    copy_of: CopyOf = None
    provenance: Provenance = Provenance.USER_INPUT

    @model_validator(mode="after")
    def _shape_and_count(self) -> BarGroup:
        names, _, _ = BAR_SHAPES[self.shape]
        given = [k for k, v in self.segments.model_dump().items() if v is not None]
        extra = [k for k in given if k not in names]
        if extra:
            raise ValueError(
                f"bar group {self.id}: a {self.shape} bar has no segment(s) {', '.join(extra)}"
            )
        if self.from_member is not None:
            if given:
                raise ValueError(f"bar group {self.id}: give segments or from_member, not both")
            if self.member is None:
                raise ValueError(f"bar group {self.id}: from_member requires a member id")
        if self.shape != "custom" and (self.bends_deg is not None or self.hooks_deg is not None):
            raise ValueError(
                f"bar group {self.id}: bends_deg and hooks_deg are for custom shapes only"
            )
        if self.per_member is not None and self.spacing_mm is not None:
            raise ValueError(f"bar group {self.id}: give per_member or a spacing, not both")
        if self.member is None and self.members is None:
            raise ValueError(
                f"bar group {self.id}: bars of no member need 'members' (how many alike)"
            )
        return self


class LintelRule(_Strict):
    """Lintels over the openings of these types (``tags``) or kinds: Nos x (width + 2 x
    bearing) x wall thickness x depth. Depth and bearing are not assumed: blank, the lines say
    MISSING_INFO."""

    tags: list[str] | None = None
    kinds: list[OpeningKind] | None = None
    depth_mm: PositiveInt | None = None
    #: On each side of the opening (0: none, e.g. a lintel cast with a beam).
    bearing_mm: NonNegativeInt | None = None

    @model_validator(mode="after")
    def _selects(self) -> LintelRule:
        if not (self.tags or self.kinds):
            raise ValueError("a lintel rule needs 'tags' or 'kinds' to say which openings")
        return self

    def selects(self, otype: OpeningType | None, tag: str) -> bool:
        if self.tags and tag in self.tags:
            return True
        return bool(self.kinds and otype is not None and otype.kind in self.kinds)


class ExternalStep(_Strict):
    """One horizontal bay/step of a stepped exterior wall or parapet."""

    description: str = "Step"
    length_mm: PositiveInt
    height_mm: PositiveInt
    count: PositiveInt = 1
    openings: list[str] = Field(default_factory=list)


class ExternalGable(_Strict):
    """A triangular gable wall peak above eaves: area = 1/2 x base x height."""

    description: str = "Gable"
    base_mm: PositiveInt
    height_mm: PositiveInt
    count: PositiveInt = 1


class ExternalFace(_Strict):
    """The outside faces of walls along one outline: round the building, or round a courtyard,
    duct or light well inside it, with optional horizontal height steps and triangular gable
    peaks. Measured by external plaster and external paint items through ``finish`` and
    ``paint_finish``."""

    id: str
    level: str
    description: str
    #: Length of the faces along the walls (openings included; open stretches left out).
    length_mm: PositiveInt
    #: Overrides the level's external height (leave None when giving steps or gable_only).
    height_mm: PositiveInt | None = None
    #: Number of identical outlines this entry represents (e.g. 3 ducts alike).
    count: PositiveInt = 1
    #: Finish key measured by an external_plaster item; None: not plastered.
    finish: str | None = None
    #: Finish key measured by an external_paint item; None: not painted.
    paint_finish: str | None = None
    #: Horizontal height steps replacing a uniform height (length_mm should match the face).
    steps: list[ExternalStep] = Field(default_factory=list)
    #: Triangular gable peaks added above the wall body (each 1/2 x base x height).
    gables: list[ExternalGable] = Field(default_factory=list)
    #: Standalone gable peak(s) without a rectangular wall body beneath them.
    gable_only: bool = False
    #: Opening entries in these faces (each with its whole count), deducted by the rule set.
    openings: list[str] = Field(default_factory=list)
    #: A doubt recorded when the entry was read (e.g. a name or tag read by AI and accepted):
    #: its lines are NEEDS_REVIEW with this note until a person clears it.
    review_note: str | None = None
    as_read: AsRead = None
    copy_of: CopyOf = None
    provenance: Provenance = Provenance.USER_INPUT

    @model_validator(mode="after")
    def _shape_consistent(self) -> ExternalFace:
        if self.steps and self.height_mm is not None:
            raise ValueError(f"external face {self.id}: give height_mm or steps, not both")
        if self.gable_only and (self.steps or self.height_mm is not None or not self.gables):
            raise ValueError(
                f"external face {self.id}: gable_only requires gables and no height_mm or steps"
            )
        return self


class ItemPart(_Strict):
    """A further measurement under the same BOQ item, by another calculator or selector: one
    tile item laid on floors and as skirting, one brickwork item in walls of two thicknesses.
    The part's lines go under the item, in the item's unit."""

    calculator: CalculatorName
    finish: str | None = None
    material: str | None = None
    thickness_mm: list[PositiveInt] | None = None
    tags: list[str] | None = None
    kinds: list[OpeningKind] | None = None
    frame_mm: PositiveInt | None = None
    per_leaf: bool = False
    diameters: list[PositiveInt] | None = None


#: The fields of an item that say what it measures (an ItemPart replaces them).
_SELECTORS = frozenset(ItemPart.model_fields)


class BoqItem(_Strict):
    code: BoqCode
    description: str
    unit: Unit
    calculator: CalculatorName
    #: Room calculators: measure rooms whose finishes[calculator] equals this key.
    finish: str | None = None
    #: Brickwork selectors.
    material: str | None = None
    thickness_mm: list[PositiveInt] | None = None
    #: Openings selectors: opening types by tag, or by kind (door, window...).
    tags: list[str] | None = None
    kinds: list[OpeningKind] | None = None
    #: Openings by area: measure the shutter inside a frame this wide (jambs, head, and the
    #: sill where the rule set says the kind's frame has one), not the whole opening.
    frame_mm: PositiveInt | None = None
    #: Openings by number: count leaves (OpeningType.leaves), not openings.
    per_leaf: bool = False
    #: Reinforcement: the bar diameters (mm) this item weighs; None weighs every diameter.
    diameters: list[PositiveInt] | None = Field(None, min_length=1)
    #: Further measurements under this item (see ItemPart).
    also: list[ItemPart] = Field(default_factory=list)
    #: Only these levels are measured (e.g. the work up to plinth level in one item, above it in
    #: another); None measures every level. Extra and derived lines keep their own levels.
    levels: list[str] | None = Field(None, min_length=1)
    extra_lines: list[ItemExtraLine] = Field(default_factory=list)
    #: Lines from other items' totals (see DerivedLine).
    derived: list[DerivedLine] = Field(default_factory=list)
    #: calculator same_as: the item whose lines this item measures too, line for line (a
    #: primer or putty under a paint, a ceiling paint over the ceiling plaster), in its unit.
    same_as: BoqCode | None = None
    #: A doubt about how the item is measured (e.g. its calculator was chosen by AI and
    #: accepted): its lines are NEEDS_REVIEW with this note until a person clears it.
    review_note: str | None = None

    @model_validator(mode="after")
    def _check_item(self) -> BoqItem:
        if self.unit not in _ALLOWED_UNITS[self.calculator]:
            allowed = ", ".join(sorted(u.value for u in _ALLOWED_UNITS[self.calculator]))
            raise ValueError(
                f"BOQ item {self.code}: unit {self.unit.value} is not valid for calculator "
                f"'{self.calculator}' (allowed: {allowed})"
            )
        if self.calculator in FINISH_CALCULATORS and not self.finish:
            raise ValueError(f"BOQ item {self.code}: calculator '{self.calculator}' needs 'finish'")
        if self.calculator != "brickwork" and (self.material or self.thickness_mm):
            raise ValueError(
                f"BOQ item {self.code}: 'material'/'thickness_mm' only apply to brickwork"
            )
        if self.calculator not in TAGGED_CALCULATORS and self.tags:
            raise ValueError(
                f"BOQ item {self.code}: 'tags' only apply to openings, footings, columns and "
                "lintels"
            )
        if self.calculator != "openings" and (self.kinds or self.frame_mm or self.per_leaf):
            raise ValueError(
                f"BOQ item {self.code}: 'kinds', 'frame_mm' and 'per_leaf' only apply to openings"
            )
        if self.calculator == "openings":
            if not (self.tags or self.kinds):
                raise ValueError(
                    f"BOQ item {self.code}: an openings item needs 'tags' or 'kinds' to say "
                    "which openings it measures"
                )
            if self.frame_mm and self.unit != Unit.SQM:
                raise ValueError(f"BOQ item {self.code}: 'frame_mm' applies to areas (Sqm)")
            if self.per_leaf and self.unit != Unit.NOS:
                raise ValueError(f"BOQ item {self.code}: 'per_leaf' applies to numbers (Nos)")
        if self.calculator != "reinforcement" and self.diameters is not None:
            raise ValueError(f"BOQ item {self.code}: 'diameters' only apply to reinforcement")
        if self.diameters is not None and len(set(self.diameters)) != len(self.diameters):
            raise ValueError(f"BOQ item {self.code}: a diameter is listed twice in 'diameters'")
        if self.calculator == "manual" and not self.extra_lines:
            raise ValueError(f"BOQ item {self.code}: a manual item needs 'extra_lines'")
        if self.calculator == "derived" and not self.derived:
            raise ValueError(f"BOQ item {self.code}: a derived item needs 'derived' lines")
        if self.calculator == "same_as":
            if self.same_as is None:
                raise ValueError(
                    f"BOQ item {self.code}: a same_as item needs 'same_as', the item whose lines "
                    "it measures"
                )
            if self.also:
                raise ValueError(
                    f"BOQ item {self.code}: a same_as item measures as its item does; it has no "
                    "'also' parts"
                )
        elif self.same_as is not None:
            raise ValueError(f"BOQ item {self.code}: 'same_as' applies to calculator same_as only")
        if any(p.calculator in ("manual", "derived", "same_as", "not_measured") for p in self.also):
            raise ValueError(
                f"BOQ item {self.code}: a part cannot be manual, derived, same_as or "
                "not_measured; give the item extra or derived lines"
            )
        if self.levels is not None and len(set(self.levels)) != len(self.levels):
            raise ValueError(f"BOQ item {self.code}: a level is listed twice in 'levels'")
        if self.also:
            self.parts()  # each part must be a valid item of this code and unit
        return self

    def parts(self) -> list[BoqItem]:
        """What the item measures: itself, then each ``also`` part as an item of the same code,
        description, unit and levels (extra and derived lines stay with the item itself)."""
        base = self.model_dump(
            exclude={"also", "extra_lines", "derived", "review_note", *_SELECTORS}
        )
        return [self] + [
            BoqItem.model_validate({**base, **part.model_dump(exclude_defaults=True)})
            for part in self.also
        ]


class ProjectModel(_Strict):
    schema_version: Literal["0.1"] = "0.1"
    project: ProjectInfo
    ruleset: str = "india_pwd_default"
    levels: list[Level] = Field(min_length=1)
    opening_types: list[OpeningType] = Field(default_factory=list)
    rooms: list[Room] = Field(default_factory=list)
    openings: list[Opening] = Field(default_factory=list)
    walls: list[Wall] = Field(default_factory=list)
    beams: list[Beam] = Field(default_factory=list)
    external_faces: list[ExternalFace] = Field(default_factory=list)
    #: The footing schedule and the footings (structural).
    footing_types: list[FootingType] = Field(default_factory=list)
    footings: list[Footing] = Field(default_factory=list)
    #: The frame: column schedule and columns, beams, slab panels, and lintel rules.
    column_types: list[ColumnType] = Field(default_factory=list)
    columns: list[Column] = Field(default_factory=list)
    frame_beams: list[FrameBeam] = Field(default_factory=list)
    slabs: list[Slab] = Field(default_factory=list)
    lintels: list[LintelRule] = Field(default_factory=list)
    staircases: list[Staircase] = Field(default_factory=list)
    extra_height_areas: list[ExtraHeightArea] = Field(default_factory=list)
    #: Reinforcement: bar groups, each in a member (or free).
    bar_groups: list[BarGroup] = Field(default_factory=list)
    boq_items: list[BoqItem] = Field(min_length=1)

    @model_validator(mode="after")
    def _check_references(self) -> ProjectModel:
        problems = reference_problems(self)
        if problems:
            lines = [p.message for p in problems]
            raise ValueError("invalid building model:\n  - " + "\n  - ".join(lines))
        return self


class Reference(NamedTuple):
    """An entry that does not fit the other entries of its model: names one that is not there,
    or has an id used twice. ``field`` says what of it, ``value`` what it names (for "unique",
    the ids used twice; for "circle", the items on the way round)."""

    key: str
    #: The entry's id, tag or code; None when several share one (``field`` "unique").
    id: str | None
    field: str
    value: tuple[str, ...]
    #: Whose problem it is, in words ("room R1"), and what it is.
    who: str
    text: str

    @property
    def message(self) -> str:
        return f"{self.who}: {self.text}" if self.who else self.text


#: Lists of the model whose ids are one namespace: a bar group's member is named by its id alone.
FRAME_KEYS = ("columns", "frame_beams", "slabs", "staircases", "extra_height_areas")


def reference_problems(model: ProjectModel) -> list[Reference]:
    """What does not fit between the entries of a model, each of them valid on its own."""
    problems: list[Reference] = []

    def wrong(key: str, eid: str, field: str, value: str, who: str, text: str) -> None:
        problems.append(Reference(key, eid, field, (value,), who, text))

    def unique(what: str, key: str, values: list[str]) -> None:
        if twice := _twice(values):
            text = f"duplicate {what}: {', '.join(twice)}"
            problems.append(Reference(key, None, "unique", tuple(twice), "", text))

    unique("level id", "levels", [lv.id for lv in model.levels])
    unique("room id", "rooms", [r.id for r in model.rooms])
    unique("opening id", "openings", [o.id for o in model.openings])
    unique("wall id", "walls", [w.id for w in model.walls])
    unique("beam id", "beams", [b.id for b in model.beams])
    unique("external face id", "external_faces", [f.id for f in model.external_faces])
    unique("opening type tag", "opening_types", [t.tag for t in model.opening_types])
    unique("BOQ code", "boq_items", [i.code for i in model.boq_items])
    unique("footing type tag", "footing_types", [t.tag for t in model.footing_types])
    unique("footing id", "footings", [f.id for f in model.footings])
    unique("column type tag", "column_types", [t.tag for t in model.column_types])
    unique("frame element id", "columns", [e.id for key in FRAME_KEYS for e in getattr(model, key)])

    level_ids = {lv.id for lv in model.levels}
    rooms = {r.id: r for r in model.rooms}
    walls = {w.id: w for w in model.walls}

    def on_a_level(key: str, what: str, entry: Any) -> None:
        if entry.level not in level_ids:
            text = f"unknown level '{entry.level}'"
            wrong(key, entry.id, "level", entry.level, f"{what} {entry.id}", text)

    for room in model.rooms:
        who = f"room {room.id}"
        on_a_level("rooms", "room", room)
        cut = sum(c.length_mm * c.breadth_mm * c.count for c in room.cutouts)
        if cut and cut >= room.length_mm * room.breadth_mm:
            text = "the cut-outs are as large as the room itself"
            wrong("rooms", room.id, "cutouts", "", who, text)
        for c in room.cutouts:
            cut_sides = sorted((c.length_mm, c.breadth_mm))
            room_sides = sorted((room.length_mm, room.breadth_mm))
            if any(a > b for a, b in zip(cut_sides, room_sides, strict=True)):
                text = (
                    f"cut-out {c.length_mm} x {c.breadth_mm} does not fit in "
                    f"{room.length_mm} x {room.breadth_mm}"
                )
                wrong("rooms", room.id, "cutouts", "", who, text)
        for key in sorted(set(room.finishes) | set(room.extra_lines)):
            if key not in ROOM_CALCULATORS:
                text = (
                    f"'{key}' is not a room calculator "
                    f"(expected one of: {', '.join(ROOM_CALCULATORS)})"
                )
                wrong("rooms", room.id, "finishes", key, who, text)
    for wall in model.walls:
        on_a_level("walls", "wall", wall)
    for op in model.openings:
        who = f"opening {op.id}"
        on_a_level("openings", "opening", op)
        if len(set(op.spaces)) != len(op.spaces):
            # Both sides in one room group: a door between two of its rooms.
            twin = rooms.get(op.spaces[0])
            if twin is None or twin.count < 2:
                text = (
                    "the same space is listed twice; that is allowed only for a door between "
                    "two rooms of one group (a room count of 2 or more)"
                )
                wrong("openings", op.id, "spaces_twice", op.spaces[0], who, text)
        for space_id in op.spaces:
            room = rooms.get(space_id)
            if room is None:
                wrong("openings", op.id, "spaces", space_id, who, f"unknown space '{space_id}'")
            elif room.level != op.level:
                text = f"space '{space_id}' is on level {room.level}, the opening is on {op.level}"
                wrong("openings", op.id, "spaces", space_id, who, text)
        if op.wall is not None:
            wall = walls.get(op.wall)
            if wall is None:
                wrong("openings", op.id, "wall", op.wall, who, f"unknown wall '{op.wall}'")
            elif wall.level != op.level:
                text = f"wall '{op.wall}' is on level {wall.level}, the opening is on {op.level}"
                wrong("openings", op.id, "wall", op.wall, who, text)
    for what, key in (
        ("footing", "footings"),
        ("column", "columns"),
        ("frame beam", "frame_beams"),
        ("slab", "slabs"),
        ("staircase", "staircases"),
        ("extra-height area", "extra_height_areas"),
        ("bar group", "bar_groups"),
    ):
        for entry in getattr(model, key):
            on_a_level(key, what, entry)
    unique("bar group id", "bar_groups", [g.id for g in model.bar_groups])
    members = {e.id for key in BAR_MEMBER_KEYS for e in getattr(model, key)}
    for group in model.bar_groups:
        if group.member is not None and group.member not in members:
            text = (
                f"unknown member '{group.member}' (a footing, column, frame beam, slab or "
                "staircase id)"
            )
            wrong("bar_groups", group.id, "member", group.member, f"bar group {group.id}", text)
    for beam in model.beams:
        if beam.room not in rooms:
            text = f"unknown room '{beam.room}'"
            wrong("beams", beam.id, "room", beam.room, f"beam {beam.id}", text)
    openings = {o.id: o for o in model.openings}
    for face in model.external_faces:
        who = f"external face {face.id}"
        on_a_level("external_faces", "external face", face)
        named = [*face.openings, *(op_id for step in face.steps for op_id in step.openings)]
        if twice := _twice(named):
            text = f"duplicate opening in external face {face.id}: {', '.join(twice)}"
            problems.append(
                Reference("external_faces", face.id, "openings_twice", tuple(twice), "", text)
            )
        for op_id in named:
            op = openings.get(op_id)
            if op is None:
                text = f"unknown opening '{op_id}'"
                wrong("external_faces", face.id, "openings", op_id, who, text)
            elif op.level != face.level:
                text = f"opening '{op_id}' is on level {op.level}, the face is on {face.level}"
                wrong("external_faces", face.id, "openings", op_id, who, text)
    problems += _item_problems(model.boq_items, level_ids)
    return problems


def _item_problems(boq_items: list[BoqItem], level_ids: set[str]) -> list[Reference]:
    """What does not fit between the BOQ items, and between them and the levels. Of a line,
    ``value`` is its place in the item's list."""
    problems: list[Reference] = []
    items = {i.code: i for i in boq_items}
    for item in boq_items:

        def wrong(field: str, value: object, text: str, code: str = item.code) -> None:
            who = f"BOQ item {code}"
            problems.append(Reference("boq_items", code, field, (str(value),), who, text))

        for n, line in enumerate(item.extra_lines):
            if line.level not in level_ids:
                wrong("extra_lines", n, f"unknown level '{line.level}'")
        for level_id in item.levels or []:
            if level_id not in level_ids:
                wrong("levels", level_id, f"'levels' names unknown level '{level_id}'")
        for n, line in enumerate(item.derived):
            if line.level not in level_ids:
                wrong("derived", n, f"unknown level '{line.level}'")
            source = items.get(line.from_item)
            if source is None:
                text = f"derived line '{line.description}' is from unknown item '{line.from_item}'"
                wrong("derived", n, text)
            elif source.code == item.code:
                wrong("derived", n, f"derived line '{line.description}' is from the item itself")
            elif line.thickness_mm is None and source.unit != item.unit:
                change = (source.unit, item.unit) in DERIVED_UNIT_CHANGES
                text = (
                    f"derived line '{line.description}' is from item {source.code} in "
                    f"{source.unit.value}, not {item.unit.value}"
                    + (" (give its thickness_mm to turn one into the other)" if change else "")
                )
                wrong("derived", n, text)
            elif line.thickness_mm is not None and (
                (source.unit, item.unit) not in DERIVED_UNIT_CHANGES
            ):
                text = (
                    f"derived line '{line.description}' has a thickness_mm, which turns only Sqm "
                    f"into Cum or Rmt into Sqm; item {source.code} is in {source.unit.value} and "
                    f"this item in {item.unit.value}"
                )
                wrong("derived", n, text)
        if item.same_as is not None:
            source = items.get(item.same_as)
            if source is None:
                wrong("same_as", item.same_as, f"same_as names unknown item '{item.same_as}'")
            elif source.code == item.code:
                wrong("same_as", item.same_as, "same_as names the item itself")
            elif source.unit != item.unit:
                text = (
                    f"same_as item {source.code} is in {source.unit.value}, not {item.unit.value}"
                )
                wrong("same_as", item.same_as, text)
            elif any(p.calculator == "reinforcement" for p in source.parts()):
                text = (
                    f"same_as item {source.code} weighs reinforcement, which is billed once (by "
                    "the bar bending schedule's diameters)"
                )
                wrong("same_as", item.same_as, text)
    if cycle := _derivation_cycle(boq_items):
        text = (
            "BOQ items derive from one another (or measure as one another) in a circle: "
            + " -> ".join(cycle)
        )
        problems.append(Reference("boq_items", None, "circle", tuple(cycle), "", text))
    return problems


def _derivation_cycle(items: list[BoqItem]) -> list[str]:
    """Item codes of a circle of derived lines and same_as items (a -> b -> a), or [] when
    there is none. Only items that exist are followed (an unknown item is reported on its
    own)."""
    deps = {i.code: [c for c in item_sources(i) if c != i.code] for i in items}
    state: dict[str, int] = {}  # 1: on the current path, 2: done
    path: list[str] = []

    def visit(code: str) -> list[str]:
        state[code] = 1
        path.append(code)
        for nxt in deps.get(code, []):
            if nxt not in deps:
                continue
            if state.get(nxt) == 1:
                return [*path[path.index(nxt) :], nxt]
            if state.get(nxt) is None and (found := visit(nxt)):
                return found
        path.pop()
        state[code] = 2
        return []

    for code in deps:
        if state.get(code) is None and (found := visit(code)):
            return found
    return []


def item_sources(item: BoqItem) -> list[str]:
    """The items an item is measured from: those its derived lines take totals of, and the item
    it measures the same as."""
    return [
        *(d.from_item for d in item.derived),
        *([item.same_as] if item.same_as is not None else []),
    ]


def _twice(values: list[str]) -> list[str]:
    """The values there more than once, in the order they come again."""
    seen: set[str] = set()
    twice: list[str] = []
    for value in values:
        if value in seen and value not in twice:
            twice.append(value)
        seen.add(value)
    return twice
