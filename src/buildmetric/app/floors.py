"""A level of a stored project renamed: the model, and what is recorded of the drawings applied to
it, as one change that Undo takes back whole. What it takes along, and what it cannot (a person's
verifications and the baselines name the level as it was), is said first."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

from buildmetric.app.measure import take_off
from buildmetric.app.review import apply_review
from buildmetric.app.store import NotFound, Store
from buildmetric.model import floors
from buildmetric.model.enums import Status
from buildmetric.model.floors import counted, listed


@dataclass
class Rename:
    """What renaming a level does, before it is done."""

    level: str
    to: str
    #: Entries on the level, and the BOQ items that name it.
    entries: int
    items: list[str]
    #: Drawings recorded as applied to it.
    drawings: int
    #: Entries that name the new id already, though no level has it.
    joins: int
    #: Lines verified by a person that name the level: to be verified again.
    verified: int
    #: The labels of the baselines that have lines on it.
    baselines: list[str]
    text: str = ""

    def said(self) -> dict[str, Any]:
        return asdict(self)


def look_at_rename(store: Store, pid: str, old: str, new: str) -> Rename:
    """What renaming takes along, and what has to be looked at again after it. ``ValueError``
    where the new id cannot be."""
    model = store.model(pid)
    new = _new_id(model, old, new)
    joins = floors.on_level(model, new) if new != old else {}
    found = Rename(
        level=old,
        to=new,
        entries=floors.tally(floors.on_level(model, old)),
        items=floors.items_naming(model, old),
        drawings=sum(_names_level(d, old) for d in store.meta(pid)["drawings"]),
        joins=floors.tally(joins),
        verified=_verified_on(store, pid, old),
        baselines=_baselines_with(store, pid, old),
    )
    found.text = _rename_text(found, floors.in_words(floors.on_level(model, old)))
    return found


def rename_level(store: Store, pid: str, old: str, new: str, *, version: str | None = None) -> str:
    """Renames a level everywhere it is named and returns the id as it is now. ``version``: as
    ``Store.save_model``."""
    with store.changing(pid):
        model = store.model(pid)
        new = _new_id(model, old, new)
        store.save_model(
            pid,
            floors.rename_level(model, old, new),
            reason=f"level renamed: {old} to {new}",
            version=version,
        )
        for drawing in store.meta(pid)["drawings"]:
            if _names_level(drawing, old):
                store.update_drawing(pid, drawing["id"], **_records_renamed(drawing, old, new))
    return new


def _new_id(model: dict[str, Any], old: str, new: str) -> str:
    same = sum(lv.get("id") == old for lv in floors.rows(model, "levels"))
    if not same:
        raise NotFound(f"level {old}")
    if same > 1:
        raise ValueError(f"{same} levels have the id {old}: give each an id of its own first")
    new = new.strip()
    if problem := floors.id_problem(model, new, instead_of=old):
        raise ValueError(problem)
    return new


def _rename_text(r: Rename, entries: str) -> str:
    with_it = [f"{counted(r.entries, 'entry', 'entries')} ({entries})"] if r.entries else []
    if r.items:
        with_it.append(
            f"{counted(len(r.items), 'BOQ item')} that name{'s' if len(r.items) == 1 else ''} it"
        )
    if r.drawings:
        with_it.append(f"what is recorded of {counted(r.drawings, 'drawing')} applied to it")
    text = [
        f"Rename {r.level} to {r.to}: "
        + (f"{listed(with_it)} go with it." if with_it else "nothing names it yet.")
    ]
    if r.joins:
        text.append(
            f"{counted(r.joins, 'entry is', 'entries are')} on {r.to} already, though no level "
            "has that id: they will be on this one."
        )
    if r.verified:
        text.append(
            f"{counted(r.verified, 'verified line')} on it will have to be verified again: a "
            f"verification is of the line as it was seen, on {r.level}."
        )
    if r.baselines:
        text.append(
            f"A baseline never changes: against {listed(r.baselines)}, Changes will list the "
            f"lines of {r.level} as removed and those of {r.to} as added."
        )
    return " ".join(text)


# -- what is recorded beside the model -------------------------------------------------------------


#: What of an application's record names a level (``reading.applications``, ``app/repeat.py``).
_RECORDED_LEVELS = ("level", "columns_level", "repeated_from")


def _names_level(drawing: dict[str, Any], level: str) -> bool:
    records = [drawing.get("applied") or {}, *(drawing.get("applied_also") or {}).values()]
    return (
        drawing.get("level") == level
        or level in (drawing.get("applied_also") or {})
        or any(level in (r.get(k) for k in _RECORDED_LEVELS) for r in records)
    )


def _records_renamed(drawing: dict[str, Any], old: str, new: str) -> dict[str, Any]:
    """What is recorded of a drawing's applications (``reading.applications``), the level by its
    new id. A record left under that id by a level that is gone gives way to it."""

    def renamed(record: dict[str, Any]) -> dict[str, Any]:
        return {k: new if k in _RECORDED_LEVELS and v == old else v for k, v in record.items()}

    also = dict(drawing.get("applied_also") or {})
    last, level = drawing.get("applied"), drawing.get("level")
    if old in also and new in (level, (last or {}).get("level")):
        last = {**also.pop(old), "level": old}
        level = old
    if new != old:
        also.pop(new, None)
    return {
        "level": new if level == old else level,
        "applied": renamed(last) if last else last,
        "applied_also": {new if on == old else on: renamed(r) for on, r in also.items()},
    }


def _verified_on(store: Store, pid: str, level: str) -> int:
    """How many lines on the level a person has verified (as the takeoff shows them now)."""
    review = store.review(pid)
    if not review.get("verified"):
        return 0
    measured = take_off(store, pid)
    if measured.result is None:
        return 0
    result, _ = apply_review(measured.result, review)
    return sum(ln.level == level and ln.status == Status.VERIFIED for ln in result.all_lines())


def _baselines_with(store: Store, pid: str, level: str) -> list[str]:
    found = []
    for entry in store.list_baselines("project", pid):
        try:
            lines = store.baseline("project", pid, entry["id"]).lines
        except (NotFound, ValueError):
            continue  # its file does not read as one: the Changes tab says so
        if any(line.level == level for line in lines):
            found.append(str(entry["label"]))
    return found
