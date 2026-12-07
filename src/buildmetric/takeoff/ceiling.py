"""Ceiling plaster: room soffit areas (Nos x L x B), the sides of beams below the slab, and
manual extras."""

from __future__ import annotations

from buildmetric.model.building import BoqItem, Room
from buildmetric.model.enums import Status
from buildmetric.model.results import MeasurementLine
from buildmetric.takeoff.context import Context
from buildmetric.takeoff.factory import LineFactory, room_cutout_lines, room_extra_lines


def ceiling_plaster(item: BoqItem, ctx: Context) -> list[MeasurementLine]:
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
            lines.extend(_beam_lines(room, level.id, ctx, factory))
            lines.extend(room_extra_lines(factory, room, item.calculator, level.id))
    return lines


def _beam_lines(
    room: Room, level_id: str, ctx: Context, factory: LineFactory
) -> list[MeasurementLine]:
    """Each beam's exposed sides: Nos (sides x beams x rooms) x length x depth below the
    slab."""
    beams = ctx.beams_by_room.get(room.id, [])
    if not beams:
        return []
    rules = ctx.rules.ceiling
    if rules is None:
        return [
            factory.line(
                level=level_id,
                location=room.description,
                description=f"{beam.description} sides",
                nos=beam.sides * beam.count * room.count,
                status=Status.MISSING_INFO,
                sources=[beam.id, room.id],
                notes=[
                    f"Rule set {ctx.rules.ref} has no ceiling rules: add them (the packaged "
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
            rule_refs=["ceiling.measure_beam_sides"],
        )
        for beam in beams
    ]
