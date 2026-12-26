"""Materials consumption statement (M7e), in Decimal.

Computes material quantities by multiplying measured BOQ item quantities by explicit,
cited coefficients (``MaterialSpec`` and ``ConsumptionRule``). Zero default coefficients or
material lists are assumed or built in: missing sources or review notes flag NEEDS_REVIEW,
unit mismatches refuse multiplication, and every cell matches Excel ``=ROUND(qty*coeff, dec)``
and ``=SUM(...)``.
"""

from __future__ import annotations

from decimal import Decimal

from buildmetric.model.enums import Severity, Status, Unit, worst_status
from buildmetric.model.estimate import ConsumptionRule, Estimate, MaterialSpec
from buildmetric.model.results import (
    BlockConsumption,
    BlockResult,
    ConsumptionItemLine,
    ConsumptionMaterialValue,
    EstimateConsumption,
    EstimateItem,
    Issue,
    ItemResult,
    MaterialTotal,
)
from buildmetric.units import round_half_up

_ZERO = Decimal(0)


def _dec_for(mat: MaterialSpec, default_decimals: int) -> tuple[int, int]:
    dec = default_decimals if mat.decimals is None else mat.decimals
    disp_dec = default_decimals if mat.display_decimals is None else mat.display_decimals
    return dec, disp_dec


def _row_status(
    base_status: Status | None,
    has_qty: bool,
    has_note: bool,
    rule_cited: bool,
) -> Status:
    parts: list[Status] = []
    if not has_qty:
        parts.append(Status.MISSING_INFO)
    if base_status is not None and base_status != Status.VERIFIED:
        parts.append(base_status)
    if has_note or not rule_cited:
        parts.append(Status.NEEDS_REVIEW)
    return worst_status(parts) if parts else Status.CALCULATED


def _build_line(
    rule: ConsumptionRule,
    materials: list[MaterialSpec],
    mat_cited: dict[str, bool],
    default_decimals: int,
    description: str,
    measured_unit: Unit | None,
    quantity: Decimal | None,
    item_status: Status | None,
    *,
    block_mismatch: str | None = None,
) -> ConsumptionItemLine:
    rule_cited = bool((rule.citation or "").strip())
    has_note = bool(rule.review_note)
    remark_parts = [p for p in (rule.citation, rule.review_note) if p]
    if block_mismatch:
        remark_parts.append(block_mismatch)

    values: dict[str, ConsumptionMaterialValue] = {}
    row_statuses: list[Status] = []
    valid_qty = quantity if block_mismatch is None else None
    for mat in materials:
        coeff = rule.coefficients.get(mat.id)
        if coeff is None:
            continue
        dec, _ = _dec_for(mat, default_decimals)
        mat_qty = round_half_up(valid_qty * coeff, dec) if valid_qty is not None else None
        cell_status = _row_status(
            item_status,
            valid_qty is not None,
            has_note or not mat_cited[mat.id],
            rule_cited,
        )
        values[mat.id] = ConsumptionMaterialValue(
            material_id=mat.id,
            coefficient=coeff,
            qty=mat_qty,
            status=cell_status,
        )
        row_statuses.append(cell_status)

    if not row_statuses:
        row_status = _row_status(item_status, valid_qty is not None, has_note, rule_cited)
    else:
        row_status = worst_status(row_statuses)

    return ConsumptionItemLine(
        code=rule.code,
        description=description,
        unit=measured_unit or rule.unit,
        quantity=quantity,
        values=values,
        status=row_status,
        remark="; ".join(remark_parts) or None,
    )


def _sum_materials(
    materials: list[MaterialSpec],
    lines: list[ConsumptionItemLine],
    default_decimals: int,
) -> list[MaterialTotal]:
    totals: list[MaterialTotal] = []
    for mat in materials:
        dec, disp_dec = _dec_for(mat, default_decimals)
        vals: list[Decimal] = []
        statuses: list[Status] = []
        for line in lines:
            mv = line.values.get(mat.id)
            if mv is None:
                continue
            statuses.append(mv.status)
            if mv.qty is not None:
                vals.append(mv.qty)
        # None when items use it and none of their quantities is known: not 0.
        total = sum(vals, _ZERO) if vals or not statuses else None
        display_total = (
            round_half_up(total / mat.divisor, disp_dec)
            if mat.divisor is not None and total is not None
            else None
        )
        mat_status = worst_status(statuses) if statuses else Status.CALCULATED
        if not (mat.citation or "").strip():
            mat_status = worst_status([mat_status, Status.NEEDS_REVIEW])
        totals.append(
            MaterialTotal(
                material_id=mat.id,
                name=mat.name,
                unit=mat.unit,
                total=total,
                display_unit=mat.display_unit,
                divisor=mat.divisor,
                display_total=display_total,
                decimals=dec,
                display_decimals=disp_dec,
                status=mat_status,
                citation=mat.citation,
            )
        )
    return totals


