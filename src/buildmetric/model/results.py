"""Takeoff output: measurement lines, item results, schedules and issues."""

from __future__ import annotations

from collections.abc import Iterator
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field

from buildmetric.model.building import BoqItem, ProjectModel
from buildmetric.model.enums import LineForm, OpeningKind, Severity, Status, Unit
from buildmetric.model.estimate import Charge, Estimate, RecoveryHead
from buildmetric.model.unfinished import Unfinished
from buildmetric.rules.ruleset import AmountRules, RuleSet


class FrustumTerms(BaseModel):
    """The exact ends and height of a frustum line (``LineForm.FRUSTUM``), in metres. The line's
    L, B and H (A1 + A2, sqrt(A1 x A2), h / 3) are computed from them, and so is its quantity;
    the workbook writes them as formulas of these numbers."""

    bottom_length_m: Decimal
    bottom_breadth_m: Decimal
    top_length_m: Decimal
    top_breadth_m: Decimal
    height_m: Decimal

    @property
    def areas_and_height(self) -> tuple[Decimal, Decimal, Decimal]:
        """(A1, A2, h): exact, as products of the dimensions."""
        return (
            self.bottom_length_m * self.bottom_breadth_m,
            self.top_length_m * self.top_breadth_m,
            self.height_m,
        )


class SlantTerms(BaseModel):
    """The run and rise (metres) a line's inclined L = sqrt(run^2 + rise^2) is computed from;
    the workbook writes L as that formula."""

    run_m: Decimal
    rise_m: Decimal

    @property
    def terms(self) -> tuple[Decimal, Decimal]:
        return self.run_m, self.rise_m


class DerivedFrom(BaseModel):
    """Where a derived line's L comes from: the total of another BOQ item, or of one group of
    its lines (see ``DerivedLine``)."""

    item: str
    group: str | None = None


class MeasurementLine(BaseModel):
    """One row of a detailed measurement sheet: Nos x L x B x H = Quantity, or another of the
    ``LineForm`` shapes."""

    id: str = ""
    item_code: str
    level: str
    #: Grouping key (room or wall description); continuation lines share it.
    location: str
    #: Printed text; empty for continuation lines of the same room.
    description: str
    nos: Decimal
    length_m: Decimal | None = None
    breadth_m: Decimal | None = None
    height_m: Decimal | None = None
    #: None when inputs are missing; such lines are excluded from totals.
    quantity: Decimal | None
    status: Status = Status.CALCULATED
    sources: list[str] = Field(default_factory=list)
    rule_refs: list[str] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)
    #: Entered by a person as an extra line (of a room or a BOQ item), not computed from the
    #: model's entities.
    manual: bool = False
    #: How the quantity follows from the dimensions (Nos x L x B x H unless stated).
    form: LineForm = LineForm.PRODUCT
    #: Frustum lines only: the ends and height L, B and H were computed from.
    frustum: FrustumTerms | None = None
    #: Inclined lines only: the run and rise L was computed from.
    slant: SlantTerms | None = None
    #: Derived lines only: the item (or group) whose total is this line's L.
    derived_from: DerivedFrom | None = None
    #: A group of the item's lines (e.g. "Footings"); items with groups show a total for each.
    group: str | None = None
    #: Reinforcement lines only: the bar diameter whose weight at the line's level (on the bar
    #: bending schedule) is this line's L.
    bar_dia_mm: int | None = None


class Issue(BaseModel):
    severity: Severity
    code: str
    message: str
    entities: list[str] = Field(default_factory=list)


class ItemResult(BaseModel):
    item: BoqItem
    lines: list[MeasurementLine]
    #: None when it has lines and none of them has a quantity (an item not measured yet, or
    #: missing information throughout): not known, which is not 0.
    total: Decimal | None
    #: By level; None where the level has lines and none of them has a quantity.
    level_totals: dict[str, Decimal | None]
    #: Total of each group of lines, in the order the groups appear.
    group_totals: dict[str, Decimal] = Field(default_factory=dict)
    status: Status


