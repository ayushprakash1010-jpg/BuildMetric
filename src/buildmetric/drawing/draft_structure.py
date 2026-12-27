"""Turns a structural DrawingExtraction into draft building-model entries: the footing and
column types from the schedules, and the footings and columns drawn on one level.

Types are merged by mark: what the schedule gives replaces what was there, and what it does
not give (a PCC bed, a slope's top, a pedestal) is kept, so a schedule sheet and a layout sheet
can be applied in either order. Where the drawn size of a mark differs from its schedule, the
schedule is used and the type records the doubt (``review_note``): its lines need review until
a person verifies them or clears it. A type the schedules do not have is drafted from the
drawing, its depth left empty. A schedule row or a mark read by AI and accepted by a person
carries its note onto what is drafted from it; a person who cleared that note, on an entry the
reading drafts the same again, keeps it cleared.

The footings and columns read from this drawing before on the level are replaced; what a person
set on them (excavation depth, column heights, slab thicknesses, labels) is kept where the same
entry is read again, by id or by its place on the drawing. Members read from another drawing
(``others``: a slab layout of the same level) stay. With ``bars``, the reinforcement the schedules
give is drafted as bar groups of the members (``draft_bars.py``). Nothing is assumed: values the
drawing does not give stay None, and no quantity is computed here.
"""

from __future__ import annotations

import copy
import re
from collections import Counter, defaultdict
from collections.abc import Mapping
from typing import Any

from buildmetric.drawing.draft import (
    DRAWING_PROVENANCE,
    Draft,
    DraftConflict,
    HandNotes,
    by_owner,
    conflict_text,
    copies_stay,
    match_by_place,
)
from buildmetric.drawing.draft_bars import draft_bar_groups, earlier_groups, starts_with_level
from buildmetric.drawing.models import (
    BeamScheduleRow,
    Box,
    ColumnScheduleRow,
    DrawingExtraction,
    SlabScheduleRow,
)
from buildmetric.geometry.models import BeamGeom, ColumnGeom, FootingGeom, SlabGeom
from buildmetric.model import hand
from buildmetric.model import notes as review_notes
from buildmetric.model.enums import Provenance
from buildmetric.model.repeat import follow_ids

#: mm: a drawn size and its schedule may differ by this much before it is a doubt.
SIZE_TOLERANCE_MM = 25
#: What a person sets on structural members read from a drawing: kept when read again (sizes,
#: counts and types changed by hand are kept by ``hand.carry``).
_KEPT = {
    "footings": ("excavation_depth_mm", "label"),
    "columns": ("height_mm", "slab_thickness_mm", "label"),
    "frame_beams": ("landing", "mark"),
    "slabs": ("edge_mm", "mark"),
}
_INSTANCE_KEYS = ("footings", "columns", "frame_beams", "slabs")


