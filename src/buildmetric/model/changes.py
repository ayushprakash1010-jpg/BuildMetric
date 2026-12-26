"""Baselines and the changes since one.

A baseline is a frozen snapshot of a takeoff (a project's, or an estimate's blocks): every
measurement line with its dimensions, quantity, status and stable key, and every item's total.
It is written once and never changed. ``takeoff/changes.py`` compares the takeoff as it is now
with a baseline: lines added, removed and changed, item totals before and after, and verified
lines whose inputs have changed since.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from buildmetric.model.enums import LineForm, Status, Unit
from buildmetric.model.results import DerivedFrom, Issue


class _Frozen(BaseModel):
    """Stored and read back as written: unknown keys fail loudly, nothing is reassigned."""

    model_config = ConfigDict(extra="forbid", frozen=True)


class BaselineLine(_Frozen):
    """One measurement line as the baseline froze it."""

    #: The line's stable key (``takeoff.changes.line_keys``): what it is, not what it measures.
    key: str
    #: The estimate block it belongs to (None in a project's baseline).
    block: str | None = None
    item_code: str
    level: str
    location: str
    description: str
    group: str | None = None
    form: LineForm = LineForm.PRODUCT
    bar_dia_mm: int | None = None
    manual: bool = False
    derived_from: DerivedFrom | None = None
    #: The model entities the line was measured from.
    sources: list[str] = Field(default_factory=list)
    nos: Decimal
    length_m: Decimal | None = None
    breadth_m: Decimal | None = None
    height_m: Decimal | None = None
    quantity: Decimal | None = None
    #: As reviewed when frozen: VERIFIED where a person had verified it.
    status: Status
    #: The line's Ref on the measurement sheet then (ML-00012).
    ref: str = ""


class BaselineItem(_Frozen):
    block: str | None = None
    code: str
    description: str
    unit: Unit
    #: None: not measured when it was frozen.
    total: Decimal | None
    status: Status


class Baseline(_Frozen):
    schema_version: Literal["0.1"] = "0.1"
    kind: Literal["project", "estimate"]
    label: str = Field(min_length=1)
    created_at: datetime
    note: str | None = None
    #: The login of who froze it, when the app was used with sign-in (M10e).
    created_by: str | None = None
    name_of_work: str
    engine_version: str
    #: The rule set each block was measured by ("" for a project).
    rulesets: dict[str, str]
    #: An estimate's block ids, in its order (empty for a project).
    blocks: list[str] = Field(default_factory=list)
    items: list[BaselineItem]
    lines: list[BaselineLine]


#: How a line differs from the baseline's: ``status`` when only its status does.
LineChangeKind = Literal["added", "removed", "changed", "status"]


class LineChange(BaseModel):
    key: str
    block: str | None = None
    item_code: str
    level: str
    location: str
    description: str
    change: LineChangeKind
    baseline_quantity: Decimal | None = None
    quantity: Decimal | None = None
    #: quantity - baseline_quantity (an added line's quantity; a removed line's, negative);
    #: None when a quantity it needs is missing.
    difference: Decimal | None = None
    #: What changed, for a person: "L 3.600 -> 3.800", "from W-2 (was W-1)".
    what: list[str] = Field(default_factory=list)
    baseline_status: Status | None = None
    status: Status | None = None
    #: The line was VERIFIED in the baseline and has changed (or gone) since: its verification
    #: no longer holds, and a person should check it again.
    verification_lapsed: bool = False
    #: The line's Ref now (None for a removed line) and in the baseline (None for an added one).
    ref: str | None = None
    baseline_ref: str | None = None


class ItemChange(BaseModel):
    block: str | None = None
    code: str
    description: str
    unit: Unit
    change: Literal["added", "removed", "changed", "unchanged"]
    baseline_total: Decimal | None = None
    total: Decimal | None = None
    #: total - baseline_total (an item no longer measured: minus its baseline total); None when
    #: the units differ, or when a total it needs is missing (not measured).
    difference: Decimal | None = None
    #: The sum of the differences of its lines listed (those known), and MISSING_INFO when one
    #: is not known. It differs from ``difference`` only by rounding at the item total.
    line_difference: Decimal | None = None
    line_difference_status: Status = Status.CALCULATED
    baseline_status: Status | None = None
    status: Status | None = None
    lines_changed: int = 0
    verifications_lapsed: int = 0


class TakeoffChanges(BaseModel):
    """The takeoff now against a baseline. Only items and lines that changed are listed."""

    baseline_label: str
    baseline_created_at: datetime
    baseline_created_by: str | None = None
    kind: Literal["project", "estimate"]
    baseline_engine_version: str
    engine_version: str
    items: list[ItemChange]
    lines: list[LineChange]
    #: lines added, removed, changed, status (only), unchanged; verifications_lapsed;
    #: items_changed.
    counts: dict[str, int]
    issues: list[Issue]
