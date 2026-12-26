"""What an unfinished model leaves out of the takeoff (``buildmetric.partial``), said where it
would have been measured: a MISSING_INFO line in every BOQ item that would measure the row, and
one ERROR issue for the row. No quantity is made up for it, and no total without it says
CALCULATED."""

from __future__ import annotations

from buildmetric.model.building import (
    FOOTING_CALCULATORS,
    ROOM_CALCULATORS,
    BoqItem,
    OpeningType,
)
from buildmetric.model.enums import Severity, Status
from buildmetric.model.results import Issue, MeasurementLine
from buildmetric.model.unfinished import Unfinished
from buildmetric.takeoff.context import Context
from buildmetric.takeoff.factory import LineFactory

_LINTELS = ("lintel_concrete", "lintel_formwork")
_EDGE = "edge_formwork"
#: The calculators that measure every entry of a list, whatever the entry says.
_MEASURE_ALL: dict[str, tuple[str, ...]] = {
    "frame_beams": ("beam_concrete", "beam_formwork"),
    "slabs": ("slab_concrete", "slab_formwork", _EDGE),
    "staircases": ("stair_concrete", "stair_formwork", "landing_formwork", _EDGE),
    "extra_height_areas": ("extra_height_formwork",),
}
_BY_TYPE: dict[str, tuple[str, ...]] = {
    "footings": FOOTING_CALCULATORS,
    "columns": ("column_concrete", "column_formwork"),
}


def left_out_lines(item: BoqItem, ctx: Context, factory: LineFactory) -> list[MeasurementLine]:
    """A line without a quantity for each unfinished row the item would measure."""
    lines: list[MeasurementLine] = []
    for u in ctx.partial.unfinished:
        if not _would_measure(item, u, ctx):
            continue
        levels = item.levels or [ctx.model.levels[0].id]
        lines.append(
            factory.line(
                level=u.level if u.level in ctx.levels else levels[0],
                location=u.what,
                description=f"{u.what}: not finished",
                nos=1,
                status=Status.MISSING_INFO,
                sources=[u.id] if u.id and not u.line else [f"boq:{item.code}"],
                notes=["Left out: " + "; ".join(u.problems) + "."],
            )
        )
    return lines


def waiting_for(item: BoqItem, ctx: Context) -> str | None:
    """Why an item of the list is not measured yet: what is not finished about it."""
    said = [
        p for u in ctx.partial.unfinished if u.item == item.code and not u.line for p in u.problems
    ]
    return "Not finished: " + "; ".join(dict.fromkeys(said)) + "." if said else None


def unfinished_issues(ctx: Context) -> list[Issue]:
    """One ERROR for each row not finished (those left out only because of another are not
    counted again)."""
    issues: list[Issue] = []
    for u in ctx.partial.unfinished:
        if u.follows is not None:
            continue
        if u.key == "levels" or u.key == "project":
            effect = "is measured without what is wrong"
        elif u.item is not None and not u.line:
            effect = "is not measured"
        elif u.kept:
            effect = "is measured only in part"
        else:
            effect = "is left out of the takeoff"
        issues.append(
            Issue(
                severity=Severity.ERROR,
                code="ROW_NOT_FINISHED",
                message=f"{u.what} is not finished, and {effect}: {'; '.join(u.problems)}.",
                entities=[f"boq:{u.item}"] if u.item else ([u.id] if u.id else []),
            )
        )
    return issues


def _would_measure(item: BoqItem, u: Unfinished, ctx: Context) -> bool:
    if u.key == "boq_items":
        return u.line and u.item == item.code
    if item.levels is not None and u.level in ctx.levels and u.level not in item.levels:
        return False
    return any(_selects(part, u, ctx) for part in item.parts())


def _selects(part: BoqItem, u: Unfinished, ctx: Context) -> bool:
    """Whether this calculator would measure the row, as far as the row says: what it does not
    say yet may be anything."""
    calculator, entry = part.calculator, u.entry
    if u.key == "rooms" and calculator in ROOM_CALCULATORS:
        finishes = entry.get("finishes")
        return not isinstance(finishes, dict) or finishes.get(calculator) == part.finish
    if u.key == "walls" and calculator == "brickwork":
        material, thickness = entry.get("material", "brick"), entry.get("thickness_mm")
        return (part.material is None or not material or material == part.material) and (
            part.thickness_mm is None or not thickness or thickness in part.thickness_mm
        )
    if u.key == "external_faces" and calculator in ("external_plaster", "external_paint"):
        name = "paint_finish" if calculator == "external_paint" else "finish"
        return entry.get(name) == part.finish
    if u.key == "beams" and calculator in ("ceiling_plaster", "ceiling_paint"):
        room = ctx.rooms.get(str(entry.get("room")))
        return room is None or room.finishes.get(calculator) == part.finish
    if u.key == "openings":
        return _selects_opening(part, u, ctx)
    if u.key == "opening_types":  # its size: the engine says so for all but the lintels
        return calculator in _LINTELS and bool(ctx.model.lintels)
    if u.key == "lintels":
        deducted = ctx.rules.brickwork.lintel_deduction not in (None, "none")
        return calculator in _LINTELS or (calculator == "brickwork" and deducted)
    if u.key == "bar_groups" and calculator == "reinforcement":
        dia = entry.get("dia_mm")
        return part.diameters is None or not dia or dia in part.diameters
    if u.key in _BY_TYPE:
        tag = entry.get("type")
        return calculator in _BY_TYPE[u.key] and (part.tags is None or not tag or tag in part.tags)
    return calculator in _MEASURE_ALL.get(u.key, ())


def _selects_opening(part: BoqItem, u: Unfinished, ctx: Context) -> bool:
    tag = u.entry.get("type")
    otype: OpeningType | None = ctx.types.get(str(tag))
    if part.calculator in _LINTELS:
        rules = ctx.model.lintels
        return bool(rules) and (otype is None or any(r.selects(otype, otype.tag) for r in rules))
    if part.calculator != "openings":
        return False
    if u.kept:  # listed by the items that choose by kind; one that chooses by tag may be its
        return part.kinds is None and otype is None
    if otype is None:
        return True
    return otype.tag in (part.tags or []) or otype.kind in (part.kinds or [])
