"""The Check tab's one-click fixes: done by code, only on a person's click, only as the finding
offers them (``checker.Fix``). Nothing here is sent anywhere or marked verified, and no quantity is
computed: the takeoff measures the model as it is after the fix.

- ``apply_drawing``: the drawing applied (again) to its level, as it was applied before. Its own
  earlier entries are replaced (values set by hand kept, as always), never another drawing's.
  Where a person has to decide (entries whose drawing is not recorded, or a level it was never
  applied to that has another drawing's), the fix is refused: they apply it on the Drawings tab;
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

from buildmetric.app.checker import Finding, Fix
from buildmetric.app.reading import NotAgain, apply_again
from buildmetric.app.store import Store
from buildmetric.model import notes
from buildmetric.model.building import TAGGED_CALCULATORS, BoqItem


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
    model = copy.deepcopy(store.model(pid))
    if fix.action == "switch_calculator":
        done = _switch(model, finding, fix)
    elif fix.action == "set_sill_finish":
        done = _sill(model, finding, fix)
    else:  # pragma: no cover - Fix.action is a Literal
        raise FixRefused(f"unknown fix {fix.action}")
    store.save_model(pid, model, reason=f"Check tab: {done}")
    return done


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
        problem = exc.errors()[0].get("msg", str(exc))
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