def apply_structure(
    model: dict[str, Any],
    ex: DrawingExtraction,
    level: str,
    *,
    replace: bool = False,
    previous_evidence: dict[str, list[Box]] | None = None,
    others: Mapping[str, str] | None = None,
    columns_level: str | None = None,
    bars: bool = True,
    same_reading: bool = False,
) -> Draft:
    """Returns the updated model (a copy), notes for the reviewer and the evidence boxes (entry
    id, type mark or bar group id -> where it is on the page). ``previous_evidence``, ``others``,
    ``replace`` and ``same_reading`` are as for ``draft.apply_extraction``; an entry whose drawing
    is not known is replaced only where this drawing shows members of its kind.

    When ``columns_level`` is passed, columns shown on the drawing go onto that level ("" skips
    drafting columns). Without ``columns_level``, columns shown on an upper-floor framing plan
    are skipped with a note because columns sit on the storey below. ``bars``: draft bar groups
    from the reinforcement in the schedules (False leaves the bar groups as they are)."""
    if ex.kind != "structural":
        raise ValueError("this drawing was read as architectural: read it as structural first")
    if not level or not re.fullmatch(r"[A-Za-z0-9_.-]+", level):
        raise ValueError("level id must be letters, digits, '-', '_' or '.'")
    if columns_level and not re.fullmatch(r"[A-Za-z0-9_.-]+", columns_level):
        raise ValueError("columns_level id must be letters, digits, '-', '_' or '.'")
    out = copy.deepcopy(model)
    for key in ("levels", "footing_types", "column_types", *_INSTANCE_KEYS):
        out.setdefault(key, [])
    notes: list[str] = []
    evidence: dict[str, list[Box]] = {}
    level_entry = next((lv for lv in out["levels"] if lv.get("id") == level), None)

    said = HandNotes()
    _footing_types(out, ex, notes, evidence, said, same_reading)
    col_level, col_target_entry = _resolve_column_level(out, ex, level, columns_level, notes)
    tag_map = _column_types(
        out,
        ex,
        col_level or level,
        col_target_entry or level_entry,
        notes,
        evidence,
        said,
        same_reading,
    )
    beam_sched = _beam_schedule(ex, notes, evidence)
    slab_sched = _slab_schedule(ex, notes, evidence)

    earlier_bars = (
        earlier_groups(out, ex, level, col_level, previous_evidence, others) if bars else []
    )
    if ex.structure is None:
        notes.append(
            "Structural members were not read from this drawing (no scale): schedules only."
        )
        if bars:
            if earlier_bars and not replace:
                raise DraftConflict(
                    f"Level {level} already has {len(earlier_bars)} bar group(s) drafted from a "
                    "schedule. Applying again replaces them; values set by hand are kept."
                )
            draft_bar_groups(
                out,
                ex,
                level,
                col_level,
                notes,
                evidence,
                previous_evidence,
                others,
                same_reading=same_reading,
            )
        return Draft(out, notes + said.notes(), evidence)

    shows = {
        "footings": ex.structure.footings,
        "columns": ex.structure.columns if col_level is not None else [],
        "frame_beams": ex.structure.beams,
        "slabs": ex.structure.slabs,
    }
    owned = by_owner([], previous_evidence, others)
    beside: Counter[str] = Counter()
    earlier: dict[str, list[dict[str, Any]]] = {}
    for key in _INSTANCE_KEYS:
        on = col_level if key == "columns" else level
        found = by_owner(
            [
                e
                for e in out[key]
                if on is not None
                and e.get("level") == on
                and e.get("provenance") in DRAWING_PROVENANCE
            ],
            previous_evidence,
            others,
        )
        if not shows[key] and others is not None:
            found.unknown = []  # nothing of this kind is drawn here: nothing to replace it with
        earlier[key] = [*found.mine, *found.unknown]
        owned.mine += found.mine
        owned.unknown += found.unknown
        beside += found.others
        if shows[key]:
            owned.others += found.others  # this drawing adds members of the same kind
            if on is not None:
                copies_stay(found, out, on, [e for e in out[key] if e.get("level") == on])
                owned.copies += found.copies
                owned.repeated = owned.repeated or found.repeated
    count = len(owned.mine) + len(owned.unknown)
    if (count or earlier_bars or owned.beside) and not replace:
        where = f"{level}" + (
            f" (or columns on {col_level})" if col_level and col_level != level else ""
        )
        bar_text = (
            f" and {len(earlier_bars)} bar group(s) drafted from a schedule" if earlier_bars else ""
        )
        raise DraftConflict(
            conflict_text(
                where,
                "structural member(s)",
                "depths, heights, sizes and other values set by hand are kept where the same "
                "entry is read again.",
                owned,
                recorded=others is not None,
                extra=bar_text,
            )
        )
    for key in _INSTANCE_KEYS:
        out[key] = [e for e in out[key] if not any(e is x for x in earlier[key])]
    if count:
        notes.append(f"Replaced {count} structural member(s) read earlier on {level}.")
    if beside:
        stay = ", ".join(f"{n} read from {name}" for name, n in sorted(beside.items()))
        notes.append(f"Kept the structural members of other drawings on {level}: {stay}.")
    if level_entry is None:
        out["levels"].append({"id": level, "name": level})
    if col_level and not any(lv.get("id") == col_level for lv in out["levels"]):
        out["levels"].append({"id": col_level, "name": col_level})

    taken = {e["id"] for key in _INSTANCE_KEYS for e in out[key]}
    auto_desc: dict[str, str] = {}
    beams, beam_auto = _frame_beams(ex, level, taken, notes, evidence, beam_sched)
    slabs, slab_auto = _slabs(ex, level, taken, notes, evidence, slab_sched)
    auto_desc |= beam_auto | slab_auto
    cols = (
        _columns(out, ex, col_level, taken, notes, evidence, tag_map=tag_map)
        if col_level is not None
        else []
    )
    new = {
        "footings": _footings(out, ex, level, taken, notes, evidence),
        "columns": cols,
        "frame_beams": beams,
        "slabs": slabs,
    }
    for key, entries in new.items():
        for entry in entries:
            hand.record(key, entry)
    notes += _carry_over(
        out, earlier, new, previous_evidence or {}, evidence, auto_desc, said, same_reading
    )
    for key in _INSTANCE_KEYS:
        out[key] += new[key]
    if bars:
        draft_bar_groups(
            out,
            ex,
            level,
            col_level,
            notes,
            evidence,
            previous_evidence,
            others,
            same_reading=same_reading,
        )
    return Draft(out, notes, evidence)