class OpeningScheduleRow(BaseModel):
    tag: str
    in_schedule: bool
    kind: OpeningKind | None = None
    width_mm: int | None = None
    height_mm: int | None = None
    sill_mm: int | None = None
    top_mm: int | None = None
    area_m2: Decimal | None = None
    counts: dict[str, int]
    total: int


class RoomScheduleRow(BaseModel):
    id: str
    level: str
    description: str
    length_mm: int
    breadth_mm: int
    count: int
    area_each_m2: Decimal
    finishes: dict[str, str]


class BbsLine(BaseModel):
    """One bar group of the bar bending schedule: its cutting length and total length. Lengths
    in metres; None where an input is missing (the line is then MISSING_INFO)."""

    id: str = ""
    group: str
    level: str
    member: str | None = None
    mark: str
    dia_mm: int | None = None
    shape: str
    #: The segments a..f the cutting length adds up (m).
    segments_m: dict[str, Decimal] = Field(default_factory=dict)
    #: Added for the hooks of one bar, and deducted at its bends (m).
    hooks_m: Decimal = Decimal(0)
    deduction_m: Decimal = Decimal(0)
    #: None: not known (the line is then MISSING_INFO).
    laps: int | None = 0
    lap_m: Decimal | None = None
    #: Cutting length of one bar (rounded only with bbs.round_at cutting_length).
    cutting_m: Decimal | None = None
    members: int | None = None
    per_member: int | None = None
    bars: int | None = None
    total_m: Decimal | None = None
    status: Status = Status.CALCULATED
    sources: list[str] = Field(default_factory=list)
    rule_refs: list[str] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


class DiameterTotal(BaseModel):
    """All the bars of one diameter: metres, the nominal mass and the kilograms and tonnes."""

    dia_mm: int
    #: The level these bars are at; None for the whole schedule.
    level: str | None = None
    total_m: Decimal
    unit_kg_m: Decimal | None = None
    kg: Decimal | None = None
    mt: Decimal | None = None
    status: Status = Status.CALCULATED
    notes: list[str] = Field(default_factory=list)


class BarSchedule(BaseModel):
    lines: list[BbsLine] = Field(default_factory=list)
    #: By diameter, for the whole schedule.
    totals: list[DiameterTotal] = Field(default_factory=list)
    #: By level (in the model's level order), then diameter: what reinforcement items measure.
    level_totals: list[DiameterTotal] = Field(default_factory=list)


class SteelDiameterRow(BaseModel):
    """One diameter of the steel abstract: what the bar bending schedule weighs and what the
    steel items bill (their lines, in kg)."""

    dia_mm: int
    total_m: Decimal
    unit_kg_m: Decimal | None = None
    #: The schedule's weight (None: no nominal mass, not weighed).
    bbs_kg: Decimal | None = None
    bbs_mt: Decimal | None = None
    #: The schedule's weights of the levels added up (each level rounded to bbs.kg_decimals):
    #: what the steel items bill when every level is billed once.
    levels_kg: Decimal | None = None
    #: The steel items' lines of this diameter, in kg (tonnes x 1000).
    billed_kg: Decimal
    billed_mt: Decimal
    #: billed_kg - bbs_kg (None when not weighed).
    difference_kg: Decimal | None = None
    items: list[str] = Field(default_factory=list)
    status: Status = Status.CALCULATED


class SteelItemRow(BaseModel):
    """One steel BOQ item: its total in its unit, and in tonnes."""

    code: str
    description: str
    unit: Unit
    diameters: list[int] | None = None
    #: None: not measured (see ``ItemResult.total``).
    total: Decimal | None
    mt: Decimal | None
    status: Status


class SteelAbstract(BaseModel):
    """The weight of the bar bending schedule, by diameter, against what the steel items
    bill: the BBS sheet's tonnes reconciled with the Measurement sheet's steel items."""

    diameters: list[SteelDiameterRow]
    items: list[SteelItemRow]
    #: All weighed diameters on the schedule.
    bbs_kg: Decimal
    bbs_mt: Decimal
    #: The steel items' lines, all diameters (kg, and MT), and the items' totals (MT).
    billed_kg: Decimal
    billed_lines_mt: Decimal
    billed_mt: Decimal
    #: billed_kg - bbs_kg: what the lines bill more (or less) than the schedule weighs.
    difference_kg: Decimal
    #: billed_mt - bbs_mt: the items' rounded totals against the schedule's tonnes.
    difference_mt: Decimal


