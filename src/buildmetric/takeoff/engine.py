"""Takeoff orchestration: building model + rule set -> measurement lines per BOQ item."""

from __future__ import annotations

import dataclasses
from collections.abc import Callable
from decimal import Decimal

from buildmetric import __version__
from buildmetric.model.building import BoqItem, DerivedLine, ProjectModel, item_sources
from buildmetric.model.enums import NO_QUANTITY, Severity, Status, worst_status
from buildmetric.model.results import Issue, ItemResult, MeasurementLine, TakeoffResult
from buildmetric.model.unfinished import Partial
from buildmetric.rules.ruleset import RuleSet
from buildmetric.takeoff.bbs import bar_schedule
from buildmetric.takeoff.brickwork import brickwork
from buildmetric.takeoff.ceiling import ceiling_plaster
from buildmetric.takeoff.checks import check_bbs, check_model, check_steel
from buildmetric.takeoff.context import Context
from buildmetric.takeoff.doubts import with_doubts
from buildmetric.takeoff.external import external_paint, external_plaster
from buildmetric.takeoff.factory import LineFactory
from buildmetric.takeoff.flooring import flooring
from buildmetric.takeoff.footings import (
    excavation,
    footing_concrete,
    footing_formwork,
    footing_pcc,
)
from buildmetric.takeoff.frame import (
    beam_concrete,
    beam_formwork,
    column_concrete,
    column_formwork,
    lintel_concrete,
    lintel_formwork,
    slab_concrete,
    slab_formwork,
)
from buildmetric.takeoff.openings import openings
from buildmetric.takeoff.reinforcement import reinforcement
from buildmetric.takeoff.schedules import opening_schedule, room_schedule
from buildmetric.takeoff.skirting import skirting
from buildmetric.takeoff.stairs import (
    edge_formwork,
    extra_height_formwork,
    landing_formwork,
    stair_concrete,
    stair_formwork,
)
from buildmetric.takeoff.steel import steel_abstract
from buildmetric.takeoff.unfinished import left_out_lines, unfinished_issues, waiting_for
from buildmetric.takeoff.wall_finish import wall_finish
from buildmetric.units import line_quantity, round_half_up

Calculator = Callable[[BoqItem, Context], list[MeasurementLine]]

#: What the line of an item not measured yet says.
NOT_MEASURED = "Not measured yet"

CALCULATORS: dict[str, Calculator] = {
    "flooring": flooring,
    "skirting": skirting,
    "dado": wall_finish,
    "wall_plaster": wall_finish,
    "wall_paint": wall_finish,
    "ceiling_plaster": ceiling_plaster,
    "ceiling_paint": ceiling_plaster,
    "external_plaster": external_plaster,
    "external_paint": external_paint,
    "brickwork": brickwork,
    "openings": openings,
    "excavation": excavation,
    "footing_pcc": footing_pcc,
    "footing_concrete": footing_concrete,
    "footing_formwork": footing_formwork,
    "column_concrete": column_concrete,
    "column_formwork": column_formwork,
    "beam_concrete": beam_concrete,
    "beam_formwork": beam_formwork,
    "slab_concrete": slab_concrete,
    "slab_formwork": slab_formwork,
    "lintel_concrete": lintel_concrete,
    "lintel_formwork": lintel_formwork,
    "stair_concrete": stair_concrete,
    "stair_formwork": stair_formwork,
    "landing_formwork": landing_formwork,
    "edge_formwork": edge_formwork,
    "extra_height_formwork": extra_height_formwork,
    "reinforcement": reinforcement,
    "manual": lambda item, ctx: [],
    "derived": lambda item, ctx: [],
    #: Measured from the other item's lines (``_measure``).
    "same_as": lambda item, ctx: [],
    #: Nothing yet: one line says so (``_measure``).
    "not_measured": lambda item, ctx: [],
}


