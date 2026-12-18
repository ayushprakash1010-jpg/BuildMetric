"""Footings: their excavation, the PCC bed under them, their concrete and its formwork.

Each footing entry (``count`` footings of one type) gives its lines in the group "Footings",
described "Footing (F1)" unless the entry has a label, so entries of one type become one line
with Nos. With ``excavation.lift_stage_mm`` set, the excavation of each footing is one line per
depth stage instead, in the groups "Footings, lift 1", "Footings, lift 2", ... What a line
cannot be computed from (a type not in the schedule, an unknown depth or PCC bed, a rule set
without the rules) gives a MISSING_INFO line saying what to enter.
"""

from __future__ import annotations

import math
from decimal import Decimal

from buildmetric.model.building import BoqItem, Footing, FootingType
from buildmetric.model.enums import LineForm, Status
from buildmetric.model.results import MeasurementLine
from buildmetric.takeoff.context import Context
from buildmetric.takeoff.factory import LineFactory

GROUP = "Footings"


def excavation(item: BoqItem, ctx: Context) -> list[MeasurementLine]:
    """Nos x (L + 2 x side) x (B + 2 x side) x depth, where side is the working space, beyond
    the PCC bed's projection when the rule set measures it from the bed."""
    factory = LineFactory(item, ctx.line_places)
    rules = ctx.rules.excavation
    refs = ["excavation.working_space_mm", "excavation.working_space_from"]
    lines: list[MeasurementLine] = []
    for level in ctx.model.levels:
        for footing in ctx.footings_for(item, level.id):
            ftype = ctx.footing_types.get(footing.type)
            notes: list[str] = []
            if rules is None:
                notes.append(_no_rules(ctx, "excavation"))
            if ftype is None:
                notes.append(_not_scheduled(footing))
            if footing.excavation_depth_mm is None:
                notes.append(
                    f"Excavation depth unknown: set excavation_depth_mm on footing {footing.id}."
                )
            beyond = 0
            if rules is not None and ftype is not None and rules.working_space_from == "pcc":
                bed = _bed(ftype)
                if bed is None:
                    notes.append(
                        _bed_unknown(ftype) + " The working space is measured beyond the bed."
                    )
                else:
                    beyond = bed[1]
            if notes:
                lines.append(_missing(factory, level.id, footing, notes, refs=refs))
                continue
            assert rules is not None and ftype is not None
            assert footing.excavation_depth_mm is not None
            side = beyond + rules.working_space_mm
            depth = footing.excavation_depth_mm
            stage = rules.lift_stage_mm
            for n, (top, height) in enumerate(lifts(depth, stage), start=1):
                lifted = stage is not None
                lines.append(
                    factory.line(
                        level=level.id,
                        location=footing.description,
                        description=(
                            f"{footing.description}, lift {n} ({_m(top)} to {_m(top + height)} m)"
                            if lifted
                            else footing.description
                        ),
                        nos=footing.count,
                        length_mm=ftype.length_mm + 2 * side,
                        breadth_mm=ftype.breadth_mm + 2 * side,
                        height_mm=height,
                        sources=[footing.id],
                        rule_refs=[*refs, "excavation.lift_stage_mm"] if lifted else refs,
                        group=lift_group(n) if lifted else GROUP,
                    )
                )
    return _with_doubts(lines, ctx)


def lift_group(n: int) -> str:
    """The group of a footing excavation's lines in lift ``n`` (1: from the ground down)."""
    return f"{GROUP}, lift {n}"


def lifts(depth_mm: int, stage_mm: int | None) -> list[tuple[int, int]]:
    """(top, height) in mm of each depth stage of an excavation ``depth_mm`` deep, from the
    ground down: whole stages of ``stage_mm``, the last the rest, so the heights add up to the
    depth exactly (3400 by 1500: 1500, 1500, 400). None: one stage, the whole depth."""
    if stage_mm is None:
        return [(0, depth_mm)]
    out: list[tuple[int, int]] = []
    top = 0
    while top < depth_mm:
        height = min(stage_mm, depth_mm - top)
        out.append((top, height))
        top += height
    return out


def _m(mm: int) -> str:
    """mm as metres for a description: 1500 -> 1.5, 3000 -> 3, 0 -> 0."""
    return format((Decimal(mm) / 1000).normalize(), "f")


