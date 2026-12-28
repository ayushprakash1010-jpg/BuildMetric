"""Turns a DrawingExtraction into draft building-model entries.

The draft is a plain dict in the building-model layout. Values the drawing does not give are
left as None (a window's unknown sill, an unnamed room, an untagged opening), so the strict model
refuses the draft until a human fills them in, instead of a default slipping through.

With wall geometry, rooms come from the closed spaces (identical rooms grouped, with Nos), walls
from the wall bands, and each opening knows its host wall and the rooms on either side. Without
it, rooms come from size labels and openings from tag counts, and a human assigns the rooms.
Nothing read is dropped: labels outside every space and tags without an opening still become
entries, with a note.

Edits a person made on the drawing are part of the reading (a space named or marked open to the
sky, an opening tagged D4P "like D4"). Applying a drawing again replaces the entries read from it
before, but keeps what a person set on them (finishes, heights, materials, sill finishes) where
the same entry is read again, by id or by its place on the drawing. A size, count or type a person
changed is kept too: each entry holds what the drawing gave it (``as_read``, ``model/hand.py``),
and where the drawing says something else now a review note asks. Entries read from another
drawing (``others``: a wing of the same floor on a sheet of its own) are never replaced, and a
sheet with nothing to place on a level (a schedule alone) replaces nothing.
"""

from __future__ import annotations

import copy
import re
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from buildmetric.drawing.models import Box, DrawingExtraction, RoomLabel
from buildmetric.drawing.patterns import tag_order
from buildmetric.geometry.models import SpaceGeom
from buildmetric.model import hand
from buildmetric.model import notes as review_notes
from buildmetric.model.enums import Provenance
from buildmetric.model.repeat import follow_ids

#: Entities created from a drawing carry one of these; re-applying a drawing replaces them.
DRAWING_PROVENANCE = {
    Provenance.CAD_TEXT.value,
    Provenance.SCHEDULE_TABLE.value,
    Provenance.CAD_GEOMETRY.value,
}
#: Minimum thickness/width (page points) a thin or small entity box gets when matching
#: across drawing revisions (~280 mm at 1:100), so hairline beams and openings still overlap
#: after a small shift. A reading tolerance (not a measurement rule).
PLACE_MIN_EXTENT_PT = 8.0
#: Minimum box-set intersection-over-union for a shifted or resized entity to match the earlier
#: one on re-apply.
PLACE_OVERLAP_MIN = 0.30
#: If a runner-up overlap score is within this share of the winner (below an exact match),
#: refuse to guess.
_PLACE_AMBIGUITY_RATIO = 0.85

_ENTITY_KEYS = ("rooms", "openings", "walls", "external_faces")
#: Fields a person sets on an entry read from a drawing, kept when the drawing is applied again.
_KEPT_FIELDS = {
    "rooms": (
        "finishes",
        "extra_lines",
        "plaster_height_mm",
        "skirting_height_mm",
        "dado_height_mm",
        "label",
    ),
    "walls": ("height_mm", "material", "count"),
    "openings": ("sill_finish",),
    "external_faces": (
        "finish",
        "paint_finish",
        "height_mm",
        "description",
        "steps",
        "gables",
        "gable_only",
    ),
}
#: Entries whose ids are numbered in reading order: on a revision the same id may be another one.
_POSITIONAL_IDS = ("walls", "external_faces")
#: Label and drawn size may differ by this much (mm) before the difference is pointed out.
_SIZE_TOLERANCE = 30
#: A size label this many times larger than its closed space probably names a group of rooms.
_GROUP_LABEL_RATIO = 1.5
#: mm: a notch in a space no deeper than this in one direction (a pier, a column, a cupboard, a
#: wall offset) is a feature of its walls; one deeper in both directions is part of the space's
#: shape (the missing corner of an L-shaped hall). As thick as the thickest wall read.
_WALL_FEATURE_MM = 460


class DraftConflict(ValueError):
    """Applying the drawing would replace entities read earlier from it (or from a drawing that
    is not recorded), or add its own beside another drawing's: a person is asked first."""


@dataclass
class Draft:
    model: dict[str, Any]
    notes: list[str]
    #: Entity id (room, opening, wall, opening-type tag) -> where it is on the page (points).
    evidence: dict[str, list[Box]] = field(default_factory=dict)


