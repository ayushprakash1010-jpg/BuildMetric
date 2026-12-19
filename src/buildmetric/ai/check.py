"""Checking a project before issue, with AI: what to ask, and one step at a time.

The checks by code come first and cost nothing (``app/checker.py``); these are only where reading
words or pictures adds something code cannot: a BOQ item's description against what measures it,
the general notes against the model, and the names and tags on a plan that no text on the drawing
confirms. Each answer is checked by code; what it doubts is a ``Doubt`` for a person to look at.
Nothing here changes the model or a drawing, and no quantity is made: the takeoff engine's are read.

``plan_check`` sends nothing: what it returns is shown to the person who starts the check."""

from __future__ import annotations

from types import ModuleType

from buildmetric.ai.gateway import Gateway
from buildmetric.ai.proposals import Step
from buildmetric.ai.readers import check_items, check_names, check_notes
from buildmetric.ai.readers.common import Project, Read

_READERS: dict[str, ModuleType] = {
    "check_items": check_items,
    "check_notes": check_notes,
    "check_names": check_names,
}


def plan_check(project: Project) -> list[Step]:
    return [step for reader in _READERS.values() for step in reader.steps(project)]


def carry_out(step: Step, project: Project, gateway: Gateway) -> Read:
    done: Read = _READERS[step.kind].read(step, project, gateway)
    keyed = {d.key: d for d in (one.keyed() for one in done.doubts)}
    # What BuildMetric's own data supports first.
    done.doubts = sorted(keyed.values(), key=lambda d: d.verdict != "checked")
    return done
