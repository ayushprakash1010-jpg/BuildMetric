"""Progress (up to the latest RA bill) and comparative / deviation statement (M7d), in Decimal.

Saving and excess are both against the agreement quantity (``saving = MAX(agreement - revised, 0)``,
``excess = MAX(revised - agreement, 0)``). Cumulative work done per item comes from the latest
progress bill; work to be done is ``revised - done``, showing negatives (with a warning
``WORK_DONE_EXCEEDS_REVISED``) rather than clamping to 0. Amounts and ordered charge chains reuse
``amounts.py`` so rounding matches the rule set everywhere.
"""

from __future__ import annotations

from decimal import Decimal

from buildmetric.model.enums import Severity, Status, worst_status
from buildmetric.model.estimate import Charge, Estimate, OriginalItem, ProgressBill
from buildmetric.model.results import (
    AdjustmentResult,
    AmountLine,
    BeyondLimit,
    ColumnAmounts,
    DeviationLine,
    DeviationSection,
    EstimateAmounts,
    EstimateDeviation,
    Issue,
)
from buildmetric.rules.ruleset import AmountRules
from buildmetric.takeoff.amounts import apply_charge_chain, item_amount, sum_amounts
from buildmetric.units import round_half_up

_ZERO = Decimal(0)
_HUNDRED = Decimal(100)


def deviate_estimate(
    estimate: Estimate, amounts: EstimateAmounts
) -> tuple[EstimateDeviation, list[Issue]]:
    """Computes the progress and comparative deviation breakdown from ``estimate`` and its
    already-priced ``amounts``."""
    rules = amounts.rules
    issues: list[Issue] = []

    agreement_codes = {ln.code for ln in amounts.agreement.lines} if amounts.agreement else set()
    extra_codes = {ln.code for ln in amounts.extra.lines} if amounts.extra else set()
    known_codes = agreement_codes | extra_codes

    orig_by_code = {o.code: o for o in estimate.original}
    for code in sorted(set(orig_by_code) - agreement_codes):
        issues.append(
            Issue(
                severity=Severity.WARNING,
                code="ORIGINAL_UNKNOWN_ITEM",
                message=f"Original T.S. item {code} is not in the agreement: left out of the "
                "comparative statement.",
                entities=[code],
            )
        )

    latest = _check_progress(estimate.progress, known_codes, issues)

    agreement_sec = None
    if amounts.agreement is not None:
        lines = [
            _agreement_deviation_line(line, orig_by_code.get(line.code), latest, rules, issues)
            for line in amounts.agreement.lines
        ]
        _check_missing_original(estimate, lines, orig_by_code, issues)
        agreement_sec = _build_section(
            "agreement",
            lines,
            amounts.agreement.lines,
            estimate.charges.agreement,
            rules,
            include_ts=bool(estimate.original),
        )

    extra_sec = None
    if amounts.extra is not None:
        lines = [_extra_deviation_line(line, latest, rules, issues) for line in amounts.extra.lines]
        extra_sec = _build_section(
            "extra",
            lines,
            amounts.extra.lines,
            estimate.charges.extra,
            rules,
            include_ts=False,
        )

    unpriced = [_unpriced_deviation_line(line) for line in amounts.unpriced]

    adj_results = [
        AdjustmentResult(
            description=a.description,
            executed_amount=a.amount if a.applies_to in ("both", "executed") else None,
            revised_amount=a.amount if a.applies_to in ("both", "revised") else None,
            citation=a.citation,
        )
        for a in estimate.adjustments
    ]
    adj_done = sum((a.executed_amount for a in adj_results if a.executed_amount is not None), _ZERO)
    adj_rev = sum((a.revised_amount for a in adj_results if a.revised_amount is not None), _ZERO)

    original_total = _grand(agreement_sec.original if agreement_sec else None, None, _ZERO, rules)
    agreement_total = _grand(agreement_sec.agreement if agreement_sec else None, None, _ZERO, rules)
    done_total = _grand(
        agreement_sec.done if agreement_sec else None,
        extra_sec.done if extra_sec else None,
        adj_done,
        rules,
    )
    to_be_done_total = _grand(
        agreement_sec.to_be_done if agreement_sec else None,
        extra_sec.to_be_done if extra_sec else None,
        adj_rev - adj_done,
        rules,
    )
    saving_total = _grand(agreement_sec.saving if agreement_sec else None, None, _ZERO, rules)
    excess_total = _grand(agreement_sec.excess if agreement_sec else None, None, _ZERO, rules)
    revised_total = _grand(
        agreement_sec.revised if agreement_sec else None,
        extra_sec.revised if extra_sec else None,
        adj_rev,
        rules,
    )

    ex_vs_orig, ex_vs_orig_pct = _diff_pct(done_total, original_total)
    rev_vs_orig, rev_vs_orig_pct = _diff_pct(revised_total, original_total)
    rev_vs_agr, rev_vs_agr_pct = _diff_pct(revised_total, agreement_total)

    sec_statuses = [s.revised.status for s in (agreement_sec, extra_sec) if s is not None]
    if agreement_sec and agreement_sec.done:
        sec_statuses.append(agreement_sec.done.status)
    if agreement_sec and agreement_sec.to_be_done:
        sec_statuses.append(agreement_sec.to_be_done.status)
    if extra_sec and extra_sec.done:
        sec_statuses.append(extra_sec.done.status)
    if extra_sec and extra_sec.to_be_done:
        sec_statuses.append(extra_sec.to_be_done.status)
    if unpriced or rules is None:
        sec_statuses.append(Status.MISSING_INFO)

    return (
        EstimateDeviation(
            rules=rules,
            latest_bill=latest.bill if latest else None,
            latest_bill_date=latest.date.isoformat() if latest and latest.date else None,
            entered_by=latest.entered_by if latest else None,
            agreement=agreement_sec,
            extra=extra_sec,
            unpriced=unpriced,
            adjustments=adj_results,
            beyond_limits=_beyond_limits(estimate, amounts, rules, issues),
            adjustments_executed=adj_done,
            adjustments_revised=adj_rev,
            original_total=original_total,
            agreement_total=agreement_total,
            done_total=done_total,
            to_be_done_total=to_be_done_total,
            saving_total=saving_total,
            excess_total=excess_total,
            revised_total=revised_total,
            executed_vs_original=ex_vs_orig,
            executed_vs_original_pct=ex_vs_orig_pct,
            revised_vs_original=rev_vs_orig,
            revised_vs_original_pct=rev_vs_orig_pct,
            revised_vs_agreement=rev_vs_agr,
            revised_vs_agreement_pct=rev_vs_agr_pct,
            status=worst_status(sec_statuses),
        ),
        issues,
    )


