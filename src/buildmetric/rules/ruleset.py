"""Measurement rule sets: versioned, configurable conventions with citations.

Calculators read conventions from here instead of hard-coding them. A rule set stays
DRAFT_UNCONFIRMED until the engineer-in-charge confirms it for a project.
"""

from __future__ import annotations

from collections.abc import Iterator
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
    #: Opening kinds whose sill surface is finished, added with the jambs and soffit when the
    #: opening band says add_jambs. Other kinds (doors) have no sill surface to finish.
    sill_surface_kinds: list[OpeningKind]

    @model_validator(mode="after")
    def _bands_ordered(self) -> WallFinishRules:
        _check_bands(self.bands)
        return self

    def band_for(self, area_m2: Decimal) -> OpeningBand:
        return _band_for(self.bands, area_m2)


class CeilingRules(_Strict):
    """Rules for ceiling finishes."""

    #: The sides of beams below the slab are finished with the ceiling and measured with it:
    #: Nos (exposed sides x beams) x length x depth below the slab. Their soffits lie within
    #: the room's L x B, which is measured already.
    measure_beam_sides: bool


class ExternalFinishRules(_Strict):
    """Rules for finishes to the outside faces of walls (external plaster)."""

    bands: list[OpeningBand] = Field(min_length=1)
    #: one_face band: the share of an opening deducted from the outside face (the inside face
    #: carries another finish).
    one_face_factor: Dec
    #: Bands that add jambs: the depth of the outside reveal as a share of the wall thickness.
    reveal_depth_share: Dec
    #: Opening kinds whose sill surface is finished with the reveals (doors have none).
    sill_surface_kinds: list[OpeningKind]

    @model_validator(mode="after")
    def _bands_ordered(self) -> ExternalFinishRules:
        _check_bands(self.bands)
        if not 0 < self.reveal_depth_share <= 1:
            raise ValueError("reveal_depth_share must be above 0 and at most 1")
        return self

    def band_for(self, area_m2: Decimal) -> OpeningBand:
        return _band_for(self.bands, area_m2)


def _check_bands(bands: list[OpeningBand]) -> None:
    if bands[-1].max_area_m2 is not None:
        raise ValueError("the last opening band must have max_area_m2: null (no upper limit)")
    limits = [b.max_area_m2 for b in bands[:-1]]
    if any(limit is None for limit in limits):
        raise ValueError("only the last opening band may have max_area_m2: null")
    if any(a >= b for a, b in pairwise(limits)):
        raise ValueError("opening band limits must be strictly increasing")


def _band_for(bands: list[OpeningBand], area_m2: Decimal) -> OpeningBand:
    for band in bands:
        if band.max_area_m2 is None or area_m2 <= band.max_area_m2:
            return band
    raise AssertionError("unreachable: last band is unbounded")


class FlooringRules(_Strict):
    include_door_sills: bool
    sill_opening_kinds: list[OpeningKind]


class SkirtingRules(_Strict):
    #: Openings that cut the skirting are deducted: by area (Sqm), an opening whose sill is below
    #: the skirting height; by running length (Rmt), see rmt_max_sill_mm.
    deduct_openings_below_skirting: bool
    #: Skirting by running length has no height: an opening is deducted when its sill is at or
    #: below this height (mm above floor), i.e. it reaches the floor.
    rmt_max_sill_mm: int = Field(ge=0)


class BrickworkRules(_Strict):
    #: Openings with area <= this are not deducted from masonry.
    min_deductible_opening_m2: Dec


class OpeningsRules(_Strict):
    """Rules for door and window items (shutters, frames, fittings)."""

    #: Kinds whose frame has a sill member, i.e. is framed on four sides. Other kinds (doors) are
    #: framed on the two jambs and the head only. Sets frame lengths (2 x height + width, plus
    #: the width again with a sill) and shutter heights inside the frame.
    frame_sill_kinds: list[OpeningKind]


class RoundingRules(_Strict):
    quantity_decimals: int = Field(3, ge=0, le=6)
    #: line: each line's quantity is rounded and the item total adds up the rounded lines;
    #: item_total: lines (and their group and level totals) are left unrounded, only the item
    #: total is rounded.
    round_at: Literal["line", "item_total"] = "line"


class ExcavationRules(_Strict):
    """Excavation for footings (measured by the structural calculators)."""

    #: Working space added on every side, beyond the face named by working_space_from.
    working_space_mm: int = Field(ge=0)
    #: pcc: beyond the edge of the PCC bed under the footing; footing: beyond the footing.
    working_space_from: Literal["pcc", "footing"]


class ConcreteRules(_Strict):
    """Which member a junction of columns, beams and slabs is measured with, so each volume is
    measured once."""

    #: storey: columns their full storey height (top of footing or floor to top of the floor
    #: above); to_slab_soffit: up to the underside of the slab above.
    column_height: Literal["storey", "to_slab_soffit"]
    #: overall: beams their full depth, slabs clear between beams; below_slab: beams from the
    #: slab soffit down, slabs through.
    beam_depth: Literal["overall", "below_slab"]
    #: Stair landing beams: their full depth, or the depth below the waist slab.
    landing_beam_depth: Literal["overall", "below_waist"]
    #: Openings in concrete up to this area are not deducted.
    min_deductible_opening_m2: Dec


