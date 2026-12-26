"""Brickwork: wall-wise Nos x L x t x H (Cum) or Nos x L x H (Sqm), less openings in the wall and,
where the rule set says so (``brickwork.lintel_deduction``), the lintels over them."""

from __future__ import annotations

from buildmetric.model.building import BoqItem, LintelRule, OpeningType
from buildmetric.model.enums import Status, Unit
from buildmetric.model.results import MeasurementLine
from buildmetric.takeoff.context import Context
from buildmetric.takeoff.factory import LineFactory, overlap_mm
from buildmetric.units import mm2_to_m2


def brickwork(item: BoqItem, ctx: Context) -> list[MeasurementLine]:
    factory = LineFactory(item, ctx.line_places)
    by_volume = item.unit == Unit.CUM
    threshold = ctx.rules.brickwork.min_deductible_opening_m2
    rule_ref = "brickwork.min_deductible_opening_m2"
    lintel_rule = ctx.rules.brickwork.lintel_deduction
    deduct_lintels = lintel_rule not in (None, "none")
    # What every deduction below rests on: the lintel rule too, where the rule set states it.
    rule_refs = [rule_ref, *(["brickwork.lintel_deduction"] if lintel_rule else [])]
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
                lintel = ctx.lintel_rule(op) if deduct_lintels else None
                if lintel is None or lintel.depth_mm is None:
                    area, with_lintel = otype.area_m2, ""
                else:
                    area = mm2_to_m2(otype.width_mm, otype.height_mm + lintel.depth_mm)
                    with_lintel = " with its lintel"
                if area <= threshold:
                    skipped.append(f"{otype.label} {area} m2{with_lintel} (<= {threshold} m2)")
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
                        rule_refs=rule_refs,
                    )
                )
                if lintel is None:
                    continue
                name = f"lintel over {otype.label}"
                if otype.top_mm >= height:
                    skipped.append(f"{name} (above wall height)")
                    continue
                length, depth, unknown = _lintel(
                    otype, lintel, height, full_length=lintel_rule == "full_length"
                )
                lines.append(
                    factory.line(
                        level=level.id,
                        location=loc,
                        description=f"Deduction for {name}",
                        nos=-op.count,
                        length_mm=length,
                        breadth_mm=thickness,
                        height_mm=depth,
                        status=Status.MISSING_INFO if unknown else Status.CALCULATED,
                        sources=[op.id, wall.id],
                        rule_refs=rule_refs,
                        notes=unknown,
                    )
                )
            if skipped:
                wall_line.notes.append("Not deducted: " + "; ".join(skipped))
                wall_line.rule_refs.append(rule_ref)
    return lines


def _lintel(
    otype: OpeningType, lintel: LintelRule, wall_height: int, *, full_length: bool
) -> tuple[int | None, int | None, list[str]]:
    """The lintel's length, and its depth within the wall (mm; None: not known), and what is not
    known, in words."""
    unknown = []
    length: int | None = otype.width_mm
    if full_length and lintel.bearing_mm is None:
        length = None
        unknown.append("bearing")
    elif full_length:
        length = otype.width_mm + 2 * lintel.bearing_mm
    depth: int | None = None
    if lintel.depth_mm is None:
        unknown.append("depth")
    else:
        depth = overlap_mm(otype.top_mm, otype.top_mm + lintel.depth_mm, 0, wall_height)
    return (
        length,
        depth,
        [
            f"Lintel {what} unknown: set {what}_mm on the lintel rule for {otype.tag}."
            for what in unknown
        ],
    )
