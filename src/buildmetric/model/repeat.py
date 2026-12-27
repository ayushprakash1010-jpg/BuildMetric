"""A finished floor repeated on another level (a typical floor), and what changed on it since.

Every floor gets entries of its own, never a multiplier: each is measured line by line on its own
level, so that one room of one floor can be changed, verified or revised without the others. A
copy names the entry it was made from (``copy_of``); the level keeps marks of what the floor was
then (``Level.repeats``), by which a change made there later is found (``changed_since``).

Works on plain data, finished or not. Which copies stand on a drawing as their entry does
(``follow``) is decided in ``app/repeat.py``, where the drawings applied are known.
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any, get_args

from pydantic_core import PydanticUndefined

from buildmetric.model import hand, notes
from buildmetric.model.building import BAR_MEMBER_KEYS, ProjectModel
from buildmetric.model.enums import Provenance
from buildmetric.model.floors import ON_LEVEL, counted, in_words, listed, on_level, rows

#: What of a floor can be repeated, by part. Footings carry the building once: they, the beams
#: cast on the ground and their bars are never repeated.
PARTS: dict[str, tuple[str, ...]] = {
    "floor": ("rooms", "openings", "walls", "external_faces", "beams"),
    "frame": (
        "columns",
        "frame_beams",
        "slabs",
        "staircases",
        "extra_height_areas",
        "bar_groups",
    ),
}
#: The lines typed for BOQ items on the floor.
LINES = "lines"
ALL_PARTS = (*PARTS, LINES)

HEIGHTS = ("plaster_height_mm", "brick_height_mm", "external_height_mm", "storey_height_mm")
#: The heights as a person reads them.
HEIGHT_NAMES = {
    "plaster_height_mm": "plaster",
    "brick_height_mm": "brickwork",
    "external_height_mm": "outside",
    "storey_height_mm": "storey",
}

#: Fields that name entries of another list.
_NAMING: dict[str, dict[str, str]] = {
    "openings": {"spaces": "rooms", "wall": "walls"},
    "external_faces": {"openings": "openings"},
    "beams": {"room": "rooms"},
    "bar_groups": {"member": "members"},
}
#: Where a copy came from, not what it is.
_NOT_CONTENT = {"id", "level", "provenance", "as_read", "copy_of", "review_note"}
#: Words a drawing gives with an entry (a wall's place on the grid), written anew whenever it is
#: applied and not kept in ``as_read``: they measure nothing.
_WORDS = {
    "walls": {"description"},
    "frame_beams": {"description", "mark"},
    "slabs": {"description", "mark"},
    "bar_groups": {"mark"},
}
_DRAWN = {
    Provenance.CAD_TEXT.value,
    Provenance.CAD_GEOMETRY.value,
    Provenance.SCHEDULE_TABLE.value,
}
#: Lists of types: their tags and the entries' ids are kept apart, as places on drawings are.
_TYPES = ("opening_types", "footing_types", "column_types")


# -- what is copied --------------------------------------------------------------------------------


def of_parts(
    model: Mapping[str, Any], level: str, parts: Iterable[str]
) -> dict[str, list[dict[str, Any]]]:
    """The entries on a level that repeating those parts copies, or replaces, by list."""
    here = on_level(model, level)
    found = {key: here[key] for part in parts if part in PARTS for key in PARTS[part]}
    if "frame_beams" in found:
        found["frame_beams"] = [b for b in found["frame_beams"] if not b.get("on_ground")]
        members = {e.get("id") for key in BAR_MEMBER_KEYS if key in found for e in found[key]}
        found["bar_groups"] = [
            g for g in found["bar_groups"] if g.get("member") is None or g["member"] in members
        ]
    return found


def typed_lines(model: Mapping[str, Any], level: str) -> dict[str, list[dict[str, Any]]]:
    """The lines typed for BOQ items on a level, by item."""
    found = {
        str(item.get("code")): [
            ln
            for ln in item.get("extra_lines") or []
            if isinstance(ln, dict) and ln.get("level") == level
        ]
        for item in rows(model, "boq_items")
    }
    return {code: lines for code, lines in found.items() if lines}


def left_out(model: Mapping[str, Any], level: str, parts: Collection[str]) -> list[str]:
    """What is on the level and is not repeated, in words."""
    here = on_level(model, level)
    out = []
    if "frame" in parts:
        ground = [b for b in here["frame_beams"] if b.get("on_ground")]
        copied = {id(g) for g in of_parts(model, level, ("frame",))["bar_groups"]}
        bars = [g for g in here["bar_groups"] if id(g) not in copied]
        not_copied = [
            in_words({"footings": here["footings"]}),
            f"{counted(len(ground), 'beam')} cast on the ground" if ground else "",
            f"{counted(len(bars), 'bar group')} of those" if bars else "",
        ]
        if any(not_copied):
            out.append(f"Not repeated: {listed([x for x in not_copied if x])}.")
    if LINES in parts:
        codes = [
            str(item.get("code"))
            for item in rows(model, "boq_items")
            if any(
                isinstance(ln, dict) and ln.get("level") == level
                for ln in item.get("derived") or []
            )
        ]
        if codes:
            out.append(
                f"Not repeated: the lines of {_items(codes)} that take the total of another "
                "item. That total has the new floors in it already."
            )
    return out


def _items(codes: list[str]) -> str:
    return f"item{'' if len(codes) == 1 else 's'} {listed(codes)}"


def selecting(
    model: Mapping[str, Any], source: str, target: str
) -> list[tuple[dict[str, Any], str | None]]:
    """The BOQ items that measure only some levels, the floor repeated among them and not the
    target, each with why it should not measure the target too (None: it should).

    It should not where another item measures the same on the target and not on the floor repeated:
    the two split it by level. Items that measure one floor together (a shutter and its fittings)
    do so on its copy."""
    items = rows(model, "boq_items")
    found = []
    for item in items:
        only = _listed(item, "levels")
        if source not in only or target in only:
            continue
        there = [
            str(other.get("code"))
            for other in items
            if other is not item
            and target in _listed(other, "levels")
            and source not in _listed(other, "levels")
            and _same_measured(model, item, other)
        ]
        measure = "measures" if len(there) == 1 else "measure"
        why = f"{_items(there)} {measure} the same on {target} already" if there else None
        found.append((item, why))
    return found


#: Calculators that measure nothing of a floor by themselves.
_NOT_MEASURING = ("manual", "derived", "not_measured")


def _same_measured(
    model: Mapping[str, Any], one: Mapping[str, Any], other: Mapping[str, Any]
) -> bool:
    """Whether two items measure something alike, in whole or in part, each with its further
    parts (``also``)."""
    steel = one.get("calculator") == other.get("calculator") == "reinforcement"
    if one.get("unit") != other.get("unit") and not steel:  # steel in MT or in Kg is one steel
        return False
    return any(_share(model, a, b) for a in _parts(one) for b in _parts(other))


def _parts(item: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    also = item.get("also")
    return [item, *(p for p in also if isinstance(p, dict))] if isinstance(also, list) else [item]


def _share(model: Mapping[str, Any], a: Mapping[str, Any], b: Mapping[str, Any]) -> bool:
    if a.get("calculator") in _NOT_MEASURING or a.get("calculator") != b.get("calculator"):
        return False
    if any((a.get(k) or None) != (b.get(k) or None) for k in _ONE_OF):
        return False
    if a.get("calculator") == "openings":
        return bool(_tags(model, a) & _tags(model, b))
    if a.get("material") and b.get("material") and a["material"] != b["material"]:
        return False
    # No list is every one of them.
    lists = [(_listed(a, k), _listed(b, k)) for k in ("thickness_mm", "diameters")]
    return all(not one or not other or one & other for one, other in lists)


#: What an item measures one of, or none.
_ONE_OF = ("finish", "frame_mm", "per_leaf", "same_as")


def _listed(item: Mapping[str, Any], key: str) -> set[str]:
    return {str(x) for x in item[key]} if isinstance(item.get(key), list) else set()


def _tags(model: Mapping[str, Any], item: Mapping[str, Any]) -> set[str]:
    """The tags of the openings an item measures, those of its kinds among them."""
    kinds = _listed(item, "kinds")
    types = rows(model, "opening_types")
    return _listed(item, "tags") | {str(t.get("tag")) for t in types if t.get("kind") in kinds}


# -- repeating -------------------------------------------------------------------------------------


@dataclass
class Repeated:
    model: dict[str, Any]
    #: List of the model -> id on the floor repeated -> id of its copy.
    ids: dict[str, dict[str, str]]
    #: What on the floor is not repeated, in words.
    left: list[str] = field(default_factory=list)


def repeat_level(
    model: Mapping[str, Any],
    source: str,
    target: str,
    *,
    at: str,
    parts: Collection[str] = ALL_PARTS,
    name: str | None = None,
    after: str | None = None,
    items: Collection[str] | None = None,
    follow: Collection[str] = (),
) -> Repeated:
    """The model (a copy) with what is on ``source`` on ``target`` too, in entries of its own.

    What of those parts is on ``target`` gives way (whoever calls asks first). A target the model
    does not have is added after ``after`` (else the source), with the source's heights; one it
    has keeps its own and takes those it lacks. ``items``: the BOQ items whose choice of levels
    ``target`` joins; None: every one that names the source, but where another item measures the
    same there. ``follow``: the entries (ids) whose copies stand on the drawing they were read
    from; any other copy claims no drawing."""
    out = copy.deepcopy(dict(model))
    copied = copy.deepcopy(of_parts(model, source, parts))
    _clear(out, target, parts)
    levels = rows(out, "levels")
    heights = _heights(out, levels, source, target, name, after)

    new: dict[str, dict[str, str]] = {key: {} for key in copied}
    taken = {str(e.get("id")) for key in ON_LEVEL for e in rows(out, key)}
    taken |= {str(t.get("tag")) for key in _TYPES for t in rows(out, key)}
    entries: list[tuple[str, dict[str, Any]]] = [(k, e) for k in copied for e in copied[k]]
    for key, entry in entries:
        if entry.get("id") is None:
            continue  # not finished: its copy is not either
        old = str(entry["id"])
        entry["id"] = _copy_id(old, source, target, taken)
        entry["copy_of"] = old
        new[key].setdefault(old, entry["id"])
    members = {k: v for key in BAR_MEMBER_KEYS for k, v in new.get(key, {}).items()}
    names = {**new, "members": members}
    for key, entry in entries:
        if "level" in entry:
            entry["level"] = target
        for holder in (entry, entry.get("as_read") or {}, *(entry.get("steps") or [])):
            _rename(key, holder, names)
        if key == "columns":
            _type_of_floor(out, entry, source, target)
        if entry.get("copy_of") not in follow:
            entry.pop("as_read", None)
            if entry.get("provenance") in _DRAWN:
                entry["provenance"] = Provenance.USER_INPUT.value
        out.setdefault(key, []).append(entry)
    if LINES in parts:
        for item in rows(out, "boq_items"):
            lines = item.get("extra_lines") or []
            same = [ln for ln in lines if isinstance(ln, dict) and ln.get("level") == source]
            if same:
                item["extra_lines"] = lines + [
                    {**copy.deepcopy(ln), "level": target} for ln in same
                ]
    join = (
        {id(item) for item, why in selecting(out, source, target) if why is None}
        if items is None
        else {id(i) for i, _ in selecting(out, source, target) if str(i.get("code")) in items}
    )
    for item in rows(out, "boq_items"):
        if id(item) in join:
            place = after if after in item["levels"] else source
            item["levels"].insert(item["levels"].index(place) + 1, target)
    _mark(out, model, source, target, parts, follow, at, heights)
    return Repeated(out, new, left_out(model, source, parts))


def _clear(model: dict[str, Any], level: str, parts: Collection[str]) -> None:
    for key, entries in of_parts(model, level, parts).items():
        gone = {id(e) for e in entries}
        if gone:
            model[key] = [e for e in model[key] if id(e) not in gone]
    if LINES in parts:
        for item in rows(model, "boq_items"):
            lines = item.get("extra_lines")
            if lines:
                item["extra_lines"] = [
                    ln for ln in lines if not (isinstance(ln, dict) and ln.get("level") == level)
                ]


def _heights(
    model: dict[str, Any],
    levels: list[dict[str, Any]],
    source: str,
    target: str,
    name: str | None,
    after: str | None,
) -> bool:
    """Gives the target the heights it lacks, a level of its own where there is none. Whether its
    heights are the source's now."""
    of = next(lv for lv in levels if lv.get("id") == source)
    to = next((lv for lv in levels if lv.get("id") == target), None)
    if to is None:
        to = {"id": target, "name": name or target}
        if of.get("provenance"):
            to["provenance"] = of["provenance"]
        place = next(i for i, lv in enumerate(model["levels"]) if lv is of)
        for i, lv in enumerate(model["levels"]):
            if after is not None and isinstance(lv, dict) and lv.get("id") == after:
                place = i
        model["levels"].insert(place + 1, to)
    lacks = [h for h in HEIGHTS if to.get(h) is None and of.get(h) is not None]
    for h in lacks:
        to[h] = of[h]
    if lacks:
        notes.add(to, of.get("review_note"))
    return all(to.get(h) == of.get(h) for h in HEIGHTS)