class TakeoffResult(BaseModel):
    engine_version: str
    model: ProjectModel
    ruleset: RuleSet
    items: list[ItemResult]
    issues: list[Issue]
    opening_schedule: list[OpeningScheduleRow]
    room_schedule: list[RoomScheduleRow]
    #: The bar bending schedule (None when the model has no bar groups).
    bbs: BarSchedule | None = None
    #: The steel abstract (None without a weighed schedule or without steel items).
    steel: SteelAbstract | None = None
    #: The rows not finished, which the takeoff leaves out (each has an issue).
    unfinished: list[Unfinished] = Field(default_factory=list)
    input_sha256: str | None = None

    def all_lines(self) -> Iterator[MeasurementLine]:
        for item in self.items:
            yield from item.lines

    def rules_used(self) -> list[str]:
        refs = {ref for line in self.all_lines() for ref in line.rule_refs}
        if self.bbs is not None:
            refs |= {ref for line in self.bbs.lines for ref in line.rule_refs}
        return sorted(refs)


class BlockResult(BaseModel):
    """One block of an estimate and its own takeoff."""

    id: str
    name: str
    result: TakeoffResult
    #: Earlier human verifications of the block's lines that no longer match a line (their
    #: inputs changed since). None: no review was applied (the command line has none).
    verifications_lapsed: int | None = None


class EstimateItem(BaseModel):
    """A BOQ item of an estimate: each block's total of it (its rounded item total, as the
    block's measurement sheet gives it) and their sum."""

    code: str
    description: str
    #: The first block's unit (the blocks' units differ when an issue says so).
    unit: Unit
    #: Block id -> the block's item total (None: not measured there yet); blocks without the item
    #: are left out.
    block_totals: dict[str, Decimal | None]
    #: The totals the blocks have, added up (``status`` says when one is missing); None when no
    #: block has one, or when the blocks measure the item in different units.
    total: Decimal | None
    status: Status

    @property
    def measured(self) -> bool:
        """Whether any block has a quantity of it."""
        return any(total is not None for total in self.block_totals.values())


class AmountLine(BaseModel):
    """A priced BOQ item: an agreement item (its agreement quantity and rate) or an extra item,
    with the quantity the blocks measure (``EstimateItem.total``) and the amounts. An item the
    blocks measure that is neither has no rate (``kind`` unpriced). Amounts are
    ROUND(quantity x rate, amounts.item_decimals); None where a figure is missing."""

    kind: Literal["agreement", "extra", "unpriced"]
    code: str
    #: The agreement's (or the extra item's) description; the blocks' for an unpriced item.
    description: str
    unit: Unit
    #: The agreement heading the item comes under.
    heading: str | None = None
    agreement_qty: Decimal | None = None
    rate: Decimal | None = None
    agreement_amount: Decimal | None = None
    #: The blocks' total (None: not measured, or measured in units that do not add up).
    measured_qty: Decimal | None = None
    #: The blocks measure the item (an ``EstimateItem`` of this code exists).
    measured: bool
    measured_amount: Decimal | None = None
    reference: str | None = None
    rate_source: str | None = None
    approval: str | None = None
    remark: str | None = None
    #: The agreement row's review note, until a person clears it.
    review_note: str | None = None
    #: Of the agreement amount (None: not an agreement item).
    agreement_status: Status | None = None
    #: Of the measured quantity and amount.
    measured_status: Status
    #: The worse of the two.
    status: Status


class ChargeAmount(BaseModel):
    """A charge applied to a section: ROUND(base x percent / 100, amounts.charge_decimals), the
    base being the section's total or (``running``) that total and the charges before it."""

    charge: Charge
    agreement: Decimal | None = None
    measured: Decimal | None = None