@dataclass
class Earlier:
    """The entries read from drawings on a level before, by the drawing each was read from."""

    #: Read from the drawing applied now: replaced by what it reads now.
    mine: list[dict[str, Any]]
    #: Read from a drawing nobody recorded (it was deleted, or an older BuildMetric applied it).
    unknown: list[dict[str, Any]]
    #: Read from another drawing (its name -> how many): never touched.
    others: Counter[str]
    #: Copied from another floor and read from no drawing: never touched either.
    copies: int = 0
    #: Where such copies stay: the level, and the floor(s) repeated on it.
    repeated: tuple[str, str] | None = None

    @property
    def beside(self) -> bool:
        """Whether entries stay that this drawing's are added beside, unless they are its own."""
        return bool(self.others or (self.copies and not self.mine))


def by_owner(
    entries: list[dict[str, Any]],
    mine: Mapping[str, Any] | None,
    others: Mapping[str, str] | None,
) -> Earlier:
    """Sorts entries by the drawing they were read from. ``mine``: the ids read from the drawing
    applied now. ``others``: entry id -> the name of the other drawing it was read from; None
    when nobody keeps that (a direct call): then no entry's drawing is known."""
    if others is None:
        return Earlier([], list(entries), Counter())
    out = Earlier([], [], Counter())
    for e in entries:
        if e.get("id") in (mine or {}):
            out.mine.append(e)
        elif e.get("id") in others:
            out.others[others[e["id"]]] += 1
        else:
            out.unknown.append(e)
    return out


def copies_stay(
    earlier: Earlier, model: dict[str, Any], level: str, entries: list[dict[str, Any]]
) -> None:
    """Counts the entries of ``level`` that were copied from another floor (``model/repeat.py``)
    and are not this drawing's: they are as much on the level as those read from a drawing."""
    mine = {id(e) for e in (*earlier.mine, *earlier.unknown)}
    copies = [e for e in entries if e.get("copy_of") and id(e) not in mine]
    earlier.copies += sum(1 for e in copies if e.get("provenance") not in DRAWING_PROVENANCE)
    if copies:
        of = next((lv for lv in model["levels"] if lv.get("id") == level), {})
        sources = [str(r.get("level")) for r in of.get("repeats") or []]
        earlier.repeated = (level, _and(sources) or "another floor")


def conflict_text(
    where: str, what: str, kept: str, earlier: Earlier, *, recorded: bool, extra: str = ""
) -> str:
    """The question before applying: what of the level is replaced, and what stays."""
    mine, unknown = len(earlier.mine), len(earlier.unknown)
    level, repeated = earlier.repeated or (where, "")
    own = (
        f"{level} was repeated from {repeated}. If this is the drawing of {level} itself, cancel "
        f"and take the copies out first (delete {level} on the Levels & heights tab: what is on "
        "it goes too)."
    )
    if not (mine or unknown or earlier.others or extra):
        return (
            f"{own} It has {earlier.copies} {what} copied from there: they stay, and what this "
            "drawing shows is added beside them, so whatever is shown twice is measured twice."
        )
    named = sorted(earlier.others)
    source = ["this drawing"] if mine else []
    if unknown:
        source.append(
            "a drawing that is not recorded (it was deleted, or an older BuildMetric applied it)"
            if recorded
            else "a drawing"
        )
    total = mine + unknown + sum(earlier.others.values())
    drawings = _and([*source, *named]) or "a drawing"
    text = f"Level {where} already has {total} {what} read from {drawings}{extra}."
    if mine or unknown or extra:
        if earlier.others or (mine and unknown):
            parts = [f"the {mine} read from this drawing"] if mine else []
            parts += [f"the {unknown} whose drawing is not recorded"] if unknown else []
            goes = _and(parts) or "the bar group(s)"
        else:
            goes = "them"
        again = "Applying again" if mine or not recorded else "Applying"
        text += f" {again} replaces {goes}; {kept}"
    if earlier.others:
        stays = _and([f"the {earlier.others[name]} read from {name}" for name in named])
        if mine:
            text += f" {stays[0].upper()}{stays[1:]} stay as they are."
        else:
            if len(named) == 1 and not unknown and not extra:
                stays = "they"
            text += (
                f" {stays[0].upper()}{stays[1:]} stay, and what this drawing shows is added "
                "beside them. If it shows the same part of the building (a new issue of that "
                "drawing), cancel and upload it there as a revision: otherwise that part is "
                "measured twice."
            )
            if earlier.repeated:
                text += f" {own}"
    return text


