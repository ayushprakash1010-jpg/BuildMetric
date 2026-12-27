"""An estimate of several blocks (buildings) under one agreement.

Each block is an ordinary building model (``ProjectModel``), measured on its own; the estimate
adds up the blocks' item totals by BOQ code. A single building is an estimate of one block.
Contract data belongs to the estimate, never to a block: the agreement's schedule of quantities
and rates, the extra items and the charges (M7b); progress and the original technical sanction
later.
"""

from __future__ import annotations

from datetime import date as dt_date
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


class OriginalItem(_Strict):
    """One item from the original technical sanction (T.S.), keyed by agreement item code."""

    code: BoqCode
    qty: Dec | None = Field(None, ge=0)
    rate: Dec | None = Field(None, ge=0)
    remark: str | None = None


#: Where the bill's memorandum of payments (CPWA Form 26, part III) sets off a recovery:
#: ``withheld`` item 5, an amount withheld; ``this_work`` item 8(a), creditable to this work
#: (materials issued to the contractor); ``other`` item 8(b), creditable to another head of account
#: (a security deposit, income tax, a cess).
RecoveryHead = Literal["withheld", "this_work", "other"]


class Recovery(_Strict):
    """A percentage recovered from every running bill: a security deposit, income tax, a cess. Every
    figure is the contract's or an order's, entered here with where it comes from: none is
    assumed."""

    name: str = Field(min_length=1)
    percent: Dec = Field(gt=0, le=100)
    #: Of the work done since the previous bill: ``items`` the items alone, ``gross`` with their
    #: charges (the bill's figure F).
    base: Literal["items", "gross"]
    head: RecoveryHead = "other"
    #: Recovered until the total reaches this percentage of the agreement's amount (on the same
    #: base): a security deposit "till the sum deducted will amount to" one. None: no limit.
    limit_percent: Dec | None = Field(None, gt=0, le=100)
    citation: str = Field(min_length=1)


class BillRecovery(_Strict):
    """A sum recovered or withheld in one bill, typed; negative: released or paid back."""

    name: str = Field(min_length=1)
    amount: Dec
    head: RecoveryHead
    note: str | None = None


class BillAsPassed(_Strict):
    """What a bill came to as it was passed and paid (its own memorandum of payments), which the
    next bill goes on from: the only way to go on from a bill made before the ones recorded here."""

    #: Entry K of the memorandum: the up-to-date payment, everything withheld taken off.
    paid_to_date: Dec = Field(ge=0)
    #: Everything withheld and not yet released (0: nothing).
    withheld_to_date: Dec = Field(ge=0)
    #: By the name of the estimate's recovery: how much of it was recovered in all.
    recovered_to_date: dict[str, Dec] = Field(default_factory=dict)


class ProgressBill(_Strict):
    """Cumulative quantities executed up to a running account (RA) bill, per BOQ code."""

    bill: str = Field(min_length=1)
    date: dt_date | None = None
    entered_by: str | None = None
    note: str | None = None
    quantities: dict[BoqCode, Dec] = Field(default_factory=dict)
    #: No bill of this work was made before this one (only the first of the list can say so).
    first: bool = False
    #: Up to date, for work not yet measured (CPWA Form 26, III, item 2).
    advance_payments: Dec | None = Field(None, ge=0)
    #: Up to date, on the security of materials brought to the site (item 3).
    secured_advances: Dec | None = Field(None, ge=0)
    recoveries: list[BillRecovery] = Field(default_factory=list)
    as_passed: BillAsPassed | None = None

    @field_validator("quantities")
    @classmethod
    def _non_negative_quantities(cls, value: dict[str, Dec]) -> dict[str, Dec]:
        bad = sorted(k for k, v in value.items() if v < 0)
        if bad:
            raise ValueError(
                f"progress quantities must be 0 or more (negative on {', '.join(bad)})"
            )
        return value


class Adjustment(_Strict):
    """An explicit lump-sum adjustment in Section C of the comparative statement (e.g. price
    adjustment / escalation), never computed from an unstated formula."""

    description: str = Field(min_length=1)
    amount: Dec
    applies_to: Literal["both", "executed", "revised"] = "both"
    citation: str | None = None


class DeviationLimit(_Strict):
    """How far a quantity may exceed the agreement's at the agreement's rate: beyond it, the rate of
    the excess can be claimed anew (the contract's clause on deviations). The percentage is the
    contract's."""

    name: str = Field(min_length=1)
    percent: Dec = Field(ge=0)
    #: The agreement items it is for; empty: every item no other limit names.
    items: list[BoqCode] = Field(default_factory=list)
    citation: str = Field(min_length=1)


class MaterialSpec(_Strict):
    """One material tracked in the Materials Consumption Statement (e.g. Bricks, Sand,
    Aggregate, Cement), with optional unit conversion for totals (e.g. Nos -> Thousand)."""

    id: str = Field(min_length=1, max_length=40, pattern=r"[A-Za-z0-9_-]+")
    name: str = Field(min_length=1)
    unit: str = Field(min_length=1)
    display_unit: str | None = None
    divisor: Dec | None = Field(None, gt=0)
    decimals: int | None = Field(None, ge=0, le=6)
    display_decimals: int | None = Field(None, ge=0, le=6)
    citation: str | None = None

    @model_validator(mode="after")
    def _display_pair(self) -> MaterialSpec:
        if (self.display_unit is None) != (self.divisor is None):
            raise ValueError("give both display_unit and divisor, or neither")
        return self


