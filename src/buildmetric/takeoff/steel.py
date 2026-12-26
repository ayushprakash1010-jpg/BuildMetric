"""The steel abstract: the bar bending schedule's weight, by diameter, against what the steel
(``reinforcement``) BOQ items bill.

For each diameter: the schedule's metres, nominal mass, kilograms and tonnes (as
``takeoff/bbs.py`` weighs them), the kilograms its levels add up to (each level rounded to
``bbs.kg_decimals``), and the kilograms the steel items' lines bill (tonnes x 1000). For each
steel item: its total in its unit and in tonnes. Then the schedule's total against the items':
the lines against the schedule (kg), and the items' rounded totals against the schedule (MT).
Every value is a Decimal; nothing here is rounded.
"""

from __future__ import annotations

from decimal import Decimal

from buildmetric.model.enums import Unit, by_steel_unit, worst_status
from buildmetric.model.results import (
    BarSchedule,
    ItemResult,
    SteelAbstract,
    SteelDiameterRow,
    SteelItemRow,
)

_KG_PER_MT = Decimal(1000)


def steel_abstract(schedule: BarSchedule, items: list[ItemResult]) -> SteelAbstract | None:
    """None when the schedule is not weighed (no bbs rules) or no item bills steel."""
    steel = [r for r in items if r.item.calculator == "reinforcement"]
    if not steel or not schedule.totals:
        return None
    rows = []
    for total in schedule.totals:
        lines = [
            (result, line)
            for result in steel
            for line in result.lines
            if line.bar_dia_mm == total.dia_mm
        ]
        billed = sum(
            (
                _kg(line.quantity, result.item.unit)
                for result, line in lines
                if line.quantity is not None
            ),
            Decimal(0),
        )
        levels = [t for t in schedule.level_totals if t.dia_mm == total.dia_mm]
        levels_kg = (
            None
            if any(t.kg is None for t in levels)
            else sum((t.kg for t in levels if t.kg is not None), Decimal(0))
        )
        rows.append(
            SteelDiameterRow(
                dia_mm=total.dia_mm,
                total_m=total.total_m,
                unit_kg_m=total.unit_kg_m,
                bbs_kg=total.kg,
                bbs_mt=total.mt,
                levels_kg=levels_kg,
                billed_kg=billed,
                billed_mt=billed / _KG_PER_MT,
                difference_kg=None if total.kg is None else billed - total.kg,
                items=list(dict.fromkeys(result.item.code for result, _ in lines)),
                status=worst_status([total.status, *(line.status for _, line in lines)]),
            )
        )
    item_rows = [
        SteelItemRow(
            code=r.item.code,
            description=r.item.description,
            unit=r.item.unit,
            diameters=r.item.diameters,
            total=r.total,
            mt=None if r.total is None else _kg(r.total, r.item.unit) / _KG_PER_MT,
            status=r.status,
        )
        for r in steel
    ]
    bbs_kg = sum((row.bbs_kg for row in rows if row.bbs_kg is not None), Decimal(0))
    billed_kg = sum((row.billed_kg for row in rows), Decimal(0))
    billed_mt = sum((row.mt for row in item_rows if row.mt is not None), Decimal(0))
    bbs_mt = bbs_kg / _KG_PER_MT
    return SteelAbstract(
        diameters=rows,
        items=item_rows,
        bbs_kg=bbs_kg,
        bbs_mt=bbs_mt,
        billed_kg=billed_kg,
        billed_lines_mt=billed_kg / _KG_PER_MT,
        billed_mt=billed_mt,
        difference_kg=billed_kg - bbs_kg,
        difference_mt=billed_mt - bbs_mt,
    )


def _kg(quantity: Decimal, unit: Unit) -> Decimal:
    """A steel item's quantity in kilograms, from MT or Kg (``STEEL_UNITS``); any other unit is
    an error, never taken for tonnes."""
    return by_steel_unit(unit, kg=quantity, mt=quantity * _KG_PER_MT)