def _and(parts: list[str]) -> str:
    return " and ".join([", ".join(parts[:-1]), *parts[-1:]] if len(parts) > 1 else parts)


def _shows_a_level(ex: DrawingExtraction) -> bool:
    """Whether the reading has anything to place on a level (a sheet of schedules has not)."""
    g = ex.geometry
    return bool(ex.rooms or ex.tags or (g and (g.spaces or g.openings or g.walls or g.external)))


def apply_extraction(
    model: dict[str, Any],
    ex: DrawingExtraction,
    level: str,
    *,
    replace: bool = False,
    previous_evidence: dict[str, list[Box]] | None = None,
    others: Mapping[str, str] | None = None,
    same_reading: bool = False,
) -> Draft:
    """Returns the updated model (a copy), notes for the reviewer and the evidence boxes.

    ``previous_evidence`` (entry id -> page boxes, as stored when the drawing was applied
    before) says which entries were read from this drawing, and finds the earlier entry of an
    entry read again under another id (a room named on the drawing since). ``others`` (entry id
    -> the name of the other drawing it was read from) are never replaced. Without ``others``,
    which drawing gave an entry is not known: every entry read from a drawing on the level is
    replaced. ``replace``: a person was asked (``DraftConflict`` says what happens).
    ``same_reading``: the drawing reads as it did when it was applied here before
    (``hand.carry``)."""
    if not level or not re.fullmatch(r"[A-Za-z0-9_.-]+", level):
        raise ValueError("level id must be letters, digits, '-', '_' or '.'")
    out = copy.deepcopy(model)
    notes: list[str] = []
    for key in ("levels", "opening_types", *_ENTITY_KEYS):
        out.setdefault(key, [])

    owned = by_owner(
        [
            e
            for key in _ENTITY_KEYS
            for e in out[key]
            if e.get("level") == level and e.get("provenance") in DRAWING_PROVENANCE
        ],
        previous_evidence,
        others,
    )
    if not _shows_a_level(ex):
        # A sheet of schedules: nothing is added, so only this drawing's own earlier entries go.
        owned.unknown, owned.others = [], Counter()
    else:
        there = [e for key in _ENTITY_KEYS for e in out[key] if e.get("level") == level]
        copies_stay(owned, out, level, there)
    previous = [*owned.mine, *owned.unknown]
    if (previous or owned.beside) and not replace:
        raise DraftConflict(
            conflict_text(
                level,
                "entries (rooms, openings, walls, external faces)",
                "finishes, heights, sizes and other values set by hand are kept where the same "
                "entry is read again.",
                owned,
                recorded=others is not None,
            )
        )
    earlier: dict[str, list[dict[str, Any]]] = {key: [] for key in _ENTITY_KEYS}
    if previous:
        for key in _ENTITY_KEYS:
            earlier[key] = [e for e in out[key] if any(e is x for x in previous)]
            out[key] = [e for e in out[key] if not any(e is x for x in previous)]
        notes.append(f"Replaced {len(previous)} entries read earlier from a drawing on {level}.")
    if owned.others:
        stay = _and([f"{n} read from {name}" for name, n in sorted(owned.others.items())])
        notes.append(f"Kept the entries of other drawings on {level}: {stay}.")

    if level not in {lv.get("id") for lv in out["levels"]}:
        out["levels"].append({"id": level, "name": level})
        notes.append(f"Added level {level}: enter its plaster and brick heights.")

    evidence: dict[str, list[Box]] = {}
    notes += _merge_opening_types(out, ex, evidence, same_reading)
    taken = {e.get("id") for key in _ENTITY_KEYS for e in out[key]}
    notes += _like_types(out, ex)
    if ex.geometry is not None:
        built = _from_geometry(ex, level, taken, evidence)
    else:
        built = _from_labels(ex, level, taken, evidence)
    rooms, openings, walls, faces, more_notes = built
    new = {"rooms": rooms, "openings": openings, "walls": walls, "external_faces": faces}
    for key, entries in new.items():
        for entry in entries:
            hand.record(key, entry)
    out["rooms"] += rooms
    out["openings"] += openings
    out["walls"] += walls
    out["external_faces"] += faces
    notes += more_notes
    if previous:
        notes += _carry_over(
            out, earlier, new, previous_evidence or {}, evidence, same_reading=same_reading
        )
    if not out["external_faces"]:
        del out["external_faces"]

    unnamed = sum(1 for r in rooms if r["name"] is None)
    if unnamed:
        notes.append(f"{unnamed} room group(s) have no name: enter one.")
    untyped = sum(o["count"] for o in openings if o["type"] is None)
    if untyped:
        notes.append(f"{untyped} opening(s) have no tag: choose their type.")
    return Draft(out, notes, evidence)


