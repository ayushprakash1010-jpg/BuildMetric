"""An estimate of several blocks (buildings) under one agreement.

Each block is an ordinary building model (``ProjectModel``), measured on its own; the estimate
adds up the blocks' item totals by BOQ code. A single building is an estimate of one block.
Contract data belongs to the estimate, never to a block: the agreement's schedule of quantities
and rates, the extra items and the charges (M7b); progress and the original technical sanction
later.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from buildmetric.model.building import BoqCode
from buildmetric.model.enums import Unit
from buildmetric.units import Dec

#: Characters Excel does not allow in a sheet name (a block's id begins its sheets' names).
SHEET_NAME_FORBIDDEN = frozenset("[]:*?/\\")
MAX_BLOCK_ID = 31


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class EstimateInfo(_Strict):
    name_of_work: str
    client: str | None = None
    agency: str | None = None
    agreement_no: str | None = None


class Block(_Strict):
    """One building of the estimate. Its id begins the names of its sheets in the workbook
    ("A Measurement"): letters, digits, spaces and most signs, but none of ``[ ] : * ? / \\``."""

    id: str
    name: str
    #: The block's building model: a YAML file, relative to the estimate file (command line).
    model: str | None = None
    #: Or a project of the local app, by id (the app's estimates).
    project: str | None = None

    @field_validator("id")
    @classmethod
    def _sheet_safe(cls, value: str) -> str:
        if not value or value != value.strip():
            raise ValueError("a block id must not be empty or begin or end with a space")
        if len(value) > MAX_BLOCK_ID:
            raise ValueError(f"block id '{value}' is longer than {MAX_BLOCK_ID} characters")
        bad = sorted(SHEET_NAME_FORBIDDEN & set(value))
        if bad:
            raise ValueError(
                f"block id '{value}' has {' '.join(bad)}: Excel does not allow them in sheet names"
            )
        if value.startswith("'"):
            raise ValueError(f"block id '{value}' must not begin with a quote (')")
        if any(ord(ch) < 32 for ch in value):
            raise ValueError(f"block id '{value}' has a control character")
        return value

    @model_validator(mode="after")
    def _one_source(self) -> Block:
        if (self.model is None) == (self.project is None):
            raise ValueError(
                f"block {self.id}: give either 'model' (a building model file) or 'project' "
                "(an app project), not both and not neither"
            )
        return self


class AgreementItem(_Strict):
    """A row of the agreement's schedule of quantities: an item (its BOQ code, description,
    unit, agreement quantity and rate) or a heading (``heading`` alone) over the items after it.
    A quantity or rate left out is missing, never taken as 0: its amount is MISSING_INFO."""

    heading: str | None = None
    code: BoqCode | None = None
    description: str | None = None
    unit: Unit | None = None
    #: The quantity the agreement was let for.
    qty: Dec | None = Field(None, ge=0)
    #: The agreement rate, in rupees per unit.
    rate: Dec | None = Field(None, ge=0)
    remark: str | None = None
    #: What a person should check in this row (set when it is imported from a BOQ file whose
    #: amount does not agree, or whose figures are not numbers): the item needs review until
    #: the note is cleared.
    review_note: str | None = None

    @model_validator(mode="after")
    def _item_or_heading(self) -> AgreementItem:
        fields = (
            self.code,
            self.description,
            self.unit,
            self.qty,
            self.rate,
            self.remark,
            self.review_note,
        )
        if self.heading is not None:
            if not self.heading.strip():
                raise ValueError("an agreement heading must not be empty")
            if any(value is not None for value in fields):
                raise ValueError(
                    f"agreement heading '{self.heading}': a heading has no code, description, "
                    "unit, qty, rate, remark or review note (give the item on its own row)"
                )
            return self
        if self.code is None or not self.code.strip():
            raise ValueError("an agreement row is an item (with a code) or a heading")
        if not (self.description or "").strip() or self.unit is None:
            raise ValueError(f"agreement item {self.code}: give its description and unit")
        return self


class ExtraItem(_Strict):
    """An item of work not in the agreement, priced on its own (an extra item). The blocks
    measure it like any BOQ item, under this code."""

    code: BoqCode
    description: str = Field(min_length=1)
    unit: Unit
    #: The agreement item it is an extra to, or the order that sanctioned it (free text).
    reference: str | None = None
    #: In rupees per unit; left out, the item's amount is MISSING_INFO.
    rate: Dec | None = Field(None, ge=0)
    #: Where the rate comes from: a schedule of rates' item, a rate analysis.
    rate_source: str | None = None
    #: The approval of the extra item (an order's number and date), when there is one.
    approval: str | None = None
    remark: str | None = None


class Charge(_Strict):
    """A percentage added to a total (or taken off it, when negative): a tender premium or
    rebate, a cess, a tax. Every figure is the contract's, entered here: none is assumed."""

    name: str = Field(min_length=1)
    percent: Dec = Field(ge=-100, le=100)
    #: total: a percentage of the items' total; running: of that total and the charges listed
    #: before this one.
    base: Literal["total", "running"]
    #: Where the percentage comes from (the agreement's clause, a government order).
    citation: str = Field(min_length=1)


class Charges(_Strict):
    """The charges, in the order they apply, on the agreement items and on the extra items."""

    agreement: list[Charge] = Field(default_factory=list)
    extra: list[Charge] = Field(default_factory=list)


class Estimate(_Strict):
    schema_version: Literal["0.1"] = "0.1"
    info: EstimateInfo
    blocks: list[Block] = Field(min_length=1)
    #: The agreement's schedule of quantities and rates (headings and items, in its order).
    agreement: list[AgreementItem] = Field(default_factory=list)
    extra_items: list[ExtraItem] = Field(default_factory=list)
    charges: Charges = Field(default_factory=Charges)

    @model_validator(mode="after")
    def _unique_blocks(self) -> Estimate:
        # Excel compares sheet names ignoring case: so must block ids.
        seen: dict[str, str] = {}
        for block in self.blocks:
            key = block.id.casefold()
            if key in seen:
                raise ValueError(
                    f"block ids '{seen[key]}' and '{block.id}' are the same (Excel ignores case "
                    "in sheet names)"
                )
            seen[key] = block.id
        projects = [b.project for b in self.blocks if b.project is not None]
        if len(projects) != len(set(projects)):
            raise ValueError("an app project can be only one block of an estimate")
        return self

    @model_validator(mode="after")
    def _priced_items(self) -> Estimate:
        agreement = [row.code for row in self.agreement if row.code is not None]
        extra = [item.code for item in self.extra_items]
        for name, codes in (("agreement", agreement), ("extra_items", extra)):
            twice = sorted({code for code in codes if codes.count(code) > 1})
            if twice:
                raise ValueError(f"{name}: BOQ item(s) {', '.join(twice)} are given twice")
        both = sorted(set(agreement) & set(extra))
        if both:
            raise ValueError(
                f"BOQ item(s) {', '.join(both)} are both agreement items and extra items: an "
                "extra item is work the agreement does not have"
            )
        if self.charges.agreement and not agreement:
            raise ValueError("charges.agreement are given, but the estimate has no agreement items")
        if self.charges.extra and not extra:
            raise ValueError("charges.extra are given, but the estimate has no extra_items")
        return self

    @property
    def priced(self) -> bool:
        """The estimate prices its items: it has agreement items or extra items."""
        return any(row.code is not None for row in self.agreement) or bool(self.extra_items)

    def block(self, block_id: str) -> Block:
        return next(b for b in self.blocks if b.id == block_id)
