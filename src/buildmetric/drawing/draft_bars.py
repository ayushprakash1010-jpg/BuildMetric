"""Bar groups drafted from the reinforcement of structural schedules (``rebar.py``).

A member on the level applied (footings, frame beams and slabs on it; columns on the columns'
level) whose mark has bars in a schedule gets a bar group for each bar callout: n bars, or bars
at a spacing, of a diameter, in the shape the notation means (straight bars; closed stirrups, or
rings on circular columns, for ties), with their segments from the member (``from_member``).

What the schedule does not say stays None, so those bars are MISSING_INFO until a person enters
it: the diameter of a US bar number, the direction of a mesh written without one, the spacing of
ties in zones, the length of extra or cranked bars, and the laps and the bearing of bars that run
on into other members (the main bars of columns, beams and slabs). Footing bars and ties end in
their member: their laps and bearing are 0. Every drafted group has a review note saying what it
was drafted from, so its bars are NEEDS_REVIEW until a person checks them and clears the note.

Applied again, the groups drafted earlier from the drawing are replaced: what the schedule gives
comes from it again (with a note where that changes a value), what a person set that the schedule
does not give is kept, and a note a person cleared stays cleared while the schedule says the
same. Bar groups a person added are never touched, and a member whose bars were drafted from
another drawing keeps those: they are not drafted a second time. Nothing is computed here.
"""

from __future__ import annotations

import copy
import re
from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from buildmetric.drawing.models import (
    BarCallout,
    BeamScheduleRow,
    Box,
    ColumnScheduleRow,
    DrawingExtraction,
    FootingScheduleRow,
    SlabScheduleRow,
)
from buildmetric.model.building import BAR_MEMBER_KEYS
from buildmetric.model.enums import Provenance

_DRAFTED = Provenance.SCHEDULE_TABLE.value
#: Schedule kind -> the model key of its members.
_MEMBERS = {"footing": "footings", "column": "columns", "beam": "frame_beams", "slab": "slabs"}
#: What the schedule gives a group (read again on every application); the rest is a person's.
_READ = ("dia_mm", "per_member", "spacing_mm", "layer")
_WHAT = {
    "straight": "straight bars (the notation gives no shape; hooks and bends are on the sections)",
    "stirrup": "closed ties with two 135 degree hooks",
    "ring": "circular ties (rings) with two 135 degree hooks",
    "crank": "cranked bars: their segments are not in the schedule",
    "extra": "extra bars: their length is not in the schedule",
}

Row = FootingScheduleRow | ColumnScheduleRow | BeamScheduleRow | SlabScheduleRow


def starts_with_level(text: str, names: list[str]) -> bool:
    """A floor range written from this level ("GF TO FF" for GF or Ground Floor)."""
    return any(re.match(rf"\s*{re.escape(n)}\b", text, re.I) for n in names if n)


def earlier_groups(
    model: dict[str, Any],
    ex: DrawingExtraction,
    level: str,
    col_level: str | None,
    previous_evidence: dict[str, list[Box]] | None,
    others: Mapping[str, str] | None = None,
) -> list[dict[str, Any]]:
    """The bar groups applying this drawing again replaces: groups drafted from a schedule (never
    one a person added) on the levels applied that were drafted from this drawing, or on a member
    whose mark this drawing gives bars for (not when another drawing gave them, ``others``), or
    whose member is gone. Those of this drawing on other levels stay."""
    members = {e.get("id") for key in BAR_MEMBER_KEYS for e in model.get(key, [])}
    drafted_for = _barred(model, _rows(ex), level, col_level)
    levels = {level, col_level} - {None}
    previous = previous_evidence or {}
    return [
        g
        for g in model.get("bar_groups") or []
        if g.get("provenance") == _DRAFTED
        and (
            (g.get("id") in previous and g.get("level") in levels)
            or (g.get("member") in drafted_for and g.get("id") not in (others or {}))
            or (g.get("member") not in members and g.get("level") in levels)
        )
    ]


