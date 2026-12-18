"""Preparing a project: what to ask the AI about it, in order, and one step at a time.

``plan_run`` sends nothing: what it returns is shown to the person who starts the run.
``carry_out`` does one step. The order matters: a schedule read first tells the plan which tags
exist, and a structural schedule which marks the members can have."""

from __future__ import annotations

from types import ModuleType

from buildmetric.ai.gateway import Gateway
from buildmetric.ai.proposals import ORDER, Proposal, Step
from buildmetric.ai.readers import boq, members, notes, plan, schedule, sheets, structure
from buildmetric.ai.readers.common import Project, Read

# Text-only steps (`notes`, `boq`) run before vision tiles (`plan`, `members`) while keeping
# `schedule` before `plan` and `structure` before `members`.
_READERS: dict[str, ModuleType] = {
    "sheets": sheets,
    "schedule": schedule,
    "structure": structure,
    "notes": notes,
    "boq": boq,
    "plan": plan,
    "members": members,
}


def plan_run(project: Project) -> list[Step]:
    return [step for reader in _READERS.values() for step in reader.steps(project)]


def carry_out(step: Step, project: Project, gateway: Gateway, so_far: list[Proposal]) -> Read:
    done: Read = _READERS[step.kind].read(step, project, gateway, so_far)
    keyed = {p.key: p for p in (one.keyed() for one in done.proposals)}
    done.proposals = in_order(list(keyed.values()))
    return done


def in_order(proposals: list[Proposal]) -> list[Proposal]:
    """Conflicts first."""
    return sorted(proposals, key=lambda p: ORDER[p.verdict])