def footing_pcc(item: BoqItem, ctx: Context) -> list[MeasurementLine]:
    """The PCC bed: Nos x (L + 2p) x (B + 2p) x t, p its projection beyond the footing. A type
    whose bed is 0 thick has none."""
    factory = LineFactory(item, ctx.line_places)
    lines: list[MeasurementLine] = []
    for level in ctx.model.levels:
        for footing in ctx.footings_for(item, level.id):
            ftype = ctx.footing_types.get(footing.type)
            if ftype is None:
                lines.append(_missing(factory, level.id, footing, [_not_scheduled(footing)]))
                continue
            if ftype.pcc_thickness_mm == 0:
                continue  # no bed
            bed = _bed(ftype)
            if bed is None:
                lines.append(_missing(factory, level.id, footing, [_bed_unknown(ftype)]))
                continue
            thickness, projection = bed
            lines.append(
                factory.line(
                    level=level.id,
                    location=footing.description,
                    description=footing.description,
                    nos=footing.count,
                    length_mm=ftype.length_mm + 2 * projection,
                    breadth_mm=ftype.breadth_mm + 2 * projection,
                    height_mm=thickness,
                    sources=[footing.id],
                    group=GROUP,
                )
            )
    return _with_doubts(lines, ctx)


def footing_concrete(item: BoqItem, ctx: Context) -> list[MeasurementLine]:
    """The pad (Nos x L x B x depth), its sloped top as a frustum, and the pedestal on it."""
    factory = LineFactory(item, ctx.line_places)
    lines: list[MeasurementLine] = []
    for level in ctx.model.levels:
        for footing in ctx.footings_for(item, level.id):
            ftype = ctx.footing_types.get(footing.type)
            if ftype is None:
                lines.append(_missing(factory, level.id, footing, [_not_scheduled(footing)]))
                continue
            name = footing.description
            parts = ftype.sloped or ftype.has_pedestal
            pieces: list[tuple[str, int, int, int, LineForm, tuple[int, int] | None]] = [
                ("pad", ftype.length_mm, ftype.breadth_mm, ftype.depth_mm, LineForm.PRODUCT, None)
            ]
            if ftype.sloped:
                assert ftype.slope_height_mm and ftype.top_length_mm and ftype.top_breadth_mm
                pieces.append(
                    (
                        "slope",
                        ftype.length_mm,
                        ftype.breadth_mm,
                        ftype.slope_height_mm,
                        LineForm.FRUSTUM,
                        (ftype.top_length_mm, ftype.top_breadth_mm),
                    )
                )
            if ftype.has_pedestal:
                assert ftype.pedestal_length_mm and ftype.pedestal_breadth_mm
                assert ftype.pedestal_height_mm
                pieces.append(
                    (
                        "pedestal",
                        ftype.pedestal_length_mm,
                        ftype.pedestal_breadth_mm,
                        ftype.pedestal_height_mm,
                        LineForm.PRODUCT,
                        None,
                    )
                )
            for suffix, length, breadth, height, form, top in pieces:
                lines.append(
                    factory.line(
                        level=level.id,
                        location=name,
                        description=f"{name} {suffix}" if parts else name,
                        nos=footing.count,
                        length_mm=length,
                        breadth_mm=breadth,
                        height_mm=height,
                        form=form,
                        top_mm=top,
                        sources=[footing.id],
                        group=GROUP,
                    )
                )
    return _with_doubts(lines, ctx)


