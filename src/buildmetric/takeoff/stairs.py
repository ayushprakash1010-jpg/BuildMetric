"""Staircases (waist slabs, steps, landings), formed edges in running metres, and the extra for
formwork propped higher than usual.

A flight's inclined length is given, or computed exactly from its going and rise (the workbook
writes it as =SQRT(run^2+rise^2)). A step is width x tread x riser / 2. Landing beams are frame
beams with ``landing`` (see takeoff/frame.py). What a line cannot be computed from gives a
MISSING_INFO line saying what to enter; thresholds come from the rule set.
"""

from __future__ import annotations

from buildmetric.model.building import BoqItem, Slab, Staircase, StairFlight
from buildmetric.model.enums import Status
from buildmetric.model.results import MeasurementLine
from buildmetric.takeoff.context import Context
from buildmetric.takeoff.factory import LineFactory

GROUP = "Staircases"


def stair_concrete(item: BoqItem, ctx: Context) -> list[MeasurementLine]:
    """Flights: Nos x inclined length x width x waist; steps: Nos x width x tread x riser / 2;
    landings: Nos x L x B x thickness."""
    factory = LineFactory(item, ctx.line_places)
    lines: list[MeasurementLine] = []
    for stair in _stairs(ctx):
        for flight in stair.flights:
            nos = stair.count * flight.count
            notes = _length_notes(stair, flight)
            if stair.waist_mm is None:
                notes.append(f"Waist unknown: set waist_mm on staircase {stair.id}.")
            if notes:
                lines.append(_missing(factory, stair, flight.description, nos, notes))
            else:
                lines.append(
                    _flight_line(
                        factory, stair, flight, nos, breadth=flight.width_mm, height=stair.waist_mm
                    )
                )
            if flight.steps:
                lines.append(_steps(factory, stair, flight))
        for landing in stair.landings:
            nos = stair.count * landing.count
            thickness = landing.thickness_mm or stair.waist_mm
            if thickness is None:
                notes = [
                    f"Landing thickness unknown: set thickness_mm on it or waist_mm on "
                    f"staircase {stair.id}."
                ]
                lines.append(_missing(factory, stair, landing.description, nos, notes))
                continue
            lines.append(
                factory.line(
                    level=stair.level,
                    location=stair.description,
                    description=landing.description,
                    nos=nos,
                    length_mm=landing.length_mm,
                    breadth_mm=landing.breadth_mm,
                    height_mm=thickness,
                    sources=[stair.id],
                    group=GROUP,
                )
            )
    return lines


def stair_formwork(item: BoqItem, ctx: Context) -> list[MeasurementLine]:
    """The soffits of the flights, Nos x inclined length x width (landings are measured with
    flat soffits, by landing_formwork; edges by edge_formwork)."""
    factory = LineFactory(item, ctx.line_places)
    lines: list[MeasurementLine] = []
    for stair in _stairs(ctx):
        for flight in stair.flights:
            nos = stair.count * flight.count
            notes = _length_notes(stair, flight)
            if notes:
                lines.append(_missing(factory, stair, flight.description, nos, notes))
                continue
            lines.append(_flight_line(factory, stair, flight, nos, breadth=flight.width_mm))
    return lines


def landing_formwork(item: BoqItem, ctx: Context) -> list[MeasurementLine]:
    """The soffits of the landings, Nos x L x B (none for a landing cast on the ground)."""
    factory = LineFactory(item, ctx.line_places)
    return [
        factory.line(
            level=stair.level,
            location=stair.description,
            description=landing.description,
            nos=stair.count * landing.count,
            length_mm=landing.length_mm,
            breadth_mm=landing.breadth_mm,
            sources=[stair.id],
            group=GROUP,
        )
        for stair in _stairs(ctx)
        for landing in stair.landings
        if not landing.on_ground
    ]


def edge_formwork(item: BoqItem, ctx: Context) -> list[MeasurementLine]:
    """Formed edges up to the rule set's thickness, in running metres: the open sides of
    flights (along their inclined length), their risers (Nos x width), landings' and slabs'
    free edges. A thicker edge is formwork by area: its line says MISSING_INFO."""
    factory = LineFactory(item, ctx.line_places)
    lines: list[MeasurementLine] = []
    for stair in _stairs(ctx):
        for flight in stair.flights:
            nos = stair.count * flight.count
            if flight.side_edges:
                missing = _length_notes(stair, flight)
                lines.append(
                    _edge(
                        ctx,
                        factory,
                        stair,
                        f"{flight.description} sides",
                        nos * flight.side_edges,
                        stair.waist_mm,
                        length_mm=flight.inclined_length_mm,
                        slant_mm=_slant(flight),
                        missing=missing,
                    )
                )
            risers = flight.steps if flight.risers is None else flight.risers
            if risers:
                lines.append(
                    _edge(
                        ctx,
                        factory,
                        stair,
                        f"{flight.description} risers",
                        nos * risers,
                        flight.riser_mm,
                        length_mm=flight.width_mm,
                    )
                )
        for landing in stair.landings:
            if landing.edge_mm:
                lines.append(
                    _edge(
                        ctx,
                        factory,
                        stair,
                        f"{landing.description} edge",
                        stair.count * landing.count,
                        landing.thickness_mm or stair.waist_mm,
                        length_mm=landing.edge_mm,
                    )
                )
    for slab in ctx.model.slabs:
        if slab.edge_mm:
            lines.append(
                _edge(
                    ctx,
                    factory,
                    slab,
                    f"{slab.description} edge",
                    slab.count,
                    slab.thickness_mm,
                    length_mm=slab.edge_mm,
                )
            )
    return lines


