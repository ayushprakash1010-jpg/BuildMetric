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
Decimal. A missing input makes its line MISSING_INFO (laps, or the bearing of bars along a
member, left empty when a group was drafted from a schedule, too); a diameter with no nominal
mass leaves its bars unweighed, MISSING_INFO, never weighed as nothing. A group with a review
note (a doubt recorded when it was drafted from a drawing) is NEEDS_REVIEW until it is cleared.
"""

from __future__ import annotations

import math
from collections import defaultdict
from decimal import Decimal
from typing import Any

from buildmetric.model.building import (
    BAR_MEMBER_KEYS,
    BAR_SHAPES,
    BarFromMember,
    BarGroup,
    Column,
    FrameBeam,
)
from buildmetric.model.enums import Severity, Status, worst_status
from buildmetric.model.results import BarSchedule, BbsLine, DiameterTotal, Issue
from buildmetric.rules.ruleset import BbsRules
from buildmetric.takeoff.context import Context
from buildmetric.takeoff.doubts import bar_doubts
from buildmetric.units import MM_PER_M, round_count, round_half_up, round_step

_MEMBER_KINDS = {
    "footings": "footing",
    "columns": "column",
    "frame_beams": "beam",
    "slabs": "slab",
    "staircases": "staircase",
}
#: Shapes whose bars run along the member, so its bearing (from_member.bearing_mm) adds to them.
_ALONG_MEMBER = ("straight", "straight_hooked", "l_bar", "u_bar")


def bar_schedule(ctx: Context) -> tuple[BarSchedule, list[Issue]]:
    """The schedule of the model's bar groups, and issues (diameters with no nominal mass, a
    rule set without bbs rules)."""
    rules = ctx.rules.bbs
    members: dict[str, tuple[str, Any]] = {
        e.id: (_MEMBER_KINDS[key], e) for key in BAR_MEMBER_KEYS for e in getattr(ctx.model, key)
    }
    lines = []
    doubts = bar_doubts(ctx)
    for group in _ordered(ctx):
        line = _line(group, rules, members, ctx)
        notes = [*([group.review_note] if group.review_note else []), *doubts.get(group.id, [])]
        if notes:
            line.notes += notes
            if line.status == Status.CALCULATED:
                line.status = Status.NEEDS_REVIEW
        lines.append(line)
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
    level_totals = [
        total
        for level in dict.fromkeys(line.level for line in lines)
        for total in _totals([ln for ln in lines if ln.level == level], rules, level)
    ]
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
    return BarSchedule(lines=lines, totals=totals, level_totals=level_totals), issues


def _ordered(ctx: Context) -> list[BarGroup]:
    order = ctx.level_order
    return sorted(ctx.model.bar_groups, key=lambda g: order[g.level])


def _line(
    group: BarGroup,
    rules: BbsRules | None,
    members_map: dict[str, tuple[str, Any]],
    ctx: Context,
) -> BbsLine:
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
    gen_notes: list[str] = []
    if group.from_member is not None:
        given, span_mm, end_mm, gen_notes = _segments_from_member(
            group, rules, members_map, ctx, line
        )
        missing += gen_notes
    else:
        given = {k: v for k, v in group.segments.model_dump().items() if v is not None}
        span_mm, end_mm = group.span_mm, group.end_mm
        if group.shape == "custom":
            names = tuple(k for k in names if k in given)
            bends = tuple(group.bends_deg or ())
            hooks = tuple(group.hooks_deg or ())
            if not names:
                missing.append(f"Bar group {group.id}: a custom bar needs its segments.")
    if group.from_member is None or not missing:
        absent = [k for k in names if k not in given]
        if absent:
            missing.append(
                f"Bar group {group.id}: segment(s) {', '.join(absent)} of the {group.shape} bar "
                "not given."
            )
    if group.dia_mm is None:
        missing.append(f"Bar group {group.id}: bar diameter not given (dia_mm).")
    if group.laps is None:
        missing.append(
            f"Bar group {group.id}: laps not given (enter 0 if the bars are not lapped)."
        )
    line.segments_m = {k: Decimal(given[k]) / MM_PER_M for k in names if k in given}

    per_member: int | None = None
    if not (gen_notes and group.spacing_mm is not None and span_mm is None):
        per_member, count_note = _per_member(group, rules, line, span_mm=span_mm, end_mm=end_mm)
        if count_note:
            missing.append(count_note)
    info = members_map.get(group.member) if group.member else None
    members = group.members or (info[1].count if info else None)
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
    assert line.laps is not None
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


def _segments_from_member(
    group: BarGroup,
    rules: BbsRules,
    members_map: dict[str, tuple[str, Any]],
    ctx: Context,
    line: BbsLine,
) -> tuple[dict[str, int], int | None, int | None, list[str]]:
    assert group.member is not None and group.from_member is not None
    if group.shape == "custom":
        return {}, None, None, [f"Bar group {group.id}: a custom bar needs explicit segments."]
    info = members_map.get(group.member)
    if info is None:
        return {}, None, None, [f"Bar group {group.id}: unknown member '{group.member}'."]
    kind, entry = info
    spec = group.from_member
    if spec.bearing_mm is None and group.shape in _ALONG_MEMBER:
        return (
            {},
            None,
            None,
            [
                f"Bar group {group.id}: how far the bars run beyond the {kind} at each end "
                "(from_member.bearing_mm: bearing, anchorage or lap into the next member) is not "
                "given; enter 0 if they stop at the cover."
            ],
        )
    if spec.cover_mm is not None:
        cover = spec.cover_mm
    elif kind in rules.cover_mm:
        cover = rules.cover_mm[kind]
        line.rule_refs.append("bbs.cover_mm")
    else:
        return (
            {},
            None,
            None,
            [
                f"Rule set {ctx.rules.ref} has no cover for {kind} in bbs.cover_mm: "
                "set bbs.cover_mm or from_member.cover_mm."
            ],
        )

    dist_span: int | None = None
    notes: list[str] = []
    segs: dict[str, int] = {}
    if kind == "footing":
        ftype = ctx.footing_types.get(entry.type)
        if ftype is None:
            notes.append(
                f"Footing type {entry.type} (footing {entry.id}) is not in the footing schedule: "
                "its size is unknown."
            )
        else:
            segs, dist_span, notes = _panel_segments(
                group, spec, ftype.length_mm, ftype.breadth_mm, ftype.depth_mm, cover, kind
            )
    elif kind == "slab":
        segs, dist_span, notes = _panel_segments(
            group, spec, entry.length_mm, entry.breadth_mm, entry.thickness_mm, cover, kind
        )
    elif kind == "column":
        segs, dist_span, notes = _column_segments(group, spec, entry, cover, ctx)
    elif kind == "beam":
        segs, dist_span, notes = _beam_segments(group, spec, entry, cover)
    else:
        notes.append(
            f"Bar group {group.id}: parametric segments are not supported for {kind} "
            "(give explicit segments)."
        )

    bad = [k for k, v in segs.items() if v <= 0]
    if bad:
        notes.append(
            f"Bar group {group.id}: cover {cover} mm leaves no positive length for "
            f"segment(s) {', '.join(bad)}."
        )
        segs = {}
    span_mm = group.span_mm if group.span_mm is not None else dist_span
    end_mm = group.end_mm if group.end_mm is not None else cover
    return segs, span_mm, end_mm, notes


def _panel_segments(
    group: BarGroup,
    spec: BarFromMember,
    length_mm: int,
    breadth_mm: int,
    thickness_mm: int | None,
    cover: int,
    kind: str,
) -> tuple[dict[str, int], int | None, list[str]]:
    shape = group.shape
    if shape == "chair":
        leg = (
            spec.leg_mm
            if spec.leg_mm is not None
            else (None if thickness_mm is None else thickness_mm - 2 * cover)
        )
        notes: list[str] = []
        if leg is None:
            notes.append(
                f"Bar group {group.id}: {kind} thickness is unknown; set from_member.leg_mm "
                "or member thickness."
            )
        if spec.foot_mm is None or spec.top_mm is None:
            notes.append(f"Bar group {group.id}: a parametric chair bar needs foot_mm and top_mm.")
        if notes or leg is None or spec.foot_mm is None or spec.top_mm is None:
            return {}, None, notes
        return (
            {"a": spec.foot_mm, "b": leg, "c": spec.top_mm, "d": leg, "e": spec.foot_mm},
            None,
            [],
        )

    if shape not in ("straight", "straight_hooked", "l_bar", "u_bar"):
        return (
            {},
            None,
            [
                f"Bar group {group.id}: shape '{shape}' is not generated from a {kind} "
                "(give explicit segments)."
            ],
        )
    if spec.along not in ("length", "breadth"):
        return (
            {},
            None,
            [
                f"Bar group {group.id}: set from_member.along ('length' or 'breadth') for "
                f"{kind} {shape}."
            ],
        )
    assert spec.bearing_mm is not None  # guarded in _segments_from_member
    along_len = length_mm if spec.along == "length" else breadth_mm
    dist_span = breadth_mm if spec.along == "length" else length_mm
    main = along_len + 2 * spec.bearing_mm - 2 * cover
    if shape in ("straight", "straight_hooked"):
        return {"a": main}, dist_span, []
    leg = (
        spec.leg_mm
        if spec.leg_mm is not None
        else (None if thickness_mm is None else thickness_mm - 2 * cover)
    )
    if leg is None:
        return (
            {},
            dist_span,
            [
                f"Bar group {group.id}: {kind} thickness is unknown; set from_member.leg_mm "
                "or member thickness."
            ],
        )
    if shape == "l_bar":
        return {"a": leg, "b": main}, dist_span, []
    return {"a": leg, "b": main, "c": leg}, dist_span, []


def _tie_segments(
    group: BarGroup,
    spec: BarFromMember,
    width_mm: int,
    depth_mm: int,
    cover: int,
    label: str,
) -> tuple[dict[str, int], list[str]]:
    w, d = width_mm - 2 * cover, depth_mm - 2 * cover
    if group.shape == "stirrup":
        return {"a": w, "b": d, "c": w, "d": d}, []
    if spec.along not in ("width", "depth"):
        return (
            {},
            [
                f"Bar group {group.id}: set from_member.along ('width' or 'depth') for a "
                f"{label} link."
            ],
        )
    return {"a": w if spec.along == "width" else d}, []


def _column_segments(
    group: BarGroup, spec: BarFromMember, column: Column, cover: int, ctx: Context
) -> tuple[dict[str, int], int | None, list[str]]:
    ctype = ctx.column_types.get(column.type)
    if ctype is None:
        return (
            {},
            None,
            [
                f"Column type {column.type} (column {column.id}) is not in the column schedule: "
                "its size is unknown."
            ],
        )
    height = column.height_mm or ctx.levels[column.level].storey_height_mm
    shape = group.shape
    if shape in ("straight", "straight_hooked", "l_bar"):
        if height is None:
            return (
                {},
                None,
                [
                    f"Column height unknown: set height_mm on column {column.id} or "
                    f"storey_height_mm on level {column.level}."
                ],
            )
        assert spec.bearing_mm is not None  # guarded in _segments_from_member
        run = height + 2 * spec.bearing_mm
        if shape in ("straight", "straight_hooked"):
            return {"a": run}, None, []
        if spec.leg_mm is None:
            return (
                {},
                None,
                [f"Bar group {group.id}: set from_member.leg_mm for a column l_bar."],
            )
        return {"a": spec.leg_mm, "b": run}, None, []

    if shape == "ring":
        if not ctype.circular:
            return (
                {},
                height,
                [
                    f"Column {column.id} ({ctype.tag}) is rectangular: use shape 'stirrup' "
                    "instead of 'ring'."
                ],
            )
        assert ctype.diameter_mm is not None
        core = ctype.diameter_mm - 2 * cover
        if core <= 0:
            return (
                {},
                height,
                [f"Bar group {group.id}: cover {cover} mm leaves no positive ring diameter."],
            )
        circ = int(round_half_up(Decimal(str(math.pi)) * Decimal(core), 0))
        return {"a": circ}, height, []

    if shape in ("stirrup", "link"):
        if ctype.circular:
            return (
                {},
                height,
                [
                    f"Column {column.id} ({ctype.tag}) is circular: use shape 'ring' instead of "
                    f"'{shape}'."
                ],
            )
        assert ctype.width_mm is not None and ctype.depth_mm is not None
        segs, notes = _tie_segments(group, spec, ctype.width_mm, ctype.depth_mm, cover, "column")
        if group.spacing_mm is not None and group.span_mm is None and height is None:
            notes.append(
                f"Column height unknown: set height_mm on column {column.id} or "
                f"storey_height_mm on level {column.level}."
            )
        return segs, height, notes

    return (
        {},
        None,
        [
            f"Bar group {group.id}: shape '{shape}' is not generated from a column "
            "(give explicit segments)."
        ],
    )


def _beam_segments(
    group: BarGroup, spec: BarFromMember, beam: FrameBeam, cover: int
) -> tuple[dict[str, int], int | None, list[str]]:
    shape = group.shape
    if shape in ("straight", "straight_hooked", "l_bar", "u_bar"):
        assert spec.bearing_mm is not None  # guarded in _segments_from_member
        main = beam.length_mm + 2 * spec.bearing_mm - 2 * cover
        if shape in ("straight", "straight_hooked"):
            return {"a": main}, None, []
        leg = (
            spec.leg_mm
            if spec.leg_mm is not None
            else (None if beam.depth_mm is None else beam.depth_mm - 2 * cover)
        )
        if leg is None:
            return (
                {},
                None,
                [
                    f"Beam size unknown: set depth_mm on beam {beam.id} or "
                    f"from_member.leg_mm on {group.id}."
                ],
            )
        if shape == "l_bar":
            return {"a": leg, "b": main}, None, []
        return {"a": leg, "b": main, "c": leg}, None, []

    if shape in ("stirrup", "link"):
        if beam.width_mm is None or beam.depth_mm is None:
            return (
                {},
                beam.length_mm,
                [f"Beam size unknown: set width_mm and depth_mm on beam {beam.id}."],
            )
        segs, notes = _tie_segments(group, spec, beam.width_mm, beam.depth_mm, cover, "beam")
        return segs, beam.length_mm, notes

    return (
        {},
        None,
        [
            f"Bar group {group.id}: shape '{shape}' is not generated from a beam "
            "(give explicit segments)."
        ],
    )


def _per_member(
    group: BarGroup,
    rules: BbsRules,
    line: BbsLine,
    *,
    span_mm: int | None = None,
    end_mm: int | None = None,
) -> tuple[int | None, str | None]:
    if group.per_member is not None:
        return group.per_member, None
    if group.spacing_mm is None:
        return (
            None,
            f"Bar group {group.id}: give per_member, or spacing_mm with span_mm and end_mm.",
        )
    if span_mm is None or end_mm is None:
        return None, f"Bar group {group.id}: a spacing needs span_mm and end_mm (the end distance)."
    clear = span_mm - 2 * end_mm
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


def _totals(lines: list[BbsLine], rules: BbsRules, level: str | None = None) -> list[DiameterTotal]:
    """Metres, kilograms and tonnes of each diameter of these lines (of one level, or all)."""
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
            dia_mm=dia,
            level=level,
            total_m=metres,
            status=worst_status(ln.status for ln in group),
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
