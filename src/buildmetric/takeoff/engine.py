"""Takeoff orchestration: building model + rule set -> measurement lines per BOQ item."""

from __future__ import annotations

from collections.abc import Callable
from decimal import Decimal

from buildmetric import __version__
from buildmetric.model.building import BoqItem, ProjectModel
from buildmetric.model.enums import NO_QUANTITY, Severity, Status, worst_status
from buildmetric.model.results import Issue, ItemResult, MeasurementLine, TakeoffResult
from buildmetric.rules.ruleset import RuleSet
from buildmetric.takeoff.brickwork import brickwork
from buildmetric.takeoff.ceiling import ceiling_plaster
from buildmetric.takeoff.checks import check_model
from buildmetric.takeoff.context import Context
from buildmetric.takeoff.external import external_plaster
from buildmetric.takeoff.factory import LineFactory
from buildmetric.takeoff.flooring import flooring
from buildmetric.takeoff.openings import openings
from buildmetric.takeoff.schedules import opening_schedule, room_schedule
from buildmetric.takeoff.skirting import skirting
from buildmetric.takeoff.wall_finish import wall_finish
from buildmetric.units import line_quantity, round_half_up

Calculator = Callable[[BoqItem, Context], list[MeasurementLine]]

CALCULATORS: dict[str, Calculator] = {
    "flooring": flooring,
    "skirting": skirting,
    "dado": wall_finish,
    "wall_plaster": wall_finish,
    "wall_paint": wall_finish,
    "ceiling_plaster": ceiling_plaster,
    "external_plaster": external_plaster,
    "brickwork": brickwork,
    "openings": openings,
    "manual": lambda item, ctx: [],
}


def run_takeoff(
    model: ProjectModel, rules: RuleSet, *, input_sha256: str | None = None
) -> TakeoffResult:
    ctx = Context.build(model, rules)
    issues = check_model(ctx)
    items: list[ItemResult] = []

    for item in model.boq_items:
        factory = LineFactory(item, ctx.places)
        lines: list[MeasurementLine] = []
        for part in item.parts():
            lines += CALCULATORS[part.calculator](part, ctx)
        for extra in item.extra_lines:
            lines.append(
                factory.extra(
                    extra, level=extra.level, location=extra.description, source=f"boq:{item.code}"
                )
            )
        # sorted() is stable: level order first, generation order kept within a level.
        lines = sorted(lines, key=lambda ln: ctx.level_order[ln.level])
        if rules.consolidate_identical_lines:
            lines = consolidate(lines, ctx.places)

        if not lines:
            issues.append(
                Issue(
                    severity=Severity.WARNING,
                    code="ITEM_SELECTS_NOTHING",
                    message=f"BOQ item {item.code} ({_calculators(item)}) produced no "
                    "measurement lines; check its finish/material/thickness/tags selector.",
                    entities=[f"boq:{item.code}"],
                )
            )
        items.append(
            ItemResult(
                item=item,
                lines=lines,
                total=_sum(lines, ctx.places),
                level_totals={
                    lv.id: _sum([ln for ln in lines if ln.level == lv.id], ctx.places)
                    for lv in model.levels
                },
                status=worst_status(ln.status for ln in lines) if lines else Status.NEEDS_REVIEW,
            )
        )

    number = 0
    for result in items:
        for line in result.lines:
            number += 1
            line.id = f"ML-{number:05d}"

    return TakeoffResult(
        engine_version=__version__,
        model=model,
        ruleset=rules,
        items=items,
        issues=issues,
        opening_schedule=opening_schedule(ctx),
        room_schedule=room_schedule(ctx),
        input_sha256=input_sha256,
    )


def consolidate(lines: list[MeasurementLine], places: int) -> list[MeasurementLine]:
    """Merge lines identical except for Nos (e.g. two entries for identical rooms).

    The quantity is recomputed from the merged Nos, not summed from rounded quantities, exactly as
    an engineer writes "14 x 4.200 x 3.000" once.
    """
    merged: list[MeasurementLine] = []
    index: dict[tuple, int] = {}
    for line in lines:
        key = (
            line.level,
            line.location,
            line.description,
            line.length_m,
            line.breadth_m,
            line.height_m,
            line.status,
            tuple(line.rule_refs),
            line.nos < 0,
            line.manual,
        )
        if key not in index:
            index[key] = len(merged)
            merged.append(line.model_copy(deep=True))
            continue
        target = merged[index[key]]
        target.nos += line.nos
        target.sources = _unique(target.sources + line.sources)
        target.notes = _unique(target.notes + line.notes)
        if target.status not in NO_QUANTITY:
            dims = (target.length_m, target.breadth_m, target.height_m)
            target.quantity = line_quantity(target.nos, dims, places)
    return merged


def _calculators(item: BoqItem) -> str:
    return ", ".join(dict.fromkeys(part.calculator for part in item.parts()))


def _sum(lines: list[MeasurementLine], places: int) -> Decimal:
    total = sum((ln.quantity for ln in lines if ln.quantity is not None), Decimal(0))
    return round_half_up(total, places)


def _unique(values: list[str]) -> list[str]:
    return list(dict.fromkeys(values))
