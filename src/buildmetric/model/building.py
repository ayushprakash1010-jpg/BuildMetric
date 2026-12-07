"""Building model: the structured input to the takeoff engine.

In Phase 1 the model is written by hand (YAML). From Phase 2 the drawing pipeline produces the
same model, so calculators never depend on where a number came from; provenance fields record it.
All lengths are integer millimetres.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    NonNegativeInt,
    PositiveInt,
    model_validator,
)

from buildmetric.model.enums import OpeningKind, Provenance, Unit
from buildmetric.units import Dec, mm2_to_m2

CalculatorName = Literal[
    "flooring",
    "skirting",
    "dado",
    "wall_plaster",
    "wall_paint",
    "ceiling_plaster",
    "brickwork",
    "openings",
    "manual",
]

#: Calculators that measure rooms. A room opts in through ``finishes[<calculator>] = <finish>``.
ROOM_CALCULATORS: tuple[str, ...] = (
    "flooring",
    "skirting",
    "dado",
    "wall_plaster",
    "wall_paint",
    "ceiling_plaster",
)

_ALLOWED_UNITS: dict[str, frozenset[Unit]] = {
    "flooring": frozenset({Unit.SQM}),
    "skirting": frozenset({Unit.SQM, Unit.RMT}),
    "dado": frozenset({Unit.SQM}),
    "wall_plaster": frozenset({Unit.SQM}),
    "wall_paint": frozenset({Unit.SQM}),
    "ceiling_plaster": frozenset({Unit.SQM}),
    "brickwork": frozenset({Unit.CUM, Unit.SQM}),
    #: Sqm: width x height (of the shutter, with frame_mm); Nos: openings or leaves; Rmt: frame.
    "openings": frozenset({Unit.SQM, Unit.NOS, Unit.RMT}),
    "manual": frozenset(Unit),
}
#: Calculator -> units it can produce.
ALLOWED_UNITS = _ALLOWED_UNITS


def _code_to_str(value: object) -> object:
    # YAML reads `code: 63` as an int; BOQ numbers are identifiers. Quote codes such as "9.120".
    if isinstance(value, int | float) and not isinstance(value, bool):
        return str(value)
    return value


BoqCode = Annotated[str, BeforeValidator(_code_to_str)]


class _Strict(BaseModel):
    # Unknown keys are errors: a misspelt key (e.g. "plaster_hieght_mm") must never be ignored.
    model_config = ConfigDict(extra="forbid")


class ProjectInfo(_Strict):
    name_of_work: str
    building: str
    client: str | None = None
    agency: str | None = None
    agreement_no: str | None = None


class Level(_Strict):
    id: str
    name: str
    #: Default finish height for wall plaster/paint (e.g. floor to slab soffit).
    plaster_height_mm: PositiveInt | None = None
    #: Default brickwork height (e.g. floor to beam bottom).
    brick_height_mm: PositiveInt | None = None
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


class ExtraLine(_Strict):
    """A manual measurement line (e.g. column offsets). ``nos`` is the total for the group."""

    description: str
    nos: Dec
    length_mm: PositiveInt | None = None
    breadth_mm: PositiveInt | None = None
    height_mm: PositiveInt | None = None
    note: str | None = None


class ItemExtraLine(ExtraLine):
    level: str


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
    provenance: Provenance = Provenance.USER_INPUT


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
    #: Further measurements under this item (see ItemPart).
    also: list[ItemPart] = Field(default_factory=list)
    extra_lines: list[ItemExtraLine] = Field(default_factory=list)

    @model_validator(mode="after")
    def _check_item(self) -> BoqItem:
        if self.unit not in _ALLOWED_UNITS[self.calculator]:
            allowed = ", ".join(sorted(u.value for u in _ALLOWED_UNITS[self.calculator]))
            raise ValueError(
                f"BOQ item {self.code}: unit {self.unit.value} is not valid for calculator "
                f"'{self.calculator}' (allowed: {allowed})"
            )
        if self.calculator in ROOM_CALCULATORS and not self.finish:
            raise ValueError(f"BOQ item {self.code}: calculator '{self.calculator}' needs 'finish'")
        if self.calculator != "brickwork" and (self.material or self.thickness_mm):
            raise ValueError(
                f"BOQ item {self.code}: 'material'/'thickness_mm' only apply to brickwork"
            )
        if self.calculator != "openings" and (
            self.tags or self.kinds or self.frame_mm or self.per_leaf
        ):
            raise ValueError(
                f"BOQ item {self.code}: 'tags', 'kinds', 'frame_mm' and 'per_leaf' only apply "
                "to openings"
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
        if self.calculator == "manual" and not self.extra_lines:
            raise ValueError(f"BOQ item {self.code}: a manual item needs 'extra_lines'")
        if any(part.calculator == "manual" for part in self.also):
            raise ValueError(
                f"BOQ item {self.code}: a part cannot be manual; give the item extra lines"
            )
        if self.also:
            self.parts()  # each part must be a valid item of this code and unit
        return self

    def parts(self) -> list[BoqItem]:
        """What the item measures: itself, then each ``also`` part as an item of the same code,
        description and unit (extra lines stay with the item itself)."""
        base = self.model_dump(exclude={"also", "extra_lines", *_SELECTORS})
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
    boq_items: list[BoqItem] = Field(min_length=1)

    @model_validator(mode="after")
    def _check_references(self) -> ProjectModel:
        problems: list[str] = []
        _require_unique(problems, "level id", [lv.id for lv in self.levels])
        _require_unique(problems, "room id", [r.id for r in self.rooms])
        _require_unique(problems, "opening id", [o.id for o in self.openings])
        _require_unique(problems, "wall id", [w.id for w in self.walls])
        _require_unique(problems, "opening type tag", [t.tag for t in self.opening_types])
        _require_unique(problems, "BOQ code", [i.code for i in self.boq_items])

        level_ids = {lv.id for lv in self.levels}
        rooms = {r.id: r for r in self.rooms}
        walls = {w.id: w for w in self.walls}

        for room in self.rooms:
            if room.level not in level_ids:
                problems.append(f"room {room.id}: unknown level '{room.level}'")
            cut = sum(c.length_mm * c.breadth_mm * c.count for c in room.cutouts)
            if cut and cut >= room.length_mm * room.breadth_mm:
                problems.append(f"room {room.id}: the cut-outs are as large as the room itself")
            for c in room.cutouts:
                cut_sides = sorted((c.length_mm, c.breadth_mm))
                room_sides = sorted((room.length_mm, room.breadth_mm))
                if any(a > b for a, b in zip(cut_sides, room_sides, strict=True)):
                    problems.append(
                        f"room {room.id}: cut-out {c.length_mm} x {c.breadth_mm} does not fit "
                        f"in {room.length_mm} x {room.breadth_mm}"
                    )
            for key in sorted(set(room.finishes) | set(room.extra_lines)):
                if key not in ROOM_CALCULATORS:
                    problems.append(
                        f"room {room.id}: '{key}' is not a room calculator "
                        f"(expected one of: {', '.join(ROOM_CALCULATORS)})"
                    )
        for wall in self.walls:
            if wall.level not in level_ids:
                problems.append(f"wall {wall.id}: unknown level '{wall.level}'")
        for op in self.openings:
            if op.level not in level_ids:
                problems.append(f"opening {op.id}: unknown level '{op.level}'")
            if len(set(op.spaces)) != len(op.spaces):
                # Both sides in one room group: a door between two of its rooms.
                twin = rooms.get(op.spaces[0])
                if twin is None or twin.count < 2:
                    problems.append(
                        f"opening {op.id}: the same space is listed twice; that is allowed only "
                        "for a door between two rooms of one group (a room count of 2 or more)"
                    )
            for space_id in op.spaces:
                room = rooms.get(space_id)
                if room is None:
                    problems.append(f"opening {op.id}: unknown space '{space_id}'")
                elif room.level != op.level:
                    problems.append(
                        f"opening {op.id}: space '{space_id}' is on level {room.level}, "
                        f"the opening is on {op.level}"
                    )
            if op.wall is not None:
                wall = walls.get(op.wall)
                if wall is None:
                    problems.append(f"opening {op.id}: unknown wall '{op.wall}'")
                elif wall.level != op.level:
                    problems.append(
                        f"opening {op.id}: wall '{op.wall}' is on level {wall.level}, "
                        f"the opening is on {op.level}"
                    )
        for item in self.boq_items:
            for line in item.extra_lines:
                if line.level not in level_ids:
                    problems.append(f"BOQ item {item.code}: unknown level '{line.level}'")

        if problems:
            raise ValueError("invalid building model:\n  - " + "\n  - ".join(problems))
        return self


def _require_unique(problems: list[str], what: str, values: list[str]) -> None:
    seen: set[str] = set()
    duplicates: list[str] = []
    for value in values:
        if value in seen and value not in duplicates:
            duplicates.append(value)
        seen.add(value)
    if duplicates:
        problems.append(f"duplicate {what}: {', '.join(duplicates)}")