def _barred(
    model: dict[str, Any], rows: dict[str, dict[str, list[Row]]], level: str, col_level: str | None
) -> set[str]:
    """The members on the levels applied whose mark this drawing's schedules give bars for."""
    return {
        entry["id"]
        for kind, entry in _members(model, level, col_level)
        if any(r.reinforcement for r in rows[kind].get(_mark_of(kind, entry, rows, col_level), []))
    }


def draft_bar_groups(
    out: dict[str, Any],
    ex: DrawingExtraction,
    level: str,
    col_level: str | None,
    notes: list[str],
    evidence: dict[str, list[Box]],
    previous_evidence: dict[str, list[Box]] | None,
    others: Mapping[str, str] | None = None,
) -> None:
    """Drafts the bar groups of the members on the levels applied into ``out`` (in place)."""
    rows = _rows(ex)
    any_bars = any(
        r.reinforcement for by_mark in rows.values() for rs in by_mark.values() for r in rs
    )
    earlier = earlier_groups(out, ex, level, col_level, previous_evidence, others)
    if not any_bars and not earlier:
        return
    out["bar_groups"] = [g for g in out.get("bar_groups") or [] if not any(g is e for e in earlier)]
    # Members whose bars another drawing gave: drafting them here too would weigh them twice.
    given: dict[str, set[str]] = defaultdict(set)
    for g in out["bar_groups"]:
        if g.get("provenance") == _DRAFTED and g.get("id") in (others or {}):
            given[g.get("member")].add((others or {})[g["id"]])
    held = sorted(_barred(out, rows, level, col_level) & set(given))
    if held:
        names = ", ".join(sorted({name for m in held for name in given[m]}))
        notes.append(
            f"Kept the bar groups of {', '.join(held)}, drafted from {names}: not drafted again "
            "from this drawing's schedules. If this is a new issue of that drawing, upload it "
            "there as a revision."
        )
    taken = {g["id"] for g in out["bar_groups"] if g.get("id")} | {
        g["id"] for g in earlier if g.get("id")
    }
    # Matched by member, mark (without the diameter, which the schedule may change) and which of
    # that member's groups of that mark it is.
    old_by_key: dict[tuple[Any, Any, int], dict[str, Any]] = {}
    seen: dict[tuple[Any, Any], int] = defaultdict(int)
    for g in earlier:
        pair = (g.get("member"), _base_mark(g.get("mark")))
        old_by_key[(*pair, seen[pair])] = g
        seen[pair] += 1
    seen.clear()
    names = {lv.get("id"): [lv.get("id"), lv.get("name")] for lv in out.get("levels", [])}
    drafted: list[dict[str, Any]] = []
    without: set[str] = set()
    members_with = 0
    kept = 0
    for kind, entry in _members(out, level, col_level):
        mark = _mark_of(kind, entry, rows, col_level)
        if mark is None or entry["id"] in given:
            continue
        row, doubts, skip = _row_for(
            kind, mark, rows[kind].get(mark, []), names.get(entry["level"], [entry["level"]])
        )
        if skip:
            if skip not in notes:
                notes.append(skip)
            continue
        if row is None:
            without.add(mark)
            continue
        members_with += 1
        n = 0
        for callout in row.reinforcement:
            for new, unread in _groups(kind, entry, mark, callout, out, doubts):
                n += 1
                pair = (new["member"], _base_mark(new["mark"]))
                old = old_by_key.pop((*pair, seen[pair]), None)
                seen[pair] += 1
                if old is not None:
                    group = _merge(old, new, unread, notes)
                    kept += 1
                else:
                    new["id"] = _unique(f"{entry['id']}-R{n}", taken)
                    group = new
                drafted.append(group)
                evidence[group["id"]] = [callout.bbox]
    out["bar_groups"] += drafted
    if drafted:
        notes.append(
            f"Drafted {len(drafted)} bar group(s) from the schedules' reinforcement on "
            f"{members_with} member(s). Each has a review note (its bars are NEEDS_REVIEW until "
            "it is cleared); what the schedules do not give is left empty (MISSING_INFO): the "
            "laps and bearing of column, beam and slab bars, directions not written."
        )
    if kept:
        notes.append(
            f"Kept what was set by hand on {kept} bar group(s) drafted earlier (laps, bearing, "
            "shapes, cleared notes); what the schedules give comes from them again."
        )
    if old_by_key:
        gone = ", ".join(sorted(str(g.get("id")) for g in old_by_key.values()))
        notes.append(
            f"Removed bar group(s) drafted earlier that the schedules no longer give: {gone}."
        )
    if any_bars and without:
        notes.append(
            f"No reinforcement in the schedules for {', '.join(sorted(without))}: enter their "
            "bar groups by hand."
        )


