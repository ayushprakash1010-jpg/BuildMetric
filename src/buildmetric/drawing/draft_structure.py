"""Turns a structural DrawingExtraction into draft building-model entries: the footing and
column types from the schedules, and the footings and columns drawn on one level.

Types are merged by mark: what the schedule gives replaces what was there, and what it does
not give (a PCC bed, a slope's top, a pedestal) is kept, so a schedule sheet and a layout sheet
can be applied in either order. Where the drawn size of a mark differs from its schedule, the
schedule is used and the type records the doubt (``review_note``): its lines need review until
a person verifies them or clears it. A type the schedules do not have is drafted from the
drawing, its depth left empty.

The footings and columns read before on the level are replaced; what a person set on them
(excavation depth, column heights, slab thicknesses, labels) is kept where the same entry is
read again, by id or by its place on the drawing. Nothing is assumed: values the drawing does
not give stay None, and no quantity is computed here.
"""

from __future__ import annotations

import copy
import re
from collections import defaultdict
from typing import Any

from buildmetric.drawing.draft import DRAWING_PROVENANCE, Draft, DraftConflict
from buildmetric.drawing.models import Box, ColumnScheduleRow, DrawingExtraction
from buildmetric.geometry.models import ColumnGeom, FootingGeom
from buildmetric.model.enums import Provenance

#: mm: a drawn size and its schedule may differ by this much before it is a doubt.
SIZE_TOLERANCE_MM = 25
#: What a person sets on footings and columns read from a drawing: kept when read again.
_KEPT = {
    "footings": ("excavation_depth_mm", "label"),
    "columns": ("height_mm", "slab_thickness_mm", "label"),
}
_INSTANCE_KEYS = ("footings", "columns")


def apply_structure(
    model: dict[str, Any],
    ex: DrawingExtraction,
    level: str,
    *,
    replace: bool = False,
    previous_evidence: dict[str, list[Box]] | None = None,
) -> Draft:
    """Returns the updated model (a copy), notes for the reviewer and the evidence boxes (entry
    id or type mark -> where it is on the page)."""
    if ex.kind != "structural":
        raise ValueError("this drawing was read as architectural: read it as structural first")
    if not level or not re.fullmatch(r"[A-Za-z0-9_.-]+", level):
        raise ValueError("level id must be letters, digits, '-', '_' or '.'")
    out = copy.deepcopy(model)
    for key in ("levels", "footing_types", "column_types", *_INSTANCE_KEYS):
        out.setdefault(key, [])
    notes: list[str] = []
    evidence: dict[str, list[Box]] = {}
    level_entry = next((lv for lv in out["levels"] if lv.get("id") == level), None)

    _footing_types(out, ex, notes, evidence)
    tag_map = _column_types(out, ex, level, level_entry, notes, evidence)

    if ex.structure is None:
        notes.append("No footings or columns were read from this drawing (no scale): types only.")
        return Draft(out, notes, evidence)

    earlier = {
        key: [
            e
            for e in out[key]
            if e.get("level") == level and e.get("provenance") in DRAWING_PROVENANCE
        ]
        for key in _INSTANCE_KEYS
    }
    count = sum(len(v) for v in earlier.values())
    if count and not replace:
        raise DraftConflict(
            f"Level {level} already has {count} footing(s) or column(s) read from a drawing. "
            "Applying again replaces them; depths, heights and other values set by hand are "
            "kept where the same entry is read again."
        )
    for key in _INSTANCE_KEYS:
        out[key] = [e for e in out[key] if not any(e is x for x in earlier[key])]
    if count:
        notes.append(f"Replaced {count} footing(s) and column(s) read earlier on {level}.")
    if level_entry is None:
        out["levels"].append({"id": level, "name": level})

    taken = {e["id"] for key in _INSTANCE_KEYS for e in out[key]}
    new = {
        "footings": _footings(out, ex, level, taken, notes, evidence),
        "columns": _columns(out, ex, level, taken, notes, evidence, tag_map=tag_map),
    }
    notes += _carry_over(earlier, new, previous_evidence or {}, evidence)
    for key in _INSTANCE_KEYS:
        out[key] += new[key]
    return Draft(out, notes, evidence)


# ------------------------------------------------------------------------------------------
# Types


def _merge_type(
    types: list[dict[str, Any]], tag: str, read: dict[str, Any], notes: list[str]
) -> dict[str, Any]:
    """The type of this mark with what was read; what was not read (None) is kept."""
    entry = next((t for t in types if t.get("tag") == tag), None)
    if entry is None:
        entry = {"tag": tag}
        types.append(entry)
    changed = [k for k, v in read.items() if v is not None and entry.get(k) not in (None, v)]
    if changed:
        was = ", ".join(f"{k} {entry[k]}" for k in changed)
        notes.append(f"Type {tag}: {was} replaced by the schedule's values.")
    for key, value in read.items():
        if value is not None:
            entry[key] = value
    entry["provenance"] = Provenance.SCHEDULE_TABLE.value
    return entry