def _copy_id(old: str, source: str, target: str, taken: set[str]) -> str:
    """The id of a copy: the source's at the start gives way to the target's, as the entries read
    from a drawing are named."""
    base = f"{target}-{old.removeprefix(f'{source}-')}"
    found, n = base, 2
    while found in taken:
        found, n = f"{base}-{n}", n + 1
    taken.add(found)
    return found


def _type_of_floor(model: dict[str, Any], column: dict[str, Any], source: str, target: str) -> None:
    """A column whose mark has a type of its own on the target ("C1-2F", as a schedule by floors is
    drafted) takes that type."""
    tag = str(column.get("type") or "").removesuffix(f"-{source}")
    own = f"{tag}-{target}"
    if tag and any(t.get("tag") == own for t in rows(model, "column_types")):
        for holder in (column, column.get("as_read") or {}):
            if holder.get("type") is not None:
                holder["type"] = own


def _rename(key: str, holder: dict[str, Any], names: Mapping[str, Mapping[str, str]]) -> None:
    for name, of in _NAMING.get(key, {}).items():
        value, new = holder.get(name), names.get(of) or {}
        if isinstance(value, list):
            holder[name] = [new.get(v, v) for v in value]
        elif value is not None:
            holder[name] = new.get(value, value)


def follow_ids(model: dict[str, Any], renamed: Mapping[str, str]) -> None:
    """Entries read again under another id: the copies made of them, and the marks kept of them,
    name the new one."""
    for key in ON_LEVEL:
        for entry in rows(model, key):
            if entry.get("copy_of") in renamed:
                entry["copy_of"] = renamed[entry["copy_of"]]
    for level in rows(model, "levels"):
        for repeat in level.get("repeats") or []:
            for key, marks in (repeat.get("entries") or {}).items():
                repeat["entries"][key] = {renamed.get(k, k): v for k, v in marks.items()}


