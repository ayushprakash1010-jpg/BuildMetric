"""The amounts of a priced estimate, in Decimal: each agreement item's and extra item's quantity
x rate, the totals of each, the charges in the order the estimate gives them, and the grand
totals. Rounding is the blocks' rule set's (``amounts``): an amount is
ROUND(quantity x rate, item_decimals), a charge ROUND(base x percent / 100, charge_decimals), a
grand total ROUND(total, total_decimals).

Nothing is assumed. A rate, an agreement quantity or a measured quantity that is missing leaves
that amount missing (None, MISSING_INFO) and says so in an issue; a total adds up the amounts
that are known and is MISSING_INFO while any is missing. A rule set without amount rules (0.6.0
and older) gives no amount at all. An item measured in another unit than the agreement's is
not priced; nor is an item the blocks measure that the agreement and the extra items do not
have.
"""

from __future__ import annotations

from decimal import Decimal

from buildmetric.model.enums import Severity, Status, Unit, worst_status
from buildmetric.model.estimate import AgreementItem, Charge, Estimate, ExtraItem
from buildmetric.model.results import (
    AmountLine,
    AmountSection,
    BlockResult,
    ChargeAmount,
    EstimateAmounts,
    EstimateItem,
    Issue,
)
from buildmetric.rules.ruleset import AmountRules, RuleSet
from buildmetric.units import round_half_up

_HUNDRED = Decimal(100)

#: The issue codes of an agreement item and of an extra item measured amiss.
_CODES = {
    "Agreement item": {
        "not_measured": "AGREEMENT_ITEM_NOT_MEASURED",
        "description": "AGREEMENT_DESCRIPTION_DIFFERS",
        "unit": "AGREEMENT_UNIT_DIFFERS",
    },
    "Extra item": {
        "not_measured": "EXTRA_ITEM_NOT_MEASURED",
        "description": "EXTRA_ITEM_DESCRIPTION_DIFFERS",
        "unit": "EXTRA_ITEM_UNIT_DIFFERS",
    },
}


def price_estimate(
    estimate: Estimate, blocks: list[BlockResult], items: list[EstimateItem]
) -> tuple[EstimateAmounts, list[Issue]]:
    """The amounts of ``estimate`` from its blocks' items, and the issues found pricing them."""
    issues: list[Issue] = []
    rules, citations = _amount_rules(blocks, issues)
    measured = {item.code: item for item in items}

    agreement = None
    if any(row.code is not None for row in estimate.agreement):
        lines: list[AmountLine] = []
        heading: str | None = None
        for row in estimate.agreement:
            if row.heading is not None:
                heading = row.heading
                continue
            item = measured.get(row.code or "")
            lines.append(_agreement_line(row, heading, item, rules, issues))
        agreement = _section("agreement", lines, estimate.charges.agreement, rules)

    extra = None
    if estimate.extra_items:
        lines = [_extra_line(x, measured.get(x.code), rules, issues) for x in estimate.extra_items]
        extra = _section("extra", lines, estimate.charges.extra, rules)

    priced = {row.code for row in estimate.agreement} | {x.code for x in estimate.extra_items}
    unpriced = [_unpriced_line(item, blocks, issues) for item in items if item.code not in priced]

    agreement_grand = None
    agreement_grand_status = None
    if agreement is not None:
        agreement_grand_status = agreement.agreement_status
        if rules is not None and agreement.agreement_with_charges is not None:
            agreement_grand = round_half_up(agreement.agreement_with_charges, rules.total_decimals)
    sections = [s for s in (agreement, extra) if s is not None]
    measured_grand = None
    parts = [s.measured_with_charges for s in sections if s.measured_with_charges is not None]
    if rules is not None and parts:
        measured_grand = round_half_up(sum(parts, Decimal(0)), rules.total_decimals)
    measured_grand_status = worst_status(
        [s.measured_status for s in sections] + [Status.MISSING_INFO] * bool(unpriced)
    )
    return (
        EstimateAmounts(
            rules=rules,
            ruleset_ref=blocks[0].result.ruleset.ref,
            citations=citations,
            agreement=agreement,
            extra=extra,
            unpriced=unpriced,
            agreement_grand_total=agreement_grand,
            agreement_grand_status=agreement_grand_status,
            measured_grand_total=measured_grand,
            measured_grand_status=measured_grand_status,
        ),
        issues,
    )