def _beyond_limits(
    estimate: Estimate, amounts: EstimateAmounts, rules: AmountRules | None, issues: list[Issue]
) -> list[BeyondLimit]:
    """The agreement items whose measured quantity goes beyond the agreement's by more than their
    deviation limit allows: agreement quantity x (1 + percent / 100)."""
    if not estimate.deviation_limits or amounts.agreement is None:
        return []
    by_item = {code: limit for limit in estimate.deviation_limits for code in limit.items}
    rest = next((limit for limit in estimate.deviation_limits if not limit.items), None)
    out: list[BeyondLimit] = []
    without: list[str] = []
    for line in amounts.agreement.lines:
        limit = by_item.get(line.code, rest)
        if limit is None:
            without.append(line.code)
            continue
        if line.agreement_qty is None or line.measured_qty is None:
            continue  # said already: AGREEMENT_QTY_MISSING, AGREEMENT_ITEM_NOT_MEASURED
        allowed = line.agreement_qty * (1 + limit.percent / _HUNDRED)
        beyond = line.measured_qty - allowed
        if beyond <= _ZERO:
            continue
        out.append(
            BeyondLimit(
                code=line.code,
                description=line.description,
                unit=line.unit,
                limit=limit.name,
                percent=limit.percent,
                citation=limit.citation,
                agreement_qty=line.agreement_qty,
                limit_qty=allowed,
                revised_qty=line.measured_qty,
                beyond_qty=beyond,
                rate=line.rate,
                beyond_amount=item_amount(beyond, line.rate, rules),
            )
        )
    if out:
        cited = "; ".join(dict.fromkeys(f"{b.limit}: {b.citation}" for b in out))
        issues.append(
            Issue(
                severity=Severity.WARNING,
                code="DEVIATION_LIMIT_EXCEEDED",
                message=f"{len(out)} agreement item(s) go beyond their deviation limit "
                f"({_shown([b.code for b in out])}): the rate of the quantity beyond it can be "
                f"claimed anew ({cited}). The amounts here are at the agreement's rate.",
                entities=[b.code for b in out],
            )
        )
    if without:
        issues.append(
            Issue(
                severity=Severity.INFO,
                code="DEVIATION_LIMIT_NOT_GIVEN",
                message=f"{len(without)} agreement item(s) have no deviation limit "
                f"({_shown(without)}): they are not compared with one.",
                entities=without,
            )
        )
    return out