class AmountSection(BaseModel):
    """The agreement items or the extra items of a priced estimate, their totals and charges.
    A total adds up the amounts known (its status says when some are missing); None only when
    no amount can be worked out (no amount rules)."""

    kind: Literal["agreement", "extra"]
    lines: list[AmountLine]
    #: None for the extra items (they have no agreement quantities).
    agreement_total: Decimal | None = None
    agreement_status: Status | None = None
    measured_total: Decimal | None = None
    measured_status: Status
    charges: list[ChargeAmount]
    agreement_with_charges: Decimal | None = None
    measured_with_charges: Decimal | None = None


class EstimateAmounts(BaseModel):
    """The amounts of a priced estimate (``takeoff/amounts.py``)."""

    #: The blocks' amount rules; None when a block's rule set has none or they differ (every
    #: amount is then None and MISSING_INFO, never rounded by a guessed rule).
    rules: AmountRules | None
    #: The rule set the amount rules are read from (the first block's).
    ruleset_ref: str
    #: Rule reference ("amounts.item_decimals") -> its citation, from that rule set.
    citations: dict[str, str]
    agreement: AmountSection | None
    extra: AmountSection | None
    #: Items the blocks measure that are neither agreement items nor extra items: no rate.
    unpriced: list[AmountLine]
    #: The agreement's value: its items' agreement amounts with their charges, rounded to
    #: amounts.total_decimals (None without agreement items).
    agreement_grand_total: Decimal | None = None
    agreement_grand_status: Status | None = None
    #: The measured work priced: the agreement items' and the extra items' measured amounts
    #: with their charges, rounded to amounts.total_decimals.
    measured_grand_total: Decimal | None = None
    measured_grand_status: Status


class ColumnAmounts(BaseModel):
    """Items subtotal, ordered charges, and total with charges for one column of the
    comparative / revised abstract statement."""

    items_total: Decimal | None = None
    charges: list[Decimal | None] = Field(default_factory=list)
    with_charges: Decimal | None = None
    status: Status


class DeviationLine(BaseModel):
    """One item row across Original T.S., Agreement, Work Done, Work to be Done, Saving,
    Excess (both against Agreement qty) and Revised Estimate."""

    kind: Literal["agreement", "extra", "unpriced"]
    code: str
    description: str
    unit: Unit
    heading: str | None = None
    original_qty: Decimal | None = None
    original_rate: Decimal | None = None
    original_amount: Decimal | None = None
    agreement_qty: Decimal | None = None
    rate: Decimal | None = None
    agreement_amount: Decimal | None = None
    done_qty: Decimal | None = None
    done_amount: Decimal | None = None
    to_be_done_qty: Decimal | None = None
    to_be_done_amount: Decimal | None = None
    saving_qty: Decimal | None = None
    saving_amount: Decimal | None = None
    excess_qty: Decimal | None = None
    excess_amount: Decimal | None = None
    revised_qty: Decimal | None = None
    revised_amount: Decimal | None = None
    exceeds_revised: bool = False
    status: Status
    remark: str | None = None


class DeviationSection(BaseModel):
    """Agreement (A) or Extra items (B) across each comparative column with its own charges."""

    kind: Literal["agreement", "extra"]
    lines: list[DeviationLine]
    charges: list[Charge] = Field(default_factory=list)
    original: ColumnAmounts | None = None
    agreement: ColumnAmounts | None = None
    done: ColumnAmounts | None = None
    to_be_done: ColumnAmounts | None = None
    saving: ColumnAmounts | None = None
    excess: ColumnAmounts | None = None
    revised: ColumnAmounts


class AdjustmentResult(BaseModel):
    description: str
    executed_amount: Decimal | None = None
    revised_amount: Decimal | None = None
    citation: str | None = None


class BeyondLimit(BaseModel):
    """An agreement item whose revised quantity goes beyond its deviation limit."""

    code: str
    description: str
    unit: Unit
    #: The limit's name, percentage and citation.
    limit: str
    percent: Decimal
    citation: str
    agreement_qty: Decimal
    limit_qty: Decimal
    revised_qty: Decimal
    beyond_qty: Decimal
    rate: Decimal | None = None
    #: At the agreement's rate, until another is fixed.
    beyond_amount: Decimal | None = None