# ------------------------------------------------------------------------------------------
# Members and their schedule rows


def _rows(ex: DrawingExtraction) -> dict[str, dict[str, list[Row]]]:
    rows: dict[str, dict[str, list[Row]]] = {kind: defaultdict(list) for kind in _MEMBERS}
    for schedule in ex.structural_schedules:
        for kind, found in (
            ("footing", schedule.footings),
            ("column", schedule.columns),
            ("beam", schedule.beams),
            ("slab", schedule.slabs),
        ):
            for row in found:
                rows[kind][row.tag].append(row)
    return rows


def _members(model: dict[str, Any], level: str, col_level: str | None) -> list[tuple[str, dict]]:
    found: list[tuple[str, dict]] = []
    for kind, key in _MEMBERS.items():
        on = col_level if kind == "column" else level
        if on is None:
            continue
        found += [(kind, e) for e in model.get(key, []) if e.get("level") == on and e.get("id")]
    return found


def _mark_of(
    kind: str, entry: dict[str, Any], rows: dict[str, dict[str, list[Row]]], col_level: str | None
) -> str | None:
    """The schedule mark of a member: its type (footings, columns; a column type scoped to its
    level, C1-FF, is mark C1) or its mark (beams, slabs)."""
    mark = entry.get("type") if kind in ("footing", "column") else entry.get("mark")
    if not mark:
        return None
    if mark not in rows[kind] and kind == "column" and col_level and mark.endswith(f"-{col_level}"):
        base = mark[: -len(col_level) - 1]
        if base in rows[kind]:
            return base
    return mark


def _signature(row: Row) -> tuple:
    return tuple((c.spec, c.role, tuple(c.layers), c.direction) for c in row.reinforcement)


def _written(row: Row) -> str:
    return " + ".join(dict.fromkeys(c.text for c in row.reinforcement)) or "none"


def _row_for(
    kind: str, mark: str, rows: list[Row], names: list[str]
) -> tuple[Row | None, list[str], str | None]:
    """The schedule row whose bars the member gets, doubts about it, and a note when there is
    none to choose (the bars change by floor and no range is this level's)."""
    if not rows:
        return None, [], None
    signatures = list(dict.fromkeys(_signature(r) for r in rows))
    if len(signatures) == 1:
        return (rows[0] if rows[0].reinforcement else None), [], None
    level = names[0] if names else "?"
    ranges = [getattr(r, "levels", None) for r in rows]
    if kind == "column" and any(ranges):
        matching = [
            r for r, rng in zip(rows, ranges, strict=True) if rng and starts_with_level(rng, names)
        ]
        if len({_signature(r) for r in matching}) == 1:
            row = matching[0]
            if row.reinforcement:
                return row, [], None
            return (
                None,
                [],
                f"Column {mark}: the schedule gives no bars for {getattr(row, 'levels', '')}, "
                f"the floor range of level {level}: enter its bar groups.",
            )
        written = "; ".join(
            f"{rng or '?'}: {_written(r)}" for r, rng in zip(rows, ranges, strict=True)
        )
        return (
            None,
            [],
            f"Column {mark}'s reinforcement changes by floor ({written}); none is marked for "
            f"level {level}: enter its bar groups.",
        )
    first = next((r for r in rows if r.reinforcement), None)
    others = "; ".join(f"'{_written(r)}'" for r in rows if r is not first)
    doubt = (
        f"{mark} is in the schedules more than once with other bars ({others}): the first is used."
    )
    return first, [doubt], None


