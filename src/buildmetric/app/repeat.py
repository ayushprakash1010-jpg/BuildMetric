"""A floor of a stored project repeated on other levels (``model/repeat.py``): the model, and what
is recorded of the drawings, as one change that Undo takes back whole.

A floor read from a drawing is a typical floor of that drawing: the drawing is recorded as applied
to each copy too (``applied_also``, with ``repeated_from``), with the reading the floor was made
from, and the copies have their places on it. A revision then makes every copy out of date, and
applying the drawing to one of them brings that floor up to date and leaves the others. That holds
only where everything the drawing gave the floor is copied. Copies of anything else (typed, read
from a drawing deleted since, columns that came with the plan of the floor above) are not said to
be read from a drawing: they name the entry they were made from.
"""

from __future__ import annotations

import copy
from collections.abc import Collection
from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Any

from buildmetric.app.reading import PLACED_KEYS, applications, entity_ids, owners
from buildmetric.app.store import NotFound, Store
from buildmetric.model import floors
from buildmetric.model import repeat as repeating
from buildmetric.model.floors import counted, in_words, listed
from buildmetric.model.repeat import ALL_PARTS, HEIGHT_NAMES, LINES, of_parts, typed_lines
from buildmetric.partial import measurable

#: Descriptions, items and ids named in one sentence.
NAMED = 4


class NotEmpty(ValueError):
    """A level to repeat a floor on has entries already: a person says whether they give way."""


@dataclass
class Target:
    """A level a floor is to be repeated on."""

    id: str
    name: str
    #: Not in the model yet.
    new: bool
    #: What of the parts repeated is on it now, and would give way.
    entries: int
    there: str
    #: The heights it keeps, where they are not the floor's.
    keeps: str | None = None


@dataclass
class Look:
    """What repeating a floor does, before it is done."""

    level: str
    targets: list[Target]
    #: What goes on each of the levels.
    copied: str
    counts: dict[str, int]
    #: The BOQ items that measure only some levels, this floor among them: ``add`` whether they
    #: are to measure the new ones too, ``why`` not.
    items: list[dict[str, Any]] = field(default_factory=list)
    #: The items with lines typed on the floor, and how many.
    lines: list[dict[str, Any]] = field(default_factory=list)
    #: What to know before: what is left out, unfinished, in doubt, or kept.
    notes: list[str] = field(default_factory=list)

    def said(self) -> dict[str, Any]:
        return asdict(self)


def look_at_repeat(
    store: Store, pid: str, source: str, targets: list[tuple[str, str | None]], parts: list[str]
) -> Look:
    """What is copied and what stands in the way. ``targets``: level ids, a new one with its name.
    ``ValueError`` where it cannot be done."""
    model = store.model(pid)
    targets, parts = _checked(model, source, targets, parts)
    found = of_parts(model, source, parts)
    lines = typed_lines(model, source) if LINES in parts else {}
    look = Look(
        level=source,
        targets=[_target(model, source, target, name, parts) for target, name in targets],
        copied=listed(
            [x for x in (in_words(found), _lines_in_words(sum(map(len, lines.values())))) if x]
        ),
        counts={key: len(entries) for key, entries in found.items() if entries},
        lines=[{"code": code, "lines": len(x)} for code, x in lines.items()],
    )
    items: dict[str, dict[str, Any]] = {}
    for target, _ in targets:
        for item, why in repeating.selecting(model, source, target):
            code = str(item.get("code"))
            said = {"code": code, "description": item.get("description"), "levels": item["levels"]}
            known = items.setdefault(code, {**said, "add": True, "why": None})
            if why is not None:
                known.update(add=False, why=why)
    look.items = list(items.values())
    look.notes = _notes(store, pid, model, source, parts, found, look)
    return look


