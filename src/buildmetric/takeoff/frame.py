"""The frame: columns, beams, slabs and lintels - their concrete and their formwork.

Which member a junction is measured with follows the rule set (``concrete.column_height``,
``concrete.beam_depth``, ``formwork.beam_sides``, ``formwork.ground_beam_soffit``), so each
volume is measured once. Each element gives its lines in its own group (Columns, Beams, Slabs,
Lintels), so one BOQ item can measure several elements through ``also`` and still show each.
What a line cannot be computed from gives a MISSING_INFO line saying what to enter.
"""

from __future__ import annotations

from decimal import Decimal

from buildmetric.model.building import BoqItem, FrameBeam, Opening, Slab, SlabOpening
from buildmetric.model.enums import LineForm, Status
from buildmetric.model.results import MeasurementLine
from buildmetric.takeoff.context import Context
from buildmetric.takeoff.factory import LineFactory
from buildmetric.units import mm2_to_m2

# ------------------------------------------------------------------------------------------
# Columns


def column_concrete(item: BoqItem, ctx: Context) -> list[MeasurementLine]:
    """Nos x b x d x height (circular: Nos x pi x d^2 / 4 x height)."""
    return _columns(item, ctx, formwork=False)


def column_formwork(item: BoqItem, ctx: Context) -> list[MeasurementLine]:
    """Nos x 2(b + d) x height (circular: Nos x pi x d x height), the same height as the
    concrete: no deduction where beams meet the column."""
    return _columns(item, ctx, formwork=True)


def _columns(item: BoqItem, ctx: Context, *, formwork: bool) -> list[MeasurementLine]:
    lines = _column_lines(item, ctx, formwork=formwork)
    # A doubt recorded when the type was read (drawing and schedule disagree): review.
    for line in lines:
        column = next((c for c in ctx.model.columns if c.id in line.sources), None)
        ctype = ctx.column_types.get(column.type) if column else None
        if ctype and ctype.review_note and line.status == Status.CALCULATED:
            line.status = Status.NEEDS_REVIEW
            line.notes.append(ctype.review_note)
    return lines


def _column_lines(item: BoqItem, ctx: Context, *, formwork: bool) -> list[MeasurementLine]:
    factory = LineFactory(item, ctx.line_places)
    rules = ctx.rules.concrete
    lines: list[MeasurementLine] = []
    for level in ctx.model.levels:
        for column in ctx.columns_for(item, level.id):
            ctype = ctx.column_types.get(column.type)
            name = column.label or (
                f"Column ({column.type}) {ctype.size}" if ctype else f"Column ({column.type})"
            )
            notes: list[str] = []
            if rules is None:
                notes.append(_no_rules(ctx, "concrete"))
            if ctype is None:
                notes.append(
                    f"Column type {column.type} (column {column.id}) is not in the column "
                    "schedule: its size is unknown."
                )
            height = column.height_mm or level.storey_height_mm
            if height is None:
                notes.append(
                    f"Column height unknown: set height_mm on column {column.id} or "
                    f"storey_height_mm on level {level.id}."
                )
            elif rules is not None and rules.column_height == "to_slab_soffit":
                if column.slab_thickness_mm is None:
                    notes.append(
                        f"The rule set measures columns to the slab soffit: set "
                        f"slab_thickness_mm on column {column.id}."
                    )
                elif column.slab_thickness_mm >= height:
                    notes.append(f"Column {column.id}: the slab is as thick as the storey.")
                else:
                    height -= column.slab_thickness_mm
            refs = ["concrete.column_height"]
            if notes:
                lines.append(
                    _missing(
                        factory, level.id, name, column.count, [column.id], notes, "Columns", refs
                    )
                )
                continue
            assert ctype is not None
            if ctype.circular:
                form = LineForm.CIRCUMFERENCE if formwork else LineForm.CIRCLE_AREA
                dims = (ctype.diameter_mm, None)
            else:
                form = LineForm.PERIMETER if formwork else LineForm.PRODUCT
                dims = (ctype.width_mm, ctype.depth_mm)
            lines.append(
                factory.line(
                    level=level.id,
                    location=name,
                    description=name,
                    nos=column.count,
                    length_mm=dims[0],
                    breadth_mm=dims[1],
                    height_mm=height,
                    form=form,
                    sources=[column.id],
                    rule_refs=refs,
                    group="Columns",
                )
            )
    return lines