class EstimateDeviation(BaseModel):
    """Progress (up to the latest RA bill) and comparative / deviation statement (M7d)."""

    rules: AmountRules | None
    latest_bill: str | None = None
    latest_bill_date: str | None = None
    entered_by: str | None = None
    agreement: DeviationSection | None = None
    extra: DeviationSection | None = None
    unpriced: list[DeviationLine] = Field(default_factory=list)
    adjustments: list[AdjustmentResult] = Field(default_factory=list)
    #: What goes beyond the agreement's deviation limits (none, or no limit given).
    beyond_limits: list[BeyondLimit] = Field(default_factory=list)
    adjustments_executed: Decimal = Decimal(0)
    adjustments_revised: Decimal = Decimal(0)
    original_total: Decimal | None = None
    agreement_total: Decimal | None = None
    done_total: Decimal | None = None
    to_be_done_total: Decimal | None = None
    saving_total: Decimal | None = None
    excess_total: Decimal | None = None
    revised_total: Decimal | None = None
    executed_vs_original: Decimal | None = None
    executed_vs_original_pct: Decimal | None = None
    revised_vs_original: Decimal | None = None
    revised_vs_original_pct: Decimal | None = None
    revised_vs_agreement: Decimal | None = None
    revised_vs_agreement_pct: Decimal | None = None
    status: Status


class BillLine(BaseModel):
    """One item of a running bill (CPWA Form 26, part I): up to date, as of the bill before it, and
    since. ``previous`` is None while the bill before is not known (never 0)."""

    kind: Literal["agreement", "extra"]
    code: str
    description: str
    unit: Unit
    heading: str | None = None
    rate: Decimal | None = None
    to_date_qty: Decimal
    previous_qty: Decimal | None = None
    this_qty: Decimal | None = None
    to_date_amount: Decimal | None = None
    previous_amount: Decimal | None = None
    this_amount: Decimal | None = None
    status: Status
    remark: str | None = None


class BillSection(BaseModel):
    kind: Literal["agreement", "extra"]
    lines: list[BillLine]
    charges: list[Charge] = Field(default_factory=list)
    to_date: ColumnAmounts
    #: None while the bill before is not known; ``since`` is the difference of the two.
    previous: ColumnAmounts | None = None
    since: ColumnAmounts | None = None


class RecoveryAmount(BaseModel):
    name: str
    head: RecoveryHead
    #: A percentage recovery: what it is taken on, what was recovered before, and its limit.
    percent: Decimal | None = None
    base: Literal["items", "gross"] | None = None
    on: Decimal | None = None
    before: Decimal | None = None
    limit_percent: Decimal | None = None
    #: The agreement's amount the limit is a percentage of, and the limit.
    limit_on: Decimal | None = None
    limit: Decimal | None = None
    #: None: not known (an issue says why), never 0.
    amount: Decimal | None = None
    citation: str | None = None


class PaymentMemorandum(BaseModel):
    """The memorandum of payments of a running bill, in the order of CPWA Form 26, part III. A
    figure is None while something it needs is not known."""

    #: 2. Advance payments for work not yet measured: as of the bill before, since, up to date.
    advance_previous: Decimal | None = None
    advance_since: Decimal | None = None
    advance_to_date: Decimal | None = None
    #: Whether the bill gives the advances (else nothing was entered: they count as none).
    advances_entered: bool = False
    secured_entered: bool = False
    #: 3. Secured advances outstanding.
    secured_to_date: Decimal | None = None
    #: 4. Total of 1, 2 and 3.
    total: Decimal | None = None
    #: 5. Withheld: as of the bill before, in this bill, up to date.
    withheld_previous: Decimal | None = None
    withheld_this: Decimal | None = None
    withheld_to_date: Decimal | None = None
    #: 6. The up-to-date payment, K; 7. K of the bill before; what is now to be paid (6 - 7).
    up_to_date_payment: Decimal | None = None
    paid_before: Decimal | None = None
    #: Where 7 comes from: nothing was billed before, the bill before as it was passed, or as it is
    #: worked out here.
    paid_before_from: Literal["first", "passed", "worked_out"] | None = None
    payable: Decimal | None = None
    recoveries: list[RecoveryAmount] = Field(default_factory=list)
    #: 8. (a) creditable to this work, (b) to other heads, (c) by cheque.
    this_work: Decimal | None = None
    other: Decimal | None = None
    net: Decimal | None = None
    net_in_words: str | None = None