def _resolve_column_level(
    out: dict[str, Any],
    ex: DrawingExtraction,
    level: str,
    columns_level: str | None,
    notes: list[str],
) -> tuple[str | None, dict[str, Any] | None]:
    def find_lv(lv_id: str) -> dict[str, Any] | None:
        return next((lv for lv in out["levels"] if lv.get("id") == lv_id), None)

    if columns_level == "":
        return None, None
    if columns_level is not None:
        return columns_level, find_lv(columns_level)
    if ex.structure is not None and ex.structure.columns:
        has_framing = bool(ex.structure.beams or ex.structure.slabs)
        has_footings = bool(ex.structure.footings)
        first_level = out["levels"][0]["id"] if out["levels"] else None
        other_cols = any(c.get("level") != level for c in out["columns"])
        if (
            has_framing
            and not has_footings
            and ((first_level and level != first_level) or other_cols)
        ):
            notes.append(
                f"Skipped {len(ex.structure.columns)} column(s) shown on framing plan {level}: "
                "columns sit on the storey below (choose a lower storey to draft them there)."
            )
            return None, None
    return level, find_lv(level)


# ------------------------------------------------------------------------------------------
# Types


def _merge_type(
    out: dict[str, Any],
    key: str,
    tag: str,
    read: dict[str, Any],
    notes: list[str],
    said: HandNotes,
    same_reading: bool,
    doubt: str | None = None,
) -> dict[str, Any]:
    """The type of this mark with what was read; what was not read (None) and what a person
    changed is kept (``hand.carry``). ``doubt``: the row was transcribed by AI (its note);
    without it the reader read the row itself."""
    types = out[key]
    entry = next((t for t in types if t.get("tag") == tag), None)
    new = entry is None
    if entry is None:
        entry = {"tag": tag}
        types.append(entry)
    old = copy.deepcopy(entry)
    same = not new and all(hand.as_drawn(old, k) == v for k, v in read.items() if v is not None)
    hand.record(key, entry, read)
    changed = hand.carry(key, old, entry, same_reading=same_reading)
    for name in entry["as_read"]:
        if entry.get(name) is None and name not in old:
            entry.pop(name, None)
    if changed.replaced:
        notes.append(
            f"Type {tag}: {', '.join(changed.replaced)} replaced by the schedule's values."
        )
    said.add(f"type {tag}", changed)
    had = entry.get("review_note")
    if changed.note:
        had = review_notes.join(hand.without_note(had), changed.note)
        _set_note(entry, had)
    if doubt is None:
        entry["provenance"] = Provenance.SCHEDULE_TABLE.value
        _set_note(entry, review_notes.kept(had))
    else:
        entry["provenance"] = Provenance.AI_INFERRED.value
        if not same or review_notes.from_drawing(had):
            _set_note(entry, review_notes.join(doubt, review_notes.kept(had)))
    return entry


def _set_note(entry: dict[str, Any], note: str | None) -> None:
    if note:
        entry["review_note"] = note
    else:
        entry.pop("review_note", None)


def _footing_types(
    out: dict[str, Any],
    ex: DrawingExtraction,
    notes: list[str],
    evidence: dict[str, list[Box]],
    said: HandNotes,
    same_reading: bool,
) -> None:
    seen: set[str] = set()
    for schedule in ex.structural_schedules:
        for row in schedule.footings:
            if row.tag in seen:
                notes.append(
                    f"Footing {row.tag} is in the schedules more than once: the first is used."
                )
                continue
            seen.add(row.tag)
            read: dict[str, Any] = {
                "length_mm": row.length_mm,
                "breadth_mm": row.breadth_mm,
                "depth_mm": row.depth_mm,
            }
            if row.total_depth_mm is not None and row.depth_mm is not None:
                read["slope_height_mm"] = row.total_depth_mm - row.depth_mm
                notes.append(
                    f"Footing {row.tag} is sloped (D {row.total_depth_mm}, d {row.depth_mm}): "
                    "enter the size of its top (top_length_mm, top_breadth_mm)."
                )
            _merge_type(
                out, "footing_types", row.tag, read, notes, said, same_reading, row.review_note
            )
            evidence[row.tag] = [row.bbox]