# ------------------------------------------------------------------------------------------
# Groups


@dataclass
class _Info:
    """What drafting needs to know about a member: its plan size (footings, slabs) and whether
    it is circular (columns)."""

    length: int | None = None
    breadth: int | None = None
    circular: bool | None = None


def _info(kind: str, entry: dict[str, Any], model: dict[str, Any]) -> _Info:
    if kind == "footing":
        ftype = next(
            (t for t in model.get("footing_types", []) if t.get("tag") == entry.get("type")), {}
        )
        return _Info(ftype.get("length_mm"), ftype.get("breadth_mm"))
    if kind == "column":
        ctype = next(
            (t for t in model.get("column_types", []) if t.get("tag") == entry.get("type")), None
        )
        if ctype is None or not (ctype.get("diameter_mm") or ctype.get("width_mm")):
            return _Info()
        return _Info(circular=bool(ctype.get("diameter_mm")))
    if kind == "slab":
        return _Info(entry.get("length_mm"), entry.get("breadth_mm"))
    return _Info()


def _groups(
    kind: str,
    entry: dict[str, Any],
    mark: str,
    callout: BarCallout,
    model: dict[str, Any],
    doubts: list[str],
) -> list[tuple[dict[str, Any], set[str]]]:
    """The groups one callout gives a member (both ways: two; top and bottom: two), each with
    the fields the schedule leaves unread (kept from a person when applied again)."""
    info = _info(kind, entry, model)
    directions: list[str | None] = (
        ["length", "breadth"] if callout.direction == "both" else [callout.direction]
    )
    layers: list[str | None] = list(callout.layers) or [None]
    if kind == "column":
        directions, layers = [None], [None]
    elif kind == "beam":
        directions = [None]
    return [
        _group(kind, entry, mark, callout, direction, layer, info, doubts)
        for layer in layers
        for direction in directions
    ]


def _group(
    kind: str,
    entry: dict[str, Any],
    mark: str,
    c: BarCallout,
    direction: str | None,
    layer: str | None,
    info: _Info,
    doubts: list[str],
) -> tuple[dict[str, Any], set[str]]:
    unread: set[str] = set()
    notes = [*c.notes, *doubts]
    label: list[str] = []
    tie = kind in ("column", "beam") and (
        c.role == "tie" or (c.count is None and c.role not in ("main", "extra", "distribution"))
    )
    shape = "straight"
    what = "straight"
    from_member: dict[str, Any] | None = None
    laps: int | None = None
    if tie:
        if kind == "column" and info.circular:
            shape = what = "ring"
        else:
            shape = what = "stirrup"
            if c.ring and info.circular is False:
                notes.append(
                    f"Written as rings, but column type {entry.get('type')} is rectangular."
                )
            if c.legs and c.legs > 2:
                notes.append(f"{c.legs}-legged ties: the outer tie is drafted; add the inner ties.")
        from_member, laps = {"bearing_mm": 0}, 0
        label.append("ties" if kind == "column" else "stirrups")
    else:
        along: str | None = None
        if kind in ("footing", "slab"):
            along, note = _along(direction, c.role, info, kind)
            if note:
                notes.append(note)
            if along is None:
                unread.add("along")
        elif kind == "column":
            along = "height"
        else:
            along = "length"
        ends_inside = kind == "footing"
        laps = 0 if ends_inside else None
        if c.cranked:
            shape = what = "crank"
            label.append("cranked")
        elif c.role == "extra":
            what = "extra"
            label.append("extra")
        else:
            from_member = {"along": along, "bearing_mm": 0 if ends_inside else None}
        if c.role in ("main", "distribution") and kind == "slab":
            label.insert(0, "main" if c.role == "main" else "dist")
        elif kind == "column":
            label.insert(0, "main")
        if layer:
            label.insert(0, layer)
        if kind in ("footing", "slab") and along in ("length", "breadth"):
            label.append("along L" if along == "length" else "along B")
    if c.dia_mm is None:
        unread.add("dia_mm")
    group: dict[str, Any] = {
        "level": entry["level"],
        "member": entry["id"],
        "mark": " ".join([mark, *label, f"{c.dia_mm or '?'}Ø"]),
        "dia_mm": c.dia_mm,
        "shape": shape,
    }
    if from_member is not None:
        group["from_member"] = from_member
    if c.count is not None:
        group["per_member"] = c.count
    elif c.spacing_mm is not None:
        group["spacing_mm"] = c.spacing_mm
    else:
        unread |= {"per_member", "spacing_mm"}
    group["laps"] = laps
    group["layer"] = layer if kind in ("footing", "slab") and layer else "none"
    given = "" if laps == 0 else "; laps and bearing into other members are not given"
    doubt = f" {' '.join(notes)}" if notes else ""
    group["review_note"] = (
        f'From the {kind} schedule, {mark} "{c.text}": {_WHAT[what]}{given}.{doubt} '
        "Check against the drawings, then clear this note."
    )
    group["provenance"] = _DRAFTED
    return group, unread


