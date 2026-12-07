"""Turns a DrawingExtraction into draft building-model entries.

The draft is a plain dict in the building-model layout. Values the drawing does not give are
left as None (a window's unknown sill, an unnamed room, an untagged opening), so the strict model
refuses the draft until a human fills them in, instead of a default slipping through.

With wall geometry, rooms come from the closed spaces (identical rooms grouped, with Nos), walls
from the wall bands, and each opening knows its host wall and the rooms on either side. Without
it, rooms come from size labels and openings from tag counts, and a human assigns the rooms.
Nothing read is dropped: labels outside every space and tags without an opening still become
entries, with a note.
"""

from __future__ import annotations

import copy
import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from buildmetric.drawing.models import Box, DrawingExtraction, RoomLabel
from buildmetric.geometry.models import SpaceGeom
from buildmetric.model.enums import Provenance

#: Entities created from a drawing carry one of these; re-applying a drawing replaces them.
DRAWING_PROVENANCE = {
    Provenance.CAD_TEXT.value,
    Provenance.SCHEDULE_TABLE.value,
    Provenance.CAD_GEOMETRY.value,
}
_ENTITY_KEYS = ("rooms", "openings", "walls")
#: Label and drawn size may differ by this much (mm) before the difference is pointed out.
_SIZE_TOLERANCE = 30
#: A size label this many times larger than its closed space probably names a group of rooms.
_GROUP_LABEL_RATIO = 1.5
#: mm: a notch in a space no deeper than this in one direction (a pier, a column, a cupboard, a
#: wall offset) is a feature of its walls; one deeper in both directions is part of the space's
#: shape (the missing corner of an L-shaped hall). As thick as the thickest wall read.
_WALL_FEATURE_MM = 460


class DraftConflict(ValueError):
    """Applying the drawing would replace entities read earlier from a drawing."""


@dataclass
class Draft:
    model: dict[str, Any]
    notes: list[str]
    #: Entity id (room, opening, wall, opening-type tag) -> where it is on the page (points).
    evidence: dict[str, list[Box]] = field(default_factory=dict)


def apply_extraction(
    model: dict[str, Any], ex: DrawingExtraction, level: str, *, replace: bool = False
) -> Draft:
    """Returns the updated model (a copy), notes for the reviewer and the evidence boxes."""
    if not level or not re.fullmatch(r"[A-Za-z0-9_.-]+", level):
        raise ValueError("level id must be letters, digits, '-', '_' or '.'")
    out = copy.deepcopy(model)
    notes: list[str] = []
    for key in ("levels", "opening_types", *_ENTITY_KEYS):
        out.setdefault(key, [])

    previous = [
        e
        for key in _ENTITY_KEYS
        for e in out[key]
        if e.get("level") == level and e.get("provenance") in DRAWING_PROVENANCE
    ]
    if previous and not replace:
        raise DraftConflict(
            f"Level {level} already has {len(previous)} room/opening/wall entries read from a "
            "drawing. Applying again replaces them, including any edits made to them."
        )
    if previous:
        for key in _ENTITY_KEYS:
            out[key] = [
                e
                for e in out[key]
                if not (e.get("level") == level and e.get("provenance") in DRAWING_PROVENANCE)
            ]
        notes.append(f"Replaced {len(previous)} entries read earlier from a drawing on {level}.")

    if level not in {lv.get("id") for lv in out["levels"]}:
        out["levels"].append({"id": level, "name": level})
        notes.append(f"Added level {level}: enter its plaster and brick heights.")

    evidence: dict[str, list[Box]] = {}
    notes += _merge_opening_types(out, ex, evidence)
    taken = {e.get("id") for key in _ENTITY_KEYS for e in out[key]}
    if ex.geometry is not None:
        built = _from_geometry(ex, level, taken, evidence)
    else:
        built = _from_labels(ex, level, taken, evidence)
    rooms, openings, walls, more_notes = built
    out["rooms"] += rooms
    out["openings"] += openings
    out["walls"] += walls
    notes += more_notes

    unnamed = sum(1 for r in rooms if r["name"] is None)
    if unnamed:
        notes.append(f"{unnamed} room group(s) have no name: enter one.")
    untyped = sum(o["count"] for o in openings if o["type"] is None)
    if untyped:
        notes.append(f"{untyped} opening(s) have no tag: choose their type.")
    return Draft(out, notes, evidence)


# -- opening types ------------------------------------------------------------------------------