def _same_column_section(existing: dict[str, Any], read: dict[str, Any]) -> bool:
    dims = ("width_mm", "depth_mm", "diameter_mm")
    # What the schedule said of it: a size changed by hand is still that type.
    had = {k: hand.as_drawn(existing, k) for k in dims}
    has_old = any(had[k] is not None for k in dims)
    has_new = any(read.get(k) is not None for k in dims)
    if has_old and has_new:
        return all(had[k] == read.get(k) for k in dims)
    return True


def _column_types(
    out: dict[str, Any],
    ex: DrawingExtraction,
    level: str,
    level_entry: dict[str, Any] | None,
    notes: list[str],
    evidence: dict[str, list[Box]],
    said: HandNotes,
    same_reading: bool,
) -> dict[str, str]:
    rows: dict[str, list[ColumnScheduleRow]] = defaultdict(list)
    for schedule in ex.structural_schedules:
        for row in schedule.columns:
            rows[row.tag].append(row)
    names = [level] + ([level_entry["name"]] if level_entry and level_entry.get("name") else [])
    used_other_levels = {
        c.get("type") for c in out["columns"] if c.get("level") != level and c.get("type")
    }
    taken_tags = {t.get("tag") for t in out["column_types"] if t.get("tag")}
    tag_map: dict[str, str] = {}
    for tag, found in rows.items():
        sizes = {(r.width_mm, r.depth_mm, r.diameter_mm) for r in found}
        row = found[0]
        if len(sizes) > 1:
            # One size per floor range: the range that starts at this level.
            matching = [r for r in found if r.levels and starts_with_level(r.levels, names)]
            if len(matching) != 1:
                ranges = "; ".join(f"{r.levels}: {_size_text(r)}" for r in found)
                notes.append(
                    f"Column {tag} changes size by floor ({ranges}); none is marked for level "
                    f"{level}: enter its size."
                )
                _merge_type(
                    out, "column_types", tag, {}, notes, said, same_reading, found[0].review_note
                )
                evidence[tag] = [r.bbox for r in found]
                continue
            row = matching[0]
        read = {"width_mm": row.width_mm, "depth_mm": row.depth_mm, "diameter_mm": row.diameter_mm}
        target_tag = tag
        existing = next((t for t in out["column_types"] if t.get("tag") == tag), None)
        if (
            existing is not None
            and tag in used_other_levels
            and not _same_column_section(existing, read)
        ):
            scoped = f"{tag}-{level}"
            scoped_entry = next((t for t in out["column_types"] if t.get("tag") == scoped), None)
            target_tag = scoped if scoped_entry is not None else _unique(scoped, taken_tags)
            tag_map[tag] = target_tag
            notes.append(
                f"Column {tag} on {level} is {_size_text(row)}, differing from other levels' "
                f"{tag}: saved as type {target_tag}."
            )
        entry = _merge_type(
            out, "column_types", target_tag, read, notes, said, same_reading, row.review_note
        )
        if any(v is not None for v in read.values()):
            for name in read:  # rectangular or circular, not both
                if entry.get(name) is None:
                    entry.pop(name, None)
        evidence[target_tag] = [row.bbox]
    return tag_map


def _size_text(row: ColumnScheduleRow) -> str:
    if row.diameter_mm:
        return f"{row.diameter_mm} dia"
    return f"{row.width_mm} X {row.depth_mm}"


# ------------------------------------------------------------------------------------------
# Footings and columns


def _footings(
    out: dict[str, Any],
    ex: DrawingExtraction,
    level: str,
    taken: set[str],
    notes: list[str],
    evidence: dict[str, list[Box]],
) -> list[dict[str, Any]]:
    assert ex.structure is not None
    groups: dict[Any, list[FootingGeom]] = defaultdict(list)
    for f in ex.structure.footings:
        groups[f.tag or ("?", *sorted((f.length_mm, f.breadth_mm)))].append(f)
    entries = []
    for key, members in sorted(groups.items(), key=_group_order):
        tag = key if isinstance(key, str) else None
        first = members[0]
        if tag is None:
            notes.append(
                f"{len(members)} footing(s) {first.length_mm} x {first.breadth_mm} have no mark: "
                "choose their type."
            )
        else:
            _check_footing_type(out, tag, members, ex.source, notes)
        entry_id = _unique(f"{level}-{tag or f'F-{first.length_mm}x{first.breadth_mm}'}", taken)
        entry = {
            "id": entry_id,
            "level": level,
            "type": tag,
            "count": len(members),
            "excavation_depth_mm": None,
            "provenance": Provenance.CAD_GEOMETRY.value,
        }
        _set_note(entry, review_notes.join(*(m.review_note for m in members)))
        entries.append(entry)
        evidence[entry_id] = [m.bbox for m in members]
    return entries