def repeat_level(
    store: Store,
    pid: str,
    source: str,
    targets: list[tuple[str, str | None]],
    parts: list[str],
    *,
    items: list[str] | None = None,
    replace: bool = False,
    version: str | None = None,
) -> None:
    """Repeats a floor on the levels given. ``NotEmpty`` where one has entries of those parts and
    nobody said they give way (``replace``). ``items`` and ``version``: as
    ``model.repeat.repeat_level`` and ``Store.save_model``."""
    with store.changing(pid):
        model = store.model(pid)
        targets, parts = _checked(model, source, targets, parts)
        full = [t for t in (_target(model, source, *x, parts) for x in targets) if t.entries]
        if full and not replace:
            raise NotEmpty(
                " ".join(f"{t.id} is not empty: {t.there}." for t in full)
                + f" Repeating {source} there takes them away."
            )
        owner = owners(store, pid)
        found = of_parts(model, source, parts)
        records = _typical(store, pid, model, owner, source, found)
        follow = {entry for _, given in records.values() for entry in given}
        at = datetime.now().replace(microsecond=0).isoformat(timespec="seconds")
        new, after = model, source
        copies: dict[str, list[tuple[str, str]]] = {}
        for target, name in targets:
            done = repeating.repeat_level(
                new,
                source,
                target,
                at=at,
                parts=parts,
                name=name,
                after=after,
                items=items,
                follow=follow,
            )
            new, after = done.model, target
            copies[target] = [(old, to) for ids in done.ids.values() for old, to in ids.items()]
        ids = [target for target, _ in targets]
        store.save_model(
            pid, new, reason=f"floor repeated: {source} to {', '.join(ids)}", version=version
        )
        _record(store, pid, model, owner, records, source, copies, at, parts)


def _checked(
    model: dict[str, Any],
    source: str,
    targets: list[tuple[str, str | None]],
    parts: Collection[str],
) -> tuple[list[tuple[str, str | None]], list[str]]:
    levels = [str(lv.get("id")) for lv in floors.rows(model, "levels")]
    if source not in levels:
        raise NotFound(f"level {source}")
    seen: set[str] = set()
    out = []
    for given, name in targets:
        target = given.strip()
        if target == source:
            raise ValueError(f"{source} cannot be repeated on itself")
        if target not in levels and (problem := floors.id_problem(model, target)):
            raise ValueError(problem)
        for level in (source, target):
            if levels.count(level) > 1:
                raise ValueError(
                    f"{levels.count(level)} levels have the id {level}: give each an id of its "
                    "own first"
                )
        if target.casefold() in seen:
            raise ValueError(f"{target} is named twice")
        seen.add(target.casefold())
        out.append((target, (name or "").strip() or None))
    chosen = [part for part in ALL_PARTS if part in parts]
    lines = LINES in chosen and typed_lines(model, source)
    if not any(of_parts(model, source, chosen).values()) and not lines:
        raise ValueError(f"there is nothing of that on {source}")
    return out, chosen


def _target(
    model: dict[str, Any], source: str, target: str, name: str | None, parts: Collection[str]
) -> Target:
    levels = {lv.get("id"): lv for lv in floors.rows(model, "levels")}
    there = of_parts(model, target, parts)
    lines = sum(map(len, typed_lines(model, target).values())) if LINES in parts else 0
    to, of = levels.get(target), levels[source]
    keeps = [
        f"{word} {to[h]} mm ({source}: {of[h]} mm)"
        for h, word in HEIGHT_NAMES.items()
        if to is not None and to.get(h) is not None and of.get(h) is not None and to[h] != of[h]
    ]
    return Target(
        id=target,
        name=(to or {}).get("name") or name or target,
        new=to is None,
        entries=floors.tally(there) + lines,
        there=listed([x for x in (in_words(there), _lines_in_words(lines)) if x]),
        keeps=f"{target} keeps its own heights: {listed(keeps)}." if keeps else None,
    )


def _lines_in_words(n: int) -> str:
    return counted(n, "typed line") if n else ""


