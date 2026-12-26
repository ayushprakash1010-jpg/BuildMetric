"""AI suggestions. Each one is checked against the building model's rules before it is shown,
carries provenance AI_INFERRED, and changes nothing until a human accepts it."""

from __future__ import annotations

import re
from typing import Any, Protocol

from pydantic import BaseModel, Field

from buildmetric.ai.client import Usage
from buildmetric.ai.gateway import without_prices
from buildmetric.boq import normal_unit
from buildmetric.drawing.layers import ROLES
from buildmetric.model.building import ALLOWED_UNITS, FINISH_CALCULATORS, ROOM_CALCULATORS
from buildmetric.model.enums import OpeningKind, Provenance

#: "manual" is a person's own lines, never a suggestion; "same_as" names another item, which a
#: person chooses.
CALCULATORS = [c for c in ALLOWED_UNITS if c not in ("manual", "same_as", "not_measured")]
_FINISH_KEY = re.compile(r"[a-z][a-z0-9_]{0,23}")
#: Items per request: long BOQs (500+ items) are sent in several requests, none dropped.
BATCH = 60


class JsonModel(Protocol):
    """What a task asks: a project's ``Gateway`` (a fake in the tests)."""

    def generate_json(
        self, prompt: str, schema: dict[str, Any], *, task: str = ...
    ) -> tuple[Any, Usage | None]: ...


class BoqSuggestion(BaseModel):
    code: str
    calculator: str | None
    unit: str | None = None
    finish: str | None = None
    material: str | None = None
    thickness_mm: list[int] | None = None
    #: Door/window items: the kinds of opening the item covers.
    kinds: list[str] | None = None
    confidence: float
    reason: str
    notes: list[str] = Field(default_factory=list)
    provenance: str = Provenance.AI_INFERRED.value


class RoomFinishSuggestion(BaseModel):
    name: str
    finishes: dict[str, str]
    confidence: float
    reason: str
    provenance: str = Provenance.AI_INFERRED.value


class LayerSuggestion(BaseModel):
    layer: str
    role: str
    provenance: str = Provenance.AI_INFERRED.value


#: What each calculator measures, for the AI (mapping BOQ items, and checking them).
CALCULATOR_GUIDE = """\
- flooring: floor finishes (tiles, stone, kota, IPS), measured in Sqm; includes door sills.
- skirting: skirting along walls, Sqm or Rmt.
- dado: wall tiles or other dado on walls up to a dado height (toilets, kitchens), Sqm.
- wall_plaster: plaster to internal walls, Sqm.
- wall_paint: painting/distempering internal walls, Sqm.
- ceiling_plaster: plaster to ceilings/soffits, Sqm.
- ceiling_paint: painting, distempering or whitewashing ceilings/soffits, Sqm.
- external_plaster: plaster or other finish to the outside faces of external walls, Sqm.
- external_paint: exterior painting/weatherproof coat to the outside faces of external walls, Sqm.
- brickwork: brick or block masonry walls, Cum (or Sqm for half-brick walls).
- openings: door and window items measured per opening: shutters, windows, ventilators or
  glazing by area (Sqm), frames by length (Rmt), fittings counted per door or window (Nos).
- excavation: earthwork in excavation for foundations, Cum.
- footing_pcc: lean cement concrete (1:4:8, 1:5:10, PCC) as a bed under footings, Cum.
- footing_concrete, column_concrete, beam_concrete, slab_concrete, lintel_concrete,
  stair_concrete: reinforced cement concrete in those members, Cum.
- footing_formwork, column_formwork, beam_formwork, slab_formwork, lintel_formwork,
  stair_formwork, landing_formwork: centering and shuttering of those members, Sqm.
- edge_formwork: centering and shuttering of slab or stair edges by length, Rmt.
- extra_height_formwork: extra for centering and shuttering at a greater height, Sqm.
- reinforcement: steel reinforcement bars by weight, MT or Kg.
- derived: filling, or another item worked out from other items' totals.
- none: not measured by any of these (plumbing, electrical, waterproofing, sanitary ware, ...)."""

_BOQ_PROMPT = """You help a billing engineer on Indian public-works projects. Map each bill of
quantities (BOQ) item to the BuildMetric calculator that measures it.

Calculators:
{guide}

For flooring, skirting, dado, wall_plaster, wall_paint, ceiling_plaster, ceiling_paint,
external_plaster and external_paint also give a short
finish key (lowercase letters/digits/underscore, e.g. vitrified, kota, ceramic, plaster12,
emulsion) that will link rooms to the item; reuse one key for items describing the same material.
For brickwork give the material (brick, block, ...) and the wall thickness in mm if the
description states it. For openings give the kinds of opening the item covers (door, window,
ventilator, glazing, opening).
Use only what each description says. Give a confidence from 0 to 1 and a one-sentence reason that
quotes the words that decided it.
{used}
Items (code | unit | description):
{items}
""".replace("{guide}", CALCULATOR_GUIDE)