# ------------------------------------------------------------------------------------------
# Beams


def beam_concrete(item: BoqItem, ctx: Context) -> list[MeasurementLine]:
    """Nos x L x b x depth: the overall depth, or below the slab, as the rule set says (for a
    stair landing beam, below the waist by concrete.landing_beam_depth). A beam cast on the
    ground carries no slab: its overall depth."""
    factory = LineFactory(item, ctx.line_places)
    rules = ctx.rules.concrete
    lines: list[MeasurementLine] = []
    for level in ctx.model.levels:
        for beam in _beams(ctx, level.id):
            if beam.on_ground:
                refs: list[str] = []
            elif beam.landing:
                refs = ["concrete.landing_beam_depth"]
            else:
                refs = ["concrete.beam_depth"]
            notes: list[str] = []
            if rules is None:
                notes.append(_no_rules(ctx, "concrete"))
            if beam.width_mm is None or beam.depth_mm is None:
                notes.append(f"Beam size unknown: set width_mm and depth_mm on beam {beam.id}.")
            depth: int | None = None
            if not notes or (rules is not None and beam.depth_mm is not None):
                assert beam.depth_mm is not None
                if rules is not None:
                    if beam.landing:
                        below = rules.landing_beam_depth == "below_waist"
                    else:
                        below = not beam.on_ground and rules.beam_depth == "below_slab"
                    depth = _beam_depth(beam, below)
                    if depth is None:
                        notes.append(_slab_unknown(beam, "concrete"))
            if notes or depth is None:
                lines.append(_beam_missing(factory, beam, notes, refs))
                continue
            assert beam.width_mm is not None
            line = factory.line(
                level=beam.level,
                location=beam.description,
                description=beam.description,
                nos=beam.count,
                length_mm=beam.length_mm,
                breadth_mm=beam.width_mm,
                height_mm=depth,
                sources=[beam.id],
                rule_refs=refs,
                group="Beams",
            )
            if beam.review_note and line.status == Status.CALCULATED:
                line.status = Status.NEEDS_REVIEW
                line.notes.append(beam.review_note)
            lines.append(line)
    return lines


def beam_formwork(item: BoqItem, ctx: Context) -> list[MeasurementLine]:
    """Soffit and two sides, Nos x L x (b + 2 x side): the sides below the slab or their full
    depth, as the rule set says. A beam cast on the ground: its two sides only, Nos x 2 x L x D,
    unless the rule set forms its soffit."""
    factory = LineFactory(item, ctx.line_places)
    rules = ctx.rules.formwork
    lines: list[MeasurementLine] = []
    for level in ctx.model.levels:
        for beam in _beams(ctx, level.id):
            ref = "formwork.ground_beam_soffit" if beam.on_ground else "formwork.beam_sides"
            notes: list[str] = []
            if rules is None:
                notes.append(_no_rules(ctx, "formwork"))
            if beam.width_mm is None or beam.depth_mm is None:
                notes.append(f"Beam size unknown: set width_mm and depth_mm on beam {beam.id}.")
            form = LineForm.U_SECTION
            side: int | None = None
            if rules is not None and beam.depth_mm is not None:
                if beam.on_ground:
                    form = LineForm.U_SECTION if rules.ground_beam_soffit else LineForm.TWO_SIDES
                    side = beam.depth_mm
                else:
                    form = LineForm.U_SECTION
                    side = _beam_depth(beam, rules.beam_sides == "below_slab")
                    if side is None:
                        notes.append(_slab_unknown(beam, "formwork"))
            if notes or side is None:
                lines.append(_beam_missing(factory, beam, notes, [ref]))
                continue
            line = factory.line(
                level=beam.level,
                location=beam.description,
                description=beam.description,
                nos=beam.count,
                length_mm=beam.length_mm,
                breadth_mm=None if form == LineForm.TWO_SIDES else beam.width_mm,
                height_mm=side,
                form=form,
                sources=[beam.id],
                rule_refs=[ref],
                group="Beams",
            )
            if beam.review_note and line.status == Status.CALCULATED:
                line.status = Status.NEEDS_REVIEW
                line.notes.append(beam.review_note)
            lines.append(line)
    return lines


