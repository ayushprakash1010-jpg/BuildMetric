"""The bar bending schedule: cutting lengths, total lengths, and kilograms by diameter.

A bar's cutting length is the sum of its segments (a to f), plus its hooks and laps, less the
deductions at its bends, all as the rule set says (``bbs``):

- ``bend_deduction: none`` (the observed sheet): each hook adds max(hook_d x d, hook_min_mm),
  nothing is deducted at bends;
- ``bend_deduction: is2502``: a standard 180 degree hook adds IS 2502's hook allowance H (by the
  bend radius factor k, rounded to the nearest 5 mm, not less than hook_min_mm); a 135 degree
  stirrup hook adds max(hook_d x d, hook_min_mm) less the deduction at its 135 degree bend; each
  bend inside the bar is deducted by bend_deduction_d.

The number of bars is the members alike times the bars in each (given, or from a spacing:
(span - 2 x end) / spacing + 1, rounded by the rule set). Lengths add up by diameter; the
kilograms are metres x the nominal mass, rounded; tonnes are kilograms / 1000. Every value is a
Decimal. A missing input makes its line MISSING_INFO; a diameter with no nominal mass leaves its
bars unweighed, MISSING_INFO, never weighed as nothing.
"""

from __future__ import annotations

from collections import defaultdict
from decimal import Decimal

from buildmetric.model.building import BAR_MEMBER_KEYS, BAR_SHAPES, BarGroup
from buildmetric.model.enums import Severity, Status, worst_status
from buildmetric.model.results import BarSchedule, BbsLine, DiameterTotal, Issue
from buildmetric.rules.ruleset import BbsRules
from buildmetric.takeoff.context import Context
from buildmetric.units import MM_PER_M, round_count, round_half_up, round_step


def bar_schedule(ctx: Context) -> tuple[BarSchedule, list[Issue]]:
    """The schedule of the model's bar groups, and issues (diameters with no nominal mass, a
    rule set without bbs rules)."""
    rules = ctx.rules.bbs
    counts = {e.id: e.count for key in BAR_MEMBER_KEYS for e in getattr(ctx.model, key)}
    lines = [_line(group, rules, counts, ctx) for group in _ordered(ctx)]
    for number, line in enumerate(lines, start=1):
        line.id = f"BB-{number:05d}"
    issues: list[Issue] = []
    if rules is None and lines:
        issues.append(
            Issue(
                severity=Severity.WARNING,
                code="BBS_RULES_MISSING",
                message=f"Rule set {ctx.rules.ref} has no bbs rules: the bar bending schedule "
                "is not measured (add them; the packaged preset has them).",
            )
        )
        return BarSchedule(lines=lines), issues
    assert rules is not None
    totals = _totals(lines, rules)
    for total in totals:
        if total.unit_kg_m is None:
            issues.append(
                Issue(
                    severity=Severity.ERROR,
                    code="BAR_DIAMETER_UNWEIGHED",
                    message=f"{total.dia_mm} mm bars ({total.total_m} m) have no nominal mass in "
                    f"rule set {ctx.rules.ref} (bbs.unit_weights_kg_m): they are not weighed. "
                    "Check the diameter, or add its mass to the rule set.",
                    entities=[ln.group for ln in lines if ln.dia_mm == total.dia_mm],
                )
            )
    return BarSchedule(lines=lines, totals=totals), issues


def _ordered(ctx: Context) -> list[BarGroup]:
    order = ctx.level_order
    return sorted(ctx.model.bar_groups, key=lambda g: order[g.level])


def _line(group: BarGroup, rules: BbsRules | None, counts: dict[str, int], ctx: Context) -> BbsLine:
    line = BbsLine(
        group=group.id,
        level=group.level,
        member=group.member,
        mark=group.mark,
        dia_mm=group.dia_mm,
        shape=group.shape,
        laps=group.laps,
        sources=[group.id, *([group.member] if group.member else [])],
        notes=[group.note] if group.note else [],
    )
    if rules is None:
        line.status = Status.UNSUPPORTED
        line.notes.append(
            f"Rule set {ctx.rules.ref} has no bbs rules: add them (the packaged preset has "
            "them) to measure the bars."
        )
        return line

    missing: list[str] = []
    names, bends, hooks = BAR_SHAPES[group.shape]
    given = {k: v for k, v in group.segments.model_dump().items() if v is not None}
    if group.shape == "custom":
        names = tuple(k for k in names if k in given)
        bends = tuple(group.bends_deg or ())
        hooks = tuple(group.hooks_deg or ())
        if not names:
            missing.append(f"Bar group {group.id}: a custom bar needs its segments.")
    absent = [k for k in names if k not in given]
    if absent:
        missing.append(
            f"Bar group {group.id}: segment(s) {', '.join(absent)} of the {group.shape} bar "
            "not given."
        )
    if group.dia_mm is None:
        missing.append(f"Bar group {group.id}: bar diameter not given (dia_mm).")
    line.segments_m = {k: Decimal(given[k]) / MM_PER_M for k in names if k in given}

    per_member, count_note = _per_member(group, rules, line)
    if count_note:
        missing.append(count_note)
    members = group.members or (counts.get(group.member) if group.member else None)
    if members is None:
        missing.append(f"Bar group {group.id}: how many members alike is unknown.")
    line.members, line.per_member = members, per_member

    if group.dia_mm is not None:
        d = Decimal(group.dia_mm) / MM_PER_M
        hook_m, hook_refs, hook_notes = _hooks(group, hooks, d, rules)
        deduction_m, ded_refs, ded_notes = _deductions(bends, d, rules)
        missing += hook_notes + ded_notes
        line.hooks_m, line.deduction_m = hook_m, deduction_m
        line.rule_refs += [*hook_refs, *ded_refs]
        if group.laps:
            line.lap_m = (
                Decimal(group.lap_mm) / MM_PER_M if group.lap_mm else rules.lap_length_d * d
            )
            if not group.lap_mm:
                line.rule_refs.append("bbs.lap_length_d")
    if missing:
        line.status = Status.MISSING_INFO
        line.notes += missing
        return line

    assert group.dia_mm is not None and per_member is not None and members is not None
    cutting = (
        sum(line.segments_m.values(), Decimal(0))
        + line.hooks_m
        + line.laps * (line.lap_m or Decimal(0))
        - line.deduction_m
    )
    if rules.round_at == "cutting_length":
        cutting = round_step(cutting, Decimal(rules.cutting_step_mm) / MM_PER_M, rules.cutting_mode)
        line.rule_refs += ["bbs.round_at", "bbs.cutting_mode", "bbs.cutting_step_mm"]
    line.cutting_m = cutting
    line.bars = members * per_member
    line.total_m = line.bars * cutting
    if group.dia_mm not in rules.unit_weights_kg_m:
        line.status = Status.MISSING_INFO
        line.notes.append(
            f"No nominal mass for {group.dia_mm} mm bars in the rule set (bbs.unit_weights_kg_m): "
            "not weighed."
        )
    line.rule_refs = list(dict.fromkeys(line.rule_refs))
    return line