def _shown(codes: list[str]) -> str:
    return ", ".join(codes[:8]) + (f" and {len(codes) - 8} more" if len(codes) > 8 else "")


def _check_progress(
    bills: list[ProgressBill], known_codes: set[str], issues: list[Issue]
) -> ProgressBill | None:
    if not bills:
        return None
    for index, bill in enumerate(bills):
        for code in sorted(set(bill.quantities) - known_codes):
            issues.append(
                Issue(
                    severity=Severity.ERROR,
                    code="PROGRESS_UNKNOWN_ITEM",
                    message=f"Bill '{bill.bill}': BOQ item {code} is neither in the agreement "
                    "nor an extra item.",
                    entities=[code],
                )
            )
        if index > 0:
            prev = bills[index - 1]
            for code, old_qty in sorted(prev.quantities.items()):
                new_qty = bill.quantities.get(code, _ZERO)
                if new_qty < old_qty:
                    issues.append(
                        Issue(
                            severity=Severity.WARNING,
                            code="PROGRESS_CUMULATIVE_DECREASED",
                            message=f"Bill '{bill.bill}' gives {new_qty} for item {code}, less "
                            f"than '{prev.bill}' ({old_qty}): work done should be cumulative.",
                            entities=[code],
                        )
                    )
    return bills[-1]


def _check_missing_original(
    estimate: Estimate,
    lines: list[DeviationLine],
    orig_by_code: dict[str, OriginalItem],
    issues: list[Issue],
) -> None:
    if not lines:
        return
    if not estimate.original:
        issues.append(
            Issue(
                severity=Severity.INFO,
                code="ORIGINAL_MISSING",
                message="Original technical sanction quantities and rates are not entered: "
                "Original T.S. amounts and deviations against it stay blank.",
            )
        )
        return
    missing = [
        ln.code
        for ln in lines
        if ln.code not in orig_by_code
        or orig_by_code[ln.code].qty is None
        or orig_by_code[ln.code].rate is None
    ]
    if missing:
        shown = ", ".join(missing[:8]) + (
            f" and {len(missing) - 8} more" if len(missing) > 8 else ""
        )
        issues.append(
            Issue(
                severity=Severity.INFO,
                code="ORIGINAL_MISSING",
                message=f"{len(missing)} agreement item(s) have no complete Original T.S. qty "
                f"and rate ({shown}).",
                entities=missing[:20],
            )
        )


