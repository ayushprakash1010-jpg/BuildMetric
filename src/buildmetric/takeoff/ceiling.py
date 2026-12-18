"""Ceiling plaster and ceiling paint: room soffit areas (Nos x L x B), the sides of beams below
the slab, and manual extras. Each reads its own rule block (``ceiling``, ``ceiling_paint``)."""

from __future__ import annotations

from buildmetric.model.building import BoqItem, Room
from buildmetric.model.enums import Status
from buildmetric.model.results import MeasurementLine
from buildmetric.takeoff.context import Context
from buildmetric.takeoff.factory import LineFactory, room_cutout_lines, room_extra_lines

#: The rule block each ceiling calculator reads its beam-side rule from.
RULE_BLOCK = {"ceiling_plaster": "ceiling", "ceiling_paint": "ceiling_paint"}


def ceiling_plaster(item: BoqItem, ctx: Context) -> list[MeasurementLine]:
    """Also ceiling paint: the same measurement, by the item's calculator and its rules."""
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
            lines.extend(_beam_lines(room, level.id, ctx, factory, item.calculator))
            lines.extend(room_extra_lines(factory, room, item.calculator, level.id))
    return lines


def _beam_lines(
    room: Room, level_id: str, ctx: Context, factory: LineFactory, calculator: str
) -> list[MeasurementLine]:
    """Each beam's exposed sides: Nos (sides x beams x rooms) x length x depth below the
    slab."""
    beams = ctx.beams_by_room.get(room.id, [])
    if not beams:
        return []
    block = RULE_BLOCK[calculator]
    rules = getattr(ctx.rules, block)
    if rules is None:
        what = "ceiling" if block == "ceiling" else "ceiling paint"
        return [
            factory.line(
                level=level_id,
                location=room.description,
                description=f"{beam.description} sides",
                nos=beam.sides * beam.count * room.count,
                status=Status.MISSING_INFO,
                sources=[beam.id, room.id],
                notes=[
                    f"Rule set {ctx.rules.ref} has no {what} rules: add them (the packaged "
                    "preset has them) to measure beam sides."
                ],
            )
            for beam in beams
        ]
    if not rules.measure_beam_sides:
        return []
    return [
        factory.line(
            level=level_id,
            location=room.description,
            description=f"{beam.description} sides ({beam.depth_mm} below the slab)",
            nos=beam.sides * beam.count * room.count,
            length_mm=beam.length_mm,
            height_mm=beam.depth_mm,
            sources=[beam.id, room.id],
            rule_refs=[f"{block}.measure_beam_sides"],
        )
        for beam in beams
    ]