# -- what changed since ----------------------------------------------------------------------------


def _mark(
    out: dict[str, Any],
    model: Mapping[str, Any],
    source: str,
    target: str,
    parts: Collection[str],
    follow: Collection[str],
    at: str,
    heights: bool,
) -> None:
    """Keeps on the target what the source was; what an earlier repeat of the same parts kept
    gives way."""
    to = next(lv for lv in rows(out, "levels") if lv.get("id") == target)
    of = next(lv for lv in rows(model, "levels") if lv.get("id") == source)
    now = {
        key: {str(e["id"]): _mark_of(key, e, e["id"] in follow) for e in entries if e.get("id")}
        for key, entries in of_parts(model, source, parts).items()
    }
    lines = typed_lines(model, source) if LINES in parts else {}
    made: dict[str, Any] = {"level": source, "at": at, "entries": now}
    if heights:
        made["heights"] = _hash({h: of.get(h) for h in HEIGHTS})
    if LINES in parts:
        made["lines"] = {code: _hash(_plain(x)) for code, x in lines.items()}
    kept = []
    for before in to.get("repeats") or []:
        left = {k: v for k, v in (before.get("entries") or {}).items() if k not in now}
        if before.get("level") == source:
            made["entries"] = {**left, **made["entries"]}
            if LINES not in parts and before.get("lines"):
                made["lines"] = before["lines"]
        elif any(left.values()):
            kept.append({**before, "entries": left})
    to["repeats"] = [*kept, made]


