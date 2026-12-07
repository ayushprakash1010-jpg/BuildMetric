"""Builders for small synthetic building models. Synthetic data only, never real project data.

Builders return plain dicts (the same shape as the YAML input) so tests read like model files.
All lengths are millimetres.
"""

from __future__ import annotations

from collections.abc import Iterable
from decimal import Decimal
from pathlib import Path
from typing import Any

from buildmetric.model.building import ProjectModel
from buildmetric.model.results import ItemResult, MeasurementLine, TakeoffResult
from buildmetric.rules import RuleSet, load_ruleset
from buildmetric.takeoff import run_takeoff

SAMPLE = Path(__file__).resolve().parents[1] / "examples" / "sample_hostel.yaml"
PRESET = "india_pwd_default"


def level(id: str = "GF", name: str = "Ground Floor", **kw: Any) -> dict[str, Any]:
    return {"id": id, "name": name, "plaster_height_mm": 3000, "brick_height_mm": 2800, **kw}


def room(
    id: str,
    length: int = 3600,
    breadth: int = 3200,
    *,
    level: str = "GF",
    name: str = "Room",
    **kw: Any,
) -> dict[str, Any]:
    return {
        "id": id,
        "level": level,
        "name": name,
        "length_mm": length,
        "breadth_mm": breadth,
        **kw,
    }


def opening_type(
    tag: str, kind: str, width: int, height: int, sill: int = 0, **kw: Any
) -> dict[str, Any]:
    return {
        "tag": tag,
        "kind": kind,
        "width_mm": width,
        "height_mm": height,
        "sill_mm": sill,
        **kw,
    }


def opening(
    id: str, type: str, *, spaces: Iterable[str] = (), level: str = "GF", **kw: Any
) -> dict[str, Any]:
    return {"id": id, "type": type, "level": level, "spaces": list(spaces), **kw}


def wall(
    id: str,
    length: int,
    thickness: int,
    *,
    level: str = "GF",
    description: str | None = None,
    **kw: Any,
) -> dict[str, Any]:
    return {
        "id": id,
        "level": level,
        "description": description or f"Wall {id}",
        "length_mm": length,
        "thickness_mm": thickness,
        **kw,
    }


def item(code: str, calculator: str, unit: str = "Sqm", **kw: Any) -> dict[str, Any]:
    return {
        "code": code,
        "description": f"Synthetic item {code}",
        "unit": unit,
        "calculator": calculator,
        **kw,
    }


def make_model(
    *,
    items: Iterable[dict[str, Any]],
    levels: Iterable[dict[str, Any]] | None = None,
    opening_types: Iterable[dict[str, Any]] = (),
    rooms: Iterable[dict[str, Any]] = (),
    openings: Iterable[dict[str, Any]] = (),
    walls: Iterable[dict[str, Any]] = (),
    beams: Iterable[dict[str, Any]] = (),
    external_faces: Iterable[dict[str, Any]] = (),
    footing_types: Iterable[dict[str, Any]] = (),
    footings: Iterable[dict[str, Any]] = (),
    **sections: Iterable[dict[str, Any]],
) -> ProjectModel:
    """``sections``: further lists of the model by their key (column_types, columns, ...)."""
    return ProjectModel.model_validate(
        {
            "project": {"name_of_work": "Synthetic test building", "building": "Block T"},
            "levels": list(levels) if levels is not None else [level()],
            "opening_types": list(opening_types),
            "rooms": list(rooms),
            "openings": list(openings),
            "walls": list(walls),
            "beams": list(beams),
            "external_faces": list(external_faces),
            "footing_types": list(footing_types),
            "footings": list(footings),
            **{key: list(entries) for key, entries in sections.items()},
            "boq_items": list(items),
        }
    )


def rules(overrides: dict[str, Any] | None = None) -> RuleSet:
    """The default preset, with dotted-path overrides such as {"wall_plaster.shared_split": 1}."""
    data = load_ruleset(PRESET).model_dump(mode="json")
    for path, value in (overrides or {}).items():
        *parents, leaf = path.split(".")
        target = data
        for key in parents:
            target = target[key]
        target[leaf] = value
    return RuleSet.model_validate(data)


def takeoff(model: ProjectModel, rule_set: RuleSet | None = None) -> TakeoffResult:
    return run_takeoff(model, rule_set or rules())


def item_result(result: TakeoffResult, code: str) -> ItemResult:
    return next(r for r in result.items if r.item.code == code)


def at(lines: Iterable[MeasurementLine], location: str) -> list[MeasurementLine]:
    """The lines of one room or wall."""
    return [ln for ln in lines if ln.location == location]


def rows(lines: Iterable[MeasurementLine]) -> list[tuple[str, Decimal, Decimal | None]]:
    """(description, Nos, quantity) for each line, the way the measurement sheet reads."""
    return [(ln.description, ln.nos, ln.quantity) for ln in lines]
