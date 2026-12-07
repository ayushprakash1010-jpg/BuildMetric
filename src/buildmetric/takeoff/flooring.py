"""Flooring: room areas (Nos x L x B) plus door-sill strips (width x wall thickness)."""

from __future__ import annotations

from buildmetric.model.building import BoqItem, Level
from buildmetric.model.enums import Status
from buildmetric.model.results import MeasurementLine
from buildmetric.takeoff.context import Context
from buildmetric.takeoff.factory import LineFactory, room_cutout_lines, room_extra_lines


def flooring(item: BoqItem, ctx: Context) -> list[MeasurementLine]:
    factory = LineFactory(item, ctx.line_places)
    lines: list[MeasurementLine] = []
    for level in ctx.model.levels:
        for room in ctx.rooms_for(item, level.id):
            lines.append(
                factory.line(
                    level=level.id,
                    location=room.description,
                    description=room.description,
                    nos=room.count,
                    length_mm=room.length_mm,
                    breadth_mm=room.breadth_mm,
                    sources=[room.id],
                )
            )
            lines.extend(room_cutout_lines(factory, room, level.id))
            lines.extend(room_extra_lines(factory, room, item.calculator, level.id))
        if ctx.rules.flooring.include_door_sills:
            lines.extend(_door_sills(item, ctx, factory, level))
    return lines


def _door_sills(
    item: BoqItem, ctx: Context, factory: LineFactory, level: Level
) -> list[MeasurementLine]:
    rule_ref = "flooring.include_door_sills"
    lines: list[MeasurementLine] = []
    for op in ctx.model.openings:
        if op.level != level.id:
            continue
        otype = ctx.types.get(op.type)
        if otype is None or otype.kind not in ctx.rules.flooring.sill_opening_kinds:
            continue  # unknown types are reported once as a TAG_NOT_IN_SCHEDULE issue

        finishes: list[str] = []
        for space_id in op.spaces:
            finish = ctx.rooms[space_id].finishes.get("flooring")
            if finish and finish not in finishes:
                finishes.append(finish)
        notes: list[str] = []
        status = Status.CALCULATED
        if op.sill_finish:
            target = op.sill_finish
        elif not finishes:
            continue
        else:
            target = finishes[0]
            if len(finishes) > 1:
                status = Status.NEEDS_REVIEW
                notes.append(
                    f"{op.id}: spaces have different floor finishes ({', '.join(finishes)}); "
                    f"sill assigned to '{target}'. Set sill_finish to confirm."
                )
        if target != item.finish:
            continue

        thickness = ctx.wall_thickness(op)
        if thickness is None:
            status = Status.MISSING_INFO
            notes.append(f"{op.id}: wall thickness unknown (set wall or wall_thickness_mm).")
        lines.append(
            factory.line(
                level=level.id,
                location=otype.label,
                description=otype.label,
                nos=op.count,
                length_mm=otype.width_mm,
                breadth_mm=thickness,
                status=status,
                sources=[op.id],
                rule_refs=[rule_ref],
                notes=notes,
            )
        )
    return lines
