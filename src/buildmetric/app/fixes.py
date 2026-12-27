"""The Check tab's one-click fixes: done by code, only on a person's click, only as the finding
offers them (``checker.Fix``). Nothing here is sent anywhere or marked verified, and no quantity is
computed: the takeoff measures the model as it is after the fix.

- ``apply_drawing``: the drawing applied (again) to its level, as it was applied before. Its own
  earlier entries are replaced (values set by hand kept, as always), never another drawing's.
  Where a person has to decide (entries whose drawing is not recorded, or a level it was never
  applied to that has another drawing's), the fix is refused: they apply it on the Drawings tab;
- ``take_schedule_size``: an opening type given the size (kind, sill) that the schedule of the
  finding's drawing says;
- ``switch_calculator``: the item measured by the calculator its own words name, with a
  ``review_note`` that keeps its lines NEEDS_REVIEW until a person clears it;
- ``set_sill_finish``: an opening's ``sill_finish``, one of the BOQ's flooring finishes the
  person chose;
- ``open_ruleset`` is done by the browser (it opens the rule set's confirm panel).
"""

from __future__ import annotations

import copy
from typing import Any

from pydantic import ValidationError

from buildmetric.app.checker import SCHEDULE_FIELDS, Finding, Fix, schedule_row, size_words
from buildmetric.app.reading import NotAgain, apply_again
from buildmetric.app.store import Store
from buildmetric.inputs import plain_message
from buildmetric.model import hand, notes
from buildmetric.model.building import TAGGED_CALCULATORS, BoqItem
from buildmetric.model.enums import Provenance


class FixRefused(ValueError):
    """The fix cannot be done as offered (the project changed since): check again."""


#: Selectors that only some calculators take: dropped when an item moves to another.
_ONLY = {
    "finish": (),
    "material": ("brickwork",),
    "thickness_mm": ("brickwork",),
    "kinds": ("openings",),
    "frame_mm": ("openings",),
    "per_leaf": ("openings",),
    "tags": TAGGED_CALCULATORS,
    "diameters": ("reinforcement",),
    "same_as": ("same_as",),
}


def apply_fix(store: Store, pid: str, finding: Finding, fix: Fix) -> str:
    """Does the fix; returns what was done, in words. Raises ``FixRefused``, or the drawing's
    ``DraftConflict`` when a person has to decide what of its level goes."""
    if fix.action == "apply_drawing":
        if not finding.drawing or not fix.value:
            raise FixRefused("no drawing or level to apply to")
        try:
            apply_again(store, pid, finding.drawing, fix.value)
        except NotAgain as exc:
            raise FixRefused(str(exc)) from exc
        return f"Applied to {fix.value}."
    if fix.action == "open_ruleset":
        raise FixRefused("the rule set is confirmed by a person, on the Project tab")
    with store.changing(pid):
        model = copy.deepcopy(store.model(pid))
        if fix.action == "take_schedule_size":
            done = _schedule_size(store, pid, model, finding, fix)
        elif fix.action == "switch_calculator":
            done = _switch(model, finding, fix)
        elif fix.action == "set_sill_finish":
            done = _sill(model, finding, fix)
        else:  # pragma: no cover - Fix.action is a Literal
            raise FixRefused(f"unknown fix {fix.action}")
        store.save_model(pid, model, reason=f"Check tab: {done}")
        if fix.action == "take_schedule_size":
            # Its values are that drawing's now: the Trace names it.
            found = {"drawing": finding.drawing, "page": finding.page or 0, "boxes": finding.boxes}
            store.save_evidence(pid, {**store.evidence(pid), str(fix.value): found})
    return done


def _schedule_size(
    store: Store, pid: str, model: dict[str, Any], finding: Finding, fix: Fix
) -> str:
    entry = next((t for t in model.get("opening_types") or [] if t.get("tag") == fix.value), None)
    row = None
    if entry is not None and finding.drawing:
        row = schedule_row(entry, store.extraction(pid, finding.drawing).schedule_rows)
    if entry is None or row is None:
        raise FixRefused("the type or its schedule row is no longer as it was")
    said = row.model_dump(mode="json")
    changed = [f for f in SCHEDULE_FIELDS if said[f] not in (None, entry.get(f))]
    entry.update({f: said[f] for f in changed})
    entry["provenance"] = Provenance.SCHEDULE_TABLE.value
    hand.record("opening_types", entry, said)
    return f"{row.tag} is {size_words(entry, changed)} now, as the schedule says"


def _switch(model: dict[str, Any], finding: Finding, fix: Fix) -> str:
    code = finding.items[0] if len(finding.items) == 1 else None
    item = next((i for i in model.get("boq_items") or [] if str(i.get("code")) == code), None)
    if item is None or not fix.value:
        raise FixRefused("the item is no longer on the BOQ tab")
    before, said = item.get("calculator"), fix.value
    item["calculator"] = said
    for name, takes in _ONLY.items():
        if said not in takes:
            item.pop(name, None)
    notes.add(
        item,
        f"Calculator switched from {before} to {said} on the Check tab, by its description's "
        "words: check that it measures this item",
    )
    try:
        BoqItem.model_validate(item)
    except ValidationError as exc:
        problem = plain_message(exc.errors()[0])
        raise FixRefused(f"item {code} cannot be measured by {said} as it is: {problem}") from exc
    return f"item {code} measured by {said} (was {before})"


def _sill(model: dict[str, Any], finding: Finding, fix: Fix) -> str:
    oid = finding.targets[0] if len(finding.targets) == 1 else None
    opening = next((o for o in model.get("openings") or [] if o.get("id") == oid), None)
    if opening is None or not fix.value:
        raise FixRefused("the opening is no longer in the model")
    opening["sill_finish"] = fix.value
    return f"opening {oid}: sill finish {fix.value}"


__all__ = ["FixRefused", "apply_fix"]
