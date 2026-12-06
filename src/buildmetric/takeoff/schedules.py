"""Door/window and room schedules (counts and areas) for the workbook."""

from __future__ import annotations

from collections import defaultdict

from buildmetric.model.results import OpeningScheduleRow, RoomScheduleRow
from buildmetric.takeoff.context import Context
from buildmetric.units import mm2_to_m2


def opening_schedule(ctx: Context) -> list[OpeningScheduleRow]:
    counts: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for op in ctx.model.openings:
        counts[op.type][op.level] += op.count

    rows: list[OpeningScheduleRow] = []
    for otype in ctx.model.opening_types:
        per_level = dict(counts.get(otype.tag, {}))
        rows.append(
            OpeningScheduleRow(
                tag=otype.tag,
                in_schedule=True,
                kind=otype.kind,
                width_mm=otype.width_mm,
                height_mm=otype.height_mm,
                sill_mm=otype.sill_mm,
                top_mm=otype.top_mm,
                area_m2=otype.area_m2,
                counts=per_level,
                total=sum(per_level.values()),
            )
        )
    for tag, per_level in counts.items():
        if tag not in ctx.types:
            rows.append(
                OpeningScheduleRow(
                    tag=tag,
                    in_schedule=False,
                    counts=dict(per_level),
                    total=sum(per_level.values()),
                )
            )
    return rows


def room_schedule(ctx: Context) -> list[RoomScheduleRow]:
    rooms = sorted(ctx.model.rooms, key=lambda r: ctx.level_order[r.level])
    return [
        RoomScheduleRow(
            id=room.id,
            level=room.level,
            description=room.description,
            length_mm=room.length_mm,
            breadth_mm=room.breadth_mm,
            count=room.count,
            area_each_m2=mm2_to_m2(room.length_mm, room.breadth_mm),
            finishes=dict(room.finishes),
        )
        for room in rooms
    ]