def footing_formwork(item: BoqItem, ctx: Context) -> list[MeasurementLine]:
    """The sides of the pad and of the pedestal, Nos x 2(L + B) x height, and of the PCC bed
    where the rule set forms them. A sloped top is not formed up to the rule set's inclination;
    a steeper one gives a MISSING_INFO line (its top faces are not computed)."""
    factory = LineFactory(item, ctx.line_places)
    rules = ctx.rules.formwork
    lines: list[MeasurementLine] = []
    for level in ctx.model.levels:
        for footing in ctx.footings_for(item, level.id):
            ftype = ctx.footing_types.get(footing.type)
            notes = [_no_rules(ctx, "formwork")] if rules is None else []
            if ftype is None:
                notes.append(_not_scheduled(footing))
            if notes:
                lines.append(_missing(factory, level.id, footing, notes))
                continue
            assert rules is not None and ftype is not None
            name = footing.description
            parts = ftype.sloped or ftype.has_pedestal
            pad_refs: list[str] = []
            pad_notes: list[str] = []
            steep = False
            if ftype.sloped:
                angle = _slope_degrees(ftype)
                pad_refs.append("formwork.max_unformed_slope_deg")
                steep = angle > rules.max_unformed_slope_deg
                if not steep:
                    pad_notes.append(f"Sloped top ({angle:.1f} degrees) not formed.")
            lines.append(
                factory.line(
                    level=level.id,
                    location=name,
                    description=f"{name} pad" if parts else name,
                    nos=footing.count,
                    length_mm=ftype.length_mm,
                    breadth_mm=ftype.breadth_mm,
                    height_mm=ftype.depth_mm,
                    form=LineForm.PERIMETER,
                    sources=[footing.id],
                    rule_refs=pad_refs,
                    notes=pad_notes,
                    group=GROUP,
                )
            )
            if steep:
                lines.append(
                    _missing(
                        factory,
                        level.id,
                        footing,
                        [
                            f"The sloped top of footing type {ftype.tag} is steeper "
                            f"({_slope_degrees(ftype):.1f} degrees) than the rule set leaves "
                            "unformed: its top faces need formwork. Add them as an extra line."
                        ],
                        description=f"{name} slope",
                        refs=["formwork.max_unformed_slope_deg"],
                    )
                )
            if ftype.has_pedestal:
                lines.append(
                    factory.line(
                        level=level.id,
                        location=name,
                        description=f"{name} pedestal",
                        nos=footing.count,
                        length_mm=ftype.pedestal_length_mm,
                        breadth_mm=ftype.pedestal_breadth_mm,
                        height_mm=ftype.pedestal_height_mm,
                        form=LineForm.PERIMETER,
                        sources=[footing.id],
                        group=GROUP,
                    )
                )
            if not rules.pcc_bed_sides or ftype.pcc_thickness_mm == 0:
                continue
            bed = _bed(ftype)
            refs = ["formwork.pcc_bed_sides"]
            if bed is None:
                lines.append(
                    _missing(
                        factory,
                        level.id,
                        footing,
                        [_bed_unknown(ftype)],
                        description=f"{name} PCC bed",
                        refs=refs,
                    )
                )
                continue
            thickness, projection = bed
            lines.append(
                factory.line(
                    level=level.id,
                    location=name,
                    description=f"{name} PCC bed",
                    nos=footing.count,
                    length_mm=ftype.length_mm + 2 * projection,
                    breadth_mm=ftype.breadth_mm + 2 * projection,
                    height_mm=thickness,
                    form=LineForm.PERIMETER,
                    sources=[footing.id],
                    rule_refs=refs,
                    group=GROUP,
                )
            )
    return _with_doubts(lines, ctx)


def _with_doubts(lines: list[MeasurementLine], ctx: Context) -> list[MeasurementLine]:
    """Lines of footings whose type carries a doubt recorded when it was read (the drawing and
    the schedule disagree) need review, with that note."""
    types = {f.id: ctx.footing_types.get(f.type) for f in ctx.model.footings}
    for line in lines:
        doubts = {t.review_note for s in line.sources if (t := types.get(s)) and t.review_note}
        if doubts and line.status == Status.CALCULATED:
            line.status = Status.NEEDS_REVIEW
            line.notes += sorted(doubts)
    return lines


def _bed(ftype: FootingType) -> tuple[int, int] | None:
    """(thickness, projection) of the PCC bed, (0, 0) for no bed, None when not known."""
    if ftype.pcc_thickness_mm == 0:
        return 0, 0
    if ftype.pcc_thickness_mm is None or ftype.pcc_projection_mm is None:
        return None
    return ftype.pcc_thickness_mm, ftype.pcc_projection_mm


def _slope_degrees(ftype: FootingType) -> float:
    """Inclination of the steeper side of a sloped top, from the horizontal. Used only to
    choose whether the top is formed: no quantity is computed from it."""
    assert ftype.slope_height_mm is not None
    assert ftype.top_length_mm is not None and ftype.top_breadth_mm is not None
    run = min(ftype.length_mm - ftype.top_length_mm, ftype.breadth_mm - ftype.top_breadth_mm) / 2
    return math.degrees(math.atan2(ftype.slope_height_mm, run))


def _missing(
    factory: LineFactory,
    level_id: str,
    footing: Footing,
    notes: list[str],
    *,
    description: str | None = None,
    refs: list[str] | None = None,
) -> MeasurementLine:
    return factory.line(
        level=level_id,
        location=footing.description,
        description=description or footing.description,
        nos=footing.count,
        status=Status.MISSING_INFO,
        sources=[footing.id],
        rule_refs=refs or [],
        notes=notes,
        group=GROUP,
    )


def _not_scheduled(footing: Footing) -> str:
    return (
        f"Footing type {footing.type} (footing {footing.id}) is not in the footing schedule: "
        "its size is unknown."
    )


def _bed_unknown(ftype: FootingType) -> str:
    return (
        f"PCC bed of footing type {ftype.tag} unknown: set pcc_thickness_mm (0: no bed) and "
        "pcc_projection_mm (0: flush with the footing)."
    )


def _no_rules(ctx: Context, section: str) -> str:
    return (
        f"Rule set {ctx.rules.ref} has no {section} rules: add them (the packaged preset has "
        "them) to measure this item."
    )