def _footing_types(
    out: dict[str, Any], ex: DrawingExtraction, notes: list[str], evidence: dict[str, list[Box]]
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
            _merge_type(out["footing_types"], row.tag, read, notes)
            evidence[row.tag] = [row.bbox]


def _same_column_section(existing: dict[str, Any], read: dict[str, Any]) -> bool:
    dims = ("width_mm", "depth_mm", "diameter_mm")
    has_old = any(existing.get(k) is not None for k in dims)
    has_new = any(read.get(k) is not None for k in dims)
    if has_old and has_new:
        return all(existing.get(k) == read.get(k) for k in dims)
    return True


def _column_types(
    out: dict[str, Any],
    ex: DrawingExtraction,
    level: str,
    level_entry: dict[str, Any] | None,
    notes: list[str],
    evidence: dict[str, list[Box]],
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
            matching = [r for r in found if r.levels and _starts_with_level(r.levels, names)]
            if len(matching) != 1:
                ranges = "; ".join(f"{r.levels}: {_size_text(r)}" for r in found)
                notes.append(
                    f"Column {tag} changes size by floor ({ranges}); none is marked for level "
                    f"{level}: enter its size."
                )
                _merge_type(out["column_types"], tag, {}, notes)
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
        entry = _merge_type(out["column_types"], target_tag, read, notes)
        if row.diameter_mm is not None:
            entry.pop("width_mm", None)
            entry.pop("depth_mm", None)
        elif row.width_mm is not None:
            entry.pop("diameter_mm", None)
        evidence[target_tag] = [row.bbox]
    return tag_map


def _starts_with_level(text: str, names: list[str]) -> bool:
    return any(re.match(rf"\s*{re.escape(n)}\b", text, re.I) for n in names if n)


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
        entries.append(
            {
                "id": entry_id,
                "level": level,
                "type": tag,
                "count": len(members),
                "excavation_depth_mm": None,
                "provenance": Provenance.CAD_GEOMETRY.value,
            }
        )
        evidence[entry_id] = [m.bbox for m in members]
    return entries


def _check_footing_type(
    out: dict[str, Any], tag: str, members: list[FootingGeom], source: str, notes: list[str]
) -> None:
    ftype = next((t for t in out["footing_types"] if t.get("tag") == tag), None)
    drawn = sorted((members[0].length_mm, members[0].breadth_mm))
    if ftype is None:
        out["footing_types"].append(
            {
                "tag": tag,
                "length_mm": members[0].length_mm,
                "breadth_mm": members[0].breadth_mm,
                "depth_mm": None,
                "provenance": Provenance.CAD_GEOMETRY.value,
            }
        )
        notes.append(
            f"Footing {tag} is not in a schedule: its size is taken from the drawing "
            f"({members[0].length_mm} x {members[0].breadth_mm}); enter its depth."
        )
        return
    if ftype.get("length_mm") is None or ftype.get("breadth_mm") is None:
        return
    scheduled = sorted((ftype["length_mm"], ftype["breadth_mm"]))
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
        entries.append(
            {
                "id": entry_id,
                "level": level,
                "type": tag,
                "count": len(members),
                "provenance": Provenance.CAD_GEOMETRY.value,
            }
        )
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
        out["column_types"].append(entry)
        notes.append(f"Column {tag} is not in a schedule: its size is taken from the drawing.")
        return
    if ctype.get("diameter_mm") and first.diameter_mm:
        drawn, scheduled = [first.diameter_mm], [ctype["diameter_mm"]]
    elif ctype.get("width_mm") and ctype.get("depth_mm") and first.width_mm:
        drawn = sorted((first.width_mm, first.depth_mm or 0))
        scheduled = sorted((ctype["width_mm"], ctype["depth_mm"]))
    elif ctype.get("width_mm") or ctype.get("diameter_mm"):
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
) -> None:
    if all(abs(a - b) <= SIZE_TOLERANCE_MM for a, b in zip(drawn, scheduled, strict=True)):
        if (entry.get("review_note") or "").startswith("Drawn"):
            entry.pop("review_note")  # the drawing agrees now
        return
    text = (
        f"Drawn {f' {sep} '.join(map(str, drawn))} on {source} ({len(members)} outline(s)), "
        f"the schedule says {f' {sep} '.join(map(str, scheduled))}: the schedule is used."
    )
    _set_doubt(entry, tag, text, notes)


def _set_doubt(entry: dict[str, Any], tag: str, text: str, notes: list[str]) -> None:
    entry["review_note"] = text
    notes.append(f"Type {tag}: {text} Its lines need review until verified or the note cleared.")


# ------------------------------------------------------------------------------------------


def _carry_over(
    earlier: dict[str, list[dict[str, Any]]],
    new: dict[str, list[dict[str, Any]]],
    old_evidence: dict[str, list[Box]],
    new_evidence: dict[str, list[Box]],
) -> list[str]:
    def place(boxes: list[Box] | None) -> frozenset | None:
        return frozenset(tuple(round(v, 1) for v in b) for b in boxes) if boxes else None

    kept = 0
    for key, entries in new.items():
        by_id = {e["id"]: e for e in earlier[key]}
        by_place = {place(old_evidence.get(e["id"])): e for e in earlier[key]}
        by_place.pop(None, None)
        for entry in entries:
            old = by_id.get(entry["id"]) or by_place.get(place(new_evidence.get(entry["id"])))
            if old is None:
                continue
            carried = False
            for name in _KEPT[key]:
                if old.get(name) is not None and entry.get(name) is None:
                    entry[name] = copy.deepcopy(old[name])
                    carried = True
            if entry.get("type") is None and old.get("type") is not None:
                entry["type"] = old["type"]
                carried = True
            kept += carried
    if kept:
        return [
            f"Kept what was set by hand on {kept} footing(s) or column(s) read again "
            "(excavation depths, heights, slab thicknesses, labels, types chosen); sizes and "
            "counts come from the drawing."
        ]
    return []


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
