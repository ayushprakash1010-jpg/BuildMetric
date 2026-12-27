"""Loading and validating building models and estimates, and saying what is wrong with one in plain
words: a person who fills in a table reads these, never the validator's own."""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import yaml
from pydantic import ValidationError

from buildmetric import yamlio
from buildmetric.model.building import ProjectModel
from buildmetric.model.estimate import Estimate
from buildmetric.model.migrations import (
    SchemaVersionError,
    upgrade_estimate_data,
    upgrade_model_data,
)
from buildmetric.rules import RuleSet, load_ruleset

_MODEL_ERROR_PREFIX = "invalid building model:"
_ENTRY_KEYS = ("id", "tag", "code")
_MISSING = "not filled in"
_WHOLE = "must be a whole number"
_NUMBER = "must be a number"
_LIST = "must be a list ([] when there is none)"
_ENTRY = "must be an entry with its fields"
#: A list that cannot be empty: what to add to it.
_ADD_FIRST = {
    "levels": "add at least one level (floor), with its id and name",
    "boq_items": "add at least one BOQ item",
    "blocks": "add at least one block",
}
#: What the validator refuses, by its own name for it. A value left out is ``_MISSING`` whatever
#: was expected, except where a list or an entry was.
_WORDS = {
    "string_type": "must be text",
    "int_type": _WHOLE,
    "int_parsing": _WHOLE,
    "int_from_float": _WHOLE,
    "int_parsing_size": "is too large",
    "float_type": _NUMBER,
    "float_parsing": _NUMBER,
    "decimal_type": _NUMBER,
    "decimal_parsing": _NUMBER,
    "finite_number": _NUMBER,
    "bool_type": "must be yes or no (true or false)",
    "bool_parsing": "must be yes or no (true or false)",
    "date_type": "must be a date (YYYY-MM-DD)",
    "date_parsing": "must be a date (YYYY-MM-DD)",
    "date_from_datetime_parsing": "must be a date (YYYY-MM-DD)",
}
#: A value refused is repeated as it was given up to this many characters.
_SHOWN = 40


def load_model(path: str | Path) -> tuple[ProjectModel, str]:
    """Returns the validated model and the SHA-256 of the file (recorded in outputs)."""
    data = Path(path).read_bytes()
    raw = yamlio.load(data)
    if not isinstance(raw, dict):
        raise ValueError(f"{path}: expected a YAML mapping at the top level")
    upgraded, _ = upgrade_model_data(raw)
    return ProjectModel.model_validate(upgraded), hashlib.sha256(data).hexdigest()


def is_estimate_file(path: str | Path) -> bool:
    """An estimate file lists blocks; a building model lists levels. A file that cannot be read is
    neither (``load_model`` says why)."""
    try:
        raw = yamlio.load(Path(path).read_bytes())
    except (OSError, yaml.YAMLError):
        return False
    return isinstance(raw, dict) and "blocks" in raw and "levels" not in raw


def load_estimate(
    path: str | Path, rules: str | None = None
) -> tuple[Estimate, str, dict[str, tuple[ProjectModel, RuleSet, str]]]:
    """The estimate, the SHA-256 of its file, and block id -> the block's building model, rule
    set and the model file's SHA-256. A block's model file is read relative to the estimate
    file. Its rule set is ``rules`` when given (a preset name, or a file relative to the working
    folder), else the one its model names (a preset, or a file relative to the model)."""
    path = Path(path)
    data = path.read_bytes()
    raw = yamlio.load(data)
    if not isinstance(raw, dict):
        raise ValueError(f"{path}: expected a YAML mapping at the top level")
    upgraded, _ = upgrade_estimate_data(raw)
    estimate = Estimate.model_validate(upgraded)
    every = load_ruleset(rules) if rules else None
    blocks: dict[str, tuple[ProjectModel, RuleSet, str]] = {}
    for block in estimate.blocks:
        if block.model is None:
            raise ValueError(
                f"block {block.id} is the app project '{block.project}': the command line reads "
                "each block from a building model file (model: path)"
            )
        model_path = path.parent / block.model
        try:
            model, sha256 = load_model(model_path)
        except ValidationError as exc:
            problems = describe_errors(exc, yamlio.load(model_path.read_bytes()))
            raise ValueError(
                f"block {block.id} ({model_path}): invalid building model: " + "; ".join(problems)
            ) from exc
        ruleset = every
        if ruleset is None:
            named = Path(model.ruleset)
            if named.suffix.lower() in {".yaml", ".yml"} and not named.is_absolute():
                named = model_path.parent / named
                ruleset = load_ruleset(named)
            else:
                ruleset = load_ruleset(model.ruleset)
        blocks[block.id] = (model, ruleset, sha256)
    return estimate, hashlib.sha256(data).hexdigest(), blocks


