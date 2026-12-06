"""Loading and validating building models."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

import yaml
from pydantic import ValidationError

from buildmetric.model.building import ProjectModel

_MODEL_ERROR_PREFIX = "invalid building model:"
_ENTRY_KEYS = ("id", "tag", "code")


def load_model(path: str | Path) -> tuple[ProjectModel, str]:
    """Returns the validated model and the SHA-256 of the file (recorded in outputs)."""
    data = Path(path).read_bytes()
    raw = yaml.safe_load(data)
    if not isinstance(raw, dict):
        raise ValueError(f"{path}: expected a YAML mapping at the top level")
    return ProjectModel.model_validate(raw), hashlib.sha256(data).hexdigest()


def validate_model_data(raw: Any) -> tuple[ProjectModel | None, list[str]]:
    """Validates a model given as plain data; returns (model, []) or (None, problems)."""
    if not isinstance(raw, dict):
        return None, ["expected a mapping (YAML/JSON object) at the top level"]
    try:
        return ProjectModel.model_validate(raw), []
    except ValidationError as exc:
        return None, describe_errors(exc, raw)


def describe_errors(exc: ValidationError, raw: dict[str, Any]) -> list[str]:
    """One readable line per problem, naming entries by id where possible:
    "rooms[3] GF-ROOM-3600x3000 > name: Input should be a valid string"."""
    problems: list[str] = []
    for err in exc.errors():
        message = str(err["msg"]).removeprefix("Value error, ")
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