# -- opening types ------------------------------------------------------------------------------


def _merge_opening_types(
    model: dict[str, Any],
    ex: DrawingExtraction,
    evidence: dict[str, list[Box]],
    same_reading: bool,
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
            hand.record("opening_types", entry)
            model["opening_types"].append(entry)
            existing[row.tag] = entry
            added += 1
            continue
        hand.renew("opening_types", old, entry, same_reading=same_reading)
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
    return rooms, openings, [], [], notes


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
    not_rooms = {s.id for s in g.spaces if s.kind != "room"}
    for space in g.spaces:
        if space.kind != "room":
            continue
        if len(space.labels) > 1 and not _named_by_hand(space):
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
        review_notes.add(entry, review_notes.join(*(m.review_note for m in members)))
        rooms.append(entry)
        evidence[entry["id"]] = [m.bbox for m in members]
        for m in members:
            entry_of[m.id] = entry["id"]
        _room_notes(entry, members, ex.rooms, notes)

    placed = {i for s in g.spaces for i in s.labels}
    loose = [lb for i, lb in enumerate(ex.rooms) if i not in placed or i in shared]
    if not_rooms:
        notes.append(
            f"{len(not_rooms)} space(s) were marked on the drawing as not rooms (shafts, voids) "
            "or open to the sky (ducts, light wells): they are not measured as rooms."
        )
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
    faces_of: dict[str, tuple[str, ...]] = {}
    for x in g.external:
        for o_id in x.openings:
            faces_of[o_id] = (*faces_of.get(o_id, ()), x.id)
    for o in g.openings:
        # Spaces that are not rooms (a duct open to the sky) are not the opening's rooms.
        ids = [entry_of.get(s) for s in o.spaces if s not in not_rooms]
        if None in ids or (not ids and not (o.spaces or faces_of.get(o.id))):
            spaces: tuple[str, ...] = ()
            unresolved += 1
        else:
            # The same group on both sides (two identical rooms) is listed twice.
            spaces = tuple(sorted(ids))  # type: ignore[arg-type]
        host = wall_id.get(o.wall) if o.wall else None
        key = (o.tag, spaces, host, o.thickness_mm, faces_of.get(o.id, ()))
        opening_groups.setdefault(key, []).append(o)
    openings = []
    opening_of: dict[str, str] = {}  # opening geometry id -> entry id
    for (tag, spaces, host, thickness, _), members in sorted(
        opening_groups.items(), key=lambda kv: (kv[0][0] or "~", kv[0][1], kv[0][2] or "", kv[0][4])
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
        review_notes.add(entry, review_notes.join(*(m.review_note for m in members)))
        openings.append(entry)
        boxes = [m.bbox for m in members]
        boxes += [ex.tags[m.tag_hit].bbox for m in members if m.tag_hit is not None]
        evidence[entry["id"]] = boxes
        for m in members:
            opening_of[m.id] = entry["id"]

    # Tags with no opening found keep their count, without rooms. A tag given to an opening is
    # placed, also where a person tagged the opening otherwise; so is the tag of an opening a
    # person removed.
    used = {o.tag_hit for o in g.openings if o.tag_hit is not None} | set(g.dismissed_tags)
    left_over = Counter(h.tag for i, h in enumerate(ex.tags) if i not in used)
    for tag, left in sorted(left_over.items(), key=lambda kv: tag_order(kv[0])):
        if left > 0:
            entry = _opening_entry(
                _unique(f"{level}-{tag}-UNPLACED", taken), tag, level, left, [], None
            )
            entry["provenance"] = Provenance.CAD_TEXT.value
            openings.append(entry)
            evidence[entry["id"]] = [
                h.bbox for i, h in enumerate(ex.tags) if h.tag == tag and i not in used
            ]
            by_hand = sum(1 for o in g.openings if o.tag == tag and o.tag_hit is None)
            notes.append(
                f"{left} {tag} tag(s) have no opening found in the walls; entry "
                f"{entry['id']} needs its rooms and wall chosen by hand."
                + (
                    f" {by_hand} opening(s) were tagged {tag} on the drawing by hand: if this tag "
                    f"is theirs, delete {entry['id']}, or they are counted twice."
                    if by_hand
                    else ""
                )
            )

    faces = []
    for x in g.external:
        entry = {
            "id": _unique(f"{level}-{x.id}", taken),
            "level": level,
            "description": "Outside faces" if x.kind == "outside" else f"Faces round {x.around}",
            "length_mm": x.length_mm,
            "openings": list(dict.fromkeys(opening_of[o] for o in x.openings if o in opening_of)),
            "provenance": Provenance.CAD_GEOMETRY.value,
        }
        faces.append(entry)
        evidence[entry["id"]] = [x.bbox]
    if faces:
        lengths = " + ".join(str(f["length_mm"]) for f in faces)
        notes.append(
            f"Added {len(faces)} external face outline(s) ({lengths} mm along the walls) with "
            "the openings in them: give each the finish of an external plaster item, and the "
            "level its external height."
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
    return rooms, openings, walls, faces, notes


def _named_by_hand(space: SpaceGeom) -> bool:
    return any(n.startswith("Named ") and "by hand" in n for n in space.notes)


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
    # The space's name: its label's, or one a person gave it on the drawing.
    label = labels[space.label] if space.label is not None else None
    if space.open_mm:
        # Open on a side: measured as drawn, its wall lengths leaving the open stretches out.
        return (
            space.name,
            space.length_mm,
            space.breadth_mm,
            tuple(space.edges_mm),
            tuple(space.cutouts_mm or ()),
        )
    if label is not None and (space.rectangular or not _label_is_outline(space, label)):
        # Written dimensions govern; differences (recesses, column notches) are noted.
        return (space.name, label.length_mm, label.breadth_mm, (), ())
    if space.rectangular:
        return (space.name, space.length_mm, space.breadth_mm, (), ())
    cutouts = tuple(space.cutouts_mm or ())
    return (
        space.name,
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


def _like_types(model: dict[str, Any], ex: DrawingExtraction) -> list[str]:
    """Opening types for tags given on the drawing "like" a schedule type (D4P like D4): the
    same kind and size, entered by a person, until the schedule or a person says otherwise."""
    notes = []
    types = {t.get("tag"): t for t in model["opening_types"]}
    for edit in ex.edits:
        like = getattr(edit, "like", None)
        tag = getattr(edit, "tag", None)
        if not like or not tag or tag in types:
            continue
        source = types.get(like)
        if source is None:
            notes.append(f"Opening type {tag} was given like {like}, which is not a type yet.")
            continue
        entry = {k: v for k, v in source.items() if k not in ("tag", "provenance", "as_read")}
        entry = {"tag": tag, **entry, "provenance": Provenance.USER_INPUT.value}
        model["opening_types"].append(entry)
        types[tag] = entry
        notes.append(
            f"Added opening type {tag} with the size of {like} (tagged on the drawing, {edit.id}); "
            "change its size if it differs."
        )
    return notes


def _place_key(boxes: list[Box] | None) -> frozenset[tuple[float, float, float, float]] | None:
    return frozenset(tuple(round(v, 1) for v in b) for b in boxes) if boxes else None


def _effective_box(box: Box) -> Box:
    x0, y0, x1, y1 = (
        min(box[0], box[2]),
        min(box[1], box[3]),
        max(box[0], box[2]),
        max(box[1], box[3]),
    )
    if x1 - x0 < PLACE_MIN_EXTENT_PT:
        cx = (x0 + x1) / 2
        x0, x1 = cx - PLACE_MIN_EXTENT_PT / 2, cx + PLACE_MIN_EXTENT_PT / 2
    if y1 - y0 < PLACE_MIN_EXTENT_PT:
        cy = (y0 + y1) / 2
        y0, y1 = cy - PLACE_MIN_EXTENT_PT / 2, cy + PLACE_MIN_EXTENT_PT / 2
    return (x0, y0, x1, y1)


def _box_iou(a: Box, b: Box) -> float:
    ax0, ay0, ax1, ay1 = _effective_box(a)
    bx0, by0, bx1, by1 = _effective_box(b)
    ix0, iy0 = max(ax0, bx0), max(ay0, by0)
    ix1, iy1 = min(ax1, bx1), min(ay1, by1)
    if ix1 <= ix0 or iy1 <= iy0:
        return 0.0
    inter = (ix1 - ix0) * (iy1 - iy0)
    union = (ax1 - ax0) * (ay1 - ay0) + (bx1 - bx0) * (by1 - by0) - inter
    return inter / union if union > 0 else 0.0


def _set_overlap(old_boxes: list[Box], new_boxes: list[Box]) -> float:
    """Average matched-box IoU across two entity box lists, 0.0 when no box pair meets the
    overlap threshold."""
    if not old_boxes or not new_boxes:
        return 0.0
    pairs = sorted(
        (
            (iou, i, j)
            for i, a in enumerate(old_boxes)
            for j, b in enumerate(new_boxes)
            if (iou := _box_iou(a, b)) >= PLACE_OVERLAP_MIN
        ),
        key=lambda t: (-t[0], t[1], t[2]),
    )
    used_a: set[int] = set()
    used_b: set[int] = set()
    total = 0.0
    for iou, i, j in pairs:
        if i not in used_a and j not in used_b:
            used_a.add(i)
            used_b.add(j)
            total += iou
    return total / max(len(old_boxes), len(new_boxes))


def _same_place(old_boxes: list[Box] | None, new_boxes: list[Box] | None) -> bool:
    """Whether two entries are at the same place by their boxes: true when either has none."""
    if not old_boxes or not new_boxes:
        return True
    if _place_key(old_boxes) == _place_key(new_boxes):
        return True
    return _set_overlap(old_boxes, new_boxes) >= PLACE_OVERLAP_MIN


def _touching(old_boxes: list[Box] | None, new_boxes: list[Box] | None) -> bool:
    """Whether any box of one overlaps any box of the other at all."""
    return any(_box_iou(a, b) > 0 for a in old_boxes or [] for b in new_boxes or [])


def match_by_place(
    earlier: list[dict[str, Any]],
    entries: list[dict[str, Any]],
    old_evidence: dict[str, list[Box]],
    new_evidence: dict[str, list[Box]],
    *,
    positional_ids: bool = False,
) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    """Pairs earlier draft entries with newly read entries one-to-one: first by exact id, then
    by exact evidence boxes, then by unique overlap within the reading tolerance
    (``PLACE_OVERLAP_MIN``) so slightly moved entities keep their user values across drawing
    revisions without false-matching far or ambiguous moves.

    ``positional_ids``: the ids are numbered in reading order (walls ``W3``, external faces
    ``X2``), so on a revision the same id can name another entity. An id then pairs at once
    only where the two places agree (or one has no boxes recorded); otherwise only when
    neither entry was paired by place and their boxes still touch (a wall moved a little),
    never across the drawing."""
    matched: list[tuple[dict[str, Any], dict[str, Any]]] = []
    used_old: set[int] = set()
    used_new: set[int] = set()
    held: list[tuple[int, int]] = []  # positional ids at places that disagree

    # 1. Exact id.
    old_by_id = {e["id"]: idx for idx, e in enumerate(earlier) if e.get("id")}
    for ni, entry in enumerate(entries):
        oi = old_by_id.get(entry.get("id"))
        if oi is None or oi in used_old:
            continue
        if positional_ids and not _same_place(
            old_evidence.get(earlier[oi]["id"]), new_evidence.get(entry["id"])
        ):
            held.append((oi, ni))
            continue
        matched.append((earlier[oi], entry))
        used_old.add(oi)
        used_new.add(ni)

    # 2. Exact box set (e.g. a room renamed at the same geometry).
    by_place: dict[frozenset[tuple[float, float, float, float]], int | None] = {}
    for oi, old in enumerate(earlier):
        if oi in used_old:
            continue
        pk = _place_key(old_evidence.get(old.get("id", "")))
        if pk is not None:
            by_place[pk] = None if pk in by_place else oi
    for ni, entry in enumerate(entries):
        if ni in used_new:
            continue
        pk = _place_key(new_evidence.get(entry.get("id", "")))
        oi = by_place.get(pk) if pk is not None else None
        if oi is not None and oi not in used_old:
            matched.append((earlier[oi], entry))
            used_old.add(oi)
            used_new.add(ni)

    # 3. Overlap within reading tolerance (deterministic descending score, ambiguity check).
    scores: dict[tuple[int, int], float] = {}
    for oi, old in enumerate(earlier):
        if oi in used_old:
            continue
        old_boxes = old_evidence.get(old.get("id", ""))
        if not old_boxes:
            continue
        for ni, entry in enumerate(entries):
            if ni in used_new:
                continue
            new_boxes = new_evidence.get(entry.get("id", ""))
            if not new_boxes:
                continue
            score = _set_overlap(old_boxes, new_boxes)
            if score >= PLACE_OVERLAP_MIN:
                scores[(oi, ni)] = score

    ranked = sorted(scores.items(), key=lambda kv: (-kv[1], kv[0][0], kv[0][1]))
    for (oi, ni), best in ranked:
        if oi in used_old or ni in used_new:
            continue
        if best < 0.99:
            alt_old = max(
                (
                    s
                    for (o2, n2), s in scores.items()
                    if n2 == ni and o2 != oi and o2 not in used_old
                ),
                default=0.0,
            )
            alt_new = max(
                (
                    s
                    for (o2, n2), s in scores.items()
                    if o2 == oi and n2 != ni and n2 not in used_new
                ),
                default=0.0,
            )
            if max(alt_old, alt_new) >= _PLACE_AMBIGUITY_RATIO * best:
                continue
        matched.append((earlier[oi], entries[ni]))
        used_old.add(oi)
        used_new.add(ni)

    # 4. A positional id whose place moved a little, where nothing else took either entry.
    for oi, ni in held:
        if oi in used_old or ni in used_new:
            continue
        if _touching(old_evidence.get(earlier[oi]["id"]), new_evidence.get(entries[ni]["id"])):
            matched.append((earlier[oi], entries[ni]))
            used_old.add(oi)
            used_new.add(ni)

    return matched


def _carry_over(
    model: dict[str, Any],
    earlier: dict[str, list[dict[str, Any]]],
    new: dict[str, list[dict[str, Any]]],
    old_evidence: dict[str, list[Box]],
    new_evidence: dict[str, list[Box]],
    *,
    same_reading: bool = False,
) -> list[str]:
    """Keeps what a person set on the entries read before (``_KEPT_FIELDS``, and the sizes,
    counts and types changed by hand) in the same entries read again, found by id, exact boxes,
    or overlapping place on a revision; references to an entry whose id changed are updated."""
    kept = 0
    pairs = {
        key: match_by_place(
            earlier[key],
            entries,
            old_evidence,
            new_evidence,
            positional_ids=key in _POSITIONAL_IDS,
        )
        for key, entries in new.items()
    }
    renamed: dict[str, str] = {
        old["id"]: entry["id"]
        for found in pairs.values()
        for old, entry in found
        if old["id"] != entry["id"]
    }
    ids = {
        "spaces": {e.get("id") for e in model.get("rooms", [])},
        "wall": {e.get("id") for e in model.get("walls", [])},
        "openings": {e.get("id") for e in model.get("openings", [])},
    }
    said = HandNotes()
    # Entries just read name each other by their new ids: only what was entered before (and
    # steps carried from an earlier face, which name earlier openings) is renamed below.
    fresh = {id(e) for entries in new.values() for e in entries}
    carried_steps: list[dict[str, Any]] = []
    for key, found in pairs.items():
        said.lost(earlier[key], found)
        for old, entry in found:
            carried = False
            for name in _KEPT_FIELDS[key]:
                if old.get(name) not in (None, False, {}, []) and old.get(name) != entry.get(name):
                    entry[name] = copy.deepcopy(old[name])
                    carried = True
                    if name == "steps":
                        carried_steps += entry["steps"]
            if old.get("copy_of"):  # still the copy of that floor's entry
                entry["copy_of"] = old["copy_of"]
            before = copy.deepcopy(old)
            hand.rename(key, before, renamed)
            for name in hand.REFERENCES.get(key, ()):
                # Rooms, a wall or openings chosen by hand that are gone: the drawing's again.
                chosen = before.get(name) or []
                if not set([chosen] if isinstance(chosen, str) else chosen) <= ids[name]:
                    before[name] = copy.deepcopy(entry["as_read"][name])
            changed = hand.carry(key, before, entry, same_reading=same_reading)
            carried |= bool(changed.kept or changed.conflicts)
            _carry_note(key, old, entry, changed.note)
            said.add(entry["id"], changed)
            kept += carried
    follow_ids(model, renamed)
    for beam in model.get("beams", []):
        beam["room"] = renamed.get(beam.get("room"), beam.get("room"))
    for op in model.get("openings", []):
        if id(op) in fresh:
            continue
        op["spaces"] = op.get("spaces", [])
        hand.rename("openings", op, renamed)
    steps = list(carried_steps)
    for face in model.get("external_faces", []):
        if id(face) in fresh:
            continue
        face["openings"] = face.get("openings", [])
        hand.rename("external_faces", face, renamed)
        steps += face.get("steps", [])
    for step in steps:
        step["openings"] = [renamed.get(o, o) for o in step.get("openings", [])]
    notes = []
    if kept:
        notes.append(
            f"Kept what was set by hand on {kept} entr(y/ies) read again (finishes, heights, "
            "materials, sill finishes, names and tags left empty by the drawing, sizes and counts "
            "changed); every other size and count comes from the drawing."
        )
    notes += said.notes()
    if renamed:
        notes.append(
            f"{len(renamed)} entr(y/ies) were read again under a new id (e.g. a room named on "
            "the drawing); references to them were updated."
        )
    return notes


@dataclass
class HandNotes:
    """What applying did with the values changed by hand, for the person who applies."""

    kept: list[str] = field(default_factory=list)
    asked: list[str] = field(default_factory=list)
    gone: list[str] = field(default_factory=list)

    def add(self, name: str, carried: hand.Carried) -> None:
        if carried.kept:
            self.kept.append(f"{name}: {', '.join(carried.kept)}")
        if carried.note:
            self.asked.append(f"{name}: {', '.join([*carried.conflicts, *carried.not_known])}")

    def lost(
        self,
        earlier: list[dict[str, Any]],
        found: list[tuple[dict[str, Any], dict[str, Any]]],
    ) -> None:
        """Entries changed by hand that were not read again: their values go with them."""
        for old in earlier:
            if not any(old is x for x, _ in found) and (text := hand.by_hand_text(old)):
                self.gone.append(f"{old.get('id')}: {text}")

    def notes(self) -> list[str]:
        out = []
        if self.kept:
            out.append(f"Changed by hand, and kept: {'; '.join(self.kept)}.")
        if self.asked:
            out.append(
                f"To decide (each has a review note): {'; '.join(self.asked)}. Their lines are "
                "NEEDS_REVIEW until the note is cleared."
            )
        if self.gone:
            out.append(
                "Not read again, so what was changed by hand on them is gone (the model before is "
                f"in the history): {'; '.join(self.gone)}."
            )
        return out


def _carry_note(
    key: str, old: dict[str, Any], entry: dict[str, Any], decide: str | None = None
) -> None:
    """The review note of an entry read again. A doubt about the drawing's own reading (a name
    or tag read by AI) comes from the reading; it stays cleared when a person cleared it and the
    reading says the same of as many rooms or openings (one more, read by AI, is a new doubt).
    Every other doubt of the earlier entry is kept with its values, and ``decide`` (what a
    person has to decide about the values changed by hand) added."""
    read = entry.pop("review_note", None)
    said = {"rooms": "name", "openings": "type"}.get(key)
    if (
        read
        and said
        and all(hand.as_drawn(old, k) == hand.as_drawn(entry, k) for k in (said, "count"))
        and not review_notes.from_drawing(old.get("review_note"))
    ):
        read = None
    had = review_notes.kept(old.get("review_note"))
    note = review_notes.join(read, hand.without_note(had) if decide else had, decide)
    if note:
        entry["review_note"] = note


def _unique(base: str, taken: set[Any]) -> str:
    candidate, n = base, 2
    while candidate in taken:
        candidate, n = f"{base}-{n}", n + 1
    taken.add(candidate)
    return candidate