_FINISH_PROMPT = """You help a billing engineer on Indian public-works projects. For each room name
below, choose which finish of each kind the room most likely gets, using only the finish keys
listed (or null when none fits or you cannot tell). Typical practice: toilets, baths and W.C. get
ceramic or anti-skid floors and glazed tile dado; rooms, offices and halls get vitrified or similar
floors; stores and service rooms get cheaper finishes. Give a confidence from 0 to 1 and a
one-sentence reason.

Finish keys available (kind: key = BOQ description):
{keys}

Room names:
{rooms}
"""

_LAYER_PROMPT = """These are layer names from an architectural floor plan exported from AutoCAD
(Indian practice). Say what each layer holds. Roles: wall (wall outlines), column (column
outlines or hatch), door (door leaves and swings), window (windows, ventilators, glazing), tag
(door/window tags such as D1, W2), dimension (dimension lines and text), text (room names and
notes), grid (grid lines and grid bubbles), other (furniture, hatch, title block, anything else).

Layers:
{layers}
"""


def _batches(values: list[Any], size: int = BATCH) -> list[list[Any]]:
    return [values[i : i + size] for i in range(0, len(values), size)]


def suggest_boq_mapping(model: JsonModel, items: list[dict[str, Any]]) -> list[BoqSuggestion]:
    """Suggestions for every item with a code and a description, asked in batches. Finish keys
    chosen in earlier batches are passed on, so one material keeps one key."""
    items = [i for i in items if i.get("code") and i.get("description")]
    out: list[BoqSuggestion] = []
    keys: list[str] = []
    for batch in _batches(items):
        used = (
            "Finish keys already chosen for other items (reuse them for the same material): "
            f"{', '.join(keys)}.\n"
            if keys
            else ""
        )
        for suggestion in _boq_batch(model, batch, used):
            out.append(suggestion)
            if suggestion.finish and suggestion.finish not in keys:
                keys.append(suggestion.finish)
    return out


def _boq_batch(model: JsonModel, items: list[dict[str, Any]], used: str) -> list[BoqSuggestion]:
    listing = "\n".join(
        f"{i['code']} | {i.get('unit') or '?'} | "
        f"{without_prices(' '.join(str(i['description']).split()))}"
        for i in items
    )
    schema = {
        "type": "object",
        "properties": {
            "items": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "code": {"type": "string"},
                        "calculator": {"type": "string", "enum": [*CALCULATORS, "none"]},
                        "finish": {"type": ["string", "null"]},
                        "material": {"type": ["string", "null"]},
                        "thickness_mm": {
                            "type": ["array", "null"],
                            "items": {"type": "integer"},
                        },
                        "kinds": {
                            "type": ["array", "null"],
                            "items": {"type": "string", "enum": [k.value for k in OpeningKind]},
                        },
                        "confidence": {"type": "number"},
                        "reason": {"type": "string"},
                    },
                    "required": ["code", "calculator", "confidence", "reason"],
                },
            }
        },
        "required": ["items"],
    }
    answer, _ = model.generate_json(
        _BOQ_PROMPT.format(items=listing, used=used), schema, task="boq_mapping"
    )
    by_code = {str(i["code"]): i for i in items}
    out: list[BoqSuggestion] = []
    for raw in _list(answer, "items"):
        code = str(raw.get("code", ""))
        if code not in by_code:
            continue  # not asked, or answered twice
        out.append(_check_boq(raw, by_code.pop(code)))
    return out