def run_takeoff(
    model: ProjectModel,
    rules: RuleSet,
    *,
    input_sha256: str | None = None,
    partial: Partial | None = None,
) -> TakeoffResult:
    """``partial``: what was left out of ``model`` because it is not finished
    (``buildmetric.partial``)."""
    ctx = Context.build(model, rules, partial)
    issues = unfinished_issues(ctx) + check_model(ctx)
    # The bar bending schedule comes first: reinforcement items weigh it.
    schedule = None
    bbs_issues: list[Issue] = []
    if model.bar_groups:
        schedule, bbs_issues = bar_schedule(ctx)
        ctx = dataclasses.replace(ctx, bbs=schedule)
    # An item derived from others is measured after them; the results keep the model's order.
    results: dict[str, ItemResult] = {}
    for item in _in_dependency_order(model.boq_items):
        results[item.code] = _measure(item, ctx, results, issues)
    items = [results[item.code] for item in model.boq_items]
    steel = None
    if schedule is not None:
        steel = steel_abstract(schedule, items)
        issues += bbs_issues + check_bbs(ctx, schedule) + check_steel(steel)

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
        bbs=schedule,
        steel=steel,
        unfinished=ctx.partial.unfinished,
        input_sha256=input_sha256,
    )


def _measure(
    item: BoqItem, ctx: Context, results: dict[str, ItemResult], issues: list[Issue]
) -> ItemResult:
    line_places = ctx.item_line_places(item)
    factory = LineFactory(item, line_places)
    lines: list[MeasurementLine] = []
    for part in item.parts():
        lines += CALCULATORS[part.calculator](part, ctx)
    if item.same_as is not None:
        # The other item's lines, line for line (its extra and derived lines too).
        lines += [factory.same(ln, item.same_as) for ln in results[item.same_as].lines]
    if item.levels is not None:
        lines = [ln for ln in lines if ln.level in item.levels]
    if item.calculator == "not_measured":
        what_to_do = waiting_for(item, ctx) or (
            "Choose what measures it, or enter its lines (calculator manual)."
        )
        lines.append(_pending_line(factory, item, ctx, what_to_do))
    elif item.same_as is not None and not lines and results[item.same_as].total is None:
        # Its item's lines say "not measured" on a level this one leaves out.
        lines.append(_pending_line(factory, item, ctx, f"Item {item.same_as} is not measured yet."))
    for extra in item.extra_lines:
        lines.append(
            factory.extra(
                extra, level=extra.level, location=extra.description, source=f"boq:{item.code}"
            )
        )
    for derived in item.derived:
        lines.append(_derived_line(factory, derived, results))
    lines += left_out_lines(item, ctx, factory)
    # sorted() is stable: level order first, then the groups in the order they first appear;
    # generation order is kept within a group.
    group_order: dict[str | None, int] = {}
    for line in lines:
        group_order.setdefault(line.group, len(group_order))
    lines = sorted(lines, key=lambda ln: (ctx.level_order[ln.level], group_order[ln.group]))
    if ctx.rules.consolidate_identical_lines:
        lines = consolidate(lines, line_places)
    lines = with_doubts(lines, item, ctx)

    if not lines:
        issues.append(
            Issue(
                severity=Severity.WARNING,
                code="ITEM_SELECTS_NOTHING",
                message=f"BOQ item {item.code} ({_calculators(item)}) produced no "
                "measurement lines; check its finish/material/thickness/tags/levels selector.",
                entities=[f"boq:{item.code}"],
            )
        )
    # Level and group totals are rounded as the lines are: not at all with round_at item_total.
    sub_places = line_places
    return ItemResult(
        item=item,
        lines=lines,
        total=_known(lines, ctx.places),
        level_totals={
            lv.id: _known([ln for ln in lines if ln.level == lv.id], sub_places)
            for lv in ctx.model.levels
        },
        group_totals={
            group: _sum([ln for ln in lines if ln.group == group], sub_places)
            for group in group_order
            if group is not None
        },
        status=worst_status(ln.status for ln in lines) if lines else Status.NEEDS_REVIEW,
    )