def _merge_opening_types(
    model: dict[str, Any], ex: DrawingExtraction, evidence: dict[str, list[Box]]
) -> list[str]:
    notes = []
    existing = {t.get("tag"): t for t in model["opening_types"]}
    added = 0
    for row in ex.schedule_rows:
        evidence.setdefault(row.tag, []).append(row.bbox)
        entry = {
            "tag": row.tag,
            "kind": row.kind.value if row.kind else None,
            "width_mm": row.width_mm,
            "height_mm": row.height_mm,
            "sill_mm": row.sill_mm,
            "provenance": Provenance.SCHEDULE_TABLE.value,
        }
        old = existing.get(row.tag)
        if old is None:
            model["opening_types"].append(entry)
            existing[row.tag] = entry
            added += 1
            continue
        differs = [
            k for k in ("kind", "width_mm", "height_mm", "sill_mm") if old.get(k) != entry[k]
        ]
        if differs:
            drawing = ", ".join(f"{k}={entry[k]}" for k in differs)
            notes.append(f"Opening type {row.tag} kept as entered; the schedule says {drawing}.")
    if added:
        notes.append(f"Added {added} opening type(s) from the schedule.")
    return notes


# -- from labels and tags only ------------------------------------------------------------------


def _from_labels(ex: DrawingExtraction, level: str, taken: set[Any], evidence):
    rooms = _label_rooms(ex.rooms, level, taken, evidence)
    openings = []
    for tag, count in ex.tag_counts().items():
        entry = _opening_entry(_unique(f"{level}-{tag}", taken), tag, level, count, [], None)
        entry["provenance"] = Provenance.CAD_TEXT.value
        openings.append(entry)
        evidence[entry["id"]] = [h.bbox for h in ex.tags if h.tag == tag]
    notes = [
        f"Added {len(rooms)} room group(s) from {len(ex.rooms)} size label(s) and "
        f"{len(openings)} opening group(s) from {len(ex.tags)} tag(s)."
    ]
    if openings:
        notes.append(
            "No wall geometry was read: for each opening, choose the room(s) on either side "
            "and the wall thickness; enter the walls for brickwork."
        )
    return rooms, openings, [], notes


def _label_rooms(
    labels: list[RoomLabel], level: str, taken: set[Any], evidence: dict[str, list[Box]]
) -> list[dict[str, Any]]:
    groups: dict[tuple, list[RoomLabel]] = {}
    for label in labels:
        groups.setdefault((label.name, label.length_mm, label.breadth_mm), []).append(label)
    entries = []
    for (name, length, breadth), members in sorted(groups.items(), key=_group_order):
        entry = _room_entry(_room_id(level, name, length, breadth, taken), level, name)
        entry.update(length_mm=length, breadth_mm=breadth, count=len(members))
        entry["provenance"] = Provenance.CAD_TEXT.value
        entries.append(entry)
        evidence[entry["id"]] = [m.bbox for m in members]
    return entries


# -- from wall geometry -------------------------------------------------------------------------