def _beams(ctx: Context, level_id: str) -> list[FrameBeam]:
    return [b for b in ctx.model.frame_beams if b.level == level_id]


def _beam_depth(beam: FrameBeam, below_slab: bool) -> int | None:
    """The beam's depth, less its slab when measured below the slab (None: slab unknown)."""
    if beam.depth_mm is None:
        return None
    if not below_slab:
        return beam.depth_mm
    if beam.slab_thickness_mm is None:
        return None
    return beam.depth_mm - beam.slab_thickness_mm


def _slab_unknown(beam: FrameBeam, what: str) -> str:
    slab = "the waist" if beam.landing else "the slab"
    return (
        f"The rule set measures the beam's {what} below {slab}: set slab_thickness_mm on "
        f"beam {beam.id} (0 if it carries no slab)."
    )


def _beam_missing(
    factory: LineFactory, beam: FrameBeam, notes: list[str], refs: list[str]
) -> MeasurementLine:
    return _missing(
        factory, beam.level, beam.description, beam.count, [beam.id], notes, "Beams", refs
    )


# ------------------------------------------------------------------------------------------
# Slabs


def slab_concrete(item: BoqItem, ctx: Context) -> list[MeasurementLine]:
    """Nos x L x B x thickness, less openings larger than the rule set's threshold."""
    rules = ctx.rules.concrete
    threshold = None if rules is None else rules.min_deductible_opening_m2
    return _slabs(item, ctx, threshold, "concrete", volume=True)


def slab_formwork(item: BoqItem, ctx: Context) -> list[MeasurementLine]:
    """The soffit, Nos x L x B, less openings larger than the rule set's threshold (each)."""
    rules = ctx.rules.formwork
    threshold = None if rules is None else rules.min_deductible_opening_m2
    return _slabs(item, ctx, threshold, "formwork", volume=False)


def _slabs(
    item: BoqItem, ctx: Context, threshold: Decimal | None, section: str, *, volume: bool
) -> list[MeasurementLine]:
    factory = LineFactory(item, ctx.line_places)
    ref = f"{section}.min_deductible_opening_m2"
    lines: list[MeasurementLine] = []
    for level in ctx.model.levels:
        for slab in (s for s in ctx.model.slabs if s.level == level.id):
            refs = [ref] if slab.openings else []
            notes: list[str] = []
            if slab.openings and threshold is None:
                notes.append(_no_rules(ctx, section))
            if volume and slab.thickness_mm is None:
                notes.append(f"Slab thickness unknown: set thickness_mm on slab {slab.id}.")
            if notes:
                lines.append(
                    _missing(
                        factory,
                        level.id,
                        slab.description,
                        slab.count,
                        [slab.id],
                        notes,
                        "Slabs",
                        refs,
                    )
                )
                continue
            kept = [
                o
                for o in slab.openings
                if threshold is not None and mm2_to_m2(o.length_mm, o.breadth_mm) <= threshold
            ]
            slab_notes = [_kept_note(o) for o in kept]
            main = factory.line(
                level=level.id,
                location=slab.description,
                description=slab.description,
                nos=slab.count,
                length_mm=slab.length_mm,
                breadth_mm=slab.breadth_mm,
                height_mm=slab.thickness_mm if volume else None,
                sources=[slab.id],
                rule_refs=refs,
                notes=slab_notes,
                group="Slabs",
            )
            deductions = _slab_deductions(factory, level.id, slab, kept, volume, refs)
            for line in (main, *deductions):
                if slab.review_note and line.status == Status.CALCULATED:
                    line.status = Status.NEEDS_REVIEW
                    line.notes.append(slab.review_note)
                lines.append(line)
    return lines


def _slab_deductions(
    factory: LineFactory,
    level_id: str,
    slab: Slab,
    kept: list[SlabOpening],
    volume: bool,
    refs: list[str],
) -> list[MeasurementLine]:
    return [
        factory.line(
            level=level_id,
            location=slab.description,
            description=f"Deduct {o.description} ({o.length_mm} X {o.breadth_mm})",
            nos=-(o.count * slab.count),
            length_mm=o.length_mm,
            breadth_mm=o.breadth_mm,
            height_mm=slab.thickness_mm if volume else None,
            sources=[slab.id],
            rule_refs=refs,
            group="Slabs",
        )
        for o in slab.openings
        if o not in kept
    ]