def _check_footing_type(
    out: dict[str, Any], tag: str, members: list[FootingGeom], source: str, notes: list[str]
) -> None:
    ftype = next((t for t in out["footing_types"] if t.get("tag") == tag), None)
    drawn = sorted((members[0].length_mm, members[0].breadth_mm))
    if ftype is None:
        ftype = {
            "tag": tag,
            "length_mm": members[0].length_mm,
            "breadth_mm": members[0].breadth_mm,
            "depth_mm": None,
            "provenance": Provenance.CAD_GEOMETRY.value,
        }
        hand.record("footing_types", ftype)
        out["footing_types"].append(ftype)
        notes.append(
            f"Footing {tag} is not in a schedule: its size is taken from the drawing "
            f"({members[0].length_mm} x {members[0].breadth_mm}); enter its depth."
        )
        return
    size = [hand.as_drawn(ftype, k) for k in ("length_mm", "breadth_mm")]
    if None in size:
        return
    scheduled = sorted(size)
    _record_doubt(ftype, tag, drawn, scheduled, members, source, notes, "x")


def _columns(
    out: dict[str, Any],
    ex: DrawingExtraction,
    level: str,
    taken: set[str],
    notes: list[str],
    evidence: dict[str, list[Box]],
    *,
    tag_map: dict[str, str] | None = None,
) -> list[dict[str, Any]]:
    assert ex.structure is not None
    groups: dict[Any, list[ColumnGeom]] = defaultdict(list)
    for c in ex.structure.columns:
        groups[c.tag or ("?", c.width_mm, c.depth_mm, c.diameter_mm)].append(c)
    entries = []
    for key, members in sorted(groups.items(), key=_group_order):
        raw_tag = key if isinstance(key, str) else None
        tag = (tag_map or {}).get(raw_tag, raw_tag) if raw_tag is not None else None
        first = members[0]
        size = (
            f"{first.diameter_mm} dia"
            if first.diameter_mm
            else f"{first.width_mm} x {first.depth_mm}"
        )
        if tag is None:
            notes.append(f"{len(members)} column(s) {size} have no mark: choose their type.")
        else:
            _check_column_type(out, tag, members, ex.source, notes)
        entry_id = _unique(f"{level}-{raw_tag or 'C-' + size.replace(' ', '')}", taken)
        entry = {
            "id": entry_id,
            "level": level,
            "type": tag,
            "count": len(members),
            "provenance": Provenance.CAD_GEOMETRY.value,
        }
        _set_note(entry, review_notes.join(*(m.review_note for m in members)))
        entries.append(entry)
        evidence[entry_id] = [m.bbox for m in members]
    return entries


def _check_column_type(
    out: dict[str, Any], tag: str, members: list[ColumnGeom], source: str, notes: list[str]
) -> None:
    ctype = next((t for t in out["column_types"] if t.get("tag") == tag), None)
    first = members[0]
    if ctype is None:
        entry: dict[str, Any] = {"tag": tag, "provenance": Provenance.CAD_GEOMETRY.value}
        if first.diameter_mm:
            entry["diameter_mm"] = first.diameter_mm
        else:
            entry |= {"width_mm": first.width_mm, "depth_mm": first.depth_mm}
        hand.record("column_types", entry)
        out["column_types"].append(entry)
        notes.append(f"Column {tag} is not in a schedule: its size is taken from the drawing.")
        return
    width, depth, diameter = (
        hand.as_drawn(ctype, k) for k in ("width_mm", "depth_mm", "diameter_mm")
    )
    if diameter and first.diameter_mm:
        drawn, scheduled = [first.diameter_mm], [diameter]
    elif width and depth and first.width_mm:
        drawn = sorted((first.width_mm, first.depth_mm or 0))
        scheduled = sorted((width, depth))
    elif width or diameter:
        shape = "circular" if first.diameter_mm else "rectangular"
        _set_doubt(
            ctype,
            tag,
            f"Column {tag} is drawn {shape} on {source}, unlike its schedule: the schedule "
            "is used.",
            notes,
        )
        return
    else:
        return
    _record_doubt(ctype, tag, drawn, scheduled, members, source, notes, "x")