@dataclass
class Changed:
    """What of a floor is not as it was when it was repeated on ``target``."""

    target: str
    level: str
    at: str
    #: The floor is not in the model any more.
    gone: bool = False
    heights: bool = False
    #: (list, id on the floor) of entries whose copies are not alike; entries that are gone and
    #: still have a copy; entries added since.
    changed: list[tuple[str, str]] = field(default_factory=list)
    removed: list[tuple[str, str]] = field(default_factory=list)
    added: list[tuple[str, str]] = field(default_factory=list)
    lines: list[str] = field(default_factory=list)
    #: The copies of the changed and the removed ones.
    copies: list[str] = field(default_factory=list)
    #: Marks of what is there now: the same change is told once.
    marks: list[str] = field(default_factory=list)

    def __bool__(self) -> bool:
        return bool(self.heights or self.changed or self.removed or self.added or self.lines)


def changed_since(model: Mapping[str, Any], drawn: Mapping[str, Collection[str]]) -> list[Changed]:
    """For each floor repeated on a level, what was changed on it since, and is not alike on that
    level. ``drawn``: level -> the entries of the model read from a drawing that is recorded as
    applied to that level: what such a drawing gives is brought up to date by applying it."""
    found = []
    levels = {lv.get("id"): lv for lv in rows(model, "levels")}
    for target, level in levels.items():
        here = on_level(model, str(target))
        for repeat in level.get("repeats") or []:
            out = Changed(str(target), str(repeat.get("level")), str(repeat.get("at") or ""))
            entries = {
                key: {str(e["copy_of"]): e for e in here[key] if e.get("copy_of")}
                for key in repeat.get("entries") or {}
                if key in here
            }
            if not any(
                old in entries.get(key, {})
                for key, marks in (repeat.get("entries") or {}).items()
                for old in marks
            ) and not repeat.get("lines"):
                continue  # nothing of it is left on the level
            of = levels.get(repeat.get("level"))
            if of is None:
                out.gone = True
                found.append(out)
                continue
            _compare(out, model, repeat, entries, drawn.get(str(target), ()))
            alike = all(of.get(h) == level.get(h) for h in HEIGHTS)
            mark = _hash({h: of.get(h) for h in HEIGHTS})
            if repeat.get("heights") and repeat["heights"] != mark and not alike:
                out.heights = True
                out.marks.append(mark)
            _compare_lines(out, model, repeat)
            if out:
                found.append(out)
    return found