def consume_estimate(
    estimate: Estimate,
    blocks: list[BlockResult],
    items: list[EstimateItem],
) -> tuple[EstimateConsumption, list[Issue]]:
    """Calculates material consumption across all blocks combined and per block."""
    default_decimals = max((b.result.ruleset.rounding.quantity_decimals for b in blocks), default=3)
    issues: list[Issue] = []

    mat_cited = {m.id: bool((m.citation or "").strip()) for m in estimate.materials}
    uncited_mats = [m.id for m in estimate.materials if not mat_cited[m.id]]
    uncited_rules = [
        r.code for r in estimate.consumption if r.coefficients and not (r.citation or "").strip()
    ]
    if uncited_mats or uncited_rules:
        parts = []
        if uncited_mats:
            parts.append(f"material(s) {', '.join(uncited_mats)}")
        if uncited_rules:
            parts.append(f"BOQ item(s) {', '.join(uncited_rules)}")
        issues.append(
            Issue(
                severity=Severity.WARNING,
                code="CONSUMPTION_UNVERIFIED_SOURCE",
                message="Material consumption coefficients without a cited source need review "
                f"({'; '.join(parts)}).",
                entities=[*uncited_mats[:10], *uncited_rules[:10]],
            )
        )

    if estimate.materials and not estimate.consumption:
        issues.append(
            Issue(
                severity=Severity.INFO,
                code="CONSUMPTION_NO_COEFFICIENTS",
                message="Materials are listed, but no BOQ item consumption coefficients are "
                "entered yet.",
            )
        )

    items_by_code = {it.code: it for it in items}
    contract_info: dict[str, tuple[str, Unit]] = {
        row.code: (row.description or "", row.unit)
        for row in estimate.agreement
        if row.code is not None and row.unit is not None
    }
    for ex in estimate.extra_items:
        contract_info.setdefault(ex.code, (ex.description, ex.unit))

    combined_lines: list[ConsumptionItemLine] = []
    for rule in estimate.consumption:
        if rule.review_note:
            issues.append(
                Issue(
                    severity=Severity.WARNING,
                    code="CONSUMPTION_REVIEW_NOTE",
                    message=f"Consumption item {rule.code}: {rule.review_note} Clear the note "
                    "once checked.",
                    entities=[rule.code],
                )
            )
        est_item = items_by_code.get(rule.code)
        if est_item is None:
            known_desc, known_unit = contract_info.get(rule.code, ("", None))
            if rule.code in contract_info:
                issues.append(
                    Issue(
                        severity=Severity.INFO,
                        code="CONSUMPTION_ITEM_NOT_MEASURED",
                        message=f"Consumption item {rule.code} is not measured in any block.",
                        entities=[rule.code],
                    )
                )
            else:
                issues.append(
                    Issue(
                        severity=Severity.WARNING,
                        code="CONSUMPTION_UNKNOWN_ITEM",
                        message=f"Consumption item {rule.code} is not measured in any block and is "
                        "not in the agreement or extra items.",
                        entities=[rule.code],
                    )
                )
            combined_lines.append(
                _build_line(
                    rule,
                    estimate.materials,
                    mat_cited,
                    default_decimals,
                    known_desc,
                    known_unit,
                    None,
                    Status.MISSING_INFO,
                    block_mismatch="Not measured in any block",
                )
            )
            continue

        mismatch: str | None = None
        if not est_item.measured:
            mismatch = "Not measured yet"
            issues.append(
                Issue(
                    severity=Severity.INFO,
                    code="CONSUMPTION_ITEM_NOT_MEASURED",
                    message=f"Consumption item {rule.code} is not measured yet in any block.",
                    entities=[rule.code],
                )
            )
        elif est_item.total is None:
            mismatch = "Units differ across blocks"
            issues.append(
                Issue(
                    severity=Severity.WARNING,
                    code="CONSUMPTION_ITEM_UNITS_DIFFER",
                    message=f"Consumption item {rule.code}: blocks measure it in different units, "
                    "so combined material quantities are withheld.",
                    entities=[rule.code],
                )
            )
        elif rule.unit is not None and est_item.unit != rule.unit:
            mismatch = f"Expected {rule.unit.value}, measured in {est_item.unit.value}"
            issues.append(
                Issue(
                    severity=Severity.ERROR,
                    code="CONSUMPTION_UNIT_MISMATCH",
                    message=f"Consumption item {rule.code}: coefficient expects {rule.unit.value}, "
                    f"but blocks measure it in {est_item.unit.value}.",
                    entities=[rule.code],
                )
            )

        combined_lines.append(
            _build_line(
                rule,
                estimate.materials,
                mat_cited,
                default_decimals,
                est_item.description,
                est_item.unit,
                est_item.total,
                est_item.status,
                block_mismatch=mismatch,
            )
        )

    combined_totals = _sum_materials(estimate.materials, combined_lines, default_decimals)

    block_results: list[BlockConsumption] = []
    for block in blocks:
        by_code: dict[str, ItemResult] = {ir.item.code: ir for ir in block.result.items}
        b_lines: list[ConsumptionItemLine] = []
        for rule in estimate.consumption:
            ir = by_code.get(rule.code)
            if ir is None:
                continue
            mismatch = None
            if rule.unit is not None and ir.item.unit != rule.unit:
                mismatch = f"Expected {rule.unit.value}, measured in {ir.item.unit.value}"
            b_lines.append(
                _build_line(
                    rule,
                    estimate.materials,
                    mat_cited,
                    default_decimals,
                    ir.item.description,
                    ir.item.unit,
                    ir.total,
                    ir.status,
                    block_mismatch=mismatch,
                )
            )
        b_totals = _sum_materials(estimate.materials, b_lines, default_decimals)
        b_status = worst_status(
            [*(ln.status for ln in b_lines), *(mt.status for mt in b_totals)] or [Status.CALCULATED]
        )
        block_results.append(
            BlockConsumption(
                block_id=block.id,
                block_name=block.name,
                lines=b_lines,
                totals=b_totals,
                status=b_status,
            )
        )

    overall_status = worst_status(
        [*(ln.status for ln in combined_lines), *(mt.status for mt in combined_totals)]
        or [Status.CALCULATED]
    )
    return (
        EstimateConsumption(
            default_decimals=default_decimals,
            materials=combined_totals,
            lines=combined_lines,
            blocks=block_results,
            status=overall_status,
        ),
        issues,
    )