class BillSoFar(BaseModel):
    """One recorded bill in a line."""

    bill: str
    date: str | None = None
    value_to_date: Decimal | None = None
    value_since: Decimal | None = None
    up_to_date_payment: Decimal | None = None
    net: Decimal | None = None
    #: The up-to-date payment is the one the bill was passed for.
    as_passed: bool = False


class RunningBill(BaseModel):
    """The latest running account bill, in the order of CPWA Form 26."""

    rules: AmountRules
    bill: str
    date: str | None = None
    entered_by: str | None = None
    note: str | None = None
    previous_bill: str | None = None
    previous_date: str | None = None
    agreement: BillSection | None = None
    extra: BillSection | None = None
    #: Agreement and extra items of which nothing is executed yet: left out of the lines.
    not_executed: int = 0
    #: (A) the value of the work done to date, of it on the bill before, and since (F).
    value_to_date: Decimal | None = None
    value_previous: Decimal | None = None
    value_since: Decimal | None = None
    value_since_in_words: str | None = None
    memorandum: PaymentMemorandum
    bills: list[BillSoFar] = Field(default_factory=list)
    status: Status


class ConsumptionMaterialValue(BaseModel):
    material_id: str
    coefficient: Decimal | None = None
    qty: Decimal | None = None
    status: Status = Status.CALCULATED


class ConsumptionItemLine(BaseModel):
    code: str
    description: str
    unit: Unit | None = None
    quantity: Decimal | None = None
    values: dict[str, ConsumptionMaterialValue] = Field(default_factory=dict)
    status: Status
    remark: str | None = None


class MaterialTotal(BaseModel):
    material_id: str
    name: str
    unit: str
    total: Decimal | None = None
    display_unit: str | None = None
    divisor: Decimal | None = None
    display_total: Decimal | None = None
    decimals: int
    display_decimals: int
    status: Status
    citation: str | None = None


class BlockConsumption(BaseModel):
    block_id: str
    block_name: str
    lines: list[ConsumptionItemLine]
    totals: list[MaterialTotal]
    status: Status


class EstimateConsumption(BaseModel):
    """Materials consumption calculated from measured quantities and cited coefficients (M7e)."""

    default_decimals: int
    materials: list[MaterialTotal]
    lines: list[ConsumptionItemLine]
    blocks: list[BlockConsumption]
    status: Status


class EstimateResult(BaseModel):
    engine_version: str
    estimate: Estimate
    blocks: list[BlockResult]
    items: list[EstimateItem]
    #: The estimate's own issues (each block's are in its result).
    issues: list[Issue]
    input_sha256: str | None = None
    #: Amounts, when the estimate has agreement items or extra items.
    amounts: EstimateAmounts | None = None
    #: Deviation & progress statement, when original, progress or adjustments are set.
    deviation: EstimateDeviation | None = None
    #: The latest running account bill, when progress bills are recorded.
    running_bill: RunningBill | None = None
    #: Materials consumption statement, when materials or consumption coefficients are set.
    consumption: EstimateConsumption | None = None

    def all_issues(self) -> Iterator[tuple[str | None, Issue]]:
        """(block id, issue): the estimate's own (block None), then each block's."""
        for issue in self.issues:
            yield None, issue
        for block in self.blocks:
            for issue in block.result.issues:
                yield block.id, issue

    @property
    def rules_confirmed(self) -> bool:
        return all(b.result.ruleset.status == "CONFIRMED" for b in self.blocks)