def _along(
    direction: str | None, role: str | None, info: _Info, kind: str
) -> tuple[str | None, str | None]:
    """The side of a footing or slab the bars run along, from what the schedule says (MAIN and
    DIST of a slab: the short and the long span), and a note on how it was read."""
    if direction in ("length", "breadth"):
        return direction, None
    implied = None
    if direction is None and kind == "slab" and role in ("main", "distribution"):
        direction = "short" if role == "main" else "long"
        implied = f"{'MAIN' if role == 'main' else 'DIST'} read as bars along the {direction} span."
    if direction in ("short", "long"):
        if info.length is None or info.breadth is None or info.length == info.breadth:
            return None, (
                f"Bars along the {direction} side: the {kind} is square or its size is unknown; "
                "set the direction."
            )
        shorter, longer = (
            ("length", "breadth") if info.length < info.breadth else ("breadth", "length")
        )
        return (shorter if direction == "short" else longer), implied
    return None, (
        "The schedule gives no direction for these bars: set it (along L or B), and add the "
        "other direction if they run both ways."
    )


def _merge(
    old: dict[str, Any], new: dict[str, Any], unread: set[str], notes: list[str]
) -> dict[str, Any]:
    """A group drafted again: the schedule's values (but a value the schedule leaves unread
    keeps what a person entered), everything else as the person left it. A cleared note stays
    cleared unless the schedule now says something else."""
    merged = copy.deepcopy(old)
    changed: list[str] = []
    for key in _READ:
        if key in unread and old.get(key) is not None:
            continue
        value, was = new.get(key), old.get(key)
        if value == was:
            continue
        if was is not None:
            changed.append(f"{key} {was}")
        if value is None:
            merged.pop(key, None)
        else:
            merged[key] = value
    along = (new.get("from_member") or {}).get("along")
    member_spec = merged.get("from_member")
    if along is not None and isinstance(member_spec, dict) and member_spec.get("along") != along:
        if member_spec.get("along") is not None:
            changed.append(f"along {member_spec['along']}")
        member_spec["along"] = along
    merged["mark"] = new["mark"]
    merged["provenance"] = _DRAFTED
    if changed or old.get("review_note"):
        merged["review_note"] = new["review_note"]
    else:
        merged.pop("review_note", None)  # cleared by a person, and the schedule says the same
    if changed:
        notes.append(
            f"Bar group {old.get('id')}: {', '.join(changed)} replaced by the schedule's values."
        )
    return merged


def _base_mark(mark: Any) -> str:
    """A drafted group's mark without its diameter ("C1 main 16Ø" -> "C1 main")."""
    return re.sub(r"\s+(?:\d+|\?)Ø$", "", str(mark or ""))


def _unique(base: str, taken: set[str]) -> str:
    candidate, n = base, 2
    while candidate in taken:
        candidate, n = f"{base}-{n}", n + 1
    taken.add(candidate)
    return candidate