def _from_geometry(ex: DrawingExtraction, level: str, taken: set[Any], evidence):
    g = ex.geometry
    assert g is not None
    notes: list[str] = []

    # Rooms: one entry per group of identical spaces.
    groups: dict[tuple, list[SpaceGeom]] = {}
    shared: list[int] = []  # labels in a space with other labels
    for space in g.spaces:
        if len(space.labels) > 1:
            shared += space.labels
            continue
        groups.setdefault(_space_key(space, ex.rooms), []).append(space)
    entry_of: dict[str, str] = {}  # space id -> room entry id
    rooms = []
    for key, members in sorted(groups.items(), key=_group_order):
        name, length, breadth, edges, cutouts = key
        entry = _room_entry(_room_id(level, name, length, breadth, taken), level, name)
        entry.update(length_mm=length, breadth_mm=breadth, count=len(members))
        if edges:
            entry["wall_lengths_mm"] = list(edges)
            entry["cutouts"] = [{"length_mm": a, "breadth_mm": b} for a, b in cutouts]
        rooms.append(entry)
        evidence[entry["id"]] = [m.bbox for m in members]
        for m in members:
            entry_of[m.id] = entry["id"]
        _room_notes(entry, members, ex.rooms, notes)

    placed = {i for s in g.spaces for i in s.labels}
    loose = [lb for i, lb in enumerate(ex.rooms) if i not in placed or i in shared]
    if loose:
        label_rooms = _label_rooms(loose, level, taken, evidence)
        rooms += label_rooms
        notes.append(
            f"{len(loose)} room label(s) are outside every closed space or share one with "
            f"another label; {len(label_rooms)} room group(s) were made from the labels alone "
            "(their openings need rooms chosen by hand)."
        )

    walls = []
    wall_id: dict[str, str] = {}
    for w in g.walls:
        entry = {
            "id": _unique(f"{level}-{w.id}", taken),
            "level": level,
            "description": w.description,
            "length_mm": w.length_mm,
            "thickness_mm": w.thickness_mm,
            "provenance": Provenance.CAD_GEOMETRY.value,
        }
        wall_id[w.id] = entry["id"]
        walls.append(entry)
        evidence[entry["id"]] = [w.bbox]

    # Openings: grouped by type, rooms and host wall.
    opening_groups: dict[tuple, list] = {}
    unresolved = 0
    for o in g.openings:
        ids = [entry_of.get(s) for s in o.spaces]
        if None in ids or not ids:
            spaces: tuple[str, ...] = ()
            unresolved += 1
        else:
            # The same group on both sides (two identical rooms) is listed twice.
            spaces = tuple(sorted(ids))  # type: ignore[arg-type]
        key = (o.tag, spaces, wall_id.get(o.wall) if o.wall else None, o.thickness_mm)
        opening_groups.setdefault(key, []).append(o)
    openings = []
    matched = Counter(o.tag for o in g.openings if o.tag)
    for (tag, spaces, host, thickness), members in sorted(
        opening_groups.items(), key=lambda kv: (kv[0][0] or "~", kv[0][1], kv[0][2] or "")
    ):
        entry = _opening_entry(
            _unique(f"{level}-{tag or 'UNTAGGED'}", taken),
            tag,
            level,
            len(members),
            list(spaces),
            host,
        )
        if host is None:
            entry["wall_thickness_mm"] = thickness
        openings.append(entry)
        boxes = [m.bbox for m in members]
        boxes += [ex.tags[m.tag_hit].bbox for m in members if m.tag_hit is not None]
        evidence[entry["id"]] = boxes

    # Tags with no opening found keep their count, without rooms.
    for tag, count in ex.tag_counts().items():
        left = count - matched.get(tag, 0)
        if left > 0:
            entry = _opening_entry(
                _unique(f"{level}-{tag}-UNPLACED", taken), tag, level, left, [], None
            )
            entry["provenance"] = Provenance.CAD_TEXT.value
            openings.append(entry)
            used = {o.tag_hit for o in g.openings if o.tag_hit is not None}
            evidence[entry["id"]] = [
                h.bbox for i, h in enumerate(ex.tags) if h.tag == tag and i not in used
            ]
            notes.append(
                f"{left} {tag} tag(s) have no opening found in the walls; entry "
                f"{entry['id']} needs its rooms and wall chosen by hand."
            )

    notes.insert(
        0,
        f"Added {len(rooms)} room group(s) from {len(g.spaces)} closed space(s), {len(walls)} "
        f"wall(s) and {len(openings)} opening group(s) from {len(g.openings)} opening(s) found "
        "in the walls.",
    )
    if unresolved:
        notes.append(
            f"{unresolved} opening(s) could not be given their rooms (no closed space on either "
            "side, or a space beside them holds several room labels); choose them by hand."
        )
    notes.append(
        "Check each wall's material and height, and set the finishes of each room. Walls are "
        "split at junctions as drawn; the corner squares go to the horizontal walls."
    )
    return rooms, openings, walls, notes


def _label_is_outline(space: SpaceGeom, label: RoomLabel) -> bool:
    """The size label gives the whole outline of the space (e.g. an L-shaped hall's overall
    size), rather than the clear size of its main rectangle: it matches the overall size, and
    the space lacks a part of it larger than a wall feature. A room notched only by piers,
    columns or cupboards keeps its written size (its notches are pointed out)."""
    shaped = space.cutouts_mm is None or any(
        min(cutout) > _WALL_FEATURE_MM for cutout in space.cutouts_mm
    )
    return (
        shaped
        and abs(space.length_mm - label.length_mm) <= _SIZE_TOLERANCE
        and abs(space.breadth_mm - label.breadth_mm) <= _SIZE_TOLERANCE
    )


