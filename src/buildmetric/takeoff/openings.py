"""Door and window items, measured from the opening schedule and the openings of the model.

One line per opening type per level, like a measurement sheet's "D3 (1000 X 2100)" lines:
- Sqm: Nos x width x height; with ``frame_mm`` the shutter inside the frame, i.e. the width
  less the two jambs and the height less the head (and the sill, where the rule set says the
  kind's frame has one);
- Nos: the number of openings, or of leaves with ``per_leaf``;
- Rmt: the frame length of each opening, 2 x height + width, plus the width again for kinds
  whose frame has a sill member.
"""

from __future__ import annotations

import re

from buildmetric.model.building import BoqItem, OpeningType
from buildmetric.model.enums import Status, Unit
from buildmetric.model.results import MeasurementLine
from buildmetric.takeoff.context import Context
from buildmetric.takeoff.factory import LineFactory

RULE = "openings.frame_sill_kinds"


def openings(item: BoqItem, ctx: Context) -> list[MeasurementLine]:
    factory = LineFactory(item, ctx.line_places)
    lines: list[MeasurementLine] = []
    for level in ctx.model.levels:
        counts: dict[str, int] = {}
        sources: dict[str, list[str]] = {}
        for op in ctx.model.openings:
            if op.level != level.id or not _selected(item, op.type, ctx.types.get(op.type)):
                continue
            counts[op.type] = counts.get(op.type, 0) + op.count
            sources.setdefault(op.type, []).append(op.id)
        for tag in sorted(counts, key=_natural):
            lines.append(
                _line(item, ctx, factory, level.id, tag, counts[tag], sources[tag], ctx.types)
            )
    return lines


def _selected(item: BoqItem, tag: str, otype: OpeningType | None) -> bool:
    """Selected by tag, or by kind. An opening whose tag is not in the schedule has no known
    kind: an item that selects by kind lists it as MISSING_INFO rather than leave it out."""
    if item.tags is not None and tag in item.tags:
        return True
    if item.kinds is None:
        return False
    return otype is None or otype.kind in item.kinds


def _line(
    item: BoqItem,
    ctx: Context,
    factory: LineFactory,
    level: str,
    tag: str,
    count: int,
    sources: list[str],
    types: dict[str, OpeningType],
) -> MeasurementLine:
    otype = types.get(tag)
    if otype is None:
        if item.tags is not None and tag in item.tags:
            why = "its size is unknown"
        else:
            why = "its kind and size are unknown, so it may belong to this item"
        return factory.line(
            level=level,
            location=tag,
            description=f"{tag} (not in the schedule)",
            nos=count,
            status=Status.MISSING_INFO,
            sources=sources,
            notes=[f"Opening type {tag} is not in the door/window schedule: {why}."],
        )
    description = f"{tag} ({otype.width_mm} X {otype.height_mm})"
    rules = ctx.rules.openings
    if rules is None and (item.unit == Unit.RMT or item.frame_mm):
        return factory.line(
            level=level,
            location=description,
            description=description,
            nos=count,
            status=Status.MISSING_INFO,
            sources=sources,
            notes=[
                f"Rule set {ctx.rules.ref} has no openings rules (which frames have a sill "
                "member): add them (the packaged preset has them) to measure this item."
            ],
        )
    has_sill = rules is not None and otype.kind in rules.frame_sill_kinds
    if item.unit == Unit.NOS:
        leaves = otype.leaves if item.per_leaf else 1
        notes = [f"{count} x {leaves} leaves"] if item.per_leaf else []
        return factory.line(
            level=level,
            location=description,
            description=description,
            nos=count * leaves,
            sources=sources,
            notes=notes,
        )
    if item.unit == Unit.RMT:
        length = 2 * otype.height_mm + otype.width_mm * (2 if has_sill else 1)
        members = "2 jambs, head and sill" if has_sill else "2 jambs and head"
        return factory.line(
            level=level,
            location=description,
            description=description,
            nos=count,
            length_mm=length,
            sources=sources,
            rule_refs=[RULE],
            notes=[f"Frame: {members}."],
        )
    # Sqm
    width, height = otype.width_mm, otype.height_mm
    refs: list[str] = []
    notes: list[str] = []
    if item.frame_mm:
        frame = item.frame_mm
        width -= 2 * frame
        height -= frame * (2 if has_sill else 1)
        refs.append(RULE)
        notes.append(
            f"Shutter inside a {frame} mm frame: {otype.width_mm} - 2 x {frame} wide, "
            f"{otype.height_mm} - {'2 x ' if has_sill else ''}{frame} high."
        )
        if width <= 0 or height <= 0:
            # No shutter is left inside the frame: the item's frame_mm cannot be right.
            return factory.line(
                level=level,
                location=description,
                description=description,
                nos=count,
                status=Status.MISSING_INFO,
                sources=sources,
                rule_refs=refs,
                notes=[*notes, "The frame fills the opening: check the item's frame_mm."],
            )
    return factory.line(
        level=level,
        location=description,
        description=description,
        nos=count,
        length_mm=width,
        height_mm=height,
        sources=sources,
        rule_refs=refs,
        notes=notes,
    )


def _natural(tag: str) -> tuple:
    """D2 before D10."""
    return tuple(int(p) if p.isdigit() else p for p in re.split(r"(\d+)", tag))
