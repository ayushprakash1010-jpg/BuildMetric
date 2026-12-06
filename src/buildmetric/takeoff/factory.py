"""Construction of measurement lines: the single place where a line quantity is computed."""

from __future__ import annotations

from collections.abc import Iterable
from decimal import Decimal

from buildmetric.model.building import BoqItem, ExtraLine, Room
from buildmetric.model.enums import NO_QUANTITY, Status
from buildmetric.model.results import MeasurementLine
from buildmetric.units import line_quantity, mm_to_m


class LineFactory:
    def __init__(self, item: BoqItem, places: int) -> None:
        self.item = item
        self.places = places

    def line(
        self,
        *,
        level: str,
        location: str,
        description: str,
        nos: Decimal | int,
        length_mm: int | None = None,
        breadth_mm: int | None = None,
        height_mm: int | None = None,
        status: Status = Status.CALCULATED,
        sources: Iterable[str] = (),
        rule_refs: Iterable[str] = (),
        notes: Iterable[str] = (),
    ) -> MeasurementLine:
        nos_d = Decimal(nos)
        dims = [None if v is None else mm_to_m(v) for v in (length_mm, breadth_mm, height_mm)]
        quantity = None if status in NO_QUANTITY else line_quantity(nos_d, dims, self.places)
        return MeasurementLine(
            item_code=self.item.code,
            level=level,
            location=location,
            description=description,
            nos=nos_d,
            length_m=dims[0],
            breadth_m=dims[1],
            height_m=dims[2],
            quantity=quantity,
            status=status,
            sources=list(sources),
            rule_refs=list(rule_refs),
            notes=list(notes),
        )

    def extra(self, extra: ExtraLine, *, level: str, location: str, source: str) -> MeasurementLine:
        line = self.line(
            level=level,
            location=location,
            description=extra.description,
            nos=extra.nos,
            length_mm=extra.length_mm,
            breadth_mm=extra.breadth_mm,
            height_mm=extra.height_mm,
            sources=[source],
            notes=[extra.note] if extra.note else [],
        )
        line.manual = True
        return line


def overlap_mm(a_low: int, a_high: int, b_low: int, b_high: int) -> int:
    """Length of the overlap of two vertical ranges (e.g. an opening and a finish zone)."""
    return max(0, min(a_high, b_high) - max(a_low, b_low))


def perimeter_segments(room: Room) -> list[tuple[int, int]]:
    """(multiplier, length_mm) pairs covering one room's wall faces."""
    if room.wall_lengths_mm:
        return [(1, length) for length in room.wall_lengths_mm]
    return [(2, room.length_mm), (2, room.breadth_mm)]


def room_extra_lines(
    factory: LineFactory, room: Room, calculator: str, level_id: str
) -> list[MeasurementLine]:
    return [
        factory.extra(x, level=level_id, location=room.description, source=room.id)
        for x in room.extra_lines.get(calculator, [])
    ]


def room_cutout_lines(factory: LineFactory, room: Room, level_id: str) -> list[MeasurementLine]:
    """Deductions for the parts of L x B that are not floor (see ``Room.cutouts``)."""
    return [
        factory.line(
            level=level_id,
            location=room.description,
            description=f"Deduct {c.description} ({c.length_mm} X {c.breadth_mm})",
            nos=-(c.count * room.count),
            length_mm=c.length_mm,
            breadth_mm=c.breadth_mm,
            sources=[room.id],
        )
        for c in room.cutouts
    ]
