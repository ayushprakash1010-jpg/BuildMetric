"""External wall finishes: external plaster and external painting on outside wall faces.

For each external face outline whose ``finish`` (external_plaster) or ``paint_finish``
(external_paint) matches the item:
- uniform rectangular height (the face's height, else its level's external height), OR
- horizontal height ``steps`` along the outline,
- plus optional triangular ``gables`` (``0.5 x base x height``) above eaves (or standalone when
  ``gable_only`` is true),
less the openings in the face (or in individual steps), according to the rule set's opening bands,
reveals, and (for painting) ``surface_factor``.
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

from buildmetric.model.building import (
    BoqItem,
    ExternalFace,
    ExternalStep,
    Level,
    Opening,
    OpeningType,
)
from buildmetric.model.enums import Status
from buildmetric.model.results import MeasurementLine
from buildmetric.rules.ruleset import ExternalFinishRules, ExternalPaintRules
from buildmetric.takeoff.context import Context
from buildmetric.takeoff.factory import LineFactory, overlap_mm


def external_plaster(item: BoqItem, ctx: Context) -> list[MeasurementLine]:
    return _external_finish(
        item,
        ctx,
        ctx.rules.external_plaster,
        calc_ref="external_plaster",
        surface_factor=Decimal(1),
    )


def external_paint(item: BoqItem, ctx: Context) -> list[MeasurementLine]:
    rules: ExternalPaintRules | None = ctx.rules.external_paint
    sf = rules.surface_factor if rules is not None else Decimal(1)
    return _external_finish(
        item,
        ctx,
        rules,
        calc_ref="external_paint",
        surface_factor=sf,
    )


def _external_finish(
    item: BoqItem,
    ctx: Context,
    rules: ExternalFinishRules | None,
    *,
    calc_ref: str,
    surface_factor: Decimal,
) -> list[MeasurementLine]:
    factory = LineFactory(item, ctx.line_places)
    lines: list[MeasurementLine] = []
    for level in ctx.model.levels:
        for face in ctx.faces_for(item, level.id):
            if rules is None:
                lines.append(
                    factory.line(
                        level=level.id,
                        location=face.description,
                        description=face.description,
                        nos=face.count,
                        status=Status.MISSING_INFO,
                        sources=[face.id],
                        notes=[
                            f"Rule set {ctx.rules.ref} has no {calc_ref} rules: add them "
                            "(the packaged preset has them) to measure this item."
                        ],
                    )
                )
                continue
            lines.extend(_face_lines(face, level, rules, ctx, factory, calc_ref, surface_factor))
    return lines


def _sf_refs(base: list[str], calc_ref: str) -> list[str]:
    if calc_ref == "external_paint":
        return [*base, f"{calc_ref}.surface_factor"]
    return base


def _body_lines(
    face: ExternalFace,
    level: Level,
    factory: LineFactory,
    calc_ref: str,
    surface_factor: Decimal,
) -> tuple[list[MeasurementLine], int | None, int | None, list[tuple[ExternalStep, int]]]:
    """Builds the main wall, step, and gable lines; returns
    ``(lines, cut_height_mm, min_step_height_mm, step_openings_targets)``."""
    loc = face.description
    refs = _sf_refs([], calc_ref)
    lines: list[MeasurementLine] = []
    step_targets: list[tuple[ExternalStep, int]] = []

    if face.steps:
        step_sum = sum(step.length_mm * step.count for step in face.steps)
        mismatch_note = (
            f"Step lengths sum to {step_sum} mm, differing from face length {face.length_mm} mm."
            if step_sum != face.length_mm
            else None
        )
        for step in face.steps:
            notes = [mismatch_note] if mismatch_note else []
            lines.append(
                factory.line(
                    level=level.id,
                    location=loc,
                    description=f"{loc} ({step.description})",
                    nos=Decimal(face.count * step.count) * surface_factor,
                    length_mm=step.length_mm,
                    height_mm=step.height_mm,
                    status=Status.NEEDS_REVIEW if mismatch_note else Status.CALCULATED,
                    sources=[face.id],
                    rule_refs=refs,
                    notes=notes,
                )
            )
            step_targets.append((step, step.height_mm))
        cut_height = max(s.height_mm for s in face.steps)
        min_height = min(s.height_mm for s in face.steps)
    elif face.gable_only:
        cut_height = max(g.height_mm for g in face.gables)
        min_height = None
    else:
        height = face.height_mm or level.external_height_mm
        if height is None:
            return (
                [
                    factory.line(
                        level=level.id,
                        location=loc,
                        description=loc,
                        nos=face.count,
                        length_mm=face.length_mm,
                        status=Status.MISSING_INFO,
                        sources=[face.id],
                        notes=[
                            f"External height unknown: set external_height_mm on level {level.id}"
                            f" or height_mm on external face {face.id}."
                        ],
                    )
                ],
                None,
                None,
                [],
            )
        lines.append(
            factory.line(
                level=level.id,
                location=loc,
                description=loc,
                nos=Decimal(face.count) * surface_factor,
                length_mm=face.length_mm,
                height_mm=height,
                sources=[face.id],
                rule_refs=refs,
            )
        )
        cut_height = height
        min_height = height

    for gable in face.gables:
        lines.append(
            factory.line(
                level=level.id,
                location=loc,
                description=f"{loc} - {gable.description} (gable: 0.5 x base x height)",
                nos=Decimal("0.5") * face.count * gable.count * surface_factor,
                length_mm=gable.base_mm,
                height_mm=gable.height_mm,
                sources=[face.id],
                rule_refs=refs,
            )
        )

    return lines, cut_height, min_height, step_targets


def _face_lines(
    face: ExternalFace,
    level: Level,
    rules: ExternalFinishRules,
    ctx: Context,
    factory: LineFactory,
    calc_ref: str,
    surface_factor: Decimal,
) -> list[MeasurementLine]:
    lines, cut_height, min_height, step_targets = _body_lines(
        face, level, factory, calc_ref, surface_factor
    )
    if cut_height is None:
        return lines

    skipped: list[str] = []
    for step, step_h in step_targets:
        for op_id in step.openings:
            op = ctx.openings[op_id]
            lines.extend(
                _deduction(
                    op,
                    face,
                    level,
                    step_h,
                    rules,
                    ctx,
                    factory,
                    skipped,
                    calc_ref=calc_ref,
                    surface_factor=surface_factor,
                )
            )

    for op_id in face.openings:
        op = ctx.openings[op_id]
        review_note: str | None = None
        if face.gable_only:
            review_note = (
                "Opening deducted from a gable_only face: check overlap with triangular slope."
            )
        elif face.steps and min_height is not None and min_height < cut_height:
            otype = ctx.types.get(op.type)
            if otype is not None and otype.top_mm > min_height:
                review_note = (
                    f"Stepped wall varies between {min_height} and {cut_height} mm; opening cut "
                    f"against {cut_height} mm (assign to a specific step's openings if shorter)."
                )
        lines.extend(
            _deduction(
                op,
                face,
                level,
                cut_height,
                rules,
                ctx,
                factory,
                skipped,
                calc_ref=calc_ref,
                surface_factor=surface_factor,
                review_note=review_note,
            )
        )
    if skipped and lines:
        lines[0].notes.append("Not deducted: " + "; ".join(skipped))
        band_ref = f"{calc_ref}.bands"
        if band_ref not in lines[0].rule_refs:
            lines[0].rule_refs.append(band_ref)
    return lines


def _deduction(
    op: Opening,
    face: ExternalFace,
    level: Level,
    height: int,
    rules: ExternalFinishRules,
    ctx: Context,
    factory: LineFactory,
    skipped: list[str],
    *,
    calc_ref: str,
    surface_factor: Decimal,
    review_note: str | None = None,
) -> list[MeasurementLine]:
    loc = face.description
    otype = ctx.types.get(op.type)
    if otype is None:
        return [
            factory.line(
                level=level.id,
                location=loc,
                description=f"Deduction for opening ({op.type})",
                nos=-op.count,
                status=Status.MISSING_INFO,
                sources=[op.id, face.id],
                notes=[f"Opening type {op.type} is not in the door/window schedule; size unknown."],
            )
        ]
    band = rules.band_for(otype.area_m2)
    refs = [f"{calc_ref}.bands"]
    if band.mode == "none":
        skipped.append(f"{otype.label} {otype.area_m2} m2 (opening band: no deduction)")
        return []
    cut = overlap_mm(otype.sill_mm, otype.top_mm, 0, height)
    if cut <= 0:
        skipped.append(f"{otype.label} (above the face's height)")
        return []
    if band.mode == "one_face":
        factor = rules.one_face_factor
        refs.append(f"{calc_ref}.one_face_factor")
    else:
        factor = Decimal(1)
    status = Status.NEEDS_REVIEW if review_note else Status.CALCULATED
    notes = [review_note] if review_note else []
    lines = [
        factory.line(
            level=level.id,
            location=loc,
            description=f"Deduction for {otype.label}",
            nos=-(factor * op.count * surface_factor),
            length_mm=otype.width_mm,
            height_mm=cut,
            status=status,
            sources=[op.id, face.id],
            rule_refs=_sf_refs(refs, calc_ref),
            notes=notes,
        )
    ]
    if band.add_jambs:
        lines.append(
            _reveals(
                op,
                otype,
                face,
                level,
                height,
                cut,
                rules,
                ctx,
                factory,
                refs,
                calc_ref=calc_ref,
                surface_factor=surface_factor,
            )
        )
    return lines


def _reveals(
    op: Opening,
    otype: OpeningType,
    face: ExternalFace,
    level: Level,
    height: int,
    cut: int,
    rules: ExternalFinishRules,
    ctx: Context,
    factory: LineFactory,
    refs: list[str],
    *,
    calc_ref: str,
    surface_factor: Decimal,
) -> MeasurementLine:
    """Jambs, soffit and sill of a large opening on the outside: Nos x perimeter x depth, the
    depth a share of the wall thickness."""
    perimeter = 2 * cut
    if otype.top_mm <= height:
        perimeter += otype.width_mm  # soffit
    if otype.kind in rules.sill_surface_kinds and otype.sill_mm > 0:
        perimeter += otype.width_mm  # sill
    thickness = ctx.wall_thickness(op)
    depth = None
    if thickness is not None:  # whole mm, halves up: 115 x 0.5 = 57.5 -> 58
        share = Decimal(thickness) * rules.reveal_depth_share
        depth = int(share.to_integral_value(rounding=ROUND_HALF_UP))
    return factory.line(
        level=level.id,
        location=face.description,
        description=f"Add reveals (jambs, soffit & sill) for {otype.label}",
        nos=Decimal(op.count) * surface_factor,
        length_mm=perimeter,
        breadth_mm=depth,
        status=Status.MISSING_INFO if depth is None else Status.CALCULATED,
        sources=[op.id, face.id],
        rule_refs=_sf_refs(
            [
                *refs,
                f"{calc_ref}.reveal_depth_share",
                f"{calc_ref}.sill_surface_kinds",
            ],
            calc_ref,
        ),
        notes=[] if depth else [f"{op.id}: wall thickness unknown for the reveals."],
    )