def _kept_note(opening: SlabOpening) -> str:
    area = mm2_to_m2(opening.length_mm, opening.breadth_mm)
    return (
        f"{opening.description} ({opening.length_mm} X {opening.breadth_mm}, {area} m2) not "
        "deducted (at or below the rule set's threshold)."
    )


# ------------------------------------------------------------------------------------------
# Lintels


def lintel_concrete(item: BoqItem, ctx: Context) -> list[MeasurementLine]:
    """Over each opening a lintel rule selects: Nos x (width + 2 x bearing) x wall thickness x
    depth."""
    return _lintels(item, ctx, formwork=False)


def lintel_formwork(item: BoqItem, ctx: Context) -> list[MeasurementLine]:
    """The soffit and two sides of each lintel: Nos x L x (wall thickness + 2 x depth)."""
    return _lintels(item, ctx, formwork=True)


def _lintels(item: BoqItem, ctx: Context, *, formwork: bool) -> list[MeasurementLine]:
    factory = LineFactory(item, ctx.line_places)
    lines: list[MeasurementLine] = []
    for level in ctx.model.levels:
        for op in _lintel_openings(item, ctx, level.id):
            rule = ctx.lintel_rule(op)
            assert rule is not None
            otype = ctx.types.get(op.type)
            name = f"Lintel {otype.kind.label} ({op.type})" if otype else f"Lintel ({op.type})"
            notes: list[str] = []
            if otype is None:
                notes.append(
                    f"Opening type {op.type} is not in the schedule: its width is unknown."
                )
            thickness = ctx.wall_thickness(op)
            if thickness is None:
                notes.append(
                    f"Wall thickness unknown: set a host wall or wall_thickness_mm on opening "
                    f"{op.id}."
                )
            if rule.depth_mm is None or rule.bearing_mm is None:
                notes.append(
                    f"Lintel depth or bearing unknown: set depth_mm and bearing_mm on the lintel "
                    f"rule for {op.type}."
                )
            if notes:
                lines.append(
                    _missing(factory, level.id, name, op.count, [op.id], notes, "Lintels", [])
                )
                continue
            assert otype is not None and rule.depth_mm is not None and rule.bearing_mm is not None
            lines.append(
                factory.line(
                    level=level.id,
                    location=name,
                    description=name,
                    nos=op.count,
                    length_mm=otype.width_mm + 2 * rule.bearing_mm,
                    breadth_mm=thickness,
                    height_mm=rule.depth_mm,
                    form=LineForm.U_SECTION if formwork else LineForm.PRODUCT,
                    sources=[op.id],
                    group="Lintels",
                )
            )
    return lines


def _lintel_openings(item: BoqItem, ctx: Context, level_id: str) -> list[Opening]:
    """Openings on a level that a lintel rule selects, and the item too (by opening type)."""
    return [
        op
        for op in ctx.model.openings
        if op.level == level_id
        and ctx.lintel_rule(op) is not None
        and (item.tags is None or op.type in item.tags)
    ]


# ------------------------------------------------------------------------------------------


def _missing(
    factory: LineFactory,
    level_id: str,
    name: str,
    nos: int,
    sources: list[str],
    notes: list[str],
    group: str,
    refs: list[str],
) -> MeasurementLine:
    return factory.line(
        level=level_id,
        location=name,
        description=name,
        nos=nos,
        status=Status.MISSING_INFO,
        sources=sources,
        rule_refs=refs,
        notes=notes,
        group=group,
    )


def _no_rules(ctx: Context, section: str) -> str:
    return (
        f"Rule set {ctx.rules.ref} has no {section} rules: add them (the packaged preset has "
        "them) to measure this item."
    )


__all__ = [
    "beam_concrete",
    "beam_formwork",
    "column_concrete",
    "column_formwork",
    "lintel_concrete",
    "lintel_formwork",
    "slab_concrete",
    "slab_formwork",
]
