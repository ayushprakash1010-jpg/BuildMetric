"""Measurement rule sets: versioned, configurable conventions with citations.

Calculators read conventions from here instead of hard-coding them. A rule set stays
DRAFT_UNCONFIRMED until the engineer-in-charge confirms it for a project.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from importlib import resources
from itertools import pairwise
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

from buildmetric.model.enums import OpeningKind
from buildmetric.units import Dec

PRESET_PACKAGE = "buildmetric.rules.presets"


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class OpeningBand(_Strict):
    """Deduction behaviour for openings up to ``max_area_m2`` (None = no upper limit)."""

    max_area_m2: Dec | None = None
    mode: Literal["none", "one_face", "all_faces"]
    add_jambs: bool = False


class WallFinishRules(_Strict):
    """Rules for room-wise wall finishes (plaster, paint)."""

    bands: list[OpeningBand] = Field(min_length=1)
    #: one_face band, both sides of the opening carry this finish category: factor per side.
    shared_split: Dec
    #: one_face band, only one side carries this finish category.
    single_side_factor: Dec
    #: Finish is not measured over the dado zone (tiles replace it).
    exclude_dado_zone: bool
    #: Finish is not measured over the skirting zone.
    exclude_skirting_zone: bool

    @model_validator(mode="after")
    def _bands_ordered(self) -> WallFinishRules:
        if self.bands[-1].max_area_m2 is not None:
            raise ValueError("the last opening band must have max_area_m2: null (no upper limit)")
        limits = [b.max_area_m2 for b in self.bands[:-1]]
        if any(limit is None for limit in limits):
            raise ValueError("only the last opening band may have max_area_m2: null")
        if any(a >= b for a, b in pairwise(limits)):
            raise ValueError("opening band limits must be strictly increasing")
        return self

    def band_for(self, area_m2: Decimal) -> OpeningBand:
        for band in self.bands:
            if band.max_area_m2 is None or area_m2 <= band.max_area_m2:
                return band
        raise AssertionError("unreachable: last band is unbounded")


class FlooringRules(_Strict):
    include_door_sills: bool
    sill_opening_kinds: list[OpeningKind]


class SkirtingRules(_Strict):
    deduct_openings_below_skirting: bool


class BrickworkRules(_Strict):
    #: Openings with area <= this are not deducted from masonry.
    min_deductible_opening_m2: Dec


class RoundingRules(_Strict):
    quantity_decimals: int = Field(3, ge=0, le=6)


class RuleSet(_Strict):
    id: str
    version: str
    status: Literal["DRAFT_UNCONFIRMED", "CONFIRMED"]
    confirmed_by: str | None = None
    confirmed_on: date | None = None
    description: str = ""
    rounding: RoundingRules
    #: Merge lines that are identical except for Nos (e.g. 14 identical rooms -> one line).
    consolidate_identical_lines: bool = True
    flooring: FlooringRules
    skirting: SkirtingRules
    wall_plaster: WallFinishRules
    wall_paint: WallFinishRules
    brickwork: BrickworkRules
    #: rule reference (e.g. "wall_plaster.shared_split") -> source / justification.
    citations: dict[str, str] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _confirmation(self) -> RuleSet:
        if self.status == "CONFIRMED" and not (self.confirmed_by and self.confirmed_on):
            raise ValueError("a CONFIRMED rule set needs confirmed_by and confirmed_on")
        return self

    @property
    def ref(self) -> str:
        return f"{self.id}@{self.version}"

    def describe(self, rule_ref: str) -> str:
        """Human-readable value of a rule reference such as 'wall_plaster.bands'."""
        value: object = self
        for part in rule_ref.split("."):
            value = getattr(value, part)
        if isinstance(value, list) and value and isinstance(value[0], OpeningBand):
            return _describe_bands(value)
        if isinstance(value, list):
            return ", ".join(str(v) for v in value)
        return str(value)


def _describe_bands(bands: list[OpeningBand]) -> str:
    action = {
        "none": "no deduction",
        "one_face": "deduct one face",
        "all_faces": "deduct all faces",
    }
    parts: list[str] = []
    lower: Decimal | None = None
    for band in bands:
        if band.max_area_m2 is None:
            area = f"A > {lower} m2"
        elif lower is None:
            area = f"A <= {band.max_area_m2} m2"
        else:
            area = f"{lower} < A <= {band.max_area_m2} m2"
        text = action[band.mode] + (", add jambs/soffit/sill" if band.add_jambs else "")
        parts.append(f"{area}: {text}")
        lower = band.max_area_m2
    return "; ".join(parts)


def list_presets() -> list[str]:
    files = resources.files(PRESET_PACKAGE).iterdir()
    return sorted(f.name.removesuffix(".yaml") for f in files if f.name.endswith(".yaml"))


def load_ruleset(name_or_path: str | Path) -> RuleSet:
    """Load a rule set from a YAML file path or by preset name."""
    path = Path(name_or_path)
    if path.suffix.lower() in {".yaml", ".yml"}:
        text = path.read_text(encoding="utf-8")
    else:
        resource = resources.files(PRESET_PACKAGE).joinpath(f"{name_or_path}.yaml")
        if not resource.is_file():
            available = ", ".join(list_presets())
            raise ValueError(f"unknown rule-set preset '{name_or_path}' (available: {available})")
        text = resource.read_text(encoding="utf-8")
    return RuleSet.model_validate(yaml.safe_load(text))