def _amount_rules(
    blocks: list[BlockResult], issues: list[Issue]
) -> tuple[AmountRules | None, dict[str, str]]:
    return amount_rules_of([(b.id, b.result.ruleset) for b in blocks], issues)


def amount_rules_of(
    rule_sets: list[tuple[str, RuleSet]], issues: list[Issue]
) -> tuple[AmountRules | None, dict[str, str]]:
    """The amount rules every block's rule set (block id, rule set) states, with the first
    one's citations of them; or None, with an issue, when a block's has none or the blocks'
    differ."""
    first = rule_sets[0][1]
    citations = {ref: text for ref, text in first.citations.items() if ref.startswith("amounts.")}
    missing = [(bid, rules) for bid, rules in rule_sets if rules.amounts is None]
    if missing:
        named = ", ".join(f"{bid} ({rules.ref})" for bid, rules in missing)
        issues.append(
            Issue(
                severity=Severity.ERROR,
                code="AMOUNT_RULES_MISSING",
                message=f"The rule set of block(s) {named} has no amount rules (the decimals of "
                "an item's amount, of a charge and of the grand total), as rule sets before "
                "india_pwd_default 0.7.0 have none. No amount is worked out until every block's "
                "rule set states them: measure the blocks by the packaged preset (0.7.0 or "
                "later), or add an 'amounts' block with its citations to the rule set.",
                entities=[bid for bid, _ in missing],
            )
        )
        return None, citations
    groups: list[tuple[tuple[AmountRules | None, dict[str, str]], list[str]]] = []
    for bid, rules in rule_sets:
        key = (
            rules.amounts,
            {ref: text for ref, text in rules.citations.items() if ref.startswith("amounts.")},
        )
        for found, ids in groups:
            if found == key:
                ids.append(bid)
                break
        else:
            groups.append((key, [bid]))
    if len(groups) > 1:
        described = "; ".join(
            f"{', '.join(ids)}: {_describe(rules)}" for (rules, _), ids in groups if rules
        )
        issues.append(
            Issue(
                severity=Severity.ERROR,
                code="BLOCK_AMOUNT_RULES_DIFFER",
                message=f"The blocks' rule sets round amounts differently ({described}), or cite "
                "them differently. One estimate has one way of rounding its money: give every "
                "block the same amount rules. No amount is worked out until they do.",
                entities=[bid for bid, _ in rule_sets],
            )
        )
        return None, citations
    return first.amounts, citations


def imported_amount(qty: Decimal, rate: Decimal, rules: AmountRules) -> Decimal:
    """The amount the estimate gives an agreement row of this quantity and rate,
    ROUND(qty x rate, item_decimals): what an amount a BOQ file states is checked against."""
    amount = _amount(qty, rate, rules)
    assert amount is not None
    return amount


def _describe(rules: AmountRules) -> str:
    return (
        f"items to {rules.item_decimals}, charges to {rules.charge_decimals}, the grand total "
        f"to {rules.total_decimals} decimals"
    )


def _agreement_line(
    row: AgreementItem,
    heading: str | None,
    item: EstimateItem | None,
    rules: AmountRules | None,
    issues: list[Issue],
) -> AmountLine:
    code = row.code or ""
    unit = row.unit
    assert unit is not None  # an agreement item has its unit (AgreementItem validates it)
    agreement_status = Status.CALCULATED
    if row.rate is None:
        issues.append(_rate_missing("Agreement item", code))
    if row.qty is None:
        issues.append(
            Issue(
                severity=Severity.ERROR,
                code="AGREEMENT_QTY_MISSING",
                message=f"Agreement item {code} has no agreement quantity: its agreement amount "
                "is missing. Enter the quantity the agreement was let for.",
                entities=[code],
            )
        )
    if row.qty is None or row.rate is None or rules is None:
        agreement_status = Status.MISSING_INFO
    measured_qty, measured_status = _measured(
        "Agreement item", code, row.description or "", unit, item, issues
    )
    if row.rate is None or rules is None:
        measured_status = worst_status([measured_status, Status.MISSING_INFO])
    if row.review_note:
        issues.append(
            Issue(
                severity=Severity.WARNING,
                code="AGREEMENT_REVIEW_NOTE",
                message=f"Agreement item {code}: {row.review_note} Clear the note once checked.",
                entities=[code],
            )
        )
        agreement_status = worst_status([agreement_status, Status.NEEDS_REVIEW])
        measured_status = worst_status([measured_status, Status.NEEDS_REVIEW])
    return AmountLine(
        kind="agreement",
        code=code,
        description=row.description or "",
        unit=unit,
        heading=heading,
        agreement_qty=row.qty,
        rate=row.rate,
        agreement_amount=_amount(row.qty, row.rate, rules),
        measured_qty=measured_qty,
        measured=item is not None and item.measured,
        measured_amount=_amount(measured_qty, row.rate, rules),
        remark=row.remark,
        review_note=row.review_note,
        agreement_status=agreement_status,
        measured_status=measured_status,
        status=worst_status([agreement_status, measured_status]),
    )