def _pending_line(
    factory: LineFactory, item: BoqItem, ctx: Context, what_to_do: str
) -> MeasurementLine:
    """The line of an item nobody measures yet: no quantity, never 0."""
    return factory.line(
        level=item.levels[0] if item.levels else ctx.model.levels[0].id,
        location=NOT_MEASURED,
        description=NOT_MEASURED,
        nos=1,
        status=Status.MISSING_INFO,
        sources=[f"boq:{item.code}"],
        notes=[what_to_do],
    )


def _derived_line(
    factory: LineFactory, derived: DerivedLine, results: dict[str, ItemResult]
) -> MeasurementLine:
    """A line whose L is the total of the item (or one group of it) it is derived from. The
    source's doubts carry over: a total with lines to review or missing makes this line
    NEEDS_REVIEW."""
    source = results[derived.from_item]
    what = f"Item {source.item.code}"
    if derived.from_group is None:
        value = source.total
        lines = source.lines
    else:
        what += f" group '{derived.from_group}'"
        if derived.from_group not in source.group_totals:
            groups = ", ".join(f"'{g}'" for g in source.group_totals) or "none"
            return factory.derived(
                derived,
                value=None,
                status=Status.MISSING_INFO,
                notes=[
                    f"Item {source.item.code} has no group '{derived.from_group}' "
                    f"(its groups: {groups})."
                ],
            )
        value = source.group_totals[derived.from_group]
        lines = [ln for ln in source.lines if ln.group == derived.from_group]
    if not lines:
        return factory.derived(
            derived,
            value=value,
            status=Status.NEEDS_REVIEW,
            notes=[f"{what} has no measurement lines, so its total is 0."],
        )
    if all(ln.quantity is None for ln in lines):
        return factory.derived(
            derived,
            value=None,
            status=Status.MISSING_INFO,
            notes=[f"{what} is not measured: none of its lines has a quantity."],
        )
    worst = worst_status(ln.status for ln in lines)
    if worst.severity > Status.CALCULATED.severity:
        return factory.derived(
            derived,
            value=value,
            status=Status.NEEDS_REVIEW,
            notes=[f"{what} has lines {worst.value}: its total may be incomplete."],
        )
    return factory.derived(derived, value=value)


def _in_dependency_order(items: list[BoqItem]) -> list[BoqItem]:
    """Every item after the items its derived lines come from and the item it measures the same
    as (the model has no circles)."""
    by_code = {item.code: item for item in items}
    seen: set[str] = set()
    order: list[BoqItem] = []

    def visit(item: BoqItem) -> None:
        if item.code in seen:
            return
        seen.add(item.code)
        for code in item_sources(item):
            visit(by_code[code])
        order.append(item)

    for item in items:
        visit(item)
    return order


def consolidate(lines: list[MeasurementLine], places: int | None) -> list[MeasurementLine]:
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
            line.form,
            line.group,
            None if line.frustum is None else line.frustum.areas_and_height,
            None if line.slant is None else line.slant.terms,
            None if line.derived_from is None else tuple(line.derived_from.model_dump().values()),
            line.bar_dia_mm,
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
            ends = None if target.frustum is None else target.frustum.areas_and_height
            slant = None if target.slant is None else target.slant.terms
            target.quantity = line_quantity(target.nos, dims, places, target.form, ends, slant)
    return merged


def _calculators(item: BoqItem) -> str:
    return ", ".join(dict.fromkeys(part.calculator for part in item.parts()))


def _known(lines: list[MeasurementLine], places: int | None) -> Decimal | None:
    """The lines' quantities added up; None when there are lines and none has a quantity: what is
    not known is not 0."""
    if lines and all(ln.quantity is None for ln in lines):
        return None
    return _sum(lines, places)


def _sum(lines: list[MeasurementLine], places: int | None) -> Decimal:
    total = sum((ln.quantity for ln in lines if ln.quantity is not None), Decimal(0))
    return total if places is None else round_half_up(total, places)


def _unique(values: list[str]) -> list[str]:
    return list(dict.fromkeys(values))