def _notes(
    store: Store,
    pid: str,
    model: dict[str, Any],
    source: str,
    parts: list[str],
    found: dict[str, list[dict[str, Any]]],
    look: Look,
) -> list[str]:
    notes = repeating.left_out(model, source, parts)
    notes += [t.keeps for t in look.targets if t.keeps]
    copied = {(key, str(e.get("id"))) for key, entries in found.items() for e in entries}
    partial = measurable(model).partial
    unfinished = [u for u in partial.unfinished if (u.key, str(u.id)) in copied] if partial else []
    if unfinished:
        n = len(unfinished)
        notes.append(
            f"{counted(n, 'entry', 'entries')} of {source} {'is' if n == 1 else 'are'} not "
            f"finished ({_some([u.what for u in unfinished])}). Finish "
            f"{'it' if n == 1 else 'them'} first, or do it on every floor."
        )
    doubts = [str(e.get("id")) for entries in found.values() for e in entries if _doubted(e)]
    if doubts:
        n = len(doubts)
        notes.append(
            f"{counted(n, 'review note')} on {source} ({_some(doubts)}) "
            f"{'is' if n == 1 else 'are'} repeated too, to be cleared on each floor. Clear "
            f"{'it' if n == 1 else 'them'} first where the doubt is settled."
        )
    if found.get("columns") or found.get("frame_beams"):
        notes.append(
            "Columns, beams and bars often change from floor to floor: check their sizes against "
            "the schedules."
        )
    if named := repeating.named_after(model, source, parts):
        n = len(named)
        notes.append(
            f"{counted(n, 'description names', 'descriptions name')} {source} and "
            f"{'is' if n == 1 else 'are'} copied as written: {_some(named)}."
        )
    typical = _typical(store, pid, model, owners(store, pid), source, found)
    if typical:
        names = [d["filename"] for d in store.meta(pid)["drawings"] if d["id"] in typical]
        notes.append(
            f"{listed(names)} {'is' if len(names) == 1 else 'are'} recorded as applied to the "
            "new floors too: when a revision is read, each of them is out of date until it is "
            "applied there."
        )
    return notes


def _doubted(entry: dict[str, Any]) -> bool:
    return bool(entry.get("review_note"))


def _some(names: list[str]) -> str:
    more = len(names) - NAMED
    return listed([*names[:NAMED], f"{more} more"] if more > 0 else names)


# -- what is recorded of the drawings --------------------------------------------------------------


def _typical(
    store: Store,
    pid: str,
    model: dict[str, Any],
    owner: dict[str, str],
    source: str,
    found: dict[str, list[dict[str, Any]]],
) -> dict[str, tuple[dict[str, Any], set[str]]]:
    """The drawings applied to the floor whose every entry there is copied: drawing -> how it was
    applied there, and the entries it gave. A plan's columns count where they stand on the floor
    itself (those of a plan applied to the floor above came with that floor), and where its
    schedule has them alike on every floor."""
    copied = {str(e.get("id")) for entries in found.values() for e in entries}
    out = {}
    for drawing in store.meta(pid)["drawings"]:
        records = {a["level"]: a for a in applications(drawing, model, owner)}
        record = records.get(source)
        if drawing.get("kind") == "elevation" or record is None:
            continue
        columns = record.get("columns_level")
        elsewhere = any(
            a.get("columns_level") == source for on, a in records.items() if on != source
        )
        own = columns == source or (columns is None and not elsewhere)
        own = own and not _columns_by_floor(store, pid, drawing)
        given = {
            str(e.get("id"))
            for key in PLACED_KEYS
            for e in floors.on_level(model, source)[key]
            if owner.get(str(e.get("id"))) == drawing["id"] and (own or key != "columns")
        }
        given |= {
            str(g.get("id"))
            for g in floors.on_level(model, source)["bar_groups"]
            if owner.get(str(g.get("id"))) == drawing["id"] and g.get("member") in given
        }
        if given and given <= copied:
            stands = any(str(c.get("id")) in given for c in floors.rows(model, "columns"))
            kept = {k: v for k, v in record.items() if k not in ("level", "left")}
            if "columns_level" in kept or stands:
                kept["columns_level"] = source if stands else ""
            out[drawing["id"]] = (kept, given)
    return out