def _record_doubt(
    entry: dict[str, Any],
    tag: str,
    drawn: list[int],
    scheduled: list[int],
    members: list[Any],
    source: str,
    notes: list[str],
    sep: str,
    tol: int = SIZE_TOLERANCE_MM,
) -> None:
    if all(abs(a - b) <= tol for a, b in zip(drawn, scheduled, strict=True)):
        # The drawing agrees now.
        parts = review_notes.parts(entry.get("review_note"))
        _set_note(entry, review_notes.join(*(p for p in parts if not p.startswith("Drawn"))))
        return
    text = (
        f"Drawn {f' {sep} '.join(map(str, drawn))} on {source} ({len(members)} outline(s)), "
        f"the schedule says {f' {sep} '.join(map(str, scheduled))}: the schedule is used."
    )
    _set_doubt(entry, tag, text, notes)


def _set_doubt(entry: dict[str, Any], tag: str, text: str, notes: list[str]) -> None:
    """The doubt replaces the earlier one; a note about an AI reading, or about a value changed
    by hand, stays beside it."""
    had = entry.get("review_note")
    ai = [p for p in review_notes.parts(had) if review_notes.from_drawing(p)]
    _set_note(entry, review_notes.join(text, *ai, hand.note_of(had)))
    notes.append(f"Type {tag}: {text} Its lines need review until verified or the note cleared.")


def _beam_schedule(
    ex: DrawingExtraction, notes: list[str], evidence: dict[str, list[Box]]
) -> dict[str, BeamScheduleRow]:
    rows: dict[str, BeamScheduleRow] = {}
    for schedule in ex.structural_schedules:
        for row in schedule.beams:
            if row.tag in rows:
                notes.append(
                    f"Beam {row.tag} is in the schedules more than once: the first is used."
                )
                continue
            rows[row.tag] = row
            evidence[row.tag] = [row.bbox]
    return rows


def _slab_schedule(
    ex: DrawingExtraction, notes: list[str], evidence: dict[str, list[Box]]
) -> dict[str, SlabScheduleRow]:
    rows: dict[str, SlabScheduleRow] = {}
    for schedule in ex.structural_schedules:
        for row in schedule.slabs:
            if row.tag in rows:
                notes.append(
                    f"Slab {row.tag} is in the schedules more than once: the first is used."
                )
                continue
            rows[row.tag] = row
            evidence[row.tag] = [row.bbox]
    return rows