def _compare(
    out: Changed,
    model: Mapping[str, Any],
    repeat: Mapping[str, Any],
    copies: Mapping[str, Mapping[str, dict[str, Any]]],
    drawn: Collection[str],
) -> None:
    marks = repeat.get("entries") or {}
    parts = [part for part, keys in PARTS.items() if any(key in marks for key in keys)]
    there = of_parts(model, out.level, parts)
    new = {
        key: {old: str(e.get("id")) for old, e in found.items()} for key, found in copies.items()
    }
    new["members"] = {k: v for key in BAR_MEMBER_KEYS for k, v in new.get(key, {}).items()}
    for key, known in marks.items():
        now = {str(e.get("id")): e for e in there.get(key, [])}
        for old, mark in known.items():
            made = copies.get(key, {}).get(old)
            if made is None:
                continue  # taken off the copied floor by a person
            entry = now.get(old)
            if entry is None:
                out.removed.append((key, old))
            else:
                current = _mark_of(key, entry, bool(made.get("as_read")))
                # The second: a copy that stands on the drawing only since it was applied to it.
                if mark in (current, _mark_of(key, entry, False)) or _alike(key, entry, made, new):
                    continue
                out.changed.append((key, old))
                out.marks.append(current)
            out.copies.append(str(made.get("id")))
        for old, entry in now.items():
            if old not in known and old not in copies.get(key, {}) and old not in drawn:
                out.added.append((key, old))
                out.marks.append(_mark_of(key, entry, False))