def _extra_line(
    extra: ExtraItem, item: EstimateItem | None, rules: AmountRules | None, issues: list[Issue]
) -> AmountLine:
    code = extra.code
    if extra.rate is None:
        issues.append(_rate_missing("Extra item", code))
    measured_qty, status = _measured(
        "Extra item", code, extra.description, extra.unit, item, issues
    )
    if not (extra.rate_source or "").strip():
        issues.append(
            Issue(
                severity=Severity.WARNING,
                code="EXTRA_RATE_SOURCE_MISSING",
                message=f"Extra item {code} does not say where its rate comes from: give its "
                "rate_source (a schedule of rates' item, a rate analysis) before it is billed.",
                entities=[code],
            )
        )
        status = worst_status([status, Status.NEEDS_REVIEW])
    if extra.rate is None or rules is None:
        status = worst_status([status, Status.MISSING_INFO])
    return AmountLine(
        kind="extra",
        code=code,
        description=extra.description,
        unit=extra.unit,
        rate=extra.rate,
        measured_qty=measured_qty,
        measured=item is not None and item.measured,
        measured_amount=_amount(measured_qty, extra.rate, rules),
        reference=extra.reference,
        rate_source=extra.rate_source,
        approval=extra.approval,
        remark=extra.remark,
        measured_status=status,
        status=status,
    )


def _measured(
    kind: str,
    code: str,
    description: str,
    unit: Unit,
    item: EstimateItem | None,
    issues: list[Issue],
) -> tuple[Decimal | None, Status]:
    """The quantity the blocks measure of a priced item, and its status; None where it is not
    measured or not in the priced item's unit."""
    codes = _CODES[kind]
    if item is None:
        issues.append(
            Issue(
                severity=Severity.WARNING,
                code=codes["not_measured"],
                message=f"{kind} {code} is not measured in any block: its measured quantity and "
                "amount are missing. Measure it in a block (a manual item where the drawings do "
                "not show it).",
                entities=[code],
            )
        )
        return None, Status.MISSING_INFO
    if " ".join(item.description.split()) != " ".join(description.split()):
        issues.append(
            Issue(
                severity=Severity.WARNING,
                code=codes["description"],
                message=f"{kind} {code} is described otherwise in the blocks than here: check "
                "that they mean the same item (the abstract shows this description).",
                entities=[code],
            )
        )
    if item.unit != unit:
        total = "units that do not add up" if item.total is None else f"{item.total}"
        if not item.measured:
            total = "not measured yet"
        issues.append(
            Issue(
                severity=Severity.ERROR,
                code=codes["unit"],
                message=f"{kind} {code} is in {unit.value}, but the blocks measure it in "
                f"{item.unit.value} ({total}): a quantity in another unit is never priced at "
                f"this rate, nor converted. Measure it in {unit.value}.",
                entities=[code],
            )
        )
        return None, Status.MISSING_INFO
    if not item.measured:
        issues.append(
            Issue(
                severity=Severity.WARNING,
                code=codes["not_measured"],
                message=f"{kind} {code} is on the BOQ of block(s) "
                f"{', '.join(item.block_totals)} and not measured yet: its measured quantity and "
                "amount are missing, which is not 0.",
                entities=[code],
            )
        )
        return None, Status.MISSING_INFO
    if item.total is None:  # the blocks' units differ (BLOCK_ITEM_UNIT_DIFFERS)
        return None, Status.MISSING_INFO
    return item.total, item.status