def _frame_beams(
    ex: DrawingExtraction,
    level: str,
    taken: set[str],
    notes: list[str],
    evidence: dict[str, list[Box]],
    schedule: dict[str, BeamScheduleRow],
) -> tuple[list[dict[str, Any]], dict[str, str]]:
    assert ex.structure is not None
    groups: dict[tuple[str, int, int | None, int | None], list[BeamGeom]] = defaultdict(list)
    for b in ex.structure.beams:
        key = (b.tag or "", b.length_mm, b.width_mm, b.depth_mm)
        groups[key].append(b)
    entries: list[dict[str, Any]] = []
    auto_desc: dict[str, str] = {}
    for (tag, length_mm, drawn_w, drawn_d), members in sorted(
        groups.items(),
        key=lambda kv: (0 if kv[0][0] else 1, kv[0][0], kv[0][1]),
    ):
        sched = schedule.get(tag) if tag else None
        width_mm = sched.width_mm if sched and sched.width_mm is not None else drawn_w
        depth_mm = sched.depth_mm if sched and sched.depth_mm is not None else drawn_d
        base = f"{level}-{tag}" if tag else f"{level}-B-{length_mm}"
        entry_id = _unique(base, taken)
        if tag and sched is not None:
            desc = (
                f"Beam ({tag}) {width_mm} X {depth_mm}"
                if width_mm and depth_mm
                else f"Beam ({tag})"
            )
        elif tag:
            desc = f"Beam ({tag})"
        else:
            desc = f"Beam ({length_mm} mm)"
        provenance = (
            Provenance.CAD_TEXT.value if tag or sched is not None else Provenance.CAD_GEOMETRY.value
        )
        entry: dict[str, Any] = {
            "id": entry_id,
            "level": level,
            "description": desc,
            "length_mm": length_mm,
            "width_mm": width_mm,
            "depth_mm": depth_mm,
            "count": len(members),
            "on_ground": sched.on_ground if sched else False,
            "landing": False,
            "slab_thickness_mm": sched.slab_thickness_mm if sched else None,
            "provenance": provenance,
        }
        if tag:
            entry["mark"] = tag
        read_by_ai = sched.review_note if sched is not None else None
        _set_note(entry, review_notes.join(read_by_ai, *(m.review_note for m in members)))
        if tag and sched is None and schedule:
            notes.append(
                f"Beam {tag} is not in a schedule: size left empty for you to set."
                if width_mm is None or depth_mm is None
                else f"Beam {tag} is not in a schedule: its size came from the drawing."
            )
        if (
            sched is not None
            and sched.width_mm is not None
            and not all(m.centreline for m in members)
        ):
            band_w = next((m.width_mm for m in members if not m.centreline and m.width_mm), None)
            if band_w is not None:
                drawn_pair = [band_w, drawn_d] if drawn_d and sched.depth_mm else [band_w]
                sched_pair = (
                    [sched.width_mm, sched.depth_mm]
                    if drawn_d and sched.depth_mm
                    else [sched.width_mm]
                )
                _record_doubt(entry, tag, drawn_pair, sched_pair, members, ex.source, notes, "x")
        elif (
            sched is not None
            and sched.width_mm is not None
            and sched.depth_mm is not None
            and drawn_w is not None
            and drawn_d is not None
        ):
            _record_doubt(
                entry,
                tag,
                [drawn_w, drawn_d],
                [sched.width_mm, sched.depth_mm],
                members,
                ex.source,
                notes,
                "x",
            )
        auto_desc[entry_id] = desc
        entries.append(entry)
        evidence[entry_id] = [m.bbox for m in members]
    return entries, auto_desc


def _slabs(
    ex: DrawingExtraction,
    level: str,
    taken: set[str],
    notes: list[str],
    evidence: dict[str, list[Box]],
    schedule: dict[str, SlabScheduleRow],
) -> tuple[list[dict[str, Any]], dict[str, str]]:
    assert ex.structure is not None
    groups: dict[Any, list[SlabGeom]] = defaultdict(list)
    for s in ex.structure.slabs:
        op_sig = tuple(sorted((o.description, o.length_mm, o.breadth_mm) for o in s.openings))
        key = (s.tag or "", s.length_mm, s.breadth_mm, s.thickness_mm, s.rectangular, op_sig)
        groups[key].append(s)
    entries: list[dict[str, Any]] = []
    auto_desc: dict[str, str] = {}
    for (tag, length_mm, breadth_mm, drawn_t, rectangular, _), members in sorted(
        groups.items(),
        key=lambda kv: (0 if kv[0][0] else 1, kv[0][0], -kv[0][1], -kv[0][2]),
    ):
        sched = schedule.get(tag) if tag else None
        thickness_mm = sched.thickness_mm if sched and sched.thickness_mm is not None else drawn_t
        base = f"{level}-{tag}" if tag else f"{level}-S-{length_mm}x{breadth_mm}"
        entry_id = _unique(base, taken)
        desc = f"Slab ({tag})" if tag else f"Slab ({length_mm} X {breadth_mm})"
        op_counts: dict[tuple[str, int, int], int] = defaultdict(int)
        for o in members[0].openings:
            op_counts[(o.description, o.length_mm, o.breadth_mm)] += 1
        openings = [
            {"description": d, "length_mm": ol, "breadth_mm": ob, "count": cnt}
            for (d, ol, ob), cnt in sorted(op_counts.items())
        ]
        provenance = (
            Provenance.CAD_TEXT.value
            if tag or sched is not None or drawn_t is not None
            else Provenance.CAD_GEOMETRY.value
        )
        entry: dict[str, Any] = {
            "id": entry_id,
            "level": level,
            "description": desc,
            "length_mm": length_mm,
            "breadth_mm": breadth_mm,
            "thickness_mm": thickness_mm,
            "count": len(members),
            "openings": openings,
            "provenance": provenance,
        }
        if tag:
            entry["mark"] = tag
        read_by_ai = sched.review_note if sched is not None else None
        _set_note(entry, review_notes.join(read_by_ai, *(m.review_note for m in members)))
        if sched is not None and sched.thickness_mm is not None and drawn_t is not None:
            _record_doubt(
                entry, tag, [drawn_t], [sched.thickness_mm], members, ex.source, notes, "mm", tol=5
            )
        if not rectangular:
            extra_note = (
                f"Non-rectangular slab panel ({entry_id}): bounding size and cut-out "
                "openings read from drawing; confirm dimensions."
            )
            _set_note(entry, review_notes.join(entry.get("review_note"), extra_note))
            notes.append(extra_note)
        auto_desc[entry_id] = desc
        entries.append(entry)
        evidence[entry_id] = [m.bbox for m in members]
    return entries, auto_desc


