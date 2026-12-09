"""Explicit stored-schema versioning and migrations for projects and estimates (M10g).

Models and estimates carry ``schema_version`` (currently ``"0.1"``). Missing or ``"0.0"``
entries are deterministically upgraded in memory on load and can be upgraded in place on disk
after taking a snapshot; future or unrecognized versions fail loudly instead of silently
dropping fields.
"""

from __future__ import annotations

import copy
from collections.abc import Mapping
from typing import Any

CURRENT_MODEL_SCHEMA = "0.1"
CURRENT_ESTIMATE_SCHEMA = "0.1"

SUPPORTED_MODEL_SCHEMAS = frozenset({"0.0", "0.1"})
SUPPORTED_ESTIMATE_SCHEMAS = frozenset({"0.0", "0.1"})

_MODEL_LIST_FIELDS = (
    "levels",
    "opening_types",
    "rooms",
    "openings",
    "walls",
    "beams",
    "external_faces",
    "footing_types",
    "footings",
    "column_types",
    "columns",
    "frame_beams",
    "slabs",
    "lintels",
    "staircases",
    "extra_height_areas",
    "bar_groups",
    "boq_items",
)

_ESTIMATE_LIST_FIELDS = (
    "blocks",
    "agreement",
    "extra_items",
    "original",
    "progress",
    "adjustments",
    "materials",
    "consumption",
)


class SchemaVersionError(ValueError):
    """Raised when a model or estimate declares a newer or unknown schema_version."""


def check_schema_version(
    raw: Mapping[str, Any],
    *,
    kind: str,
    current: str,
    supported: frozenset[str],
) -> str:
    """Validates and returns the schema_version recorded in ``raw`` (``"0.0"`` if absent)."""
    ver = raw.get("schema_version")
    if ver is None:
        return "0.0"
    if not isinstance(ver, str) or not ver.strip():
        raise SchemaVersionError(
            f"{kind} schema_version {ver!r} is invalid; expected a string such as {current!r}"
        )
    if ver not in supported:
        allowed = ", ".join(sorted(supported))
        raise SchemaVersionError(
            f"{kind} uses schema_version {ver!r}, which this BuildMetric does not support "
            f"(supports: {allowed}); upgrade BuildMetric before opening it"
        )
    return ver


def upgrade_model_data(raw: Mapping[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """Returns an upgraded copy of raw project model data and human-readable migration notes.

    Raises ``SchemaVersionError`` if ``schema_version`` is newer than ``CURRENT_MODEL_SCHEMA``
    or invalid. Does not mutate ``raw``.
    """
    data = copy.deepcopy(dict(raw))
    had_key = "schema_version" in data and data.get("schema_version") is not None
    ver = check_schema_version(
        data,
        kind="building model",
        current=CURRENT_MODEL_SCHEMA,
        supported=SUPPORTED_MODEL_SCHEMAS,
    )
    if ver == CURRENT_MODEL_SCHEMA:
        return data, []

    notes: list[str] = []
    if not had_key:
        notes.append(f"added schema_version {CURRENT_MODEL_SCHEMA}")
    else:
        notes.append(f"upgraded schema_version {ver} -> {CURRENT_MODEL_SCHEMA}")
    data["schema_version"] = CURRENT_MODEL_SCHEMA
    for key in _MODEL_LIST_FIELDS:
        if key in data and data[key] is None:
            data[key] = []
            notes.append(f"normalized null {key} -> []")
    return data, notes


def upgrade_estimate_data(raw: Mapping[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """Returns an upgraded copy of raw estimate data and human-readable migration notes.

    Raises ``SchemaVersionError`` if ``schema_version`` is newer than
    ``CURRENT_ESTIMATE_SCHEMA`` or invalid. Does not mutate ``raw``.
    """
    data = copy.deepcopy(dict(raw))
    had_key = "schema_version" in data and data.get("schema_version") is not None
    ver = check_schema_version(
        data,
        kind="estimate",
        current=CURRENT_ESTIMATE_SCHEMA,
        supported=SUPPORTED_ESTIMATE_SCHEMAS,
    )
    if ver == CURRENT_ESTIMATE_SCHEMA:
        return data, []

    notes: list[str] = []
    if not had_key:
        notes.append(f"added schema_version {CURRENT_ESTIMATE_SCHEMA}")
    else:
        notes.append(f"upgraded schema_version {ver} -> {CURRENT_ESTIMATE_SCHEMA}")
    data["schema_version"] = CURRENT_ESTIMATE_SCHEMA
    for key in _ESTIMATE_LIST_FIELDS:
        if key in data and data[key] is None:
            data[key] = []
            notes.append(f"normalized null {key} -> []")
    if "charges" in data and data["charges"] is None:
        data["charges"] = {}
        notes.append("normalized null charges -> {}")
    return data, notes