def _per_member(group: BarGroup, rules: BbsRules, line: BbsLine) -> tuple[int | None, str | None]:
    if group.per_member is not None:
        return group.per_member, None
    if group.spacing_mm is None:
        return (
            None,
            f"Bar group {group.id}: give per_member, or spacing_mm with span_mm and end_mm.",
        )
    if group.span_mm is None or group.end_mm is None:
        return None, f"Bar group {group.id}: a spacing needs span_mm and end_mm (the end distance)."
    clear = group.span_mm - 2 * group.end_mm
    if clear <= 0:
        return None, f"Bar group {group.id}: the end distances leave no span for bars."
    line.rule_refs.append("bbs.count_rounding")
    n = round_count(Decimal(clear) / Decimal(group.spacing_mm) + 1, rules.count_rounding)
    return n, None


def _hooks(
    group: BarGroup, hooks: tuple[int, ...], d: Decimal, rules: BbsRules
) -> tuple[Decimal, list[str], list[str]]:
    """What the hooks of one bar add (m), the rules used, and any missing value."""
    if not hooks:
        return Decimal(0), [], []
    hook_d = group.hook_d if group.hook_d is not None else rules.hook_allowance_d
    minimum = Decimal(rules.hook_min_mm) / MM_PER_M
    tie = max(hook_d * d, minimum)  # a stirrup hook, or any hook in mode none
    refs = ["bbs.bend_deduction", "bbs.hook_min_mm"]
    if group.hook_d is None:
        refs.append("bbs.hook_allowance_d")
    total = Decimal(0)
    notes: list[str] = []
    for angle in hooks:
        if rules.bend_deduction == "none":
            total += tie
        elif angle == 180:
            k = rules.k(int(d * MM_PER_M))
            per_d = rules.hook180_d_by_k[k]
            step = Decimal(rules.hook180_round_mm)
            allowance = round_step(per_d * d * MM_PER_M, step, "nearest") / MM_PER_M
            total += max(allowance, minimum)
            refs += ["bbs.steel", "bbs.bend_radius_k", "bbs.hook180_d_by_k", "bbs.hook180_round_mm"]
        else:
            if angle not in rules.bend_deduction_d:
                notes.append(f"No bend deduction for {angle} degrees in the rule set.")
                continue
            total += tie - rules.bend_deduction_d[angle] * d
            refs.append("bbs.bend_deduction_d")
    return total, refs, notes


def _deductions(
    bends: tuple[int, ...], d: Decimal, rules: BbsRules
) -> tuple[Decimal, list[str], list[str]]:
    """What is deducted at the bends inside one bar (m), in mode is2502."""
    if rules.bend_deduction == "none" or not bends:
        return Decimal(0), (["bbs.bend_deduction"] if bends else []), []
    total = Decimal(0)
    notes: list[str] = []
    for angle in bends:
        if angle not in rules.bend_deduction_d:
            notes.append(f"No bend deduction for {angle} degrees in the rule set.")
            continue
        total += rules.bend_deduction_d[angle] * d
    return total, ["bbs.bend_deduction", "bbs.bend_deduction_d"], notes


def _totals(lines: list[BbsLine], rules: BbsRules) -> list[DiameterTotal]:
    by_dia: dict[int, list[BbsLine]] = defaultdict(list)
    for line in lines:
        if line.dia_mm is not None:
            by_dia[line.dia_mm].append(line)
    totals = []
    for dia in sorted(by_dia):
        group = by_dia[dia]
        # Every bar whose length is known (an unweighed diameter's bars too: their metres are
        # reported, not weighed); bars missing another input have no length and are noted.
        metres = sum((ln.total_m for ln in group if ln.total_m is not None), Decimal(0))
        weight = rules.unit_weights_kg_m.get(dia)
        total = DiameterTotal(
            dia_mm=dia, total_m=metres, status=worst_status(ln.status for ln in group)
        )
        if weight is None:
            total.status = Status.MISSING_INFO
            total.notes.append(f"No nominal mass for {dia} mm in the rule set: not weighed.")
        else:
            total.unit_kg_m = weight
            total.kg = round_half_up(metres * weight, rules.kg_decimals)
            total.mt = total.kg / 1000
            if any(ln.total_m is None for ln in group):
                total.notes.append(
                    "Some bars of this diameter are missing information: not counted."
                )
        totals.append(total)
    return totals