def validate_model_data(raw: Any) -> tuple[ProjectModel | None, list[str]]:
    """Validates a model given as plain data; returns (model, []) or (None, problems)."""
    if not isinstance(raw, dict):
        return None, ["expected a mapping (YAML/JSON object) at the top level"]
    try:
        upgraded, _ = upgrade_model_data(raw)
        return ProjectModel.model_validate(upgraded), []
    except SchemaVersionError as exc:
        return None, [str(exc)]
    except ValidationError as exc:
        return None, describe_errors(exc, raw)


def describe_errors(exc: ValidationError, raw: dict[str, Any]) -> list[str]:
    """One readable line per problem, naming entries by id where possible:
    "rooms[3] GF-ROOM-3600x3000 > name: not filled in"."""
    problems: list[str] = []
    for err in exc.errors():
        message = plain_message(err)
        if message.startswith(_MODEL_ERROR_PREFIX):
            problems += [
                line.strip().removeprefix("- ")
                for line in message.removeprefix(_MODEL_ERROR_PREFIX).splitlines()
                if line.strip()
            ]
            continue
        where = _location(err["loc"], raw)
        problems.append(f"{where}: {message}" if where else message)
    return problems


def plain_message(err: Mapping[str, Any]) -> str:
    """One error of the validator (``ValidationError.errors()``) in plain words. What
    BuildMetric's own checks say is kept as it is, and so is a kind of error not listed here."""
    kind, given, ctx = str(err["type"]), err.get("input"), err.get("ctx") or {}
    loc = err.get("loc") or ()
    empty = kind == "too_short" and ctx.get("actual_length") == 0
    if (empty or kind == "missing") and loc and loc[-1] in _ADD_FIRST:
        return _ADD_FIRST[str(loc[-1])]
    if kind == "missing":
        return _MISSING
    if kind == "extra_forbidden":
        return "not a field BuildMetric knows: check its spelling, or take it out"
    if kind == "list_type":
        return _LIST
    if kind in ("model_type", "dict_type", "model_attributes_type"):
        return _ENTRY
    if given is None or given == "" or (kind == "string_too_short" and not str(given).strip()):
        return _MISSING
    said = _said(given)
    if kind in _WORDS:
        return f"{_WORDS[kind]}{said}"
    if kind in ("literal_error", "enum"):
        return f"must be one of {ctx['expected']}{said}"
    if kind == "greater_than":
        return f"must be more than {ctx['gt']}{said}"
    if kind == "greater_than_equal":
        return f"must be {ctx['ge']} or more{said}"
    if kind == "less_than":
        return f"must be less than {ctx['lt']}{said}"
    if kind == "less_than_equal":
        return f"must be {ctx['le']} or less{said}"
    if kind == "too_short":
        return f"needs at least {ctx['min_length']} entries, not {ctx['actual_length']}"
    if kind == "too_long":
        return f"can have at most {ctx['max_length']} entries, not {ctx['actual_length']}"
    if kind == "string_too_long":
        return f"can have at most {ctx['max_length']} characters, not {len(str(given))}"
    return str(err["msg"]).removeprefix("Value error, ")


def _said(given: Any) -> str:
    """ ", not '3.2m'": the value refused, when it is one a person typed."""
    if isinstance(given, bool) or not isinstance(given, str | int | float):
        return ""
    text = repr(given) if isinstance(given, str) else str(given)
    return f", not {text}" if len(text) <= _SHOWN else ""


def _location(loc: tuple[Any, ...], raw: dict[str, Any]) -> str:
    parts: list[str] = []
    node: Any = raw
    for key in loc:
        if isinstance(key, int) and parts:
            parts[-1] += f"[{key}]"
            node = node[key] if isinstance(node, list) and key < len(node) else None
            name = next(
                (node.get(k) for k in _ENTRY_KEYS if isinstance(node, dict) and node.get(k)), None
            )
            if name is not None:
                parts[-1] += f" {name}"
        else:
            parts.append(str(key))
            node = node.get(key) if isinstance(node, dict) else None
    return " > ".join(parts)
