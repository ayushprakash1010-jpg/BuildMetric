"""Room-wise wall finishes (internal plaster, wall paint, dado tiles).

For each room: wall faces x finish-zone height, plus manual extras, minus openings according to
the rule set's opening bands. The finish zone of plaster and paint runs from the dado/skirting
top (when excluded by the rules) up to the room's finish height; a dado's runs from the floor
(or the skirting top) up to the room's dado height. Openings are deducted only for the part
inside the zone. A one-face deduction is split between the sides whose finish zone the opening
cuts.
"""

from __future__ import annotations

from decimal import Decimal

from buildmetric.model.building import BoqItem, Level, Opening, OpeningType, Room
from buildmetric.model.enums import Status
from buildmetric.model.results import MeasurementLine
from buildmetric.rules.ruleset import WallFinishRules
from buildmetric.takeoff.context import Context
from buildmetric.takeoff.factory import (
    LineFactory,
    overlap_mm,
    perimeter_segments,
    room_extra_lines,
)


def wall_finish(item: BoqItem, ctx: Context) -> list[MeasurementLine]:
    rules: WallFinishRules | None = getattr(ctx.rules, item.calculator)
    factory = LineFactory(item, ctx.line_places)
    lines: list[MeasurementLine] = []
    for level in ctx.model.levels:
        for room in ctx.rooms_for(item, level.id):
            if rules is None:
                lines.append(
                    factory.line(
                        level=level.id,
                        location=room.description,
                        description=room.description,
                        nos=room.count,
                        status=Status.MISSING_INFO,
                        sources=[room.id],
                        notes=[
                            f"Rule set {ctx.rules.ref} has no {item.calculator} rules: add them "
                            "(the packaged preset has them) to measure this item."
                        ],
                    )
                )
                continue
            lines.extend(_room_lines(item, room, level, rules, ctx, factory))
    return lines


def _room_lines(
    item: BoqItem,
    room: Room,
    level: Level,
    rules: WallFinishRules,
    ctx: Context,
    factory: LineFactory,
) -> list[MeasurementLine]:
    cat = item.calculator
    loc = room.description
    top, bottom, zone_refs = _finish_zone(room, level, rules, cat)
    if top is None:
        where = (
            f"dado_height_mm on room {room.id}"
            if cat == "dado"
            else f"plaster_height_mm on room {room.id} or level {level.id}"
        )
        return [
            factory.line(
                level=level.id,
                location=loc,
                description=loc,
                nos=room.count,
                status=Status.MISSING_INFO,
                sources=[room.id],
                notes=[f"Finish height unknown: set {where}."],
            )
        ]

    zone = top - bottom
    if zone <= 0:
        return [
            factory.line(
                level=level.id,
                location=loc,
                description=loc,
                nos=room.count,
                status=Status.MISSING_INFO,
                sources=[room.id],
                rule_refs=zone_refs,
                notes=[f"No finish zone: excluded height {bottom} mm >= finish height {top} mm."],
            )
        ]

    lines: list[MeasurementLine] = []
    for multiplier, length in perimeter_segments(room):
        lines.append(
            factory.line(
                level=level.id,
                location=loc,
                description="" if lines else loc,
                nos=multiplier * room.count,
                length_mm=length,
                height_mm=zone,
                sources=[room.id],
                rule_refs=zone_refs,
            )
        )
    lines.extend(room_extra_lines(factory, room, cat, level.id))

    skipped: list[str] = []
    for op in ctx.openings_by_room.get(room.id, []):
        lines.extend(_deduction(op, room, level, rules, ctx, factory, cat, bottom, top, skipped))
    if skipped:
        lines[0].notes.append("Not deducted: " + "; ".join(skipped))
        if f"{cat}.bands" not in lines[0].rule_refs:
            lines[0].rule_refs.append(f"{cat}.bands")
    return lines


def _finish_zone(
    room: Room, level: Level, rules: WallFinishRules, cat: str
) -> tuple[int | None, int, list[str]]:
    """Top and bottom (mm above floor) of a room's finish zone, and the rules that set them.

    The top is None when no finish height is known.
    """
    bottom = 0
    refs: list[str] = []
    if cat == "dado":
        if rules.exclude_skirting_zone and room.skirting_height_mm:
            bottom = room.skirting_height_mm
            refs.append(f"{cat}.exclude_skirting_zone")
        return room.dado_height_mm, bottom, refs
    top = room.plaster_height_mm or level.plaster_height_mm
    if rules.exclude_dado_zone and room.dado_height_mm:
        bottom = max(bottom, room.dado_height_mm)
        refs.append(f"{cat}.exclude_dado_zone")
    if rules.exclude_skirting_zone and room.skirting_height_mm:
        bottom = max(bottom, room.skirting_height_mm)
        refs.append(f"{cat}.exclude_skirting_zone")
    return top, bottom, refs


