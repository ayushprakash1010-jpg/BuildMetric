"""Skirting: room perimeter x skirting height (Sqm) or running length (Rmt), less openings."""

from __future__ import annotations

from buildmetric.model.building import BoqItem
from buildmetric.model.enums import Status, Unit
from buildmetric.model.results import MeasurementLine
from buildmetric.takeoff.context import Context
from buildmetric.takeoff.factory import LineFactory, perimeter_segments, room_extra_lines


def skirting(item: BoqItem, ctx: Context) -> list[MeasurementLine]:
    factory = LineFactory(item, ctx.line_places)
    by_area = item.unit == Unit.SQM
    deduct = ctx.rules.skirting.deduct_openings_below_skirting
    rule_ref = "skirting.deduct_openings_below_skirting"
    rmt_ref = "skirting.rmt_max_sill_mm"
    lines: list[MeasurementLine] = []

    for level in ctx.model.levels:
        for room in ctx.rooms_for(item, level.id):
            loc = room.description
            height = room.skirting_height_mm
            if by_area and height is None:
                lines.append(
                    factory.line(
                        level=level.id,
                        location=loc,
                        description=loc,
                        nos=room.count,
                        status=Status.MISSING_INFO,
                        sources=[room.id],
                        notes=[f"skirting_height_mm not given for room {room.id}."],
                    )
                )
                continue

            first = len(lines)
            for multiplier, length in perimeter_segments(room):
                lines.append(
                    factory.line(
                        level=level.id,
                        location=loc,
                        description=loc if len(lines) == first else "",
                        nos=multiplier * room.count,
                        length_mm=length,
                        height_mm=height if by_area else None,
                        sources=[room.id],
                    )
                )
            lines.extend(room_extra_lines(factory, room, item.calculator, level.id))

            if not deduct:
                continue
            refs = [rule_ref] if by_area else [rule_ref, rmt_ref]
            for op in ctx.openings_by_room.get(room.id, []):
                otype = ctx.types.get(op.type)
                if otype is None:
                    lines.append(
                        factory.line(
                            level=level.id,
                            location=loc,
                            description=f"Deduction for opening ({op.type})",
                            nos=-op.count,
                            status=Status.MISSING_INFO,
                            sources=[op.id, room.id],
                            rule_refs=[rule_ref],
                            notes=[f"Opening type {op.type} is not in the schedule."],
                        )
                    )
                    continue
                if by_area:
                    cuts = otype.sill_mm < height  # the opening interrupts the skirting band
                else:
                    cuts = otype.sill_mm <= ctx.rules.skirting.rmt_max_sill_mm
                if not cuts:
                    continue
                lines.append(
                    factory.line(
                        level=level.id,
                        location=loc,
                        description=f"Deduction for {otype.label}",
                        nos=-op.count,
                        length_mm=otype.width_mm,
                        height_mm=height if by_area else None,
                        sources=[op.id, room.id],
                        rule_refs=list(refs),
                    )
                )
    return lines