def _agreement_deviation_line(
    line: AmountLine,
    orig: OriginalItem | None,
    latest: ProgressBill | None,
    rules: AmountRules | None,
    issues: list[Issue],
) -> DeviationLine:
    orig_qty = orig.qty if orig else None
    orig_rate = orig.rate if orig else None
    orig_amt = item_amount(orig_qty, orig_rate, rules)
    rev_qty = line.measured_qty
    rate = line.rate
    done_qty = latest.quantities.get(line.code, _ZERO) if latest is not None else None
    done_amt = item_amount(done_qty, rate, rules)
    to_be_done_qty = rev_qty - done_qty if (rev_qty is not None and done_qty is not None) else None
    exceeds = to_be_done_qty is not None and to_be_done_qty < _ZERO
    if exceeds:
        assert done_qty is not None and rev_qty is not None and to_be_done_qty is not None
        issues.append(
            _exceeds_issue(
                line.code, done_qty, rev_qty, to_be_done_qty, latest.bill if latest else ""
            )
        )
    to_be_done_amt = item_amount(to_be_done_qty, rate, rules)
    if line.agreement_qty is not None and rev_qty is not None:
        saving_qty = max(line.agreement_qty - rev_qty, _ZERO)
        excess_qty = max(rev_qty - line.agreement_qty, _ZERO)
    else:
        saving_qty = excess_qty = None
    saving_amt = item_amount(saving_qty, rate, rules)
    excess_amt = item_amount(excess_qty, rate, rules)
    statuses = [line.status]
    if exceeds:
        statuses.append(Status.NEEDS_REVIEW)
    if done_amt is None or to_be_done_amt is None or saving_amt is None or excess_amt is None:
        statuses.append(Status.MISSING_INFO)
    remark_parts = [p for p in (orig.remark if orig else None, line.remark) if p]
    if line.review_note:
        remark_parts.append(f"To check: {line.review_note}")
    return DeviationLine(
        kind="agreement",
        code=line.code,
        description=line.description,
        unit=line.unit,
        heading=line.heading,
        original_qty=orig_qty,
        original_rate=orig_rate,
        original_amount=orig_amt,
        agreement_qty=line.agreement_qty,
        rate=rate,
        agreement_amount=line.agreement_amount,
        done_qty=done_qty,
        done_amount=done_amt,
        to_be_done_qty=to_be_done_qty,
        to_be_done_amount=to_be_done_amt,
        saving_qty=saving_qty,
        saving_amount=saving_amt,
        excess_qty=excess_qty,
        excess_amount=excess_amt,
        revised_qty=rev_qty,
        revised_amount=line.measured_amount,
        exceeds_revised=exceeds,
        status=worst_status(statuses),
        remark="; ".join(remark_parts) or None,
    )


def _extra_deviation_line(
    line: AmountLine,
    latest: ProgressBill | None,
    rules: AmountRules | None,
    issues: list[Issue],
) -> DeviationLine:
    rev_qty = line.measured_qty
    rate = line.rate
    done_qty = latest.quantities.get(line.code, _ZERO) if latest is not None else None
    done_amt = item_amount(done_qty, rate, rules)
    to_be_done_qty = rev_qty - done_qty if (rev_qty is not None and done_qty is not None) else None
    exceeds = to_be_done_qty is not None and to_be_done_qty < _ZERO
    if exceeds:
        assert done_qty is not None and rev_qty is not None and to_be_done_qty is not None
        issues.append(
            _exceeds_issue(
                line.code, done_qty, rev_qty, to_be_done_qty, latest.bill if latest else ""
            )
        )
    to_be_done_amt = item_amount(to_be_done_qty, rate, rules)
    statuses = [line.status]
    if exceeds:
        statuses.append(Status.NEEDS_REVIEW)
    if done_amt is None or to_be_done_amt is None:
        statuses.append(Status.MISSING_INFO)
    return DeviationLine(
        kind="extra",
        code=line.code,
        description=line.description,
        unit=line.unit,
        rate=rate,
        done_qty=done_qty,
        done_amount=done_amt,
        to_be_done_qty=to_be_done_qty,
        to_be_done_amount=to_be_done_amt,
        revised_qty=rev_qty,
        revised_amount=line.measured_amount,
        exceeds_revised=exceeds,
        status=worst_status(statuses),
        remark=line.remark,
    )


def _unpriced_deviation_line(line: AmountLine) -> DeviationLine:
    return DeviationLine(
        kind="unpriced",
        code=line.code,
        description=line.description,
        unit=line.unit,
        revised_qty=line.measured_qty,
        status=Status.MISSING_INFO,
        remark="No rate: not in the agreement, not an extra item",
    )


