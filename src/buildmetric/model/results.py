"""Takeoff output: measurement lines, item results, schedules and issues."""

from __future__ import annotations

from collections.abc import Iterator
from decimal import Decimal

from pydantic import BaseModel, Field

from buildmetric.model.building import BoqItem, ProjectModel
from buildmetric.model.enums import OpeningKind, Severity, Status
from buildmetric.rules.ruleset import RuleSet


class MeasurementLine(BaseModel):
    """One row of a detailed measurement sheet: Nos x L x B x H = Quantity."""

    id: str = ""
    item_code: str
    level: str
    #: Grouping key (room or wall description); continuation lines share it.
    location: str
    #: Printed text; empty for continuation lines of the same room.
    description: str
    nos: Decimal
    length_m: Decimal | None = None
    breadth_m: Decimal | None = None
    height_m: Decimal | None = None
    #: None when inputs are missing; such lines are excluded from totals.
    quantity: Decimal | None
    status: Status = Status.CALCULATED
    sources: list[str] = Field(default_factory=list)
    rule_refs: list[str] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)
    #: Entered by a person as an extra line (of a room or a BOQ item), not computed from the
    #: model's entities.
    manual: bool = False


class Issue(BaseModel):
    severity: Severity
    code: str
    message: str
    entities: list[str] = Field(default_factory=list)


class ItemResult(BaseModel):
    item: BoqItem
    lines: list[MeasurementLine]
    total: Decimal
    level_totals: dict[str, Decimal]
    status: Status


class OpeningScheduleRow(BaseModel):
    tag: str
    in_schedule: bool
    kind: OpeningKind | None = None
    width_mm: int | None = None
    height_mm: int | None = None
    sill_mm: int | None = None
    top_mm: int | None = None
    area_m2: Decimal | None = None
    counts: dict[str, int]
    total: int


class RoomScheduleRow(BaseModel):
    id: str
    level: str
    description: str
    length_mm: int
    breadth_mm: int
    count: int
    area_each_m2: Decimal
    finishes: dict[str, str]


class TakeoffResult(BaseModel):
    engine_version: str
    model: ProjectModel
    ruleset: RuleSet
    items: list[ItemResult]
    issues: list[Issue]
    opening_schedule: list[OpeningScheduleRow]
    room_schedule: list[RoomScheduleRow]
    input_sha256: str | None = None

    def all_lines(self) -> Iterator[MeasurementLine]:
        for item in self.items:
            yield from item.lines

    def rules_used(self) -> list[str]:
        return sorted({ref for line in self.all_lines() for ref in line.rule_refs})