def _finished_sides(
    op: Opening, otype: OpeningType, rules: WallFinishRules, ctx: Context, cat: str
) -> int:
    """Sides of the opening that carry this finish category (under any BOQ item) where the
    opening actually cuts the finish zone.

    A toilet door that lies entirely within the toilet's dado cuts only the other room's finish,
    so that room deducts the whole face instead of half of it.
    """
    sides = 0
    for space_id in op.spaces:
        room = ctx.rooms[space_id]
        if not room.finishes.get(cat):
            continue
        top, bottom, _ = _finish_zone(room, ctx.levels[room.level], rules, cat)
        if top is None or overlap_mm(otype.sill_mm, otype.top_mm, bottom, top) > 0:
            sides += 1
    return sides


def _deduction(
    op: Opening,
    room: Room,
    level: Level,
    rules: WallFinishRules,
    ctx: Context,
    factory: LineFactory,
    cat: str,
    bottom: int,
    top: int,
    skipped: list[str],
) -> list[MeasurementLine]:
    loc = room.description
    otype = ctx.types.get(op.type)
    if otype is None:
        return [
            factory.line(
                level=level.id,
                location=loc,
                description=f"Deduction for opening ({op.type})",
                nos=-op.count,
                status=Status.MISSING_INFO,
                sources=[op.id, room.id],
                notes=[f"Opening type {op.type} is not in the door/window schedule; size unknown."],
            )
        ]

    band = rules.band_for(otype.area_m2)
    refs = [f"{cat}.bands"]
    if band.mode == "none":
        skipped.append(f"{otype.label} {otype.area_m2} m2 (opening band: no deduction)")
        return []
    height = overlap_mm(otype.sill_mm, otype.top_mm, bottom, top)
    if height <= 0:
        skipped.append(f"{otype.label} (outside the finish zone)")
        return []

    sides = _finished_sides(op, otype, rules, ctx, cat)
    if band.mode == "one_face":
        if sides >= 2:
            factor = rules.shared_split
            refs.append(f"{cat}.shared_split")
        else:
            factor = rules.single_side_factor
            refs.append(f"{cat}.single_side_factor")
    else:
        factor = Decimal(1)

    lines = [
        factory.line(
            level=level.id,
            location=loc,
            description=f"Deduction for {otype.label}",
            nos=-(factor * op.count),
            length_mm=otype.width_mm,
            height_mm=height,
            sources=[op.id, room.id],
            rule_refs=refs,
        )
    ]
    if band.add_jambs:
        jamb_refs = [*refs, f"{cat}.sill_surface_kinds"]
        lines.append(
            _jambs(
                op, otype, room, level, rules, ctx, factory, jamb_refs, sides, bottom, top, height
            )
        )
    return lines


def _jambs(
    op: Opening,
    otype: OpeningType,
    room: Room,
    level: Level,
    rules: WallFinishRules,
    ctx: Context,
    factory: LineFactory,
    refs: list[str],
    sides: int,
    bottom: int,
    top: int,
    height: int,
) -> MeasurementLine:
    """Jambs, soffit and sill surfaces of a large opening, shared between the measured sides."""
    perimeter = 2 * height
    if otype.top_mm <= top:
        perimeter += otype.width_mm  # soffit
    has_sill = otype.kind in rules.sill_surface_kinds
    if has_sill and otype.sill_mm >= bottom and otype.sill_mm > 0:
        perimeter += otype.width_mm  # sill
    thickness = ctx.wall_thickness(op)
    share = Decimal(1) / Decimal(max(sides, 1))
    return factory.line(
        level=level.id,
        location=room.description,
        description=f"Add jambs, soffit & sill for {otype.label}",
        nos=share * op.count,
        length_mm=perimeter,
        breadth_mm=thickness,
        status=Status.MISSING_INFO if thickness is None else Status.CALCULATED,
        sources=[op.id, room.id],
        rule_refs=refs,
        notes=[] if thickness else [f"{op.id}: wall thickness unknown for jambs."],
    )