def _exceeds_issue(
    code: str, done_qty: Decimal, rev_qty: Decimal, to_be_done_qty: Decimal, bill: str
) -> Issue:
    return Issue(
        severity=Severity.WARNING,
        code="WORK_DONE_EXCEEDS_REVISED",
        message=f"Item {code}: cumulative work done in '{bill}' ({done_qty}) exceeds the revised "
        f"measured quantity ({rev_qty}): negative balance ({to_be_done_qty}) is kept.",
        entities=[code],
    )


def _col_amounts(
    values: list[Decimal | None],
    charges: list[Charge],
    rules: AmountRules | None,
    base_statuses: list[Status],
) -> ColumnAmounts:
    items_total = sum_amounts(values, rules)
    applied, with_charges = apply_charge_chain(items_total, charges, rules)
    statuses = list(base_statuses)
    if rules is None or any(v is None for v in values):
        statuses.append(Status.MISSING_INFO)
    return ColumnAmounts(
        items_total=items_total,
        charges=applied,
        with_charges=with_charges,
        status=worst_status(statuses),
    )


def _build_section(
    kind: str,
    lines: list[DeviationLine],
    amount_lines: list[AmountLine],
    charges: list[Charge],
    rules: AmountRules | None,
    *,
    include_ts: bool,
) -> DeviationSection:
    rev_statuses = [ln.measured_status for ln in amount_lines]
    review_flags = [
        Status.NEEDS_REVIEW if ln.review_note else Status.CALCULATED for ln in amount_lines
    ]
    done = _col_amounts([ln.done_amount for ln in lines], charges, rules, review_flags)
    to_be_done_statuses = rev_statuses + (
        [Status.NEEDS_REVIEW] if any(ln.exceeds_revised for ln in lines) else []
    )
    to_be_done = _col_amounts(
        [ln.to_be_done_amount for ln in lines], charges, rules, to_be_done_statuses
    )
    revised = _col_amounts([ln.revised_amount for ln in lines], charges, rules, rev_statuses)
    original = agreement = saving = excess = None
    if kind == "agreement":
        if include_ts:
            original = _col_amounts([ln.original_amount for ln in lines], charges, rules, [])
        agr_statuses = [ln.agreement_status or Status.MISSING_INFO for ln in amount_lines]
        agreement = _col_amounts(
            [ln.agreement_amount for ln in lines], charges, rules, agr_statuses
        )
        saving_excess_statuses = [
            worst_status([a, r]) for a, r in zip(agr_statuses, rev_statuses, strict=True)
        ]
        saving = _col_amounts(
            [ln.saving_amount for ln in lines], charges, rules, saving_excess_statuses
        )
        excess = _col_amounts(
            [ln.excess_amount for ln in lines], charges, rules, saving_excess_statuses
        )
    return DeviationSection(
        kind=kind,  # type: ignore[arg-type]
        lines=lines,
        charges=list(charges),
        original=original,
        agreement=agreement,
        done=done,
        to_be_done=to_be_done,
        saving=saving,
        excess=excess,
        revised=revised,
    )


def _grand(
    col_a: ColumnAmounts | None,
    col_b: ColumnAmounts | None,
    adjustment: Decimal,
    rules: AmountRules | None,
) -> Decimal | None:
    if rules is None:
        return None
    parts: list[Decimal] = []
    for col in (col_a, col_b):
        if col is None:
            continue
        if col.with_charges is not None:  # none of it known: its status says so
            parts.append(col.with_charges)
    if not parts:
        return None
    return round_half_up(sum(parts, adjustment), rules.total_decimals)


def _diff_pct(
    actual: Decimal | None, baseline: Decimal | None
) -> tuple[Decimal | None, Decimal | None]:
    if actual is None or baseline is None:
        return None, None
    diff = actual - baseline
    if baseline <= _ZERO:
        return diff, None
    pct = round_half_up(diff * _HUNDRED / baseline, 2)
    return diff, pct