class ConsumptionRule(_Strict):
    """Material consumption coefficients for one BOQ item (material qty per BOQ unit)."""

    code: BoqCode
    #: Optional expected BOQ unit (verified against measured items; mismatch blocks multiply).
    unit: Unit | None = None
    #: material id -> non-negative Decimal coefficient.
    coefficients: dict[str, Dec] = Field(default_factory=dict)
    citation: str | None = None
    review_note: str | None = None

    @field_validator("coefficients")
    @classmethod
    def _non_negative_coeffs(cls, value: dict[str, Dec]) -> dict[str, Dec]:
        bad = sorted(k for k, v in value.items() if v < 0)
        if bad:
            raise ValueError(f"consumption coefficients must be 0 or more ({', '.join(bad)})")
        return value


class Estimate(_Strict):
    schema_version: Literal["0.1"] = "0.1"
    info: EstimateInfo
    blocks: list[Block] = Field(min_length=1)
    #: The agreement's schedule of quantities and rates (headings and items, in its order).
    agreement: list[AgreementItem] = Field(default_factory=list)
    extra_items: list[ExtraItem] = Field(default_factory=list)
    charges: Charges = Field(default_factory=Charges)
    #: Original technical sanction quantities and rates, cumulative RA bill progress, and Section C
    #: adjustments (M7d).
    original: list[OriginalItem] = Field(default_factory=list)
    progress: list[ProgressBill] = Field(default_factory=list)
    adjustments: list[Adjustment] = Field(default_factory=list)
    #: What is recovered from every running bill, by percentage, in the order it is listed.
    recoveries: list[Recovery] = Field(default_factory=list)
    deviation_limits: list[DeviationLimit] = Field(default_factory=list)
    #: Materials tracked and explicit cited consumption coefficients (M7e).
    materials: list[MaterialSpec] = Field(default_factory=list)
    consumption: list[ConsumptionRule] = Field(default_factory=list)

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
        orig_codes = [row.code for row in self.original]
        twice_orig = sorted({c for c in orig_codes if orig_codes.count(c) > 1})
        if twice_orig:
            raise ValueError(f"original: BOQ item(s) {', '.join(twice_orig)} are given twice")
        bill_names = [b.bill.strip().casefold() for b in self.progress]
        twice_bills = sorted(
            {
                b.bill.strip()
                for b in self.progress
                if bill_names.count(b.bill.strip().casefold()) > 1
            }
        )
        if twice_bills:
            raise ValueError(f"progress: bill(s) {', '.join(twice_bills)} are given twice")
        if self.has_deviation and not (agreement or extra):
            raise ValueError(
                "original, progress and adjustments require agreement items or extra_items"
            )
        self._check_bills()
        self._check_limits(set(agreement))
        seen_mats: dict[str, str] = {}
        for mat in self.materials:
            key = mat.id.casefold()
            if key in seen_mats:
                raise ValueError(
                    f"materials: ids '{seen_mats[key]}' and '{mat.id}' are the same ignoring case"
                )
            seen_mats[key] = mat.id
        mat_ids = {mat.id for mat in self.materials}
        cons_codes = [rule.code for rule in self.consumption]
        twice_cons = sorted({c for c in cons_codes if cons_codes.count(c) > 1})
        if twice_cons:
            raise ValueError(f"consumption: BOQ item(s) {', '.join(twice_cons)} are given twice")
        for rule in self.consumption:
            unknown = sorted(set(rule.coefficients) - mat_ids)
            if unknown:
                raise ValueError(
                    f"consumption item {rule.code}: unknown material id(s) {', '.join(unknown)}"
                )
        return self

    def _check_bills(self) -> None:
        def key(name: str) -> str:
            return " ".join(name.split()).casefold()

        known = [key(r.name) for r in self.recoveries]
        for recovery in self.recoveries:
            if known.count(key(recovery.name)) > 1:
                raise ValueError(f"recoveries: '{recovery.name}' is given twice")
        for index, bill in enumerate(self.progress):
            if bill.first and index > 0:
                raise ValueError(
                    f"progress: '{bill.bill}' cannot be the work's first bill: only the first bill "
                    "of the list can"
                )
            for own in bill.recoveries:
                if key(own.name) in known:
                    raise ValueError(
                        f"progress: '{bill.bill}' recovers '{own.name}', which is worked out for "
                        "every bill already: give one of the two another name"
                    )
            names = {r.name for r in self.recoveries}
            unknown = sorted(
                set(bill.as_passed.recovered_to_date) - names if bill.as_passed else ()
            )
            if unknown:
                raise ValueError(
                    f"progress: '{bill.bill}' as passed names {', '.join(unknown)}, which is none "
                    "of the estimate's recoveries"
                )

    def _check_limits(self, agreement: set[str]) -> None:
        named: dict[str, str] = {}
        rest: str | None = None
        for limit in self.deviation_limits:
            if not limit.items:
                if rest is not None:
                    raise ValueError(
                        f"deviation_limits: '{rest}' and '{limit.name}' are both for every other "
                        "item: name the items of one"
                    )
                rest = limit.name
            for code in limit.items:
                if code in named:
                    raise ValueError(f"deviation_limits: item {code} is named by two limits")
                if code not in agreement:
                    raise ValueError(
                        f"deviation_limits: '{limit.name}' names {code}, which is no agreement item"
                    )
                named[code] = limit.name

    @property
    def priced(self) -> bool:
        """The estimate prices its items: it has agreement items or extra items."""
        return any(row.code is not None for row in self.agreement) or bool(self.extra_items)

    @property
    def has_deviation(self) -> bool:
        """The estimate tracks progress / original TS / comparative deviations (M7d)."""
        return bool(self.original or self.progress or self.adjustments or self.deviation_limits)

    @property
    def has_consumption(self) -> bool:
        """The estimate tracks material consumption coefficients (M7e)."""
        return bool(self.materials or self.consumption)

    def block(self, block_id: str) -> Block:
        return next(b for b in self.blocks if b.id == block_id)
