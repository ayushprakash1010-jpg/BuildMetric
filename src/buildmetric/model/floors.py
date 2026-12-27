"""What of a building model is on a level, and a level renamed with everything that names it.

Works on plain data, finished or not: a level is renamed whatever is still blank on it. What is
recorded beside the model (the drawings applied to the level) follows in ``app/floors.py``.
"""

from __future__ import annotations

import copy
import re
from collections.abc import Iterator, Mapping
from typing import Any

#: A level's id: a heading in the workbook, and the start of the ids of the entries on it.
_LEVEL_ID = re.compile(r"[A-Za-z0-9_.-]+")
MAX_LEVEL_ID = 40

#: The lists whose entries stand on a level, with what one of them, and several, are called. A
#: ceiling beam is on the level of its room.
ON_LEVEL: dict[str, tuple[str, str]] = {
    "rooms": ("room", "rooms"),
    "openings": ("opening", "openings"),
    "walls": ("wall", "walls"),
    "external_faces": ("outside face", "outside faces"),
    "beams": ("ceiling beam", "ceiling beams"),
    "footings": ("footing", "footings"),
    "columns": ("column", "columns"),
    "frame_beams": ("beam", "beams"),
    "slabs": ("slab", "slabs"),
    "staircases": ("staircase", "staircases"),
    "extra_height_areas": ("extra-height area", "extra-height areas"),
    "bar_groups": ("bar group", "bar groups"),
}


def rows(model: Mapping[str, Any], key: str) -> list[dict[str, Any]]:
    """The entries of a list of the model that are entries at all."""
    return [e for e in model.get(key) or [] if isinstance(e, dict)]


def on_level(model: Mapping[str, Any], level: str) -> dict[str, list[dict[str, Any]]]:
    """The entries on a level, by list; also those of a level that is not in the model."""
    rooms = {e.get("id") for e in rows(model, "rooms") if e.get("level") == level}
    return {
        key: [
            e
            for e in rows(model, key)
            if (e.get("room") in rooms if key == "beams" else e.get("level") == level)
        ]
        for key in ON_LEVEL
    }


def counted(n: int, one: str, many: str | None = None) -> str:
    return f"{n} {one if n == 1 else many or f'{one}s'}"


def in_words(found: Mapping[str, list[Any]]) -> str:
    """Entries by list, as a person reads them: "7 rooms, 12 openings and 1 beam"."""
    parts = [counted(len(found[key]), *ON_LEVEL[key]) for key in ON_LEVEL if found.get(key)]
    return listed(parts)


def listed(parts: list[str]) -> str:
    return " and ".join([", ".join(parts[:-1]), *parts[-1:]] if len(parts) > 1 else parts)


def lines_on(item: Mapping[str, Any], level: str) -> list[dict[str, Any]]:
    """The lines typed under a BOQ item (and those from other items' totals) on a level."""
    return [
        ln
        for name in ("extra_lines", "derived")
        for ln in item.get(name) or []
        if isinstance(ln, dict) and ln.get("level") == level
    ]


def items_naming(model: Mapping[str, Any], level: str) -> list[str]:
    """The BOQ items that name a level: in their choice of levels, or by a line on it."""
    return [
        str(item.get("code"))
        for item in rows(model, "boq_items")
        if level in (item.get("levels") or []) or lines_on(item, level)
    ]


def id_problem(model: Mapping[str, Any], new: str, *, instead_of: str | None = None) -> str | None:
    """Why ``new`` cannot be the id of a level (one more, or the one now ``instead_of``)."""
    if not new:
        return "a level needs an id, for example GF or 1F"
    if len(new) > MAX_LEVEL_ID:
        return f"a level's id has at most {MAX_LEVEL_ID} characters"
    if not _LEVEL_ID.fullmatch(new):
        return (
            f"'{new}' cannot be a level's id: use letters, digits, '-', '_' and '.' (the name "
            "can be anything)"
        )
    for level in rows(model, "levels"):
        known = level.get("id")
        if known != instead_of and str(known or "").casefold() == new.casefold():
            return f"{known} is already the id of another level ({level.get('name') or 'no name'})"
    return None


def rename_level(model: Mapping[str, Any], old: str, new: str) -> dict[str, Any]:
    """The model (a copy) with a level's id changed wherever it is named: the entries on it, the
    levels a BOQ item measures, its typed and derived lines. Whatever names a level in the model
    is called ``level`` or ``levels``. The entries keep their own ids: they only start with the
    level's by habit, and what is recorded of an entry (its place on a drawing) is under it."""
    out = copy.deepcopy(dict(model))
    for level in rows(out, "levels"):
        if level.get("id") == old:
            level["id"] = new
    for holder in _dicts(out):
        if holder.get("level") == old:
            holder["level"] = new
        named = holder.get("levels")
        if isinstance(named, list) and old in named:
            holder["levels"] = [new if x == old else x for x in named]
    return out


def _dicts(value: Any) -> Iterator[dict[str, Any]]:
    if isinstance(value, dict):
        yield value
        for x in value.values():
            yield from _dicts(x)
    elif isinstance(value, list):
        for x in value:
            yield from _dicts(x)


def tally(found: Mapping[str, list[Any]]) -> int:
    return sum(len(entries) for entries in found.values())
