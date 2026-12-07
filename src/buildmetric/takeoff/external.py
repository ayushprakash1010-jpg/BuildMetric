"""External plaster: the outside faces of walls along each outline (round the building, a
courtyard, a duct), less the openings in them by the rule set's opening bands.

For each external face entry whose finish matches the item: Nos x length x height (the face's
height, else its level's external height), then for each opening in the face, by its area band:
nothing, a share of it (one_face), or all of it with the reveals (jambs, soffit and sill as
laid, their depth a share of the wall thickness). An opening's count is its whole count, on all
the outlines the entry stands for.
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

from buildmetric.model.building import BoqItem, ExternalFace, Level, Opening, OpeningType
from buildmetric.model.enums import Status
from buildmetric.model.results import MeasurementLine
from buildmetric.rules.ruleset import ExternalFinishRules
from buildmetric.takeoff.context import Context
from buildmetric.takeoff.factory import LineFactory, overlap_mm


def external_plaster(item: BoqItem, ctx: Context) -> list[MeasurementLine]:
    rules = ctx.rules.external_plaster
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
                            f"Rule set {ctx.rules.ref} has no external_plaster rules: add them "
                            "(the packaged preset has them) to measure this item."
                        ],
                    )
                )
                continue
            lines.extend(_face_lines(face, level, rules, ctx, factory))
    return lines


def _face_lines(
    face: ExternalFace,
    level: Level,
    rules: ExternalFinishRules,
    ctx: Context,
    factory: LineFactory,
) -> list[MeasurementLine]:
    loc = face.description
    height = face.height_mm or level.external_height_mm
    if height is None:
        return [
            factory.line(
                level=level.id,
                location=loc,
                description=loc,
                nos=face.count,
                length_mm=face.length_mm,
                status=Status.MISSING_INFO,
                sources=[face.id],
                notes=[
                    f"External height unknown: set external_height_mm on level {level.id} or "
                    f"height_mm on external face {face.id}."
                ],
            )
        ]
    lines = [
        factory.line(
            level=level.id,
            location=loc,
            description=loc,
            nos=face.count,
            length_mm=face.length_mm,
            height_mm=height,
            sources=[face.id],
        )
    ]
    skipped: list[str] = []
    for op_id in face.openings:
        op = ctx.openings[op_id]
        lines.extend(_deduction(op, face, level, height, rules, ctx, factory, skipped))
    if skipped:
        lines[0].notes.append("Not deducted: " + "; ".join(skipped))
        lines[0].rule_refs.append("external_plaster.bands")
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
    refs = ["external_plaster.bands"]
    if band.mode == "none":
        skipped.append(f"{otype.label} {otype.area_m2} m2 (opening band: no deduction)")
        return []
    cut = overlap_mm(otype.sill_mm, otype.top_mm, 0, height)
    if cut <= 0:
        skipped.append(f"{otype.label} (above the face's height)")
        return []
    if band.mode == "one_face":
        factor = rules.one_face_factor
        refs.append("external_plaster.one_face_factor")
    else:
        factor = Decimal(1)
    lines = [
        factory.line(
            level=level.id,
            location=loc,
            description=f"Deduction for {otype.label}",
            nos=-(factor * op.count),
            length_mm=otype.width_mm,
            height_mm=cut,
            sources=[op.id, face.id],
            rule_refs=refs,
        )
    ]
    if band.add_jambs:
        lines.append(_reveals(op, otype, face, level, height, cut, rules, ctx, factory, refs))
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
        nos=op.count,
        length_mm=perimeter,
        breadth_mm=depth,
        status=Status.MISSING_INFO if depth is None else Status.CALCULATED,
        sources=[op.id, face.id],
        rule_refs=[
            *refs,
            "external_plaster.reveal_depth_share",
            "external_plaster.sill_surface_kinds",
        ],
        notes=[] if depth else [f"{op.id}: wall thickness unknown for the reveals."],
    )