def _check_boq(raw: dict[str, Any], item: dict[str, Any]) -> BoqSuggestion:
    notes: list[str] = []
    calculator = raw.get("calculator")
    if calculator not in CALCULATORS:
        calculator = None
    unit = normal_unit(item.get("unit")) or item.get("unit")
    if calculator and unit and unit not in {u.value for u in ALLOWED_UNITS[calculator]}:
        notes.append(f"Unit {unit} does not suit {calculator}; check the item.")
    finish = raw.get("finish")
    if calculator in FINISH_CALCULATORS:
        finish = (finish or "").strip().lower()
        if not _FINISH_KEY.fullmatch(finish):
            notes.append("No usable finish key suggested; enter one.")
            finish = None
    else:
        finish = None
    material = raw.get("material") if calculator == "brickwork" else None
    thickness = raw.get("thickness_mm") if calculator == "brickwork" else None
    if thickness is not None:
        thickness = [t for t in thickness if isinstance(t, int) and 50 <= t <= 1000] or None
    kinds = None
    if calculator == "openings":
        valid = {k.value for k in OpeningKind}
        kinds = [k for k in raw.get("kinds") or [] if k in valid] or None
        if kinds is None:
            # The item stays incomplete (the model lists it as a problem) until a person says
            # which openings it measures.
            notes.append("Which openings it measures is unclear: set its tags or kinds.")
    confidence = raw.get("confidence")
    return BoqSuggestion(
        code=str(item["code"]),
        calculator=calculator,
        unit=unit,
        finish=finish,
        material=material,
        thickness_mm=thickness,
        kinds=kinds,
        confidence=float(confidence) if isinstance(confidence, int | float) else 0.0,
        reason=str(raw.get("reason", ""))[:300],
        notes=notes,
    )


def suggest_room_finishes(
    model: JsonModel, room_names: list[str], items: list[dict[str, Any]]
) -> list[RoomFinishSuggestion]:
    keys: dict[str, dict[str, str]] = {}
    for item in items:
        calc, finish = item.get("calculator"), item.get("finish")
        if calc in ROOM_CALCULATORS and finish:
            # Blanked before it is cut short: "950 per s" would no longer look like a price.
            words = without_prices(" ".join(str(item.get("description", "")).split()))
            keys.setdefault(calc, {})[finish] = words[:120]
    names = sorted({n for n in room_names if n})
    if not keys or not names:
        return []
    out: list[RoomFinishSuggestion] = []
    for batch in _batches(names):
        out += _finish_batch(model, batch, keys)
    return out


def _finish_batch(
    model: JsonModel, names: list[str], keys: dict[str, dict[str, str]]
) -> list[RoomFinishSuggestion]:
    listing = "\n".join(
        f"{calc}: {key} = {desc}" for calc, found in keys.items() for key, desc in found.items()
    )
    properties: dict[str, Any] = {
        "name": {"type": "string"},
        "confidence": {"type": "number"},
        "reason": {"type": "string"},
    }
    for calc, found in keys.items():
        properties[calc] = {"type": ["string", "null"], "enum": [*sorted(found), None]}
    schema = {
        "type": "object",
        "properties": {
            "rooms": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": properties,
                    "required": ["name", "confidence", "reason"],
                },
            }
        },
        "required": ["rooms"],
    }
    answer, _ = model.generate_json(
        _FINISH_PROMPT.format(keys=listing, rooms="\n".join(names)), schema, task="room_finishes"
    )
    out = []
    left = set(names)
    for raw in _list(answer, "rooms"):
        name = raw.get("name")
        if name not in left:
            continue  # not asked, or answered twice
        left.discard(name)
        finishes = {calc: raw[calc] for calc in keys if raw.get(calc) in keys[calc]}
        confidence = raw.get("confidence")
        out.append(
            RoomFinishSuggestion(
                name=name,
                finishes=finishes,
                confidence=float(confidence) if isinstance(confidence, int | float) else 0.0,
                reason=str(raw.get("reason", ""))[:300],
            )
        )
    return out


def suggest_layer_roles(model: JsonModel, layers: list[str]) -> list[LayerSuggestion]:
    out: list[LayerSuggestion] = []
    for batch in _batches([layer for layer in layers if layer]):
        out += _layer_batch(model, batch)
    return out


def _layer_batch(model: JsonModel, layers: list[str]) -> list[LayerSuggestion]:
    schema = {
        "type": "object",
        "properties": {
            "layers": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "name": {"type": "string"},
                        "role": {"type": "string", "enum": list(ROLES)},
                    },
                    "required": ["name", "role"],
                },
            }
        },
        "required": ["layers"],
    }
    answer, _ = model.generate_json(
        _LAYER_PROMPT.format(layers="\n".join(layers)), schema, task="layer_roles"
    )
    left = set(layers)
    out = []
    for raw in _list(answer, "layers"):
        if raw.get("name") in left and raw.get("role") in ROLES:
            left.discard(raw["name"])
            out.append(LayerSuggestion(layer=raw["name"], role=raw["role"]))
    return out


def _list(answer: Any, key: str) -> list[dict[str, Any]]:
    value = answer.get(key) if isinstance(answer, dict) else None
    return [v for v in value if isinstance(v, dict)] if isinstance(value, list) else []