def _columns_by_floor(store: Store, pid: str, drawing: dict[str, Any]) -> bool:
    """Whether the drawing's column schedule goes by floors ("GF TO FF"): what it gives one floor
    it does not say of the next."""
    if drawing.get("kind") != "structural":
        return False
    try:
        schedules = store.extraction(pid, drawing["id"]).structural_schedules
    except NotFound:
        return True
    return any(row.levels for schedule in schedules for row in schedule.columns)


def _record(
    store: Store,
    pid: str,
    before: dict[str, Any],
    owner: dict[str, str],
    typical: dict[str, tuple[dict[str, Any], set[str]]],
    source: str,
    copies: dict[str, list[tuple[str, str]]],
    at: str,
    parts: Collection[str],
) -> None:
    """Records the drawings as applied to the copies that stand on them, and no more as applied
    where nothing of theirs is left; gives those copies their places. ``copies``: level -> the
    entries repeated there and their copies."""
    model = store.model(pid)
    ids = entity_ids(model)
    evidence = {k: v for k, v in store.evidence(pid).items() if k in ids}
    made = {to: old for pairs in copies.values() for old, to in pairs}
    follow = {entry for _, given in typical.values() for entry in given}
    for new, old in made.items():
        evidence.pop(new, None)  # an entry that gave way may have had the id
        if old in follow:
            evidence[new] = copy.deepcopy(evidence[old])
    for drawing in store.meta(pid)["drawings"]:
        records = _records(drawing)
        did = drawing["id"]
        changed = did in typical
        for target, pairs in copies.items():
            gone = {
                key
                for key, entries in of_parts(before, target, parts).items()
                if any(owner.get(str(e.get("id"))) == did for e in entries)
            }
            if gone:
                changed = True
                left = [e for key in PLACED_KEYS for e in floors.on_level(model, target)[key]]
                if target in records and not any(
                    (evidence.get(str(e.get("id"))) or {}).get("drawing") == did
                    and e.get("id") not in made
                    for e in left
                ):
                    del records[target]
                for record in records.values():
                    if "columns" in gone and record.get("columns_level") == target:
                        record["columns_level"] = ""  # they are the copies of another floor's now
            if did in typical:
                kept, given = typical[did]
                records[target] = {
                    **kept,
                    "at": at,
                    "entries": sum(old in given for old, _ in pairs),
                    "repeated_from": source,
                }
                if kept.get("columns_level"):
                    records[target]["columns_level"] = target
        if changed:
            store.update_drawing(pid, did, **_fields(records, drawing.get("level")))
    store.save_evidence(pid, evidence)


def _records(drawing: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """How a drawing was applied, by level (``reading.applications``, as recorded)."""
    records = copy.deepcopy(drawing.get("applied_also") or {})
    last = copy.deepcopy(drawing.get("applied"))
    level = (last or {}).get("level") or drawing.get("level")
    if level:
        records[level] = {k: v for k, v in (last or {}).items() if k != "level"}
    return records


def _fields(records: dict[str, dict[str, Any]], last: str | None) -> dict[str, Any]:
    """The records as a drawing keeps them: the level it was applied to last, and the others."""
    if last not in records:
        dated = sorted(records, key=lambda on: str(records[on].get("at") or ""))
        last = dated[-1] if dated else None
    if last is None:
        return {"level": None, "applied": None, "applied_also": {}}
    return {
        "level": last,
        "applied": {"level": last, **records[last]},
        "applied_also": {on: record for on, record in records.items() if on != last},
    }