class FormworkRules(_Strict):
    """Which faces of a member are formed (measured as the area in contact with the concrete)."""

    #: below_slab: beam sides from the slab soffit down, D - slab thickness each (the slab's
    #: soffit formwork covers the rest); overall: the full depth D.
    beam_sides: Literal["below_slab", "overall"]
    #: Beams cast on the ground or a PCC bed (tie and plinth beams) have a formed soffit; false:
    #: their two sides only.
    ground_beam_soffit: bool
    #: Openings in formed surfaces up to this area each are not deducted.
    min_deductible_opening_m2: Dec
    #: The sides of the PCC bed under a footing are formed (measured with the footing).
    pcc_bed_sides: bool
    #: The sloped top of a footing is not formed up to this inclination (degrees from the
    #: horizontal); a steeper slope needs its top faces formed, which are not computed: its
    #: line says so (MISSING_INFO).
    max_unformed_slope_deg: Dec = Field(ge=0, le=90)
    #: Edges of slabs, landings, flights and risers up to this thickness are measured in
    #: running metres; a thicker edge is formwork by area (its line says MISSING_INFO).
    edge_rmt_max_mm: int = Field(ge=0)
    #: Formwork propped higher than this (mm) is measured again, by plan area, by the
    #: extra-for-height item ...
    extra_height_above_mm: int = Field(ge=0)
    #: ... once for each stage of this height, or part of it, above that (Nos x stages).
    extra_height_stage_mm: int = Field(gt=0)


class RuleSet(_Strict):
    id: str
    version: str
    status: Literal["DRAFT_UNCONFIRMED", "CONFIRMED"]
    confirmed_by: str | None = None
    confirmed_on: date | None = None
    description: str = ""
    #: For a project's edited rule set: the packaged preset (id@version) it was edited from.
    #: An edited rule set has its own id, so a workbook never names the preset for rules that
    #: differ from it.
    based_on: str | None = None
    rounding: RoundingRules
    #: Merge lines that are identical except for Nos (e.g. 14 identical rooms -> one line).
    consolidate_identical_lines: bool = True
    flooring: FlooringRules
    skirting: SkirtingRules
    wall_plaster: WallFinishRules
    wall_paint: WallFinishRules
    #: Wall tiles and other dados: the finish zone runs from the floor (or the skirting top) to
    #: the room's dado height. None in rule sets written before dado items existed: such a
    #: rule set cannot measure dado items (their lines say so).
    dado: WallFinishRules | None = None
    #: Ceilings (beam sides) and external faces; None in rule sets written before they existed
    #: (see dado).
    ceiling: CeilingRules | None = None
    external_plaster: ExternalFinishRules | None = None
    brickwork: BrickworkRules
    #: Door and window items; None in rule sets written before they existed (see dado).
    openings: OpeningsRules | None = None
    #: Structural work (excavation, concrete, formwork); None in rule sets written before it
    #: existed (see dado).
    excavation: ExcavationRules | None = None
    concrete: ConcreteRules | None = None
    formwork: FormworkRules | None = None
    #: rule reference (e.g. "wall_plaster.shared_split") -> source / justification.
    citations: dict[str, str] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _confirmation(self) -> RuleSet:
        if self.status == "CONFIRMED" and not (self.confirmed_by and self.confirmed_on):
            raise ValueError("a CONFIRMED rule set needs confirmed_by and confirmed_on")
        if self.dado is not None and self.dado.exclude_dado_zone:
            raise ValueError("dado.exclude_dado_zone must be false: the dado is its own zone")
        return self

    @property
    def ref(self) -> str:
        return f"{self.id}@{self.version}"

    def rule_refs(self) -> list[str]:
        """Every convention in the rule set as a dotted reference ("wall_plaster.bands"; the
        opening bands count as one rule)."""
        return [r for r in _refs(self) if r not in _IDENTITY]

    def citation_problems(self) -> list[str]:
        """Rules without a citation, and citations of rules that do not exist."""
        refs = self.rule_refs()
        problems = [f"{r}: no citation" for r in refs if not self.citations.get(r, "").strip()]
        problems += [f"citations.{c}: no such rule" for c in self.citations if c not in refs]
        return problems

    def confirmed(self, by: str, on: date) -> RuleSet:
        """A copy confirmed by ``by`` on ``on`` (the engineer-in-charge's statement)."""
        return self.model_copy(
            update={"status": "CONFIRMED", "confirmed_by": by.strip(), "confirmed_on": on}
        )

    def same_rules(self, other: RuleSet) -> bool:
        """The same conventions and citations (names, status and confirmation aside)."""
        return self.model_dump(exclude=_IDENTITY - {"citations"}) == other.model_dump(
            exclude=_IDENTITY - {"citations"}
        )

    def unconfirmed(self) -> RuleSet:
        return self.model_copy(
            update={"status": "DRAFT_UNCONFIRMED", "confirmed_by": None, "confirmed_on": None}
        )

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


#: Fields that say what the rule set is, not how anything is measured.
_IDENTITY = {
    "id",
    "version",
    "status",
    "confirmed_by",
    "confirmed_on",
    "description",
    "based_on",
    "citations",
}


def _refs(model: BaseModel, prefix: str = "") -> Iterator[str]:
    for name in type(model).model_fields:
        value = getattr(model, name)
        if isinstance(value, BaseModel):
            yield from _refs(value, f"{prefix}{name}.")
        elif value is not None or name in _IDENTITY:
            yield f"{prefix}{name}"  # a rule block the rule set does not have is no rule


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