def _space_key(space: SpaceGeom, labels: list[RoomLabel]) -> tuple:
    label = labels[space.label] if space.label is not None else None
    if space.open_mm:
        # Open on a side: measured as drawn, its wall lengths leaving the open stretches out.
        return (
            label.name if label else None,
            space.length_mm,
            space.breadth_mm,
            tuple(space.edges_mm),
            tuple(space.cutouts_mm or ()),
        )
    if label is not None and (space.rectangular or not _label_is_outline(space, label)):
        # Written dimensions govern; differences (recesses, column notches) are noted.
        return (label.name, label.length_mm, label.breadth_mm, (), ())
    if space.rectangular:
        return (None, space.length_mm, space.breadth_mm, (), ())
    cutouts = tuple(space.cutouts_mm or ())
    return (
        label.name if label else None,
        space.length_mm,
        space.breadth_mm,
        tuple(space.edges_mm),
        cutouts,
    )


def _room_notes(entry, members: list[SpaceGeom], labels: list[RoomLabel], notes: list[str]):
    first = members[0]
    label = labels[first.label] if first.label is not None else None
    if first.open_mm:
        notes.append(
            f"{entry['id']} is open on {len(first.open_mm)} stretch(es) "
            f"({' + '.join(str(v) for v in first.open_mm)} mm) along edge or boundary lines: "
            "there is no wall there, so its wall lengths leave them out and no wall finish is "
            "measured on them."
        )
    if (
        first.rectangular
        and label is not None
        and (
            abs(first.length_mm - label.length_mm) > _SIZE_TOLERANCE
            or abs(first.breadth_mm - label.breadth_mm) > _SIZE_TOLERANCE
        )
    ):
        notes.append(
            f"{entry['id']}: the label says {label.length_mm} x {label.breadth_mm}, the "
            f"drawing measures {first.length_mm} x {first.breadth_mm}; the label was used."
        )
    label_m2 = label.length_mm * label.breadth_mm / 1e6 if label is not None else 0.0
    if label is not None and label_m2 > _GROUP_LABEL_RATIO * first.area_m2:
        notes.append(
            f"{entry['id']}: the label {label.length_mm} x {label.breadth_mm} ({label_m2:.3f} m2) "
            f"is much larger than the closed space it sits in ({first.area_m2:.3f} m2). It may "
            "name a group of rooms (e.g. a toilet block): check that no area is counted twice."
        )
    if not first.rectangular and label is not None and not _label_is_outline(first, label):
        notes.append(
            f"{entry['id']}: the label {label.length_mm} x {label.breadth_mm} "
            f"({label_m2:.3f} m2) was used. The closed space as drawn is not a plain rectangle "
            f"({first.length_mm} x {first.breadth_mm} overall, {first.area_m2:.3f} m2): check "
            "for recesses, cupboards, piers or column notches to add or deduct."
        )
        return
    if not first.rectangular:
        if first.cutouts_mm is None:
            notes.append(
                f"{entry['id']} is not rectangular and has sloping or curved sides: its "
                "cut-outs could not be found; enter them so the floor and ceiling are not "
                "overstated."
            )
            entry.pop("cutouts", None)
        else:
            notes.append(
                f"{entry['id']} is not rectangular: measured as {entry['length_mm']} x "
                f"{entry['breadth_mm']} less {len(first.cutouts_mm)} cut-out(s), with its "
                "wall lengths as drawn."
            )


# -- entries ------------------------------------------------------------------------------------


def _room_entry(entry_id: str, level: str, name: str | None) -> dict[str, Any]:
    return {
        "id": entry_id,
        "level": level,
        "name": name,
        "count": 1,
        "finishes": {},
        "provenance": Provenance.CAD_GEOMETRY.value,
    }


def _opening_entry(
    entry_id: str, tag: str | None, level: str, count: int, spaces: list[str], wall: str | None
) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "id": entry_id,
        "type": tag,
        "level": level,
        "count": count,
        "spaces": spaces,
        "provenance": Provenance.CAD_GEOMETRY.value,
    }
    if wall:
        entry["wall"] = wall
    return entry


def _group_order(kv):
    name, length, breadth = kv[0][0], kv[0][1], kv[0][2]
    return (name or "", -length, -breadth, str(kv[0][3:]))  # unnamed first: they need a name


def _room_id(level: str, name: str | None, length: int, breadth: int, taken: set[Any]) -> str:
    return _unique(f"{level}-{_slug(name or 'UNNAMED')}-{length}x{breadth}", taken)


def _slug(text: str) -> str:
    return re.sub(r"[^A-Z0-9]+", "-", text.upper()).strip("-") or "X"


def _unique(base: str, taken: set[Any]) -> str:
    candidate, n = base, 2
    while candidate in taken:
        candidate, n = f"{base}-{n}", n + 1
    taken.add(candidate)
    return candidate