# ------------------------------------------------------------------------------------------


def _carry_over(
    model: dict[str, Any],
    earlier: dict[str, list[dict[str, Any]]],
    new: dict[str, list[dict[str, Any]]],
    old_evidence: dict[str, list[Box]],
    new_evidence: dict[str, list[Box]],
    auto_desc: dict[str, str],
    said: HandNotes,
    same_reading: bool,
) -> list[str]:
    renamed: dict[str, str] = {}
    kept = 0
    for key, entries in new.items():
        pairs = match_by_place(earlier[key], entries, old_evidence, new_evidence)
        said.lost(earlier[key], pairs)
        for old, entry in pairs:
            if old["id"] != entry["id"]:
                renamed[old["id"]] = entry["id"]
            if old.get("copy_of"):  # still the copy of that floor's entry
                entry["copy_of"] = old["copy_of"]
            carried = False
            for name in _KEPT[key]:
                if name == "landing":
                    if old.get(name) is True:
                        entry[name] = True
                        carried = True
                elif old.get(name) is not None and entry.get(name) is None:
                    entry[name] = copy.deepcopy(old[name])
                    carried = True
            changed = hand.carry(key, old, entry, same_reading=same_reading)
            carried |= bool(changed.kept or changed.conflicts)
            if key in ("frame_beams", "slabs"):
                old_desc = old.get("description")
                sized = {"width_mm", "depth_mm"} & set(hand.by_hand(entry))
                if (
                    old_desc
                    and old_desc != auto_desc.get(entry["id"])
                    # Printed with its size: the person's words go with the person's size.
                    and (sized or not old_desc.startswith(("Beam (", "Slab (")))
                ):
                    entry["description"] = old_desc
                    carried = True
            _carry_note(key, old, entry, changed.note)
            said.add(entry["id"], changed)
            kept += carried
    if renamed:
        follow_ids(model, renamed)
        for group in model.get("bar_groups") or []:
            if group.get("member") in renamed:
                group["member"] = renamed[group["member"]]
            if group.get("members"):
                group["members"] = [renamed.get(m, m) for m in group["members"]]
    notes = said.notes()
    if kept:
        notes.insert(
            0,
            f"Kept what was set by hand on {kept} structural member(s) read again "
            "(depths, heights, slab thicknesses, beam/slab settings, labels, types chosen, sizes "
            "and counts changed); every other size and count comes from the drawing.",
        )
    return notes


def _carry_note(key: str, old: dict[str, Any], entry: dict[str, Any], decide: str | None) -> None:
    """A note about an AI reading (a mark, a schedule row) comes from the reading again; it
    stays cleared when a person cleared it and the reading drafts the entry the same (mark and
    count). What a person has to decide about values changed by hand (``decide``) stays until
    cleared. The other doubts are those of this reading."""
    said = "type" if key in ("footings", "columns") else "mark"
    read = entry.get("review_note")
    if (
        review_notes.from_drawing(read)
        and not review_notes.from_drawing(old.get("review_note"))
        and all(hand.as_drawn(old, k) == hand.as_drawn(entry, k) for k in (said, "count"))
    ):
        _set_note(entry, review_notes.kept(read))
    decide = decide or hand.note_of(old.get("review_note"))
    if decide:
        _set_note(entry, review_notes.join(entry.get("review_note"), decide))


def _group_order(kv: tuple[Any, list[Any]]) -> tuple[int, str, int, str]:
    """Marked entries first, by mark (F2 before F10), then the unmarked by size."""
    key = kv[0]
    if isinstance(key, str):
        m = re.match(r"([A-Z]*)(\d*)(.*)", key)
        assert m is not None
        return (0, m.group(1), int(m.group(2) or 0), m.group(3))
    return (1, "", 0, str(key))


def _unique(base: str, taken: set[str]) -> str:
    candidate, n = base, 2
    while candidate in taken:
        candidate, n = f"{base}-{n}", n + 1
    taken.add(candidate)
    return candidate