def _unpriced_line(
    item: EstimateItem, blocks: list[BlockResult], issues: list[Issue]
) -> AmountLine:
    where = [b.id for b in blocks if b.id in item.block_totals]
    state = "measured" if item.measured else "not measured yet"
    issues.append(
        Issue(
            severity=Severity.ERROR,
            code="ITEM_NOT_IN_AGREEMENT",
            message=f"BOQ item {item.code} is {state} (in block(s) {', '.join(where)}) but is "
            "neither an agreement item nor an extra item: it has no rate, and the amounts leave "
            "it out. Add it to the agreement if it is there, or as an extra item with its rate "
            "and rate source.",
            entities=[item.code],
        )
    )
    return AmountLine(
        kind="unpriced",
        code=item.code,
        description=item.description,
        unit=item.unit,
        measured_qty=item.total,
        measured=item.measured,
        measured_status=Status.MISSING_INFO,
        status=Status.MISSING_INFO,
    )


def apply_charge_chain(
    total: Decimal | None, charges: list[Charge], rules: AmountRules | None
) -> tuple[list[Decimal | None], Decimal | None]:
    """Each charge ROUND(base x percent / 100, charge_decimals) in order, then ``total`` with
    all charges added."""
    applied: list[Decimal | None] = []
    running = total
    for charge in charges:
        c = _charge(charge, total, running, rules)
        applied.append(c)
        running = None if running is None or c is None else running + c
    return applied, running


def _section(
    kind: str, lines: list[AmountLine], charges: list[Charge], rules: AmountRules | None
) -> AmountSection:
    measured_status = worst_status(line.measured_status for line in lines)
    measured_total = _total([line.measured_amount for line in lines], rules)
    agreement_total = agreement_status = None
    if kind == "agreement":
        agreement_status = worst_status(
            line.agreement_status or Status.MISSING_INFO for line in lines
        )
        agreement_total = _total([line.agreement_amount for line in lines], rules)
    applied_a, running_a = (
        apply_charge_chain(agreement_total, charges, rules)
        if kind == "agreement"
        else ([None] * len(charges), None)
    )
    applied_m, running_m = apply_charge_chain(measured_total, charges, rules)
    amounts = [
        ChargeAmount(charge=charge, agreement=a if kind == "agreement" else None, measured=m)
        for charge, a, m in zip(charges, applied_a, applied_m, strict=True)
    ]
    return AmountSection(
        kind=kind,  # type: ignore[arg-type]
        lines=lines,
        agreement_total=agreement_total,
        agreement_status=agreement_status,
        measured_total=measured_total,
        measured_status=measured_status,
        charges=amounts,
        agreement_with_charges=running_a,
        measured_with_charges=running_m,
    )


def item_amount(
    qty: Decimal | None, rate: Decimal | None, rules: AmountRules | None
) -> Decimal | None:
    if qty is None or rate is None or rules is None:
        return None
    return round_half_up(qty * rate, rules.item_decimals)


_amount = item_amount


def sum_amounts(amounts: list[Decimal | None], rules: AmountRules | None) -> Decimal | None:
    """The amounts known, added up (the status of the section says when some are missing);
    None when none is known, or without amount rules."""
    known = [a for a in amounts if a is not None]
    if rules is None or (amounts and not known):
        return None
    return sum(known, Decimal(0))


_total = sum_amounts


def _charge(
    charge: Charge, total: Decimal | None, running: Decimal | None, rules: AmountRules | None
) -> Decimal | None:
    base = total if charge.base == "total" else running
    if base is None or rules is None:
        return None
    return round_half_up(base * charge.percent / _HUNDRED, rules.charge_decimals)


def _rate_missing(kind: str, code: str) -> Issue:
    return Issue(
        severity=Severity.ERROR,
        code="RATE_MISSING",
        message=f"{kind} {code} has no rate: its amounts are missing, never taken as 0. Enter "
        "its rate.",
        entities=[code],
    )
