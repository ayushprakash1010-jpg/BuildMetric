"""Brickwork: wall-wise Nos x L x t x H (Cum) or Nos x L x H (Sqm), less openings in the wall."""

from __future__ import annotations

from buildmetric.model.building import BoqItem
from buildmetric.model.enums import Status, Unit
from buildmetric.model.results import MeasurementLine
from buildmetric.takeoff.context import Context
from buildmetric.takeoff.factory import LineFactory, overlap_mm


def brickwork(item: BoqItem, ctx: Context) -> list[MeasurementLine]:
    factory = LineFactory(item, ctx.line_places)
    by_volume = item.unit == Unit.CUM
    threshold = ctx.rules.brickwork.min_deductible_opening_m2
    rule_ref = "brickwork.min_deductible_opening_m2"
    lines: list[MeasurementLine] = []

    for level in ctx.model.levels:
        for wall in ctx.walls_for(item, level.id):
            loc = wall.description
            thickness = wall.thickness_mm if by_volume else None
            height = wall.height_mm or level.brick_height_mm
            if height is None:
                lines.append(
                    factory.line(
                        level=level.id,
                        location=loc,
                        description=loc,
                        nos=wall.count,
                        length_mm=wall.length_mm,
                        breadth_mm=thickness,
                        status=Status.MISSING_INFO,
                        sources=[wall.id],
                        notes=[
                            f"Wall height unknown: set height_mm on wall {wall.id} "
                            f"or brick_height_mm on level {level.id}."
                        ],
                    )
                )
                continue

            wall_line = factory.line(
                level=level.id,
                location=loc,
                description=loc,
                nos=wall.count,
                length_mm=wall.length_mm,
                breadth_mm=thickness,
                height_mm=height,
                sources=[wall.id],
            )
            lines.append(wall_line)

            skipped: list[str] = []
            for op in ctx.openings_by_wall.get(wall.id, []):
                otype = ctx.types.get(op.type)
                if otype is None:
                    lines.append(
                        factory.line(
                            level=level.id,
                            location=loc,
                            description=f"Deduction for opening ({op.type})",
                            nos=-op.count,
                            status=Status.MISSING_INFO,
                            sources=[op.id, wall.id],
                            notes=[f"Opening type {op.type} is not in the schedule; size unknown."],
                        )
                    )
                    continue
                if otype.area_m2 <= threshold:
                    skipped.append(f"{otype.label} {otype.area_m2} m2 (<= {threshold} m2)")
                    continue
                opening_height = overlap_mm(otype.sill_mm, otype.top_mm, 0, height)
                if opening_height <= 0:
                    skipped.append(f"{otype.label} (above wall height)")
                    continue
                lines.append(
                    factory.line(
                        level=level.id,
                        location=loc,
                        description=f"Deduction for {otype.label}",
                        nos=-op.count,
                        length_mm=otype.width_mm,
                        breadth_mm=thickness,
                        height_mm=opening_height,
                        sources=[op.id, wall.id],
                        rule_refs=[rule_ref],
                    )
                )
            if skipped:
                wall_line.notes.append("Not deducted: " + "; ".join(skipped))
                wall_line.rule_refs.append(rule_ref)
    return lines
