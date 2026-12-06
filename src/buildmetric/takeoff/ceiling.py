"""Ceiling plaster: room soffit areas (Nos x L x B) plus manual extras (beam sides etc.)."""

from __future__ import annotations

from buildmetric.model.building import BoqItem
from buildmetric.model.results import MeasurementLine
from buildmetric.takeoff.context import Context
from buildmetric.takeoff.factory import LineFactory, room_cutout_lines, room_extra_lines


def ceiling_plaster(item: BoqItem, ctx: Context) -> list[MeasurementLine]:
    factory = LineFactory(item, ctx.places)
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
    return lines