def extra_height_formwork(item: BoqItem, ctx: Context) -> list[MeasurementLine]:
    """The plan area of formwork propped higher than the rule set's height, once for each stage
    (or part of one) above it: Nos x stages x L x B."""
    factory = LineFactory(item, ctx.line_places)
    rules = ctx.rules.formwork
    refs = ["formwork.extra_height_above_mm", "formwork.extra_height_stage_mm"]
    lines: list[MeasurementLine] = []
    for area in ctx.model.extra_height_areas:
        notes: list[str] = []
        if rules is None:
            notes.append(_no_rules(ctx))
        if area.prop_height_mm is None:
            notes.append(f"Prop height unknown: set prop_height_mm on {area.id}.")
        if notes:
            lines.append(
                factory.line(
                    level=area.level,
                    location=area.description,
                    description=area.description,
                    nos=area.count,
                    status=Status.MISSING_INFO,
                    sources=[area.id],
                    rule_refs=refs,
                    notes=notes,
                )
            )
            continue
        assert rules is not None and area.prop_height_mm is not None
        above = area.prop_height_mm - rules.extra_height_above_mm
        if above <= 0:
            continue  # not higher than usual: nothing extra (the checks say so)
        stages = -(-above // rules.extra_height_stage_mm)  # every stage or part of one
        lines.append(
            factory.line(
                level=area.level,
                location=area.description,
                description=area.description,
                nos=area.count * stages,
                length_mm=area.length_mm,
                breadth_mm=area.breadth_mm,
                sources=[area.id],
                rule_refs=refs,
                notes=[
                    f"Propped {area.prop_height_mm} mm: {stages} stage(s) of "
                    f"{rules.extra_height_stage_mm} mm over {rules.extra_height_above_mm} mm."
                ],
            )
        )
    return lines


# ------------------------------------------------------------------------------------------


def _edge(
    ctx: Context,
    factory: LineFactory,
    owner: Staircase | Slab,
    name: str,
    nos: int,
    thickness: int | None,
    *,
    length_mm: int | None = None,
    slant_mm: tuple[int, int] | None = None,
    missing: list[str] | None = None,
) -> MeasurementLine:
    """One formed edge, in running metres, if no thicker than the rule set measures so."""
    rules = ctx.rules.formwork
    group = GROUP if isinstance(owner, Staircase) else "Slabs"
    notes = list(missing or [])
    if rules is None:
        notes.append(_no_rules(ctx))
    elif thickness is None:
        notes.append(f"Thickness of the edge unknown (set it on {owner.id}).")
    elif thickness > rules.edge_rmt_max_mm:
        notes.append(
            f"The edge is {thickness} mm thick, more than the {rules.edge_rmt_max_mm} mm "
            "measured in running metres: measure it as formwork by area (an extra line)."
        )
    common = {
        "level": owner.level,
        "location": owner.description,
        "description": name,
        "nos": nos,
        "sources": [owner.id],
        "rule_refs": ["formwork.edge_rmt_max_mm"],
        "group": group,
    }
    if notes:
        return factory.line(**common, status=Status.MISSING_INFO, notes=notes)
    return factory.line(**common, length_mm=length_mm, slant_mm=slant_mm)


def _stairs(ctx: Context) -> list[Staircase]:
    order = ctx.level_order
    return sorted(ctx.model.staircases, key=lambda s: order[s.level])


def _slant(flight: StairFlight) -> tuple[int, int] | None:
    if flight.going_mm is None or flight.rise_mm is None:
        return None
    return flight.going_mm, flight.rise_mm


def _length_notes(stair: Staircase, flight: StairFlight) -> list[str]:
    if flight.inclined_length_mm is None and _slant(flight) is None:
        return [
            f"Length of {flight.description} unknown: set inclined_length_mm, or going_mm and "
            f"rise_mm, on it (staircase {stair.id})."
        ]
    return []


def _flight_line(
    factory: LineFactory,
    stair: Staircase,
    flight: StairFlight,
    nos: int,
    *,
    breadth: int,
    height: int | None = None,
) -> MeasurementLine:
    return factory.line(
        level=stair.level,
        location=stair.description,
        description=flight.description,
        nos=nos,
        length_mm=flight.inclined_length_mm,
        slant_mm=_slant(flight),
        breadth_mm=breadth,
        height_mm=height,
        sources=[stair.id],
        group=GROUP,
    )


def _steps(factory: LineFactory, stair: Staircase, flight: StairFlight) -> MeasurementLine:
    nos = stair.count * flight.count * flight.steps
    name = f"{flight.description} steps"
    if flight.tread_mm is None or flight.riser_mm is None:
        notes = [f"Step size unknown: set tread_mm and riser_mm on {flight.description}."]
        return _missing(factory, stair, name, nos, notes)
    return factory.line(
        level=stair.level,
        location=stair.description,
        description=name,
        nos=nos,
        length_mm=flight.width_mm,
        breadth_mm=flight.tread_mm,
        height_mm=flight.riser_mm,
        half_height=True,
        sources=[stair.id],
        group=GROUP,
    )


def _missing(
    factory: LineFactory, stair: Staircase, name: str, nos: int, notes: list[str]
) -> MeasurementLine:
    return factory.line(
        level=stair.level,
        location=stair.description,
        description=name,
        nos=nos,
        status=Status.MISSING_INFO,
        sources=[stair.id],
        notes=notes,
        group=GROUP,
    )


def _no_rules(ctx: Context) -> str:
    return (
        f"Rule set {ctx.rules.ref} has no formwork rules: add them (the packaged preset has "
        "them) to measure this item."
    )
