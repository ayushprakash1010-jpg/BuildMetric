"""Reinforcement BOQ items: the weight of the bars on the bar bending schedule.

One line for each diameter the item weighs (``diameters``; None: all) at each level: 1 x L,
L the kilograms of those bars (``Kg``) or the tonnes (``MT``, kilograms / 1000) as the schedule
gives them (``takeoff/bbs.py``: metres x nominal mass, rounded to ``bbs.kg_decimals``). The
workbook links L to that diameter's total on the BBS sheet. Nothing is weighed here: a
diameter with no nominal mass gives a MISSING_INFO line, and bars missing information make the
line NEEDS_REVIEW (their weight is not in the total).
"""

from __future__ import annotations

from buildmetric.model.building import BoqItem
from buildmetric.model.enums import Status, by_steel_unit
from buildmetric.model.results import MeasurementLine
from buildmetric.takeoff.context import Context
from buildmetric.takeoff.factory import LineFactory

_RULES = ["bbs.unit_weights_kg_m", "bbs.kg_decimals"]


def reinforcement(item: BoqItem, ctx: Context) -> list[MeasurementLine]:
    schedule = ctx.bbs
    if schedule is None:
        return []
    # Rounded as bbs.item_round_at says (the supplied rule set: only the item total).
    factory = LineFactory(item, ctx.item_line_places(item))
    wanted = None if item.diameters is None else set(item.diameters)
    lines: list[MeasurementLine] = []
    for total in schedule.level_totals:
        if wanted is not None and total.dia_mm not in wanted:
            continue
        assert total.level is not None
        bars = [
            ln for ln in schedule.lines if ln.level == total.level and ln.dia_mm == total.dia_mm
        ]
        description = f"{total.dia_mm} mm dia bars (bar bending schedule)"
        sources = list(dict.fromkeys(ln.group for ln in bars))
        if total.kg is None or total.mt is None:
            lines.append(
                factory.weight(
                    level=total.level,
                    description=description,
                    dia_mm=total.dia_mm,
                    value=None,
                    status=Status.MISSING_INFO,
                    sources=sources,
                    rule_refs=_RULES,
                    notes=total.notes,
                )
            )
            continue
        value = by_steel_unit(item.unit, kg=total.kg, mt=total.mt)
        notes = [f"{total.total_m:.3f} m x {total.unit_kg_m} kg/m = {total.kg} kg", *total.notes]
        status = Status.CALCULATED
        worst = total.status
        if worst.severity > Status.CALCULATED.severity:
            status = Status.NEEDS_REVIEW
            notes.append(f"Bars of this diameter are {worst.value} on the bar bending schedule.")
        lines.append(
            factory.weight(
                level=total.level,
                description=description,
                dia_mm=total.dia_mm,
                value=value,
                status=status,
                sources=sources,
                rule_refs=_RULES,
                notes=notes,
            )
        )
    return lines