def _compare_lines(out: Changed, model: Mapping[str, Any], repeat: Mapping[str, Any]) -> None:
    if repeat.get("lines") is None:
        return
    there, here = typed_lines(model, out.level), typed_lines(model, out.target)
    for code in {**repeat["lines"], **there}:
        now = _plain(there.get(code) or [])
        if (
            _hash(now) != repeat["lines"].get(code, _hash([]))
            and now != _plain(here.get(code) or [])
        ):  # fmt: skip
            out.lines.append(code)
            out.marks.append(_hash(now))


def _alike(
    key: str, entry: Mapping[str, Any], made: Mapping[str, Any], names: Mapping[str, Any]
) -> bool:
    """Whether a copy is as its entry is now, the entries they name being copies too."""
    as_copied = copy.deepcopy(dict(entry))
    for holder in (as_copied, *(as_copied.get("steps") or [])):
        _rename(key, holder, names)
    return _content(key, as_copied, False) == _content(key, made, False)


def _mark_of(key: str, entry: Mapping[str, Any], follows: bool) -> str:
    return _hash(_content(key, entry, follows))


def _content(key: str, entry: Mapping[str, Any], follows: bool) -> Any:
    """What an entry says, however it is written. ``follows``: without what its drawing gave it
    and nobody changed (a new reading of the drawing brings that to the copy as well)."""
    given = {k: v for k, v in entry.items() if k not in _NOT_CONTENT}
    if follows:
        read = set(entry.get("as_read") or {}) - set(hand.by_hand(entry))
        given = {k: v for k, v in given.items() if k not in read | _WORDS.get(key, set())}
        if "along" in read and isinstance(given.get("from_member"), dict):
            given["from_member"] = {k: v for k, v in given["from_member"].items() if k != "along"}
    default = _DEFAULTS[key]
    plain = {k: _plain(v) for k, v in given.items() if v != default.get(k, PydanticUndefined)}
    for name in _NAMING.get(key, {}):
        if isinstance(plain.get(name), list):
            plain[name] = sorted(plain[name], key=str)
    return {k: v for k, v in plain.items() if v is not None and v not in ({}, [])}


def _plain(value: Any) -> Any:
    """A value without what says nothing (empty, one of), whatever order its fields are in."""
    if isinstance(value, Mapping):
        found = {str(k): _plain(v) for k, v in value.items() if k != "level"}
        return {
            k: v
            for k, v in found.items()
            if not (v is None or v is False or v in ("", [], {}) or (k == "count" and v == 1))
        }
    if isinstance(value, list | tuple):
        return [_plain(v) for v in value]
    return value


def _hash(value: Any) -> str:
    return hashlib.sha256(_written(value).encode()).hexdigest()[:12]


def _written(value: Any) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, default=str)


_DEFAULTS: dict[str, dict[str, Any]] = {
    key: {
        name: f.get_default(call_default_factory=True)
        for name, f in get_args(ProjectModel.model_fields[key].annotation)[0].model_fields.items()
    }
    for key in ON_LEVEL
}


def named_after(model: Mapping[str, Any], level: str, parts: Collection[str]) -> list[str]:
    """Descriptions written on the level that name it ("1F wall along grid 2"): they are copied as
    they are written."""
    of = next((lv for lv in rows(model, "levels") if lv.get("id") == level), {})
    words = [re.escape(str(x)) for x in (level, of.get("name")) if x]
    pattern = re.compile(rf"(?<![A-Za-z0-9])({'|'.join(words)})(?![A-Za-z0-9])", re.IGNORECASE)
    holders = [e for found in of_parts(model, level, parts).values() for e in found]
    if LINES in parts:
        holders += [ln for lines in typed_lines(model, level).values() for ln in lines]
    found = [str(h.get(name) or "") for h in holders for name in ("label", "description")]
    return list(dict.fromkeys(text for text in found if pattern.search(text)))
