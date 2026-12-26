"""Doubts recorded on what a line was measured from (``review_note``).

A value a person has not checked yet, such as a room name read by AI and accepted in bulk, or a
BOQ item whose calculator was suggested, is kept on its entry with a note. Every line measured
from that entry then needs review, with the note, until a person clears it (or verifies the
line). The quantity never changes: a doubt is about what to check, not about the arithmetic, so
it is applied after identical lines are merged.

Footing and column types, frame beams, slabs and bar groups do the same in their own
calculators; footings and columns (a mark read by AI) are done here. The bars of a member rest on
the same doubts as its concrete (``bar_doubts``): the bar bending schedule marks its lines with
them, and the steel items weighing those bars get them here.
"""

from __future__ import annotations

from buildmetric.model.building import BoqItem
from buildmetric.model.enums import Status
from buildmetric.model.results import MeasurementLine
from buildmetric.takeoff.context import Context

#: What measures with a level's default height, and the entry that may give its own instead.
_LEVEL_HEIGHTS: dict[str, tuple[str, str]] = {
    "wall_plaster": ("rooms", "plaster_height_mm"),
    "wall_paint": ("rooms", "plaster_height_mm"),
    "brickwork": ("walls", "height_mm"),
    "external_plaster": ("external_faces", "height_mm"),
    "external_paint": ("external_faces", "height_mm"),
    "column_concrete": ("columns", "height_mm"),
    "column_formwork": ("columns", "height_mm"),
}


def with_doubts(lines: list[MeasurementLine], item: BoqItem, ctx: Context) -> list[MeasurementLine]:
    """The lines, those measured from an entry with a review note made NEEDS_REVIEW with it.
    Lines without a quantity keep their (worse) status and get the note too."""
    entries = _noted_entries(ctx)
    heights = {lv.id: lv.review_note for lv in ctx.model.levels if lv.review_note}
    measures = {part.calculator for part in item.parts()}
    for doubt in ctx.partial.doubts:  # what an unfinished entry touches
        if doubt.calculators is not None and measures.isdisjoint(doubt.calculators):
            continue
        if doubt.entity in ctx.levels:
            heights[doubt.entity] = doubt.text
        else:
            entries.setdefault(doubt.entity, []).append(doubt.text)
    if not (entries or heights or item.review_note):
        return lines
    own_height = _with_own_height(item, ctx) if heights else set()
    for line in lines:
        notes: list[str] = []
        if item.review_note:
            notes.append(f"Item {item.code}: {item.review_note}")
        for source in line.sources:
            notes += entries.get(source, [])
        if line.level in heights and _uses_level_height(item, line, own_height):
            notes.append(f"Level {line.level}: {heights[line.level]}")
        notes = [n for n in dict.fromkeys(notes) if n not in line.notes]
        if not notes:
            continue
        line.notes = [*line.notes, *notes]
        if line.status == Status.CALCULATED:
            line.status = Status.NEEDS_REVIEW
    return lines


def _noted_entries(ctx: Context) -> dict[str, list[str]]:
    """Entry id -> the notes of the entry, and for an opening those of its type."""
    out: dict[str, list[str]] = {}
    model = ctx.model
    for entry in (*model.rooms, *model.walls, *model.external_faces, *model.footings):
        if entry.review_note:
            out.setdefault(entry.id, []).append(f"{entry.id}: {entry.review_note}")
    for column in model.columns:
        if column.review_note:
            out.setdefault(column.id, []).append(f"{column.id}: {column.review_note}")
    for group_id, notes in bar_doubts(ctx).items():
        out.setdefault(group_id, []).extend(notes)
    for op in model.openings:
        if op.review_note:
            out.setdefault(op.id, []).append(f"{op.id}: {op.review_note}")
        otype = ctx.types.get(op.type)
        if otype is not None and otype.review_note:
            out.setdefault(op.id, []).append(f"Type {op.type}: {otype.review_note}")
    return out


def bar_doubts(ctx: Context) -> dict[str, list[str]]:
    """Bar group id -> the notes its bars rest on besides its own: its member's (the mark, the
    size of a beam or slab, how many there are), the member's type's (its size), and the level's
    whose height a column without its own takes."""
    model = ctx.model
    members: dict[str, list[str]] = {}

    def note(member_id: str, what: str, text: str | None) -> None:
        if text:
            members.setdefault(member_id, []).append(f"{what}: {text}")

    for entry in (*model.footings, *model.columns, *model.frame_beams, *model.slabs):
        note(entry.id, entry.id, entry.review_note)
    for footing in model.footings:
        ftype = ctx.footing_types.get(footing.type)
        note(footing.id, f"Type {footing.type}", ftype.review_note if ftype else None)
    for column in model.columns:
        ctype = ctx.column_types.get(column.type)
        note(column.id, f"Type {column.type}", ctype.review_note if ctype else None)
    for doubt in ctx.partial.doubts:
        if doubt.calculators is None:
            note(doubt.entity, doubt.entity, doubt.text)
    by_level = {c.id: c.level for c in model.columns if c.height_mm is None}
    out: dict[str, list[str]] = {}
    for group in model.bar_groups:
        notes = list(members.get(group.member or "", []))
        level = by_level.get(group.member or "")
        if level is not None and group.from_member is not None:
            height = ctx.levels[level].review_note
            if height:
                notes.append(f"Level {level}: {height}")
        if notes:
            out[group.id] = notes
    return out


def noted(ctx: Context) -> dict[str, list[str]]:
    """What still has a review note, by kind in words: for the check that says so once."""
    model = ctx.model
    kinds = {
        "level": [lv.id for lv in model.levels if lv.review_note],
        "opening type": [t.tag for t in model.opening_types if t.review_note],
        "room": [r.id for r in model.rooms if r.review_note],
        "opening": [o.id for o in model.openings if o.review_note],
        "wall": [w.id for w in model.walls if w.review_note],
        "external face": [f.id for f in model.external_faces if f.review_note],
        "footing": [f.id for f in model.footings if f.review_note],
        "column": [c.id for c in model.columns if c.review_note],
        "footing type": [t.tag for t in model.footing_types if t.review_note],
        "column type": [t.tag for t in model.column_types if t.review_note],
        "beam": [b.id for b in model.frame_beams if b.review_note],
        "slab": [s.id for s in model.slabs if s.review_note],
        "bar group": [g.id for g in model.bar_groups if g.review_note],
        "BOQ item": [f"boq:{i.code}" for i in model.boq_items if i.review_note],
    }
    return {kind: ids for kind, ids in kinds.items() if ids}


def _with_own_height(item: BoqItem, ctx: Context) -> set[str]:
    """The entries whose lines do not take a level's height: they give their own."""
    out: set[str] = set()
    for part in item.parts():
        if part.calculator in _LEVEL_HEIGHTS:
            key, field = _LEVEL_HEIGHTS[part.calculator]
            for entry in getattr(ctx.model, key):
                shaped = getattr(entry, "steps", None) or getattr(entry, "gable_only", False)
                if getattr(entry, field) is not None or shaped:
                    out.add(entry.id)
    return out


def _uses_level_height(item: BoqItem, line: MeasurementLine, own_height: set[str]) -> bool:
    """Whether the line may be measured with its level's height: an item of several parts is
    taken to, unless the line's entries give their own height."""
    if line.manual or line.derived_from is not None:
        return False
    if not any(part.calculator in _LEVEL_HEIGHTS for part in item.parts()):
        return False
    return not own_height.intersection(line.sources)
