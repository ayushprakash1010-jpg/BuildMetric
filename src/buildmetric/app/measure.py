"""A stored project's takeoff, or why it cannot run yet: one way for every route, the check before
issue and the AI's check (which reads the quantities, never makes one). Quantities come from the
takeoff engine alone."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from decimal import Decimal

import yaml

from buildmetric.app.store import Store
from buildmetric.inputs import validate_model_data
from buildmetric.model.results import TakeoffResult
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
    data = store.model_bytes(pid)
    model, problems = validate_model_data(yaml.safe_load(data))
    if model is None:
        return Measured(message="the model is not complete", problems=problems)
    preset = preset_of(store, pid)
    if preset is None:
        name = store.model(pid).get("ruleset")
        return Measured(
            message=f"rule set '{name}' is not a packaged preset",
            problems=[f"ruleset: choose one of {', '.join(list_presets())}"],
        )
    rules, _ = store.ruleset(pid, preset)
    result = run_takeoff(model, rules, input_sha256=hashlib.sha256(data).hexdigest())
    return Measured(result=result)
