"""A stored project's takeoff, or why it cannot run yet: one way for every route, the check before
issue and the AI's check (which reads the quantities, never makes one). Quantities come from the
takeoff engine alone."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from decimal import Decimal

from buildmetric import yamlio
from buildmetric.app.store import Store
from buildmetric.model.results import TakeoffResult
from buildmetric.partial import measurable
from buildmetric.rules import list_presets
from buildmetric.takeoff import run_takeoff

DEFAULT_PRESET = "india_pwd_default"


@dataclass
class Measured:
    """The takeoff, or ``message`` and ``problems`` saying why there is none."""

    result: TakeoffResult | None = None
    message: str = ""
    problems: list[str] = field(default_factory=list)


def quantity_text(total: Decimal | None) -> str:
    """A quantity as text, for the AI and the copilot: what is not measured is never "0"."""
    return "not measured" if total is None else str(total)


def preset_of(store: Store, pid: str) -> str | None:
    """The rule-set preset the model names; None when it is not a packaged one (a model file may
    come from someone else: it never names a file on this machine)."""
    name = store.model(pid).get("ruleset") or DEFAULT_PRESET
    return str(name) if name in list_presets() else None


def take_off(store: Store, pid: str) -> Measured:
    """What of the model is finished, measured; the rows that are not are left out, and the
    takeoff says so (``buildmetric.partial``). No result only when there is nothing to measure
    (no level, no BOQ item) or the file is not one BuildMetric reads."""
    data = store.model_bytes(pid)
    found = measurable(yamlio.load_stored(data))
    if found.model is None:
        return Measured(message="the model is not complete", problems=found.problems)
    preset = preset_of(store, pid)
    if preset is None:
        name = store.model(pid).get("ruleset")
        return Measured(
            message=f"rule set '{name}' is not a packaged preset",
            problems=[f"ruleset: choose one of {', '.join(list_presets())}"],
        )
    rules, _ = store.ruleset(pid, preset)
    sha256 = hashlib.sha256(data).hexdigest()
    result = run_takeoff(found.model, rules, input_sha256=sha256, partial=found.partial)
    return Measured(result=result)
